#!/usr/bin/env python3
"""Hardware-only A-B-A probe for the disposable Guitarix JACK gate RPC."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import socket
import subprocess
import time
from typing import Any
from urllib.request import Request, urlopen


LANES = {"vl1": 7000, "vl2": 7001}
UNITS = (
    "artemis-guitarix@vl1.service",
    "artemis-guitarix@vl2.service",
)
IDENTITY_UNITS = ("artemis-jack.service", *UNITS)
MANAGED_PREFIXES = ("houston_vl1_", "houston_vl2_")


def run(*args: str, check: bool = True, timeout: float = 10.0) -> str:
    environment = os.environ.copy()
    environment["JACK_NO_START_SERVER"] = "1"
    result = subprocess.run(
        args,
        check=check,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=environment,
        timeout=timeout,
    )
    return result.stdout.strip()


def houston_route() -> dict[str, Any]:
    payload = json.dumps(
        {"method": "runtime.firmwareRoute.status", "params": {}}
    ).encode()
    request = Request(
        "http://127.0.0.1:8765/rpc",
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    with urlopen(request, timeout=2.0) as response:
        document = json.load(response)
    if not document.get("ok"):
        raise RuntimeError(f"Houston route RPC failed: {document}")
    return document["result"]["firmwareRouteState"]


def require_safe_route() -> dict[str, Any]:
    state = houston_route()
    desired = state.get("desired")
    applied = state.get("applied")
    if state.get("status") != "known":
        raise RuntimeError(f"firmware route is not known: {state}")
    if not isinstance(desired, dict) or desired != applied:
        raise RuntimeError(f"desired/applied route mismatch: {state}")
    if int(applied.get("routeIov", 0)) & 0x0A != 0x0A:
        raise RuntimeError(
            "both virtual relays must be confirmed bypassed before this probe"
        )
    return state


class Rpc:
    def __init__(self, port: int) -> None:
        self._next_id = 1
        self._socket = socket.create_connection(("127.0.0.1", port), timeout=2.0)
        self._socket.settimeout(2.0)
        self._reader = self._socket.makefile("rb")

    def close(self) -> None:
        self._reader.close()
        self._socket.close()

    def request(self, method: str) -> Any:
        request_id = self._next_id
        self._next_id += 1
        payload = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": [],
        }
        self._socket.sendall(
            json.dumps(payload, separators=(",", ":")).encode() + b"\n"
        )
        line = self._reader.readline()
        if not line:
            raise RuntimeError(f"{method}: Guitarix closed the RPC socket")
        response = json.loads(line)
        if response.get("id") != request_id:
            raise RuntimeError(f"{method}: mismatched response: {response}")
        if "error" in response:
            raise RuntimeError(f"{method}: {response['error']}")
        return response.get("result")

    def notify_state(self, state: str) -> None:
        payload = {
            "jsonrpc": "2.0",
            "method": "setstate",
            "params": [state],
        }
        self._socket.sendall(
            json.dumps(payload, separators=(",", ":")).encode() + b"\n"
        )


def parallel_request(
    executor: ThreadPoolExecutor,
    rpcs: dict[str, Rpc],
    method: str,
) -> dict[str, Any]:
    futures = {
        lane: executor.submit(rpc.request, method)
        for lane, rpc in rpcs.items()
    }
    return {lane: future.result() for lane, future in futures.items()}


def parallel_state(
    executor: ThreadPoolExecutor,
    rpcs: dict[str, Rpc],
    states: dict[str, str],
) -> None:
    futures = [
        executor.submit(rpcs[lane].notify_state, state)
        for lane, state in states.items()
    ]
    for future in futures:
        future.result()


def wait_engine_states(
    executor: ThreadPoolExecutor,
    rpcs: dict[str, Rpc],
    expected: dict[str, str],
    timeout: float = 1.0,
) -> None:
    deadline = time.monotonic() + timeout
    while True:
        actual = parallel_request(executor, rpcs, "getstate")
        if actual == expected:
            return
        if time.monotonic() >= deadline:
            raise RuntimeError(
                f"Guitarix engine state timeout: expected={expected}, actual={actual}"
            )
        time.sleep(0.002)


def managed(port: str) -> bool:
    return port.startswith(MANAGED_PREFIXES)


def jack_output_ports() -> set[str]:
    outputs: set[str] = set()
    current = ""
    for line in run("jack_lsp", "-p").splitlines():
        if line and not line[0].isspace():
            current = line.strip()
        elif current and "properties:" in line:
            properties = line.split(":", 1)[1].replace(",", " ").split()
            if "output" in properties:
                outputs.add(current)
    return outputs


def managed_edges() -> set[tuple[str, str]]:
    outputs = jack_output_ports()
    edges: set[tuple[str, str]] = set()
    current = ""
    for line in run("jack_lsp", "-c").splitlines():
        if line and not line[0].isspace():
            current = line.strip()
            continue
        peer = line.strip()
        if not current or not peer or not (managed(current) or managed(peer)):
            continue
        if current in outputs and peer not in outputs:
            edges.add((current, peer))
        elif peer in outputs and current not in outputs:
            edges.add((peer, current))
        else:
            raise RuntimeError(
                f"cannot determine JACK edge direction: {current} <-> {peer}"
            )
    return edges


def restore_edges(expected: set[tuple[str, str]]) -> None:
    for source, destination in sorted(expected - managed_edges()):
        # Another controller may reconnect an edge between the snapshot and
        # this call. Treat EEXIST as harmless and verify the complete graph
        # once after all attempts.
        run("jack_connect", source, destination, check=False)


def process_identity(unit: str) -> tuple[int, str]:
    pid = int(run("systemctl", "show", unit, "-p", "MainPID", "--value"))
    if pid <= 0:
        raise RuntimeError(f"{unit} has no running MainPID")
    stat = Path(f"/proc/{pid}/stat").read_text()
    try:
        fields_after_comm = stat.rsplit(")", 1)[1].split()
        start_ticks = fields_after_comm[19]
    except (IndexError, ValueError) as exc:
        raise RuntimeError(f"cannot parse process identity for {unit}") from exc
    return pid, start_ticks


def require_status(status: dict[str, Any], *, inactive: bool) -> None:
    if (
        not status.get("ok")
        or status.get("rollbackIncomplete")
        or status.get("lastError")
        or status.get("singleClient")
        or not status.get("ampPresent")
        or not status.get("fxPresent")
    ):
        raise RuntimeError(f"unsafe Guitarix transition result: {status}")
    if inactive:
        valid = (
            status.get("inactive")
            and not status.get("active")
            and not status.get("allActive")
            and not status.get("anyActive")
            and not status.get("ampActive")
            and not status.get("fxActive")
        )
    else:
        valid = (
            not status.get("inactive")
            and status.get("active")
            and status.get("allActive")
            and status.get("anyActive")
            and status.get("ampActive")
            and status.get("fxActive")
        )
    if not valid:
        raise RuntimeError(f"unexpected Guitarix activity state: {status}")


def wait_dsp_ready(
    executor: ThreadPoolExecutor,
    rpcs: dict[str, Rpc],
    *,
    callbacks_after: dict[str, dict[str, Any]] | None = None,
    timeout: float = 1.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    latest: dict[str, Any] = {}
    while True:
        latest = parallel_request(executor, rpcs, "jack_status")
        if all(
            status.get("engineReady")
            and status.get("allActive")
            and status.get("ampRampMode") == 4
            and status.get("fxRampMode") == 4
            and (
                callbacks_after is None
                or (
                    status.get("ampCallbackCount", 0)
                    > callbacks_after[lane].get("ampCallbackCount", 0)
                    and status.get("fxCallbackCount", 0)
                    > callbacks_after[lane].get("fxCallbackCount", 0)
                )
            )
            for lane, status in latest.items()
        ):
            return latest
        if time.monotonic() >= deadline:
            raise RuntimeError(f"DSP readiness timeout: {latest}")
        time.sleep(0.001)


def arm_failsafe() -> str:
    unit = f"artemis-gx-probe-rollback-{os.getpid()}"
    run(
        "sudo",
        "-n",
        "systemd-run",
        "--quiet",
        f"--unit={unit}",
        "--on-active=30s",
        "--timer-property=AccuracySec=1s",
        "/bin/systemctl",
        "restart",
        *UNITS,
    )
    return unit


def cancel_failsafe(unit: str) -> None:
    run("sudo", "-n", "systemctl", "stop", f"{unit}.timer", check=False)
    run(
        "sudo",
        "-n",
        "systemctl",
        "reset-failed",
        f"{unit}.timer",
        f"{unit}.service",
        check=False,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dwell", type=float, default=8.0)
    args = parser.parse_args()
    if args.dwell < 0 or args.dwell > 20:
        parser.error("--dwell must be between 0 and 20 seconds")

    require_safe_route()
    run("sudo", "-n", "true")
    for unit in IDENTITY_UNITS:
        if run("systemctl", "is-active", unit) != "active":
            raise RuntimeError(f"{unit} is not active")

    identities = {unit: process_identity(unit) for unit in IDENTITY_UNITS}
    executor = ThreadPoolExecutor(max_workers=len(LANES))
    rpcs: dict[str, Rpc] = {}
    failsafe = ""
    baseline_edges: set[tuple[str, str]] = set()
    original_states: dict[str, str] = {}
    restored = False
    restoration_error: Exception | None = None

    try:
        for lane, port in LANES.items():
            rpcs[lane] = Rpc(port)

        original_states = parallel_request(executor, rpcs, "getstate")
        initial_status = parallel_request(executor, rpcs, "jack_status")
        for status in initial_status.values():
            require_status(status, inactive=False)

        # Run both engines behind the confirmed relay bypass so readiness after
        # reactivation includes Guitarix's real 1024-frame ramp.
        running = {lane: "running" for lane in rpcs}
        parallel_state(executor, rpcs, running)
        wait_engine_states(executor, rpcs, running)
        wait_dsp_ready(executor, rpcs)

        baseline_edges = managed_edges()
        if not baseline_edges:
            raise RuntimeError("no managed Guitarix JACK connections were found")
        print(f"Saved {len(baseline_edges)} Guitarix JACK connections.")
        print("A STATE: callbacks active; confirm the noise is present.")

        failsafe = arm_failsafe()
        require_safe_route()
        started = time.perf_counter()
        deactivated = parallel_request(executor, rpcs, "jack_deactivate")
        deactivate_ms = (time.perf_counter() - started) * 1000.0
        for status in deactivated.values():
            require_status(status, inactive=True)
        if managed_edges():
            raise RuntimeError("managed JACK connections survived deactivation")

        stable_before = parallel_request(executor, rpcs, "jack_status")
        time.sleep(0.10)
        stable_after = parallel_request(executor, rpcs, "jack_status")
        for lane in rpcs:
            before = stable_before[lane]
            after = stable_after[lane]
            for key in ("ampCallbackCount", "fxCallbackCount"):
                if before[key] != after[key]:
                    raise RuntimeError(f"{lane} callback still advanced: {key}")

        print(
            f"B STATE: all four clients inactive in {deactivate_ms:.3f} ms; "
            f"listen for {args.dwell:g} seconds."
        )
        deadline = time.monotonic() + args.dwell
        while time.monotonic() < deadline:
            require_safe_route()
            time.sleep(min(0.25, max(0.0, deadline - time.monotonic())))

        require_safe_route()
        resume_started = time.perf_counter()
        activated = parallel_request(executor, rpcs, "jack_activate")
        activate_done = time.perf_counter()
        for status in activated.values():
            require_status(status, inactive=False)
        restore_edges(baseline_edges)
        graph_done = time.perf_counter()
        if managed_edges() != baseline_edges:
            raise RuntimeError("restored JACK graph does not match the snapshot")
        post_connect = parallel_request(executor, rpcs, "jack_status")
        ready_status = wait_dsp_ready(
            executor,
            rpcs,
            callbacks_after=post_connect,
        )
        ready_done = time.perf_counter()

        if {
            unit: process_identity(unit) for unit in IDENTITY_UNITS
        } != identities:
            raise RuntimeError("JACK/Guitarix process identity changed during the probe")
        if parallel_request(executor, rpcs, "getstate") != running:
            raise RuntimeError("Guitarix engine state drifted during the probe")

        print("A ACTIVE: graph, callbacks, ramps, and process identities verified.")
        print(
            "timings: "
            f"deactivate={deactivate_ms:.3f} ms, "
            f"activate_rpc={(activate_done - resume_started) * 1000.0:.3f} ms, "
            f"graph={(graph_done - activate_done) * 1000.0:.3f} ms, "
            f"audio_ready={(ready_done - resume_started) * 1000.0:.3f} ms"
        )
        print(
            "internal activate: "
            + ", ".join(
                f"{lane}={status['transitionUsecs'] / 1000.0:.3f} ms"
                for lane, status in ready_status.items()
            )
        )
    finally:
        if len(rpcs) == len(LANES):
            try:
                activated = parallel_request(executor, rpcs, "jack_activate")
                for status in activated.values():
                    require_status(status, inactive=False)
                if baseline_edges:
                    restore_edges(baseline_edges)
                if original_states:
                    parallel_state(executor, rpcs, original_states)
                    wait_engine_states(executor, rpcs, original_states)
                if baseline_edges and managed_edges() != baseline_edges:
                    raise RuntimeError(
                        "final JACK graph does not match the snapshot"
                    )
                if {
                    unit: process_identity(unit) for unit in IDENTITY_UNITS
                } != identities:
                    raise RuntimeError(
                        "JACK/Guitarix process identity changed during restoration"
                    )
                final_status = parallel_request(executor, rpcs, "jack_status")
                for status in final_status.values():
                    require_status(status, inactive=False)
                restored = bool(baseline_edges)
            except Exception as exc:
                restoration_error = exc
                print(f"WARNING: best-effort restoration failed: {exc}")
        if failsafe and restored:
            cancel_failsafe(failsafe)
            failsafe = ""
            print("Original Guitarix engine state restored; failsafe cancelled.")
        elif failsafe:
            print(
                f"Failsafe {failsafe}.timer remains armed; "
                "it will restart both Guitarix services."
            )
        for rpc in rpcs.values():
            try:
                rpc.close()
            except Exception as exc:
                print(f"WARNING: RPC socket close failed: {exc}")
        executor.shutdown(wait=True)

    if restoration_error is not None:
        raise RuntimeError("probe restoration did not verify") from restoration_error
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
