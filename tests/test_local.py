"""Regression coverage for the offline checker and its Windows release fixture."""
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from scripts import check_local
import browser_check
import windows_check


class LocalChecks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="lg check ")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.log = io.StringIO()
        output = redirect_stdout(io.StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)
        self.runner = check_local.Checks(self.base, self.log)

    def test_reports_do_not_clobber_prior_results(self):
        with patch.object(check_local, "ROOT", self.base):
            with check_local.open_report() as first:
                first.write("original")
            with check_local.open_report() as second:
                second.write("later")
        self.assertNotEqual(first.name, second.name)
        self.assertEqual(Path(first.name).read_text(), "original")
        self.assertEqual(Path(second.name).read_text(), "later")

    def test_report_falls_back_if_release_directory_unavailable(self):
        with patch.object(check_local, "ROOT", self.base / "absent"):
            with check_local.open_report() as output:
                self.addCleanup(Path(output.name).unlink)
                self.assertEqual(Path(output.name).resolve().parent, Path(tempfile.gettempdir()).resolve())

    def test_failure_omission_and_success_remain_distinct(self):
        runner = self.runner
        for status, optional, passed in [(0, False, True), (77, True, False), (77, False, False),
                                         (1, True, False)]:
            command = [sys.executable, "-c", f"raise SystemExit({status})"]
            self.assertEqual(runner.run(f"{status}-{optional}", command, optional=optional), passed)
        self.assertEqual(runner.failures, ["77-False", "1-True"])
        self.assertEqual(runner.omissions, ["77-True"])
        for label in ("PASS", "UNAVAILABLE", "FAIL"):
            self.assertIn(label, self.log.getvalue())

    def test_terminal_requires_plain_recovery_target(self):
        for text, expected in (("Recovery target: #4", True), ("Recovery target: #5", False),
                               ("", False), ("Recovery target: #40", False), ("\x1b[31mRecovery target: #4", False)):
            with self.subTest(text=text):
                proc = subprocess.CompletedProcess(["tui"], 0, stdout=text)
                with patch.object(subprocess, "run", return_value=proc):
                    self.assertEqual(self.runner.run("Terminal dashboard", ["tui"], check_terminal=True),
                                     expected)

    def test_packaged_client_checks_use_release_wheel(self):
        wheel = self.base / f"undocore-{check_local.VERSION}-py3-none-any.whl"
        wheel.touch()
        with patch.object(check_local, "ROOT", self.base), patch.object(self.runner, "run", return_value=True) as run:
            self.runner.packaged_clients()
        commands = {call.args[0]: call.args[1] for call in run.call_args_list}
        self.assertEqual(commands["Offline wheel installation"][-1], str(wheel))
        self.assertIn("--no-index", commands["Offline wheel installation"])
        self.assertIn("--handlers-only", commands["Eight synthetic hook events"])

    def test_reports_remove_home_release_and_scratch_prefixes(self):
        self.runner.log(f"{check_local.ROOT} {Path.home()} {self.base}")
        self.assertEqual(self.log.getvalue(), "<release> <home> <temp>\n")

    def test_timed_out_subprocess_fails(self):
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired(["a"], 5)):
            self.assertFalse(self.runner.run("timeout", ["a"]))
        self.assertEqual(self.runner.failures, ["timeout"])

    def test_checker_isolates_history_and_disables_downloads(self):
        with patch.dict(os.environ, {"UNDOCORE_HOME": "example", "GIT_WORK_TREE": "outer",
                                     "PYTHONPATH": "example", "PYTHONOPTIMIZE": "1"}):
            env = check_local.Checks(self.base, None).env
        self.assertEqual(Path(env["UNDOCORE_HOME"]), self.base / "state")
        for key in ("PYTHONPATH", "GIT_WORK_TREE", "PYTHONOPTIMIZE"):
            self.assertNotIn(key, env)
        self.assertEqual(env["PIP_NO_INDEX"], "1")
        self.assertEqual(env["PYTHON_MANAGER_AUTOMATIC_INSTALL"], "false")

    def test_packaged_report_requires_every_core_pass(self):
        required = windows_check.REQUIRED_CHECKS
        self.assertIn("Bundled portable recovery", required)
        self.assertIn("Offline wheel installation", required)
        self.assertIn("Terminal dashboard", required)
        lines = ["PASS  " + name for name in sorted(required)]
        lines += ["UNAVAILABLE  Playwright webkit", "RESULT  PARTIAL — optional browser missing"]
        windows_check.validate_packaged_report("\n".join(lines))
        for name in required:
            with self.subTest(name=name), self.assertRaisesRegex(AssertionError, "missing"):
                report = "\n".join(lines).replace("PASS  " + name + "\n", "UNAVAILABLE  " + name + "\n")
                windows_check.validate_packaged_report(report)

    def test_packaged_report_rejects_failed_or_unfinished_results(self):
        passes = ["PASS  " + name for name in windows_check.REQUIRED_CHECKS]
        success = "RESULT  Selected local checks passed."
        windows_check.validate_packaged_report("\n".join(passes + [success]))
        for ending in ([], ["RESULT  FAILED — client"], [success, success], [success, "truncated"],
                       ["FAIL  unexpected test", success], ["PASS  Terminal dashboard", success],
                       ["UNAVAILABLE  Terminal dashboard (not installed)", success]):
            with self.subTest(ending=ending), self.assertRaises(AssertionError):
                windows_check.validate_packaged_report("\n".join(passes + ending))

    def test_recovery_fixture_using_direct_python_cli(self):
        launcher = [sys.executable, str(check_local.ROOT / "run_undocore.py")]
        windows_check.exercise(self.base, launcher)

    def test_capture_probe_reports_fields_and_verifies_bytes(self):
        with redirect_stdout(self.log):
            windows_check.capture_probe(self.base)
        self.assertIn("Path and handle differences", self.log.getvalue())
        self.assertIn("Read the exact bytes", self.log.getvalue())
        self.assertNotIn(str(self.base), self.log.getvalue())

    def test_optional_browser_must_launch_before_project_creation(self):
        driver = MagicMock()
        launch = driver.return_value.__enter__.return_value.firefox.launch
        launch.side_effect = RuntimeError("Executable doesn't exist")
        api = SimpleNamespace(Error=RuntimeError, sync_playwright=driver)
        with patch.dict(sys.modules, {"playwright": MagicMock(), "playwright.sync_api": api}), \
                patch.object(sys, "argv", ["browser_check.py", "firefox", "--if-available"]), \
                patch.object(browser_check, "check") as check:
            with self.assertRaises(SystemExit) as result:
                browser_check.main()
            self.assertEqual(result.exception.code, 77)
            check.assert_not_called()
            launch.side_effect = None
            check.side_effect = RuntimeError("Executable doesn't exist in fixture")
            with self.assertRaisesRegex(RuntimeError, "fixture"):
                browser_check.main()

    def test_required_browser_missing_fails(self):
        driver = MagicMock()
        launch = driver.return_value.__enter__.return_value.webkit.launch
        launch.side_effect = RuntimeError("Executable doesn't exist")
        api = SimpleNamespace(Error=RuntimeError, sync_playwright=driver)
        with patch.dict(sys.modules, {"playwright": MagicMock(), "playwright.sync_api": api}), \
                patch.object(sys, "argv", ["browser_check.py", "webkit"]), \
                self.assertRaisesRegex(RuntimeError, "Executable"):
            browser_check.main()
