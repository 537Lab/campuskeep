"""Exercise the real partitioning runner in disposable subprocess fixtures."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


RUNNER = Path(__file__).resolve().parents[1] / "tools" / "run_offline_tests.py"
# These names preserve the runner's existing exact loopback partition contract.
LOOPBACK_METHODS = (
    "test_arbitrary_file_not_served",
    "test_other_site_cannot_mutate",
    "test_positive_points_cannot_be_demoted_by_manual_override",
    "test_rebinding_host_denied",
    "test_valid_ui_can_save",
)
PASSING = "import unittest\nclass Example(unittest.TestCase):\n    def test_pass(self):\n        self.assertTrue(True)\n"


class OfflineRunnerTests(unittest.TestCase):
    def run_fixture(self, source=None, *arguments, partition=True, unrelated_cwd=False,
                    stale_report=False, missing_tests=False, report_directory=False,
                    report_symlink=False):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "fixture"
            (root / "tools").mkdir(parents=True)
            (root / "tests").mkdir()
            script = root / "tools" / "run_offline_tests.py"
            shutil.copyfile(RUNNER, script)
            if partition:
                (root / "tests" / "test_workbench.py").write_text(
                    "import unittest\nclass HTTP(unittest.TestCase):\n" + "".join(
                        "    def {}(self):\n        raise AssertionError('loopback executed')\n".format(name)
                        for name in LOOPBACK_METHODS
                    ), encoding="utf-8",
                )
            if source is not None:
                (root / "tests" / "test_example.py").write_text(source, encoding="utf-8")
            caller = Path(temporary) / "caller"
            (caller / "tests").mkdir(parents=True)
            (caller / "tests" / "test_decoy.py").write_text(
                "raise RuntimeError('caller decoy discovered')\n", encoding="utf-8",
            )
            report = root / "report.json"
            stale = {"suite": "offline", "tests_run": 42, "passed": 42, "old_success": True}
            target = root / "other-report.json"
            if report_directory:
                report.mkdir()
            elif report_symlink:
                target.write_text(json.dumps(stale), encoding="utf-8")
                report.symlink_to(target)
            elif stale_report:
                report.write_text(json.dumps(stale), encoding="utf-8")
            if missing_tests:
                shutil.rmtree(root / "tests")
            result = subprocess.run(
                [sys.executable, "-I", "-B", str(script), "--report", str(report), *arguments],
                cwd=caller if unrelated_cwd else root, capture_output=True, text=True, timeout=15,
            )
            if report_symlink:
                self.assertEqual(json.loads(target.read_text()), stale, "report target was changed")
                self.assertFalse(report.is_symlink(), "old report alias was retained")
            saved = json.loads(report.read_text()) if report.is_file() else (
                {"path_type": "directory"} if report.is_dir() else None)
            return result, saved

    def assert_empty_failure(self, result):
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("suite=offline selected=0 total=5", result.stdout)
        self.assertIn("No tests selected for suite=offline", result.stderr)
        self.assertNotIn("Ran 0 tests", result.stderr)
        self.assertNotIn("OK", result.stderr)

    def test_zero_selected_offline_tests_is_not_success(self):
        result, report = self.run_fixture()
        self.assert_empty_failure(result)
        self.assertIsNone(report)

    def test_empty_list_is_not_success(self):
        result, _ = self.run_fixture(None, "--list")
        self.assert_empty_failure(result)

    def test_file_without_test_cases_is_not_success(self):
        result, _ = self.run_fixture("import unittest\nHELPER = 1\n")
        self.assert_empty_failure(result)

    def test_passing_suite_and_report_preserve_partition(self):
        result, report = self.run_fixture(PASSING)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Ran 1 test", result.stderr)
        self.assertEqual((report["selected"], report["discovered"], report["tests_run"], report["passed"]), (1, 6, 1, 1))
        self.assertEqual(len(report["excluded_loopback_tests"]), 5)
        self.assertFalse(report["permissions_changed_by_runner"])
        self.assertNotIn("loopback executed", result.stderr)

    def test_assertion_failure_remains_nonzero(self):
        result, report = self.run_fixture(PASSING.replace("assertTrue(True)", "assertTrue(False)"))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(len(report["failures"]), 1)
        self.assertEqual(report["passed"], 0)

    def test_import_error_remains_nonzero(self):
        result, report = self.run_fixture("import missing_offline_runner_module_748294\n")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("ModuleNotFoundError", result.stderr)
        self.assertEqual(len(report["errors"]), 1)

    def test_unrelated_caller_uses_script_root(self):
        result, report = self.run_fixture(PASSING, unrelated_cwd=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(report["tests_run"], 1)
        self.assertNotIn("caller decoy", result.stderr)

    def test_empty_discovery_retains_partition_rejection(self):
        result, report = self.run_fixture(partition=False)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("Loopback partition changed", result.stderr)
        self.assertIsNone(report)

    def test_changed_partition_still_rejected(self):
        result, report = self.run_fixture(PASSING, partition=False)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("Loopback partition changed", result.stderr)
        self.assertNotIn("Ran 1 test", result.stderr)
        self.assertIsNone(report)

    def test_loopback_list_still_lists_without_execution(self):
        result, report = self.run_fixture(None, "--suite", "loopback", "--list")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("suite=loopback selected=5 total=5", result.stdout)
        for name in LOOPBACK_METHODS:
            self.assertIn("test_workbench.HTTP." + name, result.stdout)
        self.assertNotIn("loopback executed", result.stderr)
        self.assertIsNone(report)

    def test_empty_selection_clears_old_success_report(self):
        result, report = self.run_fixture(stale_report=True)
        self.assert_empty_failure(result)
        self.assertIsNone(report)

    def test_empty_list_clears_old_success_report(self):
        result, report = self.run_fixture(None, "--list", stale_report=True)
        self.assert_empty_failure(result)
        self.assertIsNone(report)

    def test_partition_rejection_clears_old_success_report(self):
        result, report = self.run_fixture(PASSING, partition=False, stale_report=True)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("Loopback partition changed", result.stderr)
        self.assertIsNone(report)

    def test_discovery_abort_clears_old_success_report(self):
        result, report = self.run_fixture(stale_report=True, missing_tests=True)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("ImportError", result.stderr)
        self.assertIsNone(report)

    def test_successful_list_clears_old_success_without_claiming_execution(self):
        result, report = self.run_fixture(PASSING, "--list", stale_report=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("test_example.Example.test_pass", result.stdout)
        self.assertNotIn("Ran 1 test", result.stderr)
        self.assertIsNone(report)

    def test_actual_run_replaces_old_success_report(self):
        for source, code, passed in (
            (PASSING, 0, 1),
            (PASSING.replace("assertTrue(True)", "assertTrue(False)"), 1, 0),
            ("import missing_offline_runner_module_748294\n", 1, 0),
        ):
            with self.subTest(code=code, source=source):
                result, report = self.run_fixture(source, stale_report=True)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual((report["tests_run"], report["passed"]), (1, passed))
                self.assertNotIn("old_success", report)

    def test_report_directory_blocks_run_without_removal(self):
        result, report = self.run_fixture(PASSING, report_directory=True)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("Cannot reset test report", result.stderr)
        self.assertNotIn("suite=", result.stdout)
        self.assertNotIn("Ran 1 test", result.stderr)
        self.assertEqual(report, {"path_type": "directory"})

    def test_report_symlink_is_replaced_without_changing_target(self):
        result, report = self.run_fixture(PASSING, report_symlink=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(report["tests_run"], 1)

    def test_failed_reset_stops_before_discovery(self):
        import importlib.util
        from unittest.mock import patch
        spec = importlib.util.spec_from_file_location("offline_runner_reset_probe", RUNNER)
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        with patch.object(sys, "argv", [str(RUNNER), "--report", "synthetic-report.json"]), \
                patch.object(runner.Path, "unlink", side_effect=PermissionError("synthetic_denial")), \
                patch.object(runner.unittest.defaultTestLoader, "discover") as discovery:
            self.assertEqual(runner.main(), 2)
            discovery.assert_not_called()
