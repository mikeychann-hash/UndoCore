"""Regression tests for recovery, interrupted operations and reproducible replays."""
from __future__ import annotations

import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from test_history import Case

from undocore import storage
from undocore.__main__ import entry
from undocore.health import status, verify
from undocore.replay import execute, last_passing, saved_tests, watch
from undocore.report import describe, report
from undocore.storage import Changing, Problem, Store, project


class Recover(Case):
    def test_dry_run_never_initializes(self):
        self.source(".env", "x")
        self.source("app", "ok")
        result = self.cli("init", "--plain", "--dry-run", "--json")
        self.assertEqual(json.loads(result[1])["included"], ["app"])
        self.assertFalse((self.area / "history").exists())

    def test_status_detects_exact_delta_without_new_checkpoint(self):
        keep = self.source("keep", "one")
        self.source("remove", "delete")
        store = self.store()
        store.capture("one")
        self.assertFalse(status(store)["dirty"])
        keep.write_text("two")
        self.source("new", "created")
        (self.root / "remove").unlink()
        info = json.loads(self.cli("status", "--json")[1])
        self.assertEqual(info["modified"], ["keep"])
        self.assertEqual(info["added"], ["new"])
        self.assertEqual(info["deleted"], ["remove"])
        self.assertEqual(store.ids(), [1])

    def test_selective_restore(self):
        store = self.store()
        for name in ("src/x", "src/y", "src2/y", "docs/a", "docs/b"):
            self.source(name, name)
        store.capture("tree")
        dest = self.area / "recovery"
        self.cli("restore", "1", "--to", str(dest), "--path", "src", "--path", "docs/a")
        names = {p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()}
        self.assertEqual(names, {"src/x", "src/y", "docs/a"})

    def test_missing_selection_leaves_nothing(self):
        store = self.store()
        self.source("x", "yes")
        store.capture("first")
        dest = self.area / "new"
        with self.assertRaises(Problem):
            store.restore(1, dest, selected=["x", "missing"])
        self.assertFalse(dest.exists())

    def test_conflicting_restore_never_overwrites(self):
        store = self.store()
        self.source("x", "initial")
        store.capture("first")
        copy = self.area / "already"
        copy.write_text("keep this")
        with self.assertRaises(Problem):
            store.restore(1, copy)
        self.assertEqual(copy.read_text(), "keep this")

    def test_verify_bad_manifest(self):
        store = self.store()
        self.source("app", "ok")
        store.capture("first")
        with store.db:
            store.db.execute("UPDATE points SET manifest='{}'")
        with self.assertRaisesRegex(Problem, "manifest"):
            verify(store)
        with self.assertRaisesRegex(Problem, "manifest"):
            store.restore(1)

    def test_verify_missing_blob(self):
        store = self.store()
        self.source("app", "ok")
        store.capture("first")
        with store.db:
            store.db.execute("DELETE FROM blobs")
        with self.assertRaisesRegex(Problem, "Missing file data"):
            verify(store)

    def test_verified_backup_after_workspace_removed(self):
        store = self.store()
        self.source("game", "one")
        store.capture("first")
        self.source("game", "two")
        store.capture("second")
        self.source("t.py", "assert open('game').read() == 'one'")
        execute(store, store.ids(), ["@python", "t.py"], overlay=["t.py"])
        db = self.area / "backup with spaces #1.db"
        self.cli("backup", str(db))
        store.close()
        shutil.rmtree(self.root)
        shutil.rmtree(self.area / "history")
        output = self.cli("verify", "--json", "--backup", str(db))
        self.assertEqual(json.loads(output[1])["blobs"], 3)
        dest = self.area / "restored"
        self.cli("restore", "--last-pass", "1", "--backup", str(db), "--to", str(dest))
        self.assertEqual((dest / "game").read_text(), "one")
        self.assertFalse((dest / "t.py").exists())
        self.assertFalse(self.root.exists())

    def test_backup_outside_project_and_no_clobber(self):
        store = self.store()
        store.capture("first")
        with self.assertRaises(Problem):
            store.backup(self.root / "copy.db")
        path = store.backup(self.area / "copy.db")
        data = path.read_bytes()
        with self.assertRaises(FileExistsError):
            store.backup(path)
        self.assertEqual(path.read_bytes(), data)

    def test_not_a_backup(self):
        other = self.area / "other.db"
        sqlite3.connect(other).close()
        with self.assertRaises((Problem, sqlite3.Error)):
            Store.from_backup(other)

    def test_history_next_to_repo_keeps_old_versions(self):
        store = self.store()
        self.source("file", "v1")
        store.capture("first")
        with store.db:
            store.db.execute("DROP TABLE manifests")
            store.db.execute("DROP TABLE pins")
            store.db.execute("DELETE FROM settings WHERE name='legacy_through'")
        store.close()
        store = self.store()
        self.source("file", "v2")
        store.capture("second")
        self.assertEqual(verify(store)["legacy_manifests"], 1)
        self.assertEqual((store.restore(1) / "file").read_text(), "v1")

    def test_sibling_state_refused_inside_project(self):
        with patch.dict(os.environ, {"UNDOCORE_HOME": str(self.root / "state")}):
            with self.assertRaises(Problem):
                Store(self.root, "plain", create=True)

    def test_nested_git_refuses_plain(self):
        (self.root / ".git").mkdir()
        sub = self.root / "src"
        sub.mkdir()
        with self.assertRaises(Problem):
            project(sub, True)

    def test_directory_with_spaces_and_regional_names(self):
        store = self.store()
        self.source("docs/Δ game.txt", "v1")
        store.capture("base")
        self.source("docs/Δ game.txt", "v2")
        store.capture("edit")
        text = self.cli("diff", "1", "2", "--stat")[1]
        self.assertIn("Δ game.txt", text)
        self.assertNotIn("v2", text)

    def test_stable_snapshot_under_two_writers(self):
        self.store()
        self.source("x", "one state")
        barrier = threading.Barrier(2)
        from concurrent.futures import ThreadPoolExecutor

        def record():
            store = Store(self.root, "plain")
            try:
                barrier.wait(timeout=10)
                return store.capture("concurrent")[:2]
            finally:
                store.close()

        with ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(record) for _ in range(2)]
        self.assertCountEqual([j.result() for j in jobs], [(1, False), (1, True)])

    @unittest.skipUnless(os.name == "posix", "POSIX change time")
    def test_incremental_capture_unchanged_files(self):
        store = self.store()
        for n in range(25):
            self.source(f"file{n}", "before")
        store.capture("before")
        f = self.root / "file12"
        mt = f.stat().st_mtime_ns
        time.sleep(.02)
        self.source("file12", "edited")
        os.utime(f, ns=(mt, mt))
        with patch("undocore.storage.read_file", wraps=storage.read_file) as read:
            store.capture("after", incremental=True)
        self.assertEqual(read.call_count, 1)
        self.assertEqual((store.restore(2) / "file12").read_text(), "edited")

    def test_watch_retries_temporary_scan_race(self):
        store = self.store()
        real = store.scan
        err = [False]
        ev = threading.Event()
        timer = threading.Timer(5, ev.set)
        timer.start()
        self.addCleanup(timer.cancel)

        def scan():
            if err[0]:
                err[0] = False
                raise Changing("race")
            return real()

        def on_save(point, created):
            if point == 1:
                self.source("main", "v2")
                err[0] = True
            else:
                ev.set()

        with patch.object(store, "scan", side_effect=scan):
            watch(store, "save", .05, 1, on_save, stop=ev, max_wait=.1)
        self.assertEqual(store.ids(), [1, 2])

    def test_ctrl_c_flushes_pending_edits(self):
        store = self.store()
        store.capture("before")

        def stopped(*args, **kwargs):
            self.source("game", "pending")
            raise KeyboardInterrupt

        with patch("undocore.__main__.watch", stopped), redirect_stderr(io.StringIO()), self.assertRaises(KeyboardInterrupt):
            self.cli("watch")
        self.assertIn("game", store.get(2))


