from __future__ import annotations

import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
from threading import Lock
import unittest
from unittest.mock import patch

import numpy as np


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from measurement import (  # noqa: E402
    Preset,
    analyse_pop,
    analyse_transition,
    build_reference,
    build_reference_history,
    directed_pair_passes,
    directed_pair_sequence,
    grouped_summary,
    rolling_spectral_shape,
)
from run_test import (  # noqa: E402
    CaptureSnapshot,
    DuplexCapture,
    FIXED_TARGET_PROFILE,
    RELEASE_GROUP_TARGETS,
    RELEASE_MIN_PAIR_SAMPLES,
    RELEASE_PAIR_TARGETS,
    RELEASE_TARGET_PROFILE,
    annotate_pop_failure,
    annotate_transition_qualification,
    device_timing_from_response,
    evaluate_release_targets,
    evidence_score,
    format_progress,
    manifest_songs,
    parser,
    render_report,
    run,
    transition_ceiling_ms,
)
from midi_repl import run_round_trip  # noqa: E402


class SequenceTests(unittest.TestCase):
    def test_every_directed_pair_occurs_once(self) -> None:
        sequence = directed_pair_sequence([1, 2, 3, 4, 5])
        pairs = list(zip(sequence, sequence[1:]))
        self.assertEqual(20, len(pairs))
        self.assertEqual(20, len(set(pairs)))
        self.assertFalse(any(source == target for source, target in pairs))

    def test_rejects_one_node(self) -> None:
        with self.assertRaises(ValueError):
            directed_pair_sequence([1])

    def test_first_pass_preserves_existing_order_and_later_passes_are_complete(self) -> None:
        slots = [1, 2, 3, 4, 5]
        passes = directed_pair_passes(slots, 3, random.Random(8128))

        self.assertEqual(directed_pair_sequence(slots), passes[0])
        expected = {(source, target) for source in slots for target in slots if source != target}
        for sequence in passes:
            pairs = list(zip(sequence, sequence[1:]))
            self.assertEqual(20, len(pairs))
            self.assertEqual(expected, set(pairs))
        self.assertNotEqual(passes[0], passes[1])

    def test_rejects_zero_passes(self) -> None:
        with self.assertRaises(ValueError):
            directed_pair_passes([1, 2], 0, random.Random(1))


