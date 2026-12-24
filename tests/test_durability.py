"""Process interruption, corrupt content, and compatibility with older histories."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import patch

from undocore.health import verify
from undocore.storage import Problem, Store, _readonly_uri, safe_name
from test_history import Case


def as_v1(path):
    # Legacy stores had all of the original tables but no pinned files, separate
    # manifest digests or version boundary. Keep the blob and manifest data.
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DROP TABLE pins")
        db.execute("DROP TABLE manifests")
        db.execute("DROP INDEX results_by_point")
        db.execute("DELETE FROM settings WHERE name='legacy_through'")
        db.execute("INSERT INTO runs VALUES(1, 'test', ?)", (json.dumps({"points": [1]}),))
        db.execute("INSERT INTO results VALUES(1, 1, 'pass', 0.1, '')")


class Durability(Case):
    def history(self):
        store = self.store()
        self.source("dir/first", "original")
        store.capture("initial")
        return store

    def test_history_limit_rolls_back_and_can_be_raised(self):
        with patch.dict(os.environ, {"UNDOCORE_MAX_HISTORY_MIB": "1"}):
            store = self.history()
            self.source("big.bin", os.urandom(1024 * 1024))
            with self.assertRaisesRegex(sqlite3.OperationalError, "full"):
                store.capture("too large")
            self.assertEqual(list(store.ids()), [1])
            self.assertEqual(store.blob(store.get(1)["dir/first"][0]), b"original")
            self.assertEqual(store.db.execute("SELECT count(*) FROM blobs").fetchone()[0], 1)
            store.close()
        with patch.dict(os.environ, {"UNDOCORE_MAX_HISTORY_MIB": "2"}):
            with closing(Store(self.root, "plain")) as reopened:
                self.assertEqual(reopened.capture("fits")[0], 2)
                self.assertEqual(verify(reopened)["checkpoints"], 2)

    def test_invalid_history_limits_are_rejected(self):
        for value in ("", "0", "-2", "1.5", "1048577", "1;"):
            with patch.dict(os.environ, {"UNDOCORE_MAX_HISTORY_MIB": value}):
                with self.assertRaisesRegex(Problem, "UNDOCORE_MAX_HISTORY_MIB"):
                    self.store()

    def test_windows_reserved_names_are_checked_in_each_component(self):
        with patch("undocore.storage.os", SimpleNamespace(name="nt")):
            for name in ("nul", "src/PrN.txt", "aux .out", "Con/foo", "a/LPT5.bak/tool",
                         "CoM¹", "a/conout$.log", "dir./x", "a/.git./config", "file ",
                         "x:stream", "data|old", r"folder\child", "folder/\x1a", "a?.c"):
                with self.subTest(name=name), self.assertRaisesRegex(Problem, "Windows filename"):
                    safe_name(name)
            for name in ("COM10.txt", "src/auxiliary.c", "A B/新しい.txt", "a/.config"):
                safe_name(name)
        with patch("undocore.storage.os", SimpleNamespace(name="posix")):
            for name in ("aux", "src/COM1.py", "file.", r"a\b"):
                safe_name(name)

    def test_windows_sqlite_uri_escapes_local_and_network_paths(self):
        # Exercise actual Path.as_uri on Windows and the same URI inputs elsewhere.
        local = "file:///C:/work%20folder/build%20%231.db"
        share = "file://server/team%20share/backup%20%231.db"
        if os.name == "nt":
            local = Path(r"C:\work folder\build #1.db").as_uri()
            share = Path(r"\\server\team share\backup #1.db").as_uri()
        self.assertEqual(_readonly_uri(local), "file:///C:/work%20folder/build%20%231.db?mode=ro")
        self.assertEqual(_readonly_uri(share), "file:////server/team%20share/backup%20%231.db?mode=ro")

    def test_binary_windows_content_survives_backup_and_recovery(self):
        store = self.store()
        name = "script files/例.CMD"
        payload = b"first\r\nsecond\r\n\x1a\x00\xff"
        self.source(name, payload)
        store.capture("byte preservation")
        path = store.backup(self.area / "copy 100% #1.db")
        with closing(Store.from_backup(path)) as offline:
            output = offline.restore(1, self.area / "saved copy")
        self.assertEqual((output / name).read_bytes(), payload)

    def test_old_backup_verified_and_restored_in_place_without_migration(self):
        path = self.history().backup(self.area / "old history.db")
        as_v1(path)
        before = path.read_bytes()
        with closing(Store.from_backup(path)) as old:
            stats = verify(old)
            self.assertEqual(stats["legacy_manifests"], 1)
            self.assertEqual(stats["runs"], 1)
            dest = old.restore(1, self.area / "restored")
        self.assertEqual((dest / "dir/first").read_text(), "original")
        self.assertEqual(path.read_bytes(), before)

    def test_upgrade_preserves_legacy_boundary_across_reopen(self):
        store = self.history()
        path = store.folder / "history.db"
        store.close()
        as_v1(path)
        with closing(Store(self.root, "plain")) as upgraded:
            self.source("dir/first", "updated")
            upgraded.capture("second")
            self.assertEqual(verify(upgraded)["legacy_manifests"], 1)
            with upgraded.db:
                upgraded.db.execute("DELETE FROM manifests WHERE point=2")
        with closing(Store(self.root, "plain")) as reopened:
            self.assertEqual((reopened.restore(1) / "dir/first").read_text(), "original")
            with self.assertRaisesRegex(Problem, "Missing manifest checksum"):
                verify(reopened)
            with self.assertRaisesRegex(Problem, "Missing manifest checksum"):
                reopened.restore(2)

    def test_older_modern_schema_upgrades_existing_checksums(self):
        store = self.history()
        with store.db:
            store.db.execute("DELETE FROM settings WHERE name='legacy_through'")
        store.close()
        with closing(Store(self.root, "plain")) as previous:
            self.assertEqual(verify(previous)["legacy_manifests"], 0)
            with previous.db:
                previous.db.execute("DELETE FROM manifests")
        with closing(Store(self.root, "plain")) as reopened:
            with self.assertRaisesRegex(Problem, "Missing manifest checksum"):
                reopened.get(1)

    def test_incomplete_schema_is_not_silently_rebuilt(self):
        store = self.history()
        path = store.folder / "history.db"
        with store.db:
            store.db.execute("DROP TABLE manifests")
        store.close()
        before = path.read_bytes()
        with self.assertRaises(Problem):
            Store(self.root, "plain", create=True)
        self.assertEqual(path.read_bytes(), before)

    def test_missing_modern_tables_cannot_turn_history_into_v1(self):
        store = self.history()
        path = store.folder / "history.db"
        with store.db:
            store.db.execute("DROP TABLE manifests")
            store.db.execute("DROP TABLE pins")
        store.close()
        with self.assertRaisesRegex(Problem, "required history table"):
            Store.from_backup(path)
        with self.assertRaisesRegex(Problem, "required history table"):
            Store(self.root, "plain", create=True)

    def test_invalid_metadata_does_not_reinitialize_history(self):
        store = self.history()
        path = store.folder / "history.db"
        with store.db:
            store.db.execute("DELETE FROM settings WHERE name='root'")
        store.close()
        before = path.read_bytes()
        with self.assertRaises(Problem):
            Store(self.root, "plain", create=True)
        self.assertEqual(path.read_bytes(), before)

    def test_corrupt_content_cannot_publish_backup(self):
        store = self.history()
        path = self.area / "broken.db"
        with store.db:
            store.db.execute("UPDATE blobs SET compressed=?", (b"bad contents",))
        with self.assertRaises(Problem):
            store.backup(path)
        self.assertFalse(path.exists())
        self.assertEqual(list(self.area.glob(".undocore-backup-*")), [])

    def test_capture_does_not_reference_corrupt_saved_content(self):
        store = self.history()
        self.source("new", "another file")
        with closing(sqlite3.connect(store.folder / "history.db")) as db, db:
            db.execute("UPDATE blobs SET compressed=?", (b"bad contents",))
        for incremental in (True, False):
            with self.subTest(incremental=incremental), self.assertRaises(Problem):
                store.capture("new", incremental=incremental)
            self.assertEqual(store.ids(), [1])

    def test_bad_run_metadata_is_reported(self):
        store = self.history()
        for raw in ("!", '{"points":[{}]}', '{"points":[true]}', '{"points":[1],"pins_saved":true}'):
            with self.subTest(raw=raw):
                with store.db:
                    store.db.execute("INSERT OR REPLACE INTO runs VALUES(1, 'test', ?)", (raw,))
                with self.assertRaises(Problem):
                    verify(store)

    def test_concurrent_backups_only_publish_once(self):
        store = self.history()
        target = self.area / "copy.db"
        start = threading.Barrier(2)

        def save(_):
            with closing(Store(self.root, store.mode)) as worker:
                start.wait(timeout=10)
                try:
                    return worker.backup(target)
                except FileExistsError:
                    return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(save, range(2)), [target, None])
        with closing(Store.from_backup(target)) as check:
            self.assertEqual(verify(check), verify(store))
        self.assertEqual(list(self.area.glob(".undocore-backup-*")), [])

    def test_partial_restore_checks_bytes_and_removes_failed_export(self):
        store = self.history()
        self.source("another", "not selected")
        store.capture("second")
        dest = self.area / "subset"
        write = store.write_tree

        def wrong_bytes(point, path, **kwargs):
            write(point, path, **kwargs)
            (path / "dir/first").write_text("changed")

        with patch.object(store, "write_tree", side_effect=wrong_bytes):
            with self.assertRaisesRegex(Problem, "Read-back"):
                store.restore(2, dest, selected=["dir"])
        self.assertFalse(dest.exists())
        store.restore(2, dest, selected=["dir"])
        self.assertEqual([p.name for p in dest.iterdir()], ["dir"])
        self.assertEqual((dest / "dir/first").read_text(), "original")

    def test_flush_failure_does_not_report_success(self):
        store = self.history()
        dest = self.area / "output"
        with patch("os.fsync", side_effect=OSError("disk error")):
            with self.assertRaisesRegex(OSError, "disk error"):
                store.restore(1, dest)
        self.assertFalse(dest.exists())

    def crash(self, body, target):
        # Deliberately exit without exception handlers, atexit or SQLite cleanup.
        script = """
