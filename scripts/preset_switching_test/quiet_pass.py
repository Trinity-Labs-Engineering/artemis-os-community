"""Optional quiet-input companion to the stimulated setlist QC traversal.

Run only after that song's stimulated channel-health calibration has passed.
Quiet captures are pop evidence, never switching-latency measurements.
"""
from pathlib import Path
from types import SimpleNamespace
import json
import time

import numpy as np

from measurement import analyse_pop, directed_pair_sequence


def noise_reference(samples):
    if len(samples) < 2 or not np.isfinite(samples).all():
        raise ValueError("Missing finite quiet reference samples")
    return SimpleNamespace(rms=np.sqrt(np.mean(samples ** 2, axis=0)),
                           peak=np.max(np.abs(samples), axis=0),
                           slew_peak=np.max(np.abs(np.diff(samples, axis=0)), axis=0))


def run_quiet_pass(capture, trigger, song, folder: Path, tap_ms: float,
                   channels=(7, 8), labels_path: Path | None = None):
    folder.mkdir(parents=True, exist_ok=False)
    sequence = directed_pair_sequence(p.slot for p in song.presets)
    original_stimulus = capture.stimulus
    report = {"song": song.name, "song_index": song.index,
              "condition": "XR18 stimulus outputs zero; stimulated calibration passed",
              "sample_rate": capture.sample_rate, "channels": list(channels),
              "execution_status": "incomplete", "analysis_status": "pending", "events": []}
    labels = None
    if labels_path is not None:
        from audit_pop_labels import read_labels
        label_text = labels_path.read_text()
        labels = read_labels(label_text)
        (folder / "expected_pops.md").write_text(label_text)

    def save():
        report["capture_faults"] = list(capture.statuses)
        (folder / "results.json").write_text(json.dumps(report, indent=2) + "\n")

    save()
    try:
        capture.stimulus = np.zeros_like(original_stimulus)
        trigger.activate(sequence[0], capture.clock, tap_ms)
        time.sleep(3.2)
        for index, (source, target) in enumerate(zip(sequence, sequence[1:]), 1):
            capture.snapshot_and_reset()
            time.sleep(1.1)
            marker = trigger.activate(target, capture.clock, tap_ms)
            time.sleep(3.2)
            snapshot = capture.snapshot_and_reset()
            audio = snapshot.audio()[:, [channel - 1 for channel in channels]]
            rate = capture.sample_rate
            frame = snapshot.time_to_frame(marker)
            if frame < rate or frame + round(2.8 * rate) > len(audio):
                raise ValueError("Quiet capture lacks pre/post reference context")
            filename = f"{index:03d}_S{source}_to_S{target}.npy"
            np.save(folder / filename, audio, allow_pickle=False)
            event = {"source": source, "target": target, "event_frame": frame,
                     "file": filename, "phase_origin_frame": snapshot.phase_origin_frame}
            if labels is not None:
                event["expected_pop"] = labels[source, target]
            report["events"].append(event)
            save()
            print(f"  captured quiet {song.name} S{source}->S{target}", flush=True)
        report["execution_status"] = "completed"
    finally:
        # Restore the exact generator and its continuous phase on interruption
        # or error too. Normal positioning follows before timed measurements.
        capture.stimulus = original_stimulus
        save()
    time.sleep(3.2)
    capture.snapshot_and_reset()
    return report


def analyse_quiet_pass(folder: Path):
    """Analyse retained captures only after PortAudio has stopped.

    Spectral/noise screening can monopolize the Python interpreter long enough
    to miss a callback. Keeping it outside recording preserves the raw evidence.
    """
    path = folder / "results.json"
    report = json.loads(path.read_text())
    rate = report["sample_rate"]
    for event in report["events"]:
        audio = np.load(folder / event["file"], allow_pickle=False)
        frame = event["event_frame"]
        before = noise_reference(audio[frame-rate:frame-round(.2*rate)])
        after = noise_reference(audio[frame+2*rate:frame+round(2.8*rate)])
        event.update(pre_rms=before.rms.tolist(), post_rms=after.rms.tolist())
        event.update(analyse_pop(audio, frame, frame + round(1.5*rate),
                                 before, after, rate, quiet_input=True))
    report["analysis_status"] = "completed"
    path.write_text(json.dumps(report, indent=2) + "\n")
    return report
