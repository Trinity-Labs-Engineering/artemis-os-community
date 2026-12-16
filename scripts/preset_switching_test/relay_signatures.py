"""Relay-topology signature modelling, persistence, and comparison.

The five loop-send taps make loop order observable.  The two final output
channels identify which ordered chain is on Bus A and which is on Bus B.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
import json
import math
from pathlib import Path
import tempfile
from typing import Any, Iterable

from populate import PRESET_COUNT, _decode_state_code, midi_address, ordered_state_codes


SIGNATURE_CHANNELS = (
    "l1_send",
    "l2_send",
    "l3_send",
    "l4_send",
    "l5_send",
    "output_1",
    "output_2",
)
LOOP_CHANNELS = SIGNATURE_CHANNELS[:5]
OUTPUT_CHANNELS = SIGNATURE_CHANNELS[5:]
STATE_CODES = tuple(ordered_state_codes())

# Binary-weighted attenuation gives every predecessor set a distinct level,
# never increases level toward clipping, and leaves the worst case at -31 dB
# relative to the source.
DEFAULT_LOOP_GAINS_DB = (-1.0, -2.0, -4.0, -8.0, -16.0)


class SignatureError(RuntimeError):
    pass


@dataclass(frozen=True)
class ComparisonSettings:
    tolerance_db: float = 0.45
    silence_threshold_dbfs: float = -60.0
    clipping_peak: float = 0.98


def parse_gains(raw: str) -> tuple[float, ...]:
    try:
        gains = tuple(float(value.strip()) for value in raw.split(","))
    except ValueError as exc:
        raise SignatureError("Loop gains must be five comma-separated numbers in dB.") from exc
    if len(gains) != 5 or any(not math.isfinite(value) for value in gains):
        raise SignatureError("Loop gains must be five finite comma-separated numbers in dB.")
    if sum(max(value, 0.0) for value in gains) > 12.0:
        raise SignatureError("The combined positive loop gain must not exceed 12 dB.")
    return gains


def preset_descriptor(index: int) -> dict[str, Any]:
    if not 0 <= index < PRESET_COUNT:
        raise SignatureError(f"Preset index must be in 0..{PRESET_COUNT - 1}.")
    controller_text, value_text = midi_address(index).split(",", 1)
    return {
        "preset": index,
        "name": f"{index:03d}",
        "state_code": STATE_CODES[index],
        "midi": {"controller": int(controller_text), "value": int(value_text)},
    }


def relative_signature_db(
    state_code: str,
    gains_db: tuple[float, ...] = DEFAULT_LOOP_GAINS_DB,
) -> dict[str, float | None]:
    """Return each tap/output level relative to the common source level."""
    if len(gains_db) != 5:
        raise SignatureError("Exactly five loop gains are required.")
    bus_a, bus_b = _decode_state_code(state_code)
    levels: dict[str, float | None] = {channel: None for channel in LOOP_CHANNELS}

    def route_bus(order: list[int]) -> float:
        level = 0.0
        for loop_id in order:
            levels[f"l{loop_id}_send"] = level
            level += gains_db[loop_id - 1]
        return level

    levels["output_1"] = route_bus(bus_a)
    levels["output_2"] = route_bus(bus_b)
    return levels


def signature_separation_db(
    first: dict[str, float | None], second: dict[str, float | None]
) -> float:
    """L-infinity distance, treating signal/silence disagreement as infinite."""
    differences: list[float] = []
    for channel in SIGNATURE_CHANNELS:
        left, right = first[channel], second[channel]
        if (left is None) != (right is None):
            return math.inf
        if left is not None and right is not None:
            differences.append(abs(left - right))
    return max(differences, default=0.0)


def minimum_signature_separation_db(gains_db: tuple[float, ...]) -> float:
    signatures = [relative_signature_db(code, gains_db) for code in STATE_CODES]
    minimum = math.inf
    for index, signature in enumerate(signatures):
        for earlier in signatures[:index]:
            minimum = min(minimum, signature_separation_db(signature, earlier))
    return minimum


def validate_signature_gains(gains_db: tuple[float, ...], tolerance_db: float) -> float:
    if tolerance_db <= 0.0 or not math.isfinite(tolerance_db):
        raise SignatureError("Signature tolerance must be a positive finite dB value.")
    minimum = minimum_signature_separation_db(gains_db)
    if not math.isfinite(minimum) or minimum <= 0.0:
        raise SignatureError("The configured gains do not produce 647 unique signatures.")
    if tolerance_db * 2.0 >= minimum:
        raise SignatureError(
            f"Tolerance {tolerance_db:g} dB is too wide for the {minimum:g} dB minimum "
            "signature separation; it must be less than half the separation."
        )
    return minimum


def dbfs(rms: float) -> float | None:
    if not math.isfinite(rms) or rms < 0.0:
        raise SignatureError(f"Invalid RMS value: {rms!r}")
    if rms <= 1e-12:
        return None
    return 20.0 * math.log10(rms)


def signature_from_measurement(
    rms: Iterable[float], peak: Iterable[float], frames: int
) -> dict[str, Any]:
    rms_values = tuple(float(value) for value in rms)
    peak_values = tuple(float(value) for value in peak)
    if len(rms_values) != len(SIGNATURE_CHANNELS) or len(peak_values) != len(
        SIGNATURE_CHANNELS
    ):
        raise SignatureError("A relay signature must contain exactly seven channels.")
    return {
        "frames": int(frames),
        "channels": {
            channel: {
                "rms": rms_values[index],
                "dbfs": dbfs(rms_values[index]),
                "peak": peak_values[index],
            }
            for index, channel in enumerate(SIGNATURE_CHANNELS)
        },
    }


def write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", prefix=f".{path.name}.", suffix=".tmp", dir=path.parent, delete=False
    ) as stream:
        temporary = Path(stream.name)
        json.dump(payload, stream, indent=2, allow_nan=False)
        stream.write("\n")
    temporary.replace(path)


def load_document(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SignatureError(f"Cannot read {path}: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("entries"), list):
        raise SignatureError(f"{path} is not a relay signature document.")
    return payload


def write_signature_csv(path: Path, entries: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = ["preset", "name", "state_code", "midi_controller", "midi_value"]
    fields.extend(f"{channel}_dbfs" for channel in SIGNATURE_CHANNELS)
    fields.extend(f"{channel}_peak" for channel in SIGNATURE_CHANNELS)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for entry in entries:
            row: dict[str, Any] = {
                "preset": entry["preset"],
                "name": entry["name"],
                "state_code": entry["state_code"],
                "midi_controller": entry["midi"]["controller"],
                "midi_value": entry["midi"]["value"],
            }
            channels = entry["signature"]["channels"]
            for channel in SIGNATURE_CHANNELS:
                row[f"{channel}_dbfs"] = channels[channel]["dbfs"]
                row[f"{channel}_peak"] = channels[channel]["peak"]
            writer.writerow(row)


def _entry_map(document: dict[str, Any], label: str) -> dict[int, dict[str, Any]]:
    entries: dict[int, dict[str, Any]] = {}
    for row in document.get("entries", []):
        if not isinstance(row, dict):
            raise SignatureError(f"{label} contains a non-object entry.")
        try:
            index = int(row["preset"])
        except (KeyError, TypeError, ValueError) as exc:
            raise SignatureError(f"{label} contains an entry without a valid preset index.") from exc
        if index in entries:
            raise SignatureError(f"{label} contains preset {index:03d} more than once.")
        entries[index] = row
    return entries


def _channel_db(entry: dict[str, Any], channel: str) -> float | None:
    try:
        value = entry["signature"]["channels"][channel]["dbfs"]
    except (KeyError, TypeError) as exc:
        raise SignatureError(
            f"Preset {entry.get('preset', '?')} is missing signature channel {channel}."
        ) from exc
    if value is None:
        return None
    parsed = float(value)
    if not math.isfinite(parsed):
        raise SignatureError("Signature dBFS values must be finite or null.")
    return parsed


def _channel_peak(entry: dict[str, Any], channel: str) -> float:
    try:
        return float(entry["signature"]["channels"][channel]["peak"])
    except (KeyError, TypeError, ValueError) as exc:
        raise SignatureError(
            f"Preset {entry.get('preset', '?')} is missing peak data for {channel}."
        ) from exc


def _calibration_anchor(state_code: str, channel: str) -> bool:
    bus_a, bus_b = _decode_state_code(state_code)
    if channel in LOOP_CHANNELS:
        loop_id = int(channel[1])
        return (bool(bus_a) and bus_a[0] == loop_id) or (bool(bus_b) and bus_b[0] == loop_id)
    if channel == "output_1":
        return not bus_a
    if channel == "output_2":
        return not bus_b
    return False


def compare_documents(
    control: dict[str, Any],
    run: dict[str, Any],
    settings: ComparisonSettings,
) -> dict[str, Any]:
    """Compare a complete hardware run after removing fixed channel offsets."""
    if not math.isfinite(settings.tolerance_db) or settings.tolerance_db <= 0.0:
        raise SignatureError("Signature tolerance must be a positive finite dB value.")
    if not math.isfinite(settings.silence_threshold_dbfs) or settings.silence_threshold_dbfs >= 0.0:
        raise SignatureError("Silence threshold must be below 0 dBFS.")
    if not math.isfinite(settings.clipping_peak) or not 0.0 < settings.clipping_peak <= 1.0:
        raise SignatureError("Clipping peak must be greater than 0 and no more than 1.")
    control_entries = _entry_map(control, "Control table")
    run_entries = _entry_map(run, "Run")
    expected_indexes = set(range(PRESET_COUNT))
    missing_control = sorted(expected_indexes - set(control_entries))
    missing_run = sorted(expected_indexes - set(run_entries))
    extra_run = sorted(set(run_entries) - expected_indexes)

    offsets: dict[str, float] = {}
    calibration_counts: dict[str, int] = {}
    calibration_errors: list[str] = []
    for channel in SIGNATURE_CHANNELS:
        deltas: list[float] = []
        for index in sorted(expected_indexes & set(control_entries) & set(run_entries)):
            expected = control_entries[index]
            actual = run_entries[index]
            state_code = str(expected.get("state_code", ""))
            if not _calibration_anchor(state_code, channel):
                continue
            expected_db = _channel_db(expected, channel)
            actual_db = _channel_db(actual, channel)
            if expected_db is None or actual_db is None:
                continue
            if actual_db <= settings.silence_threshold_dbfs:
                continue
            deltas.append(actual_db - expected_db)
        if not deltas:
            calibration_errors.append(f"No audible unity-level calibration anchors for {channel}.")
            offsets[channel] = 0.0
            calibration_counts[channel] = 0
            continue
        ordered = sorted(deltas)
        middle = len(ordered) // 2
        offsets[channel] = (
            ordered[middle]
            if len(ordered) % 2
            else (ordered[middle - 1] + ordered[middle]) / 2.0
        )
        calibration_counts[channel] = len(deltas)

    failures: list[dict[str, Any]] = []
    preset_results: list[dict[str, Any]] = []
    passed_presets = 0
    for index in sorted(expected_indexes & set(control_entries) & set(run_entries)):
        expected = control_entries[index]
        actual = run_entries[index]
        reasons: list[str] = []
        channel_results: dict[str, Any] = {}
        if expected.get("state_code") != actual.get("state_code"):
            reasons.append(
                f"state metadata mismatch: expected {expected.get('state_code')}, "
                f"recorded {actual.get('state_code')}"
            )
        authoritative = preset_descriptor(index)
        if expected.get("state_code") != authoritative["state_code"]:
            reasons.append(
                f"control state metadata is not authoritative: {expected.get('state_code')}"
            )
        actual_midi = actual.get("midi") if isinstance(actual.get("midi"), dict) else {}
        expected_midi = authoritative["midi"]
        if (
            actual_midi.get("controller") != expected_midi["controller"]
            or actual_midi.get("value") != expected_midi["value"]
        ):
            reasons.append(
                "MIDI metadata mismatch: expected "
                f"CC {expected_midi['controller']} {expected_midi['value']}, recorded "
                f"CC {actual_midi.get('controller')} {actual_midi.get('value')}"
            )
        for channel in SIGNATURE_CHANNELS:
            expected_db = _channel_db(expected, channel)
            actual_db = _channel_db(actual, channel)
            peak = _channel_peak(actual, channel)
            result: dict[str, Any] = {
                "expected_dbfs": expected_db,
                "actual_dbfs": actual_db,
                "offset_db": offsets[channel],
                "peak": peak,
                "pass": True,
            }
            if peak >= settings.clipping_peak:
                result["pass"] = False
                result["reason"] = f"clipped ({peak:.4f} peak)"
            elif expected_db is None:
                if actual_db is not None and actual_db > settings.silence_threshold_dbfs:
                    result["pass"] = False
                    result["reason"] = f"unexpected signal at {actual_db:.2f} dBFS"
            elif actual_db is None or actual_db <= settings.silence_threshold_dbfs:
                result["pass"] = False
                result["reason"] = "expected signal is silent"
            else:
                normalised = actual_db - offsets[channel]
                difference = normalised - expected_db
                result.update(normalised_dbfs=normalised, difference_db=difference)
                if abs(difference) > settings.tolerance_db:
                    result["pass"] = False
                    result["reason"] = f"level differs by {difference:+.2f} dB"
            if not result["pass"]:
                reasons.append(f"{channel}: {result['reason']}")
            channel_results[channel] = result
        preset_result = {
            "preset": index,
            "name": expected.get("name", f"{index:03d}"),
            "state_code": expected.get("state_code"),
            "passed": not reasons,
            "reasons": reasons,
            "channels": channel_results,
        }
        preset_results.append(preset_result)
        if reasons:
            failures.append(preset_result)
        else:
            passed_presets += 1

    infrastructure_errors = list(calibration_errors)
    if not control.get("complete"):
        infrastructure_errors.append("Control table is marked incomplete.")
    if not run.get("complete"):
        infrastructure_errors.append("Hardware run is marked incomplete.")
    try:
        control_xruns = int(control.get("jack_xruns", 0))
    except (TypeError, ValueError) as exc:
        raise SignatureError("Control jack_xruns must be an integer.") from exc
    if control_xruns:
        infrastructure_errors.append(
            f"Control generation reported {control_xruns} JACK xrun(s)."
        )
    try:
        xrun_count = int(run.get("jack_xruns", 0))
    except (TypeError, ValueError) as exc:
        raise SignatureError("Run jack_xruns must be an integer.") from exc
    if xrun_count:
        infrastructure_errors.append(
            f"JACK reported {xrun_count} xrun(s); captured signatures are not trustworthy."
        )
    if missing_control:
        infrastructure_errors.append(f"Control table is missing {len(missing_control)} presets.")
    if missing_run:
        infrastructure_errors.append(f"Run is incomplete: {len(missing_run)} presets are missing.")
    if extra_run:
        infrastructure_errors.append(f"Run contains {len(extra_run)} out-of-range presets.")
    passed = not infrastructure_errors and not failures and passed_presets == PRESET_COUNT
    return {
        "schema_version": 1,
        "passed": passed,
        "settings": {
            "tolerance_db": settings.tolerance_db,
            "silence_threshold_dbfs": settings.silence_threshold_dbfs,
            "clipping_peak": settings.clipping_peak,
        },
        "channel_offsets_db": offsets,
        "calibration_anchor_counts": calibration_counts,
        "tested_presets": len(expected_indexes & set(control_entries) & set(run_entries)),
        "passed_presets": passed_presets,
        "failed_presets": len(failures),
        "infrastructure_errors": infrastructure_errors,
        "missing_run_presets": missing_run,
        "jack_xruns": xrun_count,
        "presets": preset_results,
        "failures": failures,
    }


def render_evaluation(evaluation: dict[str, Any], *, failure_limit: int = 50) -> str:
    result = "PASS" if evaluation["passed"] else "FAIL"
    lines = [
        f"Artemis exhaustive relay switching test: {result}",
        f"Presets: {evaluation['passed_presets']} passed, "
        f"{evaluation['failed_presets']} failed, {evaluation['tested_presets']} measured",
        "Channel calibration offsets (hardware minus JACK control):",
    ]
    for channel in SIGNATURE_CHANNELS:
        lines.append(
            f"  {channel}: {evaluation['channel_offsets_db'][channel]:+.3f} dB "
            f"from {evaluation['calibration_anchor_counts'][channel]} anchors"
        )
    if evaluation["infrastructure_errors"]:
        lines.append("Infrastructure errors:")
        lines.extend(f"  - {message}" for message in evaluation["infrastructure_errors"])
    failures = evaluation["failures"]
    if failures:
        lines.append(f"Relay-state failures (showing {min(len(failures), failure_limit)}):")
        for failure in failures[:failure_limit]:
            lines.append(
                f"  {failure['name']} [{failure['state_code']}]: " + "; ".join(failure["reasons"])
            )
        if len(failures) > failure_limit:
            lines.append(f"  ... {len(failures) - failure_limit} more; see evaluation.json")
    return "\n".join(lines) + "\n"
