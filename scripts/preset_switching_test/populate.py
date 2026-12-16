#!/usr/bin/env python3
"""Populate Houston with one MIDI-loadable preset per Artemis relay topology."""

from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime
from itertools import permutations
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any


PRESET_COUNT = 647
PRESET_COLORS = ("#E63946", "#F15025", "#00C46E", "#0EA5E9", "#826AED")
DEFAULT_DATA_ROOT = Path("/data/artemis/houston/data")

SCRIPT_DIR = Path(__file__).resolve().parent
# preset_switching_test lives below scripts/ in the repository layout.
REPO_ROOT = SCRIPT_DIR.parents[1]
HOUSTON_ROOT = REPO_ROOT / "src" / "houston"
if str(HOUSTON_ROOT) not in sys.path:
    sys.path.insert(0, str(HOUSTON_ROOT))

from backend.midi_map import load_or_generate_midi_map  # noqa: E402
from models.objects.base.firmware import Firmware  # noqa: E402
from models.objects.base.route_contract import route_slot_code_map  # noqa: E402


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot read template JSON {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise RuntimeError(f"Template must contain a JSON object: {path}")
    return payload


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> bool:
    text = json.dumps(payload, indent=4, ensure_ascii=False) + "\n"
    try:
        if path.read_text(encoding="utf-8") == text:
            return False
    except OSError:
        pass

    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(text)
        temporary_path.replace(path)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise
    return True


def _decode_state_code(state_code: str) -> tuple[list[int], list[int]]:
    if len(state_code) != 8 or any(character not in "012345" for character in state_code):
        raise ValueError(f"Invalid Artemis route state code: {state_code!r}")
    bus_a = [int(character) for character in state_code[:5] if character != "0"]
    bus_b = [int(character) for character in state_code[5:] if character != "0"]
    if len(set(bus_a + bus_b)) != len(bus_a) + len(bus_b):
        raise ValueError(f"Route state assigns a loop more than once: {state_code}")
    return bus_a, bus_b


def _human_state_sort_key(state_code: str) -> tuple[Any, ...]:
    """Put simple Bus A states first while retaining deterministic coverage."""
    bus_a, bus_b = _decode_state_code(state_code)
    return (
        len(bus_a) + len(bus_b),
        len(bus_b),
        tuple(bus_a),
        tuple(bus_b),
        state_code,
    )


def ordered_state_codes() -> list[str]:
    """Return all firmware topologies in human-oriented preset order.

    Firmware slot ordering is deliberately not reused as preset ordering:
    preset 000 is all bypassed and preset 001 is L1 active on Bus A, matching
    the two hand-created QC presets. Each state still resolves to its actual
    firmware route-slot index when its firmware payload is built.
    """
    mapping = route_slot_code_map()
    # Independent oracle: L1..L3 can occupy either bus; L4/L5 are A-only.
    expected = set()
    for count in range(6):
        for order in permutations(range(1, 6), count):
            for split in range(count + 1):
                a, b = order[:split], order[split:]
                if len(b) <= 3 and all(loop <= 3 for loop in b):
                    expected.add("".join(map(str, a)).ljust(5, "0") + "".join(map(str, b)).ljust(3, "0"))
    if set(mapping.values()) != expected:
        raise RuntimeError("Firmware table does not match the independently enumerated physical routings")
    codes = sorted(mapping.values(), key=_human_state_sort_key)
    if len(codes) != PRESET_COUNT or len(set(codes)) != PRESET_COUNT:
        raise RuntimeError(f"Expected {PRESET_COUNT} unique firmware states, got {len(codes)}")
    if codes[:2] != ["00000000", "10000000"]:
        raise RuntimeError(f"Unexpected initial QC state order: {codes[:2]}")
    return codes


def midi_address(index: int) -> str:
    if not 0 <= index < PRESET_COUNT:
        raise ValueError(f"Preset index must be in 0..{PRESET_COUNT - 1}")
    return f"{1 + (index // 128)},{index % 128}"


def _firmware_payload(
    *,
    name: str,
    state_code: str,
    path: Path,
    timestamp: str,
) -> dict[str, Any]:
    bus_a, bus_b = _decode_state_code(state_code)
    active = set(bus_a + bus_b)
    firmware = Firmware(
        name=f"{name} Firmware",
        creation_time=timestamp,
        last_save_time=timestamp,
        path=str(path),
        bus_a_input=1,
        bus_b_input=1,
        bus_a_output=1,
        bus_b_output=2,
        output_base_pair="BUSA/BUSB",
        v1_bypass=True,
        v2_bypass=True,
        virtual_route=(0, 0),
        bus_a_slots=bus_a,
        bus_b_slots=bus_b,
        preserve_existing_order=False,
        loop_bypass={str(loop_id): loop_id not in active for loop_id in range(1, 6)},
        global_mute=False,
        bus_b_phase_invert=False,
        loop_6_bypass=False,
        loop_7_bypass=False,
    )
    payload = firmware.to_dict()
    if payload["state_code"] != state_code:
        raise RuntimeError(
            f"Houston encoded preset {name} as {payload['state_code']}, expected {state_code}"
        )
    return payload


def _real_config_payload(
    *,
    name: str,
    state_code: str,
    path: Path,
    template: dict[str, Any],
) -> dict[str, Any]:
    bus_a, bus_b = _decode_state_code(state_code)
    assignments: list[dict[str, Any]] = []
    next_inactive_bus_a_slot = len(bus_a)
    for loop_id in range(1, 6):
        if loop_id in bus_a:
            bus = "A"
            slot = bus_a.index(loop_id)
            enabled = True
        elif loop_id in bus_b:
            bus = "B"
            slot = bus_b.index(loop_id)
            enabled = True
        else:
            bus = "A"
            slot = next_inactive_bus_a_slot
            next_inactive_bus_a_slot += 1
            enabled = False
        assignments.append(
            {
                "pedal": loop_id - 1,
                "loop": f"L{loop_id}",
                "bus": bus,
                "slot": slot,
                "enabled": enabled,
            }
        )

    payload = deepcopy(template)
    references = payload.get("data")
    if not isinstance(references, list) or len(references) != 5:
        raise RuntimeError("000 real-config.json must reference exactly L1..L5 in data order")
    payload.update(
        {
            "name": f"{name} Real Config",
            "type": "RealConfig",
            "path": str(path),
            "schema_version": "2.0",
            "assignments": assignments,
        }
    )
    return payload


def _mixer_payload(
    *, name: str, path: Path, timestamp: str, template: dict[str, Any]
) -> dict[str, Any]:
    payload = deepcopy(template)
    payload.update(
        {
            "name": f"{name} Mixer",
            "creation_time": timestamp,
            "last_save_time": timestamp,
            "type": "Mixer",
            "path": str(path),
        }
    )
    return payload


def _preset_payload(
    *,
    index: int,
    path: Path,
    timestamp: str,
    template: dict[str, Any],
    state_code: str,
) -> dict[str, Any]:
    name = f"{index:03d}"
    bus_a, bus_b = _decode_state_code(state_code)
    active = set(bus_a + bus_b)
    payload = deepcopy(template)
    metadata = deepcopy(payload.get("metadata")) if isinstance(payload.get("metadata"), dict) else {}
    ui_state = deepcopy(metadata.get("ui_state")) if isinstance(metadata.get("ui_state"), dict) else {}
    ui_state.update(
        {
            "path_b_mode": "parallel",
            "buses_swapped": False,
            "l1_hardware_enabled": 1 in active,
            "fixed_loops_stereo": False,
            "virtual_loop_positions": {"1": None, "2": None},
            "virtual_loop_1_enabled": False,
            "virtual_loop_2_enabled": False,
            "control_outputs": {"1": False, "2": False},
        }
    )
    ui_state.pop("virtual_slot_pos", None)
    metadata["ui_state"] = ui_state
    metadata["qc_fixture"] = "relay_coverage_v2"
    metadata["expected_state_code"] = state_code
    payload.update(
        {
            "name": name,
            "id": name,
            "creation_time": timestamp,
            "last_save_time": timestamp,
            "type": "Preset",
            "path": str(path),
            "relative_path": f"{name}/preset.json",
            "color": PRESET_COLORS[index % len(PRESET_COLORS)],
            "schema_version": "2.0",
            "tags": ["Relay QC"],
            "virtual_route": {"v1": 0, "v2": 0},
            "data": ["mixer.json", "real-config.json", "fw/firmware.json"],
            "midi": {"midi_address": midi_address(index), "midi_out": []},
            "metadata": metadata,
        }
    )
    return payload


def build_preset_documents(
    data_root: Path,
    *,
    timestamp: str,
    preset_template: dict[str, Any],
    real_config_template: dict[str, Any],
    mixer_template: dict[str, Any],
) -> list[dict[Path, dict[str, Any]]]:
    documents: list[dict[Path, dict[str, Any]]] = []
    route_slots_seen: set[int] = set()
    for index, state_code in enumerate(ordered_state_codes()):
        name = f"{index:03d}"
        bundle = data_root / "presets" / name
        preset_path = bundle / "preset.json"
        firmware_path = bundle / "fw" / "firmware.json"
        firmware_payload = _firmware_payload(
            name=name,
            state_code=state_code,
            path=firmware_path,
            timestamp=timestamp,
        )
        route_slots = int(firmware_payload["route_slots"])
        if route_slots in route_slots_seen:
            raise RuntimeError(f"Duplicate firmware route slot {route_slots} at preset {name}")
        route_slots_seen.add(route_slots)
        documents.append(
            {
                preset_path: _preset_payload(
                    index=index,
                    path=preset_path,
                    timestamp=timestamp,
                    template=preset_template,
                    state_code=state_code,
                ),
                bundle / "real-config.json": _real_config_payload(
                    name=name,
                    state_code=state_code,
                    path=bundle / "real-config.json",
                    template=real_config_template,
                ),
                bundle / "mixer.json": _mixer_payload(
                    name=name,
                    path=bundle / "mixer.json",
                    timestamp=timestamp,
                    template=mixer_template,
                ),
                firmware_path: firmware_payload,
            }
        )
    if route_slots_seen != set(range(1, PRESET_COUNT + 1)):
        raise RuntimeError("Generated presets do not cover every firmware route slot exactly once")
    return documents


def _validate_midi_map(result: dict[str, Any], data_root: Path) -> list[dict[str, Any]]:
    """Use Houston's actual creation-order allocation, not assumed CC offsets."""
    by_path = {entry.get("targetPath"): entry for entry in result.get("entries", [])
               if entry.get("targetType") == "preset"}
    rows = []
    for index, code in enumerate(ordered_state_codes()):
        path = str(data_root / "presets" / f"{index:03d}" / "preset.json")
        entry = by_path.get(path)
        if entry is None:
            raise RuntimeError(f"Generated preset missing from MIDI map: {path}")
        rows.append({"preset": index, "name": f"{index:03d}", "state_code": code,
                     "path": path, "midi": {"controller": entry["controller"], "value": entry["value"]}})
    if len({(r["midi"]["controller"], r["midi"]["value"]) for r in rows}) != PRESET_COUNT:
        raise RuntimeError("Generated presets do not have unique MIDI addresses")
    return rows


def populate(data_root: Path, *, dry_run: bool = False) -> tuple[int, int]:
    data_root = data_root.expanduser().resolve()
    # Fresh boards need no hand-made 000 preset. Use the existing shared L1..L5
    # definitions and a deterministic unity mixer, with no inherited DSP/MIDI.
    for loop in range(1, 6):
        if not (data_root / "real-pedals" / f"l{loop}.json").is_file():
            raise RuntimeError(f"Missing shared physical pedal definition: real-pedals/l{loop}.json")
    existing_zero = data_root / "presets" / "000" / "preset.json"
    old = _read_json(existing_zero) if existing_zero.exists() else {}
    timestamp = str(old.get("creation_time") or datetime.now().strftime("%H:%M_%d-%m-%Y"))
    existing_addresses = {}
    for index in range(PRESET_COUNT):
        path = data_root / "presets" / f"{index:03d}" / "preset.json"
        if path.exists():
            payload = _read_json(path)
            if payload.get("metadata", {}).get("qc_fixture") != "relay_coverage_v2":
                raise RuntimeError(f"Refusing to overwrite an unmarked existing preset: {path}")
            existing_addresses[path] = payload.get("midi", {}).get("midi_address")
    documents = build_preset_documents(
        data_root, timestamp=timestamp, preset_template={},
        real_config_template={"data": [f"../../real-pedals/l{i}.json" for i in range(1, 6)]},
        mixer_template={"schema_version": "2.0", "data": [[100] * 6, 0]},
    )
    if dry_run:
        return len(documents), 0
    updated_files = 0
    for bundle in documents:
        for path, payload in bundle.items():
            if existing_addresses.get(path):
                payload["midi"]["midi_address"] = existing_addresses[path]
            updated_files += int(_write_json_atomic(path, payload))
    midi_result = load_or_generate_midi_map(data_root)
    manifest = {"schema_version": 2, "fixture": "relay_coverage_v2", "preset_count": PRESET_COUNT,
                "data_root": str(data_root), "entries": _validate_midi_map(midi_result, data_root)}
    for entry in manifest["entries"]:
        path = Path(entry["path"])
        payload = _read_json(path)
        payload["midi"]["midi_address"] = f"{entry['midi']['controller']},{entry['midi']['value']}"
        updated_files += int(_write_json_atomic(path, payload))
    _write_json_atomic(data_root / "relay-coverage-manifest.json", manifest)
    return len(documents), updated_files


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data-root",
        type=Path,
        default=Path(os.environ.get("HOUSTON_DATA_DIR", DEFAULT_DATA_ROOT)),
        help="Houston data root (default: HOUSTON_DATA_DIR or /data/artemis/houston/data)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="validate and build all payloads in memory without writing presets or map.md",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        preset_count, updated_files = populate(args.data_root, dry_run=args.dry_run)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"populate.py: {exc}", file=sys.stderr)
        return 1
    if args.dry_run:
        print(f"Validated {preset_count} presets; no files written.")
    else:
        print(
            f"Populated presets 000..646 ({preset_count} total); "
            f"updated {updated_files} JSON files, reconciled midi/map.md, and wrote relay-coverage-manifest.json."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
