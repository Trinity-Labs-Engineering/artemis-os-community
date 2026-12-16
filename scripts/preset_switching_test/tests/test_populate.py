from __future__ import annotations

import sys
import json
import tempfile
from pathlib import Path
import unittest


TEST_ROOT = Path(__file__).resolve().parents[1]
if str(TEST_ROOT) not in sys.path:
    sys.path.insert(0, str(TEST_ROOT))

import populate


class PopulateTests(unittest.TestCase):
    def test_fresh_board_keeps_existing_presets_and_records_actual_midi_offset(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "real-pedals").mkdir()
            for loop in range(1, 6):
                (root / "real-pedals" / f"l{loop}.json").write_text("{}")
            old = root / "presets" / "original" / "preset.json"
            old.parent.mkdir(parents=True)
            original = json.dumps({"name": "Original", "type": "Preset", "path": str(old),
                                   "creation_time": "00:00_01-01-2000"})
            old.write_text(original)
            count, _ = populate.populate(root)
            self.assertEqual(count, 647)
            self.assertEqual(old.read_text(), original)
            manifest = json.loads((root / "relay-coverage-manifest.json").read_text())
            self.assertEqual(manifest["entries"][0]["midi"], {"controller": 1, "value": 1})
            first = json.loads((root / "presets/000/preset.json").read_text())
            self.assertEqual(first["midi"]["midi_address"], "1,1")
            self.assertEqual(first["virtual_route"], {"v1": 0, "v2": 0})
            self.assertEqual(populate.populate(root), (647, 0))
            first["metadata"].pop("qc_fixture")
            (root / "presets/000/preset.json").write_text(json.dumps(first))
            with self.assertRaisesRegex(RuntimeError, "Refusing to overwrite"):
                populate.populate(root)

    def test_states_cover_firmware_with_expected_initial_order(self) -> None:
        states = populate.ordered_state_codes()
        self.assertEqual(len(states), 647)
        self.assertEqual(len(set(states)), 647)
        self.assertEqual(states[0], "00000000")
        self.assertEqual(states[1], "10000000")
        self.assertEqual(set(states), set(populate.route_slot_code_map().values()))

    def test_midi_addresses_roll_over_every_128_presets(self) -> None:
        self.assertEqual(populate.midi_address(0), "1,0")
        self.assertEqual(populate.midi_address(1), "1,1")
        self.assertEqual(populate.midi_address(127), "1,127")
        self.assertEqual(populate.midi_address(128), "2,0")
        self.assertEqual(populate.midi_address(646), "6,6")

    def test_firmware_payload_uses_authoritative_route_slots(self) -> None:
        payload = populate._firmware_payload(
            name="001",
            state_code="10000000",
            path=Path("/tmp/001/fw/firmware.json"),
            timestamp="00:00_01-01-2000",
        )
        self.assertEqual(payload["state_code"], "10000000")
        self.assertEqual(payload["route_slots"], 11)
        self.assertEqual(payload["route_bytes"], [26, 11, 128])
        self.assertEqual(payload["virtual_route"], {"v1": 0, "v2": 0})
        self.assertEqual(payload["bus_a_output"], 1)
        self.assertEqual(payload["bus_b_output"], 2)
        self.assertFalse(payload["loop_bypass"]["1"])
        self.assertTrue(payload["loop_bypass"]["2"])

    def test_real_config_keeps_inactive_assignments_out_of_active_slots(self) -> None:
        payload = populate._real_config_payload(
            name="test",
            state_code="20000100",
            path=Path("/tmp/test/real-config.json"),
            template={"data": [f"../../real-pedals/l{index}.json" for index in range(1, 6)]},
        )
        assignments = payload["assignments"]
        bus_a_slots = [entry["slot"] for entry in assignments if entry["bus"] == "A"]
        self.assertEqual(len(bus_a_slots), len(set(bus_a_slots)))
        self.assertEqual(next(entry for entry in assignments if entry["loop"] == "L2")["slot"], 0)
        self.assertEqual(next(entry for entry in assignments if entry["loop"] == "L1")["bus"], "B")


if __name__ == "__main__":
    unittest.main()
