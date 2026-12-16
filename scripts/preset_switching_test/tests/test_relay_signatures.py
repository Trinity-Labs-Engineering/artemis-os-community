from __future__ import annotations

from copy import deepcopy
import math
import numpy as np
from pathlib import Path
import sys
import unittest


TEST_ROOT = Path(__file__).resolve().parents[1]
if str(TEST_ROOT) not in sys.path:
    sys.path.insert(0, str(TEST_ROOT))

from relay_signatures import (  # noqa: E402
    ComparisonSettings,
    DEFAULT_LOOP_GAINS_DB,
    PRESET_COUNT,
    SIGNATURE_CHANNELS,
    STATE_CODES,
    SignatureError,
    compare_documents,
    minimum_signature_separation_db,
    preset_descriptor,
    relative_signature_db,
    validate_signature_gains,
)
from relay_jack import RelayJackClient  # noqa: E402


SOURCE_DBFS = -9.0308998699


def _entry(index: int, offsets: dict[str, float] | None = None) -> dict:
    offsets = offsets or {channel: 0.0 for channel in SIGNATURE_CHANNELS}
    descriptor = preset_descriptor(index)
    relative = relative_signature_db(descriptor["state_code"])
    descriptor["signature"] = {
        "frames": 4800,
        "channels": {
            channel: {
                "rms": 0.0 if relative[channel] is None else 10 ** ((SOURCE_DBFS + relative[channel] + offsets[channel]) / 20),
                "dbfs": None if relative[channel] is None else SOURCE_DBFS + relative[channel] + offsets[channel],
                "peak": 0.0 if relative[channel] is None else 0.5,
            }
            for channel in SIGNATURE_CHANNELS
        },
    }
    return descriptor


def _document(offsets: dict[str, float] | None = None) -> dict:
    return {
        "schema_version": 1,
        "kind": "test",
        "complete": True,
        "entries": [_entry(index, offsets) for index in range(PRESET_COUNT)],
    }


class RelaySignatureTests(unittest.TestCase):
    def test_default_gain_signatures_are_all_unique_with_one_db_separation(self) -> None:
        self.assertEqual(len(STATE_CODES), PRESET_COUNT)
        self.assertEqual(minimum_signature_separation_db(DEFAULT_LOOP_GAINS_DB), 1.0)
        self.assertEqual(validate_signature_gains(DEFAULT_LOOP_GAINS_DB, 0.45), 1.0)
        with self.assertRaises(SignatureError):
            validate_signature_gains(DEFAULT_LOOP_GAINS_DB, 0.5)

    def test_signature_encodes_order_and_bus(self) -> None:
        signature = relative_signature_db("31500240")
        self.assertEqual(signature["l3_send"], 0.0)
        self.assertEqual(signature["l1_send"], -4.0)
        self.assertEqual(signature["l5_send"], -5.0)
        self.assertEqual(signature["l2_send"], 0.0)
        self.assertEqual(signature["l4_send"], -2.0)
        self.assertEqual(signature["output_1"], -21.0)
        self.assertEqual(signature["output_2"], -10.0)

    def test_jack_reference_router_matches_signature_model(self) -> None:
        client = RelayJackClient.__new__(RelayJackClient)
        client._reference_state = "31500240"
        client.loop_gains_linear = tuple(10 ** (gain / 20) for gain in DEFAULT_LOOP_GAINS_DB)
        source = np.ones(32, dtype=np.float32)
        blocks = client._reference_blocks(source)
        expected = relative_signature_db(client._reference_state)
        for channel, block in zip(SIGNATURE_CHANNELS, blocks, strict=True):
            if expected[channel] is None:
                self.assertTrue(np.all(block == 0.0))
            else:
                self.assertTrue(np.allclose(block, 10 ** (expected[channel] / 20)))

    def test_preset_midi_rollover_matches_populated_map(self) -> None:
        self.assertEqual(preset_descriptor(0)["midi"], {"controller": 1, "value": 0})
        self.assertEqual(preset_descriptor(128)["midi"], {"controller": 2, "value": 0})
        self.assertEqual(preset_descriptor(646)["midi"], {"controller": 6, "value": 6})

    def test_comparison_removes_fixed_channel_offsets(self) -> None:
        offsets = {channel: (index - 3) * 0.2 for index, channel in enumerate(SIGNATURE_CHANNELS)}
        result = compare_documents(_document(), _document(offsets), ComparisonSettings())
        self.assertTrue(result["passed"])
        self.assertEqual(result["passed_presets"], PRESET_COUNT)
        for channel in SIGNATURE_CHANNELS:
            self.assertTrue(math.isclose(result["channel_offsets_db"][channel], offsets[channel]))

    def test_comparison_detects_unexpected_active_loop(self) -> None:
        control = _document()
        run = _document()
        run["entries"][0]["signature"]["channels"]["l1_send"].update(
            rms=0.1, dbfs=-20.0, peak=0.2
        )
        result = compare_documents(control, run, ComparisonSettings())
        self.assertFalse(result["passed"])
        self.assertEqual(result["failed_presets"], 1)
        self.assertIn("unexpected signal", result["failures"][0]["reasons"][0])

    def test_comparison_detects_wrong_loop_order_with_same_membership(self) -> None:
        control = _document()
        run = _document()
        expected_index = STATE_CODES.index("12000000")
        wrong_index = STATE_CODES.index("21000000")
        run["entries"][expected_index]["signature"] = deepcopy(
            run["entries"][wrong_index]["signature"]
        )
        result = compare_documents(control, run, ComparisonSettings())
        self.assertFalse(result["passed"])
        self.assertTrue(
            any("level differs" in reason for reason in result["failures"][0]["reasons"])
        )

    def test_comparison_rejects_incomplete_run(self) -> None:
        run = _document()
        run["entries"].pop()
        result = compare_documents(_document(), run, ComparisonSettings())
        self.assertFalse(result["passed"])
        self.assertEqual(result["missing_run_presets"], [646])


if __name__ == "__main__":
    unittest.main()
