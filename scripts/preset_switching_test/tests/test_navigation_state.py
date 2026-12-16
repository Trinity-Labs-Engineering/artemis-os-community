from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from remote import ArtemisRemote, RemoteError
from run_test import HarnessError, manifest_songs, verify_active_song


class NavigationStateTests(unittest.TestCase):
    def test_single_song_retains_device_id_for_timing_correlation(self) -> None:
        songs = manifest_songs({"active_song_id": "song-output-routing",
            "presets": [{"slot": slot, "name": str(slot), "kind": "analog"}
                        for slot in (1, 2)]})
        self.assertEqual("song-output-routing", songs[0].song_id)

    def test_remote_python_arguments_are_shell_quoted_for_openssh(self) -> None:
        completed = Mock(returncode=0, stdout="", stderr="")
        remote = ArtemisRemote("device", "/data")
        with patch("remote.subprocess.run", return_value=completed) as run:
            remote.run_script("", "/data/root with spaces", "Worst Cases (no Exp)")
        self.assertEqual(
            "python3 - '/data/root with spaces' 'Worst Cases (no Exp)'",
            run.call_args.args[0][-1],
        )

    def test_manifest_reads_actual_song_id_from_persisted_jam_state(self) -> None:
        class LocalRemote(ArtemisRemote):
            def run_script(self, script: str, *args: str, **kwargs: object) -> str:
                return subprocess.run(
                    [sys.executable, "-", *args], input=script,
                    capture_output=True, text=True, check=True,
                ).stdout

        with tempfile.TemporaryDirectory() as directory:
            objects = Path(directory) / "objects"
            objects.mkdir()
            path = objects / "jam-state.json"
            path.write_text(json.dumps({"payload": {
                "songId": "worst-case-song-2", "songName": "Same display name",
                "selectedPreset": 1, "slots": [],
            }}))
            remote = LocalRemote("unused", directory)
            snapshot = Path(directory) / "banks" / "my-bank" / "snap" / "preset.json"
            snapshot.parent.mkdir(parents=True)
            snapshot.write_text(json.dumps({"type": "Snapshot", "name": "First Snapshot"}))
            state = json.loads(path.read_text())
            state["payload"]["slots"] = [{"path": str(snapshot)}]
            path.write_text(json.dumps(state))
            manifest = remote.load_manifest()
            self.assertEqual("worst-case-song-2", manifest["active_song_id"])
            self.assertEqual("virtual", manifest["presets"][0]["kind"])
            self.assertIs(manifest["presets"][0]["v1_bypass"], False)
            self.assertIs(manifest["presets"][0]["v2_bypass"], False)
            path.write_text(json.dumps({"payload": {"slots": []}}))
            self.assertEqual("", remote.load_manifest()["active_song_id"])

    def test_verification_waits_for_persisted_song_id_to_catch_up(self) -> None:
        remote = Mock()
        remote.load_manifest.side_effect = [
            {"active_song_id": "old"}, {"active_song_id": "expected"},
        ]
        with patch("run_test.time.sleep"):
            result = verify_active_song(remote, "expected")
        self.assertTrue(result["verified"])
        self.assertEqual(2, result["attempts"])
        self.assertEqual("expected", result["active_song_id"])
        self.assertTrue(all(call.kwargs["timeout_seconds"] > 0
                            for call in remote.load_manifest.call_args_list))

    def test_verification_rejects_matching_name_with_wrong_or_missing_id(self) -> None:
        for actual in ("wrong", ""):
            with self.subTest(actual=actual):
                remote = Mock()
                remote.load_manifest.return_value = {
                    "active_song_id": actual, "active_song_name": "Expected song name",
                }
                with patch("run_test.time.monotonic", side_effect=[0.0, 0.0, 3.0]):
                    with self.assertRaisesRegex(HarnessError, "expected songId 'expected'"):
                        verify_active_song(remote, "expected")

    def test_ssh_read_timeout_is_a_bounded_verification_failure(self) -> None:
        remote = ArtemisRemote("device", "/data")
        with patch("remote.subprocess.run", side_effect=subprocess.TimeoutExpired("ssh", 0.1)):
            with self.assertRaisesRegex(RemoteError, "timed out"):
                remote.load_manifest(timeout_seconds=0.1)
        remote = Mock()
        remote.load_manifest.side_effect = RemoteError("SSH timed out")
        with patch("run_test.time.monotonic", side_effect=[0.0, 0.0, 3.0]):
            with self.assertRaisesRegex(HarnessError, "SSH timed out"):
                verify_active_song(remote, "expected")
