import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from quiet_pass import analyse_quiet_pass, noise_reference, run_quiet_pass
from run_test import parser


class QuietPassTests(unittest.TestCase):
    def test_companion_is_opt_in_and_does_not_change_latency_defaults(self):
        ordinary = parser().parse_args(["run"])
        quiet = parser().parse_args(["run", "--quiet-pop-song", "Analog Popping"])
        self.assertEqual(ordinary.quiet_pop_song, [])
        self.assertEqual(quiet.quiet_pop_song, ["Analog Popping"])
        self.assertEqual(quiet.interval, ordinary.interval)
        self.assertEqual(quiet.amplitude, ordinary.amplitude)

    def test_failure_restores_exact_stimulus_and_preserves_incomplete_evidence(self):
        original = np.array([.1, -.1], dtype=np.float32)
        capture = SimpleNamespace(stimulus=original, sample_rate=48000,
                                  statuses=[], clock=lambda: 0)
        song = SimpleNamespace(name="Analog Popping", index=1,
                               presets=[SimpleNamespace(slot=1), SimpleNamespace(slot=2)])
        def fail(*args):
            np.testing.assert_array_equal(capture.stimulus, np.zeros_like(original))
            raise RuntimeError("MIDI failure")
        trigger = SimpleNamespace(activate=fail)
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / "quiet"
            with self.assertRaisesRegex(RuntimeError, "MIDI failure"):
                run_quiet_pass(capture, trigger, song, folder, 35)
            self.assertIs(capture.stimulus, original)
            self.assertEqual(json.loads((folder / "results.json").read_text())["execution_status"], "incomplete")

    def test_noise_reference_preserves_both_channels_and_rejects_invalid_audio(self):
        x = np.array([[1., 2.], [-1., -2.]])
        ref = noise_reference(x)
        np.testing.assert_array_equal(ref.rms, [1, 2])
        np.testing.assert_array_equal(ref.slew_peak, [2, 4])
        with self.assertRaises(ValueError):
            noise_reference(np.array([[np.nan, 0], [0, 0]]))

    def test_recording_defers_analysis_until_after_capture(self):
        original = np.array([.1, -.1], dtype=np.float32)
        snapshot = SimpleNamespace(audio=lambda: np.zeros((430, 2)),
                                   time_to_frame=lambda t: 110, phase_origin_frame=0)
        capture = SimpleNamespace(stimulus=original, sample_rate=100, statuses=[],
                                  clock=lambda: 0, snapshot_and_reset=lambda: snapshot)
        song = SimpleNamespace(name="Analog Popping", index=1,
                               presets=[SimpleNamespace(slot=1), SimpleNamespace(slot=2)])
        trigger = SimpleNamespace(activate=lambda *args: 0)
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / "quiet"
            with mock.patch("quiet_pass.time.sleep"), mock.patch("quiet_pass.analyse_pop") as analysis:
                report = run_quiet_pass(capture, trigger, song, folder, 35, channels=(1, 2))
                analysis.assert_not_called()
                self.assertEqual(len(report["events"]), 2)
                self.assertIs(capture.stimulus, original)
                analysis.return_value = {"pop_detected": False}
                report = analyse_quiet_pass(folder)
                self.assertEqual(analysis.call_count, 2)
                self.assertEqual(report["analysis_status"], "completed")
