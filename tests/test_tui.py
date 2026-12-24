"""Exercise terminal actions in disposable histories, including a real POSIX terminal."""
import json
import os
import re
import subprocess
import sys
import time
import unittest
from contextlib import closing
from pathlib import Path

from undocore import live
from undocore.console import clean, width
from undocore.demo import GATE, demo
from undocore.storage import Problem
from undocore.terminal_view import render
from undocore.tui import Dashboard
from test_history import Case


ROOT = Path(__file__).resolve().parents[1]
ANSI = re.compile(r"\x1b\[[0-9;]*m")


class TerminalTests(Case):
    def ui(self, game=None, **options):
        app = Dashboard(live.Workspace(game or self.root, "plain"), **options)
        self.addCleanup(app.close)
        return app

    def wait(self, app, ready=None):
        until = time.monotonic()+15
        while time.monotonic() < until:
            app.poll()
            if (ready() if ready else not app.job):
                self.assertFalse(app.error, app.notice)
                return
            time.sleep(.02)
        self.fail(f"Timed out waiting for {app.job}: {app.notice}")

    def test_responsive_layout_and_fallbacks(self):
        game, _, _ = demo()
        app = self.ui(game, example=True)
        for columns, rows in [(42, 12), (56, 19), (79, 24), (90, 29), (131, 33), (200, 60)]:
            for color, ascii_only in [(True, False), (False, False), (False, True)]:
                lines = render(app, columns, rows, color=color, ascii_only=ascii_only)
                self.assertEqual(len(lines), rows)
                self.assertEqual([width(ANSI.sub("", line)) for line in lines], [columns]*rows)
                text = "\n".join(ANSI.sub("", line) for line in lines)
                if not color:
                    self.assertNotIn("\x1b", "".join(lines))
                if ascii_only:
                    self.assertTrue(text.isascii())
                if columns >= 56:
                    self.assertIn("Recover #4", text)
                    self.assertIn("return stars > cost", text)
                    self.assertIn("return stars >= cost", text)
                    for i in range(1, 8):
                        if columns >= 79:
                            self.assertIn(f"#{i}", ANSI.sub("", lines[3 if rows < 29 else 6]))
                else:
                    self.assertIn("Resize", text)
        app.key("?")
        self.assertIn("Keyboard shortcuts", "\n".join(render(app, 100, 25, False)))
        app.key("esc")
        self.assertFalse(app.help)

    def test_recovery_is_confirmed_and_selection_scoped(self):
        game, expected, _ = demo()
        app = self.ui(game)
        self.assertEqual((app.point.id, app.target), (5, 4))
        app.key("r")
        app.key("n")
        self.assertFalse(app.recovered)
        app.key("left")
        app.key("j")
        self.assertEqual((app.point.id, app.target), (3, 3))
        app.key("right")
        app.key("up")
        app.key("\t")
        self.assertIn("exactly 10 stars", "\n".join(render(app, 140, 35, False)))
        original = (game/"gate.py").read_bytes()
        for _ in range(2):
            app.key("r")
            app.key("Y")
            self.wait(app)
        a, b = app.recovered
        self.assertNotEqual(a, b)
        for returned in (a, b):
            self.assertEqual((returned/"gate.py").read_bytes(), (expected/"gate.py").read_bytes())
            self.assertEqual(returned.parent, game.parent)
        self.assertEqual((game/"gate.py").read_bytes(), original)

    def test_no_command_is_replayed_implicitly(self):
        game, _, _ = demo()
        app = self.ui(game)
        for key in ("p", "t"):
            app.key(key)
            self.assertIsNone(app.confirm)
            self.assertIsNone(app.job)
            self.assertIn("Supply a test", app.notice)
        self.assertEqual(live.timeline(app.workspace).runs, (1,))

    def test_on_demand_check_replay_and_run_selection(self):
        game, _, _ = demo()
        app = self.ui(game, command=["@python", "test_gate.py"], overlay=["test_gate.py"])
        (game/"gate.py").write_text(GATE, encoding="utf8")
        app.key("t")
        app.key("y")
        self.wait(app)
        self.assertEqual((app.state.run, app.point.status, app.target), (2, "pass", 8))
        app.key("p")
        app.key("y")
        self.wait(app)
        self.assertEqual((app.state.run, app.point.id, app.target), (3, 5, 4))
        app.key("home")
        self.assertEqual(app.target, 8)
        app.key(",")
        app.key("end")
        self.assertEqual(app.state.run, 2)
        self.assertIsNone(app.target)
        app.key("r")
        self.assertIsNone(app.confirm)
        app.key(".")
        self.assertEqual(app.state.run, 3)
        app.key("l")
        self.assertIsNone(app.run)

    def test_cancel_running_test(self):
        self.source("a.txt", "1")
        self.cli("init", "--plain")
        app = self.ui(command=["@python", "-c", "import time;time.sleep(30)"])
        app.key("t")
        app.key("y")
        self.wait(app, lambda: app.state.run is not None)
        app.key("esc")
        self.wait(app)
        self.assertEqual(app.state.tested, 0)
        self.assertIsNone(app.target)

    def test_snapshot_watcher_and_final_flush(self):
        self.source("a.txt", "first")
        self.cli("init", "--plain")
        app = self.ui()
        self.assertFalse(app.watching)
        self.source("a.txt", "second")
        app.key("s")
        app.key("y")
        self.wait(app)
        self.assertEqual(app.point.id, 2)
        app.key("w")
        app.key("y")
        self.assertTrue(app.watching)
        self.source("a.txt", "pending")
        app.key("w")
        self.wait(app, lambda: not app.watching)
        self.assertEqual(app.point.id, 3)
        with closing(app.workspace.reader()) as store:
            self.assertEqual(store.blob(store.get(3)["a.txt"][0]), b"pending")

    def test_paging_and_external_capture(self):
        with closing(self.store()) as store:
            for n in range(101):
                self.source("a.txt", str(n))
                store.capture("Large history")
        app = self.ui()
        app.key("[")
        self.assertEqual(app.point.id, 1)
        app.key("]")
        self.assertEqual(app.point.id, 101)
        self.source("a.txt", "next")
        self.cli("snap", "external")
        app.refresh()
        self.assertEqual(app.point.id, 102)
        app.key("end")
        self.assertEqual(app.point.id, 3)

    def test_safe_labels_and_wide_text(self):
        self.assertEqual(clean("a\x1b[2J\r\nb\u202ec"), "a [2J  b c")
        self.assertEqual(width("名字"), 4)
        self.source("x", "a")
        self.cli("init", "--plain")
        self.source("x", "\x1b]0;fake title\x07")
        self.cli("snap", "名字"*30 + "\x1b[2J")
        app = self.ui()
        lines = render(app, 105, 24, False)
        self.assertEqual({width(line) for line in lines}, {105})
        self.assertNotIn("\x1b", "".join(lines))
        self.assertNotIn("\x1b", self.cli("tui", "--once")[1])

    def test_pipe_and_json_compatibility(self):
        self.source("a.txt", "test")
        self.cli("init", "--plain")
        for action in ("tui", "timeline"):
            code, output = self.cli(action)
            self.assertEqual(code, 0)
            self.assertIn("Baseline", output)
            self.assertNotIn("\x1b", output)
        for action in ("log", "status"):
            code, text = self.cli(action, "--json")
            self.assertEqual(code, 0)
            self.assertTrue(json.loads(text))
            self.assertNotIn("\x1b", text)
            self.assertNotIn("\x1b", self.cli(action)[1])

    def test_invalid_run_and_no_history_do_not_write(self):
        with self.assertRaises(Problem):
            self.cli("tui")
        self.assertFalse(live.Workspace(self.root, "plain").database.exists())
        self.source("x", "x")
        self.cli("init", "--plain")
        with self.assertRaisesRegex(Problem, "unavailable"):
            self.cli("tui", "--run", "999")

    @unittest.skipUnless(os.name == "posix", "POSIX terminal only")
    def test_pty_navigation_restores_terminal(self):
        import pty
        import select
        import termios

        master, slave = pty.openpty()
        self.addCleanup(os.close, slave)
        self.addCleanup(os.close, master)
        before = termios.tcgetattr(slave)
        env = {**os.environ, "COLUMNS": "132", "LINES": "33", "TERM": "xterm-256color",
               "PYTHONUTF8": "1", "NO_COLOR": ""}
        proc = subprocess.Popen([sys.executable, str(ROOT/"run_undocore.py"), "tui", "--demo"],
                                env=env, cwd=self.area, stdin=slave, stdout=slave, stderr=slave)

        def until(marker):
            stream = bytearray()
            deadline = time.monotonic()+12
            while marker not in stream:
                if time.monotonic() > deadline or not select.select([master], [], [], .1)[0]:
                    if time.monotonic() > deadline or proc.poll() is not None:
                        self.fail(f"Missing {marker!r}, output {stream[-350:]!r}")
                    continue
                stream.extend(os.read(master, 65536))
            return stream

        try:
            self.assertIn(b"\x1b[?1049h", until(b"Recover #4"))
            os.write(master, b"\t")
            until(b"exactly 10 stars")
            os.write(master, b"\x1b[B")
            until(b"Tune the unlock cost")
            os.write(master, b"?")
            until(b"Keyboard shortcuts")
            os.write(master, b"q")
            until(b"\x1b[?1049l")
            self.assertEqual(proc.wait(timeout=5), 0)
            self.assertEqual(before, termios.tcgetattr(slave))
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
