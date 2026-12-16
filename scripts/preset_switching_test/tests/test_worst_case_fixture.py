import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "populate_worst_case.py"
spec = importlib.util.spec_from_file_location("populate_worst_case", SCRIPT)
fixture = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = fixture
spec.loader.exec_module(fixture)


@unittest.skip("Deprecated: WORST_CASE fixtures are now prepared manually")
class WorstCaseFixtureTests(unittest.TestCase):
    def test_six_scenes_have_full_distinct_resources_in_both_loops(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for category, count, extension in (("NAM/Pedals", 6, "nam"), ("NAM/Amps", 12, "nam"), ("IR", 6, "wav")):
                directory = root / category
                directory.mkdir(parents=True)
                for index in range(count):
                    (directory / f"{index:02}.{extension}").write_text(f"{category}-{index}")
            template = root / "presets/template"
            template.mkdir(parents=True)
            (template / "preset.json").write_text(json.dumps({"type": "Preset", "data": [], "metadata": {"old": True}}))
            (template / "mixer.json").write_text(json.dumps({"type": "Mixer", "data": [[100] * 6, 34]}))
            documents = fixture.build_documents(root, template)
            self.assertEqual(len(documents), 33)
            catalogue_crusher = next(
                pedal for pedal in fixture.Pedalboard().get_virtual_pedal_library()
                if pedal["id"] == "drive-bit-crusher"
            )
            crusher_locations = []
            for lane in ("primary", "secondary"):
                models, irs, effects = [], [], []
                stacks = []
                for index in range(1, 7):
                    stack = documents[root / f"presets/worst-case-{index}/virtual-{lane}.json"]["pedals"]
                    stacks.append(stack)
                    self.assertEqual(len(stack), 6)  # five slots plus dedicated amp
                    self.assertTrue(all(pedal["enabled"] for pedal in stack))
                    self.assertEqual(stack[0]["id"], "neural-nam")
                    self.assertNotIn("neural-snam", [pedal["id"] for pedal in stack])
                    models.append(stack[0]["metadata"]["nam_path"])
                    effects.extend(pedal["id"] for pedal in stack[1:5])
                    for pedal in stack[1:5]:
                        if pedal["id"] == "drive-bit-crusher":
                            crusher_locations.append((index, lane))
                            self.assertEqual(pedal["parameters"], {
                                **catalogue_crusher["parameters"], "downsampling": 1.0,
                            })
                            definition = next(
                                item for item in pedal["parameter_defs"]
                                if item["key"] == "downsampling"
                            )
                            self.assertLessEqual(definition["min"], 1.0)
                            self.assertGreaterEqual(definition["max"], 1.0)
                    amp = stack[5]["metadata"]["amp_stage_config"]
                    self.assertTrue(amp["nam"]["dualMode"])
                    self.assertFalse(amp["head"]["enabled"])
                    models.extend((amp["nam"]["fileA"], amp["nam"]["fileB"]))
                    irs.append(amp["ir"]["cabFile"])
                self.assertEqual(len(set(models)), 18)
                self.assertEqual(len(set(irs)), 6)
                self.assertEqual(len(set(effects)), 24)
                from backend.audio_session import _song_mnam_descriptors, _song_ir_paths
                descriptors = _song_mnam_descriptors(stacks)
                self.assertEqual(len(descriptors), 18)
                for slot in ("NAM", "A", "B"):
                    self.assertEqual(sum(item["slot"] == slot for item in descriptors), 6)
                self.assertFalse(any(item["slot"] == "SNAM" for item in descriptors))
                self.assertEqual(len(_song_ir_paths(stacks)), 6)
            self.assertEqual(crusher_locations, [(6, "primary"), (3, "secondary")])
            self.assertEqual(catalogue_crusher["parameters"]["downsampling"], 100.5)
            fixture.write_documents(documents)
            from models.objects.preset import Preset
            from models.objects.setlist import Setlist
            for index in range(1, 7):
                preset = Preset.load(str(root / f"presets/worst-case-{index}/preset.json"))
                merged = preset.merge(include_missing=True, max_depth=20)
                self.assertEqual(len(merged["virtual_stack"]), 6)
                self.assertEqual(len(merged["virtual_configs"]["secondary"]["virtual_stack"]), 6)
                self.assertEqual(preset.name, f"WORST_CASE_{index}")
            setlist = Setlist.load(root / "setlists/worst-case.json")
            self.assertEqual(setlist.name, "WORST_CASE")
            self.assertEqual(setlist.merge()["missing_song_entries"], [])
            self.assertEqual(
                [entry["name"] for entry in setlist.to_library_dict()["currentSetlistSongs"]],
                ["WORST_CASE_SONG_1", "WORST_CASE_SONG_2"],
            )
            first_firmware = documents[root / "presets/worst-case-1/fw/firmware.json"]
            self.assertEqual(first_firmware["bus_a_input"], 1)
            self.assertEqual(first_firmware["bus_b_input"], 2)
            stale_mixer = root / "presets/worst-case-1/mixer.json"
            stale_mixer.write_text('{"stale": true}')
            fixture.write_documents(documents)
            self.assertEqual(json.loads(stale_mixer.read_text()), documents[stale_mixer])
            self.assertEqual(Setlist.load(root / "setlists/worst-case.json").merge()["missing_song_entries"], [])

    def test_copied_capture_does_not_satisfy_distinct_requirement(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in ("a.nam", "b.nam"):
                (root / name).write_text("same capture")
            with self.assertRaisesRegex(ValueError, "need 2 distinct files, found 1"):
                fixture.distinct_files(root, {".nam"}, 2)


if __name__ == "__main__":
    unittest.main()
