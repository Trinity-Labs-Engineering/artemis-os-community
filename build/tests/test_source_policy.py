"""Simulate device identities and mountinfo without mounting a device or modifying /etc."""
import os
from pathlib import Path
import runpy
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

POLICY = Path(__file__).resolve().parents[1] / "rootfs/usr/local/sbin/artemis-source-policy"


class SourcePolicyTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        home = self.home = root / "home/dev"
        home.mkdir(parents=True)
        self.live = home / "artemis-os"
        self.cwd = self.live
        self.mounts = root / "proc/self/mountinfo"
        self.mounts.parent.mkdir(parents=True)
        self.mounts.write_text("1 0 1:0 / / rw - ext4 root rw\n2 1 1:1 / /data rw - ext4 data rw\n")
        self.profile = root / "etc/artemis/build-profile"
        self.profile.parent.mkdir(parents=True)
        self.profile.write_text("standard\n")
        self.profile.with_name("development-user").write_text("dev\n")
        self.check = runpy.run_path(str(POLICY))["check"]

        def device(path):
            return home if path == str(home) else root / path.lstrip("/")
        device.home = lambda: home
        device.cwd = lambda: self.cwd
        self.check.__globals__["Path"] = device
        self.enterContext(patch("pwd.getpwnam", return_value=SimpleNamespace(
            pw_uid=1000, pw_name="dev", pw_dir=str(home))))
        self.enterContext(patch("os.getuid", return_value=1000))
        stat = os.stat
        self.enterContext(patch("os.stat", side_effect=lambda path, **kw: stat(root if path == "/" else path, **kw)))
        self.enterContext(patch.dict(self.check.__globals__, {"trusted": lambda p: (p.stat().st_ino, 1)}))

    def checkout(self, path):
        for name in ("main.sh", ".git/config", ".gitmodules", "scripts/device_bootstrap.sh"):
            (path / name).parent.mkdir(parents=True, exist_ok=True)
            (path / name).touch()
        (path / "src").mkdir()

    def test_fresh_clone_does_not_authorise_replacement(self):
        self.check(mode="before-clone")
        self.checkout(self.live)
        self.check(mode="bootstrap")
        with self.assertRaises(PermissionError):
            self.check(mode="before-clone")
        with self.assertRaises(OSError):
            self.check()

    def test_staged_checkout_still_needs_complete_live_tree(self):
        self.checkout(self.live)
        self.cwd = self.home / ".artemis-stage-example"
        self.checkout(self.cwd)
        with self.assertRaises(OSError):
            self.check(mode="bootstrap")
        for d in ("src/houston/ui", "src/launchpad/ui", "src/launchpad/appman/bin"):
            (self.live / d).mkdir(parents=True)
        (self.live / "src/launchpad/appman/bin/prod_to_dev.py").touch()
        self.assertEqual(self.check(), self.check(mode="bootstrap"))
        self.cwd = self.home / "other"
        self.checkout(self.cwd)
        with self.assertRaises(PermissionError):
            self.check(mode="bootstrap")

    def test_redirected_checkout_and_unexpected_mounts(self):
        self.checkout(self.live)
        link = self.live / "src/houston"
        link.symlink_to(self.home)
        with self.assertRaises(PermissionError):
            self.check(mode="bootstrap")
        link.unlink()
        self.mounts.write_text(self.mounts.read_text() + f"3 0 1:0 / {link} rw - ext4 root rw\n")
        with self.assertRaises(PermissionError):
            self.check(mode="bootstrap")

    def test_sd_missing_marker_and_read_only_mounts(self):
        self.checkout(self.live)
        self.profile.write_text("sd-production\n")
        with self.assertRaises(PermissionError):
            self.check(mode="bootstrap")
        self.profile.write_text("standard\n")
        self.mounts.write_text(self.mounts.read_text().replace("data rw", "data ro"))
        with self.assertRaises(PermissionError):
            self.check(mode="bootstrap")
        self.profile.unlink()
        with self.assertRaises(FileNotFoundError):
            self.check(mode="bootstrap")

    def test_untrusted_marker(self):
        self.profile.chmod(0o666)
        with self.assertRaises(PermissionError):
            runpy.run_path(str(POLICY))["trusted"](self.profile)
