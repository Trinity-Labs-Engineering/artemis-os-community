"""Offline contract/fault tests. No network, audio, sensors or CPU stress workers."""
import copy
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from dataclasses import dataclass
from unittest.mock import Mock, patch
from urllib.error import HTTPError

QC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(QC))
from rolling.model import Batch, MANUAL_CHECKS, relay_verdict
from rolling.hardware import configuration, target, phase1, Session, Rig
from rolling.thermal import ThermalGate, busy_percent
from rolling import thermal, midi, device
from rolling.terminal import CommandLine, display_units, explain, wrapped


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.batch = Batch(Path(self.tmp.name) / "batch", {"power_off_seconds": 30})

    def add(self, serial="serial-a", ip="dev@192.168.1.20"):
        return self.batch.add(ip, serial, serial)

    def test_unknown_unit_has_an_actionable_message(self):
        with self.assertRaisesRegex(ValueError, "Unknown unit.*U-number"):
            self.batch.unit("91")

    def phase1_pass(self, unit, duration=401.2):
        self.batch.phase1_done(unit["id"], True, duration, "passed", True)

    def soak_pass(self, unit):
        self.batch.soak_done(unit["id"], {"status": "PASS", "serial": unit["serial"],
            "duration_s": unit["phase1_seconds"], "elapsed_s": unit["phase1_seconds"],
            "max_temp_c": 58, "load_verified": True, "reason": "Passed", "warnings": []})

    def test_three_phases_overlap_only_after_swap(self):
        first = self.add()
        with self.assertRaises(ValueError):
            self.add("serial-b", "dev@192.168.1.21")
        self.phase1_pass(first)
        self.assertEqual(first["status"], "WAIT_SWAP")
        self.assertEqual(first["phase1_seconds"], 402)
        self.assertTrue(self.batch.swap(first["id"]))
        second = self.add("serial-b", "dev@192.168.1.21")
        self.soak_pass(first)
        self.batch.manual_start(first["id"])
        self.phase1_pass(second)
        self.batch.swap(second["id"])
        third = self.add("serial-c", "dev@192.168.1.22")
        self.assertEqual([first["status"], second["status"], third["status"]], ["MANUAL", "SOAK", "PHASE1"])

    def test_automated_pass_is_not_shipping_pass(self):
        unit = self.add()
        self.phase1_pass(unit)
        self.batch.swap(unit["id"])
        self.soak_pass(unit)
        self.assertEqual(unit["status"], "WAIT_MANUAL")
        self.assertIn("DO NOT SHIP", (self.batch.directory / unit["id"] / "QC.txt").read_text())
        with self.assertRaises(ValueError):
            self.batch.finish(unit["id"])
        self.batch.manual_start(unit["id"])
        for check in MANUAL_CHECKS:
            self.batch.mark(unit["id"], check, "pass", "Checked", "Operator")
        self.batch.cycles(unit["id"], 9, 30, "Operator")
        with self.assertRaises(ValueError):
            self.batch.finish(unit["id"])
        with self.assertRaises(ValueError):
            self.batch.cycles(unit["id"], 10, 29, "Operator")
        self.batch.cycles(unit["id"], 10, 30, "Operator")
        self.batch.finish(unit["id"])
        self.assertEqual(unit["status"], "WAIT_RESET")
        self.assertIn("DO NOT SHIP", (self.batch.directory / unit["id"] / "QC.txt").read_text())
        unit["reset_token"] = "receipt"
        self.batch.begin_reset(unit["id"], "Operator")
        receipt = dict(serial=unit["serial"], token="receipt", factory_reset=True, base_locked=True, ssh_disabled=True,
                       credentials_cleared=True, wifi_cleared=True, qc_cleared=True, browser_cleared=True,
                       storage_cleared=True)
        self.batch.reset_result(unit["id"], {**receipt, "ssh_disabled": False}, "SSH still open")
        self.assertEqual(unit["status"], "RESET_CHECK")
        self.batch.reset_result(unit["id"], {**receipt, "token": "stale"}, "Old result")
        self.assertNotEqual(unit["status"], "PASS")
        self.batch.reset_result(unit["id"], receipt, "")
        self.assertEqual(unit["status"], "PASS")
        self.assertIn("SHIP ELIGIBLE", (self.batch.directory / unit["id"] / "QC.txt").read_text())

    def test_failed_manual_check_cannot_ship(self):
        unit = self.add()
        self.phase1_pass(unit)
        self.batch.swap(unit["id"])
        self.soak_pass(unit)
        self.batch.manual_start(unit["id"])
        for check in MANUAL_CHECKS:
            self.batch.mark(unit["id"], check, "fail" if check == "leds" else "pass", "", "Operator")
        self.batch.cycles(unit["id"], 10, 30, "Operator")
        self.batch.finish(unit["id"])
        self.assertEqual(unit["status"], "FAIL")

    def test_failed_boot_can_end_manual_without_finishing_checklist(self):
        unit = self.add()
        self.phase1_pass(unit)
        self.batch.swap(unit["id"])
        self.soak_pass(unit)
        self.batch.manual_start(unit["id"])
        self.batch.manual_fail(unit["id"], "Boot failed on cycle 3", "Alice")
        self.assertEqual(unit["phase3"], "FAIL")
        self.assertEqual(unit["status"], "FAIL")
        self.assertIn("cycle 3", unit["notes"][0]["text"])

    def test_cleanup_failure_blocks_release_and_soak(self):
        unit = self.add()
        self.batch.phase1_done(unit["id"], True, 400, "Restore failed", False)
        self.assertEqual(unit["phase1"], "FAIL")
        with self.assertRaises(ValueError):
            self.batch.swap(unit["id"])

    def test_failed_phase1_releases_without_starting_heat(self):
        unit = self.add()
        self.batch.phase1_done(unit["id"], False, 30, "Bad routing", True)
        self.assertFalse(self.batch.swap(unit["id"]))
        self.assertEqual(unit["phase2"], "PENDING")

    def test_duplicate_serial_or_live_ip_is_refused(self):
        unit = self.add()
        self.phase1_pass(unit)
        self.batch.swap(unit["id"])
        with self.assertRaises(ValueError):
            self.add("serial-a", "dev@192.168.1.21")
        with self.assertRaises(ValueError):
            self.add("serial-b", "dev@192.168.1.20")

    def test_repeated_retries_preserve_failed_history(self):
        old = self.add()
        for _ in range(2):
            self.batch.phase1_done(old["id"], False, 30, "Bad cable", True)
            self.batch.swap(old["id"])
            old = self.batch.add(old["target"], old["label"], old["serial"], retry_of=old["id"])
        self.assertEqual([u["status"] for u in self.batch.data["units"]], ["FAIL", "FAIL", "PHASE1"])

    def test_resume_marks_running_jobs_interrupted(self):
        unit = self.add()
        loaded = Batch(self.batch.directory, resume=True)
        self.assertEqual(loaded.unit(unit["id"])["status"], "INTERRUPTED")
        self.assertFalse(loaded.unit(unit["id"])["cleanup_ok"])
        self.assertEqual(loaded.data["rig_unit"], unit["id"])

    def test_soak_retry_retains_failure_and_does_not_take_the_rig(self):
        unit = self.add()
        self.phase1_pass(unit)
        self.batch.swap(unit["id"])
        self.batch.soak_done(unit["id"], {"status": "FAIL", "reason": "load check"})
        other = self.add("serial-b", "dev@192.168.1.136")
        self.batch.retry_soak(unit["id"], "/retained/001")
        self.assertEqual(self.batch.data["rig_unit"], other["id"])
        self.assertEqual(unit["phase1"], "PASS")
        self.assertEqual(unit["phase2"], "RUNNING")
        self.assertEqual(unit["thermal_history"][0]["result"]["status"], "FAIL")
        self.assertEqual(sum(e["phase"] == 2 for e in unit["timeline"]), 2)

    def test_resume_preserves_completed_manual_evidence(self):
        unit = self.add()
        self.phase1_pass(unit)
        self.batch.swap(unit["id"])
        self.soak_pass(unit)
        self.batch.manual_start(unit["id"])
        self.batch.mark(unit["id"], "guitar", "pass", "Both inputs", "Alice")
        loaded = Batch(self.batch.directory, resume=True)
        self.assertEqual(loaded.unit(unit["id"])["manual"]["guitar"]["operator"], "Alice")

    def test_incomplete_or_wrong_serial_soak_never_passes(self):
        for replacement in [{"serial": "wrong"}, {"max_temp_c": 80}, {"max_temp_c": None},
                            {"elapsed_s": 5}, {"duration_s": 5}, {"load_verified": False}]:
            with self.subTest(replacement=replacement):
                batch = Batch(Path(self.tmp.name) / ("bad-" + str(len(list(Path(self.tmp.name).iterdir())))),
                              {"power_off_seconds": 30})
                unit = batch.add("dev@192.168.1.20", "", "serial")
                batch.phase1_done(unit["id"], True, 400, "", True)
                batch.swap(unit["id"])
                result = {"status": "PASS", "serial": "serial", "duration_s": 400,
                          "elapsed_s": 400, "max_temp_c": 59, "load_verified": True}
                batch.soak_done(unit["id"], {**result, **replacement})
                self.assertEqual(unit["status"], "FAIL")


