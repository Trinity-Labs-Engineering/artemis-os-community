#!/usr/bin/env python3
"""Contract tests for the repository-level test runner."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest import mock


REPO_ROOT = Path(__file__).resolve().parents[2]
RUNNER_PATH = REPO_ROOT / "scripts/testing/test_runner.py"
SPEC = importlib.util.spec_from_file_location("artemis_test_runner", RUNNER_PATH)
assert SPEC is not None and SPEC.loader is not None
RUNNER = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = RUNNER
SPEC.loader.exec_module(RUNNER)


class CatalogTests(unittest.TestCase):
    def setUp(self) -> None:
        self.modules = RUNNER.module_paths()
        self.catalog = RUNNER.build_catalog(self.modules)

    def test_all_top_level_submodules_are_visible(self) -> None:
        self.assertEqual(next(iter(self.modules)), "artemis-os")
        for expected in (
            "houston", "artemis-fw", "launchpad", "guitarix", "cpp-httplib",
            "juce", "groovebox", "onscreen-keyboard", "waveforms",
        ):
            self.assertIn(expected, self.modules)

    def test_catalog_ids_are_unique_within_modules(self) -> None:
        identities = [(test.module, test.test_id) for test in self.catalog]
        self.assertEqual(len(identities), len(set(identities)))

    def test_required_repository_and_hardware_suites_are_registered(self) -> None:
        identities = {(test.module, test.test_id) for test in self.catalog}
        self.assertIn(("artemis-os", "build:auto_verity_bundle"), identities)
        self.assertIn(("artemis-os", "build:build_labwc_package"), identities)
        self.assertIn(("artemis-os", "build:build_rauc_bundle"), identities)
        self.assertIn(("artemis-os", "build:shell_syntax"), identities)
        self.assertIn(("artemis-os", "build:github_ssh_credentials"), identities)
        self.assertIn(("artemis-os", "scripts:preset-switching-unit"), identities)
        self.assertIn(("artemis-os", "qc:preset-switching-song"), identities)
        self.assertIn(("artemis-os", "qc:relay-coverage"), identities)
        self.assertIn(("artemis-os", "qc:helix-lt-baseline"), identities)
        self.assertIn(("houston", "qc-xruns"), identities)
        self.assertIn(("artemis-fw", "host-tools"), identities)


class GradingTests(unittest.TestCase):
    def test_only_exactly_one_hundred_percent_passes(self) -> None:
        self.assertEqual(RUNNER.grade(Counter(PASS=3)), "PASS")
        self.assertEqual(RUNNER.grade(Counter(PASS=3, SKIP=2)), "PASS")
        self.assertEqual(RUNNER.grade(Counter(PASS=3, FAIL=1)), "FAIL")
        self.assertEqual(RUNNER.grade(Counter(PASS=3, BLOCKED=1)), "FAIL")
        self.assertEqual(RUNNER.grade(Counter(PASS=3, **{"NOT RUN": 1})), "FAIL")
        self.assertEqual(RUNNER.grade(Counter(SKIP=2)), "FAIL")
        self.assertEqual(RUNNER.grade(Counter()), "FAIL")

    def test_environment_override_is_explicit(self) -> None:
        with mock.patch.dict(RUNNER.os.environ, {"ARTEMIS_TEST_ENV": "device"}, clear=False), mock.patch.object(
            RUNNER, "detect_mixer", return_value=(False, "fixture")
        ):
            host = RUNNER.detect_environment()
        self.assertEqual(host.kind, "device")
        self.assertIn("forced", host.evidence[0])


class IndividualResultTests(unittest.TestCase):
    def test_python_unittest_results_include_multiline_docstrings(self) -> None:
        cases = RUNNER.parse_test_cases(
            "test_plain (test_api.ApiTests.test_plain) ... ok\n"
            "test_documented (test_api.ApiTests.test_documented)\n"
            "A useful description. ... FAIL\n"
            "test_optional (test_api.ApiTests.test_optional) ... skipped 'fixture missing'\n"
            "test_noisy (test_api.ApiTests.test_noisy) ... service log line\n"
            "another service log line\n"
            "ok\n"
        )
        self.assertEqual([case.name for case in cases], [
            "test_api.ApiTests.test_plain",
            "test_api.ApiTests.test_documented",
            "test_api.ApiTests.test_optional",
            "test_api.ApiTests.test_noisy",
        ])
        self.assertEqual([case.status for case in cases], ["PASS", "FAIL", "SKIP", "PASS"])

    def test_vitest_results_retain_names_durations_and_failure_details(self) -> None:
        cases = RUNNER.parse_test_cases(
            " ✓ tests/unit/example.test.ts > Widget > renders 3ms\n"
            " × tests/unit/example.test.ts > Widget > rejects bad input 12ms\n"
            "   → expected true to be false\n"
        )
        self.assertEqual(RUNNER.Counter(case.status for case in cases), RUNNER.Counter(PASS=1, FAIL=1))
        self.assertEqual(cases[0].duration, 0.003)
        self.assertEqual(cases[1].detail, "expected true to be false")

    def test_node_gtest_and_juce_protocols_are_expanded(self) -> None:
        cases = RUNNER.parse_test_cases(
            "✔ readiness waits until paint (0.91ms)\n"
            "  ✓  1 [chromium] › tests/editor.spec.ts:4:2 › Editor › drags (1.2s)\n"
            "[       OK ] HttpTest.AcceptsRequest (7 ms)\n"
            "Starting tests in: String / UTF-8...\n"
            "Completed tests in String / UTF-8\n"
        )
        self.assertEqual(len(cases), 4)
        self.assertTrue(all(case.status == "PASS" for case in cases))

    def test_static_python_discovery_lists_each_method(self) -> None:
        spec = RUNNER.TestSpec(
            "launchpad", "python", "Python", "fixture",
            (sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"),
            REPO_ROOT / "src/launchpad",
        )
        names = RUNNER.discover_case_names(spec)
        self.assertGreater(len(names), 100)
        self.assertIn(
            "tests.test_app_catalog.ManagedAudioCatalogTests.test_groovebox_is_not_launchable",
            names,
        )

    def test_pytest_parameterized_results_are_expanded(self) -> None:
        cases = RUNNER.parse_test_cases(
            "tests/test_routes.py::test_pair[1-4] PASSED [ 50%]\n"
            "tests/test_routes.py::test_pair[2-6] FAILED [100%]\n"
        )
        self.assertEqual([case.status for case in cases], ["PASS", "FAIL"])
        self.assertIn("[1-4]", cases[0].name)

    def test_shell_contract_discovery_lists_individual_assertions(self) -> None:
        spec = RUNNER.TestSpec(
            "artemis-os", "build:build_entrypoint", "Build entrypoint", "fixture",
            ("bash", str(REPO_ROOT / "build/tests/test_build_entrypoint.sh")), REPO_ROOT,
        )
        names = RUNNER.discover_case_names(spec)
        self.assertGreater(len(names), 40)
        self.assertTrue(any("bash -n" in name for name in names))
        self.assertTrue(any("verify_source_lock.sh" in name for name in names))


class ReportTests(unittest.TestCase):
    def test_blocked_suite_produces_a_do_not_ship_report(self) -> None:
        spec = RUNNER.TestSpec(
            "artemis-os", "fixture", "Fixture", "Fixture test", ("true",), REPO_ROOT
        )
        result = RUNNER.TestResult(spec, "BLOCKED", "missing fixture")
        now = datetime.now(timezone.utc)
        report = RUNNER.make_report(
            [result], ["artemis-os"], [spec],
            RUNNER.HostEnvironment("build", ["fixture"], False, "fixture"),
            now, now, "artemis-os",
        )
        self.assertIn("DO NOT SHIP", report)
        self.assertIn("0.0%", report)
        self.assertIn("| **BLOCKED** |", report)

    def test_report_contains_each_individual_result(self) -> None:
        spec = RUNNER.TestSpec("houston", "fixture", "Fixture", "Fixture test", ("true",), REPO_ROOT)
        result = RUNNER.TestResult(
            spec, "FAIL", "one assertion failed", cases=[
                RUNNER.TestCaseResult("Widget.accepts valid input", "PASS", 0.01),
                RUNNER.TestCaseResult("Widget.rejects invalid input", "FAIL", 0.02, "expected rejection"),
            ]
        )
        now = datetime.now(timezone.utc)
        report = RUNNER.make_report(
            [result], ["houston"], [spec],
            RUNNER.HostEnvironment("build", ["fixture"], False, "fixture"),
            now, now, "houston",
        )
        self.assertIn("## Individual test score", report)
        self.assertIn("## Individual test results", report)
        self.assertIn("Widget.rejects invalid input", report)
        self.assertIn("50.0%", report)


if __name__ == "__main__":
    unittest.main()
