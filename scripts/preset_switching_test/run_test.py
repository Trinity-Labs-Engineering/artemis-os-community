#!/usr/bin/env python3
"""Artemis end-to-end song and preset switching latency test."""

from __future__ import annotations

import argparse
import hashlib
import shutil
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import random
import secrets
import subprocess
import sys
import time
import traceback
import wave
from threading import Lock
from typing import Any

import numpy as np

from measurement import (
    Preset,
    analyse_pop,
    analyse_transition,
    build_reference_history,
    directed_pair_passes,
    grouped_summary,
)
from saved_references import load_calibration
from remote import ArtemisRemote, RemoteError
from triggers import HelixLtMidoTrigger, MidoTrigger, Trigger, TriggerError


VERSION = "0.11"
SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_AUDIO_DEVICE = "X18/XR18 Multichannel"
DEFAULT_MIDI_PORT = "X18/XR18"
MEASURED_INPUT_CHANNELS = (7, 8)
CAPTURE_INPUT_CHANNELS = max(MEASURED_INPUT_CHANNELS)
CAPTURE_PREROLL_SECONDS = 0.025

FIXED_TARGET_PROFILE = "fixed"
RELEASE_TARGET_PROFILE = "release"
RELEASE_MIN_PAIR_SAMPLES = 100
RELEASE_GROUP_TARGETS: dict[str, dict[str, float]] = {
    "Virtuals -> Virtuals": {
        "median_ms": 75.0,
        "p95_ms": 120.0,
        "p99_ms": 135.0,
        "maximum_ms": 150.0,
    },
    "Virtuals -> Dry/Analog Only": {
        "median_ms": 40.0,
        "p95_ms": 50.0,
        "p99_ms": 65.0,
        "maximum_ms": 100.0,
    },
    "Dry/Analog Only -> Virtuals": {
        "median_ms": 70.0,
        "p95_ms": 100.0,
        "p99_ms": 110.0,
        "maximum_ms": 125.0,
    },
}
RELEASE_PAIR_TARGETS = {"p95_ms": 125.0, "maximum_ms": 150.0}
RELEASE_METRIC_LABELS = {
    "median_ms": "median",
    "p95_ms": "p95",
    "p99_ms": "p99",
    "maximum_ms": "max",
}


class HarnessError(RuntimeError):
    pass


@dataclass(frozen=True)
class SongTest:
    """One ordered setlist entry and its audio-changing preset slots."""

    index: int
    entry_id: str
    song_id: str
    name: str
    path: str
    presets: tuple[Preset, ...]
    default_preset_slot: int
    next_song_slot: int | None = None
    deleted_slots: tuple[int, ...] = ()

    def preset(self, slot: int) -> Preset:
        for preset in self.presets:
            if preset.slot == slot:
                return preset
        raise HarnessError(f"Song {self.index} {self.name!r} has no sound preset in slot {slot}.")


@dataclass(frozen=True)
class CaptureSnapshot:
    """A consistent view of the audio received by the capture callback."""

    chunks: tuple[tuple[float, int, np.ndarray], ...]
    frame_count: int
    input_channels: int
    sample_rate: int

    @property
    def phase_origin_frame(self) -> int:
        """Absolute stream frame represented by local audio frame zero."""

        return int(self.chunks[0][1]) if self.chunks else 0

    def audio(self) -> np.ndarray:
        if not self.chunks:
            return np.empty((0, self.input_channels), dtype=np.float32)
        return np.concatenate([chunk for _, _, chunk in self.chunks], axis=0)

    def time_to_frame(self, stream_time: float) -> int:
        if not self.chunks:
            raise HarnessError("No audio was captured.")
        origin = self.phase_origin_frame
        for adc_time, start_frame, chunk in reversed(self.chunks):
            if stream_time >= adc_time:
                offset = round((stream_time - adc_time) * self.sample_rate)
                return max(0, min(self.frame_count, start_frame + offset - origin))
        first_time, first_frame, _ = self.chunks[0]
        return max(
            0,
            min(
                self.frame_count,
                first_frame + round((stream_time - first_time) * self.sample_rate) - origin,
            ),
        )


def stimulus_period(period_frames: int, amplitude: float, waveform: str) -> np.ndarray:
    """Continuous periodic excitation; bass has smooth, decaying harmonics."""
    phase = np.arange(period_frames) * (2 * np.pi / period_frames)
    if waveform == "square":
        return np.where(np.arange(period_frames) < period_frames / 2, amplitude, -amplitude)
    if waveform == "sine":
        signal = np.sin(phase)
    elif waveform == "bass":
        signal = sum(np.sin(phase * harmonic) / harmonic**2 for harmonic in range(1, 7))
    else:
        raise ValueError(f"Unknown stimulus: {waveform}")
    return signal * (amplitude / np.max(np.abs(signal)))


class DuplexCapture:
    def __init__(
        self,
        device_index: int,
        sample_rate: int,
        input_channels: int,
        output_channels: int,
        signal_output_channel: int,
        period_frames: int,
        amplitude: float,
        blocksize: int,
        additional_signal_output_channel: int | None = None,
        waveform: str = "square",
        latency: str = "high",
    ) -> None:
        try:
            import sounddevice as sd
        except ImportError as exc:
            raise HarnessError("sounddevice is not installed; install requirements.txt") from exc
        self.sd = sd
        self.device_index = device_index
        self.sample_rate = sample_rate
        self.input_channels = input_channels
        self.output_channels = output_channels
        self.signal_output_channel = signal_output_channel
        self.signal_output_channels = (
            (signal_output_channel, additional_signal_output_channel)
            if additional_signal_output_channel is not None
            else (signal_output_channel,)
        )
        self.period_frames = period_frames
        self.amplitude = amplitude
        self.stimulus = stimulus_period(period_frames, amplitude, waveform)
        self.latency = latency
        self.blocksize = blocksize
        self.chunks: list[tuple[float, int, np.ndarray]] = []
        self._capture_lock = Lock()
        self.statuses: list[str] = []
        self.capture_frames = 0
        self.output_frames = 0
        self.stream: Any = None

    def _callback(self, indata: np.ndarray, outdata: np.ndarray, frames: int, times: Any, status: Any) -> None:
        if status:
            self.statuses.append(str(status))
        adc_time = float(times.inputBufferAdcTime)
        with self._capture_lock:
            self.chunks.append((adc_time, self.capture_frames, indata.copy()))
            self.capture_frames += frames

        positions = np.arange(self.output_frames, self.output_frames + frames) % self.period_frames
        signal = self.stimulus[positions]
        outdata.fill(0.0)
        for channel in self.signal_output_channels:
            outdata[:, channel - 1] = signal
        self.output_frames += frames

    def start(self) -> None:
        self.stream = self.sd.Stream(
            device=(self.device_index, self.device_index),
            samplerate=self.sample_rate,
            blocksize=self.blocksize,
            channels=(self.input_channels, self.output_channels),
            dtype="float32",
            latency=self.latency,
            callback=self._callback,
        )
        self.stream.start()

    def clock(self) -> float:
        if self.stream is None:
            raise HarnessError("Audio stream has not started.")
        return float(self.stream.time)

    def stop(self) -> None:
        if self.stream is None:
            return
        self.stream.stop()
        self.stream.close()
        self.stream = None

    def snapshot(self) -> CaptureSnapshot:
        with self._capture_lock:
            chunks = tuple(self.chunks)
            retained_frames = sum(len(chunk) for _, _, chunk in chunks)
            return CaptureSnapshot(chunks, retained_frames, self.input_channels, self.sample_rate)

    def snapshot_and_reset(self) -> CaptureSnapshot:
        """Atomically detach retained audio while keeping the stream frame clock."""

        with self._capture_lock:
            chunks = tuple(self.chunks)
            retained_frames = sum(len(chunk) for _, _, chunk in chunks)
            self.chunks.clear()
            return CaptureSnapshot(chunks, retained_frames, self.input_channels, self.sample_rate)

    def discard(self) -> None:
        """Drop retained samples without resetting absolute stream phase."""

        with self._capture_lock:
            self.chunks.clear()

    def retained_frames(self) -> int:
        with self._capture_lock:
            return sum(len(chunk) for _, _, chunk in self.chunks)

    def audio(self) -> np.ndarray:
        return self.snapshot().audio()


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def resolve_audio_device(selector: str) -> tuple[int, dict[str, Any]]:
    try:
        import sounddevice as sd
    except ImportError as exc:
        raise HarnessError("sounddevice is not installed; install requirements.txt") from exc
    devices = list(sd.query_devices())
    if selector.isdigit():
        index = int(selector)
        if not 0 <= index < len(devices):
            raise HarnessError(f"Audio device index {index} does not exist.")
        return index, dict(devices[index])
    matches = [(index, dict(row)) for index, row in enumerate(devices) if selector.lower() in str(row["name"]).lower()]
    if len(matches) != 1:
        names = [f"{index}: {row['name']}" for index, row in enumerate(devices)]
        raise HarnessError(f"Audio selector {selector!r} matched {len(matches)} devices. Available: {names}")
    return matches[0]


def list_devices() -> int:
    try:
        import sounddevice as sd
        print("Audio devices:")
        print(sd.query_devices())
    except Exception as exc:
        print(f"Audio devices unavailable: {exc}")
    try:
        import mido
        print("\nMIDI output ports:")
        for name in mido.get_output_names():
            print(f"  {name}")
    except Exception as exc:
        print(f"\nMIDI ports unavailable: {exc}")
    return 0


def load_local_manifest(path: Path) -> dict[str, Any]:
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or not (
        isinstance(document.get("presets"), list)
        or isinstance(document.get("songs"), list)
    ):
        raise HarnessError("A local manifest must contain a presets or songs array.")
    return document


def manifest_presets(manifest: dict[str, Any]) -> list[Preset]:
    presets = []
    for row in manifest.get("presets", []):
        if not isinstance(row, dict):
            raise HarnessError(f"Preset {row!r} is not an object.")
        kind = str(row.get("kind", "")).lower()
        if kind not in {"analog", "virtual"}:
            raise HarnessError(f"Preset {row!r} has invalid kind; expected analog or virtual.")
        presets.append(Preset(int(row["slot"]), str(row["name"]), kind, str(row.get("path", ""))))
    if not 2 <= len(presets) <= 5:
        raise HarnessError(f"A song must have 2-5 active sound presets; found {len(presets)}.")
    if any(not 1 <= preset.slot <= 5 for preset in presets):
        raise HarnessError("All active preset slots must be between 1 and 5.")
    if len({preset.slot for preset in presets}) != len(presets):
        raise HarnessError("Active preset slots must be unique within a song.")
    return presets


def pc_menu_reset_slot(song: SongTest) -> int:
    sound_slots = {preset.slot for preset in song.presets}
    if (5 in sound_slots or 5 in song.deleted_slots) and sound_slots - {5}:
        return min(sound_slots - {5})
    raise HarnessError(
        "PC menu navigation needs a sound preset outside S5 and either a sound "
        "preset or an explicitly deleted S5 in the first song to reset its menu safely."
    )