class ThermalTests(unittest.TestCase):
    def gate(self):
        return ThermalGate([0, 1, 2, 3], dict.fromkeys(range(4), 2400000), 0)

    def observe(self, gate, second, temp=55, busy=100, worker=100, freq=2400000, flags=0):
        cores = range(4)
        gate.observe(second, temp, dict.fromkeys(cores, busy), dict.fromkeys(cores, worker),
                     dict.fromkeys(cores, freq), flags)

    def test_exact_80_is_immediate_failure_even_in_warmup(self):
        with self.assertRaisesRegex(RuntimeError, "cutoff"):
            self.observe(self.gate(), 0, temp=80)

    def test_invalid_sensor_and_missing_core_fail(self):
        for value in [float("nan"), float("inf"), -1, 0, 125]:
            with self.subTest(value=value), self.assertRaises(RuntimeError):
                self.observe(self.gate(), 1, temp=value)
        with self.assertRaisesRegex(RuntimeError, "Missing core"):
            self.gate().observe(5, 55, {0: 100}, {0: 100}, {0: 2400000}, 0)

    def test_load_is_verified_not_just_worker_presence(self):
        gate = self.gate()
        for second in range(5, 9):
            self.observe(gate, second, worker=0)
        with self.assertRaisesRegex(RuntimeError, "sustain load"):
            self.observe(gate, 9, worker=0)

    def test_display_and_irq_cpu_time_count_towards_total_core_load(self):
        gate = self.gate()
        for second in range(5, 11):
            self.observe(gate, second, busy=100, worker=60)
        result = gate.finish(10, 10)
        self.assertEqual(result["per_core_mean"][0]["busy_percent"], 100)
        self.assertEqual(result["per_core_mean"][0]["worker_percent"], 60)

    def test_capped_clock_fails_even_with_full_utilization(self):
        gate = self.gate()
        for second in range(5, 11):
            self.observe(gate, second, freq=600000)
        with self.assertRaisesRegex(RuntimeError, "frequency"):
            gate.finish(10, 10)

    def test_low_average_or_incomplete_duration_fails(self):
        gate = self.gate()
        for second in range(5, 11):
            self.observe(gate, second, busy=92, worker=80)
        with self.assertRaisesRegex(RuntimeError, "95%"):
            gate.finish(10, 10)
        with self.assertRaisesRegex(RuntimeError, "Incomplete"):
            gate.finish(9, 10)

    def test_60_is_advisory_but_not_false_failure(self):
        gate = self.gate()
        for second in range(5, 11):
            self.observe(gate, second, temp=62)
        result = gate.finish(10, 10)
        self.assertTrue(result["warnings"])
        self.assertEqual(len(result["per_core_mean"]), 4)

    def test_power_fault_and_new_historical_flag_fail(self):
        for flags in [1, 2, 4, 8, 0x10000]:
            with self.subTest(flags=flags), self.assertRaisesRegex(RuntimeError, "throttling"):
                self.observe(self.gate(), 5, flags=flags)

    def test_cpu_counter_reset_and_cpu_hotplug_fail(self):
        self.assertEqual(busy_percent({0: (100, 50)}, {0: (200, 50)}), {0: 100})
        with self.assertRaises(RuntimeError):
            busy_percent({0: (100, 50)}, {0: (90, 50)})
        with self.assertRaises(RuntimeError):
            busy_percent({0: (100, 50)}, {1: (200, 50)})

    def test_hot_start_never_spawns_a_load_worker(self):
        with tempfile.TemporaryDirectory() as directory:
            context = Mock()
            with patch.object(thermal, "serial", return_value="serial"), \
                 patch.object(thermal, "cpu_counters", return_value=dict.fromkeys(range(4), (100, 0))), \
                 patch.object(thermal.os, "sched_getaffinity", return_value=set(range(4))), \
                 patch.object(thermal, "temperature_path", return_value=Path("/fake")), \
                 patch.object(thermal, "temperature", return_value=80), \
                 patch.object(thermal, "frequencies", return_value=dict.fromkeys(range(4), 2400000)), \
                 patch.object(thermal, "throttle_flags", return_value=0), \
                 patch.object(thermal.multiprocessing, "get_context", return_value=context), \
                 patch.object(thermal.signal, "signal"):
                self.assertEqual(thermal.run(directory, 10, "serial"), 1)
            context.Process.assert_not_called()
            result = json.loads((Path(directory) / "thermal-summary.json").read_text())
            self.assertEqual(result["max_temp_c"], 80)
            self.assertEqual(result["status"], "FAIL")

    def simulated_soak(self, fault=None):
        """Run the monitor with a fake clock and fake processes; never spawn load."""
        clock = [0.0]
        workers = []
        context = Mock()

        def create_worker(*args, **kwargs):
            worker = Mock(pid=1000+len(workers))
            worker.is_alive.return_value = False if fault == "dead_worker" else True
            worker.join.side_effect = lambda **_: setattr(worker.is_alive, "return_value", False)
            workers.append(worker)
            return worker

        context.Process.side_effect = create_worker
        context.Event.return_value.is_set.return_value = False
        def sample(_sensor):
            if fault == "sensor_lost" and clock[0] >= 2:
                raise OSError("Sensor disappeared")
            return 80 if fault == "hot" and clock[0] >= 2 else 55

        def sleep(seconds):
            clock[0] += seconds

        with tempfile.TemporaryDirectory() as directory:
            lease = Path(directory) / "thermal.lease"
            lease.touch()
            epoch = lease.stat().st_mtime
            with patch.object(thermal, "serial", return_value="serial"), \
                 patch.object(thermal, "cpu_counters", side_effect=lambda: dict.fromkeys(
                     range(4), (1000 + int(clock[0]*100), 0))), \
                 patch.object(thermal, "process_ticks", side_effect=lambda _: int(clock[0]*100)), \
                 patch.object(thermal.os, "sysconf", return_value=100), \
                 patch.object(thermal.os, "sched_getaffinity", return_value=set(range(4))), \
                 patch.object(thermal, "temperature_path", return_value=Path("/fake")), \
                 patch.object(thermal, "temperature", side_effect=sample), \
                 patch.object(thermal, "frequencies", return_value=dict.fromkeys(range(4), 2400000)), \
                 patch.object(thermal, "throttle_flags", return_value=0), \
                 patch.object(thermal.multiprocessing, "get_context", return_value=context), \
                 patch.object(thermal.time, "monotonic", side_effect=lambda: clock[0]), \
                 patch.object(thermal.time, "time", side_effect=lambda: epoch + clock[0]), \
                 patch.object(thermal.time, "sleep", side_effect=sleep), \
                 patch.object(thermal.signal, "signal"):
                code = thermal.run(directory, 45 if fault == "lease" else 10, "serial")
            result = json.loads((Path(directory) / "thermal-summary.json").read_text())
            context.Event.return_value.set.assert_called_once()
            self.assertEqual(len(workers), 4)
            self.assertTrue(all(not worker.is_alive() for worker in workers))
            return code, result

    def test_monitor_completes_full_duration_with_verified_load(self):
        code, result = self.simulated_soak()
        self.assertEqual(code, 0)
        self.assertTrue(result["load_verified"])
        self.assertEqual(result["elapsed_s"], 10)
        self.assertEqual(len(result["per_core_mean"]), 4)

    def test_monitor_stops_all_fake_workers_for_live_faults(self):
        for fault, reason in [("hot", "cutoff"), ("sensor_lost", "Sensor disappeared"),
                              ("lease", "heartbeat lost"), ("dead_worker", "exited early")]:
            with self.subTest(fault=fault):
                code, result = self.simulated_soak(fault)
                self.assertEqual(code, 1)
                self.assertEqual(result["status"], "FAIL")
                self.assertFalse(result["load_verified"])
                self.assertIn(reason, result["reason"])
                if fault == "lease":
                    self.assertLessEqual(result["elapsed_s"], 31)


