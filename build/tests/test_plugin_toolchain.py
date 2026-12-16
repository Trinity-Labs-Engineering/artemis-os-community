#!/usr/bin/env python3
"""Exercise plugin.sh installation and compiler selection without installing packages."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parents[2]


class PluginToolchainTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="plugin-toolchain-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        # Spaces also exercise quoting in generated compiler wrappers.
        self.sysroot = self.root / "gcc target sysroot"
        (self.sysroot / "usr/include/c++/14").mkdir(parents=True)
        self.os_release = self.root / "os-release"
        self.os_release.write_text("ID=archarm\nID_LIKE=arch\n")
        script = (REPO_ROOT / "scripts/runners/plugin.sh").read_text().replace(
            "/etc/os-release", str(self.os_release)
        )
        self.script = self.root / "scripts/runners/plugin.sh"
        self.script.parent.mkdir(parents=True)
        self.script.write_text(script)
        self.env = dict(os.environ, PATH=f"{self.bin}:/usr/bin:/bin",
                        ARTEMIS_ARM64_SYSROOT=str(self.sysroot))
        self.executable(self.bin / "uname", "echo aarch64\n")
        self.executable(self.bin / "sudo", 'exec "$@"\n')
        self.executable(self.bin / "pacman", 'printf "%s\\n" "$@"\n')
        for tool in ("gcc", "g++"):
            self.compiler(self.bin / tool, 16)
            self.compiler(self.bin / f"aarch64-linux-gnu-{tool}", 16)
            self.executable(self.bin / f"aarch64-linux-gnu-{tool}-14", "exit 1\n")
            self.executable(self.bin / f"{tool}-14", "exit 1\n")
        # Stop after observing the build environment, before staging a binary.
        self.executable(self.root / "src/groovebox/plugins/recorder8/build.sh", '''
aarch64-linux-gnu-gcc -dumpfullversion
aarch64-linux-gnu-g++ -dumpfullversion
aarch64-linux-gnu-gcc-14 -dumpfullversion
aarch64-linux-gnu-g++-14 -dumpfullversion
gcc -dumpfullversion
g++ -dumpfullversion
exit 23
''')

    def executable(self, path, body):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/bash\nset -eu\n" + body)
        path.chmod(0o755)

    def compiler(self, path, major, machine="aarch64-linux-gnu"):
        self.executable(path, f'''case "$1" in
  -dumpfullversion) echo {major}.2.0 ;;
  -dumpmachine) echo {machine} ;;
  *) exit 1 ;;
esac
''')

    def synced_compilers(self):
        for tool in ("gcc", "g++"):
            self.compiler(self.sysroot / f"usr/bin/aarch64-linux-gnu-{tool}-14", 14)

    def run_plugin(self, argument):
        return subprocess.run(["bash", str(self.script), argument], env=self.env,
                              text=True, capture_output=True)

    def test_arch_arm_installs_native_gcc_and_uses_synced_gcc(self):
        self.synced_compilers()
        result = self.run_plugin("-i")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("\ngcc\n", result.stdout)
        self.assertNotIn("\naarch64-linux-gnu-gcc\n", result.stdout)
        self.assertIn("Using ARM64 GCC 14", result.stdout)

    def test_synced_gcc_is_selected_without_changing_host_compiler(self):
        self.synced_compilers()
        result = self.run_plugin("recorder")
        self.assertEqual(result.returncode, 23, result.stderr)
        self.assertTrue(result.stdout.endswith("14.2.0\n" * 4 + "16.2.0\n" * 2), result.stdout)
        wrappers = list((self.root / "build/work/plugin-toolchains").glob("*"))
        self.assertEqual(len(wrappers), 1)
        self.assertFalse((wrappers[0] / "gcc").exists())

    def test_x86_installs_cross_compiler_and_accepts_versioned_tools(self):
        self.executable(self.bin / "uname", "echo x86_64\n")
        for tool in ("gcc", "g++"):
            self.compiler(self.bin / f"aarch64-linux-gnu-{tool}-14", 14)
        result = self.run_plugin("-i")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("\naarch64-linux-gnu-gcc\n", result.stdout)
        result = self.run_plugin("recorder")
        self.assertEqual(result.returncode, 23, result.stderr)
        self.assertTrue(result.stdout.endswith("14.2.0\n" * 4 + "16.2.0\n" * 2), result.stdout)

    def test_x86_does_not_execute_synced_arm_compiler(self):
        self.executable(self.bin / "uname", "echo x86_64\n")
        self.synced_compilers()
        result = self.run_plugin("recorder")
        self.assertEqual(result.returncode, 1)
        self.assertIn("requires ARM64 GCC/G++ 14", result.stderr)

    def test_matching_native_compiler_needs_no_global_aliases(self):
        for tool in ("gcc", "g++"):
            self.compiler(self.bin / tool, 14, "aarch64-unknown-linux-gnu")
        result = self.run_plugin("recorder")
        self.assertEqual(result.returncode, 23, result.stderr)
        self.assertTrue(result.stdout.endswith("14.2.0\n" * 6), result.stdout)

    def test_rejects_mismatched_compiler_pair(self):
        self.compiler(self.bin / "aarch64-linux-gnu-gcc-14", 14)
        self.compiler(self.bin / "aarch64-linux-gnu-g++-14", 16)
        result = self.run_plugin("recorder")
        self.assertEqual(result.returncode, 1)
        self.assertIn("requires ARM64 GCC/G++ 14", result.stderr)

    def test_rejects_wrong_target_even_with_matching_version(self):
        for tool in ("gcc", "g++"):
            self.compiler(self.bin / f"aarch64-linux-gnu-{tool}-14", 14, "x86_64-linux-gnu")
        result = self.run_plugin("recorder")
        self.assertEqual(result.returncode, 1)
        self.assertIn("requires ARM64 GCC/G++ 14", result.stderr)

    def test_init_without_sysroot_prints_sync_instructions(self):
        self.env["ARTEMIS_ARM64_SYSROOT"] = str(self.root / "missing")
        result = self.run_plugin("-i")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("./main.sh plugin -s", result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
