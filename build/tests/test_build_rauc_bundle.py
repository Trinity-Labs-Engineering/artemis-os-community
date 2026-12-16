#!/usr/bin/env python3
"""Verify the production bundle path with real RAUC and small disk fixtures."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parents[2]


class RaucBundleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="artemis-rauc-test.")
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.work = Path(cls.temporary.name)
        cls.real_rauc = shutil.which("rauc")
        if cls.real_rauc is None:
            raise RuntimeError("rauc is required for the bundle integration test")
        scripts = cls.work / "scripts"
        scripts.mkdir()
        (cls.work / "rootfs").symlink_to(REPO_ROOT / "build/rootfs")
        cls.builder = scripts / "build_rauc_bundle.sh"
        shutil.copy2(REPO_ROOT / "build/scripts/build_rauc_bundle.sh", cls.builder)
        library = (REPO_ROOT / "build/scripts/lib.sh").read_text()
        # Only disk extraction is mocked; signing and metadata come from RAUC.
        (scripts / "lib.sh").write_text(library + '''
partition_path() { printf '%s/p%s\\n' "$FIXTURE_DISK" "$2"; }
''')
        cls.disk = cls.work / "disk"
        cls.disk.mkdir()
        for name in ("p2", "p5"):
            (cls.disk / name).write_bytes(os.urandom(65536))
        cls.image = cls.work / "disk.img"
        cls.image.touch()
        cls.cert = cls.work / "cert.pem"
        cls.key = cls.work / "key.pem"
        subprocess.run([
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
            "-days", "1", "-subj", "/CN=RAUC test/", "-keyout", str(cls.key),
            "-out", str(cls.cert),
        ], check=True, capture_output=True)
        cls.bin = cls.work / "bin"
        cls.bin.mkdir()
        stub = cls.bin / "fixture.py"
        stub.write_text('''#!/usr/bin/env python3
import os
from pathlib import Path
import re
import subprocess
import sys

name = Path(sys.argv[0]).name
args = sys.argv[1:]
if name == "id":
    print("0")
elif name == "blockdev":
    print(Path(args[-1]).stat().st_size)
elif name == "losetup":
    if "--find" in args:
        print("/dev/fixture")
elif name in ("e2fsck", "udevadm"):
    pass
elif name == "rauc":
    result = subprocess.run([os.environ["REAL_RAUC"], *args], capture_output=True, text=True)
    output = result.stdout
    if "--output-format=shell" in args:
        mode = os.environ["METADATA_MODE"]
        if mode == "unquoted":
            output = re.sub(r"(RAUC_IMAGE_SIZE_\\d+)='(\\d+)'", r"\\1=\\2", output)
        elif mode.startswith("bad-size-"):
            filename = mode.removeprefix("bad-size-")
            index = re.search(r"RAUC_IMAGE_NAME_(\\d+)='" + re.escape(filename) + "'", output)[1]
            output = re.sub(r"RAUC_IMAGE_SIZE_" + index + r"=.*", "RAUC_IMAGE_SIZE_" + index + "='1'", output)
        elif mode == "bad-digest":
            output = re.sub(r"RAUC_IMAGE_DIGEST_\\d+=.*", "RAUC_IMAGE_DIGEST_0='wrong'", output)
        elif mode == "bad-version":
            output = output.replace("RAUC_MF_VERSION='test.1'", "RAUC_MF_VERSION='testX1'")
    sys.stdout.write(output)
    sys.stderr.write(result.stderr)
    sys.exit(result.returncode)
else:
    raise RuntimeError(name)
''')
        stub.chmod(0o755)
        for name in ("id", "blockdev", "losetup", "e2fsck", "udevadm", "rauc"):
            (cls.bin / name).symlink_to(stub)

    def build_bundle(self, mode="native", ab_boot=False, expected_error=None):
        output = self.work / f"{mode}-{ab_boot}.raucb"
        env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}",
                   REAL_RAUC=self.real_rauc, FIXTURE_DISK=str(self.disk), METADATA_MODE=mode,
                   ARTEMIS_RAUC_KEYRING=str(self.cert), ARTEMIS_RAUC_CERT=str(self.cert),
                   ARTEMIS_RAUC_KEY=str(self.key), ARTEMIS_RAUC_INTERMEDIATE="",
                   ARTEMIS_AB_BOOT_LAYOUT=str(int(ab_boot)), ARTEMIS_RAUC_BUNDLE_VERSION="test.1",
                   ARTEMIS_RAUC_MKSQUASHFS_ARGS="-processors 2")
        result = subprocess.run(
            ["bash", str(self.builder), str(self.image), str(output)],
            env=env, capture_output=True, text=True, timeout=30,
        )
        if expected_error is not None:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(expected_error, result.stderr)
            self.assertFalse(output.exists())
        else:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertGreater(output.stat().st_size, 0)
            subprocess.run([
                self.real_rauc, f"--keyring={self.cert}", "info", str(output),
            ], check=True, capture_output=True)
        self.assertFalse(list(self.work.glob(".artemis-rauc-bundle.*")))

    def test_real_rauc_rootfs_metadata(self):
        self.build_bundle()

    def test_real_rauc_boot_and_rootfs_metadata(self):
        self.build_bundle(ab_boot=True)

    def test_unquoted_size_compatibility(self):
        self.build_bundle(mode="unquoted", ab_boot=True)

    def test_wrong_rootfs_size_is_rejected(self):
        self.build_bundle(mode="bad-size-rootfs.ext4", ab_boot=True,
                          expected_error="metadata mismatch for RAUC_IMAGE_SIZE_")

    def test_wrong_bootfs_size_is_rejected(self):
        self.build_bundle(mode="bad-size-bootfs.vfat", ab_boot=True,
                          expected_error="metadata mismatch for RAUC_IMAGE_SIZE_")

    def test_wrong_digest_is_rejected(self):
        self.build_bundle(mode="bad-digest", expected_error="metadata mismatch for RAUC_IMAGE_DIGEST_")

    def test_version_is_matched_literally(self):
        self.build_bundle(mode="bad-version", expected_error="metadata mismatch for RAUC_MF_VERSION")


if __name__ == "__main__":
    unittest.main(verbosity=2)
