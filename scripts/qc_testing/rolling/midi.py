#!/usr/bin/env python3
"""Physical MIDI mode, channel-filter, passthrough and generated-output checks."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import statistics
import sys
import time


def run_suite(houston, receiver, sender, message, entries, route_matches, record, sleep=time.sleep):
    def mode(value):
        result = houston.rpc("runtime.midiReceiveMode.set", {"mode": value})
        if result.get("midiIn", {}).get("mode") != value or result.get("midi", {}).get("dryRun"):
            raise RuntimeError(f"MIDI mode {value} was not applied to real firmware.")
        sleep(.15)
        list(receiver.iter_pending())

    def exchange(msg, echo, label, duration=.15, send_action=None):
        list(receiver.iter_pending())
        started = time.monotonic()
        if send_action:
            result = send_action()
            if result.get("midi", {}).get("dryRun") or result.get("midi", {}).get("skipped"):
                raise RuntimeError("Generated MIDI was skipped or dry-run.")
        else:
            sender.send(msg)
        received = []
        first_ms = None
        deadline = time.monotonic() + duration
        while time.monotonic() < deadline:
            item = receiver.poll()
            if item is None:
                sleep(.001)
            else:
                received.append(item)
                if item == msg and first_ms is None:
                    first_ms = (time.monotonic() - started) * 1000
        count = sum(m == msg for m in received)
        unexpected = [m for m in received if m != msg and
                      getattr(m, "type", "") not in {"clock", "active_sensing"}]
        passed = count == (1 if echo else 0) and not unexpected
        record({"kind": label, "expected": str(msg), "received": list(map(str, received)),
                "passed": passed, "latency_ms": first_ms})
        if not passed:
            hint = {"output-port-probe": " Check Artemis MIDI OUT -> XR18 MIDI IN.",
                    "input-port-probe": " MIDI OUT passed; check XR18 MIDI OUT -> Artemis MIDI IN."}.get(label, "")
            raise RuntimeError(f"{label}: expected {1 if echo else 0} matching MIDI returns, received {count}; "
                               f"{len(unexpected)} unexpected messages.{hint}")
        return first_ms

    def cc(entry, channel=0):
        return message("control_change", channel=channel,
                       control=entry["midi"]["controller"], value=entry["midi"]["value"])

    def route(entry, should_change=True):
        deadline = time.monotonic() + (4 if should_change else .8)
        actual = {}
        while time.monotonic() < deadline:
            actual = houston.route()
            matches = route_matches(actual, entry["state_code"])
            if matches and should_change:
                return
            if not matches and not should_change:
                raise RuntimeError("MIDI Off/channel filter unexpectedly changed the relay route.")
            sleep(.05)
        if should_change:
            record({"kind": "route-timeout", "expected": entry["state_code"], "actual": actual, "passed": False})
            raise RuntimeError(f"MIDI input did not select route {entry['state_code']}. Readback: {actual}")

    zero, one = entries[:2]
    primary_error = None
    try:
        # Prove each DIN direction independently before relying on the UI's
        # preset listener. A backend /health reply does not mean the UI is ready.
        mode("off")
        output_probe = message("program_change", channel=15, program=127)
        exchange(output_probe, True, "output-port-probe", send_action=lambda: houston.rpc(
            "runtime.presetMidi.send", {"preset": {"midi": {"midi_out": ["PC:16,127"]}},
                                        "group": "rolling-qc-output-probe"}))
        mode("thru")
        exchange(message("control_change", channel=15, control=119, value=73), True, "input-port-probe")
        mode("receive")
        ready_deadline = time.monotonic() + 30
        attempts = 0
        while True:
            attempts += 1
            sender.send(cc(zero))
            sleep(.2)
            actual = houston.route()
            if route_matches(actual, zero["state_code"]):
                record({"kind": "preset-listener-ready", "attempts": attempts, "passed": True})
                break
            if time.monotonic() >= ready_deadline:
                record({"kind": "preset-listener-ready", "attempts": attempts, "actual": actual, "passed": False})
                raise RuntimeError("Both physical MIDI directions passed, but Houston did not load preset 000 "
                                   f"within 30 seconds. Check Houston's startup/UI. Readback: {actual}")
            sleep(.8)
        exchange(cc(zero), False, "receive-no-echo")
        route(zero)
        mode("off")
        exchange(cc(one), False, "off-no-echo")
        route(zero, False)
        record({"kind": "off-blocks-control", "passed": True})
        mode("receive")
        exchange(cc(one), False, "receive-no-echo")
        route(one)
        exchange(cc(zero, channel=1), False, "receive-wrong-channel-no-echo")
        route(one, False)
        record({"kind": "receive-channel-filter", "passed": True})
        mode("thru")
        exchange(cc(zero), True, "thru-control")
        route(zero)
        exchange(cc(one, channel=1), True, "thru-wrong-channel-forwarded")
        route(zero, False)
        record({"kind": "thru-channel-filter", "passed": True})
        # Find an unmapped CC instead of accidentally invoking an older custom mapping.
        live = houston.rpc("midi.map.get")["midiMap"]["entries"]
        used = {e.get("controller") for e in live if e.get("messageType", "cc") == "cc"}
        controller = next((c for c in range(119, 0, -1) if c not in used), None)
        if controller is None:
            raise RuntimeError("No unmapped CC available for passthrough probes.")
        for channel in range(16):
            for value in (0, 127):
                exchange(message("control_change", channel=channel, control=controller, value=value),
                         True, "thru-channel-boundary", duration=.025)
        latency = []
        for value in range(100):
            latency.append(exchange(message("control_change", channel=0, control=controller, value=value),
                                    True, "roundtrip", duration=.025))
        mode("off")  # Explicit generated output must work even with input reception disabled.
        for channel in range(16):
            for kind in ("CC", "PC"):
                for value in (0, 127):
                    token = f"CC:{channel+1},119,{value}" if kind == "CC" else f"PC:{channel+1},{value}"
                    expected = (message("control_change", channel=channel, control=119, value=value)
                                if kind == "CC" else message("program_change", channel=channel, program=value))
                    exchange(expected, True, "generated-output", duration=.04,
                             send_action=lambda token=token: houston.rpc(
                                 "runtime.presetMidi.send",
                                 {"preset": {"midi": {"midi_out": [token]}}, "group": "rolling-qc-output"}))
        return {"roundtrip_count": len(latency), "median_ms": statistics.median(latency),
                "min_ms": min(latency), "max_ms": max(latency),
                "passthrough_channel_boundaries": 32, "generated_output_count": 64,
                "modes": ["off", "receive", "thru"], "receive_channel": 1, "rejected_channel": 2}
    except BaseException as exc:
        primary_error = exc
        raise
    finally:
        try:
            mode("thru")
            sender.send(cc(zero))
            route(zero)
        except Exception as exc:
            record({"kind": "restore-baseline", "passed": False, "error": str(exc)})
            if primary_error is None:
                raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--rpc-url", required=True)
    parser.add_argument("--port", default="X18/XR18")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/preset_switching_test"))
    import mido
    from relay_tones import Houston, route_matches, validate_manifest
    h = Houston(args.rpc_url)
    manifest = json.loads(args.manifest.read_text())
    validate_manifest(manifest, h.rpc("midi.map.get")["midiMap"]["entries"])
    document = {"passed": False, "complete": False, "checks": []}

    def record(row):
        document["checks"].append(row)

    def port(names):
        found = [n for n in names if n == args.port or args.port in n]
        if len(found) != 1:
            raise RuntimeError(f"Expected one MIDI port matching {args.port!r}, found {found}.")
        return found[0]

    try:
        with mido.open_input(port(mido.get_input_names())) as receiver, \
                mido.open_output(port(mido.get_output_names())) as sender:
            document["summary"] = run_suite(h, receiver, sender, mido.Message, manifest["entries"],
                                            route_matches, record)
        document.update(complete=True, passed=True)
        print("MIDI PASS: Off/Receive/Thru, receive channel filter, 32 passthrough boundaries, "
              "100 round trips, 64 generated PC/CC messages.", flush=True)
    except Exception as exc:
        document["error"] = str(exc)
        print(f"MIDI FAIL: {exc}", flush=True)
    finally:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(document, indent=2) + "\n")
    return 0 if document["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
