"""Replay lifecycle and platform behavior in disposable local projects."""

import os
import subprocess
import threading
import time
from pathlib import PureWindowsPath
from unittest.mock import patch

from undocore import replay
from test_history import Case


class ProcessTests(Case):
    def setUp(self):
        super().setUp()
        self.history = self.store()
        self.history.capture("initial")

    def run_check(self, script, **kwargs):
        return replay.execute(self.history, [1], ["@python", "-c", script], **kwargs)["results"][0]

    def assert_no_result(self):
        self.assertEqual(list(self.history.db.execute("SELECT * FROM results")), [])
        self.assertFalse(list(self.history.folder.glob("lg-*")))

    def test_stop_during_workspace_copy_never_starts_command(self):
        stop = threading.Event()
        write = self.history.write_tree

        def copy_and_stop(*args):
            write(*args)
            stop.set()

        with patch.object(self.history, "write_tree", copy_and_stop), patch("subprocess.Popen") as start:
            with self.assertRaises(replay.Cancelled):
                self.run_check("pass", cancel=stop)
            start.assert_not_called()
        self.assert_no_result()

    def test_stop_during_final_wait_cannot_publish_a_pass(self):
        stop = threading.Event()
        wait = replay._wait

        def finish_and_stop(*args):
            code = wait(*args)
            stop.set()
            return code

        with patch.object(replay, "_wait", finish_and_stop), self.assertRaises(replay.Cancelled):
            self.run_check("pass", cancel=stop)
        self.assert_no_result()

    def test_output_pipe_closed_and_child_reaped_on_cancellation(self):
        stop = threading.Event()
        started = []
        popen = subprocess.Popen

        def start(*args, **kwargs):
            proc = popen(*args, **kwargs)
            if not started:
                started.append(proc)
                stop.set()
            return proc

        with patch("subprocess.Popen", start), self.assertRaises(replay.Cancelled):
            self.run_check("import time; time.sleep(30)", cancel=stop)
        self.assertIsNotNone(started[0].returncode)
        self.assertTrue(started[0].stdout.closed)
        self.assert_no_result()

    def test_inherited_output_pipe_needs_no_background_reader(self):
        # Model a descendant that retains a writable handle after the test exits.
        reader, writer = os.pipe()
        with os.fdopen(writer, "wb", buffering=0) as held, os.fdopen(reader, "rb", buffering=0) as stream:
            before = set(threading.enumerate())
            held.write(b"finished")
            tail = replay.OutputTail(stream)
            detail = tail.finish("Exit 0")
            self.assertIn("finished", detail)
            self.assertIn("output stream still open", detail)
            self.assertEqual(set(threading.enumerate()) - before, set())
            held.close()
            self.assertNotIn("stream still open", tail.finish("Exit 0"))

    def test_continuous_output_cannot_starve_timeout(self):
        start = time.monotonic()
        row = self.run_check("import os\nwhile True: os.write(1, b'x' * 32768)", timeout=.4)
        self.assertEqual(row["status"], "timeout")
        self.assertIn("Timed out", row["detail"])
        self.assertLess(time.monotonic() - start, 15)
        self.assertFalse(list(self.history.folder.glob("lg-*")))

    def test_non_utf8_output_stays_in_byte_budget_across_repeats(self):
        row = self.run_check("import os; os.write(2, bytes([255])*40000 + b'END')", repeat=3)
        self.assertEqual(row["status"], "pass")
        self.assertEqual(row["detail"].count("END"), 3)
        self.assertLessEqual(len(row["detail"].encode()), replay.LOG_BYTES)
        self.assertEqual(self.history.db.execute("SELECT detail FROM results").fetchone()[0], row["detail"])

    def test_windows_explicit_paths_resolve_against_temporary_copy(self):
        work = PureWindowsPath(r"C:\temp\saved copy")
        for name in (r".\local.exe", r"tools\test runner.exe", "tools/test.exe"):
            self.assertEqual(PureWindowsPath(replay._windows_executable(name, work)), work / name)
        for name in ("python", r"D:\Elsewhere\run.exe", r"\\server\tools\run.exe"):
            self.assertEqual(replay._windows_executable(name, work), name)

    def test_windows_rooted_and_drive_relative_programs_use_replay_volume(self):
        work = PureWindowsPath(r"C:\temp\saved copy")
        for name in (r"\tools\run.exe", "/tools/run.exe"):
            self.assertEqual(PureWindowsPath(replay._windows_executable(name, work)),
                             PureWindowsPath(r"C:\tools\run.exe"))
        self.assertEqual(PureWindowsPath(replay._windows_executable(r"c:tools\run.exe", work)),
                         work / "tools" / "run.exe")
        with self.assertRaisesRegex(OSError, "drive-relative"):
            replay._windows_executable(r"D:tools\run.exe", work)

    def test_signal_and_windows_fatal_exit_are_errors(self):
        for code in (-9, 0xC0000005, 0xC000013A):
            self.assertEqual(replay._status(code, None), "error")
        self.assertEqual(replay._status(0, 1), "pass")
        self.assertEqual(replay._status(5, None), "fail")
        self.assertEqual(replay._status(5, 1), "error")
