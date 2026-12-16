#!/usr/bin/env python3
"""Environment-aware test runner and Markdown certification reporter."""

from __future__ import annotations

import argparse
import ast
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
import importlib.util
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
from typing import Iterable, Sequence


REPO_ROOT = Path(__file__).resolve().parents[2]
CERTS_DIR = REPO_ROOT / "CERTS"
ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
STATUS_ICON = {
    "PASS": "✓",
    "FAIL": "✗",
    "BLOCKED": "!",
    "SKIP": "○",
    "NOT RUN": "–",
}


@dataclass(frozen=True)
class TestSpec:
    module: str
    test_id: str
    name: str
    description: str
    command: tuple[str, ...]
    cwd: Path
    environment: str = "any"
    required_commands: tuple[str, ...] = ()
    required_paths: tuple[Path, ...] = ()
    required_python_modules: tuple[str, ...] = ()
    preflight: str = ""
    timeout: int = 1200


@dataclass
class HostEnvironment:
    kind: str
    evidence: list[str]
    mixer_available: bool
    mixer_reason: str


@dataclass
class TestResult:
    spec: TestSpec
    status: str
    reason: str = ""
    returncode: int | None = None
    duration: float = 0.0
    output: str = ""
    cases: list["TestCaseResult"] = field(default_factory=list)


@dataclass(frozen=True)
class TestCaseResult:
    name: str
    status: str
    duration: float | None = None
    detail: str = ""
    synthetic: bool = False


def shell(command: str) -> tuple[str, ...]:
    return ("bash", "-lc", command)


