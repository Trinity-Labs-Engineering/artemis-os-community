#!/usr/bin/env python3
"""Build the six-preset WORST_CASE switching fixture.

Run on Artemis (or a copy of its data). Writes require --write; documents from
an earlier WORST_CASE fixture are atomically replaced. NAMs/IRs are referenced,
not duplicated.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/houston"))

from models.objects.base.firmware import Firmware
from models.objects.base.mixer import Mixer
from models.objects.base.lib.pytarix.models._board_engine import Pedalboard


PREFIX = "worst-case"
DISPLAY_PREFIX = "WORST_CASE"
# Four different effects per scene, in addition to Houston's one supported NAM
# pedal and the dedicated amp stack. Avoid tails when checking settling time.
EFFECT_IDS = (
    "drive-a-clipper", "eq-artemis-eq", "boost-rangemaster", "drive-mouse-drive",
    "drive-tube-screamer", "eq-4-band-eq", "boost-ehx-mole", "dist-el-distortion",
    "drive-b-boom", "eq-low-high-pass-filter", "boost-ehx-hogsfoot", "drive-flapjack",
    "drive-ocd-drive", "eq-bi-quad-filter", "boost-high-freq-booster-i", "drive-jcm800-preamp",
    "fuzz-big-muff-pi", "boost-gain", "boost-high-freq-booster-ii", "drive-astrofuzz",
    "dist-mxr-distortion", "drive-klon-centaur", "boost-linear-power-booster", "drive-bit-crusher",
)


def distinct_files(directory: Path, suffixes: set[str], count: int) -> list[Path]:
    """Reject aliases/copies: six names for the same capture aren't a stress bank."""
    found, identities = [], set()
    for path in sorted(directory.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in suffixes:
            continue
        digest = hashlib.sha256(path.read_bytes()).digest()
        if digest in identities:
            continue
        identities.add(digest)
        found.append(path.resolve())
        if len(found) == count:
            return found
    raise ValueError(f"{directory}: need {count} distinct files, found {len(found)}")


def build_documents(data_root: Path, template: Path) -> dict[Path, dict]:
    data_root = data_root.resolve()
    template = template.resolve()
    source = json.loads((template / "preset.json").read_text())
    mixer = json.loads((template / "mixer.json").read_text())
    pedals = distinct_files(data_root / "NAM/Pedals", {".nam"}, 6)
    amps = distinct_files(data_root / "NAM/Amps", {".nam"}, 12)
    irs = distinct_files(data_root / "IR", {".wav", ".wave", ".aif", ".aiff", ".flac"}, 6)
    catalog = {item["id"]: item for item in Pedalboard().get_virtual_pedal_library()}
    missing = set(EFFECT_IDS) - catalog.keys()
    if missing:
        raise ValueError(f"Missing effect definitions: {sorted(missing)}")
    documents: dict[Path, dict] = {}
    preset_paths = []
    for index in range(6):
        slug = f"{PREFIX}-{index + 1}"
        bundle = data_root / "presets" / slug
        preset_path = bundle / "preset.json"
        preset_paths.append(str(preset_path))
        preset = deepcopy(source)
        for legacy_field in ("virtual_stack", "virtual_stacks", "virtual_stack_fixed", "pedals", "objects"):
            preset.pop(legacy_field, None)
        preset.update(name=f"{DISPLAY_PREFIX}_{index + 1}", id=slug, path=str(preset_path),
                      relative_path=f"{slug}/preset.json", tags=["worst-case", "switching-stress"],
                      data=["mixer.json", "fw/firmware.json", "virtual-primary.json", "virtual-secondary.json"],
                      midi={"midi_address": "", "midi_out": []},
                      metadata={"ui_state": {"editor_variant": "standard", "path_b_mode": "parallel",
                          "buses_swapped": False, "l1_hardware_enabled": False,
                          "virtual_loop_positions": {"1": "A-pre", "2": "B-pre"},
                          "control_outputs": {"1": False, "2": False}}})
        documents[preset_path] = preset
        preset_mixer = Mixer.from_dict(deepcopy(mixer))
        preset_mixer.name = f"{slug} Mixer"
        preset_mixer.path = str(bundle / "mixer.json")
        # A single-lane bench preset can mute VL-2's input and master. This
        # fixture needs both lanes audible, while retaining calibrated gains.
        for channel in preset_mixer.channels:
            channel["mute"] = False
            channel["solo"] = False
        preset_mixer.global_mute = False
        preset_mixer.use_ch1 = preset_mixer.use_ch2 = True
        # Serialise through Mixer so the ACP packet agrees with the UI state.
        documents[bundle / "mixer.json"] = preset_mixer.to_dict()
        documents[bundle / "fw/firmware.json"] = Firmware(
            name=f"{slug} Firmware", path=str(bundle / "fw/firmware.json"),
            bus_a_input=1, bus_b_input=2, bus_a_output=1, bus_b_output=2,
            output_base_pair="BUSA/BUSB", bus_a_slots=[1], bus_b_slots=[2],
            # Rev-E needs explicit placements: V1 at A-pre, V2 at B-pre.
            v1_bypass=False, v2_bypass=False, virtual_route=(1, 4), preserve_existing_order=False,
            loop_bypass={str(i): True for i in range(1, 6)}, global_mute=False,
            bus_b_phase_invert=False, loop_6_bypass=False, loop_7_bypass=False,
        ).to_dict()
        for lane_index, lane in enumerate(("primary", "secondary")):
            # Permute the same source bank between processes; every resource is
            # distinct across the six scenes within each virtual loop.
            variant = (index + lane_index * 3) % 6
            stack = []
            stack.append({"id": "neural-nam", "name": "NAM", "type": "neural",
                "instance_id": f"{slug}-{lane}-nam", "enabled": True,
                "parameters": {"input": -12.0, "output": -12.0},
                "parameter_defs": [{"key": key, "display_name": key.title(),
                    "gtx_name": f"nam.{key}", "pot_type": "Pot", "min": -20.0, "max": 6.0}
                    for key in ("input", "output")],
                "metadata": {"nam_path": str(pedals[variant]),
                    "source_id": "neural-nam", "runtime_gtx_prefix": "nam"}})
            for effect_id in EFFECT_IDS[4 * variant:4 * variant + 4]:
                effect = deepcopy(catalog[effect_id])
                if effect_id == "drive-bit-crusher":
                    # The catalogue midpoint skips ~100 samples, producing
                    # slow beating against the 375 Hz measurement tone. Keep
                    # the resident DSP and bit-depth quantisation active at
                    # full sample rate so the reference remains stationary.
                    effect["parameters"]["downsampling"] = 1.0
                effect["instance_id"] = f"{slug}-{lane}-{effect_id}"
                stack.append(effect)
            stack.append({"id": "virtual-amp-stack", "name": "Virtual Amp", "type": "amp",
                "instance_id": f"virtual-amp-stack-loop{lane_index + 1}", "enabled": True,
                "parameters": {"mnam_gain_a": -6.0, "mnam_gain_b": -6.0,
                    "mnam_a_b_mix": 0.5, "mnam_master": -12.0, "ir_gain": 0.0, "ir_mix": 100.0},
                "metadata": {"amp_stage_config": {
                    "head": {"enabled": False, "tubeIndex": 18},
                    "nam": {"enabled": True, "dualMode": True,
                            "fileA": str(amps[2 * variant]), "fileB": str(amps[2 * variant + 1])},
                    "ir": {"enabled": True, "cabFile": str(irs[variant]), "micFile": ""}}}})
            path = bundle / f"virtual-{lane}.json"
            documents[path] = {"type": "VirtualConfig", "schema_version": "2.0", "name": f"{slug} {lane}",
                               "path": str(path), "stack_id": lane, "pedals": stack}
    song_paths = []
    for song_number, paths in enumerate((preset_paths[:5], preset_paths[5:]), 1):
        song_path = data_root / "songs" / f"{PREFIX}-{song_number}.json"
        song_paths.append(str(song_path))
        documents[song_path] = {"type": "Song", "schema_version": "3.0",
            "name": f"{DISPLAY_PREFIX}_SONG_{song_number}", "id": f"{PREFIX}-song-{song_number}",
            "path": str(song_path), "data": paths, "default_preset_slot": 1,
            "deleted_slots": list(range(len(paths) + 1, 6))}
    setlist_path = data_root / "setlists" / f"{PREFIX}.json"
    documents[setlist_path] = {"type": "Setlist", "schema_version": "3.0",
        "name": DISPLAY_PREFIX, "id": f"{PREFIX}-setlist", "path": str(setlist_path),
        "data": song_paths,
        # Older and current Houston clients both use these stable summaries to
        # bind manager rows to their Song documents.  A bare data[] list can be
        # displayed as a setlist while its rows are still reported as missing.
        "current_setlist_songs": [
            {"id": f"{PREFIX}-entry-{index}", "songId": f"{PREFIX}-song-{index}",
             "name": f"{DISPLAY_PREFIX}_SONG_{index}", "defaultPresetSlot": 1,
             "path": song_path}
            for index, song_path in enumerate(song_paths, 1)
        ]}
    return documents


def write_documents(documents: dict[Path, dict]) -> None:
    """Atomically create or refresh every generated fixture document."""
    staged: list[tuple[Path, Path]] = []
    try:
        for path, document in documents.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", dir=path.parent,
                prefix=f".{path.name}.", suffix=".tmp", delete=False,
            ) as stream:
                temporary = Path(stream.name)
                staged.append((temporary, path))
                json.dump(document, stream, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
        for temporary, path in staged:
            os.replace(temporary, path)
    finally:
        for temporary, _path in staged:
            temporary.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=Path("/data/artemis/houston/data"))
    parser.add_argument("--template", type=Path, required=True, help="Existing preset bundle with the bench mixer levels")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    try:
        documents = build_documents(args.data_root, args.template)
        if args.write:
            write_documents(documents)
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"{'Wrote' if args.write else 'Validated'} {len(documents)} documents: five sound presets + next default;")
    print("per loop: 18 distinct NAMs, 6 IRs, 24 built-in effects. "
          f"Open {DISPLAY_PREFIX} in Setlists.")
    print("All five first-song slots are sound presets; the switching harness traverses songs with the standard PC footswitch gesture.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