class ReplayAndReport(Case):
    def test_replay_archived_test_after_edit_and_delete(self):
        store = self.store()
        for version in ("1", "2"):
            self.source("value", version)
            store.capture(version)
        test = self.source("tests/case.py", "assert open('value').read() == '1'")
        args = ["--json", "--", "@python", "tests/case.py"]
        status_code, result = self.cli("replay", "--overlay", "tests", *args)
        self.assertEqual(status_code, 1)
        self.assertEqual(json.loads(result)["regressions"], [[1, 2]])
        for mode in ("edited", "removed"):
            if mode == "edited":
                test.write_text("pass")
            else:
                test.unlink()
            rerun = json.loads(self.cli("replay", "--pins-from", "1", *args)[1])
            self.assertEqual(rerun["regressions"], [[1, 2]])
            self.assertEqual(rerun["last_pass"], 1)
        self.assertEqual(verify(store)["runs"], 3)

    def test_overlay_replaces_old_test_only_in_copy(self):
        store = self.store()
        path = self.source("a.py", "raise SystemExit(1)")
        store.capture("before")
        path.write_text("pass")
        result = execute(store, [1], ["@python", "a.py"], overlay=["a.py"])
        self.assertEqual(result["last_pass"], 1)
        self.assertEqual(path.read_text(), "pass")
        self.assertEqual((store.restore(1) / "a.py").read_text(), "raise SystemExit(1)")

    def test_old_or_missing_pins_rejected(self):
        store = self.store()
        store.capture("base")
        self.source("test.py", "pass")
        execute(store, [1], ["@python", "test.py"], overlay=["test.py"])
        with store.db:
            store.db.execute("DELETE FROM pins")
        with self.assertRaises(Problem):
            saved_tests(store, 1)
        with self.assertRaises(Problem):
            verify(store)

    def test_last_pass_scoped_to_run_and_no_green(self):
        store = self.store()
        store.capture("base")
        self.source("a", "v1")
        store.capture("second")
        execute(store, [1], ["@python", "-c", "pass"])
        execute(store, [2], ["@python", "-c", "raise SystemExit(1)"])
        self.assertEqual(last_passing(store, 1), 1)
        for number in [2, 3]:
            with self.assertRaises(Problem):
                last_passing(store, number)

    def test_fail_exit_distinguishes_test_runner_issues(self):
        store = self.store()
        for code in (0, 5, 1, 0, 1):
            self.source("exit.py", f"raise SystemExit({code})")
            store.capture("version")
        result = execute(store, store.ids(), ["@python", "exit.py"], fail_exit=1)
        self.assertEqual(result["regressions"], [(4, 5)])
        self.assertEqual(result["results"][1]["status"], "error")
        self.assertEqual(result["last_pass"], 4)

    def test_cli_invalid_args(self):
        self.store().capture("first")
        with redirect_stderr(io.StringIO()):
            for args in [("restore",), ("restore", "-1"), ("diff", "oops", "2"),
                         ("replay",), ("check", "--"), ("restore", "1", "--last-pass", "1"),
                         ("replay", "--overlay", "a", "--pins-from", "1", "--", "tool"),
                         ("restore", "--backup", "a.db", "1")]:
                with self.assertRaises(SystemExit) as err:
                    self.cli(*args)
                self.assertEqual(err.exception.code, 2)

    def test_cli_out_of_range_handled_cleanly(self):
        self.store().capture("one")
        err = io.StringIO()
        with patch.object(sys, "argv", ["undocore", "-C", str(self.root), "restore", "2"]), redirect_stderr(err):
            self.assertEqual(entry(), 2)
        self.assertIn("does not exist", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())

    def test_invalid_runner_settings(self):
        store = self.store()
        store.capture("first")
        for opts in ({"repeat": 11}, {"timeout": 0}, {"timeout": float("nan")},
                     {"fail_exit": 0}, {"fail_exit": 256}, {"repeat": 0}):
            with self.assertRaises(Problem):
                execute(store, [1], ["@python", "-c", "pass"], **opts)
        self.assertEqual(verify(store)["runs"], 0)

    def test_interrupted_run_keeps_finished_results(self):
        store = self.store()
        store.capture("start")
        self.source("app", "a")
        store.capture("next")

        def stop(*args):
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            execute(store, [1, 2], ["@python", "-c", "pass"], notify=stop)
        self.assertEqual(verify(store)["incomplete_runs"], 1)
        self.assertEqual(last_passing(store, 1), 1)
        self.assertEqual(describe(store)["runs"][0]["planned"], 2)

    def test_report_summary_strips_content(self):
        store = self.store()
        store.capture("Private label")
        self.source("internal-module.py", "original content")
        store.capture("Other private label")
        self.source("pin-name.py", "private test")
        execute(store, [1, 2], ["@python", "-c", "print('sensitive text')"], overlay=["pin-name.py"])
        html = report(store, summary=True).read_text(encoding="utf8")
        for private in ["Private label", "internal-module", "original content", "Other private label",
                        "pin-name", "sensitive text", "@python", self.root.name]:
            self.assertNotIn(private, html)
        self.assertIn('"summary": true', html)

    def test_report_older_run(self):
        store = self.store()
        store.capture("point one")
        execute(store, [1], ["@python", "-c", "pass"])
        for i in range(4):
            self.source("app", str(i))
            store.capture("later")
        execute(store, [5], ["@python", "-c", "pass"])
        self.assertEqual(describe(store, limit=1)["points"][0]["id"], 5)
        old = describe(store, run=1, limit=1)
        self.assertEqual([p["id"] for p in old["points"]], [1])
        self.assertEqual([r["id"] for r in old["runs"]], [1])

    def test_bounded_output_preserves_final_message(self):
        store = self.store()
        store.capture("point")
        result = execute(store, [1], ["@python", "-c", "print('x'*1000000);print('finished')"], repeat=2)
        log = result["results"][0]["detail"]
        self.assertIn("Attempt 1", log)
        self.assertIn("Attempt 2", log)
        self.assertEqual(log.count("finished"), 2)
        self.assertLessEqual(len(log), 8192)

    def test_fast_invalidated_workspace(self):
        store = self.store()
        store.capture("one")
        self.root.rmdir()
        with self.assertRaises(Problem):
            store.capture("should fail")

    @unittest.skipUnless(shutil.which("git"), "Git required")
    def test_git_worktree_isolated(self):
        def git(*args):
            subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

        git("init", "-q")
        self.source("a", "base")
        git("add", "a")
        git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "base")
        second = self.area / "other"
        git("worktree", "add", "--detach", str(second))
        checkout, mode = project(second)
        with patch.dict(os.environ, {"GIT_DIR": str(self.root / ".git"), "GIT_WORK_TREE": str(self.root)}):
            store = Store(checkout, mode, create=True)
            self.addCleanup(store.close)
            (second / "x").write_text("local")
            store.capture("different")
            self.assertEqual(set(store.get(1)), {"a", "x"})
            self.assertFalse((self.root / "x").exists())