def module_paths() -> OrderedDict[str, Path]:
    modules: OrderedDict[str, Path] = OrderedDict()
    modules["artemis-os"] = REPO_ROOT
    gitmodules = REPO_ROOT / ".gitmodules"
    if gitmodules.is_file():
        result = subprocess.run(
            ["git", "config", "-f", str(gitmodules), "--get-regexp", r"^submodule\..*\.path$"],
            cwd=REPO_ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        for line in result.stdout.splitlines():
            parts = line.split(None, 1)
            if len(parts) != 2:
                continue
            path = Path(parts[1])
            modules[path.name] = REPO_ROOT / path
    return modules


def build_catalog(modules: OrderedDict[str, Path]) -> list[TestSpec]:
    tests: list[TestSpec] = []
    test_build_root = REPO_ROOT / "build/work/test-runner"

    for path in sorted((REPO_ROOT / "build/tests").glob("test_*")):
        if not path.is_file() or path.suffix not in {".sh", ".py"}:
            continue
        command = ("bash", str(path)) if path.suffix == ".sh" else (sys.executable, str(path))
        requirements = ("bash",) if path.suffix == ".sh" else ("python3",)
        extra = {
            "test_auto_verity_bundle.sh": ("rauc", "openssl"),
            "test_build_rauc_bundle.py": ("bash", "rauc", "openssl", "mksquashfs"),
            "test_tone3000_asset_flow.py": ("node",),
        }.get(path.name, ())
        tests.append(
            TestSpec(
                "artemis-os",
                f"build:{path.stem.removeprefix('test_')}",
                path.stem.removeprefix("test_").replace("_", " ").title(),
                f"Repository build/integration contract in {path.relative_to(REPO_ROOT)}.",
                command,
                REPO_ROOT,
                "build",
                requirements + extra,
                (path,),
                timeout=1800,
            )
        )

    preset_root = REPO_ROOT / "scripts/preset_switching_test"
    tests.extend(
        [
            TestSpec(
                "artemis-os",
                "scripts:preset-switching-unit",
                "Preset Switching Unit Tests",
                "Offline validation of measurement, trigger, relay-signature, and population logic.",
                (sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"),
                preset_root,
                "any",
                ("python3",),
                (preset_root / "tests",),
                timeout=1200,
            ),
            TestSpec(
                "artemis-os",
                "qc:preset-switching-song",
                "Preset Switching Release Qualification",
                "External-mixer end-to-end test with 100 samples for every directed preset pair.",
                ("bash", str(REPO_ROOT / "scripts/qc_testing/run_preset_switching_song.sh"), "--repeats", "100"),
                REPO_ROOT,
                "external-mixer",
                ("bash", "jack_lsp", "python3"),
                (REPO_ROOT / "scripts/qc_testing/run_preset_switching_song.sh",),
                ("numpy", "sounddevice", "mido"),
                timeout=7200,
            ),
            TestSpec(
                "artemis-os",
                "qc:relay-coverage",
                "647-State Physical Relay Coverage",
                "External-mixer coverage of every physical relay topology.",
                ("bash", str(REPO_ROOT / "scripts/qc_testing/run_preset_switching_relay_coverage.sh")),
                REPO_ROOT,
                "external-mixer",
                ("bash", "jack_lsp", "python3"),
                (
                    REPO_ROOT / "scripts/qc_testing/run_preset_switching_relay_coverage.sh",
                    preset_root / "relay_control.json",
                ),
                ("numpy", "mido"),
                timeout=1800,
            ),
            TestSpec(
                "artemis-os",
                "qc:helix-lt-baseline",
                "Helix LT Switching Baseline",
                "External-mixer latency baseline for the explicitly connected Helix LT.",
                ("bash", str(preset_root / "test_hx.sh")),
                preset_root,
                "helix-lt",
                ("bash", "jack_lsp", "python3"),
                (preset_root / "test_hx.sh", preset_root / "helix_lt_manifest.json"),
                ("numpy", "sounddevice", "mido"),
                timeout=1800,
            ),
        ]
    )

    houston = modules.get("houston", REPO_ROOT / "src/houston")
    yin_build = shlex.quote(str(test_build_root / "houston-yin-tuner"))
    tests.extend(
        [
            TestSpec(
                "houston", "python", "Python Unit and Integration Tests",
                "Houston backend, object-model, RPC, audio-control, and performance contracts.",
                (sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"), houston,
                "any", ("python3",), (houston / "tests",), timeout=1800,
            ),
            TestSpec(
                "houston", "ui-unit", "UI Unit Tests",
                "Vitest component and UI contract suite.",
                ("npm", "test", "--", "--reporter=verbose"), houston / "ui", "build", ("npm",),
                (houston / "ui/node_modules", houston / "ui/package.json"), timeout=1800,
            ),
            TestSpec(
                "houston", "ui-browser", "UI Browser Tests",
                "Playwright editor and pointer interaction suite.",
                ("npm", "run", "test:browser", "--", "--reporter=list"), houston / "ui", "build", ("npm",),
                (houston / "ui/node_modules", houston / "ui/package.json"),
                preflight="playwright-chromium", timeout=1800,
            ),
            TestSpec(
                "houston", "yin-tuner", "YIN Tuner Native Tests",
                "Build and execute the native YIN tracker C++ tests.",
                shell(
                    f"cmake -S . -B {yin_build} -G Ninja -DCMAKE_BUILD_TYPE=Release "
                    "-DJUCE_DIR='../../../juce' -DHTTPLIB_DIR='../../../cpp-httplib' && "
                    f"cmake --build {yin_build} --target YinTrackerTests --parallel 2 && "
                    f"ctest --test-dir {yin_build} --output-on-failure -R YinTrackerTests"
                ),
                houston / "plugins/yin-tuner", "build", ("cmake", "ninja", "ctest"),
                (houston / "plugins/yin-tuner/CMakeLists.txt",), timeout=1800,
            ),
            TestSpec(
                "houston", "qc-xruns", "Release-Gate XRUN Soak",
                "Live-device audio performance and XRUN release gates (30-minute default soak).",
                ("bash", str(REPO_ROOT / "scripts/qc_testing/run_xruns.sh")), REPO_ROOT,
                "device", ("bash", "python3", "jack_lsp"),
                (REPO_ROOT / "scripts/qc_testing/run_xruns.sh",), timeout=2400,
            ),
        ]
    )

    launchpad = modules.get("launchpad", REPO_ROOT / "src/launchpad")
    tests.extend(
        [
            TestSpec(
                "launchpad", "python", "Python Unit and Integration Tests",
                "Launchpad backend, system, update, routing, catalog, and file API tests.",
                (sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"), launchpad,
                "any", ("python3",), (launchpad / "tests",), timeout=1200,
            ),
            TestSpec(
                "launchpad", "ui", "UI Readiness Tests",
                "Node test-runner coverage for the Launchpad UI readiness contract.",
                ("npm", "test"), launchpad / "ui", "build", ("npm",),
                (launchpad / "ui/node_modules", launchpad / "ui/package.json"), timeout=600,
            ),
        ]
    )

    groovebox = modules.get("groovebox", REPO_ROOT / "src/groovebox")
    for test_id, title, source, cmake_args, ctest_name in (
        ("jack", "JACK Bridge Native Tests", "native/groovebox_jack", "-DCMAKE_BUILD_TYPE=Release", "groovebox_jack_core"),
        ("recorder8", "Recorder8 Engine Tests", "plugins/recorder8", "-DRECORDER8_BUILD_PLUGIN=OFF", "recorder8_core"),
        ("sequencer8", "Sequencer8 Engine Tests", "plugins/sequencer8", "-DSEQUENCER8_BUILD_PLUGIN=OFF", "sequencer8_core"),
    ):
        source_path = groovebox / source
        groovebox_build = shlex.quote(str(test_build_root / f"groovebox-{test_id}"))
        tests.append(
            TestSpec(
                "groovebox", test_id, title, f"Configure, compile, and run {ctest_name}.",
                shell(
                    f"cmake -S . -B {groovebox_build} -G Ninja {cmake_args} && "
                    f"cmake --build {groovebox_build} --parallel 2 && "
                    f"ctest --test-dir {groovebox_build} --output-on-failure -R {ctest_name}"
                ),
                source_path, "build", ("cmake", "ninja", "ctest"),
                (source_path / "CMakeLists.txt",), timeout=1800,
            )
        )
    tests.extend(
        [
            TestSpec(
                "groovebox", "python", "Python Workflow Tests",
                "Groovebox backend, launch, audio-stack, and workflow suite.",
                (sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"), groovebox,
                "any", ("python3",), (groovebox / "tests",), timeout=1200,
            ),
            TestSpec(
                "groovebox", "ui", "UI Component Tests",
                "Vitest Groovebox component suite.",
                ("npm", "test", "--", "--reporter=verbose"), groovebox / "ui", "build", ("npm",),
                (groovebox / "ui/node_modules", groovebox / "ui/package.json"), timeout=1200,
            ),
        ]
    )

    guitarix = modules.get("guitarix", REPO_ROOT / "src/guitarix")
    nam = guitarix / "trunk/src/NAM/NeuralAmpModelerCore"
    nam_build_path = test_build_root / "guitarix-nam"
    nam_build = shlex.quote(str(nam_build_path))
    tests.extend(
        [
            TestSpec(
                "guitarix", "artemis-regressions", "Artemis Guitarix Regression Tests",
                "Compile probes and contracts for Artemis scene switching, RT behavior, DSP, and JSON.",
                (sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"),
                guitarix / "trunk", "build", ("python3",), (guitarix / "trunk/tests",), timeout=1800,
            ),
            TestSpec(
                "guitarix", "nam-core", "Neural Amp Modeler Core Tests",
                "Build and execute the pinned NAM core test binary.",
                shell(
                    f"cmake -S . -B {nam_build} -G Ninja -DCMAKE_BUILD_TYPE=Release && "
                    f"cmake --build {nam_build} --target run_tests --parallel 2 && "
                    f"{shlex.quote(str(nam_build_path / 'tools/run_tests'))}"
                ),
                nam, "build", ("cmake", "ninja"), (nam / "CMakeLists.txt",), timeout=3600,
            ),
        ]
    )

    cpp_httplib = modules.get("cpp-httplib", REPO_ROOT / "src/cpp-httplib")
    tests.append(
        TestSpec(
            "cpp-httplib", "upstream", "Upstream C++ Test Suite",
            "Build the split/header variants and execute cpp-httplib's canonical test target.",
            ("make", "-j2", "all"), cpp_httplib / "test", "build", ("make", "clang++"),
            (cpp_httplib / "test/Makefile",), timeout=3600,
        )
    )

    juce = modules.get("juce", REPO_ROOT / "src/juce")
    juce_build_path = test_build_root / "juce"
    juce_build = shlex.quote(str(juce_build_path))
    tests.append(
        TestSpec(
            "juce", "unit-test-runner", "JUCE Unit Test Runner",
            "Build and execute the pinned JUCE framework unit-test application.",
            shell(
                f"cmake -S . -B {juce_build} -G Ninja -DCMAKE_BUILD_TYPE=Release -DJUCE_BUILD_EXTRAS=ON && "
                f"cmake --build {juce_build} --target UnitTestRunner --parallel 2 && "
                f"{shlex.quote(str(juce_build_path / 'extras/UnitTestRunner/UnitTestRunner_artefacts/Release/UnitTestRunner'))}"
            ),
            juce, "build", ("cmake", "ninja"), (juce / "CMakeLists.txt",), timeout=3600,
        )
    )

    waveforms = modules.get("waveforms", REPO_ROOT / "src/waveforms")
    spectrum_build = shlex.quote(str(test_build_root / "waveforms-spectrum"))
    compressor_build = shlex.quote(str(test_build_root / "waveforms-compressor"))
    tests.extend(
        [
            TestSpec(
                "waveforms", "spectrum", "Spectrum Engine Native Tests",
                "Build the spectrum analyzer and execute its C++ engine test.",
                shell(f"SPECTRUM_BUILD_DIR={spectrum_build} bash ./spectrum/build-native.sh"), waveforms, "build",
                ("bash", "cmake", "ninja", "ctest"), (waveforms / "spectrum/build-native.sh",), timeout=3600,
            ),
            TestSpec(
                "waveforms", "compressor", "Compressor Meter Native Tests",
                "Build the compressor meter and execute its C++ engine test.",
                shell(f"COMPRESSOR_BUILD_DIR={compressor_build} bash ./compressor/build-native.sh"), waveforms, "build",
                ("bash", "cmake", "ninja", "ctest"), (waveforms / "compressor/build-native.sh",), timeout=3600,
            ),
        ]
    )
    firmware_tests = modules.get("artemis-fw", REPO_ROOT / "src/artemis-fw") / "stm32cube/artemis-fw/tools/tests"
    tests.append(TestSpec(
        "artemis-fw", "host-tools", "ACP and Rev-E Host Regression Tests",
        "Offline protocol, flash-tool, mute-guard, native firmware, and virtual-routing regressions.",
        (sys.executable, "-m", "pytest", str(firmware_tests), "-vv", "-m", "not hardware"),
        firmware_tests.parent, "build", ("python3", "cc"), (firmware_tests,), ("pytest",), timeout=1200,
    ))
    return tests


def command_output(
    command: Sequence[str], *, timeout: float = 5.0, cwd: Path | None = None,
) -> tuple[int, str]:
    try:
        result = subprocess.run(
            command, cwd=cwd, text=True, capture_output=True, timeout=timeout, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, str(exc)
    return result.returncode, (result.stdout + result.stderr).strip()


def detect_mixer() -> tuple[bool, str]:
    override = os.environ.get("ARTEMIS_EXTERNAL_MIXER", "").strip().lower()
    if override in {"1", "yes", "true"}:
        return True, "forced by ARTEMIS_EXTERNAL_MIXER"
    if override in {"0", "no", "false"}:
        return False, "disabled by ARTEMIS_EXTERNAL_MIXER"
    if shutil.which("jack_lsp") is None:
        return False, "jack_lsp is unavailable"
    rc, ports = command_output(("jack_lsp",), timeout=5)
    if rc != 0:
        return False, "JACK is not running"
    expected = [
        "system:capture_2", "system:capture_3", "system:capture_4",
        "system:capture_5", "system:capture_6", "system:capture_7",
        "system:capture_8", "system:playback_1", "system:playback_6",
    ]
    missing = [port for port in expected if port not in ports]
    if missing:
        return False, "external mixer JACK graph not detected"
    return True, "JACK exposes the required external-mixer capture/playback graph"


def detect_environment() -> HostEnvironment:
    override = os.environ.get("ARTEMIS_TEST_ENV", "").strip().lower()
    if override and override not in {"build", "device"}:
        raise ValueError("ARTEMIS_TEST_ENV must be 'build' or 'device'")
    evidence: list[str] = []
    device_markers = [
        Path("/etc/artemis/audio.env"),
        Path("/etc/artemis/build-commits.json"),
        Path("/etc/artemis-rootfs-version"),
    ]
    if override:
        kind = override
        evidence.append(f"forced by ARTEMIS_TEST_ENV={override}")
    elif any(path.exists() for path in device_markers):
        kind = "device"
        evidence.extend(str(path) for path in device_markers if path.exists())
    else:
        kind = "build"
        evidence.append("repository checkout without Artemis device markers")
    mixer_available, mixer_reason = detect_mixer()
    return HostEnvironment(kind, evidence, mixer_available, mixer_reason)


def eligibility(spec: TestSpec, host: HostEnvironment) -> tuple[str, str]:
    if spec.environment == "build" and host.kind != "build":
        return "SKIP", "build-host-only suite"
    if spec.environment == "device" and host.kind != "device":
        return "SKIP", "bundle-recipient-device-only suite"
    if spec.environment == "external-mixer" and not host.mixer_available:
        return "SKIP", host.mixer_reason
    if spec.environment == "helix-lt":
        helix_enabled = os.environ.get("ARTEMIS_HELIX_LT", "").strip().lower() in {"1", "yes", "true"}
        if not helix_enabled:
            return "SKIP", "requires an explicitly connected Helix LT (set ARTEMIS_HELIX_LT=1)"
        if not host.mixer_available:
            return "SKIP", host.mixer_reason
    if spec.environment == "x11-gui":
        if host.kind != "build" or platform.system() != "Linux":
            return "SKIP", "Linux build-host-only X11 regression"
        missing_commands = [command for command in spec.required_commands if shutil.which(command) is None]
        missing_paths = [relative(path) for path in spec.required_paths if not path.exists()]
        if missing_commands or missing_paths:
            reasons: list[str] = []
            if missing_commands:
                reasons.append("tools unavailable: " + ", ".join(missing_commands))
            if missing_paths:
                reasons.append("prebuilt standalone unavailable: " + ", ".join(missing_paths))
            return "SKIP", "; ".join(reasons)
    if not spec.cwd.is_dir():
        return "BLOCKED", f"working directory is missing: {relative(spec.cwd)}"
    missing_paths = [relative(path) for path in spec.required_paths if not path.exists()]
    if missing_paths:
        return "BLOCKED", "required path missing: " + ", ".join(missing_paths)
    missing_commands = [command for command in spec.required_commands if shutil.which(command) is None]
    if missing_commands:
        return "BLOCKED", "required command missing: " + ", ".join(missing_commands)
    missing_modules = [name for name in spec.required_python_modules if importlib.util.find_spec(name) is None]
    if missing_modules:
        return "BLOCKED", "required Python module missing: " + ", ".join(missing_modules)
    if spec.preflight == "playwright-chromium":
        rc, _ = command_output(
            (
                "node", "-e",
                "const fs=require('fs');const {chromium}=require('@playwright/test');"
                "process.exit(fs.existsSync(chromium.executablePath())?0:1)",
            ),
            cwd=spec.cwd,
        )
        if rc != 0:
            return "BLOCKED", "Playwright Chromium is not installed; run `npx playwright install chromium` in the UI directory"
    return "READY", "eligible on this host"


def relative(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def display_command(spec: TestSpec) -> str:
    return shlex.join(spec.command)


def clean_output(output: str) -> str:
    return ANSI_RE.sub("", output).replace("\x00", "")


def _duration(value: str | None, unit: str | None) -> float | None:
    if value is None:
        return None
    seconds = float(value)
    return seconds / 1000.0 if unit == "ms" else seconds


def _dedupe_cases(cases: Iterable[TestCaseResult]) -> list[TestCaseResult]:
    seen: set[tuple[str, str]] = set()
    unique: list[TestCaseResult] = []
    for case in cases:
        identity = (case.name, case.status)
        if identity in seen:
            continue
        seen.add(identity)
        unique.append(case)
    return unique


def parse_test_cases(output: str) -> list[TestCaseResult]:
    """Extract individual results from the protocols used by registered suites."""
    cases: list[TestCaseResult] = []
    pending_unittest: str | None = None
    pending_juce: list[str] = []
    unittest_status = {
        "ok": "PASS",
        "FAIL": "FAIL",
        "ERROR": "FAIL",
        "expected failure": "SKIP",
        "unexpected success": "FAIL",
    }
    for raw_line in output.splitlines():
        line = raw_line.rstrip()

        match = re.match(r"^(\S+::\S+)\s+(PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)(?:\s|$)", line)
        if match:
            outcome = match.group(2)
            state = "PASS" if outcome == "PASSED" else "SKIP" if outcome in {"SKIPPED", "XFAIL"} else "FAIL"
            cases.append(TestCaseResult(match.group(1), state))
            continue

        # Python unittest's verbose output is normally one line, but a method
        # docstring can put the final "... ok" on the following line.
        match = re.match(
            r"^test\S* \(([^)]+)\) \.\.\. (ok|FAIL|ERROR|expected failure|unexpected success|skipped(?: .*)?)$",
            line,
        )
        if match:
            outcome = match.group(2)
            status = "SKIP" if outcome.startswith("skipped") else unittest_status[outcome]
            detail = outcome[7:].strip() if outcome.startswith("skipped") else ""
            cases.append(TestCaseResult(match.group(1), status, detail=detail))
            pending_unittest = None
            continue
        match = re.match(r"^test\S* \(([^)]+)\)$", line)
        if match:
            pending_unittest = match.group(1)
            continue
        match = re.match(r"^test\S* \(([^)]+)\) \.\.\. .+$", line)
        if match:
            pending_unittest = match.group(1)
            continue
        if pending_unittest:
            match = re.search(
                r"\.\.\. (ok|FAIL|ERROR|expected failure|unexpected success|skipped(?: .*)?)$", line
            )
            if match:
                outcome = match.group(1)
                status = "SKIP" if outcome.startswith("skipped") else unittest_status[outcome]
                detail = outcome[7:].strip() if outcome.startswith("skipped") else ""
                cases.append(TestCaseResult(pending_unittest, status, detail=detail))
                pending_unittest = None
                continue
            outcome = line.strip()
            if outcome in unittest_status or outcome.startswith("skipped"):
                status = "SKIP" if outcome.startswith("skipped") else unittest_status[outcome]
                detail = outcome[7:].strip() if outcome.startswith("skipped") else ""
                cases.append(TestCaseResult(pending_unittest, status, detail=detail))
                pending_unittest = None
                continue

        # Vitest verbose reporter. The following arrow line is its concise
        # failure reason, so retain it beside the failed assertion.
        match = re.match(r"^\s*([✓×↓])\s+(?!\d+\s+\[)(.+?)(?:\s+(\d+(?:\.\d+)?)(ms|s))?\s*$", line)
        if match:
            status = {"✓": "PASS", "×": "FAIL", "↓": "SKIP"}[match.group(1)]
            cases.append(TestCaseResult(match.group(2), status, _duration(match.group(3), match.group(4))))
            continue
        match = re.match(r"^\s*→\s+(.+)$", line)
        if match and cases and cases[-1].status == "FAIL":
            previous = cases[-1]
            cases[-1] = TestCaseResult(
                previous.name, previous.status, previous.duration, match.group(1), previous.synthetic
            )
            continue

        # Node's TAP/spec reporter (Launchpad UI).
        match = re.match(r"^\s*([✔✖])\s+(.+?)(?:\s+\((\d+(?:\.\d+)?)(ms|s)\))?\s*$", line)
        if match:
            cases.append(
                TestCaseResult(
                    match.group(2), "PASS" if match.group(1) == "✔" else "FAIL",
                    _duration(match.group(3), match.group(4)),
                )
            )
            continue

        # Playwright's list reporter.
        match = re.match(
            r"^\s*([✓✘×-])\s+\d+\s+(.+?)(?:\s+\((\d+(?:\.\d+)?)(ms|s)\))?\s*$", line
        )
        if match:
            status = "PASS" if match.group(1) == "✓" else ("SKIP" if match.group(1) == "-" else "FAIL")
            cases.append(TestCaseResult(match.group(2), status, _duration(match.group(3), match.group(4))))
            continue

        # GoogleTest, used by cpp-httplib.
        match = re.match(
            r"^\s*(?:\d+:\s*)?\[\s*(OK|FAILED|SKIPPED)\s*\]\s+([^ ]+\.[^ ]+)(?:\s+\((\d+) ms\))?",
            line,
        )
        if match:
            status = {"OK": "PASS", "FAILED": "FAIL", "SKIPPED": "SKIP"}[match.group(1)]
            cases.append(TestCaseResult(match.group(2), status, _duration(match.group(3), "ms")))
            continue

        # JUCE prints a start/completion pair for every assertion group.
        match = re.match(r"^Starting tests in: (.+)\.\.\.$", line)
        if match:
            pending_juce.append(match.group(1))
            continue
        match = re.match(r"^Completed tests in (.+)$", line)
        if match:
            name = match.group(1)
            cases.append(TestCaseResult(name, "PASS"))
            if name in pending_juce:
                pending_juce.remove(name)
            continue

        # A few repository shell contracts already expose explicit test names.
        match = re.match(r"^(test[_A-Za-z0-9:.-]+):\s+(PASS|FAIL|SKIP)$", line)
        if match:
            cases.append(TestCaseResult(match.group(1), match.group(2)))

    for name in pending_juce:
        cases.append(TestCaseResult(name, "FAIL", detail="started but did not complete"))
    return _dedupe_cases(cases)


def _python_case_names(paths: Iterable[Path], root: Path) -> list[str]:
    names: list[str] = []
    for path in sorted(paths):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (OSError, SyntaxError, UnicodeError):
            continue

        class Visitor(ast.NodeVisitor):
            def __init__(self) -> None:
                self.parents: list[str] = []

            def visit_ClassDef(self, node: ast.ClassDef) -> None:  # noqa: N802
                self.parents.append(node.name)
                self.generic_visit(node)
                self.parents.pop()

            def visit_FunctionDef(self, node: ast.FunctionDef) -> None:  # noqa: N802
                if node.name.startswith("test_"):
                    stem = path.relative_to(root).with_suffix("").as_posix().replace("/", ".")
                    names.append(".".join([stem, *self.parents, node.name]))

            visit_AsyncFunctionDef = visit_FunctionDef

        Visitor().visit(tree)
    return names


def _javascript_case_names(root: Path, browser_only: bool = False) -> list[str]:
    names: list[str] = []
    candidates: set[Path] = set()
    for pattern in ("**/*.test.js", "**/*.test.mjs", "**/*.test.ts", "**/*.test.tsx",
                    "**/*.spec.js", "**/*.spec.mjs", "**/*.spec.ts", "**/*.spec.tsx"):
        candidates.update(root.glob(pattern))
    for path in sorted(candidates):
        if "node_modules" in path.parts:
            continue
        is_browser = "browser" in path.parts or ".spec." in path.name
        if browser_only != is_browser:
            continue
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        relative_path = path.relative_to(root).as_posix()
        for match in re.finditer(r"\b(?:it|test)\s*\(\s*(['\"])(.*?)\1", source, re.DOTALL):
            names.append(f"{relative_path} > {' '.join(match.group(2).split())}")
    return names


def _shell_case_names(path: Path, root: Path) -> list[str]:
    """Name explicit assertions in a shell contract without executing it."""
    try:
        physical_lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return []
    logical_lines: list[tuple[int, str]] = []
    pending = ""
    pending_line = 0
    heredoc_end: str | None = None
    for number, raw_line in enumerate(physical_lines, start=1):
        stripped = raw_line.strip()
        if heredoc_end is not None:
            if stripped == heredoc_end:
                heredoc_end = None
            continue
        heredoc = re.search(r"<<-?\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?", raw_line)
        if heredoc:
            heredoc_end = heredoc.group(1)
        if not pending:
            pending_line = number
        pending += (" " if pending else "") + stripped.rstrip("\\").rstrip()
        if stripped.endswith("\\"):
            continue
        logical_lines.append((pending_line, pending))
        pending = ""
    if pending:
        logical_lines.append((pending_line, pending))

    names: list[str] = []
    prefix = path.relative_to(root).as_posix()
    assertion = re.compile(
        r"^(?:grep\b|test\b|\[\[?\s|bash\s+-n\b|cmp\b|diff\b|"
        r"(?:assert|expect|check)_[A-Za-z0-9_]+\b)"
    )
    if_depth = 0
    for index, (number, logical) in enumerate(logical_lines):
        value = logical.strip()
        if not value or value.startswith("#"):
            continue
        if re.match(r"^(?:fi|else\b)", value):
            if value.startswith("fi"):
                if_depth = max(0, if_depth - 1)
            continue
        if value.startswith(("if ", "elif ")):
            candidate = value.split(" ", 1)[1].split("; then", 1)[0].strip()
            nested = 0
            failure_guard = False
            for _, following in logical_lines[index + 1:]:
                following = following.strip()
                if following.startswith("if "):
                    nested += 1
                elif following.startswith("fi"):
                    if nested == 0:
                        break
                    nested -= 1
                elif nested == 0 and re.search(r"(?:exit|return)\s+1\b|\bFAIL=1\b", following):
                    failure_guard = True
            if failure_guard and candidate != "(( FAIL ))":
                display = " ".join(candidate.split())
                if len(display) > 130:
                    display = display[:127] + "..."
                names.append(f"{prefix}:L{number} expected guard ({display})")
            if value.startswith("if ") and "; fi" not in value:
                if_depth += 1
            continue
        if if_depth or not assertion.match(value) or "&& kill " in value:
            continue
        candidate = value
        display = " ".join(candidate.split())
        if len(display) > 130:
            display = display[:127] + "..."
        names.append(f"{prefix}:L{number} {display}")
    return _dedupe_names(names)


def _cpp_case_names(spec: TestSpec) -> list[str]:
    if spec.module == "juce":
        return []  # JUCE registers cases dynamically and reports each one at runtime.
    if spec.test_id == "nam-core":
        runner = spec.cwd / "tools/run_tests.cpp"
        try:
            source = runner.read_text(encoding="utf-8")
        except OSError:
            return []
        body = source[source.find("int main"):] if "int main" in source else source
        return _dedupe_names(
            match.group(1) for match in re.finditer(r"^\s*((?:test[_A-Za-z0-9]+::)+test[_A-Za-z0-9]+)\s*\(", body, re.MULTILINE)
        )

    candidates: list[Path] = []
    folders = [spec.cwd / "tests", spec.cwd / "test"]
    if spec.test_id in {"spectrum", "compressor"}:
        folders.append(spec.cwd / spec.test_id / "tests")
    if spec.cwd.name in {"test", "tests"}:
        folders.append(spec.cwd)
    for folder in folders:
        if folder.is_dir():
            candidates.extend(
                path for path in folder.rglob("*")
                if path.suffix in {".cc", ".cpp", ".cxx"} and not {"gtest", "third_party"}.intersection(path.parts)
            )
    names: list[str] = []
    for path in sorted(set(candidates)):
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        relative_path = path.relative_to(spec.cwd).as_posix()
        for match in re.finditer(r"\bTEST(?:_F|_P)?\s*\(\s*([^,]+),\s*([^)]+)\)", source):
            names.append(f"{match.group(1).strip()}.{match.group(2).strip()}")
        for match in re.finditer(r"\bTEST_CASE\s*\(\s*(['\"])(.*?)\1", source, re.DOTALL):
            names.append(f"{relative_path} > {' '.join(match.group(2).split())}")

        # Small native suites in this repository use named functions called
        # directly from main rather than a framework.
        main_start = source.find("int main")
        if main_start >= 0:
            before_main = source[:main_start]
            definitions = set(re.findall(r"^void\s+([A-Za-z_]\w*)\s*\([^;]*\)\s*\{", before_main, re.MULTILINE))
            body = source[main_start:]
            for match in re.finditer(r"\b([A-Za-z_]\w*)\s*\(", body):
                if match.group(1) in definitions:
                    names.append(f"{relative_path}::{match.group(1)}")
            for match in re.finditer(r"\bdetects\s*\(\s*([0-9.]+)\s*\)", body):
                names.append(f"{relative_path}::detects({match.group(1)} Hz)")
            for match in re.finditer(r"\bif\s*\((.*?)\)\s*return\s+([1-9][0-9]*)\s*;", body, re.DOTALL):
                condition = " ".join(match.group(1).split())
                if len(condition) > 90:
                    condition = condition[:87] + "..."
                names.append(f"{relative_path}::return-{match.group(2)} check ({condition})")
            # Some native tests group several related conditions into one
            # braced failure block rather than a named test function.
            for match in re.finditer(r"\bif\s*\((.*?)\)\s*\{.*?return\s+([1-9][0-9]*)\s*;.*?\}", body, re.DOTALL):
                condition = " ".join(match.group(1).split())
                if len(condition) > 90:
                    condition = condition[:87] + "..."
                names.append(f"{relative_path}::return-{match.group(2)} check ({condition})")
    return _dedupe_names(names)


def _dedupe_names(names: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(name for name in names if name))


def discover_case_names(spec: TestSpec) -> list[str]:
    """Discover names without importing/running the tests (used for -L and blocked suites)."""
    command = list(spec.command)
    if "unittest" in command:
        start = command[command.index("-s") + 1] if "-s" in command else "."
        root = spec.cwd / start
        return _python_case_names(root.rglob("test*.py") if root.is_dir() else (), spec.cwd)
    python_files = [Path(arg) for arg in command if arg.endswith(".py")]
    if python_files:
        paths = [path if path.is_absolute() else spec.cwd / path for path in python_files]
        return _python_case_names(paths, spec.cwd)
    shell_files = [Path(arg) for arg in command if arg.endswith(".sh")]
    if shell_files:
        path = shell_files[-1]
        path = path if path.is_absolute() else spec.cwd / path
        root = REPO_ROOT if path.is_relative_to(REPO_ROOT) else spec.cwd
        return _shell_case_names(path, root)
    if command and command[0] == "npm":
        return _javascript_case_names(spec.cwd, browser_only=spec.test_id == "ui-browser")
    return _cpp_case_names(spec)


def materialize_cases(spec: TestSpec, status: str, output: str = "") -> list[TestCaseResult]:
    discovered = discover_case_names(spec)
    is_shell_contract = any(argument.endswith(".sh") for argument in spec.command)
    if is_shell_contract and discovered:
        if status != "FAIL":
            return [TestCaseResult(name, status) for name in discovered]
        cases = [
            TestCaseResult(name, "NOT RUN", detail="individual outcome unavailable after shell suite failure")
            for name in discovered
        ]
        cases.append(TestCaseResult("[suite process/setup]", "FAIL", detail="shell suite did not identify the failing assertion", synthetic=True))
        return cases

    runtime_cases = parse_test_cases(output)
    if runtime_cases:
        if status in {"FAIL", "BLOCKED", "NOT RUN"} and not any(
            case.status in {"FAIL", "BLOCKED", "NOT RUN"} for case in runtime_cases
        ):
            runtime_cases.append(
                TestCaseResult("[suite process/setup]", status, detail="suite failed outside a reported test", synthetic=True)
            )
        return runtime_cases

    if discovered and status != "FAIL":
        return [TestCaseResult(name, status) for name in discovered]
    if discovered and status == "FAIL":
        cases = [TestCaseResult(name, "NOT RUN", detail="suite did not identify the failing case") for name in discovered]
        cases.append(TestCaseResult("[suite process/setup]", "FAIL", detail="suite failed outside a reported test", synthetic=True))
        return cases
    return [
        TestCaseResult(
            f"[suite] {spec.name}", status,
            detail="suite exposes no finer machine-readable test protocol", synthetic=True,
        )
    ]


def execute(spec: TestSpec) -> TestResult:
    started = time.monotonic()
    process: subprocess.Popen[str] | None = None
    try:
        process = subprocess.Popen(
            spec.command,
            cwd=spec.cwd,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
        output, _ = process.communicate(timeout=spec.timeout)
        duration = time.monotonic() - started
        result = TestResult(
            spec,
            "PASS" if process.returncode == 0 else "FAIL",
            "completed successfully" if process.returncode == 0 else f"exited with status {process.returncode}",
            process.returncode,
            duration,
            clean_output(output),
        )
        result.cases = materialize_cases(spec, result.status, result.output)
        return result
    except subprocess.TimeoutExpired:
        if process is not None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                output, _ = process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                output, _ = process.communicate()
        else:
            output = ""
        result = TestResult(spec, "FAIL", f"timed out after {spec.timeout}s", None, time.monotonic() - started, clean_output(output))
        result.cases = materialize_cases(spec, result.status, result.output)
        return result
    except OSError as exc:
        result = TestResult(spec, "BLOCKED", str(exc), None, time.monotonic() - started)
        result.cases = materialize_cases(spec, result.status)
        return result


def stats(results: Iterable[TestResult]) -> Counter[str]:
    return Counter(result.status for result in results)


def case_stats(results: Iterable[TestResult]) -> Counter[str]:
    return Counter(case.status for result in results for case in result.cases)


def qualification_grade(results: list[TestResult]) -> str:
    suite_grade = grade(stats(results))
    individual_grade = grade(case_stats(results))
    return "PASS" if suite_grade == individual_grade == "PASS" else "FAIL"


def pass_rate(counts: Counter[str]) -> float | None:
    judged = counts["PASS"] + counts["FAIL"] + counts["BLOCKED"] + counts["NOT RUN"]
    return (100.0 * counts["PASS"] / judged) if judged else None


def bar(rate: float | None, width: int = 20) -> str:
    if rate is None:
        return "░" * width
    filled = round(width * rate / 100.0)
    return "█" * filled + "░" * (width - filled)


def grade(counts: Counter[str]) -> str:
    rate = pass_rate(counts)
    if rate is None:
        return "FAIL"
    return "PASS" if rate == 100.0 else "FAIL"


def module_grade(module_results: list[TestResult], catalog_count: int) -> str:
    if catalog_count == 0:
        return "NO TESTS"
    counts = stats(module_results)
    individual_counts = case_stats(module_results)
    if (
        counts["FAIL"] or counts["BLOCKED"] or counts["NOT RUN"]
        or individual_counts["FAIL"] or individual_counts["BLOCKED"] or individual_counts["NOT RUN"]
    ):
        return "FAIL"
    if counts["PASS"] and individual_counts["PASS"]:
        return "PASS"
    return "NOT RUN"


def md_escape(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ")


def clipped_output(output: str, limit: int = 30000) -> tuple[str, bool]:
    if len(output) <= limit:
        return output, False
    return output[-limit:], True


def git_metadata() -> tuple[str, str]:
    rc, commit = command_output(("git", "rev-parse", "--short=12", "HEAD"))
    if rc != 0:
        commit = "unavailable"
    rc, dirty = command_output(("git", "status", "--porcelain"))
    state = "dirty" if rc == 0 and dirty else ("clean" if rc == 0 else "unknown")
    return commit, state


def report_path(started: datetime, selection: str) -> Path:
    CERTS_DIR.mkdir(parents=True, exist_ok=True)
    safe_selection = re.sub(r"[^a-z0-9-]+", "-", selection.lower()).strip("-")
    stem = f"test-cert-{started.astimezone().strftime('%Y%m%d-%H%M%S')}-{safe_selection}"
    candidate = CERTS_DIR / f"{stem}.md"
    suffix = 2
    while candidate.exists():
        candidate = CERTS_DIR / f"{stem}-{suffix}.md"
        suffix += 1
    return candidate


def make_report(
    results: list[TestResult], selected_modules: list[str], catalog: list[TestSpec],
    host: HostEnvironment, started: datetime, ended: datetime, selection: str,
) -> str:
    for result in results:
        if not result.cases:
            result.cases = materialize_cases(result.spec, result.status, result.output)
    suite_counts = stats(results)
    counts = case_stats(results)
    rate = pass_rate(counts)
    overall_grade = qualification_grade(results)
    commit, tree_state = git_metadata()
    skipped = suite_counts["SKIP"]
    no_test_modules = [module for module in selected_modules if not any(test.module == module for test in catalog)]
    if rate is None:
        decision = "DO NOT SHIP — no applicable runnable test produced evidence; the required 100% pass rate was not achieved."
    elif overall_grade == "PASS":
        decision = "PASS — every applicable selected suite and every reported individual test passed."
        if skipped:
            decision += " This certificate does not cover environment-inapplicable suites."
    elif overall_grade == "FAIL":
        decision = "DO NOT SHIP — at least one applicable suite or individual test failed, was blocked, or did not run."

    lines = [
        "# Artemis Test Certification",
        "",
        f"> **{decision}**",
        "",
        "## Run metadata",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| Selection | `{md_escape(selection)}` |",
        f"| Environment | `{host.kind}` |",
        f"| Platform | `{md_escape(platform.platform())}` |",
        f"| Python | `{md_escape(platform.python_version())}` |",
        f"| Git revision | `{commit}` ({tree_state}) |",
        f"| Started | {started.astimezone().isoformat(timespec='seconds')} |",
        f"| Finished | {ended.astimezone().isoformat(timespec='seconds')} |",
        f"| Duration | {(ended - started).total_seconds():.1f}s |",
        f"| External mixer | {'available' if host.mixer_available else 'not detected'} — {md_escape(host.mixer_reason)} |",
        "",
        "## Individual test score",
        "",
        f"**{bar(rate)} {f'{rate:.1f}%' if rate is not None else 'N/A'} — {overall_grade}**",
        "",
        "Pass rate is calculated from individual test cases as `PASS / (PASS + FAIL + BLOCKED + NOT RUN)`. Environment-inapplicable skips are disclosed but not treated as false failures. The grade also requires every selected suite to pass.",
        "",
        "| Passed | Failed | Blocked | Not run | Skipped | Grade |",
        "|---:|---:|---:|---:|---:|:---:|",
        f"| {counts['PASS']} | {counts['FAIL']} | {counts['BLOCKED']} | {counts['NOT RUN']} | {counts['SKIP']} | **{overall_grade}** |",
        "",
        "## Suite execution",
        "",
        "| Passed | Failed | Blocked | Not run | Skipped |",
        "|---:|---:|---:|---:|---:|",
        f"| {suite_counts['PASS']} | {suite_counts['FAIL']} | {suite_counts['BLOCKED']} | {suite_counts['NOT RUN']} | {suite_counts['SKIP']} |",
        "",
        "## Module coverage",
        "",
        "| Module | Pass | Fail | Blocked | Not run | Skipped | Pass rate | Grade |",
        "|---|---:|---:|---:|---:|---:|---:|:---:|",
    ]
    for module in selected_modules:
        module_results = [result for result in results if result.spec.module == module]
        module_catalog_count = sum(test.module == module for test in catalog)
        module_counts = case_stats(module_results)
        module_rate = pass_rate(module_counts)
        rate_text = f"{module_rate:.1f}%" if module_rate is not None else "—"
        lines.append(
            f"| `{module}` | {module_counts['PASS']} | {module_counts['FAIL']} | "
            f"{module_counts['BLOCKED']} | {module_counts['NOT RUN']} | {module_counts['SKIP']} | {rate_text} | "
            f"**{module_grade(module_results, module_catalog_count)}** |"
        )
    if no_test_modules:
        lines.extend(
            [
                "",
                "> Coverage gap: " + ", ".join(f"`{module}`" for module in no_test_modules) + " currently have no registered test suites.",
            ]
        )

    lines.extend(["", "## Suite results", "", "| Module | Suite | Environment | Result | Individual results | Time | Note |", "|---|---|---|:---:|---:|---:|---|"])
    for result in results:
        result_counts = Counter(case.status for case in result.cases)
        case_summary = ", ".join(
            f"{result_counts[state]} {state.lower()}"
            for state in ("PASS", "FAIL", "BLOCKED", "NOT RUN", "SKIP")
            if result_counts[state]
        )
        lines.append(
            f"| `{result.spec.module}` | `{result.spec.test_id}` — {md_escape(result.spec.name)} | "
            f"{result.spec.environment} | **{result.status}** | {case_summary or '—'} | "
            f"{result.duration:.1f}s | {md_escape(result.reason)} |"
        )

    lines.extend([
        "", "## Individual test results", "",
        "| Module | Suite | Individual test | Result | Time | Detail |",
        "|---|---|---|:---:|---:|---|",
    ])
    for result in results:
        for case in result.cases:
            duration = f"{case.duration:.3f}s" if case.duration is not None else "—"
            lines.append(
                f"| `{result.spec.module}` | `{result.spec.test_id}` | {md_escape(case.name)} | "
                f"**{case.status}** | {duration} | {md_escape(case.detail)} |"
            )

    lines.extend(["", "## Environment decisions", ""])
    for result in results:
        if result.status in {"SKIP", "BLOCKED"}:
            lines.append(f"- **{result.status}** `{result.spec.module}/{result.spec.test_id}`: {result.reason}")
    if not any(result.status in {"SKIP", "BLOCKED"} for result in results):
        lines.append("No suite was skipped or blocked.")

    lines.extend(["", "## Logs", ""])
    for result in results:
        output, was_clipped = clipped_output(result.output)
        if not output.strip():
            continue
        lines.extend(
            [
                f"<details><summary>{result.status}: {result.spec.module}/{result.spec.test_id}</summary>",
                "",
                f"Command: `{md_escape(display_command(result.spec))}`  ",
                f"Working directory: `{md_escape(relative(result.spec.cwd))}`",
                "",
            ]
        )
        if was_clipped:
            lines.append("_Output was clipped to the final 30,000 characters._\n")
        lines.extend(["```text", output.rstrip(), "```", "", "</details>", ""])

    lines.extend(
        [
            "## QC recommendation",
            "",
            decision,
        ]
    )
    if skipped:
        lines.append(
            "Run the skipped suites on the environment named in the results table before claiming full cross-platform or hardware qualification."
        )
    if no_test_modules:
        lines.append("Add automated coverage for the modules called out as coverage gaps; their absence is not represented as a passing test.")
    lines.extend(["", "---", "", "Generated by `./main.sh test`; a grade passes only when exactly 100% of applicable individual tests and their containing suites pass.", ""])
    return "\n".join(lines)


def print_catalog(selected_modules: list[str], catalog: list[TestSpec], host: HostEnvironment) -> None:
    print("Artemis test catalog")
    print(f"Environment: {host.kind} | External mixer: {'yes' if host.mixer_available else 'no'}")
    print(f"Mixer probe: {host.mixer_reason}")
    total = 0
    known_cases = 0
    for module in selected_modules:
        module_tests = [test for test in catalog if test.module == module]
        print(f"\n{module}")
        print("-" * len(module))
        if not module_tests:
            print("  No tests registered.")
            continue
        for test in module_tests:
            state, reason = eligibility(test, host)
            marker = "READY" if state == "READY" else state
            print(f"  [{marker:<7}] {test.test_id}: {test.name}")
            print(f"            {test.description}")
            print(f"            {relative(test.cwd)} $ {display_command(test)}")
            if state != "READY":
                print(f"            Reason: {reason}")
            case_names = discover_case_names(test)
            if case_names:
                print(f"            Individual tests ({len(case_names)} statically discoverable):")
                for name in case_names:
                    print(f"              - {name}")
                known_cases += len(case_names)
            else:
                print("            Individual tests: reported at runtime; otherwise one suite-level result")
            total += 1
    print(
        f"\n{total} registered test suite{'s' if total != 1 else ''}, {known_cases} statically discoverable "
        f"individual test{'s' if known_cases != 1 else ''}, across {len(selected_modules)} "
        f"module{'s' if len(selected_modules) != 1 else ''}. Runtime reporters may add parameterised or dynamic cases."
    )


def print_summary(results: list[TestResult], selected_modules: list[str], catalog: list[TestSpec], report: Path) -> None:
    for result in results:
        if not result.cases:
            result.cases = materialize_cases(result.spec, result.status, result.output)
    counts = case_stats(results)
    suite_counts = stats(results)
    rate = pass_rate(counts)
    overall_grade = qualification_grade(results)
    print("\nArtemis test summary")
    print("=" * 72)
    print(f"{bar(rate)}  {f'{rate:.1f}%' if rate is not None else 'N/A':>6}  GRADE: {overall_grade}")
    print(
        f"INDIVIDUAL: PASS {counts['PASS']}  FAIL {counts['FAIL']}  BLOCKED {counts['BLOCKED']}  "
        f"NOT RUN {counts['NOT RUN']}  SKIP {counts['SKIP']}"
    )
    print(
        f"SUITES:     PASS {suite_counts['PASS']}  FAIL {suite_counts['FAIL']}  BLOCKED {suite_counts['BLOCKED']}  "
        f"NOT RUN {suite_counts['NOT RUN']}  SKIP {suite_counts['SKIP']}"
    )
    print("")
    print(f"{'Module':<18} {'Pass':>5} {'Fail':>5} {'Block':>6} {'N/R':>4} {'Skip':>5} {'Rate':>8}  Grade")
    print("-" * 72)
    for module in selected_modules:
        module_results = [result for result in results if result.spec.module == module]
        module_counts = case_stats(module_results)
        module_rate = pass_rate(module_counts)
        rate_text = f"{module_rate:.1f}%" if module_rate is not None else "—"
        catalog_count = sum(test.module == module for test in catalog)
        print(
            f"{module:<18} {module_counts['PASS']:>5} {module_counts['FAIL']:>5} "
            f"{module_counts['BLOCKED']:>6} {module_counts['NOT RUN']:>4} "
            f"{module_counts['SKIP']:>5} {rate_text:>8}  "
            f"{module_grade(module_results, catalog_count)}"
        )
    print("=" * 72)
    failed_cases = [
        (result, case) for result in results for case in result.cases
        if case.status in {"FAIL", "BLOCKED", "NOT RUN"}
    ]
    if failed_cases:
        print("Non-passing individual results:")
        for result, case in failed_cases[:20]:
            print(f"  {STATUS_ICON[case.status]} {result.spec.module}/{result.spec.test_id}: {case.name} [{case.status}]")
        if len(failed_cases) > 20:
            print(f"  ... and {len(failed_cases) - 20} more (see certificate)")
    if overall_grade == "FAIL" and rate is None:
        print("QC: DO NOT SHIP — no runnable evidence; 100% is required.")
    elif overall_grade == "FAIL":
        print("QC: DO NOT SHIP — 100% is required.")
    elif overall_grade == "PASS":
        print("QC: Every applicable individual test and containing suite passed; review skips before broader claims.")
    print(f"Certificate: {report}")


def parser_for(modules: OrderedDict[str, Path]) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="./main.sh test",
        description="Run Artemis test suites and produce a strict Markdown certification report.",
        epilog=(
            "Examples:\n"
            "  ./main.sh test -a\n"
            "  ./main.sh test houston\n"
            "  ./main.sh test -L\n"
            "  ./main.sh test -L groovebox\n\n"
            "  ./main.sh test qc               # per-pedal XR18 QC (see ./main.sh test qc --help)\n\n"
            "Set ARTEMIS_TEST_ENV=build|device to override environment detection, and "
            "ARTEMIS_EXTERNAL_MIXER=1|0 to override the external-mixer probe. Set "
            "ARTEMIS_HELIX_LT=1 only when the Helix LT baseline rig is connected."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("-a", "--all", action="store_true", help="run every registered suite")
    parser.add_argument("-L", "--list", action="store_true", help="list suites without running them")
    parser.add_argument("module", nargs="?", help="module name (for example houston or groovebox)")
    parser.add_argument("--cert-dir", type=Path, default=CERTS_DIR, help=argparse.SUPPRESS)
    return parser


def canonical_module(value: str, modules: OrderedDict[str, Path]) -> str | None:
    aliases = {
        "artemis": "artemis-os",
        "artemis_os": "artemis-os",
        "cpp_httplib": "cpp-httplib",
        "cpphttplib": "cpp-httplib",
        "on-screen-keyboard": "onscreen-keyboard",
    }
    candidate = aliases.get(value.lower(), value.lower())
    return candidate if candidate in modules else None


def main(argv: Sequence[str] | None = None) -> int:
    modules = module_paths()
    catalog = build_catalog(modules)
    parser = parser_for(modules)
    args = parser.parse_args(argv)
    if args.all and args.module:
        parser.error("-a/--all cannot be combined with a module")
    if not args.all and not args.module and not args.list:
        parser.error("choose -a/--all, -L/--list, or a module")
    module = canonical_module(args.module, modules) if args.module else None
    if args.module and module is None:
        parser.error(f"unknown module {args.module!r}; choose from: {', '.join(modules)}")
    selected_modules = list(modules) if (args.all or (args.list and not module)) else [module]  # type: ignore[list-item]
    try:
        host = detect_environment()
    except ValueError as exc:
        parser.error(str(exc))
    if args.list:
        print_catalog(selected_modules, catalog, host)
        return 0

    selected_tests = [test for test in catalog if test.module in selected_modules]
    selection = "all" if args.all else selected_modules[0]
    started = datetime.now(timezone.utc)
    results: list[TestResult] = []
    interrupted = False

    print(f"Artemis tests | selection={selection} | environment={host.kind}")
    print(f"External mixer: {'available' if host.mixer_available else 'not detected'} ({host.mixer_reason})")
    if not selected_tests:
        print(f"No tests are registered for {selection}; a failing coverage-gap certificate will be written.")
    try:
        for index, spec in enumerate(selected_tests, start=1):
            state, reason = eligibility(spec, host)
            if state != "READY":
                result = TestResult(spec, state, reason)
                result.cases = materialize_cases(spec, state)
                results.append(result)
                print(f"[{index:>2}/{len(selected_tests)}] {STATUS_ICON[state]} {state:<7} {spec.module}/{spec.test_id} — {reason}")
                continue
            print(f"[{index:>2}/{len(selected_tests)}] … RUN     {spec.module}/{spec.test_id}: {spec.name}", flush=True)
            result = execute(spec)
            results.append(result)
            print(
                f"             {STATUS_ICON[result.status]} {result.status:<7} "
                f"{result.duration:7.1f}s — {result.reason}",
                flush=True,
            )
            result_counts = Counter(case.status for case in result.cases)
            case_summary = ", ".join(
                f"{result_counts[state]} {state.lower()}"
                for state in ("PASS", "FAIL", "BLOCKED", "NOT RUN", "SKIP")
                if result_counts[state]
            )
            print(f"             individual: {case_summary}", flush=True)
    except KeyboardInterrupt:
        interrupted = True
        print("\nInterrupted; writing a partial certificate.", file=sys.stderr)
        completed = {(result.spec.module, result.spec.test_id) for result in results}
        for spec in selected_tests:
            if (spec.module, spec.test_id) not in completed:
                result = TestResult(spec, "NOT RUN", "run interrupted before execution")
                result.cases = materialize_cases(spec, result.status)
                results.append(result)

    ended = datetime.now(timezone.utc)
    global CERTS_DIR
    CERTS_DIR = args.cert_dir.resolve()
    path = report_path(started, selection)
    report = make_report(results, selected_modules, catalog, host, started, ended, selection)
    path.write_text(report, encoding="utf-8")
    print_summary(results, selected_modules, catalog, path)
    if interrupted:
        return 130
    return 0 if qualification_grade(results) == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
