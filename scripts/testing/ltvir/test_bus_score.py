import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf
from bus_score import score


class BusTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.path = Path(self.work.name) / "capture.wav"
        self.path.with_suffix(".alsa").touch()
        self.path.with_suffix(".log").write_text(
            '100\nSTART A 101\nSTART B 108\nSTART P 115\n["restore", {}]\n'
        )

    def write(self, residual):
        # Two different channel floors with independent, orthogonal signals.
        x = np.empty((22 * 48000, 2))
        x[:] = [0.001, 0.002]
        for start, amplitude in [(1, 0.1), (8, 0.05), (15, residual)]:
            s = start * 48000 + 960
            x[s : s + 297600 : 2] += amplitude
            x[s + 1 : s + 297600 : 2] -= amplitude
        sf.write(self.path, x, 48000, subtype="FLOAT")

    def test_subtracts_idle_power_from_reference_and_sum_before_ratio(self):
        self.write(0.01)
        result = score(self.path)
        self.assertAlmostEqual(result["bus_floor_corrected_db"], -20, places=5)
        self.assertGreater(result["bus_raw_db"], -20)
        self.assertAlmostEqual(result["bus_B_vs_A_db"], -6.02, places=2)

    def test_does_not_report_a_null_below_the_noise_floor(self):
        self.write(0.0001)
        self.assertNotIn("bus_floor_corrected_db", score(self.path))

    def test_overruns_are_not_measurements(self):
        self.write(0.01)
        self.path.with_suffix(".alsa").write_text("overrun!!!")
        with self.assertRaisesRegex(ValueError, "overrun"):
            score(self.path)