class CommandLineTests(unittest.TestCase):
    def test_run_defaults_preserve_one_pass_at_one_second(self) -> None:
        args = parser().parse_args(["run"])

        self.assertEqual(1.0, args.interval)
        self.assertEqual(1, args.pair_repetitions)
        self.assertEqual(2, args.calibration_passes)
        self.assertEqual(1, args.signal_output)
        self.assertEqual(2, args.signal_output_b)
        self.assertEqual(FIXED_TARGET_PROFILE, args.target_profile)

    def test_repeats_alias_and_seed(self) -> None:
        args = parser().parse_args(["run", "--repeats", "7", "--random-seed", "42"])

        self.assertEqual(7, args.pair_repetitions)
        self.assertEqual(42, args.random_seed)

    def test_release_target_profile_can_be_selected(self) -> None:
        args = parser().parse_args(["run", "--target-profile", "release"])

        self.assertEqual(RELEASE_TARGET_PROFILE, args.target_profile)

    def test_setlist_controls_are_available(self) -> None:
        args = parser().parse_args(
            ["run", "--setlist", "Main Set", "--song-interval", "1.5", "--setlist-wait", "2"]
        )

        self.assertEqual("Main Set", args.setlist)
        self.assertEqual(1.5, args.song_interval)
        self.assertEqual(2.0, args.setlist_wait)

    def test_keyboard_interrupt_writes_a_partial_report_and_exits_130(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            args = parser().parse_args(
                [
                    "run",
                    "--no-remote",
                    "--manifest",
                    "unused.json",
                    "--results-dir",
                    temp_dir,
                ]
            )
            with patch("run_test.load_local_manifest", side_effect=KeyboardInterrupt):
                exit_status = run(args)

            result_dirs = list(Path(temp_dir).iterdir())
            self.assertEqual(1, len(result_dirs))
            result_dir = result_dirs[0]
            payload = json.loads((result_dir / "results.json").read_text(encoding="utf-8"))
            report = (result_dir / "results.txt").read_text(encoding="utf-8")

        self.assertEqual(130, exit_status)
        self.assertEqual("interrupted", payload["execution_status"])
        self.assertTrue(payload["interrupted"])
        self.assertEqual(0, payload["completed_transition_count"])
        self.assertIsNone(payload["planned_transition_count"])
        self.assertIn("TEST RESULT: INTERRUPTED", report)
        self.assertNotIn("Traceback", report)

    def test_live_progress_includes_timing_and_verdicts(self) -> None:
        line = format_progress(
            3,
            20,
            1,
            4,
            1,
            1,
            {
                "settled_ms": 74.229,
                "correct_switch": True,
                "speed_pass": False,
                "target_ms": 70.0,
            },
        )

        self.assertEqual(
            "  003/20: S1 -> S4 (repeat 1/1) | settled 74.229 ms | behavior PASS | "
            "ceiling <= 70.000 ms FAIL | device UNAVAILABLE | POP: False",
            line,
        )

    def test_live_progress_marks_an_unknown_source_as_invalid(self) -> None:
        line = format_progress(
            4,
            20,
            2,
            5,
            1,
            1,
            {
                "qualified": False,
                "settled_ms": 82.0,
                "correct_switch": True,
                "speed_pass": False,
                "target_ms": 100.0,
            },
        )

        self.assertIn("behavior INVALID | ceiling <= 100.000 ms INVALID", line)
        self.assertIn("POP: False", line)

    def test_live_progress_reports_parallel_device_timing_and_pop(self) -> None:
        line = format_progress(
            1, 1, 1, 2, 1, 1,
            {
                "settled_ms": None,
                "correct_switch": True,
                "speed_pass": False,
                "target_ms": 150.0,
                "pop_detected": True,
                "device_timing": {"total_ms": 87.5, "audio_committed_ms": 84.25},
            },
        )
        self.assertIn("device 87.500 ms (audio 84.250 ms) | POP: True", line)

    def test_device_timing_reduces_prepared_scene_record(self) -> None:
        timing = device_timing_from_response({
            "record": {
                "activationId": 42,
                "transitionId": "transition",
                "acceptedMonotonicNs": 1_000_000,
                "monotonicNs": 91_000_000,
                "phaseTimingsMs": {"totalMs": 89.0, "audioCommittedMs": 87.0},
            }
        })
        self.assertIsNotNone(timing)
        assert timing is not None
        self.assertEqual(89.0, timing["total_ms"])
        self.assertEqual(87.0, timing["audio_committed_ms"])
        self.assertEqual(90.0, timing["accepted_to_activation_ms"])

    def test_artemis_wrapper_selects_release_profile_and_forwards_overrides(self) -> None:
        test_script = Path(__file__).resolve().parents[1] / "test.sh"
        with tempfile.TemporaryDirectory() as temp_dir:
            fake_python = Path(temp_dir) / "python"
            fake_python.write_text(
                "#!/bin/sh\nprintf '%s\\n' \"$@\"\n",
                encoding="utf-8",
            )
            fake_python.chmod(0o755)
            environment = dict(os.environ)
            environment["PYTHON"] = str(fake_python)
            completed = subprocess.run(
                [str(test_script), "--repeats", "7", "--target-profile", "fixed"],
                capture_output=True,
                text=True,
                check=True,
                env=environment,
            )

        arguments = completed.stdout.splitlines()
        release_index = arguments.index("--target-profile")
        self.assertEqual("release", arguments[release_index + 1])
        repeats_index = arguments.index("--repeats")
        self.assertEqual("10", arguments[repeats_index + 1])
        self.assertEqual(
            ["--repeats", "7", "--target-profile", "fixed"],
            arguments[-4:],
        )

    def test_artemis_wrapper_finds_its_environment_without_activation(self) -> None:
        test_script = Path(__file__).resolve().parents[1] / "test.sh"
        for use_venv in (True, False):
            with self.subTest(use_venv=use_venv), tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                wrapper = root / "test.sh"
                wrapper.write_text(test_script.read_text(encoding="utf-8"), encoding="utf-8")
                wrapper.chmod(0o755)
                fallback = root / "python3"
                fallback.write_text("#!/bin/sh\nprintf 'fallback\\n'\n", encoding="utf-8")
                fallback.chmod(0o755)
                if use_venv:
                    interpreter = root / ".venv" / "bin" / "python"
                    interpreter.parent.mkdir(parents=True)
                    interpreter.write_text("#!/bin/sh\nprintf 'venv\\n'\n", encoding="utf-8")
                    interpreter.chmod(0o755)
                environment = dict(os.environ)
                environment.pop("PYTHON", None)
                environment["PATH"] = f"{temp_dir}:{environment['PATH']}"
                completed = subprocess.run(
                    [str(wrapper), "--help"], capture_output=True, text=True,
                    check=True, env=environment,
                )
                self.assertEqual("venv\n" if use_venv else "fallback\n", completed.stdout)


class SetlistManifestTests(unittest.TestCase):
    def test_utility_slots_are_not_sound_presets(self) -> None:
        songs = manifest_songs(
            {
                "mode": "setlist",
                "songs": [
                    {
                        "index": 1,
                        "id": "one",
                        "name": "One",
                        "default_preset_slot": 1,
                        "next_song_slot": 5,
                        "presets": [
                            {"slot": 1, "name": "Clean", "kind": "analog"},
                            {"slot": 3, "name": "Lead", "kind": "virtual"},
                        ],
                    },
                    {
                        "index": 2,
                        "id": "two",
                        "name": "Two",
                        "default_preset_slot": 2,
                        "presets": [
                            {"slot": 2, "name": "Only", "kind": "analog"},
                        ],
                    },
                ],
            }
        )

        self.assertEqual([1, 3], [preset.slot for preset in songs[0].presets])
        self.assertEqual(5, songs[0].next_song_slot)
        self.assertEqual(2, songs[1].default_preset_slot)

    def test_nonfinal_song_can_use_standard_pc_next_song_gesture(self) -> None:
        manifest = {
            "mode": "setlist",
            "songs": [
                {
                    "name": "One",
                    "presets": [{"slot": 1, "name": "Clean", "kind": "analog"}],
                },
                {
                    "name": "Two",
                    "presets": [{"slot": 1, "name": "Clean", "kind": "analog"}],
                },
            ],
        }

        songs = manifest_songs(manifest)
        self.assertIsNone(songs[0].next_song_slot)


class ReleaseTargetTests(unittest.TestCase):
    @staticmethod
    def _pair_rows(
        source_slot: int,
        target_slot: int,
        source_kind: str,
        target_kind: str,
        timings: list[float],
        *,
        qualified: bool = True,
        correct_switch: bool = True,
        measurable: bool = True,
    ) -> list[dict[str, object]]:
        source_label = "Virtuals" if source_kind == "virtual" else "Dry/Analog Only"
        target_label = "Virtuals" if target_kind == "virtual" else "Dry/Analog Only"
        transition_name = f"{source_label} -> {target_label}"
        hard_ceiling = RELEASE_GROUP_TARGETS.get(
            transition_name,
            RELEASE_PAIR_TARGETS,
        )["maximum_ms"]
        return [
            {
                "source_slot": source_slot,
                "source_name": f"Preset {source_slot}",
                "target_slot": target_slot,
                "target_name": f"Preset {target_slot}",
                "transition_type": transition_name,
                "qualified": qualified,
                "correct_switch": correct_switch,
                "measurable": measurable,
                "settled_ms": timing if measurable else None,
                "channel_settled_ms": [timing if measurable else None] * 2,
                "target_ms": hard_ceiling,
                "speed_pass": measurable and timing <= hard_ceiling,
            }
            for timing in timings
        ]

    @staticmethod
    def _evaluate(rows: list[dict[str, object]]) -> dict[str, object]:
        return evaluate_release_targets(rows, grouped_summary(rows))

    def test_release_hard_ceilings_follow_transition_category(self) -> None:
        virtual = Preset(1, "Virtual", "virtual")
        dry = Preset(2, "Dry", "analog")

        self.assertEqual(
            150.0,
            transition_ceiling_ms(
                virtual,
                virtual,
                target_profile=RELEASE_TARGET_PROFILE,
                fixed_target_ms=10.0,
            ),
        )
        self.assertEqual(
            100.0,
            transition_ceiling_ms(
                virtual,
                dry,
                target_profile=RELEASE_TARGET_PROFILE,
                fixed_target_ms=10.0,
            ),
        )
        self.assertEqual(
            125.0,
            transition_ceiling_ms(
                dry,
                virtual,
                target_profile=RELEASE_TARGET_PROFILE,
                fixed_target_ms=10.0,
            ),
        )
        self.assertEqual(
            150.0,
            transition_ceiling_ms(
                dry,
                dry,
                target_profile=RELEASE_TARGET_PROFILE,
                fixed_target_ms=10.0,
            ),
        )
        self.assertEqual(
            17.5,
            transition_ceiling_ms(
                virtual,
                dry,
                target_profile=FIXED_TARGET_PROFILE,
                fixed_target_ms=17.5,
            ),
        )

    def test_release_profile_passes_at_inclusive_group_boundaries(self) -> None:
        rows = (
            self._pair_rows(1, 2, "virtual", "virtual", [75.0] * 100)
            + self._pair_rows(2, 3, "virtual", "analog", [40.0] * 100)
            + self._pair_rows(3, 1, "analog", "virtual", [70.0] * 100)
        )
        summary = grouped_summary(rows)
        summary["Virtuals -> Virtuals"].update(
            median_ms=75.0,
            p95_ms=120.0,
            p99_ms=135.0,
            maximum_ms=150.0,
        )
        summary["Virtuals -> Dry/Analog Only"].update(
            median_ms=40.0,
            p95_ms=50.0,
            p99_ms=65.0,
            maximum_ms=100.0,
        )
        summary["Dry/Analog Only -> Virtuals"].update(
            median_ms=70.0,
            p95_ms=100.0,
            p99_ms=110.0,
            maximum_ms=125.0,
        )

        evaluation = evaluate_release_targets(rows, summary)

        self.assertTrue(evaluation["passed"])
        self.assertTrue(evaluation["coverage"]["passed"])
        self.assertTrue(all(group["passed"] for group in evaluation["groups"].values()))

    def test_dry_to_dry_uses_only_the_reported_directed_pair_gate(self) -> None:
        rows = self._pair_rows(1, 2, "analog", "analog", [125.0] * 99 + [150.0])

        evaluation = self._evaluate(rows)

        group = evaluation["groups"]["Dry/Analog Only -> Dry/Analog Only"]
        self.assertFalse(group["target_applies"])
        self.assertTrue(group["passed"])
        self.assertTrue(evaluation["pairs"][0]["passed"])
        self.assertEqual(125.0, evaluation["pairs"][0]["metrics"]["p95_ms"]["actual_ms"])
        self.assertEqual(150.0, evaluation["pairs"][0]["metrics"]["maximum_ms"]["actual_ms"])
        self.assertTrue(evaluation["passed"])

    def test_group_p95_can_fail_even_when_every_command_is_below_the_maximum(self) -> None:
        rows = self._pair_rows(
            1,
            2,
            "virtual",
            "virtual",
            [75.0] * 90 + [121.0] * 10,
        )

        evaluation = self._evaluate(rows)

        group = evaluation["groups"]["Virtuals -> Virtuals"]
        self.assertFalse(group["metrics"]["p95_ms"]["passed"])
        self.assertTrue(group["metrics"]["maximum_ms"]["passed"])
        self.assertTrue(evaluation["pairs"][0]["passed"])
        self.assertFalse(evaluation["passed"])

    def test_directed_pair_gate_can_fail_while_category_distribution_passes(self) -> None:
        rows: list[dict[str, object]] = []
        for source_slot in range(1, 20):
            rows.extend(
                self._pair_rows(source_slot, source_slot + 100, "virtual", "virtual", [50.0] * 100)
            )
        rows.extend(self._pair_rows(20, 120, "virtual", "virtual", [126.0] * 100))

        evaluation = self._evaluate(rows)

        self.assertTrue(evaluation["groups"]["Virtuals -> Virtuals"]["passed"])
        failed_pairs = [pair for pair in evaluation["pairs"] if not pair["passed"]]
        self.assertEqual(1, len(failed_pairs))
        self.assertFalse(failed_pairs[0]["metrics"]["p95_ms"]["passed"])
        self.assertTrue(failed_pairs[0]["metrics"]["maximum_ms"]["passed"])
        self.assertFalse(evaluation["passed"])

    def test_release_profile_requires_one_hundred_samples_per_directed_pair(self) -> None:
        rows = self._pair_rows(1, 2, "virtual", "virtual", [50.0] * 99)

        evaluation = self._evaluate(rows)

        self.assertTrue(evaluation["targets_passed"])
        self.assertEqual(99, evaluation["coverage"]["observed_minimum_samples_per_pair"])
        self.assertFalse(evaluation["coverage"]["passed"])
        self.assertFalse(evaluation["passed"])

    def test_song_boundary_coverage_is_not_split_by_random_final_preset(self) -> None:
        rows = self._pair_rows(1, 1, "analog", "analog", [10.0] * 50)
        rows += self._pair_rows(2, 1, "virtual", "analog", [10.0] * 50)
        for row in rows:
            row.update(
                transition_scope="song",
                source_song_index=1,
                source_song_name="Opening",
                target_song_index=2,
                target_song_name="Encore",
            )

        evaluation = self._evaluate(rows)

        self.assertEqual(1, len(evaluation["pairs"]))
        self.assertEqual(100, evaluation["pairs"][0]["count"])
        self.assertTrue(evaluation["coverage"]["passed"])
        self.assertTrue(evaluation["passed"])

    def test_release_profile_rejects_invalid_behavior_and_unmeasurable_samples(self) -> None:
        mutations = {
            "unqualified": {"qualified": False},
            "wrong behavior": {"correct_switch": False},
            "unmeasurable": {"measurable": False, "settled_ms": None},
            "missing timing": {"settled_ms": None},
        }
        for label, mutation in mutations.items():
            with self.subTest(label=label):
                rows = self._pair_rows(1, 2, "virtual", "virtual", [50.0] * 100)
                rows[-1].update(mutation)
                evaluation = self._evaluate(rows)
                self.assertFalse(evaluation["groups"]["Virtuals -> Virtuals"]["passed"])
                self.assertFalse(evaluation["pairs"][0]["passed"])
                self.assertFalse(evaluation["passed"])

    def test_release_profile_rejects_empty_and_non_finite_measurements(self) -> None:
        empty = evaluate_release_targets([], {})
        self.assertFalse(empty["passed"])

        rows = self._pair_rows(1, 2, "virtual", "virtual", [50.0] * 100)
        rows[-1]["settled_ms"] = float("nan")
        evaluation = self._evaluate(rows)
        self.assertFalse(evaluation["passed"])

    def test_report_renders_release_targets_and_uses_aggregate_verdict(self) -> None:
        rows = self._pair_rows(1, 2, "virtual", "virtual", [50.0] * 100)
        summary = grouped_summary(rows)
        evaluation = evaluate_release_targets(rows, summary)

        report = render_report(
            {},
            [Preset(1, "Preset 1", "virtual"), Preset(2, "Preset 2", "virtual")],
            {},
            rows,
            summary,
            10.0,
            None,
            "start",
            "finish",
            target_profile=RELEASE_TARGET_PROFILE,
            release_evaluation=evaluation,
        )

        self.assertIn("Target profile: RELEASE", report)
        self.assertIn(
            f"Every directed pair: p95 <= {RELEASE_PAIR_TARGETS['p95_ms']:.3f} ms",
            report,
        )
        self.assertIn(
            f"Coverage: minimum {RELEASE_MIN_PAIR_SAMPLES}/{RELEASE_MIN_PAIR_SAMPLES}",
            report,
        )
        self.assertIn("Runtime integrity gate: NOT EVALUATED", report)
        self.assertIn("TEST RESULT: PASS", report)

    def test_report_labels_partial_behavior_and_ceiling_counts_as_failures(self) -> None:
        rows = self._pair_rows(1, 2, "virtual", "virtual", [50.0, 151.0])
        rows[-1]["correct_switch"] = False

        report = render_report(
            {},
            [],
            {},
            rows,
            grouped_summary(rows),
            150.0,
            None,
            "start",
            "finish",
        )

        self.assertIn("behavior 1/2 FAIL", report)
        self.assertIn("within hard ceiling 1/2 FAIL", report)

    def test_report_labels_an_interrupted_run_without_a_failure_verdict(self) -> None:
        rows = self._pair_rows(1, 2, "virtual", "virtual", [50.0])

        report = render_report(
            {},
            [],
            {},
            rows,
            grouped_summary(rows),
            150.0,
            None,
            "start",
            "finish",
            interruption="User requested stop; preserved 1/10 completed transitions.",
        )

        self.assertIn("TEST RESULT: INTERRUPTED", report)
        self.assertIn("preserved 1/10", report)
        self.assertNotIn("TEST RESULT: PASS", report)
        self.assertNotIn("TEST RESULT: FAIL", report)


class CaptureSnapshotTests(unittest.TestCase):
    def test_duplex_callback_drives_both_artemis_inputs_identically(self) -> None:
        capture = DuplexCapture.__new__(DuplexCapture)
        capture._capture_lock = Lock()
        capture.chunks = []
        capture.statuses = []
        capture.capture_frames = 0
        capture.output_frames = 0
        capture.period_frames = 4
        capture.amplitude = 0.5
        capture.stimulus = np.array([0.5, 0.5, -0.5, -0.5])
        capture.signal_output_channels = (1, 2)
        indata = np.zeros((4, 2), dtype=np.float32)
        outdata = np.empty((4, 3), dtype=np.float32)

        class Times:
            inputBufferAdcTime = 10.0

        capture._callback(indata, outdata, 4, Times(), None)

        np.testing.assert_array_equal(outdata[:, 0], [0.5, 0.5, -0.5, -0.5])
        np.testing.assert_array_equal(outdata[:, 1], outdata[:, 0])
        np.testing.assert_array_equal(outdata[:, 2], np.zeros(4))

    def test_terminal_timestamp_is_bounded_by_its_own_audio_snapshot(self) -> None:
        chunk = np.zeros((100, 2), dtype=np.float32)
        snapshot = CaptureSnapshot(((10.0, 0, chunk),), 100, 2, 1_000)

        self.assertEqual(100, len(snapshot.audio()))
        self.assertEqual(100, snapshot.time_to_frame(10.2))

    def test_nonzero_stream_origin_maps_timestamps_to_local_frames(self) -> None:
        chunk = np.zeros((100, 2), dtype=np.float32)
        snapshot = CaptureSnapshot(((10.0, 5_000, chunk),), 100, 2, 1_000)

        self.assertEqual(5_000, snapshot.phase_origin_frame)
        self.assertEqual(50, snapshot.time_to_frame(10.05))
        self.assertEqual(100, snapshot.time_to_frame(10.2))

    def test_snapshot_and_reset_detaches_chunks_without_resetting_stream_phase(self) -> None:
        capture = DuplexCapture.__new__(DuplexCapture)
        capture._capture_lock = Lock()
        capture.chunks = [
            (10.0, 5_000, np.zeros((40, 2), dtype=np.float32)),
            (10.04, 5_040, np.zeros((60, 2), dtype=np.float32)),
        ]
        capture.capture_frames = 5_100
        capture.input_channels = 2
        capture.sample_rate = 1_000

        snapshot = capture.snapshot_and_reset()

        self.assertEqual(100, snapshot.frame_count)
        self.assertEqual(5_000, snapshot.phase_origin_frame)
        self.assertEqual([], capture.chunks)
        self.assertEqual(5_100, capture.capture_frames)
        self.assertEqual(0, capture.retained_frames())


class EvidenceSelectionTests(unittest.TestCase):
    def test_pop_fails_even_an_invalid_follow_on(self) -> None:
        result = {
            "qualified": False,
            "pop_detected": True,
            "failure": "Source state was unknown.",
        }
        annotate_pop_failure(result)
        self.assertEqual("audible-pop", result["failure_class"])
        self.assertIn("Suspected pop/click", result["failure"])

    def test_behavior_failure_outranks_a_slow_transition(self) -> None:
        behavior_failure = {
            "correct_switch": False,
            "measurable": True,
            "speed_pass": False,
            "settled_ms": 4.0,
        }
        slow = {
            "correct_switch": True,
            "measurable": True,
            "speed_pass": False,
            "settled_ms": 200.0,
        }

        self.assertGreater(evidence_score(behavior_failure), evidence_score(slow))

    def test_failed_activation_invalidates_only_follow_on_recovery_sample(self) -> None:
        failure = {"correct_switch": False, "measurable": False, "speed_pass": False}
        annotate_transition_qualification(failure, True)
        self.assertEqual("behavior-failure", failure["failure_class"])
        self.assertTrue(failure["qualified"])

        recovery = {"correct_switch": True, "measurable": True, "speed_pass": False}
        annotate_transition_qualification(recovery, failure["correct_switch"])
        self.assertEqual("invalid-source-precondition", recovery["failure_class"])
        self.assertFalse(recovery["qualified"])
        self.assertTrue(recovery["restored_source_confidence"])

        following = {"correct_switch": True, "measurable": True, "speed_pass": False}
        annotate_transition_qualification(following, recovery["correct_switch"])
        self.assertEqual("slow-transition", following["failure_class"])
        self.assertTrue(following["qualified"])


class MidiRoundTripTests(unittest.TestCase):
    def test_round_trip_times_the_matching_control_change(self) -> None:
        class Message:
            def __init__(self, message_type: str, *, channel: int, control: int, value: int) -> None:
                self.type = message_type
                self.channel = channel
                self.control = control
                self.value = value
                self.program = None

        class Port:
            def __init__(self, callback=None) -> None:
                self.callback = callback

            def send(self, message) -> None:
                assert receiver.callback is not None
                receiver.callback(message)

            def close(self) -> None:
                pass

        receiver = Port()

        class Mido:
            @staticmethod
            def open_input(name, callback):
                receiver.callback = callback
                return receiver

            @staticmethod
            def open_output(name):
                return Port()

        Mido.Message = Message

        self.assertEqual(
            0,
            run_round_trip(Mido, "Focusrite MIDI OUT", "Focusrite MIDI IN", count=1, timeout=0.1, interval=0),
        )


class AnalysisTests(unittest.TestCase):
    sample_rate = 48_000
    period = 16

    @staticmethod
    def _wave(start: int, end: int, amplitude: float) -> np.ndarray:
        phase = np.arange(start, end) % AnalysisTests.period
        mono = np.where(phase < AnalysisTests.period // 2, amplitude, -amplitude)
        return np.column_stack((mono, mono))

    def test_reference_preserves_nonzero_capture_phase_origin(self) -> None:
        period = np.array([1.0, 1.0, -1.0, -1.0])
        shifted = np.tile(np.roll(period, -1), 8)
        audio = np.column_stack((shifted, shifted))

        reference = build_reference_history(
            Preset(1, "Shifted capture", "analog"),
            audio,
            [(0, len(audio))],
            4,
            minimum_rms=0.01,
            phase_origin_frame=1,
        )

        np.testing.assert_array_equal(reference.template[:, 0], period)

    def test_finds_known_transition(self) -> None:
        source_preset = Preset(1, "Dry", "analog")
        target_preset = Preset(2, "Virtual", "virtual")
        audio = np.zeros((12_000, 2), dtype=np.float64)
        audio[0:2_000] = self._wave(0, 2_000, 0.20)
        audio[2_000:4_000] = self._wave(2_000, 4_000, -0.12)
        event = 4_000
        switch_frames = 240  # exactly 5 ms
        audio[event:event + switch_frames] = self._wave(event, event + switch_frames, 0.20)
        audio[event + switch_frames:] = self._wave(event + switch_frames, 12_000, -0.12)

        source = build_reference(source_preset, audio, 0, 2_000, self.period, minimum_rms=0.01)
        target = build_reference(target_preset, audio, 2_000, 4_000, self.period, minimum_rms=0.01)
        result = analyse_transition(
            audio,
            event,
            11_500,
            source,
            target,
            self.sample_rate,
            self.period,
            settle_hold_ms=3.0,
            smoothing_ms=0.5,
            target_ms=10.0,
        )
        self.assertTrue(result["correct_switch"])
        self.assertTrue(result["measurable"])
        self.assertTrue(result["speed_pass"])
        self.assertGreaterEqual(result["settled_ms"], 5.0)
        self.assertLess(result["settled_ms"], 6.0)

    def test_identical_undisturbed_presets_are_unmeasurable(self) -> None:
        audio = self._wave(0, 12_000, 0.20)
        one = build_reference(Preset(1, "A", "analog"), audio, 0, 2_000, self.period, minimum_rms=0.01)
        two = build_reference(Preset(2, "B", "analog"), audio, 2_000, 4_000, self.period, minimum_rms=0.01)
        result = analyse_transition(
            audio, 4_000, 11_500, one, two, self.sample_rate, self.period,
            settle_hold_ms=3.0, smoothing_ms=0.5, target_ms=10.0,
        )
        self.assertTrue(result["correct_switch"])
        self.assertFalse(result["measurable"])
        self.assertFalse(result["speed_pass"])

    def test_pop_analysis_ignores_calibrated_square_edges_and_flags_impulse(self) -> None:
        clean = self._wave(0, 8_000, 0.20)
        source = build_reference(
            Preset(1, "Source", "virtual"), clean, 0, 2_000,
            self.period, minimum_rms=0.01,
        )
        target = build_reference(
            Preset(2, "Target", "virtual"), clean, 2_000, 4_000,
            self.period, minimum_rms=0.01,
        )
        clean_result = analyse_pop(
            clean, 4_000, len(clean), source, target, self.sample_rate
        )
        self.assertFalse(clean_result["pop_detected"])

        popped = clean.copy()
        popped[4_500, 0] += 0.75
        pop_result = analyse_pop(
            popped, 4_000, len(popped), source, target, self.sample_rate
        )
        self.assertTrue(pop_result["pop_detected"])
        self.assertEqual([True, False], pop_result["pop_channels"])
        self.assertEqual(4_500, pop_result["pop_frame"][0])

    def test_pop_analysis_distinguishes_tonal_swell_from_isolated_click(self) -> None:
        phase = np.arange(24_000) * (2 * np.pi * 375 / self.sample_rate)
        clean = np.column_stack((np.sin(phase), np.sin(phase))) * 0.15
        reference = build_reference(
            Preset(1, "Tone", "virtual"), clean, 0, 4_000,
            round(self.sample_rate / 375), minimum_rms=0.01,
        )
        # A smooth, louder 100-ms tone burst is not an isolated click, even
        # though its peaks exceed the calibration by far more than 0.05.
        envelope = 1 + 3 * np.exp(-np.square((np.arange(len(clean)) - 10_000) / 2_400))
        swell = clean * envelope[:, None]
        result = analyse_pop(swell, 4_000, len(swell), reference, reference, self.sample_rate)
        self.assertFalse(result["pop_detected"])
        self.assertGreater(result["transition_peak_excess"][0], 0.3)
        # A real discontinuity on top of that same envelope must still fail.
        swell[10_000, 0] += 0.6
        result = analyse_pop(swell, 4_000, len(swell), reference, reference, self.sample_rate)
        self.assertTrue(result["pop_detected"])
        self.assertEqual(result["pop_channels"], [True, False])

    def test_pop_analysis_detects_dc_step_and_short_ringing_impulse(self) -> None:
        phase = np.arange(24_000) * (2 * np.pi * 375 / self.sample_rate)
        clean = np.column_stack((np.sin(phase), np.sin(phase))) * 0.1
        reference = build_reference(
            Preset(1, "Tone", "virtual"), clean, 0, 4_000,
            round(self.sample_rate / 375), minimum_rms=0.01,
        )
        for kind in ("step", "ring"):
            with self.subTest(kind=kind):
                audio = clean.copy()
                if kind == "step":
                    audio[8_000:, 1] += 0.3
                else:
                    t = np.arange(240)
                    audio[8_000:8_240, 1] += 0.6 * np.exp(-t / 30) * np.cos(t * 0.8)
                result = analyse_pop(audio, 4_000, len(audio), reference, reference, self.sample_rate)
                self.assertTrue(result["pop_detected"])
                self.assertEqual(result["pop_channels"], [False, True])

    def test_late_mute_requires_a_new_settling_time_after_recovery(self) -> None:
        audio = self._wave(0, 52_800, 0.10)
        audio[:2_000] *= 2
        event = 4_800
        audio[event:event + 3_840] *= 2  # First arrival at 80 ms.
        audio[event + 24_000:event + 25_440] = 0  # Later mute at 500–530 ms.
        source = build_reference(Preset(1, "Source", "virtual"), audio, 0, 2_000,
                                 self.period, minimum_rms=0.01)
        target = build_reference(Preset(2, "Target", "virtual"), audio, 2_000, 4_000,
                                 self.period, minimum_rms=0.01)
        result = analyse_transition(
            audio, event, len(audio), source, target, self.sample_rate, self.period,
            settle_hold_ms=3.0, smoothing_ms=0.5, target_ms=150.0,
        )
        self.assertTrue(result["correct_switch"])
        self.assertTrue(result["timing_complete"])
        self.assertTrue(all(80 <= value < 81 for value in result["channel_initial_settled_ms"]))
        self.assertTrue(all(530 <= value < 531 for value in result["channel_settled_ms"]))
        self.assertFalse(result["speed_pass"])

    def test_late_wrong_tone_at_matching_level_delays_only_affected_output(self) -> None:
        frames = np.arange(52_800)
        target_wave = np.sin(2 * np.pi * frames / self.period) * np.sqrt(2) * 0.10
        audio = np.column_stack((target_wave, target_wave))
        audio[:2_000] = self._wave(0, 2_000, 0.20)
        event = 4_800
        audio[event:event + 3_840] = self._wave(event, event + 3_840, 0.20)
        start, end = event + 24_000, event + 25_440
        audio[start:end, 1] = self._wave(start, end, 0.10)[:, 1]
        source = build_reference(Preset(1, "Source", "virtual"), audio, 0, 2_000,
                                 self.period, minimum_rms=0.01)
        target = build_reference(Preset(2, "Target", "virtual"), audio, 2_000, 4_000,
                                 self.period, minimum_rms=0.01)
        result = analyse_transition(
            audio, event, len(audio), source, target, self.sample_rate, self.period,
            settle_hold_ms=3.0, smoothing_ms=0.5, target_ms=150.0,
        )
        self.assertTrue(result["correct_switch"])
        self.assertLess(result["channel_settled_ms"][0], 81)
        self.assertGreaterEqual(result["channel_settled_ms"][1], 530)
        self.assertLess(result["channel_settled_ms"][1], 531)
        self.assertFalse(result["speed_pass"])

    def test_continuity_preserves_existing_noise_allowance_but_catches_hold_length_gap(self) -> None:
        for gap_frames, late in ((self.period, False), (192, True)):
            with self.subTest(gap_frames=gap_frames):
                audio = self._wave(0, 52_800, 0.10)
                audio[:2_000] *= 2
                event = 4_800
                audio[event:event + 3_840] *= 2
                audio[event + 24_000:event + 24_000 + gap_frames] = 0
                source = build_reference(Preset(1, "Source", "virtual"), audio, 0, 2_000,
                                         self.period, minimum_rms=0.01)
                target = build_reference(Preset(2, "Target", "virtual"), audio, 2_000, 4_000,
                                         self.period, minimum_rms=0.01)
                result = analyse_transition(
                    audio, event, len(audio), source, target, self.sample_rate, self.period,
                    settle_hold_ms=3.0, smoothing_ms=0.5, target_ms=150.0,
                )
                self.assertTrue(result["correct_switch"])
                if late:
                    self.assertGreaterEqual(result["settled_ms"], 504)
                    self.assertFalse(result["speed_pass"])
                else:
                    self.assertLess(result["settled_ms"], 81)
                    self.assertTrue(result["speed_pass"])

    def test_one_distinguishable_channel_produces_a_measurement(self) -> None:
        source_preset = Preset(1, "Source", "analog")
        target_preset = Preset(2, "Target", "virtual")
        audio = np.zeros((12_000, 2), dtype=np.float64)
        source_wave = self._wave(0, 12_000, 0.20)
        target_wave = self._wave(0, 12_000, 0.10)
        # Only the left channel changes; the right channel is deliberately
        # indistinguishable between the two presets.
        target_wave[:, 1] = source_wave[:, 1]
        audio[:2_000] = source_wave[:2_000]
        audio[2_000:4_000] = target_wave[2_000:4_000]
        event = 4_000
        switch_frames = 240
        audio[event:event + switch_frames] = source_wave[event:event + switch_frames]
        audio[event + switch_frames:] = target_wave[event + switch_frames:]

        source = build_reference(source_preset, audio, 0, 2_000, self.period, minimum_rms=0.01)
        target = build_reference(target_preset, audio, 2_000, 4_000, self.period, minimum_rms=0.01)
        result = analyse_transition(
            audio, event, 11_500, source, target, self.sample_rate, self.period,
            settle_hold_ms=3.0, smoothing_ms=0.5, target_ms=10.0,
        )

        self.assertTrue(result["correct_switch"])
        self.assertTrue(result["measurable"])
        self.assertIsNotNone(result["channel_settled_ms"][0])
        self.assertIsNone(result["channel_settled_ms"][1])
        self.assertEqual("period RMS", result["channel_timing_basis"][0])

    def test_distinguishable_unsettled_output_blocks_other_channels_fast_time(self) -> None:
        audio = self._wave(0, 12_000, 0.10)
        audio[:2_000] *= 2
        event, settled = 4_000, 4_240
        audio[event:settled] *= 2
        # Energy-balanced glitches on R create only two bad rolling windows
        # per 100 samples. The final RMS 95% rule passes, but no 3 ms hold
        # exists. L settles in 5 ms and must not hide the missing R bound.
        for start in range(settled, len(audio), 100):
            audio[start, 1] *= 2
            audio[start + 1:start + 4, 1] = 0
        source = build_reference(
            Preset(1, "Source", "virtual"), audio, 0, 2_000,
            self.period, minimum_rms=0.01,
        )
        target = build_reference(
            Preset(2, "Target", "virtual"), audio, 2_000, 4_000,
            self.period, minimum_rms=0.01,
        )
        result = analyse_transition(
            audio, event, 11_500, source, target, self.sample_rate, self.period,
            settle_hold_ms=3.0, smoothing_ms=0.5, target_ms=10.0,
        )
        self.assertGreater(result["level_final_match_ratio"][1], 0.95)
        self.assertEqual([True, True], result["channel_measurable"])
        self.assertAlmostEqual(5.3125, result["channel_settled_ms"][0])
        self.assertIsNone(result["channel_settled_ms"][1])
        self.assertFalse(result["timing_complete"])
        self.assertFalse(result["measurable"])
        self.assertFalse(result["speed_pass"])
        self.assertIsNone(result["settled_ms"])

    def test_bounded_window_preserves_absolute_waveform_phase(self) -> None:
        source_preset = Preset(1, "Source", "analog")
        target_preset = Preset(2, "Target", "virtual")
        audio = np.zeros((14_000, 2), dtype=np.float64)
        source_wave = self._wave(0, 14_000, 0.20)
        target_wave = -source_wave
        audio[:2_000] = source_wave[:2_000]
        audio[2_000:4_000] = target_wave[2_000:4_000]
        event = 5_000
        switch_frames = 240
        audio[4_000:event + switch_frames] = source_wave[4_000:event + switch_frames]
        audio[event + switch_frames:] = target_wave[event + switch_frames:]

        source = build_reference(source_preset, audio, 0, 2_000, self.period, minimum_rms=0.01)
        target = build_reference(target_preset, audio, 2_000, 4_000, self.period, minimum_rms=0.01)
        phase_origin = 4_003
        bounded = audio[phase_origin:]
        result = analyse_transition(
            bounded,
            event - phase_origin,
            13_500 - phase_origin,
            source,
            target,
            self.sample_rate,
            self.period,
            settle_hold_ms=3.0,
            smoothing_ms=0.5,
            target_ms=10.0,
            phase_origin_frame=phase_origin,
        )

        self.assertTrue(result["correct_switch"])
        self.assertTrue(result["measurable"])
        self.assertGreaterEqual(result["settled_ms"], 5.0)
        self.assertLess(result["settled_ms"], 6.0)

    def test_spectral_fingerprint_tolerates_clock_phase_drift_at_equal_level(self) -> None:
        source_preset = Preset(1, "Source", "virtual")
        target_preset = Preset(2, "Target", "virtual")
        phase = np.arange(self.period)
        source_period = np.where(phase < self.period // 2, 1.0, -1.0)
        target_period = np.sin(2 * np.pi * phase / self.period)
        target_period += 0.55 * np.sin(6 * np.pi * phase / self.period)
        target_period *= np.sqrt(np.mean(np.square(source_period))) / np.sqrt(
            np.mean(np.square(target_period))
        )

        def periodic(period: np.ndarray, frames: int, offset: int = 0) -> np.ndarray:
            mono = period[(np.arange(frames) + offset) % len(period)] * 0.20
            return np.column_stack((mono, mono))

        audio = np.zeros((16_000, 2), dtype=np.float64)
        audio[:3_000] = periodic(source_period, 3_000)
        audio[3_000:6_000] = periodic(target_period, 3_000, 5)
        event = 7_000
        switch_frames = 240
        audio[6_000:event + switch_frames] = periodic(
            source_period,
            event + switch_frames - 6_000,
            6_000,
        )
        # A different phase than calibration models independent-clock drift.
        audio[event + switch_frames:] = periodic(
            target_period,
            len(audio) - event - switch_frames,
            11,
        )

        source = build_reference(source_preset, audio, 0, 3_000, self.period, minimum_rms=0.01)
        target = build_reference(target_preset, audio, 3_000, 6_000, self.period, minimum_rms=0.01)
        result = analyse_transition(
            audio,
            event,
            15_500,
            source,
            target,
            self.sample_rate,
            self.period,
            settle_hold_ms=3.0,
            smoothing_ms=0.5,
            target_ms=10.0,
        )

        self.assertTrue(result["correct_switch"])
        self.assertTrue(result["measurable"])
        self.assertEqual(["spectral fingerprint", "spectral fingerprint"], result["channel_timing_basis"])
        self.assertEqual(
            ["period RMS + spectral fingerprint"] * 2, result["final_match_basis"]
        )
        self.assertGreaterEqual(result["settled_ms"], 5.0)
        self.assertLess(result["settled_ms"], 8.0)

    def test_spectral_fingerprint_rejects_unchanged_equal_level_source(self) -> None:
        phase = np.arange(self.period)
        source_period = np.where(phase < self.period // 2, 1.0, -1.0)
        target_period = np.sin(2 * np.pi * phase / self.period)
        target_period += 0.55 * np.sin(6 * np.pi * phase / self.period)
        target_period *= np.sqrt(np.mean(np.square(source_period))) / np.sqrt(
            np.mean(np.square(target_period))
        )

        def periodic(period: np.ndarray, frames: int) -> np.ndarray:
            mono = period[np.arange(frames) % len(period)] * 0.20
            return np.column_stack((mono, mono))

        audio = np.zeros((14_000, 2), dtype=np.float64)
        audio[:3_000] = periodic(source_period, 3_000)
        audio[3_000:6_000] = periodic(target_period, 3_000)
        audio[6_000:] = periodic(source_period, len(audio) - 6_000)
        source = build_reference(Preset(1, "Source", "virtual"), audio, 0, 3_000, self.period, minimum_rms=0.01)
        target = build_reference(Preset(2, "Target", "virtual"), audio, 3_000, 6_000, self.period, minimum_rms=0.01)

        result = analyse_transition(
            audio,
            7_000,
            13_500,
            source,
            target,
            self.sample_rate,
            self.period,
            settle_hold_ms=3.0,
            smoothing_ms=0.5,
            target_ms=10.0,
        )

        self.assertFalse(result["correct_switch"])

    def test_correct_target_level_cannot_hide_wrong_harmonic_shape(self) -> None:
        audio = self._wave(0, 12_000, 0.10)
        audio[:2_000] *= 2
        phase = 2 * np.pi * np.arange(2_000, 4_000) / self.period
        target = np.sqrt(2) * 0.10 * np.sin(phase)
        audio[2_000:4_000] = np.column_stack((target, target))
        audio[4_000:4_240] *= 2
        source_reference = build_reference(
            Preset(1, "Loud square", "virtual"), audio, 0, 2_000,
            self.period, minimum_rms=0.01,
        )
        target_reference = build_reference(
            Preset(2, "Quiet sine", "virtual"), audio, 2_000, 4_000,
            self.period, minimum_rms=0.01,
        )
        result = analyse_transition(
            audio, 4_000, 11_500, source_reference, target_reference,
            self.sample_rate, self.period,
            settle_hold_ms=3.0, smoothing_ms=0.5, target_ms=10.0,
        )
        self.assertEqual(["period RMS"] * 2, result["channel_timing_basis"])
        self.assertEqual([1.0, 1.0], result["level_final_match_ratio"])
        self.assertEqual([0.0, 0.0], result["spectral_final_match_ratio"])
        self.assertEqual([0.0, 0.0], result["final_match_ratio"])
        self.assertFalse(result["correct_switch"])
        self.assertFalse(result["speed_pass"])

    def test_quiet_harmonic_drift_does_not_override_matching_audible_shape(self) -> None:
        """Regress the observed Clean-L threshold cliff from quiet FFT bins."""

        period = 128
        total_frames = 30_000
        phase = 2 * np.pi * np.arange(total_frames) / period
        source_wave = np.sin(phase) + 0.65 * np.sin(3 * phase)
        target_wave = np.sin(phase) + 0.35 * np.sin(3 * phase)
        quiet_calibration_harmonics = sum(
            0.0018 * np.sin(harmonic * phase + 0.17 * harmonic)
            for harmonic in range(2, 33, 2)
        )
        calibrated_target = target_wave + quiet_calibration_harmonics

        def normalise(values: np.ndarray) -> np.ndarray:
            return values / np.sqrt(np.mean(np.square(values[:period])))

        source_wave = normalise(source_wave)
        calibrated_target = normalise(calibrated_target)
        live_target = normalise(target_wave)
        audio = np.zeros((total_frames, 2), dtype=np.float64)

        def place(start: int, end: int, values: np.ndarray) -> None:
            mono = values[start:end] * 0.20
            audio[start:end] = np.column_stack((mono, mono))

        place(0, 6_000, source_wave)
        place(6_000, 12_000, calibrated_target)
        event = 15_000
        switch_frames = 240
        place(12_000, event + switch_frames, source_wave)
        place(event + switch_frames, total_frames, live_target)

        source = build_reference(
            Preset(1, "Source", "virtual"), audio, 0, 6_000, period, minimum_rms=0.01
        )
        target = build_reference(
            Preset(2, "Target", "virtual"), audio, 6_000, 12_000, period, minimum_rms=0.01
        )
        result = analyse_transition(
            audio,
            event,
            total_frames - 1_000,
            source,
            target,
            self.sample_rate,
            period,
            settle_hold_ms=3.0,
            smoothing_ms=0.5,
            target_ms=10.0,
        )

        # Demonstrate that the previous all-bin RMS would reject every final
        # window even though only deliberately quiet harmonics disappeared.
        shapes, hop = rolling_spectral_shape(audio[event : total_frames - 1_000], period)
        unweighted_errors = np.sqrt(
            np.mean(
                np.square(
                    (shapes - target.spectral_profile[None, :, :])
                    / target.spectral_scale[None, :, :]
                ),
                axis=2,
            )
        )
        final_points = min(len(unweighted_errors), int(np.ceil(4_800 / hop)))
        unweighted_final_ratio = np.mean(
            unweighted_errors[-final_points:] <= target.spectral_tolerance[None, :],
            axis=0,
        )
        self.assertTrue(np.all(unweighted_final_ratio == 0.0))
        self.assertTrue(result["correct_switch"])
        self.assertTrue(result["measurable"])
        self.assertLess(result["settled_ms"], 10.0)

        # Weighting uses the union of both references, so the strong source
        # third harmonic is retained and an unchanged source still fails.
        unchanged = audio.copy()
        place_start = event + switch_frames
        unchanged_mono = source_wave[place_start:] * 0.20
        unchanged[place_start:] = np.column_stack((unchanged_mono, unchanged_mono))
        unchanged_result = analyse_transition(
            unchanged,
            event,
            total_frames - 1_000,
            source,
            target,
            self.sample_rate,
            period,
            settle_hold_ms=3.0,
            smoothing_ms=0.5,
            target_ms=10.0,
        )
        self.assertFalse(unchanged_result["correct_switch"])

    def test_multiple_histories_cover_fractional_period_clock_drift(self) -> None:
        period = 128
        actual_period = 128.31
        total_frames = 50_000
        frame = np.arange(total_frames)
        phase = 2 * np.pi * frame / actual_period
        source_wave = np.where(np.mod(frame, actual_period) < actual_period / 2, 1.0, -1.0)
        target_wave = np.sin(phase) + 0.55 * np.sin(3 * phase)
        source_wave /= np.sqrt(np.mean(np.square(source_wave[:20_000])))
        target_wave /= np.sqrt(np.mean(np.square(target_wave[:20_000])))
        audio = np.zeros((total_frames, 2), dtype=np.float64)

        def place(start: int, end: int, values: np.ndarray) -> None:
            mono = values[start:end] * 0.20
            audio[start:end] = np.column_stack((mono, mono))

        source_ranges = [(0, 6_000), (15_000, 21_000)]
        target_ranges = [(7_000, 13_000), (23_000, 29_000)]
        for start, end in source_ranges:
            place(start, end, source_wave)
        for start, end in target_ranges:
            place(start, end, target_wave)
        event = 35_000
        switch_frames = 240
        place(30_000, event + switch_frames, source_wave)
        place(event + switch_frames, total_frames, target_wave)

        source = build_reference_history(
            Preset(1, "Source", "virtual"),
            audio,
            source_ranges,
            period,
            minimum_rms=0.01,
        )
        target = build_reference_history(
            Preset(2, "Target", "virtual"),
            audio,
            target_ranges,
            period,
            minimum_rms=0.01,
        )
        result = analyse_transition(
            audio,
            event,
            total_frames - 1_000,
            source,
            target,
            self.sample_rate,
            period,
            settle_hold_ms=3.0,
            smoothing_ms=0.5,
            target_ms=10.0,
        )

        self.assertEqual(2, source.history_count)
        self.assertEqual(2, target.history_count)
        self.assertTrue(result["correct_switch"])
        self.assertTrue(result["measurable"])
        self.assertLess(result["settled_ms"], 10.0)

    def test_reference_handles_a_terminal_capture_boundary(self) -> None:
        """A final reference window may end just beyond the captured data."""
        audio = self._wave(0, 2_000, 0.20)
        reference = build_reference(
            Preset(5, "Last", "virtual"),
            audio,
            400,
            2_048,
            self.period,
            minimum_rms=0.01,
        )
        self.assertTrue(np.all(reference.signal_ok))

    def test_reference_rejects_switch_mute_despite_healthy_overall_rms(self) -> None:
        """A slow calibration activation must not make every preset a match."""

        audio = self._wave(0, 9_600, 0.20)
        audio[:7_200] = 0.0001  # 150 ms mute inside a 200 ms reference.
        self.assertTrue(np.all(np.sqrt(np.mean(audio ** 2, axis=0)) > 0.01))

        with self.assertRaisesRegex(
            ValueError, r"Unsettled calibration.*history 1, output L.*sustained silence"
        ):
            build_reference(
                Preset(2, "Slow NAM activation", "virtual"),
                audio, 0, len(audio), self.period, minimum_rms=0.01,
            )

    def test_reference_validates_each_history_and_output(self) -> None:
        audio = self._wave(0, 12_000, 0.20)
        audio[6_000:8_400, 1] = 0.0001

        with self.assertRaisesRegex(ValueError, r"history 2, output R"):
            build_reference_history(
                Preset(2, "Right output dropout", "virtual"),
                audio, [(0, 6_000), (6_000, 12_000)], self.period,
                minimum_rms=0.01,
            )

    def test_reference_allows_brief_rolling_level_fluctuation(self) -> None:
        audio = self._wave(0, 6_000, 0.20)
        audio[1_000:1_000 + self.period] = 0.0
        reference = build_reference(
            Preset(1, "Short fluctuation", "virtual"),
            audio, 0, len(audio), self.period, minimum_rms=0.01,
        )
        self.assertTrue(np.all(reference.signal_ok))

    def test_group_summary(self) -> None:
        rows = [
            {"transition_type": "Virtuals -> Virtuals", "correct_switch": True, "speed_pass": True,
             "measurable": True, "settled_ms": 4.0},
            {"transition_type": "Virtuals -> Virtuals", "correct_switch": True, "speed_pass": False,
             "measurable": True, "settled_ms": 14.0},
            {"transition_type": "Virtuals -> Virtuals", "correct_switch": True, "speed_pass": False,
             "measurable": False, "settled_ms": None},
        ]
        summary = grouped_summary(rows)["Virtuals -> Virtuals"]
        self.assertEqual(3, summary["count"])
        self.assertEqual(2, summary["measurable"])
        self.assertEqual(9.0, summary["average_ms"])
        self.assertEqual(9.0, summary["median_ms"])
        self.assertAlmostEqual(13.5, summary["p95_ms"])
        self.assertAlmostEqual(13.9, summary["p99_ms"])

    def test_group_summary_separates_behavior_latency_and_invalid_follow_ons(self) -> None:
        rows = [
            {
                "transition_type": "Virtuals -> Virtuals",
                "qualified": True,
                "correct_switch": True,
                "speed_pass": True,
                "measurable": True,
                "settled_ms": 8.0,
            },
            {
                "transition_type": "Virtuals -> Virtuals",
                "qualified": True,
                "correct_switch": False,
                "speed_pass": False,
                "measurable": True,
                "settled_ms": 208.0,
            },
            {
                "transition_type": "Virtuals -> Virtuals",
                "qualified": False,
                "correct_switch": True,
                "speed_pass": False,
                "measurable": True,
                "settled_ms": 408.0,
            },
        ]

        summary = grouped_summary(rows)["Virtuals -> Virtuals"]
        self.assertEqual(3, summary["count"])
        self.assertEqual(2, summary["qualified_count"])
        self.assertEqual(1, summary["invalid_count"])
        self.assertEqual(108.0, summary["average_ms"])
        self.assertEqual(1, summary["behavior_timing_count"])
        self.assertEqual(8.0, summary["behavior_average_ms"])
        self.assertEqual(8.0, summary["behavior_maximum_ms"])


if __name__ == "__main__":
    unittest.main()
