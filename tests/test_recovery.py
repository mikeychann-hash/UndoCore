"""One-click exports must never overwrite a user's project or previous recovery."""
import errno
import json
import os
import shutil
import stat
import subprocess
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from unittest.mock import patch

from undocore.recovery import recover_pass
from undocore.replay import execute
from undocore.storage import Problem, Store
from test_history import Case


class OneClickRecovery(Case):
    def sample(self, values=(0, 1, 0, 1)):
        store = self.store()
        for i, code in enumerate(values, 1):
            self.source("src/status", str(code))
            self.source("saved.bin", bytes([i, 0, 255]))
            store.capture(f"version {i}")
        self.source("test.py", "raise SystemExit(int(open('src/status').read()))")
        result = execute(store, store.ids(), ["@python", "test.py"], overlay=["test.py"])
        return store, result["run"]

    def test_latest_pass_with_unrelated_pending_edits(self):
        store, run = self.sample()
        self.source("src/status", "live unsaved edit")
        self.source("notes", "new work")
        before = store.ids()
        target = recover_pass(store, run)
        self.assertEqual(target, self.area / "work space-recovered-3")
        self.assertEqual((target / "saved.bin").read_bytes(), bytes([3, 0, 255]))
        self.assertEqual((target / "src/status").read_text(), "0")
        self.assertFalse((target / "test.py").exists())
        self.assertFalse((target / "notes").exists())
        self.assertEqual((self.root / "src/status").read_text(), "live unsaved edit")
        self.assertEqual(store.ids(), before)

    def test_explicit_earlier_pass(self):
        store, run = self.sample((0, 1, 0))
        self.assertEqual((recover_pass(store, run, 1) / "saved.bin").read_bytes(), b"\x01\x00\xff")

    def test_failures_in_other_runs_and_invalid_ids(self):
        store, run = self.sample((0, 1))
        other = execute(store, [2], ["@python", "-c", "pass"])["run"]
        for rid, pid in [(other, 1), (run, 2), (run, 3), (0, None), (True, None), (run, True),
                         (run, 0), (run, "1"), ("1", 1), (2**64, None), (999, None)]:
            with self.subTest(run=rid, point=pid), self.assertRaises(Problem):
                recover_pass(store, rid, pid)
        self.assertEqual(list(self.area.glob("*-recovered-*")), [])

    def test_never_recovers_unconfirmed_status(self):
        store, run = self.sample((1,))
        for outcome in ("fail", "timeout", "error", "flaky", "unknown"):
            with store.db:
                store.db.execute("UPDATE results SET status=?", (outcome,))
            with self.subTest(outcome=outcome), self.assertRaises(Problem):
                recover_pass(store, run)

    def test_corrupt_run_plan(self):
        store, run = self.sample((0,))
        with store.db:
            store.db.execute("UPDATE runs SET options=?", (json.dumps({"points": [4]}),))
        with self.assertRaisesRegex(Problem, "outside"):
            recover_pass(store, run)

    def test_existing_file_folder_and_ordinary_restore_are_preserved(self):
        store, run = self.sample((0,))
        first = store.restore(1)
        keep = first / "keep"
        keep.write_text("mine")
        second = self.area / "work space-recovered-1-2"
        second.write_text("existing file")
        target = recover_pass(store, run)
        self.assertEqual(target, self.area / "work space-recovered-1-3")
        self.assertEqual(keep.read_text(), "mine")
        self.assertEqual(second.read_text(), "existing file")
        with self.assertRaises(Problem):
            store.restore(1)

    def test_competing_exports_use_distinct_destinations(self):
        store, run = self.sample((0,))
        start = threading.Barrier(4)

        def job():
            with closing(Store(self.root, store.mode)) as worker:
                start.wait(timeout=12)
                return recover_pass(worker, run)

        with ThreadPoolExecutor(4) as pool:
            paths = list(pool.map(lambda _: job(), range(4)))
        self.assertEqual(len(set(paths)), 4)
        for path in paths:
            self.assertEqual((path / "src/status").read_text(), "0")

    def test_verifies_read_back_and_removes_failed_output(self):
        store, run = self.sample((0,))
        write = store.write_tree

        def incorrect(point, folder, **kwargs):
            write(point, folder, **kwargs)
            (folder / "src/status").write_text("1")

        with patch.object(store, "write_tree", side_effect=incorrect), self.assertRaisesRegex(Problem, "Read-back"):
            recover_pass(store, run)
        self.assertEqual(list(self.area.glob("*-recovered-*")), [])
        self.assertEqual((self.root / "src/status").read_text(), "0")

    def test_missing_file_does_not_count_as_success(self):
        store, run = self.sample((0,))
        with patch.object(store, "write_tree"), self.assertRaisesRegex(Problem, "file count"):
            recover_pass(store, run)
        self.assertEqual(list(self.area.glob("*-recovered-*")), [])

    def test_changed_directory_case_does_not_count_as_success(self):
        store, run = self.sample((0,))
        write = store.write_tree

        def wrong_case(point, folder, **kwargs):
            write(point, folder, **kwargs)
            (folder / "src").rename(folder / "temporary")
            (folder / "temporary").rename(folder / "SRC")

        with patch.object(store, "write_tree", side_effect=wrong_case), self.assertRaisesRegex(Problem, "filename"):
            recover_pass(store, run)
        self.assertEqual(list(self.area.glob("*-recovered-*")), [])

    def test_damaged_blob(self):
        store, run = self.sample((0,))
        key = store.get(1)["src/status"][0]
        with store.db:
            store.db.execute("UPDATE blobs SET compressed=? WHERE digest=?", (b"bad data", key))
        with self.assertRaises(Problem):
            recover_pass(store, run)
        self.assertEqual(list(self.area.glob("*-recovered-*")), [])

    def test_interrupt_cleanup(self):
        store, run = self.sample((0,))

        def stop(point, folder, **kwargs):
            (folder / "partial").write_bytes(b"incomplete")
            raise KeyboardInterrupt

        with patch.object(store, "write_tree", side_effect=stop), self.assertRaises(KeyboardInterrupt):
            recover_pass(store, run)
        self.assertEqual(list(self.area.glob("*-recovered-*")), [])

    def test_cleanup_does_not_remove_another_folder_at_same_path(self):
        store, run = self.sample((0,))

        def replace(point, folder, **kwargs):
            folder.rename(self.area / "moved")
            folder.mkdir()
            (folder / "existing").write_text("keep")
            raise OSError("storage unavailable")

        with patch.object(store, "write_tree", side_effect=replace), self.assertRaises(OSError):
            recover_pass(store, run)
        self.assertEqual((self.area / "work space-recovered-1/existing").read_text(), "keep")

    def test_missing_source_after_capture(self):
        store, run = self.sample((0,))
        shutil.rmtree(self.root)
        target = recover_pass(store, run)
        self.assertFalse(self.root.exists())
        self.assertEqual((target / "src/status").read_text(), "0")

    @unittest.skipIf(os.name == "nt", "POSIX file modes")
    def test_executable_and_read_only_modes(self):
        store = self.store()
        self.source("script", "data").chmod(0o755)
        self.source("readme", "test").chmod(0o400)
        store.capture("first")
        run = execute(store, [1], ["@python", "-c", "pass"])["run"]
        target = recover_pass(store, run)
        self.assertEqual(stat.S_IMODE((target / "script").stat().st_mode), 0o755)
        self.assertEqual(stat.S_IMODE((target / "readme").stat().st_mode), 0o400)

    def test_backup_remains_explicit_only(self):
        store, run = self.sample((0,))
        backup = store.backup(self.area / "safe.db")
        with closing(Store.from_backup(backup)) as offline:
            with self.assertRaises(Problem):
                recover_pass(offline, run)
            restored = offline.restore(1, self.area / "chosen")
            self.assertEqual((restored / "src/status").read_text(), "0")

    @unittest.skipUnless(shutil.which("git"), "Git required")
    def test_git_preserves_staged_worktree_and_untracked(self):
        def git(*args):
            return subprocess.check_output(["git", *args], cwd=self.root)

        git("init", "-q")
        self.source("score", "100")
        git("add", "score")
        git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "base")
        self.source("score", "200")
        git("add", "score")
        self.source("score", "300")
        self.source("local", "unsaved")
        store = self.store(mode="git")
        store.capture("green")
        run = execute(store, [1], ["@python", "-c", "assert open('score').read() == '300'"])["run"]
        self.source("score", "unrelated")

        def state():
            return (git("status", "--porcelain"), git("show", ":score"), git("rev-parse", "HEAD"),
                    (self.root / "score").read_bytes(), (self.root / "local").read_bytes())

        before = state()
        dest = recover_pass(store, run)
        self.assertEqual(state(), before)
        self.assertEqual((dest / "score").read_text(), "300")
        self.assertEqual((dest / "local").read_text(), "unsaved")
        self.assertFalse((dest / ".git").exists())

    def test_existing_link_to_workspace_is_skipped(self):
        store, run = self.sample((0,))
        link = self.area / "work space-recovered-1"
        try:
            link.symlink_to(self.root, target_is_directory=True)
        except OSError:
            self.skipTest("Directory links unavailable")
        self.source("src/status", "unsaved")
        dest = recover_pass(store, run)
        self.assertEqual(dest.name, "work space-recovered-1-2")
        self.assertTrue(link.is_symlink())
        self.assertEqual((self.root / "src/status").read_text(), "unsaved")

    def test_many_existing_recoveries_use_fresh_private_folder(self):
        store, run = self.sample((0,))
        stem = self.area / "work space-recovered-1"
        for index in range(1, 101):
            (stem if index == 1 else stem.with_name(f"{stem.name}-{index}")).mkdir()
        target = recover_pass(store, run)
        self.assertEqual(target.parent, self.area)
        self.assertTrue(target.name.startswith("undocore-recovered-1-"))
        self.assertEqual((target / "src/status").read_text(), "0")

    def test_windows_long_filename_uses_shorter_fallback(self):
        store, run = self.sample((0,))
        from undocore.output import reserve as mkdir

        def reject_long_target(path, *args, **kwargs):
            if path == self.area / "work space-recovered-1":
                error = OSError(errno.ENOENT, "filename too long")
                error.winerror = 206
                raise error
            return mkdir(path, *args, **kwargs)

        with patch("undocore.recovery.reserve", reject_long_target):
            target = recover_pass(store, run)
        self.assertTrue(target.name.startswith("undocore-recovered-1-"))
        self.assertEqual((target / "src/status").read_text(), "0")
