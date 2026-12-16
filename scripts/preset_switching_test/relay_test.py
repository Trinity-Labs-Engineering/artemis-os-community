#!/usr/bin/env python3
"""Run the exhaustive, MIDI-driven Artemis switching-network test via JACK."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time
from typing import Any

from populate import PRESET_COUNT, ordered_state_codes
from relay_jack import FEED_CHANNELS, JackRelayError, RelayJackClient
from relay_signatures import (
    ComparisonSettings,
    DEFAULT_LOOP_GAINS_DB,
    SIGNATURE_CHANNELS,
    SignatureError,
    compare_documents,
    load_document,
    parse_gains,
    preset_descriptor,
    render_evaluation,
    signature_from_measurement,
    validate_signature_gains,
    write_json_atomic,
    write_signature_csv,
)


VERSION = "1.0"
SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_CONTROL = SCRIPT_DIR / "relay_control.json"
DEFAULT_RESULTS_DIR = SCRIPT_DIR / "results"
DEFAULT_MIDI_PORT = "X18/XR18"
DEFAULT_CAPTURE_PORTS = tuple(f"system:capture_{index}" for index in range(2, 9))
DEFAULT_PLAYBACK_PORTS = tuple(f"system:playback_{index}" for index in range(1, 7))


class RunnerError(RuntimeError):
    pass


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def csv_tuple(raw: str, count: int, label: str) -> tuple[str, ...]:
    values = tuple(value.strip() for value in raw.split(",") if value.strip())
    if len(values) != count:
        raise RunnerError(f"{label} requires exactly {count} comma-separated JACK ports.")
    return values


def measure(client: RelayJackClient, seconds: float) -> dict[str, Any]:
    if seconds <= 0.0:
        raise RunnerError("Measurement duration must be greater than zero.")
    client.reset_meter()
    time.sleep(seconds)
    reading = client.meter_reading()
    return signature_from_measurement(reading.rms, reading.peak, reading.frames)


class ExhaustiveMidiSender:
    def __init__(self, selector: str, channel: int) -> None:
        if not 1 <= channel <= 16:
            raise RunnerError("MIDI channel must be in 1..16.")
        try:
            import mido
        except ImportError as exc:
            raise RunnerError("mido/python-rtmidi are not installed; install requirements.txt") from exc
        available = list(mido.get_output_names())
        matches = [name for name in available if selector.lower() in name.lower()]
        if len(matches) != 1:
            raise RunnerError(
                f"MIDI selector {selector!r} matched {len(matches)} output ports: "
                f"{matches if matches else available}"
            )
        self._mido = mido
        self._port = mido.open_output(matches[0])
        self.channel = channel
        self.name = matches[0]

    def send_preset(self, index: int) -> dict[str, int]:
        descriptor = preset_descriptor(index)["midi"]
        self._port.send(
            self._mido.Message(
                "control_change",
                channel=self.channel - 1,
                control=descriptor["controller"],
                value=descriptor["value"],
            )
        )
        return {"channel": self.channel, **descriptor}

    def close(self) -> None:
        self._port.close()


def base_document(kind: str, gains: tuple[float, ...], args: argparse.Namespace) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "tool_version": VERSION,
        "kind": kind,
        "created_at": now_utc(),
        "complete": False,
        "preset_count": PRESET_COUNT,
        "signature_channels": list(SIGNATURE_CHANNELS),
        "config": {
            "loop_gains_db": list(gains),
            "source_frequency_hz": args.source_frequency,
            "source_amplitude": args.source_amplitude,
            "settle_seconds": args.settle,
            "measurement_seconds": args.measure,
        },
        "entries": [],
    }


def add_entry(document: dict[str, Any], index: int, signature: dict[str, Any], channel: int) -> None:
    entry = preset_descriptor(index)
    entry["midi"] = {"channel": channel, **entry["midi"]}
    entry["signature"] = signature
    document["entries"].append(entry)


def write_document_set(path: Path, document: dict[str, Any]) -> None:
    write_json_atomic(path, document)
    write_signature_csv(path.with_suffix(".csv"), document["entries"])


def progress(index: int, started: float, label: str) -> None:
    completed = index + 1
    elapsed = max(time.monotonic() - started, 1e-6)
    remaining = (PRESET_COUNT - completed) * elapsed / completed
    print(
        f"\r{label}: {completed:3d}/{PRESET_COUNT} ({completed / PRESET_COUNT:6.1%}); "
        f"ETA {remaining:5.0f}s",
        end="",
        flush=True,
    )
    if completed == PRESET_COUNT:
        print()


def generate_control(args: argparse.Namespace) -> int:
    validate_capture_arguments(args)
    gains = parse_gains(args.loop_gains)
    minimum = validate_signature_gains(gains, args.tolerance_db)
    destination = Path(args.output).expanduser().resolve()
    partial = destination.with_name(destination.stem + ".partial.json")
    document = base_document("jack_reference", gains, args)
    document["minimum_signature_separation_db"] = minimum
    print(f"Generating {PRESET_COUNT} deterministic signatures through JACK -> {destination}")
    started = time.monotonic()
    try:
        with RelayJackClient(
            client_name=args.client_name,
            loop_gains_db=gains,
            source_frequency_hz=args.source_frequency,
            source_amplitude=args.source_amplitude,
            reference_mode=True,
        ) as client:
            client.activate()
            document["jack_sample_rate"] = client.sample_rate
            time.sleep(args.warmup)
            for index, state_code in enumerate(ordered_state_codes()):
                client.set_reference_state(state_code)
                time.sleep(args.settle)
                add_entry(document, index, measure(client, args.measure), channel=args.midi_channel)
                if (index + 1) % args.checkpoint_every == 0:
                    write_json_atomic(partial, document)
                progress(index, started, "Control")
            document["jack_xruns"] = client.xrun_count
            if client.xrun_count:
                raise JackRelayError(
                    f"JACK reported {client.xrun_count} xrun(s) while generating the control table."
                )
        document["complete"] = True
        document["finished_at"] = now_utc()
        write_document_set(destination, document)
        partial.unlink(missing_ok=True)
    except KeyboardInterrupt:
        write_json_atomic(partial, document)
        print(f"\nInterrupted; partial control table preserved at {partial}", file=sys.stderr)
        return 130
    print(f"Control table complete. Minimum topology separation: {minimum:g} dB")
    return 0


def _load_control_for_run(path: Path) -> tuple[dict[str, Any], tuple[float, ...]]:
    control = load_document(path)
    if control.get("kind") != "jack_reference" or not control.get("complete"):
        raise RunnerError(f"Control table is not a completed JACK reference: {path}")
    try:
        gains = tuple(float(value) for value in control["config"]["loop_gains_db"])
    except (KeyError, TypeError, ValueError) as exc:
        raise RunnerError("Control table has no valid loop-gain configuration.") from exc
    if len(gains) != 5:
        raise RunnerError("Control table must define five loop gains.")
    return control, gains


def evaluation_settings(args: argparse.Namespace) -> ComparisonSettings:
    return ComparisonSettings(
        tolerance_db=args.tolerance_db,
        silence_threshold_dbfs=args.silence_threshold_dbfs,
        clipping_peak=args.clipping_peak,
    )


def save_evaluation(
    control: dict[str, Any], run_document: dict[str, Any], result_dir: Path, args: argparse.Namespace
) -> dict[str, Any]:
    evaluation = compare_documents(control, run_document, evaluation_settings(args))
    write_json_atomic(result_dir / "evaluation.json", evaluation)
    report = render_evaluation(evaluation, failure_limit=args.report_failure_limit)
    (result_dir / "results.txt").write_text(report, encoding="utf-8")
    print("\n" + report)
    return evaluation


def run_hardware(args: argparse.Namespace) -> int:
    validate_capture_arguments(args)
    control_path = Path(args.control).expanduser().resolve()
    control, gains = _load_control_for_run(control_path)
    validate_signature_gains(gains, args.tolerance_db)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    result_dir = Path(args.results_dir).expanduser().resolve() / f"relay_switching_{stamp}"
    result_dir.mkdir(parents=True, exist_ok=False)
    shutil.copy2(control_path, result_dir / "control.json")
    capture_sources = csv_tuple(args.capture_ports, 7, "--capture-ports")
    playback_destinations = csv_tuple(args.playback_ports, 6, "--playback-ports")
    run_path = result_dir / "run.json"
    document = base_document("hardware_run", gains, args)
    document.update(
        control_file=str(control_path),
        midi={"selector": args.midi_port, "channel": args.midi_channel},
        jack_routing={
            "capture_sources": list(capture_sources),
            "capture_destinations": list(SIGNATURE_CHANNELS),
            "feed_sources": list(FEED_CHANNELS),
            "playback_destinations": list(playback_destinations),
            "auto_connected": not args.no_auto_connect,
        },
    )
    sender: ExhaustiveMidiSender | None = None
    interrupted = False
    started = time.monotonic()
    print(f"Results: {result_dir}")
    try:
        with RelayJackClient(
            client_name=args.client_name,
            loop_gains_db=gains,
            source_frequency_hz=args.source_frequency,
            source_amplitude=args.source_amplitude,
            reference_mode=False,
        ) as client:
            client.activate()
            document["jack_sample_rate"] = client.sample_rate
            document["jack_ports"] = {
                "capture": list(client.capture_port_names),
                "feed": list(client.feed_port_names),
            }
            if args.no_auto_connect:
                print("Automatic JACK routing disabled. Connect these ports in qjackctl:")
                for source, destination in zip(capture_sources, client.capture_port_names, strict=True):
                    print(f"  {source} -> {destination}")
                for source, destination in zip(client.feed_port_names, playback_destinations, strict=True):
                    print(f"  {source} -> {destination}")
                if args.connect_wait:
                    print(f"Waiting {args.connect_wait:g}s for manual connections ...")
                    time.sleep(args.connect_wait)
            else:
                client.connect_physical_ports(capture_sources, playback_destinations)
                print("Configured all 13 JACK connections for the XR18/Artemis bench.")
            sender = ExhaustiveMidiSender(args.midi_port, args.midi_channel)
            document["midi"]["resolved_port"] = sender.name
            time.sleep(args.warmup)
            for index in range(PRESET_COUNT):
                sent = sender.send_preset(index)
                time.sleep(args.settle)
                signature = measure(client, args.measure)
                add_entry(document, index, signature, channel=args.midi_channel)
                document["entries"][-1]["midi"] = sent
                if (index + 1) % args.checkpoint_every == 0:
                    write_document_set(run_path, document)
                progress(index, started, "Hardware")
            document["jack_xruns"] = client.xrun_count
        document["complete"] = True
    except KeyboardInterrupt:
        interrupted = True
        print("\nInterrupted; preserving all signatures captured so far.", file=sys.stderr)
    finally:
        if sender is not None:
            sender.close()
        document["finished_at"] = now_utc()
        document["elapsed_seconds"] = time.monotonic() - started
        write_document_set(run_path, document)

    if interrupted:
        return 130
    evaluation = save_evaluation(control, document, result_dir, args)
    return 0 if evaluation["passed"] else 1


def evaluate_existing(args: argparse.Namespace) -> int:
    control, gains = _load_control_for_run(Path(args.control).expanduser().resolve())
    validate_signature_gains(gains, args.tolerance_db)
    run_document = load_document(Path(args.run_file).expanduser().resolve())
    output_dir = Path(args.output_dir).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    evaluation = save_evaluation(control, run_document, output_dir, args)
    return 0 if evaluation["passed"] else 1


def list_ports(_args: argparse.Namespace) -> int:
    executable = shutil.which("jack_lsp")
    if executable:
        completed = subprocess.run([executable, "-tp"], check=False, text=True)
        if completed.returncode != 0:
            print("jack_lsp could not query the JACK server.", file=sys.stderr)
    else:
        print("jack_lsp is not installed; JACK audio ports cannot be listed.", file=sys.stderr)
    try:
        import mido

        print("\nMIDI output ports:")
        for name in mido.get_output_names():
            print(f"  {name}")
    except Exception as exc:
        print(f"\nMIDI output ports unavailable: {exc}", file=sys.stderr)
    return 0


def serve(args: argparse.Namespace) -> int:
    gains = parse_gains(args.loop_gains)
    capture_sources = csv_tuple(args.capture_ports, 7, "--capture-ports")
    playback_destinations = csv_tuple(args.playback_ports, 6, "--playback-ports")
    stop = False

    def request_stop(_number: int, _frame: object) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    with RelayJackClient(
        client_name=args.client_name,
        loop_gains_db=gains,
        source_frequency_hz=args.source_frequency,
        source_amplitude=args.source_amplitude,
        reference_mode=False,
    ) as client:
        client.activate()
        if not args.no_auto_connect:
            client.connect_physical_ports(capture_sources, playback_destinations)
        print(f"JACK client {args.client_name!r} is active. Ctrl-C stops it.")
        for source, destination in zip(capture_sources, client.capture_port_names, strict=True):
            print(f"  {source} -> {destination}")
        for source, destination in zip(client.feed_port_names, playback_destinations, strict=True):
            print(f"  {source} -> {destination}")
        while not stop and client.running:
            time.sleep(0.25)
        if client.callback_error:
            raise JackRelayError(client.callback_error)
    return 0


def validate_capture_arguments(args: argparse.Namespace) -> None:
    if args.warmup < 0.0 or args.settle < 0.0 or args.measure <= 0.0:
        raise RunnerError("Warmup/settle must be non-negative and measurement must be positive.")
    if args.checkpoint_every <= 0:
        raise RunnerError("--checkpoint-every must be greater than zero.")
    if not 1 <= args.midi_channel <= 16:
        raise RunnerError("MIDI channel must be in 1..16.")


def add_signal_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--client-name", default="artemis_relay_test")
    parser.add_argument("--source-frequency", type=float, default=400.0)
    parser.add_argument("--source-amplitude", type=float, default=0.5)


def add_timing_options(parser: argparse.ArgumentParser, *, reference: bool) -> None:
    parser.add_argument("--warmup", type=float, default=0.25)
    parser.add_argument("--settle", type=float, default=0.01 if reference else 0.25)
    parser.add_argument("--measure", type=float, default=0.05 if reference else 0.20)
    parser.add_argument("--checkpoint-every", type=int, default=10)


def add_evaluation_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--tolerance-db", type=float, default=0.45)
    parser.add_argument("--silence-threshold-dbfs", type=float, default=-60.0)
    parser.add_argument("--clipping-peak", type=float, default=0.98)
    parser.add_argument("--report-failure-limit", type=int, default=50)


def add_routing_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--capture-ports",
        default=",".join(DEFAULT_CAPTURE_PORTS),
        help="Seven JACK sources for L1..L5 Send, Output 1, Output 2.",
    )
    parser.add_argument(
        "--playback-ports",
        default=",".join(DEFAULT_PLAYBACK_PORTS),
        help="Six JACK destinations routed by the XR18 to Input 1 and L1..L5 Return.",
    )
    parser.add_argument("--no-auto-connect", action="store_true")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("list-ports", help="List JACK and MIDI ports.")

    control = subparsers.add_parser(
        "generate-control", help="Generate all 647 expected signatures inside JACK."
    )
    control.add_argument("--output", default=str(DEFAULT_CONTROL))
    control.add_argument("--loop-gains", default=",".join(map(str, DEFAULT_LOOP_GAINS_DB)))
    control.add_argument("--midi-channel", type=int, default=1)
    add_signal_options(control)
    add_timing_options(control, reference=True)
    add_evaluation_options(control)

    run = subparsers.add_parser("run", help="Load all presets by MIDI and evaluate the hardware.")
    run.add_argument("--control", default=str(DEFAULT_CONTROL))
    run.add_argument("--results-dir", default=str(DEFAULT_RESULTS_DIR))
    run.add_argument("--midi-port", default=DEFAULT_MIDI_PORT)
    run.add_argument("--midi-channel", type=int, default=1)
    run.add_argument("--connect-wait", type=float, default=10.0)
    add_signal_options(run)
    add_timing_options(run, reference=False)
    add_evaluation_options(run)
    add_routing_options(run)

    evaluate = subparsers.add_parser("evaluate", help="Re-evaluate a saved run.")
    evaluate.add_argument("--control", default=str(DEFAULT_CONTROL))
    evaluate.add_argument("--run-file", required=True)
    evaluate.add_argument("--output-dir", required=True)
    add_evaluation_options(evaluate)

    plugin = subparsers.add_parser("serve", help="Run and configure only the JACK gain client.")
    plugin.add_argument("--loop-gains", default=",".join(map(str, DEFAULT_LOOP_GAINS_DB)))
    add_signal_options(plugin)
    add_routing_options(plugin)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "list-ports":
            return list_ports(args)
        if args.command == "generate-control":
            return generate_control(args)
        if args.command == "run":
            return run_hardware(args)
        if args.command == "evaluate":
            return evaluate_existing(args)
        if args.command == "serve":
            return serve(args)
        parser.error(f"Unknown command: {args.command}")
    except (JackRelayError, RunnerError, SignatureError, OSError, ValueError) as exc:
        print(f"relay_test.py: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