def manifest_songs(manifest: dict[str, Any]) -> list[SongTest]:
    """Normalise a legacy single-song or full-setlist manifest."""

    raw_songs = manifest.get("songs")
    setlist_mode = isinstance(raw_songs, list)
    if not setlist_mode:
        raw_songs = [
            {
                "index": 1,
                "entry_id": "current-song",
                "id": manifest.get("active_song_id") or "current-song",
                "name": manifest.get("active_song_name", "Current Jam Song"),
                "path": manifest.get("source", ""),
                "presets": manifest.get("presets", []),
                "default_preset_slot": manifest.get("selected_preset", 1),
            }
        ]
    if not raw_songs:
        raise HarnessError("The selected setlist contains no songs.")

    songs: list[SongTest] = []
    for offset, row in enumerate(raw_songs):
        if not isinstance(row, dict):
            raise HarnessError(f"Setlist entry {offset + 1} is not an object.")
        raw_presets = row.get("presets", [])
        if not isinstance(raw_presets, list):
            raise HarnessError(f"Song {offset + 1} presets must be an array.")
        song_manifest = {"presets": raw_presets}
        presets = manifest_presets(song_manifest) if len(raw_presets) >= 2 else []
        if not presets:
            # A one-preset song has no intra-song pair, but its state is still
            # required as the source/target of a song transition.
            if len(raw_presets) != 1:
                raise HarnessError(
                    f"Song {offset + 1} must contain at least one active sound preset."
                )
            preset_row = raw_presets[0]
            if not isinstance(preset_row, dict):
                raise HarnessError(f"Song {offset + 1} has an invalid preset entry.")
            kind = str(preset_row.get("kind", "")).lower()
            if kind not in {"analog", "virtual"}:
                raise HarnessError(
                    f"Preset {preset_row!r} has invalid kind; expected analog or virtual."
                )
            presets = [
                Preset(
                    int(preset_row["slot"]),
                    str(preset_row["name"]),
                    kind,
                    str(preset_row.get("path", "")),
                )
            ]
            if not 1 <= presets[0].slot <= 5:
                raise HarnessError("All active preset slots must be between 1 and 5.")

        index = int(row.get("index", offset + 1))
        raw_default_slot = row.get(
            "default_preset_slot",
            row.get("defaultPresetSlot", presets[0].slot),
        )
        try:
            default_slot = int(raw_default_slot)
        except (TypeError, ValueError):
            if setlist_mode:
                raise HarnessError(
                    f"Song {index} {row.get('name', '')!r} has an invalid default preset slot."
                )
            default_slot = presets[0].slot
        if default_slot not in {preset.slot for preset in presets}:
            if setlist_mode:
                raise HarnessError(
                    f"Song {index} {row.get('name', '')!r} defaults to slot {default_slot}, "
                    "which is not an active sound preset."
                )
            default_slot = presets[0].slot
        raw_next_slot = row.get("next_song_slot")
        next_slot = int(raw_next_slot) if raw_next_slot is not None else None
        if next_slot is not None and not 1 <= next_slot <= 5:
            raise HarnessError(f"Song {index} has invalid Next Song utility slot {next_slot}.")
        if next_slot in {preset.slot for preset in presets}:
            raise HarnessError(
                f"Song {index} uses slot {next_slot} as both a sound preset and Next Song utility."
            )
        songs.append(
            SongTest(
                index=index,
                entry_id=str(row.get("entry_id", f"entry-{index}")),
                song_id=str(row.get("id", f"song-{index}")),
                name=str(row.get("name", f"Song {index}")),
                path=str(row.get("path", "")),
                presets=tuple(presets),
                default_preset_slot=default_slot,
                next_song_slot=next_slot,
                deleted_slots=tuple(int(slot) for slot in row.get("deleted_slots", [])),
            )
        )

    if len({song.index for song in songs}) != len(songs):
        raise HarnessError("Song indexes must be unique within a setlist manifest.")
    if setlist_mode and len(songs) < 2:
        raise HarnessError("A setlist switching test requires at least two songs.")
    return songs


def transition_type(source: Preset, target: Preset) -> str:
    return f"{source.kind_label} -> {target.kind_label}"


def validate_worst_case_songs(songs: list[SongTest]) -> None:
    """Do not silently qualify a reduced or unrelated fixture as worst case."""
    if len(songs) != 2 or [len(song.presets) for song in songs] != [5, 1]:
        raise HarnessError("Worst-case testing requires two songs with five and one sound presets.")
    if [song.name for song in songs] != ["WORST_CASE_SONG_1", "WORST_CASE_SONG_2"]:
        raise HarnessError("Worst-case testing requires the generated WORST_CASE_SONG_1/2 fixture.")
    if any(song.next_song_slot is not None for song in songs):
        raise HarnessError("The worst-case fixture must retain all sound slots; remove utility navigation.")
    if any(preset.kind != "virtual" for song in songs for preset in song.presets):
        raise HarnessError("All six worst-case fixture presets must use virtual loops.")


def rotate_pair_tour(sequence: list[int], source_slot: int) -> list[int]:
    """Keep every directed pair while choosing the final boundary source."""
    if sequence[0] != sequence[-1]:
        raise HarnessError("A directed-pair traversal must be a closed tour.")
    if len(sequence) == 1:
        return sequence.copy()
    circuit = sequence[:-1]
    start = circuit.index(source_slot)
    return circuit[start:] + circuit[:start] + [source_slot]


def verify_active_song(
    remote: ArtemisRemote,
    expected_song_id: str,
    *,
    timeout_seconds: float = 3.0,
) -> dict[str, Any]:
    """Confirm navigation from persisted Jam state, outside timed audio windows."""
    deadline = time.monotonic() + timeout_seconds
    observed = "<unavailable>"
    attempts = 0
    while True:
        attempts += 1
        try:
            state = remote.load_manifest(timeout_seconds=max(0.01, deadline - time.monotonic()))
            observed = str(state.get("active_song_id") or "<missing songId>")
            if observed == expected_song_id:
                return {
                    "expected_song_id": expected_song_id,
                    "active_song_id": observed,
                    "verified": True,
                    "attempts": attempts,
                }
        except RemoteError as exc:
            observed = str(exc)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise HarnessError(
                f"Song navigation verification failed: expected songId {expected_song_id!r}, "
                f"observed {observed!r}. Check the setlist MIDI mapping and Jam menu "
                "assignments (FS2 Next Song, FS5 Exit)."
            )
        time.sleep(min(0.25, remaining))


def transition_ceiling_ms(
    source: Preset,
    target: Preset,
    *,
    target_profile: str,
    fixed_target_ms: float,
) -> float:
    """Return the per-command hard ceiling used during audio analysis.

    The release profile also applies median/p95/p99 gates after all samples are
    collected. The maximum is useful here for live progress and evidence
    selection; it must not be mistaken for the complete release verdict.
    """

    if target_profile == FIXED_TARGET_PROFILE:
        return float(fixed_target_ms)
    limits = RELEASE_GROUP_TARGETS.get(transition_type(source, target))
    return (limits or RELEASE_PAIR_TARGETS)["maximum_ms"]


