"""Extend TEST_ARCHIVE004 with five two-lane presets per NAM mode."""
import argparse
import json
from pathlib import Path
import zipfile

ROOT = "houston/data/"
LIVE = "/data/artemis/houston/data/"
SETLIST = ROOT + "setlists/New-Setlist-setlist-1794150427652.json"
SONG = ROOT + "songs/files-worst-case-2-amp-1-pedal-nam.json"


def profile_stack(document, mode, slot, lane, irs, captures):
    pedals = document["pedals"]
    amp = next(p for p in pedals if p["type"] == "amp")
    nam = next(p for p in pedals if p["id"] == "neural-nam")
    effects = [p for p in pedals if p not in (amp, nam)]
    stage = amp["metadata"]["amp_stage_config"]
    if mode == "legacy":
        # Alternate the two supported combinations at the same total load.
        if slot % 2:
            replacement = {"id": "boost-rangemaster", "name": "RangeMaster", "type": "boost",
                           "instance_id": f"legacy-boost-{lane}-{slot}", "enabled": True}
            pedals[pedals.index(nam)] = replacement
        else:
            stage["nam"]["dualMode"] = False
        return
    # Exercise dual-preset recall and B-only fallback in the Single bank.
    stage["nam"]["dualMode"] = mode == "lite" or slot == 1
    if mode == "single" and slot == 4:
        stage["nam"]["fileA"] = ""
    path = captures[(slot + 5 * lane) % len(captures)]
    if path == nam["metadata"]["nam_path"]:
        path = captures[(captures.index(path) + 1) % len(captures)]
    second = {"id": "neural-snam", "type": "neural", "name": Path(path).stem,
              "instance_id": f"{mode}-snam-{lane}-{slot}", "enabled": True,
              "parameters": {"input": -3, "output": -6},
              "metadata": {"runtime_gtx_prefix": "snam", "source_id": "neural-snam", "nam_path": path}}
    inline = {"id": "neural-inline-ir", "type": "neural", "name": "Inline IR",
              "instance_id": f"{mode}-ir-{lane}-{slot}", "enabled": slot != 5,
              "parameters": {"gain": -6, "wet_dry": {1: 100, 2: 100, 3: 0, 4: 50, 5: 100}[slot]},
              "metadata": {"runtime_gtx_prefix": "inline_ir", "ir_path": irs[(slot + lane) % len(irs)]}}
    document["pedals"] = [effects[0], nam, inline, second, effects[1], amp]


def build(base, destination):
    with zipfile.ZipFile(base) as source:
        setlist = json.loads(source.read(SETLIST))
        template = json.loads(source.read(SONG))
        irs = sorted(LIVE + p[len(ROOT):] for p in source.namelist() if p.startswith(ROOT + "IR/PV215 Top") and p.endswith(".wav"))
        captures = sorted(LIVE + p[len(ROOT):] for p in source.namelist() if p.startswith(ROOT + "NAM/Pedals/") and p.endswith(".nam"))
        new = {}
        for mode in ("legacy", "single", "lite"):
            song_id = "nam-profile-" + mode
            name = "Worst Case · " + mode.title()
            song = {**template, "id": song_id, "name": name, "data": [], "default_preset_slot": 1}
            for slot in range(1, 6):
                old = f"file-3-wc-{slot}"
                slug = f"{song_id}-{slot}"
                song["data"].append(f"../presets/{slug}/preset.json")
                for member in source.namelist():
                    if not member.startswith(f"{ROOT}presets/{old}/") or not member.endswith(".json"):
                        continue
                    doc = json.loads(source.read(member).decode().replace(old, slug).replace(
                        f"File 3 WC {slot}", f"{name} {slot}"))
                    if member.endswith("/preset.json"):
                        doc["midi"]["midi_address"] = ""
                        doc["metadata"]["recorder_enabled"] = False
                        if slot in (2, 4):
                            ui = doc["metadata"]["ui_state"]
                            ui.update(path_b_mode="choose", virtual_loop_positions={"1": "A-pre", "2": "A-post"})
                    if doc.get("type") == "Firmware" and slot in (2, 4):
                        # Both lanes on bus A exercise the serial relay route.
                        for route in (doc, *doc["firm_data"]):
                            route["virtual_route"] = {"v1": 1, "v2": 3}
                    if doc.get("type") == "VirtualConfig":
                        profile_stack(doc, mode, slot, int(doc["stack_id"] == "secondary"), irs, captures)
                    new[member.replace(old, slug)] = doc
            new[f"{ROOT}songs/{song_id}.json"] = song
            setlist["data"].append(f"{LIVE}songs/{song_id}.json")
            setlist["current_setlist_songs"].append({"id": song_id + "-entry", "songId": song_id,
                                                    "name": name, "defaultPresetSlot": 1})
        if set(new).intersection(source.namelist()):
            raise ValueError("Base already contains profile fixtures")
        new[SETLIST] = setlist
        with zipfile.ZipFile(destination, "x", compression=zipfile.ZIP_DEFLATED) as archive:
            for info in source.infolist():
                if info.filename != SETLIST:
                    archive.writestr(info, source.read(info))
            for member, doc in new.items():
                archive.writestr(member, json.dumps(doc, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    build(args.base, args.destination)
