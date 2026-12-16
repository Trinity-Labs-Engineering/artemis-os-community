#!/usr/bin/env python3
"""Exercise the real host-side labwc builder with an offline chroot fixture."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parents[2]
BUILDER = REPO_ROOT / "build/scripts/build_labwc_package.sh"
MARKER = "# Running-script edit fixture: " + "x" * 4096 + "\n"


class LabwcPackageTests(unittest.TestCase):
    def test_builder_finishes_after_its_source_is_shortened(self):
        with tempfile.TemporaryDirectory(prefix="artemis-labwc-build-test.") as directory:
            work = Path(directory)
            scripts = work / "scripts"
            scripts.mkdir()
            builder = scripts / BUILDER.name
            source = BUILDER.read_text()
            builder.write_text(source.replace("set -euo pipefail\n", "set -euo pipefail\n" + MARKER, 1))
            shutil.copy2(REPO_ROOT / "build/scripts/lib.sh", scripts / "lib.sh")
            root = work / "root"
            (root / "tmp").mkdir(parents=True)
            output = work / "output/labwc.deb"
            stubs = work / "bin"
            stubs.mkdir()
            sha256sum = shutil.which("sha256sum")
            self.assertIsNotNone(sha256sum)
            fixtures = {
                "id": '#!/bin/sh\nif [ "$1" = -u ]; then echo 0; else exec /usr/bin/id "$@"; fi\n',
                "curl": '''#!/bin/bash
set -eu
while [ "$#" -gt 0 ]; do
  if [ "$1" = --output ]; then printf 'archive fixture\\n' > "$2"; exit 0; fi
  shift
done
exit 1
''',
                "sha256sum": '''#!/bin/bash
set -eu
. "$ARTEMIS_REPO_ROOT/build/config/source-lock.env"
case "$1" in
  */labwc-*.tar.gz) printf '%s  %s\\n' "$ARTEMIS_LOCK_LABWC_SOURCE_SHA256" "$1" ;;
  */labwc_*.debian.tar.xz) printf '%s  %s\\n' "$ARTEMIS_LOCK_LABWC_DEBIAN_SHA256" "$1" ;;
  *) exec "$REAL_SHA256SUM" "$@" ;;
esac
''',
            }
            for name, content in fixtures.items():
                path = stubs / name
                path.write_text(content)
                path.chmod(0o755)
            chroot = work / "chroot.py"
            chroot.write_text('''#!/usr/bin/env python3
import os
from pathlib import Path
import subprocess
import sys

root = Path(sys.argv[1])
script = root / sys.argv[2].lstrip("/")
subprocess.run(["bash", "-n", str(script)], check=True)
assert sys.argv[9] == "8", sys.argv
builder = Path(os.environ["FIXTURE_BUILDER"])
source = builder.read_text()
assert "# Running-script edit fixture: " in source
shorter = "".join(line for line in source.splitlines(keepends=True)
                  if not line.startswith("# Running-script edit fixture: "))
# Preserve the inode to reproduce an editor rewriting a running shell script.
with builder.open("w") as stream:
    stream.write(shorter)
(root / "tmp/artemis-labwc-package.deb").write_bytes(b"package fixture\\n")
''')
            chroot.chmod(0o755)
            env = dict(os.environ, PATH=f"{stubs}:{os.environ['PATH']}",
                       ARTEMIS_REPO_ROOT=str(REPO_ROOT), ARTEMIS_CHROOT_EXEC=str(chroot),
                       ARTEMIS_LABWC_BUILD_JOBS="8", FIXTURE_BUILDER=str(builder),
                       REAL_SHA256SUM=sha256sum)
            result = subprocess.run(
                ["bash", str(builder), str(root), str(output)],
                env=env, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue(output.is_file(), result.stdout + result.stderr)
            self.assertEqual(output.read_bytes(), b"package fixture\n")
            subprocess.run(
                [sha256sum, "-c", str(output) + ".sha256"], cwd=output.parent, check=True,
                capture_output=True, text=True,
            )
            self.assertFalse((root / "tmp/artemis-build-labwc-package.sh").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