import os, sys
from pathlib import Path
from undocore.storage import Store
store = Store(Path(sys.argv[1]), "plain")
target = Path(sys.argv[2])
"""
        child = subprocess.run([sys.executable, "-c", script + body, str(self.root), str(target)],
                               cwd=Path(__file__).resolve().parents[1], capture_output=True,
                               timeout=20)
        self.assertEqual(child.returncode, 27, child.stderr)

    def test_abrupt_exit_during_capture_rolls_back_blobs_and_checkpoint(self):
        self.history().close()
        self.source("dir/first", "uncommitted version")
        self.crash("""
save = store.save_blob
def stop(data):
    save(data)
    os._exit(27)
store.save_blob = stop
store.capture("interrupted")
""", self.area)
        with closing(Store(self.root, "plain")) as reopened:
            self.assertEqual(reopened.ids(), [1])
            self.assertEqual(verify(reopened)["blobs"], 1)
            self.assertEqual((reopened.restore(1) / "dir/first").read_text(), "original")
            self.assertEqual(reopened.capture("retry")[:2], (2, True))

    def test_abrupt_exit_during_restore_leaves_explicit_warning(self):
        self.history().close()
        dest = self.area / "output"
        self.crash("""
def stop(point, folder, **kwargs):
    (folder / "partial").write_text("incomplete")
    os._exit(27)
store.write_tree = stop
store.restore(1, target)
""", dest)
        self.assertEqual((dest / "partial").read_text(), "incomplete")
        self.assertEqual(len(list(dest.glob("UNDOCORE-INCOMPLETE-*.txt"))), 1)
        with closing(Store(self.root, "plain")) as reopened:
            with self.assertRaisesRegex(Problem, "overwrite"):
                reopened.restore(1, dest)
            fresh = reopened.restore(1)
        self.assertEqual([p.name for p in fresh.iterdir()], ["dir"])

    def test_abrupt_exit_before_backup_validation_never_publishes(self):
        self.history().close()
        target = self.area / "copy.db"
        self.crash("""
import undocore.health as health
health.verify = lambda check: os._exit(27)
store.backup(target)
""", target)
        self.assertFalse(target.exists())
        with closing(Store(self.root, "plain")) as reopened:
            reopened.backup(target)
        with closing(Store.from_backup(target)) as check:
            self.assertEqual(verify(check)["checkpoints"], 1)
