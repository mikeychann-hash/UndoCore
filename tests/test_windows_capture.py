"""Exercise Windows file metadata behavior without changing the host's os.name."""
import os
import stat
from types import SimpleNamespace
from unittest.mock import Mock, patch

from undocore import replay, storage
from undocore.demo import demo
from undocore.health import status, verify
from undocore.storage import Changing, key_for, read_file
from test_history import Case


def metadata(info, **changes):
    result = {key: getattr(info, key) for key in dir(info) if key.startswith("st_")}
    result.update(changes)
    return SimpleNamespace(**result)


class WindowsFiles:
    name = "nt"

    def __getattr__(self, attr):
        return getattr(os, attr)

    @staticmethod
    def fstat(fd):
        info = os.fstat(fd)
        # Simulate a handle reporting change time and a path reporting creation
        # time. Handle mode can also omit extension-derived executable bits.
        return metadata(info, st_ctime_ns=info.st_ctime_ns + 10000000, st_mode=info.st_mode & ~0o111)


class WindowsCapture(Case):
    def test_demo_replays_and_recovers_with_different_timestamp_sources(self):
        # Simulate Windows metadata only while reading source and recovered files.
        # History creation and permissions must use the host operating system.
        from undocore import recovery

        def windows_read(*args, **kwargs):
            with patch.object(storage, "os", WindowsFiles()):
                return read_file(*args, **kwargs)

        with patch.object(storage, "read_file", windows_read), patch.object(recovery, "read_file", windows_read):
            game, copy, report = demo()
        self.assertIn("stars >= cost", (copy / "gate.py").read_text())
        self.assertIn("stars > cost", (game / "gate.py").read_text())
        self.assertTrue(report.is_file())

    def test_edited_files_support_status_overlays_and_recovery(self):
        store = self.store()
        data = b"@echo off\r\necho old\r\n"
        path = self.source("tool.cmd", data)
        store.capture("start")
        path.write_bytes(data.replace(b"old", b"new"))
        with patch.object(storage, "os", WindowsFiles()):
            self.assertEqual(status(store)["modified"], ["tool.cmd"])
            self.assertEqual(store.capture("edit", incremental=True)[:2], (2, True))
            self.assertFalse(status(store)["dirty"])
            self.assertEqual(replay.overlays(store, ["tool.cmd"])["tool.cmd"][0], path.read_bytes())
            self.assertEqual(verify(store)["checkpoints"], 2)
            self.assertEqual((store.restore(1) / "tool.cmd").read_bytes(), data)
            self.assertEqual((store.restore(2) / "tool.cmd").read_bytes(), path.read_bytes())

    def test_windows_must_still_match_the_path_identity_size_and_write_time(self):
        path = self.source("edit.py", "same bytes")
        info = path.lstat()
        with patch.object(storage, "os", WindowsFiles()):
            for field in ("st_dev", "st_ino", "st_mtime_ns", "st_size"):
                with self.subTest(field=field), self.assertRaisesRegex(Changing, "open"):
                    stale = metadata(info, **{field: getattr(info, field) + 1})
                    read_file(self.root, path.name, key_for(stale))

    def test_path_time_and_mode_still_checked_against_inventory(self):
        path = self.source("edit.py", "text")
        info = path.lstat()
        with patch.object(storage, "os", WindowsFiles()):
            for changes in (dict(st_ctime_ns=info.st_ctime_ns - 1), dict(st_mode=info.st_mode ^ 0o100)):
                with self.subTest(changes=changes), self.assertRaisesRegex(Changing, "path"):
                    read_file(self.root, path.name, key_for(metadata(info, **changes)))

    def test_concurrent_handle_change_rolls_back_capture(self):
        store = self.store()
        path = self.source("test.txt", "test")
        info = path.lstat()
        first = metadata(info, st_ctime_ns=info.st_ctime_ns + 100)
        for attr in ("st_ctime_ns", "st_mtime_ns", "st_ino", "st_dev", "st_size", "st_mode"):
            fs = WindowsFiles()
            second = metadata(first, **{attr: getattr(first, attr) + 1})
            fs.fstat = Mock(side_effect=[first, second])
            with self.subTest(field=attr), patch.object(storage, "os", fs):
                with self.assertRaisesRegex(Changing, "read"):
                    store._capture("unstable")
                self.assertEqual(store.ids(), [])
                self.assertEqual(store.db.execute("SELECT count(*) FROM blobs").fetchone()[0], 0)

    def test_non_regular_or_reparse_handle_refused(self):
        path = self.source("test.txt", "test")
        info = path.lstat()
        for changes in (dict(st_mode=stat.S_IFDIR | 0o755), dict(st_file_attributes=0x400)):
            fs = WindowsFiles()
            fs.fstat = Mock(return_value=metadata(info, **changes))
            with self.subTest(changes=changes), patch.object(storage, "os", fs):
                with self.assertRaisesRegex(Changing, "file type"):
                    read_file(self.root, path.name, key_for(info))

    def test_posix_handle_still_requires_identical_metadata(self):
        path = self.source("posix.txt", "unchanged")
        info = path.lstat()
        fs = WindowsFiles()
        fs.name = "posix"
        fs.fstat = Mock(return_value=metadata(info, st_ctime_ns=info.st_ctime_ns + 100))
        with patch.object(storage, "os", fs), self.assertRaisesRegex(Changing, "ctime"):
            read_file(self.root, path.name, key_for(info))

    def test_actual_same_size_rewrite_with_restored_mtime(self):
        store = self.store()
        path = self.source("state", "left")
        first = path.stat()
        store.capture("one")
        path.write_bytes(b"next")
        os.utime(path, ns=(first.st_atime_ns, first.st_mtime_ns))
        self.assertEqual(store.capture("two")[:2], (2, True))
        self.assertEqual((store.restore(1) / "state").read_bytes(), b"left")
        self.assertEqual((store.restore(2) / "state").read_bytes(), b"next")

    def test_windows_watcher_rechecks_bytes_at_max_wait_without_duplicate_events(self):
        store = self.store()
        path = self.source("state", "left")
        first = path.stat()
        seen = []
        now = 0

        def tick(_interval):
            nonlocal now
            now += 1
            if now == 3:
                path.write_bytes(b"next")
                os.utime(path, ns=(first.st_atime_ns, first.st_mtime_ns))
            return now >= 6

        def fixed_creation_time(st):
            return key_for(metadata(st, st_ctime_ns=first.st_ctime_ns))

        with patch.object(storage, "os", WindowsFiles()), patch.object(storage, "key_for", fixed_creation_time), \
                patch.object(replay, "os", WindowsFiles()), \
                patch.object(replay, "time", SimpleNamespace(monotonic=lambda: now)):
            replay.watch(store, "sample", 1, 0, lambda p, created: seen.append((now, p, created)),
                         stop=SimpleNamespace(wait=tick), max_wait=2)
        self.assertEqual(seen, [(0, 1, True), (4, 2, True)])
        self.assertEqual(store.ids(), [1, 2])
        self.assertEqual((store.restore(2) / "state").read_bytes(), b"next")