def evaluate_release_targets(
    results: list[dict[str, Any]],
    summary: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Evaluate the report's aggregate and directed-pair release targets."""

    def finite_time(row: dict[str, Any]) -> float | None:
        value = row.get("settled_ms")
        if value is None:
            return None
        try:
            timing = float(value)
        except (TypeError, ValueError):
            return None
        return timing if math.isfinite(timing) and timing >= 0.0 else None

    def metric_passes(actual: Any, limit: float) -> bool:
        if actual is None:
            return False
        try:
            value = float(actual)
        except (TypeError, ValueError):
            return False
        return math.isfinite(value) and value >= 0.0 and value <= limit

    rows_by_group: dict[str, list[dict[str, Any]]] = {}
    for row in results:
        rows_by_group.setdefault(str(row["transition_type"]), []).append(row)

    group_evaluations: dict[str, dict[str, Any]] = {}
    for name, row in summary.items():
        count = int(row["count"])
        source_rows = rows_by_group.get(name, [])
        validity_checks = {
            "complete": len(source_rows) == count,
            "qualified": int(row.get("qualified_count", count)) == count,
            "behavior": int(row.get("correct_pass", 0)) == count,
            "measurable": int(row.get("measurable", 0)) == count,
            "finite_timing": len(source_rows) == count
            and all(finite_time(result) is not None for result in source_rows),
            "no_pops": all(result.get("pop_analysis_valid", True) and not result.get("pop_detected") for result in source_rows),
        }
        limits = RELEASE_GROUP_TARGETS.get(name)
        if limits is None:
            group_evaluations[name] = {
                "count": count,
                "target_applies": False,
                "limits": None,
                "metrics": {},
                "validity": validity_checks,
                "passed": all(validity_checks.values()),
            }
            continue

        metric_checks: dict[str, dict[str, Any]] = {}
        for metric, limit in limits.items():
            actual = row.get(metric)
            metric_checks[metric] = {
                "actual_ms": actual,
                "limit_ms": limit,
                "passed": metric_passes(actual, limit),
            }
        group_evaluations[name] = {
            "count": count,
            "target_applies": True,
            "limits": dict(limits),
            "metrics": metric_checks,
            "validity": validity_checks,
            "passed": all(validity_checks.values())
            and all(check["passed"] for check in metric_checks.values()),
        }

    pair_rows: dict[
        tuple[str, int, str, int, str, int, str, int, str, str],
        list[dict[str, Any]],
    ] = {}
    for row in results:
        scope = str(row.get("transition_scope", "preset"))
        # A full-setlist repetition produces one sample for each adjacent song
        # pair. Its concrete source preset can vary with the randomised Euler
        # circuit, so the release pair gate intentionally keys song transitions
        # by song boundary rather than fragmenting their coverage by end slot.
        source_slot = 0 if scope == "song" else int(row["source_slot"])
        source_name = "End of source song" if scope == "song" else str(row["source_name"])
        pair_type = "Song boundary" if scope == "song" else str(row["transition_type"])
        key = (
            scope,
            int(row.get("source_song_index", 1)),
            str(row.get("source_song_name", "")),
            source_slot,
            source_name,
            int(row.get("target_song_index", row.get("source_song_index", 1))),
            str(row.get("target_song_name", row.get("source_song_name", ""))),
            int(row["target_slot"]),
            str(row["target_name"]),
            pair_type,
        )
        pair_rows.setdefault(key, []).append(row)

    pair_evaluations: list[dict[str, Any]] = []
    for key, rows in sorted(pair_rows.items()):
        qualified = [row for row in rows if row.get("qualified", True)]
        timings = [timing for row in qualified if (timing := finite_time(row)) is not None]
        p95_ms = float(np.percentile(timings, 95)) if timings else None
        maximum_ms = max(timings) if timings else None
        validity_checks = {
            "qualified": len(qualified) == len(rows),
            "behavior": sum(bool(row.get("correct_switch")) for row in qualified) == len(rows),
            "measurable": sum(bool(row.get("measurable")) for row in qualified) == len(rows),
            "finite_timing": len(timings) == len(rows),
            "no_pops": all(row.get("pop_analysis_valid", True) and not row.get("pop_detected") for row in rows),
        }
        metric_checks = {
            "p95_ms": {
                "actual_ms": p95_ms,
                "limit_ms": RELEASE_PAIR_TARGETS["p95_ms"],
                "passed": metric_passes(p95_ms, RELEASE_PAIR_TARGETS["p95_ms"]),
            },
            "maximum_ms": {
                "actual_ms": maximum_ms,
                "limit_ms": RELEASE_PAIR_TARGETS["maximum_ms"],
                "passed": metric_passes(maximum_ms, RELEASE_PAIR_TARGETS["maximum_ms"]),
            },
        }
        pair_evaluations.append(
            {
                "transition_scope": key[0],
                "source_song_index": key[1],
                "source_song_name": key[2],
                "source_slot": key[3],
                "source_name": key[4],
                "target_song_index": key[5],
                "target_song_name": key[6],
                "target_slot": key[7],
                "target_name": key[8],
                "transition_type": key[9],
                "count": len(rows),
                "metrics": metric_checks,
                "validity": validity_checks,
                "passed": all(validity_checks.values())
                and all(check["passed"] for check in metric_checks.values()),
            }
        )

    minimum_pair_samples = min((row["count"] for row in pair_evaluations), default=0)
    coverage_passed = bool(pair_evaluations) and minimum_pair_samples >= RELEASE_MIN_PAIR_SAMPLES
    targets_passed = (
        bool(group_evaluations)
        and all(row["passed"] for row in group_evaluations.values())
        and bool(pair_evaluations)
        and all(row["passed"] for row in pair_evaluations)
    )
    return {
        "profile": RELEASE_TARGET_PROFILE,
        "measurement": "command-to-settled-audio proxy for cutover",
        "group_targets": {name: dict(limits) for name, limits in RELEASE_GROUP_TARGETS.items()},
        "pair_targets": dict(RELEASE_PAIR_TARGETS),
        "groups": group_evaluations,
        "pairs": pair_evaluations,
        "coverage": {
            "minimum_samples_per_pair": RELEASE_MIN_PAIR_SAMPLES,
            "observed_minimum_samples_per_pair": minimum_pair_samples,
            "passed": coverage_passed,
        },
        "runtime_integrity": {
            "evaluated": False,
            "passed": None,
            "reason": (
                "Houston retry/recovery/fallback and device XRUN telemetry is archived "
                "but is not yet parsed authoritatively by this harness. PortAudio stream "
                "faults still fail the run."
            ),
        },
        "targets_passed": targets_passed,
        "passed": targets_passed and coverage_passed,
    }


def create_trigger(args: argparse.Namespace, channel: int) -> Trigger:
    if args.trigger == "mido":
        if not args.midi_port:
            raise HarnessError("--midi-port is required with --trigger mido.")
        if args.switching_mode == "helix-lt":
            return HelixLtMidoTrigger(args.midi_port, channel)
        return MidoTrigger(args.midi_port, channel)
    if args.switching_mode != "artemis":
        raise HarnessError("The Helix LT switching mode requires --trigger mido.")
    raise HarnessError("Unsupported MIDI transport")


def wait_remaining(started: float, duration: float) -> None:
    remaining = duration - (time.monotonic() - started)
    if remaining > 0:
        time.sleep(remaining)


def begin_bounded_capture_window(
    capture: DuplexCapture,
    sample_rate: int,
    *,
    preroll_seconds: float = CAPTURE_PREROLL_SECONDS,
) -> None:
    """Start a bounded window with enough source audio before its trigger."""

    capture.discard()
    required_frames = max(1, round(sample_rate * preroll_seconds))
    deadline = time.monotonic() + max(0.25, preroll_seconds * 4.0)
    while capture.retained_frames() < required_frames:
        if time.monotonic() >= deadline:
            raise HarnessError("Timed out while collecting transition capture pre-roll.")
        time.sleep(min(0.005, max(0.001, preroll_seconds / 4.0)))


def evidence_score(result: dict[str, Any]) -> tuple[int, float]:
    """Prefer behavior failures, then unmeasurable/slow, then worst passing time."""

    if result.get("pop_detected"):
        severity = 5
    elif result.get("qualified", True) and not result.get("correct_switch"):
        severity = 4
    elif not result.get("qualified", True):
        severity = 3
    elif not result.get("measurable"):
        severity = 2
    elif not result.get("speed_pass"):
        severity = 1
    else:
        severity = 0
    settled = result.get("settled_ms")
    return severity, float(settled) if settled is not None else -1.0


def annotate_transition_qualification(
    result: dict[str, Any],
    source_precondition_valid: bool,
) -> None:
    """Classify a result without blaming a command for an unknown source state.

    Directed-pair passes intentionally chain their transitions. If one target
    is not reached, the following sample no longer starts at its advertised
    source and its latency/behavior verdict is not qualified. A successful
    destination match still re-establishes confidence for the next sample.
    """

    qualified = bool(source_precondition_valid)
    result["source_precondition_valid"] = qualified
    result["qualified"] = qualified
    if not qualified:
        result["invalid_reason"] = (
            "Source precondition was not established after the preceding activation; "
            "this sample is excluded from behavior and latency summaries."
        )
        result["failure_class"] = "invalid-source-precondition"
        result["restored_source_confidence"] = bool(result.get("correct_switch"))
    elif not result.get("correct_switch"):
        result["failure_class"] = "behavior-failure"
    elif not result.get("measurable"):
        result["failure_class"] = "unmeasurable-transition"
    elif not result.get("speed_pass"):
        result["failure_class"] = "slow-transition"
    else:
        result["failure_class"] = "pass"


def annotate_pop_failure(result: dict[str, Any]) -> None:
    """Fail on a transient candidate or insufficient pop evidence."""

    if result.get("failure_class") == "capture-stream-fault":
        result["pop_analysis_valid"] = False
        result["pop_verdict"] = "unmeasurable"
        return
    if result.get("pop_analysis_valid") is False:
        result["failure_class"] = "pop-unmeasurable"
        result["failure"] = "Pop analysis has insufficient or invalid audio evidence."
        result["correct_switch"] = False
        result["speed_pass"] = False
        return
    if not result.get("pop_detected"):
        return
    result["failure_class"] = "audible-pop"
    message = "Suspected pop/click transient detected in captured transition audio; listening confirmation required."
    previous = result.get("failure")
    result["failure"] = f"{previous} {message}" if previous else message


def write_wav(path: Path, audio: np.ndarray, sample_rate: int) -> None:
    clipped = np.clip(audio, -1.0, 1.0)
    pcm = np.round(clipped * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as output:
        output.setnchannels(audio.shape[1])
        output.setsampwidth(2)
        output.setframerate(sample_rate)
        output.writeframes(pcm.tobytes())


def save_transition_audio(
    result_dir: Path,
    audio: np.ndarray,
    sample_rate: int,
    metadata: dict[str, Any],
) -> dict[str, Any]:
    """Persist one capture immediately, retaining only its index in memory."""
    filename = (
        f"transitions/{int(metadata['transitionIndex']):06d}_{metadata['transitionScope']}"
        f"_song{int(metadata['sourceSongIndex'])}_S{int(metadata['sourceSlot'])}"
        f"_to_song{int(metadata['targetSongIndex'])}_S{int(metadata['targetSlot'])}.wav"
    )
    destination = result_dir / filename
    destination.parent.mkdir(exist_ok=True)
    if destination.exists():
        raise HarnessError(f"Refusing to overwrite transition evidence: {destination}")
    write_wav(destination, audio, sample_rate)
    return {**metadata, "file": filename, "sampleRate": sample_rate}


def format_time(value: float | None) -> str:
    return "UNMEASURABLE" if value is None else f"{value:8.3f} ms"


def device_timing_from_response(payload: dict[str, Any]) -> dict[str, Any] | None:
    """Reduce a prepared-scene activation record to stable report fields."""

    record = payload.get("record")
    if not isinstance(record, dict):
        return None
    phases = record.get("phaseTimingsMs")
    phases = phases if isinstance(phases, dict) else {}
    accepted = record.get("acceptedMonotonicNs")
    finished = record.get("monotonicNs")
    accepted_to_activation_ms = None
    if all(isinstance(value, (int, float)) and not isinstance(value, bool)
           for value in (accepted, finished)):
        accepted_to_activation_ms = (float(finished) - float(accepted)) / 1_000_000.0
    return {
        "available": True,
        "activation_id": record.get("activationId"),
        "transition_id": record.get("transitionId"),
        "mode": record.get("mode"),
        "timestamp": record.get("timestamp"),
        "total_ms": phases.get("totalMs", accepted_to_activation_ms),
        "audio_committed_ms": phases.get("audioCommittedMs"),
        "accepted_to_activation_ms": accepted_to_activation_ms,
        "phase_timings_ms": phases,
    }


def format_device_timing(result: dict[str, Any]) -> str:
    device = result.get("device_timing")
    if not isinstance(device, dict):
        return "UNAVAILABLE"
    total = device.get("total_ms")
    audio = device.get("audio_committed_ms")
    if total is None:
        return "UNAVAILABLE"
    text = f"{float(total):.3f} ms"
    return text if audio is None else f"{text} (audio {float(audio):.3f} ms)"


def format_transition_time(result: dict[str, Any], channel: int | None = None) -> str:
    """Separate an indistinguishable signal from a target that never settled."""
    times = result.get("channel_settled_ms", [])
    distinguishable = result.get("channel_measurable", [])
    if channel is not None:
        value = times[channel] if channel < len(times) else None
        if value is None and channel < len(distinguishable) and distinguishable[channel]:
            return "NOT SETTLED"
        return format_time(value)
    if any(
        measurable and (index >= len(times) or times[index] is None)
        for index, measurable in enumerate(distinguishable)
    ):
        return "NOT SETTLED"
    return format_time(result.get("settled_ms"))


def format_pop_result(result: dict[str, Any]) -> str:
    if result.get("pop_analysis_valid") is False:
        return "UNMEASURABLE"
    return "True" if result.get("pop_detected") else "False"


def format_progress(
    index: int,
    count: int,
    source_slot: int,
    target_slot: int,
    repetition: int,
    repetitions: int,
    result: dict[str, Any],
) -> str:
    """Render the result immediately after one bounded transition analysis."""

    if not result.get("qualified", True):
        behavior = "INVALID"
        speed = "INVALID"
    else:
        behavior = "PASS" if result.get("correct_switch") else "FAIL"
        speed = "PASS" if result.get("speed_pass") else "FAIL"
    target = result.get("target_ms")
    ceiling = "" if target is None else f" <= {float(target):.3f} ms"
    pop = format_pop_result(result)
    device_text = format_device_timing(result)
    return (
        f"  {index:03d}/{count}: S{source_slot} -> S{target_slot} "
        f"(repeat {repetition}/{repetitions}) | settled "
        f"{format_transition_time(result).strip()} | behavior {behavior} | "
        f"ceiling{ceiling} {speed} | device {device_text} | POP: {pop}"
    )


def render_report(
    manifest: dict[str, Any],
    presets: list[Preset],
    references: dict[Any, Any],
    results: list[dict[str, Any]],
    summary: dict[str, dict[str, Any]],
    target_ms: float,
    failure: str | None,
    started_at: str,
    finished_at: str,
    *,
    interruption: str | None = None,
    target_profile: str = FIXED_TARGET_PROFILE,
    release_evaluation: dict[str, Any] | None = None,
    songs: list[SongTest] | None = None,
    summaries_by_scope: dict[str, dict[str, dict[str, Any]]] | None = None,
) -> str:
    setlist = manifest.get("setlist") if isinstance(manifest.get("setlist"), dict) else None
    lines = [
        f"Artemis preset switching test v{VERSION}",
        (
            f"Setlist: {setlist.get('name', 'Selected Setlist')} ({len(songs or [])} songs)"
            if setlist
            else f"Song: {manifest.get('active_song_name', 'Current Jam Song')}"
        ),
        f"UTC period: {started_at} to {finished_at}",
    ]
    if target_profile == RELEASE_TARGET_PROFILE:
        lines.extend(
            [
                "Target profile: RELEASE (current command-to-settled-audio cutover proxy)",
                *[
                    f"  {name}: median <= {limits['median_ms']:.3f} ms; "
                    f"p95 <= {limits['p95_ms']:.3f} ms; "
                    f"p99 <= {limits['p99_ms']:.3f} ms; "
                    f"max <= {limits['maximum_ms']:.3f} ms"
                    for name, limits in RELEASE_GROUP_TARGETS.items()
                ],
                f"  Every directed pair: p95 <= {RELEASE_PAIR_TARGETS['p95_ms']:.3f} ms; "
                f"max <= {RELEASE_PAIR_TARGETS['maximum_ms']:.3f} ms",
                f"  Qualification coverage: >= {RELEASE_MIN_PAIR_SAMPLES} samples per directed pair",
                "",
            ]
        )
    else:
        lines.extend(
            [
                f"Target profile: FIXED <= {target_ms:.3f} ms from preset command send "
                "to settled captured audio",
                "",
            ]
        )
    if interruption:
        lines.extend(["TEST RESULT: INTERRUPTED", f"Interruption: {interruption}"])
        if failure:
            lines.append(f"Cleanup failure: {failure}")
        lines.append("")
    elif failure:
        lines.extend(["TEST RESULT: FAIL", f"Failure: {failure}", ""])

    lines.append("Preset calibration / signal health")
    if references:
        calibration_songs = songs or [
            SongTest(1, "current-song", "current-song", "", "", tuple(presets), presets[0].slot)
        ]
        for song in calibration_songs:
            if songs:
                lines.append(f"  Song {song.index}: {song.name}")
            for preset in song.presets:
                reference = references.get((song.index, preset.slot), references.get(preset.slot))
                prefix = "    " if songs else "  "
                if reference is None:
                    lines.append(
                        f"{prefix}Slot {preset.slot}: {preset.name} [{preset.kind_label}] - NOT CAPTURED"
                    )
                    continue
                states = [
                    "PASS" if reference.signal_ok[index] and not reference.clipped[index] else "FAIL"
                    for index in range(len(reference.rms))
                ]
                lines.append(
                    f"{prefix}Slot {preset.slot}: {preset.name} [{preset.kind_label}] - "
                    f"L {states[0]} rms={reference.rms[0]:.6f} peak={reference.peak[0]:.6f}; "
                    f"R {states[1]} rms={reference.rms[1]:.6f} peak={reference.peak[1]:.6f}"
                )
    else:
        lines.append("  No calibration references were completed.")

    lines.extend(["", "Measured ordered transitions"])
    for index, row in enumerate(results, 1):
        if not row.get("qualified", True):
            behavior = "INVALID"
            speed = "INVALID"
        else:
            behavior = "PASS" if row.get("correct_switch") else "FAIL"
            speed = "PASS" if row.get("speed_pass") else "FAIL"
        timing_text = format_transition_time(row)
        measurable = " (unmeasurable)" if timing_text == "UNMEASURABLE" else ""
        row_target_ms = float(row.get("target_ms", target_ms))
        scope = str(row.get("transition_scope", "preset"))
        source_song = str(row.get("source_song_name", ""))
        target_song = str(row.get("target_song_name", source_song))
        song_label = (
            f"{source_song} -> {target_song} | "
            if scope == "song"
            else (f"{source_song} | " if source_song else "")
        )
        lines.append(
            f"  {index:02d}. {scope.upper()} | {song_label}"
            f"S{row['source_slot']} {row['source_name']} -> "
            f"S{row['target_slot']} {row['target_name']} [{row['transition_type']}] | "
            f"L {format_transition_time(row, 0)}, R {format_transition_time(row, 1)}, "
            f"settled {timing_text} | behavior {behavior} | "
            f"ceiling <= {row_target_ms:.3f} ms {speed}{measurable} | "
            f"device {format_device_timing(row)} | POP: "
            f"{format_pop_result(row)}"
        )
        if row.get("failure"):
            lines.append(f"      {row['failure']}")
        if row.get("invalid_reason"):
            lines.append(f"      {row['invalid_reason']}")

    def append_summary(title: str, rows: dict[str, dict[str, Any]]) -> None:
        lines.extend(["", title])
        for name, row in rows.items():
            append_summary_row(name, row)

    def append_summary_row(name: str, row: dict[str, Any]) -> None:
        qualified_count = row.get("qualified_count", row["count"])
        behavior_status = (
            "PASS"
            if qualified_count > 0 and row["correct_pass"] == qualified_count
            else "FAIL"
        )
        ceiling_status = (
            "PASS"
            if qualified_count > 0 and row["speed_pass"] == qualified_count
            else "FAIL"
        )
        lines.append(
            f"  {name}: {row['count']} commands; qualified {qualified_count}/{row['count']}; "
            f"invalid follow-ons {row.get('invalid_count', 0)}; "
            f"behavior {row['correct_pass']}/{qualified_count} {behavior_status}; "
            f"within hard ceiling {row['speed_pass']}/{qualified_count} {ceiling_status}; "
            f"measurable {row['measurable']}/{qualified_count}; "
            f"pops {row.get('pops', 0)}/{row['count']}; "
            f"qualified average {format_time(row['average_ms'])}; median {format_time(row['median_ms'])}; "
            f"p95 {format_time(row['p95_ms'])}; p99 {format_time(row['p99_ms'])}; "
            f"max {format_time(row['maximum_ms'])}"
        )
        lines.append(
            f"      behavior-pass latency ({row.get('behavior_timing_count', 0)} samples): "
            f"average {format_time(row.get('behavior_average_ms'))}; "
            f"median {format_time(row.get('behavior_median_ms'))}; "
            f"p95 {format_time(row.get('behavior_p95_ms'))}; "
            f"p99 {format_time(row.get('behavior_p99_ms'))}; "
            f"max {format_time(row.get('behavior_maximum_ms'))}"
        )
    if summaries_by_scope:
        if summaries_by_scope.get("preset"):
            append_summary("Preset-switch summary by audio type", summaries_by_scope["preset"])
        if summaries_by_scope.get("song"):
            append_summary("Song-switch summary by audio type", summaries_by_scope["song"])
    else:
        append_summary("Summary by preset type", summary)
    if target_profile == RELEASE_TARGET_PROFILE and release_evaluation:
        lines.extend(["", "Release audio target evaluation"])
        for name, row in release_evaluation.get("groups", {}).items():
            validity_passed = all(row.get("validity", {}).values())
            if not row.get("target_applies", True):
                lines.append(
                    f"  {name}: validity {'PASS' if validity_passed else 'FAIL'}; "
                    "no category distribution target (directed-pair gate applies)"
                )
                continue
            metric_parts = []
            for metric in ("median_ms", "p95_ms", "p99_ms", "maximum_ms"):
                check = row["metrics"][metric]
                actual = check.get("actual_ms")
                actual_text = "UNMEASURABLE" if actual is None else f"{float(actual):.3f}"
                metric_parts.append(
                    f"{RELEASE_METRIC_LABELS[metric]} {actual_text} <= "
                    f"{float(check['limit_ms']):.3f} ms "
                    f"{'PASS' if check['passed'] else 'FAIL'}"
                )
            lines.append(
                f"  {name}: validity {'PASS' if validity_passed else 'FAIL'}; "
                + "; ".join(metric_parts)
                + f" => {'PASS' if row.get('passed') else 'FAIL'}"
            )

        pairs = release_evaluation.get("pairs", [])
        pair_passes = sum(bool(row.get("passed")) for row in pairs)
        lines.append(
            f"  Directed-pair gate: {pair_passes}/{len(pairs)} PASS "
            f"(p95 <= {RELEASE_PAIR_TARGETS['p95_ms']:.3f} ms; "
            f"max <= {RELEASE_PAIR_TARGETS['maximum_ms']:.3f} ms)"
        )
        for row in pairs:
            if row.get("passed"):
                continue
            p95 = row["metrics"]["p95_ms"].get("actual_ms")
            maximum = row["metrics"]["maximum_ms"].get("actual_ms")
            p95_text = "UNMEASURABLE" if p95 is None else f"{float(p95):.3f} ms"
            max_text = "UNMEASURABLE" if maximum is None else f"{float(maximum):.3f} ms"
            validity = all(row.get("validity", {}).values())
            if row.get("transition_scope") == "song":
                pair_label = (
                    f"{row.get('source_song_name', 'Source song')} -> "
                    f"{row.get('target_song_name', 'Target song')}"
                )
            else:
                pair_label = (
                    f"S{row['source_slot']} {row['source_name']} -> "
                    f"S{row['target_slot']} {row['target_name']}"
                )
            lines.append(
                f"    FAIL {pair_label}: validity {'PASS' if validity else 'FAIL'}; "
                f"p95 {p95_text}; max {max_text}"
            )

        coverage = release_evaluation.get("coverage", {})
        lines.append(
            f"  Coverage: minimum {coverage.get('observed_minimum_samples_per_pair', 0)}/"
            f"{coverage.get('minimum_samples_per_pair', RELEASE_MIN_PAIR_SAMPLES)} samples per pair "
            f"{'PASS' if coverage.get('passed') else 'FAIL'}"
        )
        runtime_integrity = release_evaluation.get("runtime_integrity", {})
        lines.append(
            "  Runtime integrity gate: NOT EVALUATED - "
            + str(runtime_integrity.get("reason") or "runtime telemetry is unavailable")
        )
    if results and not failure and not interruption:
        if target_profile == RELEASE_TARGET_PROFILE:
            overall = bool(release_evaluation and release_evaluation.get("passed"))
        else:
            overall = all(
                row.get("qualified") and row.get("correct_switch") and row.get("speed_pass")
                for row in results
            )
        lines.extend(["", f"TEST RESULT: {'PASS' if overall else 'FAIL'}"])
    lines.append("")
    return "\n".join(lines)


def git_revision() -> str | None:
    completed = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=SCRIPT_DIR.parent,
        capture_output=True,
        text=True,
        check=False,
    )
    return completed.stdout.strip() if completed.returncode == 0 else None


def run(args: argparse.Namespace) -> int:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    result_dir = Path(args.results_dir).expanduser().resolve() / f"preset_switching_{stamp}"
    result_dir.mkdir(parents=True, exist_ok=False)
    print(f"Results: {result_dir}")

    ssh_options = [
        "-o", "ControlMaster=auto",
        # Keep the authenticated master alive through a full 100-traversal run
        # so final/interrupt log collection does not prompt for the password again.
        "-o", "ControlPersist=7200",
        "-o", f"ControlPath={os.environ.get('ARTEMIS_SSH_CONTROL_PATH', f'/tmp/artemis-preset-switch-{os.getpid()}-%C')}",
    ]
    remote = None if args.no_remote else ArtemisRemote(args.artemis_host, args.data_root, ssh_options)
    log_snapshot: dict[str, Any] = {}
    capture: DuplexCapture | None = None
    trigger: Trigger | None = None
    manifest: dict[str, Any] = {}
    songs: list[SongTest] = []
    presets: list[Preset] = []
    references: dict[tuple[int, int], Any] = {}
    results: list[dict[str, Any]] = []
    summary: dict[str, dict[str, Any]] = {}
    summaries_by_scope: dict[str, dict[str, dict[str, Any]]] = {}
    release_evaluation: dict[str, Any] = {}
    capture_evidence_audio: np.ndarray | None = None
    capture_evidence_metadata: dict[str, Any] = {}
    capture_evidence_rank: tuple[int, float] | None = None
    classified_capture_evidence: dict[
        tuple[str, str, int, int, int, int], tuple[tuple[int, float], np.ndarray, dict[str, Any]]
    ] = {}
    classified_capture_metadata: list[dict[str, Any]] = []
    transition_captures: list[dict[str, Any]] = []
    calibration_evidence_metadata: list[dict[str, Any]] = []
    positioning_checks: list[dict[str, Any]] = []
    navigation_checks: list[dict[str, Any]] = []
    measurement_frames_total = 0
    max_transition_capture_frames = 0
    failure: str | None = None
    interruption: str | None = None
    run_phase = "startup"
    planned_transition_count: int | None = None
    started_at = iso_now()
    test_metadata: dict[str, Any] = {
        "version": VERSION,
        "started_at": started_at,
        "git_revision": git_revision(),
        "target_profile": args.target_profile,
        "fixed_target_ms": args.target_ms,
        "interval_seconds": args.interval,
        "song_interval_seconds": args.song_interval,
        "setlist_wait_seconds": args.setlist_wait,
        "requested_setlist": args.setlist,
        "signal_output_channels": [
            args.signal_output,
            *([args.signal_output_b] if args.signal_output_b else []),
        ],
        "reference_seconds": args.reference_seconds,
        "minimum_rms": args.minimum_rms,
        "calibration_settle_seconds": args.calibration_settle,
        "calibration_passes": args.calibration_passes,
        "capture_blocksize": args.blocksize,
        "song_navigation": args.song_navigation,
        "song_menu_wait_seconds": args.song_menu_wait,
        "worst_case_fixture": args.worst_case,
        "save_all_transitions": args.save_all_transitions,
        "settle_hold_ms": args.settle_hold_ms,
        "smoothing_ms": args.smoothing_ms,
        "pair_repetitions": args.pair_repetitions,
        "execution_status": "running",
        "interrupted": False,
        "interruption_phase": None,
        "planned_transition_count": None,
        "completed_transition_count": 0,
        "release_targets": (
            {
                "groups": RELEASE_GROUP_TARGETS,
                "directed_pairs": RELEASE_PAIR_TARGETS,
                "minimum_samples_per_pair": RELEASE_MIN_PAIR_SAMPLES,
            }
            if args.target_profile == RELEASE_TARGET_PROFILE
            else None
        ),
    }

    try:
        run_phase = "manifest discovery"
        if remote is not None:
            if args.setlist:
                print(f"Reading setlist {args.setlist!r} from {args.artemis_host} ...")
                manifest = remote.load_setlist_manifest(args.setlist)
            else:
                print(f"Reading current song from {args.artemis_host} ...")
                manifest = remote.load_manifest()
            log_snapshot = remote.log_snapshot()
        elif args.manifest:
            manifest = load_local_manifest(Path(args.manifest))
        else:
            raise HarnessError("--manifest is required when --no-remote is used.")

        songs = manifest_songs(manifest)
        missing_quiet_songs = set(args.quiet_pop_song) - {song.name for song in songs}
        if missing_quiet_songs:
            raise HarnessError(f"Quiet-pop songs not in this setlist: {sorted(missing_quiet_songs)}")
        if args.quiet_pop_labels and len(args.quiet_pop_song) != 1:
            raise HarnessError("Quiet-pop labels require exactly one --quiet-pop-song.")
        if args.worst_case:
            validate_worst_case_songs(songs)
        uses_pc_menu = args.song_navigation == "pc-menu" or any(
            song.next_song_slot is None for song in songs[:-1]
        )
        menu_reset_slot = pc_menu_reset_slot(songs[0]) if uses_pc_menu else None
        presets = [preset for song in songs for preset in song.presets]
        test_metadata.update(
            manifest=manifest,
            presets=[asdict(preset) for preset in songs[0].presets] if len(songs) == 1 else [],
            songs=[
                {
                    **asdict(song),
                    "presets": [asdict(preset) for preset in song.presets],
                }
                for song in songs
            ],
        )
        setlist_mode = len(songs) > 1 or str(manifest.get("mode", "")).lower() == "setlist"
        if setlist_mode and args.switching_mode != "artemis":
            raise HarnessError("Setlist traversal is supported only in Artemis switching mode.")
        setlist_midi = manifest.get("setlist", {}).get("midi", {}) if setlist_mode else {}
        if setlist_mode:
            try:
                setlist_midi = {
                    "controller": int(setlist_midi["controller"]),
                    "value": int(setlist_midi["value"]),
                }
            except (KeyError, TypeError, ValueError):
                raise HarnessError(
                    "The setlist manifest must include setlist.midi controller and value."
                ) from None
            if not all(0 <= value <= 127 for value in setlist_midi.values()):
                raise HarnessError("The setlist MIDI controller and value must be between 0 and 127.")
        midi = manifest.get("midi", {})
        if str(midi.get("mode", "thru")).lower() == "off":
            raise HarnessError("Houston MIDI input mode is Off. Enable MIDI input before testing.")
        midi_channel = args.midi_channel or int(midi.get("channel", 1))
        if not 1 <= midi_channel <= 16:
            raise HarnessError(f"Invalid MIDI channel: {midi_channel}")

        run_phase = "audio and MIDI setup"
        device_index, device_info = resolve_audio_device(args.audio_device)
        signal_output_channels = (
            (args.signal_output, args.signal_output_b)
            if args.signal_output_b
            else (args.signal_output,)
        )
        if any(channel < 1 for channel in signal_output_channels):
            raise HarnessError("Signal output channels must be positive one-based channel numbers.")
        if len(set(signal_output_channels)) != len(signal_output_channels):
            raise HarnessError("Primary and secondary signal outputs must be different channels.")
        if int(device_info.get("max_input_channels", 0)) < CAPTURE_INPUT_CHANNELS:
            raise HarnessError(
                f"The selected audio interface does not expose {CAPTURE_INPUT_CHANNELS} capture channels."
            )
        highest_signal_output = max(signal_output_channels)
        if int(device_info.get("max_output_channels", 0)) < highest_signal_output:
            raise HarnessError(
                f"The selected interface has only {device_info.get('max_output_channels')} outputs; "
                f"output {highest_signal_output} was requested."
            )
        exact_period = args.sample_rate / args.frequency
        period_frames = round(exact_period)
        if abs(exact_period - period_frames) > 1e-9 or period_frames < 4:
            raise HarnessError("--frequency must divide --sample-rate exactly and yield at least four frames per period.")

        print(
            f"Audio: {device_info['name']} at {args.sample_rate} Hz; {args.waveform} wave on outputs "
            f"{', '.join(str(channel) for channel in signal_output_channels)} "
            f"at {20 * math.log10(args.amplitude):.1f} dBFS peak each"
        )
        print(f"Trigger: {args.switching_mode} via {args.trigger} on MIDI channel {midi_channel}")
        if setlist_mode:
            print(
                f"Setlist: {manifest.get('setlist', {}).get('name', 'Selected Setlist')} "
                f"({len(songs)} songs; MIDI CC {setlist_midi['controller']},{setlist_midi['value']})"
            )
        for song in songs:
            print(
                f"Song {song.index}/{len(songs)}: {song.name}: "
                + ", ".join(f"S{p.slot} {p.name} ({p.kind_label})" for p in song.presets)
                + ("; Next Song via PC 7 from Jam menu" if args.song_navigation == "pc-menu" or song.next_song_slot is None
                   else f"; Next Song utility S{song.next_song_slot}" if song.next_song_slot and args.song_navigation == "auto"
                   else "; Next Song via PC footswitch gesture")
            )

        output_channels = highest_signal_output
        capture = DuplexCapture(
            device_index,
            args.sample_rate,
            CAPTURE_INPUT_CHANNELS,
            output_channels,
            args.signal_output,
            period_frames,
            args.amplitude,
            args.blocksize,
            args.signal_output_b or None,
            args.waveform,
            args.capture_latency,
        )
        trigger = create_trigger(args, midi_channel)
        test_metadata.update(
            switching_mode=args.switching_mode,
            trigger=getattr(trigger, "name", args.trigger),
            midi_channel=midi_channel,
            audio_device=device_info,
            sample_rate=args.sample_rate,
            capture_latency=args.capture_latency,
            stimulus_waveform=args.waveform,
            stimulus_frequency=args.frequency,
            stimulus_amplitude=args.amplitude,
            # Legacy keys remain readable by saved-run replay.
            square_wave_frequency=args.frequency,
            square_wave_amplitude=args.amplitude,
            square_wave_amplitude_dbfs=20 * math.log10(args.amplitude),
            signal_output_channel=args.signal_output,
            signal_output_channels=list(signal_output_channels),
        )
        if args.reference_run:
            references, evidence, stock_wav = load_calibration(
                args.reference_run, test_metadata,
                {(song.index, p.slot): p for song in songs for p in song.presets},
            )
            if evidence["historiesPerPreset"] != args.calibration_passes:
                raise HarnessError("Reference history count differs from --calibration-passes.")
            shutil.copyfile(stock_wav, result_dir / "calibration.wav")
            calibration_evidence_metadata.extend(evidence["segments"])
            test_metadata["fixed_reference"] = {
                "run": str(args.reference_run.resolve()),
                "sha256": hashlib.sha256((result_dir / "calibration.wav").read_bytes()).hexdigest(),
            }
        capture.start()
        time.sleep(0.25)

        def check_song(song: SongTest, phase: str) -> None:
            check: dict[str, Any] = {
                "phase": phase,
                "song_index": song.index,
                "expected_song_id": song.song_id,
                "checked_at": iso_now(),
            }
            navigation_checks.append(check)
            if remote is None:
                check.update(verified=None, reason="--no-remote; device state unavailable")
                return
            try:
                check.update(verify_active_song(remote, song.song_id))
            except HarnessError as exc:
                check.update(verified=False, error=str(exc))
                raise

        def load_test_start() -> None:
            assert trigger is not None
            if setlist_mode:
                trigger.load_setlist(int(setlist_midi["controller"]), int(setlist_midi["value"]))
                time.sleep(args.setlist_wait)
                check_song(songs[0], "setlist load")
                if uses_pc_menu:
                    # Activate a sound other than S5. FS5 then exits the menu,
                    # selects sound S5, or selects an explicitly deleted slot;
                    # none opens the menu or invokes a utility. Calibration
                    # always selects a real sound again before recording.
                    trigger.activate(menu_reset_slot, capture.clock, args.tap_ms)
                    time.sleep(args.calibration_settle)
                    trigger.exit_song_menu(capture.clock, args.tap_ms)
                    time.sleep(args.calibration_settle)
            else:
                trigger.enter_jam()
                time.sleep(args.jam_wait)

        calibration_songs = songs
        calibration_segments: list[np.ndarray] = []
        calibration_evidence_offset = 0
        if args.reference_run:
            print(f"Using stock stereo references from {args.reference_run}.")
            calibration_songs = []
            if not setlist_mode:
                load_test_start()
        else:
            load_test_start()
            print(f"Calibrating both output channels for {len(songs)} song(s) "
                  f"across {args.calibration_passes} activation histories ...")
        for song_offset, song in enumerate(calibration_songs):
            run_phase = f"baseline capture for song {song.index}/{len(songs)} ({song.name})"
            # Complete and validate one song before navigating onward. A bad
            # baseline in the opening song therefore aborts immediately rather
            # than spending time walking the rest of the setlist first.
            capture.discard()
            calibration_times: dict[int, list[tuple[float, float]]] = {
                preset.slot: [] for preset in song.presets
            }
            previous_slot: int | None = None
            for history_index in range(args.calibration_passes):
                calibration_order = list(song.presets)
                if history_index:
                    offset = history_index % len(calibration_order)
                    calibration_order = list(
                        reversed(calibration_order[offset:] + calibration_order[:offset])
                    )
                    if len(calibration_order) > 1 and calibration_order[0].slot == previous_slot:
                        calibration_order = calibration_order[1:] + calibration_order[:1]
                for preset in calibration_order:
                    operation_start = time.monotonic()
                    trigger.activate(preset.slot, capture.clock, args.tap_ms)
                    wait_remaining(operation_start, args.calibration_settle)
                    reference_start = capture.clock()
                    time.sleep(args.reference_seconds)
                    reference_end = capture.clock()
                    calibration_times[preset.slot].append((reference_start, reference_end))
                    previous_slot = preset.slot
                    print(
                        f"  captured song {song.index} {song.name}, S{preset.slot} {preset.name} "
                        f"(history {history_index + 1}/{args.calibration_passes})"
                    )

            # Keep the audio and timestamp conversion on one immutable capture
            # boundary. The callback can otherwise append a block between
            # those two reads and truncate the final reference window.
            calibration_capture = capture.snapshot_and_reset()
            audio_so_far = calibration_capture.audio()[
                :, [channel - 1 for channel in MEASURED_INPUT_CHANNELS]
            ]
            calibration_frame_ranges: dict[int, list[tuple[int, int]]] = {
                preset.slot: [] for preset in song.presets
            }
            for preset in song.presets:
                for history_index, (start_time, end_time) in enumerate(
                    calibration_times[preset.slot]
                ):
                    start_frame = calibration_capture.time_to_frame(start_time)
                    end_frame = calibration_capture.time_to_frame(end_time)
                    calibration_frame_ranges[preset.slot].append((start_frame, end_frame))
                    segment = audio_so_far[start_frame:end_frame].copy()
                    calibration_segments.append(segment)
                    calibration_evidence_metadata.append(
                        {
                            "songIndex": song.index,
                            "songName": song.name,
                            "slot": preset.slot,
                            "name": preset.name,
                            "history": history_index + 1,
                            "phaseOriginFrame": calibration_capture.phase_origin_frame,
                            "sourceStartFrame": start_frame,
                            "sourceEndFrame": end_frame,
                            "evidenceStartFrame": calibration_evidence_offset,
                            "evidenceEndFrame": calibration_evidence_offset + len(segment),
                        }
                    )
                    calibration_evidence_offset += len(segment)

            # Refresh the bounded evidence file before validation so a failing
            # song still leaves all baseline audio captured up to that point.
            if calibration_segments:
                write_wav(
                    result_dir / "calibration.wav",
                    np.concatenate(calibration_segments, axis=0),
                    args.sample_rate,
                )

            for preset in song.presets:
                key = (song.index, preset.slot)
                reference = build_reference_history(
                    preset,
                    audio_so_far,
                    calibration_frame_ranges[preset.slot],
                    period_frames,
                    minimum_rms=args.minimum_rms,
                    phase_origin_frame=calibration_capture.phase_origin_frame,
                )
                references[key] = reference
                if not bool(np.all(reference.signal_ok)):
                    raise HarnessError(
                        f"Signal verification failed for song {song.index} {song.name}, "
                        f"S{preset.slot} {preset.name}: RMS L={reference.rms[0]:.6f}, "
                        f"R={reference.rms[1]:.6f}; minimum is {args.minimum_rms:.6f}."
                    )
                if bool(np.any(reference.clipped)):
                    raise HarnessError(
                        f"Signal verification failed for song {song.index} {song.name}, "
                        f"S{preset.slot} {preset.name}: clipping detected "
                        f"(peaks L={reference.peak[0]:.6f}, R={reference.peak[1]:.6f})."
                    )

            print(
                f"Baseline PASS for song {song.index}/{len(songs)}: {song.name} "
                f"({len(song.presets)} sound presets, both output channels)."
            )
            del calibration_capture, audio_so_far, calibration_frame_ranges, calibration_times
            if song_offset < len(songs) - 1:
                if args.song_navigation == "pc-menu" or song.next_song_slot is None:
                    assert previous_slot is not None
                    trigger.open_song_menu(previous_slot, capture.clock, args.tap_ms)
                    time.sleep(args.song_menu_wait)
                    trigger.next_song_from_menu(capture.clock, args.tap_ms)
                    time.sleep(args.song_interval)
                    trigger.exit_song_menu(capture.clock, args.tap_ms)
                    time.sleep(args.song_menu_wait)
                elif song.next_song_slot is not None and args.song_navigation == "auto":
                    trigger.activate(song.next_song_slot, capture.clock, args.tap_ms)
                    time.sleep(args.song_interval)
                check_song(songs[song_offset + 1], "calibration navigation")

        # Reference objects contain their compact templates/statistics; the raw
        # setup capture is no longer needed once the bounded calibration WAV is
        # written.  Release every detached callback chunk before qualification.
        del calibration_segments

        print("Signal verification PASS for every sound preset and both channels.")
        random_seed = args.random_seed if args.random_seed is not None else secrets.randbits(64)
        rng = random.Random(random_seed)
        pass_sequences_by_song: dict[int, list[list[int]]] = {}
        for song in songs:
            slots = [preset.slot for preset in song.presets]
            pass_sequences_by_song[song.index] = (
                directed_pair_passes(slots, args.pair_repetitions, rng)
                if len(slots) >= 2
                else [[slots[0]] for _ in range(args.pair_repetitions)]
            )
            if args.worst_case:
                pass_sequences_by_song[song.index] = [
                    rotate_pair_tour(sequence, slots[repetition % len(slots)])
                    for repetition, sequence in enumerate(pass_sequences_by_song[song.index])
                ]
        transition_count = args.pair_repetitions * (
            sum(len(song.presets) * (len(song.presets) - 1) for song in songs)
            + (len(songs) - 1)
        )
        planned_transition_count = transition_count
        test_metadata.update(
            transition_sequence=(
                pass_sequences_by_song[songs[0].index][0] if len(songs) == 1 else []
            ),
            transition_sequences=(
                pass_sequences_by_song[songs[0].index] if len(songs) == 1 else []
            ),
            transition_sequences_by_song=pass_sequences_by_song,
            random_seed=random_seed,
            planned_transition_count=planned_transition_count,
        )
        print(
            f"Measuring {transition_count} transitions "
            f"({args.pair_repetitions} full traversal(s); {args.interval:.3f} s preset "
            f"and {args.song_interval:.3f} s song windows) ..."
        )

        device_activation_cursor = remote.latest_activation_cursor() if remote is not None else ""

        measured_index = 0
        for repetition in range(args.pair_repetitions):
            if setlist_mode:
                run_phase = f"setlist restart for traversal {repetition + 1}/{args.pair_repetitions}"
                load_test_start()
            for song_offset, song in enumerate(songs):
                if repetition == 0 and song.name in args.quiet_pop_song:
                    from quiet_pass import run_quiet_pass
                    run_phase = f"quiet pop evidence for {song.name}"
                    quiet_report = run_quiet_pass(
                        capture, trigger, song, result_dir / f"quiet_song{song.index}",
                        args.tap_ms, labels_path=args.quiet_pop_labels,
                    )
                    test_metadata.setdefault("quiet_pop_passes", []).append({
                        "song": song.name, "artifact": f"quiet_song{song.index}/results.json",
                        "samples": len(quiet_report["events"]),
                        "execution_status": quiet_report["execution_status"],
                    })
                pass_sequence = pass_sequences_by_song[song.index][repetition]
                ordered_pairs = list(zip(pass_sequence, pass_sequence[1:]))
                begin_bounded_capture_window(capture, args.sample_rate)
                run_phase = (
                    f"positioning traversal {repetition + 1}/{args.pair_repetitions}, "
                    f"song {song.index}/{len(songs)} ({song.name})"
                )
                positioning_start = time.monotonic()
                positioning_marker = trigger.activate(pass_sequence[0], capture.clock, args.tap_ms)
                wait_remaining(positioning_start, args.interval)
                positioning_end = capture.clock()
                positioning_capture = capture.snapshot_and_reset()
                positioning_audio = positioning_capture.audio()[
                    :, [channel - 1 for channel in MEASURED_INPUT_CHANNELS]
                ]
                positioning_slot = pass_sequence[0]
                positioning_reference = references[(song.index, positioning_slot)]
                positioning_result = analyse_transition(
                    positioning_audio,
                    positioning_capture.time_to_frame(positioning_marker),
                    positioning_capture.time_to_frame(positioning_end),
                    positioning_reference,
                    positioning_reference,
                    args.sample_rate,
                    period_frames,
                    settle_hold_ms=args.settle_hold_ms,
                    smoothing_ms=args.smoothing_ms,
                    target_ms=transition_ceiling_ms(
                        positioning_reference.preset,
                        positioning_reference.preset,
                        target_profile=args.target_profile,
                        fixed_target_ms=args.target_ms,
                    ),
                    phase_origin_frame=positioning_capture.phase_origin_frame,
                )
                positioning_device_timing = None
                if remote is not None:
                    positioning_payload = remote.activation_timing_after(
                        device_activation_cursor,
                        song.song_id,
                        positioning_slot,
                    )
                    device_activation_cursor = max(
                        device_activation_cursor,
                        str(positioning_payload.get("latestActivationCursor", device_activation_cursor)),
                    )
                    positioning_device_timing = device_timing_from_response(positioning_payload)
                positioning_level_ratio = positioning_result.get("level_final_match_ratio", [])
                source_state_valid = bool(
                    positioning_result.get("correct_switch")
                    and positioning_level_ratio
                    and all(float(value) >= 0.95 for value in positioning_level_ratio)
                )
                positioning_checks.append(
                    {
                        "repetition": repetition + 1,
                        "songIndex": song.index,
                        "songName": song.name,
                        "slot": positioning_slot,
                        "name": positioning_reference.preset.name,
                        "correct_switch": source_state_valid,
                        "correct_channels": positioning_result.get("correct_channels", []),
                        "final_match_ratio": positioning_result.get("final_match_ratio", []),
                        "final_match_basis": positioning_result.get("final_match_basis", []),
                        "level_final_match_ratio": positioning_level_ratio,
                        "device_timing": positioning_device_timing,
                    }
                )
                if not source_state_valid:
                    print(
                        f"  WARNING: repeat {repetition + 1}, song {song.index} positioning "
                        f"did not establish S{positioning_slot}; following sample will be invalid",
                        flush=True,
                    )

                transition_specs: list[tuple[str, SongTest, int, SongTest, int, float, int | None]] = [
                    ("preset", song, source, song, target, args.interval, target)
                    for source, target in ordered_pairs
                ]
                if song_offset < len(songs) - 1:
                    next_song = songs[song_offset + 1]
                    transition_specs.append(
                        (
                            "song",
                            song,
                            pass_sequence[-1],
                            next_song,
                            next_song.default_preset_slot,
                            args.song_interval,
                            song.next_song_slot if args.song_navigation == "auto" else None,
                        )
                    )

                for scope, source_song, source_slot, target_song, target_slot, interval, command_slot in transition_specs:
                    navigate_via_menu = scope == "song" and command_slot is None
                    source_reference = references[(source_song.index, source_slot)]
                    target_reference = references[(target_song.index, target_slot)]
                    measured_index += 1
                    run_phase = (
                        f"{scope} transition {measured_index}/{transition_count} "
                        f"during traversal {repetition + 1}/{args.pair_repetitions}"
                    )
                    if navigate_via_menu:
                        trigger.open_song_menu(source_slot, capture.clock, args.tap_ms)
                        time.sleep(args.song_menu_wait)
                    begin_bounded_capture_window(capture, args.sample_rate)
                    operation_start = time.monotonic()
                    command_sent_at = iso_now()
                    if navigate_via_menu:
                        marker = trigger.next_song_from_menu(capture.clock, args.tap_ms)
                    else:
                        assert command_slot is not None
                        marker = trigger.activate(command_slot, capture.clock, args.tap_ms)
                    wait_remaining(operation_start, interval)
                    end_time = capture.clock()
                    transition_capture = capture.snapshot_and_reset()
                    if navigate_via_menu:
                        # Exit remains in the menu after navigation. Do this
                        # outside the measured window, including when the new
                        # song has no sound preset in slot 5.
                        trigger.exit_song_menu(capture.clock, args.tap_ms)
                        time.sleep(args.song_menu_wait)
                    navigation_error: str | None = None
                    if scope == "song":
                        try:
                            check_song(target_song, f"measured transition {measured_index}")
                        except HarnessError as exc:
                            # Still analyse and retain this detached capture
                            # before aborting; navigation errors must not erase
                            # the audio that explains the failed command.
                            navigation_error = str(exc)
                    audio = transition_capture.audio()[
                        :, [channel - 1 for channel in MEASURED_INPUT_CHANNELS]
                    ]
                    event_frame = transition_capture.time_to_frame(marker)
                    analysis_end_frame = transition_capture.time_to_frame(end_time)
                    if args.save_all_transitions:
                        transition_captures.append(save_transition_audio(
                            result_dir,
                            audio,
                            args.sample_rate,
                            {
                                "transitionIndex": measured_index,
                                "transitionScope": scope,
                                "repetition": repetition + 1,
                                "sourceSongIndex": source_song.index,
                                "targetSongIndex": target_song.index,
                                "sourceSlot": source_slot,
                                "targetSlot": target_slot,
                                "eventFrame": event_frame,
                                "analysisEndFrame": analysis_end_frame,
                                "phaseOriginFrame": transition_capture.phase_origin_frame,
                                "capturedFrames": len(audio),
                                "channels": list(MEASURED_INPUT_CHANNELS),
                            },
                        ))
                    result = analyse_transition(
                        audio,
                        event_frame,
                        analysis_end_frame,
                        source_reference,
                        target_reference,
                        args.sample_rate,
                        period_frames,
                        settle_hold_ms=args.settle_hold_ms,
                        smoothing_ms=args.smoothing_ms,
                        target_ms=transition_ceiling_ms(
                            source_reference.preset,
                            target_reference.preset,
                            target_profile=args.target_profile,
                            fixed_target_ms=args.target_ms,
                        ),
                        phase_origin_frame=transition_capture.phase_origin_frame,
                    )
                    result.update(analyse_pop(
                        audio,
                        event_frame,
                        analysis_end_frame,
                        source_reference,
                        target_reference,
                        args.sample_rate,
                    ))
                    device_timing = None
                    if remote is not None:
                        device_payload = remote.activation_timing_after(
                            device_activation_cursor,
                            target_song.song_id,
                            target_slot,
                        )
                        device_activation_cursor = max(
                            device_activation_cursor,
                            str(device_payload.get("latestActivationCursor", device_activation_cursor)),
                        )
                        device_timing = device_timing_from_response(device_payload)
                    result.update(
                        repetition=repetition + 1,
                        transition_index=measured_index,
                        transition_scope=scope,
                        command_slot=command_slot,
                        navigation_method=("pc-menu" if navigate_via_menu else "utility" if scope == "song" else None),
                        command_program=(7 if navigate_via_menu
                                         else command_slot),
                        source_song_index=source_song.index,
                        source_song_id=source_song.song_id,
                        source_song_name=source_song.name,
                        target_song_index=target_song.index,
                        target_song_id=target_song.song_id,
                        target_song_name=target_song.name,
                        capture_frames=len(audio),
                        capture_duration_ms=round(len(audio) * 1000.0 / args.sample_rate, 3),
                        command_sent_at=command_sent_at,
                        device_timing=device_timing,
                    )
                    annotate_transition_qualification(result, source_state_valid)
                    annotate_pop_failure(result)
                    if scope == "song":
                        result["navigation_verified"] = remote is not None and navigation_error is None
                    if navigation_error is not None:
                        result.update(
                            qualified=False,
                            failure_class="navigation-failure",
                            invalid_reason=navigation_error,
                            navigation_error=navigation_error,
                        )
                    source_state_valid = bool(result.get("correct_switch"))
                    results.append(result)
                    measurement_frames_total += len(audio)
                    max_transition_capture_frames = max(max_transition_capture_frames, len(audio))

                    candidate_rank = evidence_score(result)
                    if capture_evidence_rank is None or candidate_rank > capture_evidence_rank:
                        capture_evidence_rank = candidate_rank
                        capture_evidence_audio = audio
                        selection_reason = str(result.get("failure_class", "pass"))
                        if selection_reason == "pass":
                            selection_reason = "slowest-passing-transition"
                        capture_evidence_metadata = {
                            "file": "capture.wav",
                            "selectionReason": selection_reason,
                            "transitionScope": scope,
                            "transitionIndex": measured_index,
                            "repetition": repetition + 1,
                            "sourceSongIndex": source_song.index,
                            "targetSongIndex": target_song.index,
                            "sourceSlot": source_slot,
                            "targetSlot": target_slot,
                            "eventFrame": event_frame,
                            "analysisEndFrame": analysis_end_frame,
                            "phaseOriginFrame": transition_capture.phase_origin_frame,
                            "capturedFrames": len(audio),
                            "channels": list(MEASURED_INPUT_CHANNELS),
                        }
                    failure_class = str(result.get("failure_class", "pass"))
                    if failure_class != "pass":
                        evidence_key = (
                            failure_class,
                            scope,
                            source_song.index,
                            source_slot,
                            target_song.index,
                            target_slot,
                        )
                        existing = classified_capture_evidence.get(evidence_key)
                        if existing is None or candidate_rank > existing[0]:
                            evidence_file = (
                                f"evidence/{failure_class}_{scope}_song{source_song.index}_S{source_slot}"
                                f"_to_song{target_song.index}_S{target_slot}.wav"
                            )
                            evidence_metadata = {
                                "file": evidence_file,
                                "failureClass": failure_class,
                                "transitionScope": scope,
                                "transitionType": result["transition_type"],
                                "transitionIndex": measured_index,
                                "repetition": repetition + 1,
                                "sourceSongIndex": source_song.index,
                                "targetSongIndex": target_song.index,
                                "sourceSlot": source_slot,
                                "targetSlot": target_slot,
                                "eventFrame": event_frame,
                                "analysisEndFrame": analysis_end_frame,
                                "phaseOriginFrame": transition_capture.phase_origin_frame,
                                "capturedFrames": len(audio),
                                "channels": list(MEASURED_INPUT_CHANNELS),
                            }
                            classified_capture_evidence[evidence_key] = (
                                candidate_rank,
                                audio.copy(),
                                evidence_metadata,
                            )
                    progress = format_progress(
                        measured_index,
                        transition_count,
                        source_slot,
                        target_slot,
                        repetition + 1,
                        args.pair_repetitions,
                        result,
                    )
                    print(
                        progress.replace(
                            f"S{source_slot} -> S{target_slot}",
                            f"{scope} song {source_song.index} S{source_slot} -> "
                            f"song {target_song.index} S{target_slot}",
                        ),
                        flush=True,
                    )
                    if navigation_error is not None:
                        raise HarnessError(navigation_error)

        capture.stop()
        for quiet_pass in test_metadata.get("quiet_pop_passes", []):
            from quiet_pass import analyse_quiet_pass
            analyse_quiet_pass((result_dir / quiet_pass["artifact"]).parent)
        summary = grouped_summary(results)
        summaries_by_scope = {
            scope: grouped_summary([row for row in results if row.get("transition_scope") == scope])
            for scope in ("preset", "song")
            if any(row.get("transition_scope") == scope for row in results)
        }
        if args.target_profile == RELEASE_TARGET_PROFILE:
            release_evaluation = evaluate_release_targets(results, summary)
        test_metadata.update(
            manifest=manifest,
            presets=[asdict(preset) for preset in songs[0].presets] if len(songs) == 1 else [],
            songs=[
                {
                    **asdict(song),
                    "presets": [asdict(preset) for preset in song.presets],
                }
                for song in songs
            ],
            pair_repetitions=args.pair_repetitions,
            calibration_passes=args.calibration_passes,
            capture_mode="bounded-per-transition",
            captured_frames=measurement_frames_total,
            max_transition_capture_frames=max_transition_capture_frames,
            calibration_evidence={
                "file": "calibration.wav",
                "channels": list(MEASURED_INPUT_CHANNELS),
                "historiesPerPreset": args.calibration_passes,
                "segments": calibration_evidence_metadata,
            },
            capture_evidence=capture_evidence_metadata,
            positioning_checks=positioning_checks,
            navigation_checks=navigation_checks,
            portaudio_status=capture.statuses,
        )
        if capture.statuses:
            raise HarnessError(
                "PortAudio reported stream faults, so timing is invalid: " + "; ".join(capture.statuses)
            )
    except KeyboardInterrupt:
        total = str(planned_transition_count) if planned_transition_count is not None else "unknown"
        interruption = (
            f"User requested stop during {run_phase}; preserved {len(results)}/{total} "
            "completed transition measurements."
        )
        print(f"\nINTERRUPTED: {interruption}", file=sys.stderr)
        print("Finishing capture and writing the partial report ...", file=sys.stderr)
    except (HarnessError, RemoteError, TriggerError, OSError, ValueError) as exc:
        failure = str(exc)
        print(f"FAIL: {failure}", file=sys.stderr)
    except Exception as exc:  # Keep evidence/log collection alive on unexpected failures.
        failure = f"Unexpected error: {exc}"
        print(f"FAIL: {failure}", file=sys.stderr)
        (result_dir / "traceback.txt").write_text(traceback.format_exc(), encoding="utf-8")
    finally:
        if capture is not None:
            try:
                capture.stop()
                terminal_capture = capture.snapshot_and_reset()
                if capture_evidence_audio is None and terminal_capture.frame_count:
                    terminal_audio = terminal_capture.audio()
                    capture_evidence_audio = terminal_audio[
                        :, [channel - 1 for channel in MEASURED_INPUT_CHANNELS]
                    ]
                    capture_evidence_metadata = {
                        "file": "capture.wav",
                        "selectionReason": "terminal-failure-window",
                        "phaseOriginFrame": terminal_capture.phase_origin_frame,
                        "capturedFrames": len(capture_evidence_audio),
                        "channels": list(MEASURED_INPUT_CHANNELS),
                    }
                if capture_evidence_audio is not None and len(capture_evidence_audio):
                    write_wav(result_dir / "capture.wav", capture_evidence_audio, args.sample_rate)
                if classified_capture_evidence:
                    (result_dir / "evidence").mkdir(exist_ok=True)
                    for _, evidence_audio, evidence_metadata in sorted(
                        classified_capture_evidence.values(),
                        key=lambda item: str(item[2]["file"]),
                    ):
                        write_wav(result_dir / evidence_metadata["file"], evidence_audio, args.sample_rate)
                        classified_capture_metadata.append(evidence_metadata)
            except KeyboardInterrupt:
                interruption = interruption or "User requested stop while finalizing audio evidence."
            except Exception as exc:
                failure = failure or f"Could not finish audio capture: {exc}"
        if trigger is not None:
            try:
                trigger.close()
            except KeyboardInterrupt:
                interruption = interruption or "User requested stop while closing the MIDI trigger."
            except Exception as exc:
                failure = failure or f"Could not close MIDI trigger: {exc}"

        finished_at = iso_now()
        if remote is not None:
            try:
                remote.collect_log_deltas(log_snapshot, result_dir / "houston_logs.tar.gz")
                print("Captured Houston log deltas.")
            except KeyboardInterrupt:
                interruption = interruption or "User requested stop while collecting Houston logs."
                print("Houston log collection interrupted; continuing partial report.", file=sys.stderr)
            except Exception as exc:
                message = f"Houston log collection failed: {exc}"
                (result_dir / "houston_logs_ERROR.txt").write_text(message + "\n", encoding="utf-8")
                failure = failure or message
                print(message, file=sys.stderr)
            finally:
                try:
                    remote.close_master()
                except KeyboardInterrupt:
                    interruption = interruption or "User requested stop while closing the SSH session."

        if capture is not None and capture.statuses:
            for row in results:
                row.update(qualified=False, speed_pass=False, failure_class="capture-stream-fault",
                           invalid_reason="PortAudio reported stream faults: " + "; ".join(capture.statuses))
                annotate_pop_failure(row)
            summary = {}
            summaries_by_scope = {}
            release_evaluation = None

        if results and not summary:
            summary = grouped_summary(results)
        if results and not summaries_by_scope:
            summaries_by_scope = {
                scope: grouped_summary(
                    [row for row in results if row.get("transition_scope", "preset") == scope]
                )
                for scope in ("preset", "song")
                if any(row.get("transition_scope", "preset") == scope for row in results)
            }
        if args.target_profile == RELEASE_TARGET_PROFILE and not release_evaluation:
            release_evaluation = evaluate_release_targets(results, summary)

        test_metadata.update(
            finished_at=finished_at,
            failure=failure,
            execution_status=(
                "interrupted" if interruption else "failed" if failure else "completed"
            ),
            interrupted=bool(interruption),
            interruption=interruption,
            interruption_phase=run_phase if interruption else None,
            planned_transition_count=planned_transition_count,
            completed_transition_count=len(results),
            captured_frames=measurement_frames_total,
            max_transition_capture_frames=max_transition_capture_frames,
            portaudio_status=list(capture.statuses) if capture is not None else [],
            release_evaluation=release_evaluation,
            capture_mode="bounded-per-transition",
            capture_evidence=capture_evidence_metadata,
            capture_evidence_by_failure_and_direction=classified_capture_metadata,
            transition_captures=transition_captures,
            positioning_checks=positioning_checks,
            navigation_checks=navigation_checks,
        )
        if calibration_evidence_metadata:
            test_metadata["calibration_evidence"] = {
                "file": "calibration.wav",
                "channels": list(MEASURED_INPUT_CHANNELS),
                "historiesPerPreset": args.calibration_passes,
                "segments": calibration_evidence_metadata,
            }
        (result_dir / "test_manifest.json").write_text(
            json.dumps(test_metadata, indent=2, default=str) + "\n", encoding="utf-8"
        )
        analysis_payload = {
            "version": VERSION,
            "failure": failure,
            "execution_status": (
                "interrupted" if interruption else "failed" if failure else "completed"
            ),
            "interrupted": bool(interruption),
            "interruption": interruption,
            "interruption_phase": run_phase if interruption else None,
            "planned_transition_count": planned_transition_count,
            "completed_transition_count": len(results),
            "target_profile": args.target_profile,
            # Retain the legacy field for fixed-profile consumers without
            # implying that 10 ms is the active universal release target.
            "target_ms": (
                args.target_ms if args.target_profile == FIXED_TARGET_PROFILE else None
            ),
            "fixed_target_ms": args.target_ms,
            "release_targets": (
                {
                    "groups": RELEASE_GROUP_TARGETS,
                    "directed_pairs": RELEASE_PAIR_TARGETS,
                    "minimum_samples_per_pair": RELEASE_MIN_PAIR_SAMPLES,
                }
                if args.target_profile == RELEASE_TARGET_PROFILE
                else None
            ),
            "release_evaluation": release_evaluation,
            "capture_mode": "bounded-per-transition",
            "minimum_rms": args.minimum_rms,
            "save_all_transitions": args.save_all_transitions,
            "capture_evidence": capture_evidence_metadata,
            "capture_evidence_by_failure_and_direction": classified_capture_metadata,
            "transition_captures": transition_captures,
            "positioning_checks": positioning_checks,
            "navigation_checks": navigation_checks,
            "calibration_evidence": test_metadata.get("calibration_evidence", {}),
            "calibration": {
                (
                    str(key[1])
                    if isinstance(key, tuple)
                    and len(songs) == 1
                    and not isinstance(manifest.get("setlist"), dict)
                    else f"song{key[0]}:slot{key[1]}"
                    if isinstance(key, tuple)
                    else str(key)
                ): {
                    "rms": reference.rms.tolist(),
                    "peak": reference.peak.tolist(),
                    "signal_ok": reference.signal_ok.tolist(),
                    "clipped": reference.clipped.tolist(),
                    "tolerance": reference.tolerance.tolist(),
                    "level": reference.level.tolist(),
                    "level_tolerance": reference.level_tolerance.tolist(),
                    "spectral_tolerance": reference.spectral_tolerance.tolist(),
                    "slew_peak": reference.slew_peak.tolist(),
                    "history_count": reference.history_count,
                }
                for key, reference in references.items()
            },
            "results": results,
            "summary": summary,
            "summary_by_scope": summaries_by_scope,
        }
        (result_dir / "results.json").write_text(
            json.dumps(analysis_payload, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
        report = render_report(
            manifest,
            presets,
            references,
            results,
            summary,
            args.target_ms,
            failure,
            started_at,
            finished_at,
            interruption=interruption,
            target_profile=args.target_profile,
            release_evaluation=release_evaluation,
            songs=songs or None,
            summaries_by_scope=summaries_by_scope,
        )
        (result_dir / "results.txt").write_text(report, encoding="utf-8")

    print("\n" + (result_dir / "results.txt").read_text(encoding="utf-8"))
    if interruption:
        return 130
    if failure:
        return 1
    if args.target_profile == RELEASE_TARGET_PROFILE:
        return 0 if release_evaluation.get("passed") and not any(
            row.get("pop_detected") for row in results
        ) else 1
    return 1 if any(
        not row.get("qualified")
        or not row.get("correct_switch")
        or not row.get("speed_pass")
        or bool(row.get("pop_detected"))
        for row in results
    ) else 0


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(
        description="Measure preset switching from MIDI command to settled X18/XR18 audio."
    )
    subparsers = result.add_subparsers(dest="command", required=True)
    subparsers.add_parser("list-devices", help="List PortAudio devices and Mido output ports.")
    run_parser = subparsers.add_parser("run", help="Run the complete calibration and switching test.")
    run_parser.add_argument(
        "--audio-device",
        default=DEFAULT_AUDIO_DEVICE,
        help="Unique PortAudio device index or name fragment (default: X18/XR18 Multichannel).",
    )
    run_parser.add_argument(
        "--switching-mode",
        choices=("artemis", "helix-lt"),
        default="artemis",
        help="Device MIDI mapping: Artemis PC direct preset loads (default) or Helix LT CC snapshots.",
    )
    run_parser.add_argument(
        "--signal-output",
        type=int,
        default=1,
        help="One-based interface output feeding Artemis input A (default: 1).",
    )
    run_parser.add_argument(
        "--signal-output-b",
        type=int,
        default=2,
        help=(
            "One-based interface output feeding Artemis input B at the same level and phase "
            "(default: 2; use 0 to disable)."
        ),
    )
    run_parser.add_argument("--sample-rate", type=int, default=48000)
    run_parser.add_argument("--waveform", choices=("square", "sine", "bass"), default="square")
    run_parser.add_argument("--frequency", type=float, default=375.0, help="Stimulus frequency; must divide sample rate.")
    amplitude = run_parser.add_mutually_exclusive_group()
    amplitude.add_argument(
        "--amplitude",
        type=float,
        default=0.12,
        help="Stimulus peak amplitude as a linear full-scale value (default: 0.12).",
    )
    amplitude.add_argument(
        "--amplitude-db",
        type=float,
        dest="amplitude_db",
        help="Stimulus peak level in dBFS, e.g. -12 for a louder test signal.",
    )
    run_parser.add_argument("--capture-latency", choices=("low", "high"), default="high",
                            help="Host PortAudio buffering only; does not change the pedal JACK buffer.")
    run_parser.add_argument("--blocksize", type=int, default=0, help="PortAudio block size; 0 lets the driver choose.")
    run_parser.add_argument("--minimum-rms", type=float, default=0.01)
    run_parser.add_argument("--quiet-pop-song", action="append", default=[],
                            help="Also save a quiet-input pop sweep for this exact song name (repeatable).")
    run_parser.add_argument("--quiet-pop-labels", type=Path,
                            help="Optional POPS.md labels for the quiet sweep; never used by detection.")
    run_parser.add_argument(
        "--interval",
        type=float,
        default=1.0,
        help="Seconds allowed for each calibration or switch to settle (default: 1.0).",
    )
    run_parser.add_argument(
        "--song-interval",
        type=float,
        help="Seconds captured for each Next Song transition (default: --interval).",
    )
    run_parser.add_argument("--reference-run", type=Path,
                            help="Reuse the stereo calibration from a completed matching stock run.")
    run_parser.add_argument("--reference-seconds", type=float, default=0.20)
    run_parser.add_argument(
        "--calibration-settle", type=float, default=1.0,
        help="Unmeasured settling time before each reference capture, independent of --interval (default: 1.0 s).",
    )
    run_parser.add_argument(
        "--calibration-passes",
        type=int,
        default=2,
        help=(
            "Independent activation histories captured per preset (default: 2; "
            "adds one short setup sweep, not measured transitions)."
        ),
    )
    run_parser.add_argument("--settle-hold-ms", type=float, default=3.0)
    run_parser.add_argument("--smoothing-ms", type=float, default=0.5)
    run_parser.add_argument(
        "--target-profile",
        choices=(FIXED_TARGET_PROFILE, RELEASE_TARGET_PROFILE),
        default=FIXED_TARGET_PROFILE,
        help=(
            "Timing verdict: one fixed per-command ceiling (default), or the aggregate "
            "release median/p95/p99/max and directed-pair gates."
        ),
    )
    run_parser.add_argument(
        "--target-ms",
        type=float,
        default=10.0,
        help="Per-command ceiling for --target-profile fixed (default: 10.0 ms).",
    )
    run_parser.add_argument(
        "--pair-repetitions",
        "--repeats",
        type=int,
        default=1,
        help=(
            "Measured full traversals: every directed preset pair and adjacent song boundary "
            "once per traversal (use 100 for release qualification)."
        ),
    )
    run_parser.add_argument(
        "--random-seed",
        type=int,
        help="Seed for pass-order randomisation; generated and recorded when omitted.",
    )
    run_parser.add_argument("--tap-ms", type=float, default=20.0, help="PC menu footswitch-tap duration; ignored for direct preset loads.")
    run_parser.add_argument(
        "--song-navigation", choices=("auto", "pc-menu"), default="auto",
        help="Song activation: utility slot when available (auto), otherwise PC taps through Jam's invert menu (pc-menu).",
    )
    run_parser.add_argument(
        "--song-menu-wait", type=float, default=0.25,
        help="Unmeasured wait for the Jam invert menu to open/close (default: 0.25 s).",
    )
    run_parser.add_argument(
        "--worst-case", action="store_true",
        help="Require the generated five-plus-one worst-case fixture and rotate song-boundary sources across all five presets.",
    )
    run_parser.add_argument("--jam-wait", type=float, default=0.35)
    run_parser.add_argument(
        "--setlist-wait",
        type=float,
        default=1.0,
        help="Unmeasured readiness wait after loading/restarting a setlist (default: 1.0).",
    )
    run_parser.add_argument(
        "--trigger",
        choices=("mido",),
        default="mido",
        help="MIDI transport (default: the X18/XR18 MIDI output via mido).",
    )
    run_parser.add_argument(
        "--midi-port",
        default=DEFAULT_MIDI_PORT,
        help="Unique Mido output-port fragment (default: X18/XR18 MIDI output).",
    )
    run_parser.add_argument("--midi-channel", type=int, default=0, help="1-16; 0 uses Houston's current setting.")
    run_parser.add_argument("--artemis-host", default="dev@artemis.local")
    run_parser.add_argument("--data-root", default="/data/artemis/houston/data")
    run_parser.add_argument(
        "--setlist",
        help=(
            "Stored setlist name, id, filename, or device path. Loads it through its normal "
            "MIDI-map CC and tests every song in order."
        ),
    )
    run_parser.add_argument("--results-dir", default=str(SCRIPT_DIR / "results"))
    run_parser.add_argument(
        "--save-all-transitions", action=argparse.BooleanOptionalAction, default=False,
        help="Write every measured stereo capture immediately, with its timing metadata (enabled by worst_case.sh).",
    )
    run_parser.add_argument("--no-remote", action="store_true", help="Do not use SSH (offline/development only).")
    run_parser.add_argument("--manifest", help="Local manifest JSON used with --no-remote.")
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.command == "list-devices":
        return list_devices()
    if args.song_interval is None:
        args.song_interval = args.interval
    if args.interval <= 0 or args.reference_seconds <= 0:
        raise SystemExit("interval and reference-seconds must be positive")
    if args.calibration_settle <= 0:
        raise SystemExit("calibration-settle must be positive")
    if args.song_menu_wait <= 0 or args.tap_ms <= 0:
        raise SystemExit("song-menu-wait and tap-ms must be positive")
    if args.worst_case and args.song_navigation != "pc-menu":
        raise SystemExit("worst-case requires --song-navigation pc-menu")
    if args.song_interval <= 0:
        raise SystemExit("song-interval must be positive")
    if args.setlist_wait <= 0:
        raise SystemExit("setlist-wait must be positive")
    if args.pair_repetitions < 1:
        raise SystemExit("pair-repetitions must be at least 1")
    if args.calibration_passes < 1:
        raise SystemExit("calibration-passes must be at least 1")
    if args.target_ms <= 0:
        raise SystemExit("target-ms must be positive")
    if args.amplitude_db is not None:
        args.amplitude = 10 ** (args.amplitude_db / 20.0)
    if not 0 < args.amplitude <= 0.95:
        raise SystemExit("amplitude must be in (0, 0.95]")
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
