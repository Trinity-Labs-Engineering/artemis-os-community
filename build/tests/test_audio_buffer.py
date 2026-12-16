"""Exercise boot-only JACK selection without touching the host audio server."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
PREPARE = ROOT / "build/rootfs/usr/local/bin/artemis_prepare_audio_buffer"
SERVER = ROOT / "build/rootfs/usr/local/bin/artemis_jack_server"


class AudioBufferBootTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.preference = self.root / "preference"
        self.boot = self.root / "run/buffer.env"
        self.env = {**os.environ, "ARTEMIS_JACK_BUFFER_FILE": str(self.preference),
                    "ARTEMIS_JACK_BOOT_ENV_FILE": str(self.boot),
                    "JACK_FRAMES_PER_PERIOD": "32", "JACK_PERIODS": "2"}

    def prepare(self):
        result = subprocess.run(["bash", str(PREPARE)], env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return dict(line.split("=", 1) for line in self.boot.read_text().splitlines())

    def test_default_is_32_and_both_choices_reach_jack_with_existing_rt_profile(self):
        self.assertEqual(self.prepare()["JACK_FRAMES_PER_PERIOD"], "32")
        tools = self.root / "bin"
        tools.mkdir()
        jackd = tools / "jackd"
        jackd.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
        jackd.chmod(0o755)
        for frames in (32, 64):
            with self.subTest(frames=frames):
                self.boot.unlink()
                self.preference.write_text(f"{frames}\n")
                active = self.prepare()
                result = subprocess.run(["bash", str(SERVER)], capture_output=True, text=True,
                    env={**self.env, **active, "PATH": f"{tools}:{os.environ['PATH']}",
                         "ARTEMIS_JACK_SERVICE_MANAGED": "1", "JACK_REALTIME": "1",
                         "JACK_REALTIME_PRIORITY": "80", "JACK_SAMPLE_RATE": "48000",
                         "JACK_DEVICE": "", "JACK_CAPTURE_DEVICE": "hw:CS4282P,0",
                         "JACK_PLAYBACK_DEVICE": "hw:CS4282P,0", "HOUSTON_JACK_LOG": ""})
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines()[1:],
                    ["-R", "-P", "80", "-d", "alsa", "-d", "hw:CS4282P,0", "-i", "2", "-o", "2",
                     "-r", "48000", "-p", str(frames), "-n", "2"])

    def test_pending_choice_survives_but_service_restart_keeps_current_boot(self):
        active = self.prepare()
        self.preference.write_text("64\n")
        modified = self.boot.stat().st_mtime_ns
        self.assertEqual(self.prepare(), active)
        self.assertEqual(self.boot.stat().st_mtime_ns, modified)
        self.boot.unlink()  # /run is cleared on reboot
        self.assertEqual(self.prepare()["JACK_FRAMES_PER_PERIOD"], "64")
        self.assertEqual(self.preference.read_text(), "64\n")

    def test_invalid_preferences_fall_back_without_shell_evaluation(self):
        for invalid in ("128", "0", "", "$(touch " + str(self.root / "executed") + ")"):
            with self.subTest(invalid=invalid):
                self.boot.unlink(missing_ok=True)
                self.preference.write_text(invalid + "\n")
                self.assertEqual(self.prepare()["JACK_FRAMES_PER_PERIOD"], "32")
                self.assertFalse((self.root / "executed").exists())

    def test_accepts_juce_style_crlf_preference(self):
        self.preference.write_bytes(b"64\r\n")
        self.assertEqual(self.prepare()["JACK_FRAMES_PER_PERIOD"], "64")

    def test_explicit_preference_uses_two_periods_but_unset_keeps_build_profile(self):
        self.env.update(JACK_FRAMES_PER_PERIOD="128", JACK_PERIODS="3")
        self.assertEqual(self.prepare(), {"JACK_FRAMES_PER_PERIOD": "128", "JACK_PERIODS": "3"})
        self.boot.unlink()
        self.preference.write_text("64\n")
        self.assertEqual(self.prepare(), {"JACK_FRAMES_PER_PERIOD": "64", "JACK_PERIODS": "2"})


if __name__ == "__main__":
    unittest.main()
