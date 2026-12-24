"""Exercise the same workers used by the native app, without requiring a display."""
import os
import shutil
import subprocess
import sys
import threading
import time
from contextlib import closing
from unittest import skipUnless
from unittest.mock import Mock, patch

from undocore import live
from undocore.demo import demo, GATE
from undocore.health import verify
from undocore.replay import Cancelled
from undocore.storage import Problem
from test_history import Case


class ProjectTests(Case):
    def test_invalid_history_limit_leaves_preview_retryable(self):
        self.source("example.py", "print(1)")
        preview = live.inspect_project(self.root)
        with patch.dict(os.environ, {"UNDOCORE_MAX_HISTORY_MIB": "0"}):
            with self.assertRaisesRegex(Problem, "UNDOCORE_MAX_HISTORY_MIB"):
                live.initialize(preview)
        self.assertFalse(preview.workspace.database.parent.exists())
        with patch.dict(os.environ, {"UNDOCORE_MAX_HISTORY_MIB": "5"}):
            reopened = live.inspect_project(self.root)
            self.assertEqual(reopened, preview)
            ws = live.initialize(reopened)
            with closing(ws.reader()) as store:
                self.assertEqual(store.ids(), [1])
                self.assertEqual(store.blob(store.get(1)["example.py"][0]), b"print(1)")

    def test_invalid_history_limit_preserves_existing_database(self):
        self.source("example.py", "print(2)")
        ws = live.initialize(live.inspect_project(self.root))
        original = ws.database.read_bytes()
        with patch.dict(os.environ, {"UNDOCORE_MAX_HISTORY_MIB": "-1"}):
            with self.assertRaisesRegex(Problem, "UNDOCORE_MAX_HISTORY_MIB"):
                live.inspect_project(self.root)
        self.assertEqual(ws.database.read_bytes(), original)
        self.assertEqual(live.inspect_project(self.root), ws)

    def test_prior_empty_history_requires_explicit_initialization(self):
        self.source("main.py", "first baseline")
        ws = live.inspect_project(self.root).workspace
        ws.database.parent.mkdir(parents=True)
        ws.database.touch()
        with self.assertRaisesRegex(Problem, "empty or incomplete"):
            live.inspect_project(self.root)
        self.assertEqual(ws.database.stat().st_size, 0)
        self.assertEqual(self.cli("init", "--plain")[0], 0)
        self.assertEqual(live.inspect_project(self.root), ws)
        with closing(ws.reader()) as store:
            self.assertEqual(store.ids(), [1])
            self.assertEqual(store.blob(store.get(1)["main.py"][0]), b"first baseline")

    def test_preview_no_writes_until_approved(self):
        self.source("main.py", "print(42)")
        for path in (".env", ".codex/hooks.json", ".claude/settings.local.json"):
            self.source(path, "ignored")
        preview = live.inspect_project(self.root)
        self.assertEqual(preview.paths, ("main.py",))
        self.assertEqual(preview.size, 9)
        self.assertEqual(preview.workspace.mode, "plain")
        self.assertFalse(preview.workspace.database.exists())
        ws = live.initialize(preview)
        self.assertEqual(live.inspect_project(self.root), ws)
        self.assertEqual(live.snapshot(ws), (1, False))

    def test_new_path_requires_new_preview(self):
        preview = live.inspect_project(self.root)
        self.source("new", "extra")
        with self.assertRaisesRegex(Problem, "selection changed"):
            live.initialize(preview)
        self.assertFalse(preview.workspace.database.exists())

    def test_second_selection_guard_before_capture(self):
        preview = live.inspect_project(self.root)
        self.source("new", "extra")
        with patch("undocore.live.inventory", return_value={}), self.assertRaisesRegex(Problem, "Review"):
            live.initialize(preview)
        with closing(preview.workspace.connect()) as store:
            self.assertEqual(store.ids(), [])
            self.assertEqual(store.db.execute("SELECT COUNT(*) FROM blobs").fetchone()[0], 0)

    @skipUnless(shutil.which("git"), "Git required")
    def test_open_subfolder_respects_git_ignore(self):
        subprocess.run(["git", "init", "-q"], check=True, cwd=self.root)
        self.source(".gitignore", "private\n")
        self.source("private", "excluded")
        self.source("src/app", "ok")
        preview = live.inspect_project(self.root / "src")
        self.assertEqual(preview.workspace, live.Workspace(self.root, "git"))
        self.assertEqual(preview.paths, (".gitignore", "src/app"))
        self.assertEqual(live.inspect_project(self.root).workspace, live.initialize(preview))

    def test_reader_detects_project_mode_change(self):
        ws = live.initialize(live.inspect_project(self.root))
        with self.assertRaisesRegex(Problem, "Reopen"):
            live.timeline(live.Workspace(ws.root, "git"))
        with closing(ws.reader()) as store:
            self.assertEqual(store.db.execute("PRAGMA query_only").fetchone()[0], 1)

    def test_commands_no_implicit_shell(self):
        self.assertEqual(live.command_args(r'"C:\Python 3\python.exe" "a b.py" c:\here\test -v', windows=True),
                         [r'C:\Python 3\python.exe', 'a b.py', r'c:\here\test', '-v'])
        self.assertEqual(live.command_args(r"""@python 'a b' "a#b" && echo $HOME escaped\ space""", windows=False),
                         ["@python", "a b", "a#b", "&&", "echo", "$HOME", "escaped space"])
        for text in ["", "  ", '""', 'abc "def', "abc\nx", "bad\x00cmd"]:
            with self.subTest(text=text), self.assertRaises(Problem):
                live.command_args(text)

    def test_cli_dashboard_options_and_optional_tk(self):
        module = Mock()
        module.launch.return_value = 0
        with patch.dict(sys.modules, {"undocore.desktop": module}):
            for action in ("ui", "dashboard"):
                for flag in ("--demo", "--pick"):
                    self.assertEqual(self.cli(action, flag)[0], 0)
                    self.assertEqual(module.launch.call_args.kwargs,
                                     {"example": flag == "--demo", "pick": flag == "--pick"})
        with patch.dict(sys.modules, {"undocore.desktop": None}):
            with self.assertRaisesRegex(Problem, "Tk support"):
                self.cli("dashboard")