class EvidenceAndAdapterTests(unittest.TestCase):
    def test_subset_or_bad_capture_is_never_accepted(self):
        document = {"complete": True, "exhaustive": False, "entries": [],
                    "jack_xruns_total": 0}
        with self.assertRaises(ValueError):
            relay_verdict(document)
        document["entries"] = [{"preset": 0, "state_code": "00000000", "passed": True,
                                "errors": [], "measurement": {"xruns": 1}}]
        with self.assertRaisesRegex(ValueError, "measurement failed"):
            relay_verdict(document, 1)
        document["entries"][0]["measurement"]["xruns"] = 0
        document["entries"][0]["route"] = {"applied": {"routeSlots": 12}}
        document["restored_route"] = {"status": "known", "applied": {"routeSlots": 12}}
        document["jack_xruns_total"] = 7
        self.assertIn("7 host JACK", relay_verdict(document, 1)[0])
        document["restoration_error"] = "No bypass"
        with self.assertRaises(ValueError):
            relay_verdict(document, 1)

    def test_standard_and_legacy_capture_configs(self):
        self.assertEqual(configuration()["capture_inputs"], [2, 3, 4, 5, 6, 7, 8])
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / "config.json"
            p.write_text(json.dumps({"capture_inputs": [6, 2, 3, 4, 5, 7, 8]}))
            self.assertEqual(configuration(p)["capture_inputs"][0], 6)
            p.write_text(json.dumps({"capture_inputs": [6, 3, 4, 5, 6, 7, 8]}))
            with self.assertRaises(ValueError):
                configuration(p)

    def test_shell_injection_addresses_are_rejected(self):
        self.assertEqual(target("20", configuration()), "dev@192.168.1.20")
        for address in ["20;id", "dev@$(id)", "-oProxyCommand=evil", "dev@192.168.1.999"]:
            with self.subTest(address=address), self.assertRaises(ValueError):
                target(address, configuration())

    def test_prepare_failure_still_attempts_both_restorations(self):
        session = Mock()
        session.target = "dev@192.168.1.20"
        session.action.side_effect = [RuntimeError("prepare failed"), {"restored": True}, {}]
        rig = Mock()
        with tempfile.TemporaryDirectory() as directory:
            result = phase1(session, Path("/fake"), directory, "serial", rig,
                            Mock(is_set=lambda: False), lambda _: None)
        self.assertFalse(result[0])
        self.assertTrue(result[3])
        self.assertEqual([c.args[0] for c in session.action.call_args_list], ["prepare", "restore", "release"])
        rig.restore.assert_called_once()
        session.unforward.assert_called_once()

    def test_mixer_failure_does_not_prepare_device(self):
        rig = Mock()
        rig.configure.side_effect = RuntimeError("wrong mixer")
        session = Mock(target="dev@192.168.1.20")
        with tempfile.TemporaryDirectory() as directory:
            result = phase1(session, Path("/fake"), directory, "serial", rig,
                            Mock(is_set=lambda: False), lambda _: None)
        session.action.assert_not_called()
        rig.restore.assert_called_once()
        self.assertFalse(result[0])

    def test_guard_stops_a_sleeping_child_on_controller_eof(self):
        # A sleeping Python process only: never an audio client or stress worker.
        process = subprocess.Popen([sys.executable, str(QC / "rolling/guard.py"), "--timeout", "5",
                                    "--", sys.executable, "-c", "import time; time.sleep(30)"],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        time.sleep(.15)
        process.stdin.close()
        self.assertEqual(process.wait(timeout=5), 130)
        process.stdout.close()


@dataclass(eq=True)
class Message:
    type: str
    channel: int = 0
    control: int = 0
    value: int = 0
    program: int = 0


class MidiBench:
    """Independent fake device/clock; no MIDI libraries or ports are opened."""
    entries = [{"state_code": code, "midi": {"controller": 1, "value": value}}
               for value, code in enumerate(["00000000", "10000000"])]

    def __init__(self, fault=None):
        self.mode = "thru"
        self.current = "00000000"
        self.queue = []
        self.clock = 0
        self.fault = fault
        self.checks = []

    def sleep(self, seconds):
        self.clock += seconds

    def poll(self):
        return self.queue.pop(0) if self.queue else None

    def iter_pending(self):
        while self.queue:
            yield self.queue.pop(0)

    def route(self):
        return self.current

    def send(self, msg):
        if (msg.type == "control_change" and msg.control == 1 and msg.value in (0, 1) and
                (self.mode != "off" or self.fault == "off_activates") and
                (msg.channel == 0 or self.fault == "wrong_channel")):
            self.current = self.entries[msg.value]["state_code"]
        if self.mode == "thru" or (self.mode == "receive" and self.fault == "receive_echo"):
            if self.fault != "dropped_echo":
                self.queue.append(msg)
            if self.fault == "duplicate_echo":
                self.queue.append(msg)
            if self.fault == "unexpected_message":
                self.queue.append(Message("program_change", program=42))

    def rpc(self, method, args=None):
        if method == "runtime.midiReceiveMode.set":
            self.mode = args["mode"]
            return {"midiIn": {"mode": self.mode}, "midi": {"dryRun": self.fault == "dry_run"}}
        if method == "midi.map.get":
            return {"midiMap": {"entries": [{"messageType": "cc", "controller": 1}]}}
        if method == "runtime.presetMidi.send":
            kind, values = args["preset"]["midi"]["midi_out"][0].split(":")
            values = list(map(int, values.split(",")))
            msg = (Message("control_change", channel=values[0]-1, control=values[1], value=values[2])
                   if kind == "CC" else Message("program_change", channel=values[0]-1, program=values[1]))
            if self.fault != "dropped_output":
                self.queue.append(msg)
            return {"midi": {"skipped": self.fault == "skipped_output"}}
        raise AssertionError(method)

    def run(self):
        with patch.object(midi.time, "monotonic", side_effect=lambda: self.clock):
            return midi.run_suite(self, self, self, Message, self.entries,
                                  lambda actual, expected: actual == expected,
                                  self.checks.append, sleep=self.sleep)


class MidiTests(unittest.TestCase):
    def test_waits_for_preset_listener_after_ports_are_proven(self):
        bench = MidiBench()
        bench.current = "booting"
        original = bench.send
        drops = [2]
        def send(msg):
            if msg.type == "control_change" and msg.control == 1 and drops[0]:
                drops[0] -= 1
                return
            original(msg)
        bench.send = send
        bench.run()
        ready = next(r for r in bench.checks if r["kind"] == "preset-listener-ready")
        self.assertEqual(ready["attempts"], 3)

    def test_missing_output_message_is_not_masked_by_restore_failure(self):
        bench = MidiBench("dropped_output")
        bench.route = lambda: "unavailable"
        with self.assertRaisesRegex(RuntimeError, "output-port-probe.*MIDI OUT"):
            bench.run()

    def test_complete_physical_contract(self):
        bench = MidiBench()
        result = bench.run()
        self.assertEqual(result["roundtrip_count"], 100)
        self.assertEqual(result["generated_output_count"], 64)
        self.assertEqual(result["passthrough_channel_boundaries"], 32)
        self.assertEqual(sum(r["kind"] == "generated-output" for r in bench.checks), 64)
        self.assertTrue(all(r["passed"] for r in bench.checks))
        self.assertEqual((bench.mode, bench.current), ("thru", "00000000"))

    def test_mode_filter_port_and_duplicate_faults_are_detected(self):
        for fault in ["off_activates", "receive_echo", "wrong_channel", "dropped_echo",
                      "duplicate_echo", "unexpected_message", "dropped_output", "skipped_output", "dry_run"]:
            with self.subTest(fault=fault), self.assertRaises(RuntimeError):
                MidiBench(fault).run()


class TerminalTests(unittest.TestCase):
    def test_latest_per_pcb_view_preserves_full_attempt_history(self):
        units = [{"id": "U001", "serial": "a", "status": "FAIL"},
                 {"id": "U002", "serial": "b", "status": "SOAK"},
                 {"id": "U003", "serial": "a", "status": "WAIT_SWAP"}]
        self.assertEqual([u["id"] for u in display_units(units)], ["U002", "U003"])
        self.assertEqual(len(units), 3)
        self.assertEqual(display_units(units, all_attempts=True), units)
        self.assertEqual(display_units([]), [])

    def test_ssh_refused_explains_enabling_ssh(self):
        session = Session("dev@192.168.1.91", "/tmp/fake-qc-socket")
        def refused(_command, **kwargs):
            kwargs["stderr"].write("ssh: connect to host 192.168.1.91 port 22: Connection refused\n")
            return Mock(returncode=255)
        with patch("rolling.hardware.subprocess.run", side_effect=refused):
            with self.assertRaisesRegex(RuntimeError, "Enable SSH on this unit"):
                session.connect()

    def test_mixer_scan_refreshes_stale_network_list_before_connect(self):
        with tempfile.TemporaryDirectory() as directory:
            rig = Rig(configuration(), directory)
            names = iter(["5 Towns", "5 Towns\nXR18-65-BE-EF open"])
            commands = []
            def run(command, **_kwargs):
                commands.append(command)
                return Mock(returncode=0, stderr="", stdout=next(names) if command[-1] == "get-networks" else "")
            with patch.object(rig, "wifi_name", side_effect=["5 Towns", "XR18-65-BE-EF"]), \
                 patch("rolling.hardware.subprocess.check_output", return_value='[{"dev":"end0"}]'), \
                 patch("rolling.hardware.subprocess.run", side_effect=run), \
                 patch("rolling.hardware.time.sleep"):
                rig.ensure_network("192.168.1.91")
            self.assertEqual(commands[0][-1], "scan")
            self.assertEqual(sum(c[-1] == "get-networks" for c in commands), 2)
            self.assertEqual(commands[-1][-2:], ["connect", "XR18-65-BE-EF"])
            self.assertEqual(json.loads((Path(directory)/"network-before.json").read_text())["network"], "5 Towns")

    def test_background_ssh_cannot_read_dashboard_keystrokes(self):
        session = Session("dev@192.168.1.91", "/tmp/fake-qc-socket")
        with patch("rolling.hardware.subprocess.run", return_value=Mock(returncode=0, stdout="ok")) as run:
            self.assertEqual(session.run("true"), "ok")
            self.assertEqual(run.call_args.kwargs["stdin"], subprocess.DEVNULL)

    def test_history_preserves_draft_and_allows_editing(self):
        editor = CommandLine(["add 91 PCB-001", "details U001"])
        editor.insert("note draft")
        editor.recall(-1)
        self.assertEqual(editor.text, "details U001")
        editor.recall(-1)
        self.assertEqual(editor.text, "add 91 PCB-001")
        editor.recall(1)
        editor.recall(1)
        self.assertEqual(editor.text, "note draft")
        editor.cursor = 5
        editor.insert("new ")
        self.assertEqual(editor.submit(), "note new draft")
        self.assertEqual(editor.history[-1], "note new draft")
        self.assertEqual(editor.text, "")

    def test_long_error_wraps_without_losing_the_reason(self):
        error = subprocess.CalledProcessError(1, ["iwctl", "station"], stderr=b"Network not found")
        self.assertEqual(explain(error), "iwctl failed: Network not found")
        lines = wrapped("Action needed: " + explain(error), 20)
        self.assertTrue(all(len(line) <= 20 for line in lines))
        self.assertIn("Network not found", " ".join(lines))
        self.assertTrue(explain(StopIteration()))


class DeviceRecoveryTests(unittest.TestCase):
    def test_disconnected_usb_export_returns_to_local_storage(self):
        with tempfile.TemporaryDirectory() as directory:
            before = {"mode": "usb", "hostConnected": False, "installed": True, "localMounted": False}
            after = {**before, "mode": "local", "localMounted": True}
            with patch.object(device, "api", side_effect=[{"usb": before}, {"usb": after}]) as api:
                self.assertEqual(device.ensure_local_storage(Path(directory)), after)
            self.assertEqual(api.call_args_list[-1].args, ("/api/usb-transfer/disable", {}))
            self.assertEqual(json.loads((Path(directory)/"usb-before.json").read_text()), before)

    def test_attached_usb_host_is_not_disconnected(self):
        with tempfile.TemporaryDirectory() as directory:
            for connected in (True, None):
                with self.subTest(connected=connected), patch.object(device, "api", return_value={"usb": {
                    "mode": "usb", "hostConnected": connected, "installed": True}}) as api:
                    with self.assertRaisesRegex(RuntimeError, "Eject Artemis User Files"):
                        device.ensure_local_storage(Path(directory))
                    api.assert_called_once_with("/api/usb-transfer")

    def test_already_local_storage_is_not_changed(self):
        with tempfile.TemporaryDirectory() as directory:
            status = {"mode": "local", "localMounted": True}
            with patch.object(device, "api", return_value={"usb": status}) as api:
                self.assertEqual(device.ensure_local_storage(Path(directory)), status)
                api.assert_called_once_with("/api/usb-transfer")

    def test_launchpad_error_keeps_its_actionable_message(self):
        error = HTTPError("http://local", 423, "Locked", {}, io.BytesIO(
            b'{"ok":false,"message":"Eject User Files before disabling transfer"}'))
        with patch.object(device, "urlopen", side_effect=error):
            with self.assertRaisesRegex(RuntimeError, "HTTP 423.*Eject User Files"):
                device.api("/api/storage/archive", {"name": "qc"})

    def test_soak_retry_archives_old_evidence_before_new_load(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            owner = root / "owner.json"
            info = {"boot_id": "same-boot", "backend_sha256": "same-code"}
            (root/"state.json").write_text(json.dumps({"serial": "abc", "restored": True, "inspection": info}))
            (root/"thermal-summary.json").write_text(json.dumps({"serial": "abc", "status": "FAIL"}))
            (root/"thermal.jsonl").write_text('retained measurement\n')
            with patch.object(device, "OWNER", owner), patch.object(device, "inspect", return_value=info), \
                 patch.object(device, "thermal_start", return_value={"status": "RUNNING"}) as start:
                result = device.thermal_retry(root, "attempt", "abc", 572)
            self.assertEqual(result["status"], "RUNNING")
            start.assert_called_once_with(root, "attempt", "abc", 572)
            self.assertFalse((root/"thermal-summary.json").exists())
            self.assertEqual((root/"thermal-attempts/001/thermal.jsonl").read_text(), 'retained measurement\n')
            with patch.object(device, "inspect", return_value={**info, "boot_id": "changed"}), \
                 patch.object(device, "thermal_start") as start:
                with self.assertRaisesRegex(RuntimeError, "rebooted"):
                    device.thermal_retry(root, "attempt", "abc", 572)
                start.assert_not_called()

    def test_restore_uses_saved_archive_and_normal_handoff(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            owner = root / "owner.json"
            owner.write_text(json.dumps({"run_id": "attempt"}))
            (root / "state.json").write_text(json.dumps({"serial": "abc", "backup": "original.zip",
                "restored": False, "original_running": True, "inspection": {"houston": "/installed/houston"}}))
            with patch.object(device, "OWNER", owner), patch.object(device, "serial", return_value="abc"), \
                 patch.object(device, "stop_houston") as close, patch.object(device, "api") as api, \
                 patch.object(device, "healthy", return_value=False), patch.object(device, "start_houston") as launch:
                result = device.restore(root, "attempt")
            close.assert_called_once_with(Path("/installed/houston"))
            api.assert_called_once_with("/api/storage/restore", {"archive": "original.zip"})
            launch.assert_called_once()
            self.assertTrue(result["restored"])

    def test_wrong_serial_cannot_restore(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "state.json").write_text(json.dumps({"serial": "abc"}))
            with patch.object(device, "serial", return_value="other"), patch.object(device, "api") as api:
                with self.assertRaisesRegex(RuntimeError, "serial mismatch"):
                    device.restore(root, "attempt")
            api.assert_not_called()

    def test_rebooted_soak_is_stopped_but_never_passes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "thermal-start.json").write_text(json.dumps({"pid": None, "boot_id": "previous-boot",
                "serial": "abc", "duration_s": 400}))
            # Only read the host boot ID; no process or sensor access, and no CPU workers.
            result = device.thermal_status(root)
            self.assertEqual(result["status"], "FAIL")
            self.assertFalse(result["load_verified"])
            self.assertTrue((root / "thermal-summary.json").exists())


if __name__ == "__main__":
    unittest.main()
