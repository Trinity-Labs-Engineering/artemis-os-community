from __future__ import annotations

from collections import Counter
from dataclasses import replace
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from measurement import Preset, directed_pair_passes
from run_test import HarnessError, SongTest, parser, pc_menu_reset_slot, rotate_pair_tour, validate_worst_case_songs


class WorstCaseRunnerTests(unittest.TestCase):
    def test_menu_reset_supports_deleted_slots_without_invoking_utilities(self) -> None:
        song = self.fixture()[0]
        self.assertEqual(1, pc_menu_reset_slot(song))
        pair = replace(song, presets=song.presets[:2], deleted_slots=(3, 4, 5))
        self.assertEqual(1, pc_menu_reset_slot(pair))
        with self.assertRaises(HarnessError):
            pc_menu_reset_slot(replace(pair, deleted_slots=(3, 4)))
        with self.assertRaises(HarnessError):
            pc_menu_reset_slot(replace(song, presets=(song.presets[4],)))

    def fixture(self) -> list[SongTest]:
        return [
            SongTest(1, "one", "one", "WORST_CASE_SONG_1", "", tuple(
                Preset(slot, f"WORST_CASE_{slot}", "virtual", "") for slot in range(1, 6)
            ), 1),
            SongTest(2, "two", "two", "WORST_CASE_SONG_2", "", (
                Preset(1, "WORST_CASE_6", "virtual", ""),
            ), 1),
        ]

    def test_rotating_boundaries_retains_every_directed_preset_pair(self) -> None:
        expected = Counter((source, target) for source in range(1, 6)
                           for target in range(1, 6) if source != target)
        tours = directed_pair_passes(range(1, 6), 10, random.Random(42))
        boundaries = []
        for index, tour in enumerate(tours):
            rotated = rotate_pair_tour(tour, index % 5 + 1)
            self.assertEqual(expected, Counter(zip(rotated, rotated[1:])))
            self.assertEqual(rotated[0], rotated[-1])
            boundaries.append(rotated[-1])
        self.assertEqual(Counter({slot: 2 for slot in range(1, 6)}), Counter(boundaries))

    def test_fixture_validation_rejects_reduced_or_unrelated_bank(self) -> None:
        songs = self.fixture()
        validate_worst_case_songs(songs)
        with self.assertRaises(HarnessError):
            validate_worst_case_songs([replace(songs[0], presets=songs[0].presets[:-1]), songs[1]])
        with self.assertRaises(HarnessError):
            validate_worst_case_songs([replace(songs[0], name="Other Song"), songs[1]])

    def test_calibration_wait_is_independent_of_measurement_window(self) -> None:
        args = parser().parse_args(["run", "--interval", "0.5"])
        self.assertEqual(1.0, args.calibration_settle)
        self.assertEqual(0.2, args.reference_seconds)

    def test_single_preset_tour_can_be_rotated(self) -> None:
        self.assertEqual([1], rotate_pair_tour([1], 1))