class ReleaseScenarios(Case):
    @unittest.skipUnless(shutil.which("git"), "Git required")
    def test_plain_project_adopts_git_history_explicitly(self):
        store = self.store()
        self.source("file", "original")
        store.capture("start")
        store.close()
        subprocess.run(["git", "init", "-q"], check=True, cwd=self.root)
        self.source(".gitignore", "local")
        self.source("local", "should be ignored")
        with self.assertRaises(Problem):
            self.cli("status")
        self.cli("init")
        other = Store(self.root, "git")
        self.addCleanup(other.close)
        self.assertEqual(other.ids(), [1, 2])
        self.assertNotIn("local", other.get(2))
        self.assertEqual(set(other.get(1)), {"file"})

    def test_long_history_window_and_restore(self):
        store = self.store()
        for point in range(1, 151):
            self.source("counter", str(point))
            store.capture(str(point))
        self.assertEqual(verify(store)["checkpoints"], 150)
        data = describe(store)
        self.assertEqual(data["points"][0]["id"], 51)
        self.assertIn("+51", data["points"][0]["changes"][0]["diff"])
        self.assertEqual((store.restore(41) / "counter").read_text(), "41")
        self.assertEqual((self.root / "counter").read_text(), "150")

    def test_invalid_version_tag_prevents_packaging(self):
        root = Path(__file__).resolve().parents[1]
        dest = self.area / "artifacts"
        proc = subprocess.run([sys.executable, str(root / "scripts/release.py"),
                               "--tag", "v0.0.0", "--output", str(dest)],
                              cwd=self.area, capture_output=True)
        self.assertEqual(proc.returncode, 2)
        self.assertFalse(dest.exists())

    def test_portable_build_is_repeatable(self):
        root = Path(__file__).resolve().parents[1]
        a, b = self.area / "a.pyz", self.area / "b.pyz"
        for path in (a, b):
            subprocess.run([sys.executable, str(root / "scripts/build_portable.py"), "--out", str(path)],
                           cwd=self.area, check=True, capture_output=True)
        self.assertEqual(a.read_bytes(), b.read_bytes())
