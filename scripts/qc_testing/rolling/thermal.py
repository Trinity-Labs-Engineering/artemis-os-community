#!/usr/bin/env python3
"""Device-local heat soak with a local cutoff, bounded workers and host lease.

Importing this module does not read sensors or start workers.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import multiprocessing
import os
from pathlib import Path
import shutil
import signal
import subprocess
import time

LIMIT_C = 80.0
ADVISORY_C = 60.0
LEASE_SECONDS = 30
WARMUP_SECONDS = 5


def atomic(path, value):
    path = Path(path)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, allow_nan=False) + "\n")
    temporary.replace(path)


def serial():
    return Path("/proc/device-tree/serial-number").read_text().strip("\x00\n")


def cpu_counters():
    result = {}
    for line in Path("/proc/stat").read_text().splitlines():
        fields = line.split()
        if fields and fields[0][3:].isdigit() and fields[0].startswith("cpu"):
            values = list(map(int, fields[1:9]))
            result[int(fields[0][3:])] = (sum(values), values[3] + values[4])
    if not result:
        raise RuntimeError("No per-core /proc/stat counters.")
    return result


def busy_percent(before, after):
    if set(before) != set(after):
        raise RuntimeError("Online CPU set changed during the soak.")
    answer = {}
    for core in before:
        total = after[core][0] - before[core][0]
        idle = after[core][1] - before[core][1]
        if total <= 0 or not 0 <= idle <= total:
            raise RuntimeError("Invalid or reset CPU counters.")
        answer[core] = 100 * (total - idle) / total
    return answer


def process_ticks(pid):
    # Field 2 may contain spaces and parentheses. utime/stime are fields 14/15.
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return int(fields[11]) + int(fields[12])


def temperature_path():
    zones = list(Path("/sys/class/thermal").glob("thermal_zone*"))
    cpu = [p / "temp" for p in zones if "cpu" in (p / "type").read_text().lower()]
    if len(cpu) == 1:
        return cpu[0]
    if len(zones) == 1:
        return zones[0] / "temp"
    raise RuntimeError("Cannot unambiguously identify the CPU temperature sensor.")


def temperature(path):
    value = float(path.read_text().strip()) / 1000
    if not math.isfinite(value) or not 0 < value < 125:
        raise RuntimeError("CPU sensor returned an invalid temperature.")
    return value


def throttle_flags():
    if not shutil.which("vcgencmd"):
        raise RuntimeError("vcgencmd is required to check undervoltage/throttling.")
    text = subprocess.check_output(["vcgencmd", "get_throttled"], text=True, timeout=2)
    return int(text.strip().split("=", 1)[1], 16)


def frequencies(cores, name):
    values = {}
    for core in cores:
        value = int(Path(f"/sys/devices/system/cpu/cpu{core}/cpufreq/{name}").read_text())
        if value <= 0:
            raise RuntimeError("Invalid CPU frequency.")
        values[core] = value
    return values


def load_worker(core, parent_pid, deadline, stop):
    os.sched_setaffinity(0, {core})
    os.nice(5)
    while not stop.is_set() and os.getppid() == parent_pid and time.monotonic() < deadline:
        hashlib.pbkdf2_hmac("sha256", b"Artemis QC", b"CM5 enclosure", 5000)


class ThermalGate:
    """Pure evaluation used by the real watchdog and offline fault tests."""
    def __init__(self, cores, maximum_frequencies, initial_flags):
        self.cores = set(cores)
        self.maximum_frequencies = maximum_frequencies
        self.initial_flags = initial_flags
        self.samples = []
        self.low_load = {core: 0 for core in cores}
        self.max_temp = 0.0

    def observe(self, elapsed, temp, busy, worker, frequency, flags):
        if not math.isfinite(temp) or not 0 < temp < 125:
            raise RuntimeError("Invalid temperature sample.")
        self.max_temp = max(self.max_temp, temp)
        if temp >= LIMIT_C:
            raise RuntimeError(f"CPU reached {temp:.2f} C (cutoff {LIMIT_C:g} C). Recheck enclosure contact.")
        if flags & 0xF or flags & ~self.initial_flags:
            raise RuntimeError(f"Undervoltage/throttling detected: 0x{flags:x}.")
        if any(set(d) != self.cores for d in (busy, worker, frequency)):
            raise RuntimeError("Missing core telemetry.")
        if any(not math.isfinite(v) or v < 0 for d in (busy, worker, frequency) for v in d.values()):
            raise RuntimeError("Invalid core telemetry.")
        if elapsed >= WARMUP_SECONDS:
            self.samples.append((elapsed, temp, busy, worker, frequency))
            for core in self.cores:
                # Launchpad/display/IRQ time also heats the core. The worker fills
                # idle capacity; requiring it to displace those tasks is incorrect.
                self.low_load[core] = self.low_load[core] + 1 if busy[core] < 90 or worker[core] <= 0 else 0
                if self.low_load[core] >= 5:
                    raise RuntimeError(f"Core {core} did not sustain load for five consecutive samples.")

    def finish(self, elapsed, duration):
        if elapsed < duration or len(self.samples) < 3:
            raise RuntimeError("Incomplete soak or insufficient loaded samples.")
        means = {}
        for core in self.cores:
            means[core] = {
                "busy_percent": sum(s[2][core] for s in self.samples) / len(self.samples),
                "worker_percent": sum(s[3][core] for s in self.samples) / len(self.samples),
                "frequency_khz": sum(s[4][core] for s in self.samples) / len(self.samples),
            }
            if means[core]["busy_percent"] < 95:
                raise RuntimeError(f"Core {core} averaged less than 95% load.")
            if means[core]["worker_percent"] <= 0:
                raise RuntimeError(f"Core {core}'s pinned load worker made no CPU progress.")
            if means[core]["frequency_khz"] < .9 * self.maximum_frequencies[core]:
                raise RuntimeError(f"Core {core} ran below 90% of its maximum frequency.")
        warnings = []
        if self.max_temp >= ADVISORY_C:
            warnings.append(f"Peak {self.max_temp:.2f} C exceeded the preferred <60 C range.")
        if self.initial_flags & ~0xF:
            warnings.append(f"Historical power/thermal flags existed before soak: 0x{self.initial_flags:x}.")
        recent = [s for s in self.samples if elapsed - s[0] <= 60]
        slope = (recent[-1][1] - recent[0][1]) * 60 / max(1, recent[-1][0] - recent[0][0])
        if slope > 1:
            warnings.append(f"Temperature still rising at about {slope:.2f} C/min in the final minute.")
        return {"per_core_mean": means, "warnings": warnings, "final_slope_c_per_min": slope}


def run(directory, duration, expected_serial):
    directory = Path(directory)
    summary_path = directory / "thermal-summary.json"
    if summary_path.exists() or (directory / "thermal.jsonl").exists():
        raise RuntimeError("A soak already exists for this attempt; create a new attempt.")
    result = {"status": "FAIL", "serial": expected_serial, "duration_s": duration,
              "elapsed_s": 0, "max_temp_c": None, "load_verified": False, "warnings": []}
    workers = []
    stop = multiprocessing.get_context("spawn").Event()
    started = time.monotonic()
    gate = None
    cancelled = False

    def cancel(*_):
        nonlocal cancelled
        cancelled = True

    signal.signal(signal.SIGINT, cancel)
    signal.signal(signal.SIGTERM, cancel)
    with (directory / "thermal.jsonl").open("x", buffering=1) as log:
        try:
            if serial() != expected_serial:
                raise RuntimeError("Device serial changed; refusing CPU load.")
            if duration < 10 or not math.isfinite(duration):
                raise RuntimeError("Soak must last at least ten seconds.")
            cores = sorted(cpu_counters())
            if len(cores) != 4 or set(os.sched_getaffinity(0)) != set(cores):
                raise RuntimeError("Expected all four CM5 cores online and available.")
            sensor = temperature_path()
            initial_temp = temperature(sensor)
            maximum = frequencies(cores, "cpuinfo_max_freq")
            initial_flags = throttle_flags()
            gate = ThermalGate(cores, maximum, initial_flags)
            gate.observe(0, initial_temp, dict.fromkeys(cores, 0),
                         dict.fromkeys(cores, 0), maximum, initial_flags)
            if time.time() - (directory / "thermal.lease").stat().st_mtime > LEASE_SECONDS:
                raise RuntimeError("Host heartbeat already expired.")
            if cancelled or (directory / "thermal.cancel").exists():
                raise RuntimeError("Soak cancelled before load started.")
            log.write(json.dumps({"type": "start", "serial": expected_serial, "cores": cores,
                                  "duration_s": duration, "initial_temp_c": initial_temp,
                                  "maximum_frequency_khz": maximum, "initial_throttled": initial_flags,
                                  "boot_id": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
                                  "sensor": str(sensor), "started_epoch": time.time()}) + "\n")
            started = time.monotonic()
            for core in cores:
                worker = multiprocessing.get_context("spawn").Process(
                    target=load_worker, args=(core, os.getpid(), started + duration + 5, stop), daemon=True)
                worker.start()
                workers.append(worker)
            previous = cpu_counters()
            previous_ticks = {core: process_ticks(w.pid) for core, w in zip(cores, workers)}
            previous_time = time.monotonic()
            while True:
                time.sleep(min(1, max(.01, duration - (time.monotonic() - started))))
                current_time = time.monotonic()
                elapsed = current_time - started
                temp = temperature(sensor)
                # Cut off BEFORE slower CPU/frequency/throttle probes.
                gate.max_temp = max(gate.max_temp, temp)
                if temp >= LIMIT_C:
                    raise RuntimeError(f"CPU reached {temp:.2f} C (cutoff 80 C). Rebuild/recheck enclosure contact.")
                if cancelled or (directory / "thermal.cancel").exists():
                    raise RuntimeError("Soak cancelled.")
                if time.time() - (directory / "thermal.lease").stat().st_mtime > LEASE_SECONDS:
                    raise RuntimeError("Host heartbeat lost; local watchdog stopped the load.")
                if any(not w.is_alive() for w in workers):
                    raise RuntimeError("A CPU load worker exited early.")
                current = cpu_counters()
                ticks = {core: process_ticks(w.pid) for core, w in zip(cores, workers)}
                busy = busy_percent(previous, current)
                worker_load = {core: 100 * (ticks[core] - previous_ticks[core]) /
                               os.sysconf("SC_CLK_TCK") / (current_time - previous_time) for core in cores}
                freq = frequencies(cores, "scaling_cur_freq")
                flags = throttle_flags()
                row = {"type": "sample", "elapsed_s": elapsed, "temp_c": temp,
                       "busy_percent": busy, "worker_percent": worker_load,
                       "frequency_khz": freq, "throttled": flags}
                log.write(json.dumps(row) + "\n")
                gate.observe(elapsed, temp, busy, worker_load, freq, flags)
                atomic(directory / "thermal-progress.json", {**row, "status": "RUNNING",
                       "serial": expected_serial, "duration_s": duration, "max_temp_c": gate.max_temp})
                previous, previous_ticks, previous_time = current, ticks, current_time
                if elapsed >= duration:
                    result.update(gate.finish(elapsed, duration))
                    result.update(status="PASS", reason="Duration, temperature, load and power gates passed.",
                                  load_verified=True)
                    break
        except Exception as exc:
            result.update(status="FAIL", reason=str(exc))
        finally:
            stop.set()
            for worker in workers:
                worker.join(timeout=1)
            for worker in workers:
                if worker.is_alive():
                    worker.terminate()
                    worker.join(timeout=1)
                if worker.is_alive():
                    worker.kill()
                    worker.join(timeout=1)
            result["elapsed_s"] = time.monotonic() - started
            result["max_temp_c"] = gate.max_temp if gate else None
            log.write(json.dumps({"type": "summary", **result}) + "\n")
            atomic(summary_path, result)
            atomic(directory / "thermal-progress.json", result)
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--directory", type=Path, required=True)
    p.add_argument("--duration", type=float, required=True)
    p.add_argument("--serial", required=True)
    a = p.parse_args()
    raise SystemExit(run(a.directory, a.duration, a.serial))
