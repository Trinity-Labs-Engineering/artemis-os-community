from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from run_test import format_progress, format_transition_time, parser, render_report, run


class TimingLabelTests(unittest.TestCase):
    def test_distinguishable_unsettled_channel_cannot_be_labelled_unmeasurable(self) -> None:
        row = {
            "source_slot": 1, "source_name": "One", "target_slot": 2, "target_name": "Two",
            "transition_type": "Virtuals -> Virtuals", "qualified": True,
            "correct_switch": False, "speed_pass": False, "measurable": True,
            "channel_measurable": [True, True], "channel_settled_ms": [None, 12.0],
            "settled_ms": 12.0,
        }
        self.assertEqual("NOT SETTLED", format_transition_time(row, 0))
        self.assertEqual("12.000 ms", format_transition_time(row, 1).strip())
        self.assertEqual("NOT SETTLED", format_transition_time(row))
        self.assertIn("settled NOT SETTLED", format_progress(1, 1, 1, 2, 1, 1, row))
        report = render_report({}, [], {}, [row], {}, 150.0, None, "start", "finish")
        self.assertIn("L NOT SETTLED, R   12.000 ms, settled NOT SETTLED", report)
        self.assertNotIn("(unmeasurable)", report)

    def test_indistinguishable_channel_remains_unmeasurable_without_hiding_other_timing(self) -> None:
        row = {
            "channel_measurable": [False, True], "channel_settled_ms": [None, 12.0],
            "settled_ms": 12.0,
        }
        self.assertEqual("UNMEASURABLE", format_transition_time(row, 0))
        self.assertEqual("12.000 ms", format_transition_time(row).strip())
        row.update(channel_measurable=[False, False], channel_settled_ms=[None, None], settled_ms=None)
        self.assertEqual("UNMEASURABLE", format_transition_time(row))

    def test_partial_run_records_signal_threshold_and_retention_flags(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            args = parser().parse_args([
                "run", "--no-remote", "--manifest", "unused.json", "--results-dir", directory,
                "--minimum-rms", "0.025", "--save-all-transitions",
            ])
            with patch("run_test.load_local_manifest", side_effect=KeyboardInterrupt), patch("builtins.print"):
                self.assertEqual(130, run(args))
            result_dir = next(Path(directory).iterdir())
            for filename in ("test_manifest.json", "results.json"):
                payload = json.loads((result_dir / filename).read_text())
                self.assertEqual(0.025, payload["minimum_rms"])
                self.assertTrue(payload["save_all_transitions"])
                self.assertEqual([], payload["transition_captures"])
