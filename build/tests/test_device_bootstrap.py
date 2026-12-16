#!/usr/bin/env python3
"""Exercise device source footprint policy without network or system builds."""

from pathlib import Path
import json
import os
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
BOOTSTRAP = ROOT / "scripts/device_bootstrap.sh"
ASSETS = ROOT / "scripts/lib/device-assets.sh"
DEVICE_GIT = ROOT / "scripts/lib/device-git.sh"


class DeviceBootstrapTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="artemis-bootstrap-")
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)

    def artwork(self):
        repository = self.directory / "artwork checkout"
        repository.mkdir()
        self.git(repository, "init", "-q")
        self.git(repository, "config", "user.email", "fixture@example.invalid")
        self.git(repository, "config", "user.name", "Fixture")
        for name in (
            "README.md", "amp-assemblies/model/controls.json",
            "amp-assemblies/model/export.svg", "amp-assemblies/model/reference/photo.png",
            "amp-assemblies/model/reference/README.md", "Amp Reference/photo.jpg",
            "Amp Reference/README.md", "amp-detail/model/background.png",
        ):
            path = repository / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("fixture\n")
        self.git(repository, "add", ".")
        self.git(repository, "commit", "-qm", "Fixture")
        return repository

    def git(self, repository, *arguments):
        return subprocess.run(
            ["git", "-C", str(repository), *arguments],
            check=True, text=True, capture_output=True,
        ).stdout

    def configure(self, repository):
        return subprocess.run(
            ["bash", "-c", 'source "$1"; configure_device_assets "$2"',
             "fixture", str(ASSETS), str(repository)],
            check=True, text=True, capture_output=True,
        )

    def test_sparse_artwork_preserves_runtime_and_reference_instructions(self):
        repository = self.artwork()
        self.configure(repository)
        self.assertFalse((repository / "Amp Reference/photo.jpg").exists())
        self.assertFalse((repository / "amp-assemblies/model/reference/photo.png").exists())
        self.assertTrue((repository / "Amp Reference/README.md").is_file())
        self.assertTrue((repository / "amp-assemblies/model/reference/README.md").is_file())
        self.assertTrue((repository / "amp-detail/model/background.png").is_file())
        self.assertTrue((repository / "amp-assemblies/model/export.svg").is_file())
        self.assertEqual(self.git(repository, "status", "--porcelain"), "")
        self.configure(repository)
        self.git(repository, "sparse-checkout", "disable")
        self.assertTrue((repository / "Amp Reference/photo.jpg").is_file())

    def test_modified_and_untracked_artwork_is_not_hidden(self):
        repository = self.artwork()
        for name in ("Amp Reference/photo.jpg", "Amp Reference/new.png"):
            with self.subTest(name=name):
                path = repository / name
                path.write_text("user edit\n")
                result = self.configure(repository)
                self.assertIn("Keeping modified artwork", result.stderr)
                self.assertEqual(path.read_text(), "user edit\n")
                if name.endswith("new.png"):
                    path.unlink()
                else:
                    self.git(repository, "restore", "--", name)

    def fixture_bootstrap(self, *arguments, extra_environment=None):
        repository = self.directory / "source checkout"
        repository.mkdir(exist_ok=True)
        modules = ["houston", "artemis-fw", "groovebox", "guitarix", "juce",
                   "cpp-httplib"]
        (repository / ".gitmodules").write_text("".join(
            f'[submodule "src/{name}"]\n path = src/{name}\n url = fixture\n'
            for name in modules
        ))
        for name in modules:
            (repository / "src" / name).mkdir(parents=True, exist_ok=True)
        (repository / "src/groovebox/.gitmodules").write_text(
            '[submodule "third_party/surge-xt"]\n path = third_party/surge-xt\n'
            ' url = fixture\n[submodule "plugins/recorder8"]\n'
            ' path = plugins/recorder8\n url = fixture\n'
        )
        (repository / "src/groovebox/plugins/recorder8").mkdir(parents=True, exist_ok=True)
        firmware = repository / "src/artemis-fw/tools/init.sh"
        firmware.parent.mkdir(exist_ok=True)
        firmware.write_text('#!/bin/bash\nprintf runtime > "$FIXTURE_ROOT/runtime-marker"\n')
        binary = self.directory / "bin"
        binary.mkdir(exist_ok=True)
        wrapper = binary / "git"
        wrapper.write_text("""#!/usr/bin/env python3
import json, os, subprocess, sys
from pathlib import Path
a = sys.argv[1:]
with open(os.environ['GIT_FIXTURE_LOG'], 'a') as f:
    f.write(json.dumps(a) + '\\n')
cwd = None
while a and a[0] in ('-c', '-C'):
    if a[0] == '-C':
        cwd = a[1]
    a = a[2:]
if a == ['rev-parse', '--show-toplevel']:
    print(os.environ['FIXTURE_ROOT'])
elif a[:1] == ['config']:
    if '-f' in a or '--file' in a:
        sys.exit(subprocess.run([os.environ['REAL_GIT'], *a], cwd=cwd).returncode)
    if '--get' in a: print('https://github.com/Trinity-Labs-Engineering/fixture.git')
    if '--get-all' in a:
        print('+refs/heads/main:refs/remotes/origin/main')
elif a[:2] == ['remote', 'get-url']:
    print('git@github.com:Trinity-Labs-Engineering/fixture.git')
elif a[:1] == ['fetch']:
    pass
elif a[:2] == ['submodule', 'update'] and a[-1] == os.getenv('FAIL_MODULE'):
    sys.exit(7)
elif a[:1] != ['submodule']:
    sys.exit('Unexpected git command: ' + repr(a))
""")
        wrapper.chmod(0o755)
        log = self.directory / "git.jsonl"
        environment = {
            **os.environ, "REAL_GIT": shutil.which("git"),
            "FIXTURE_ROOT": str(repository), "GIT_FIXTURE_LOG": str(log),
            "PATH": str(binary) + os.pathsep + os.environ["PATH"],
        }
        environment.update(extra_environment or {})
        result = subprocess.run(
            ["bash", str(BOOTSTRAP), *arguments], cwd=repository,
            env=environment, text=True, capture_output=True,
        )
        calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        return repository, result, calls

    def test_conversion_rejects_an_unexpected_origin_before_network_access(self):
        repository = self.artwork()
        self.git(repository, "remote", "add", "origin", "https://example.invalid/other.git")
        result = subprocess.run(["bash", str(BOOTSTRAP), "--community", "--source-only"],
                                cwd=repository, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unexpected Prod to Dev repository for .", result.stderr)

    def test_conversion_checks_nested_urls_before_cloning(self):
        root = self.artwork()
        org = "https://github.com/Trinity-Labs-Engineering/"
        self.git(root, "remote", "add", "origin", org + "artemis-os-community.git")
        (root / ".gitmodules").write_text(
            '[submodule "runtime"]\n path = src/artemis-fw\n url = ' + org + 'artemis-fw.git\n')
        result = subprocess.run(["bash", str(BOOTSTRAP), "--community", "--source-only"],
                                cwd=root, text=True, capture_output=True,
                                env={**os.environ, "GIT_ALLOW_PROTOCOL": "file"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unexpected Prod to Dev repository for src/artemis-fw", result.stderr)
        self.assertNotIn("Cloning into", result.stderr)

    def test_conversion_source_policy_covers_community_projects_and_public_dependencies(self):
        paths = {
            ".": "artemis-os-community", "src/artemis-fw": "artemis-fw-runtime-community",
            "src/launchpad/appman": "appman-community", "src/launchpad/appman/nnn": "nnn",
            "src/houston/ui/src/assets/artemis-ui-assets": "artemis-ui-assets-community",
            "src/groovebox/plugins/recorder8": "recorder8-community",
        }
        for path, name in paths.items():
            for prefix in ("git@github.com:", "https://github.com/"):
                with self.subTest(path=path, prefix=prefix):
                    url = prefix + "Trinity-Labs-Engineering/" + name + ".git"
                    subprocess.run(["bash", "-ec", 'source "$1"; require_community_source "$2" "$3"',
                                    "fixture", str(DEVICE_GIT), path, url], check=True)

    def test_source_only_clones_are_shallow_filtered_and_exclude_build_dependencies(self):
        repository, result, calls = self.fixture_bootstrap("--source-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        updates = [call for call in calls if "update" in call]
        self.assertEqual([call[-1] for call in updates],
                         ["src/houston", "src/artemis-fw", "src/groovebox", "plugins/recorder8"])
        for call in updates:
            self.assertIn("--depth=1", call)
            self.assertIn("--filter=blob:none", call)
            self.assertIn("submodule.recurse=false", call)
            self.assertNotIn("--recursive", call)
        self.assertFalse((repository / "runtime-marker").exists())

    def test_default_initialises_firmware_runtime_without_building(self):
        repository, result, _calls = self.fixture_bootstrap()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((repository / "runtime-marker").read_text(), "runtime")

    def test_submodule_failure_stops_bootstrap(self):
        _repository, result, calls = self.fixture_bootstrap(
            "--source-only", extra_environment={"FAIL_MODULE": "src/houston"},
        )
        self.assertEqual(result.returncode, 7)
        self.assertEqual(len([call for call in calls if "update" in call]), 1)

    def test_invalid_jobs_fails_before_git(self):
        _repository, result, calls = self.fixture_bootstrap(
            "--source-only", extra_environment={"ARTEMIS_BOOTSTRAP_JOBS": "0"},
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(calls, [])

    def test_shallow_clone_can_discover_and_switch_to_dev(self):
        source = self.artwork()
        self.git(source, "branch", "-M", "main")
        self.git(source, "switch", "-qc", "dev")
        (source / "development.txt").write_text("development branch\n")
        self.git(source, "add", ".")
        self.git(source, "commit", "-qm", "Development")
        self.git(source, "config", "uploadpack.allowFilter", "true")
        clone = self.directory / "shallow clone"
        subprocess.run(["git", "clone", "-q", "--depth=1", "--filter=blob:none",
                        "--branch", "main", source.as_uri(), str(clone)], check=True)
        self.assertEqual(self.git(clone, "config", "--get-all", "remote.origin.fetch").strip(),
                         "+refs/heads/main:refs/remotes/origin/main")
        subprocess.run(["bash", "-c", 'source "$1"; configure_device_git "$2"',
                        "fixture", str(DEVICE_GIT), str(clone)], check=True,
                       capture_output=True, text=True)
        self.git(clone, "switch", "--track", "-c", "dev", "origin/dev")
        self.assertEqual((clone / "development.txt").read_text(), "development branch\n")
        self.assertEqual(self.git(clone, "rev-parse", "--abbrev-ref", "@{upstream}").strip(), "origin/dev")
        self.assertEqual(self.git(clone, "rev-parse", "--is-shallow-repository").strip(), "true")

    def test_default_https_only_rewrites_trinity(self):
        repository = self.artwork()
        for org in ("Trinity-Labs-Engineering", "owner"):
            url = f"git@github.com:{org}/artemis-ui-assets-community.git"
            self.git(repository, "remote", "add", "origin", url)
            subprocess.run(["bash", "-ec", 'unset ARTEMIS_GIT_TRANSPORT; source "$1"; configure_device_git "$2"',
                            "fixture", str(DEVICE_GIT), str(repository)], check=True)
            expected = url if org == "owner" else url.replace("git@github.com:", "https://github.com/")
            self.assertEqual(self.git(repository, "config", "--get", "remote.origin.url").strip(), expected)
            self.git(repository, "remote", "remove", "origin")

    def test_private_artwork_remote_uses_ssh_without_fetching_existing_history(self):
        repository = self.artwork()
        self.git(repository, "remote", "add", "origin",
                 "https://github.com/Trinity-Labs-Engineering/artemis-ui-assets-community.git")
        subprocess.run(["bash", "-c", 'export ARTEMIS_GIT_TRANSPORT=ssh; source "$1"; configure_device_git "$2"',
                        "fixture", str(DEVICE_GIT), str(repository)], check=True,
                       capture_output=True, text=True)
        self.assertEqual(self.git(repository, "remote", "get-url", "origin").strip(),
                         "git@github.com:Trinity-Labs-Engineering/artemis-ui-assets-community.git")
        self.assertEqual(self.git(repository, "rev-parse", "--is-shallow-repository").strip(), "false")


if __name__ == "__main__":
    unittest.main(verbosity=2)
