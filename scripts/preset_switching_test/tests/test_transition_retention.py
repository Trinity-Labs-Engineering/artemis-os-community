from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
import wave

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from run_test import HarnessError, parser, save_transition_audio


class TransitionRetentionTests(unittest.TestCase):
    def metadata(self, index: int) -> dict[str, object]:
        return {
            "transitionIndex": index, "transitionScope": "song", "repetition": index,
            "sourceSongIndex": 1, "targetSongIndex": 2, "sourceSlot": 3, "targetSlot": 1,
            "eventFrame": 32, "analysisEndFrame": 128, "phaseOriginFrame": 48_123,
            "capturedFrames": 160, "channels": [7, 8],
        }

    def test_repeated_pair_captures_have_unique_files_and_replayable_frame_mapping(self) -> None:
        audio = np.column_stack((np.linspace(-0.25, 0.25, 160), np.full(160, 0.125)))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = save_transition_audio(root, audio, 48_000, self.metadata(1))
            second = save_transition_audio(root, -audio, 48_000, self.metadata(2))
            self.assertNotEqual(first["file"], second["file"])
            self.assertTrue(str(first["file"]).startswith("transitions/000001_"))
            self.assertTrue(str(second["file"]).startswith("transitions/000002_"))
            for metadata, expected in ((first, audio), (second, -audio)):
                self.assertEqual(48_000, metadata["sampleRate"])
                for field in ("eventFrame", "analysisEndFrame", "phaseOriginFrame"):
                    self.assertEqual(self.metadata(1)[field], metadata[field])
                with wave.open(str(root / str(metadata["file"])), "rb") as stream:
                    self.assertEqual((2, 2, 48_000, 160), (
                        stream.getnchannels(), stream.getsampwidth(), stream.getframerate(), stream.getnframes(),
                    ))
                    restored = np.frombuffer(stream.readframes(160), dtype="<i2").reshape(-1, 2) / 32767.0
                np.testing.assert_allclose(expected, restored, atol=1 / 32767.0)
            with self.assertRaises(HarnessError):
                save_transition_audio(root, -audio, 48_000, self.metadata(1))

    def test_retention_is_optional_and_can_be_disabled_after_wrapper_default(self) -> None:
        self.assertFalse(parser().parse_args(["run"]).save_all_transitions)
        self.assertTrue(parser().parse_args(["run", "--save-all-transitions"]).save_all_transitions)
        self.assertFalse(parser().parse_args([
            "run", "--save-all-transitions", "--no-save-all-transitions",
        ]).save_all_transitions)