class HistoryTests(Case):
    def test_demo_details_and_verified_copy(self):
        game, _, _ = demo()
        ws = live.inspect_project(game)
        state = live.timeline(ws)
        self.assertEqual((state.initial(), state.pinned, state.planned, state.tested), (5, 1, 7, 7))
        self.assertEqual(state.target(5), 4)
        self.assertEqual(state.target(2), 2)
        diff, output = live.detail(ws, 1, 5)
        self.assertIn("-    return stars >= cost", diff)
        self.assertIn("AssertionError", output)
        self.assertIn("Baseline", live.detail(ws, 1, 1)[0])
        self.assertIn("passed", live.detail(ws, 1, 4)[1])
        path = live.recover(state, 4)
        self.assertEqual((path / "gate.py").read_text(), GATE)
        self.assertFalse((path / "test_gate.py").exists())
        self.assertNotEqual((game / "gate.py").read_text(), GATE)

    def test_snapshot_race_and_stop_flush(self):
        self.source("x", "one")
        ws = live.initialize(live.inspect_project(self.root))
        stop = threading.Event()
        timeout = threading.Timer(5, stop.set)
        timeout.start()
        self.addCleanup(timeout.cancel)
        seen = []

        def trigger(point, created):
            seen.append((point, created))
            if point == 1:
                self.source("x", "two")
                with closing(ws.connect()) as hook:
                    self.assertEqual(hook.capture("Codex · PostToolUse")[:2], (2, True))
            else:
                self.source("x", "three")
                stop.set()

        result = live.monitor(ws, stop, trigger, interval=.05, settle=0)
        self.assertEqual(seen, [(1, False), (2, False)])
        self.assertEqual(result, (3, True))
        self.assertIn("Codex", live.timeline(ws).points[1].label)

    def test_page_navigation_and_unchecked_checkpoint(self):
        store = self.store()
        for n in range(105):
            self.source("v", str(n))
            store.capture("edit")
        ws = live.inspect_project(self.root)
        latest = live.timeline(ws, page=-10)
        self.assertEqual((latest.page, latest.total, latest.initial()), (0, 105, 105))
        previous = live.timeline(ws, page=90)
        self.assertEqual([p.id for p in previous.points], [5, 4, 3, 2, 1])
        self.assertIsNone(previous.target(4))
        self.assertIn("No result", live.detail(ws, None, 4)[1])
        with self.assertRaises(Problem):
            live.recover(previous, 4)
        with self.assertRaisesRegex(Problem, "unavailable"):
            live.timeline(ws, 9999)

    def test_click_bound_to_visible_pass_when_new_run_finishes(self):
        self.source("v", "old")
        ws = live.initialize(live.inspect_project(self.root))
        self.source("v", "new")
        live.snapshot(ws)
        self.source("test v.py", "from pathlib import Path\nassert Path('v').read_text() == 'old'")
        ev = threading.Event()
        live.run_checks(ws, '@python "test v.py"', "test v.py", [1, 2], None, ev)
        state = live.timeline(ws)
        self.assertEqual(state.target(2), 1)
        live.run_checks(ws, '@python -c "pass"', "", None, None, ev)
        newest = live.timeline(ws)
        self.assertEqual(newest.target(3), 3)
        self.assertIsNone(newest.target(2))
        self.assertEqual(live.timeline(ws, 1).passes, (1,))
        self.assertEqual((live.recover(state, 1) / "v").read_text(), "old")
        with self.assertRaises(Problem):
            live.recover(state, 2)

    def test_cancellation_between_points_keeps_complete_results(self):
        self.source("v", "1")
        ws = live.initialize(live.inspect_project(self.root))
        self.source("v", "2")
        live.snapshot(ws)
        stop = threading.Event()
        with self.assertRaises(Cancelled):
            live.run_checks(ws, "@python -c pass", "", [1, 2], lambda *_: stop.set(), stop)
        view = live.timeline(ws)
        self.assertEqual((view.passes, view.tested, view.planned), ((1,), 1, 2))
        with closing(ws.connect()) as store:
            self.assertEqual(verify(store)["incomplete_runs"], 1)

    def test_stop_terminates_active_check_without_recording_false_result(self):
        self.source("slow.py", "import time\ntime.sleep(40)")
        ws = live.initialize(live.inspect_project(self.root))
        stop = threading.Event()
        timer = threading.Timer(.5, stop.set)
        start = time.monotonic()
        timer.start()
        self.addCleanup(timer.cancel)
        with self.assertRaises(Cancelled):
            live.run_checks(ws, "@python slow.py", "", [1], None, stop)
        self.assertLess(time.monotonic()-start, 15)
        self.assertEqual(live.timeline(ws).tested, 0)
        self.assertFalse(list(ws.database.parent.glob("lg-*")))

    def test_diff_truncation(self):
        ws = live.initialize(live.inspect_project(self.root))
        for name in range(18):
            self.source(str(name), "ok")
        live.snapshot(ws)
        text, _ = live.detail(ws, None, 2)
        self.assertIn("undocore diff 1 2", text)
        self.assertEqual(text.count("ADDED"), 15)

    def test_watch_and_test_freezes_pins_and_detects_regression(self):
        self.source("v", "good")
        self.source("check.py", "from pathlib import Path\nassert Path('v').read_text() == 'good'")
        ws = live.initialize(live.inspect_project(self.root))
        stop = threading.Event()
        timer = threading.Timer(8, stop.set)
        timer.start()
        self.addCleanup(timer.cancel)
        results = []

        def tested(row):
            results.append((row["run"], row["point"], row["status"]))
            if len(results) == 1:
                self.source("v", "broken")
                self.source("check.py", "pass")
            else:
                stop.set()

        live.monitor(ws, stop, lambda *_: None, interval=.05, settle=0, command="@python check.py",
                     overlay="check.py", tested=tested)
        self.assertEqual(results, [(1, 1, "pass"), (1, 2, "fail")])
        state = live.timeline(ws)
        self.assertEqual((state.initial(), state.target(2)), (2, 1))
        self.assertEqual((live.recover(state, 1) / "v").read_text(), "good")
        self.assertEqual((self.root / "v").read_text(), "broken")

    def test_stop_automatic_test_flushes_pending_change(self):
        self.source("slow.py", "import time\ntime.sleep(40)")
        ws = live.initialize(live.inspect_project(self.root))
        stop = threading.Event()
        def request_stop():
            self.source("extra", "pending")
            stop.set()

        timer = threading.Timer(.5, request_stop)
        timer.start()
        self.addCleanup(timer.cancel)
        self.assertEqual(live.monitor(ws, stop, lambda *_: None, command="@python slow.py"), (2, True))
        self.assertEqual(live.timeline(ws).tested, 0)
        self.assertIn("extra", live.detail(ws, None, 2)[0])

    @skipUnless(shutil.which("git"), "Git required")
    def test_plain_watch_stops_on_git_init_before_new_ignored_file(self):
        self.source("app", "first")
        ws = live.initialize(live.inspect_project(self.root))
        stop = threading.Event()
        def convert(*_):
            subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
            self.source(".gitignore", "local.txt\n")
            self.source("local.txt", "private")
        timer = threading.Timer(5, stop.set)
        timer.start()
        self.addCleanup(timer.cancel)
        with self.assertRaisesRegex(Problem, "New Git"):
            live.monitor(ws, stop, convert, interval=.05, settle=0)
        with self.assertRaisesRegex(Problem, "New Git"):
            live.snapshot(ws)
        self.assertEqual(live.timeline(ws).total, 1)
        self.assertEqual(self.cli("init")[0], 0)
        git = live.inspect_project(self.root)
        self.assertEqual(git.mode, "git")
        with closing(git.reader()) as store:
            self.assertNotIn("local.txt", store.get(2))

    def test_run_callback_observes_committed_plan_before_tests(self):
        ws = live.initialize(live.inspect_project(self.root))
        observations = []
        def started(run):
            state = live.timeline(ws, run)
            observations.append((run, state.tested, state.planned))
        live.run_checks(ws, "@python -c pass", "", [1], None, threading.Event(), on_start=started)
        self.assertEqual(observations, [(1, 0, 1)])
        self.assertEqual(live.timeline(ws).passes, (1,))

    def test_demo_inside_history_under_parent_git_workspace(self):
        (self.root / ".git").mkdir()
        self.source("unrelated", "do not capture")
        with patch.dict(os.environ, {"UNDOCORE_HOME": str(self.root / "local-state")}):
            game, _, _ = demo()
            ws = live.inspect_project(game)
            self.assertEqual((ws.root, ws.mode), (game, "plain"))
            self.assertEqual(live.timeline(ws).target(5), 4)
            with closing(ws.reader()) as store:
                self.assertEqual(set(store.get(1)), {"gate.py"})
            (game / ".git").mkdir()
            with self.assertRaisesRegex(Problem, "New Git"):
                live.snapshot(ws)
