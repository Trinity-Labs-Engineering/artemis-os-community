from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
import wave

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from audit_calibration import audit_saved_run, main  # noqa: E402


class CalibrationAuditTests(unittest.TestCase):
    @staticmethod
    def _write_run(directory: Path, *, contaminated: bool = False) -> None:
        period, frames, origin = 128, 9_600, 211
        histories, samples, offset = [], [], 0
        for index, source_start in enumerate((17, 5_011)):
            phase = (np.arange(frames) + origin + source_start) % period
            values = 0.2 * np.sin(2 * np.pi * phase / period)
            audio = np.column_stack((values, values))
            if contaminated and index == 1:
                audio[:7_200, 1] = 0.0001
            samples.append(audio)
            histories.append({
                "songIndex": 1, "songName": "Audit fixture", "slot": 2,
                "name": "Independent histories", "history": index + 1,
                "phaseOriginFrame": origin, "sourceStartFrame": source_start,
                "sourceEndFrame": source_start + frames,
                "evidenceStartFrame": offset, "evidenceEndFrame": offset + frames,
            })
            offset += frames
        with wave.open(str(directory / "calibration.wav"), "wb") as output:
            output.setnchannels(2)
            output.setsampwidth(2)
            output.setframerate(48_000)
            output.writeframes(np.round(np.concatenate(samples) * 32767).astype("<i2").tobytes())
        (directory / "results.json").write_text(json.dumps({
            "calibration_evidence": {"file": "calibration.wav", "segments": histories},
            "calibration": {"song1:slot2": {"level_tolerance": [0.1, 0.6]}},
        }))
        (directory / "test_manifest.json").write_text(json.dumps({
            "square_wave_frequency": 375, "sample_rate": 48_000,
        }))

    def test_reconstructs_original_phase_across_packed_histories(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)
            self._write_run(path)
            report = audit_saved_run(path)

        self.assertTrue(report["valid"])
        self.assertEqual(128, report["period_frames"])
        preset = report["presets"][0]
        self.assertEqual([0.1, 0.1], preset["reconstructed_reference"]["waveform_tolerance"])
        self.assertEqual({"level_tolerance": [0.1, 0.6]}, preset["original_reference"])
        self.assertEqual(2, len(preset["histories"]))
        self.assertEqual(0.0, preset["histories"][1]["channels"][1]["quiet_fraction_below_minimum_rms"])

    def test_cli_reports_contaminated_history_without_changing_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)
            self._write_run(path, contaminated=True)
            before = {file.name: file.read_bytes() for file in path.iterdir()}
            destination = path / "audit.json"
            output = StringIO()
            with redirect_stdout(output):
                status = main([str(path), "--json-output", str(destination)])
            report = json.loads(destination.read_text())
            for name, contents in before.items():
                self.assertEqual(contents, (path / name).read_bytes())

        self.assertEqual(1, status)
        self.assertFalse(report["valid"])
        history = report["presets"][0]["histories"][1]
        self.assertTrue(history["channels"][1]["signal_ok"])
        self.assertGreater(history["channels"][1]["quiet_fraction_below_minimum_rms"], 0.70)
        self.assertIn("history 2, output R", history["errors"][0])
        self.assertIn("Calibration audit: INVALID", output.getvalue())

    def test_cli_refuses_to_replace_existing_output_or_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)
            self._write_run(path)
            destination = path / "results.json"
            before = destination.read_bytes()
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as stopped:
                main([str(path), "--json-output", str(destination)])
            self.assertEqual(2, stopped.exception.code)
            self.assertEqual(before, destination.read_bytes())


if __name__ == "__main__":
    unittest.main()
