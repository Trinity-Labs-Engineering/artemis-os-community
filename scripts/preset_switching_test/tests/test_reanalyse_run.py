from __future__ import annotations

from contextlib import redirect_stderr
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
import wave

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reanalyse_run import main, reanalyse_saved_run  # noqa: E402
from measurement import Preset  # noqa: E402
from saved_references import load_calibration  # noqa: E402


class SavedRunReplayTests(unittest.TestCase):
    @staticmethod
    def write_run(path: Path) -> None:
        def write_wav(filename, samples):
            with wave.open(str(path / filename), "wb") as output:
                output.setnchannels(2)
                output.setsampwidth(2)
                output.setframerate(48_000)
                output.writeframes(np.round(samples * 32767).astype("<i2").tobytes())

        phase = 2 * np.pi * np.arange(6_000) / 16
        square = np.where(np.arange(6_000) % 16 < 8, 1., -1.)
        source, target = square * 0.2, np.sin(phase) * np.sqrt(2) * 0.1
        baseline = np.r_[source[:2_000], target[2_000:4_000]]
        write_wav("calibration.wav", np.column_stack((baseline, baseline)))
        wrong = square * 0.1
        wrong[:740] = source[:740]
        write_wav("transition.wav", np.column_stack((wrong, wrong)))
        histories = [{
            "songIndex": 1, "slot": slot, "name": name, "history": 1,
            "phaseOriginFrame": 0, "sourceStartFrame": start,
            "sourceEndFrame": end, "evidenceStartFrame": start, "evidenceEndFrame": end,
        } for slot, name, start, end in ((1, "Source", 0, 2_000), (2, "Target", 2_000, 4_000))]
        row = {
            "transition_index": 1, "transition_scope": "preset", "repetition": 1,
            "source_song_index": 1, "target_song_index": 1,
            "source_slot": 1, "target_slot": 2, "source_type": "Dry/Analog Only",
            "target_type": "Virtuals", "target_ms": 150., "correct_switch": True,
        }
        capture = {
            "transitionIndex": 1, "file": "transition.wav", "eventFrame": 500,
            "analysisEndFrame": 6_000, "sourceSongIndex": 1, "sourceSlot": 1,
            "targetSongIndex": 1, "targetSlot": 2, "phaseOriginFrame": 0,
        }
        (path / "results.json").write_text(json.dumps({
            "results": [row], "transition_captures": [capture],
            "calibration_evidence": {"segments": histories},
            "positioning_checks": [{"repetition": 1, "songIndex": 1, "correct_switch": True}],
            "execution_status": "completed", "failure": None,
        }))
        (path / "test_manifest.json").write_text(json.dumps({
            "sample_rate": 48_000, "square_wave_frequency": 3_000,
            "settle_hold_ms": 3., "smoothing_ms": .5,
        }))

    def test_stock_reference_reuse_checks_stimulus_and_preset_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            self.write_run(path)
            settings = dict(sample_rate=48_000, stimulus_frequency=3_000, stimulus_amplitude=.2,
                            stimulus_waveform="square", signal_output_channels=[1, 2], minimum_rms=.01)
            presets = {(1, 1): Preset(1, "Source", "analog", "/source"),
                       (1, 2): Preset(2, "Target", "virtual", "/target")}
            evidence = json.loads((path / "results.json").read_text())["calibration_evidence"]
            evidence.update(file="calibration.wav", channels=[7, 8], historiesPerPreset=1)
            manifest = dict(settings, execution_status="completed", portaudio_status=[],
                            songs=[dict(index=1, presets=[vars(p) for p in presets.values()])],
                            calibration_evidence=evidence)
            (path / "test_manifest.json").write_text(json.dumps(manifest))
            refs, _, wav = load_calibration(path, settings, presets)
            self.assertEqual(wav, path / "calibration.wav")
            self.assertEqual(refs.keys(), presets.keys())
            with self.assertRaisesRegex(ValueError, "stimulus_amplitude"):
                load_calibration(path, dict(settings, stimulus_amplitude=.1), presets)
            with self.assertRaisesRegex(ValueError, "preset paths"):
                load_calibration(path, settings, {**presets, (1, 1): Preset(1, "Source", "analog", "/other")})

    def test_replay_uses_saved_audio_and_preserves_original_verdict(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            self.write_run(path)
            before = {file.name: file.read_bytes() for file in path.iterdir()}
            report = reanalyse_saved_run(path)
            self.assertEqual(before, {file.name: file.read_bytes() for file in path.iterdir()})
        row = report["results"][0]
        self.assertEqual("Dry/Analog Only", row["source_type"])
        self.assertTrue(row["original_verdict"]["correct_switch"])
        self.assertFalse(row["correct_switch"])
        self.assertEqual([1., 1.], row["level_final_match_ratio"])
        self.assertEqual([0., 0.], row["spectral_final_match_ratio"])

    def test_replay_recomputes_pop_from_audio_instead_of_retaining_stale_verdict(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            self.write_run(path)
            report_path = path / "results.json"
            original = json.loads(report_path.read_text())
            original["results"][0]["pop_detected"] = False
            report_path.write_text(json.dumps(original))
            with wave.open(str(path / "transition.wav"), "rb") as source:
                params = source.getparams()
                audio = np.frombuffer(source.readframes(source.getnframes()), dtype="<i2").copy().reshape(-1, 2)
            audio[1000, 0] = 30000
            with wave.open(str(path / "transition.wav"), "wb") as output:
                output.setparams(params)
                output.writeframes(audio.tobytes())
            replay = reanalyse_saved_run(path)
        row = replay["results"][0]
        self.assertTrue(row["pop_detected"])
        self.assertFalse(row["original_verdict"]["pop_detected"])
        self.assertEqual(row["failure_class"], "audible-pop")
        self.assertEqual(replay["counts"]["pops"], 1)

    def test_replay_refuses_to_overwrite_original_report(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            self.write_run(path)
            before = (path / "results.json").read_bytes()
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as stopped:
                main([str(path), str(path / "results.json")])
            self.assertEqual(2, stopped.exception.code)
            self.assertEqual(before, (path / "results.json").read_bytes())

    def test_replay_preserves_capture_stream_fault_invalidation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            self.write_run(path)
            manifest_path = path / "test_manifest.json"
            manifest = json.loads(manifest_path.read_text())
            manifest["portaudio_status"] = ["input overflow"]
            manifest_path.write_text(json.dumps(manifest))
            report = reanalyse_saved_run(path)
        row = report["results"][0]
        self.assertFalse(row["qualified"])
        self.assertFalse(row["speed_pass"])
        self.assertEqual("capture-stream-fault", row["failure_class"])
        self.assertIn("input overflow", row["invalid_reason"])
        self.assertEqual(["input overflow"], report["capture_stream_faults"])


if __name__ == "__main__":
    unittest.main()
