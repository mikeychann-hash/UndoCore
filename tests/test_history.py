"""Integration tests use disposable workspaces, actual subprocesses and local Git."""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from undocore.__main__ import main
from undocore.demo import demo
from undocore.replay import execute, exit_code, overlays, summarize, watch
from undocore.report import describe, report
from undocore.storage import Changing, Problem, Store, project


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.area = Path(tmp.name).resolve()
        self.root = self.area / "work space"
        self.root.mkdir()
        env = patch.dict(os.environ, {"UNDOCORE_HOME": str(self.area / "history")})
        env.start()
        self.addCleanup(env.stop)

    def source(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode())
        return path

    def store(self, mode="plain"):
        instance = Store(self.root, mode, create=True)
        self.addCleanup(instance.close)
        return instance

    def cli(self, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["-C", str(self.root), *args])
        return code, out.getvalue()


class HistoryTests(Case):
    def test_previous_history_reopens_without_moving_the_database(self):
        from undocore.storage import LEGACY_HOME, LEGACY_NAME, location
        previous = self.area / LEGACY_NAME
        with patch.dict(os.environ, {"UNDOCORE_HOME": str(previous)}):
            self.source("note", "saved")
            store = self.store()
            store.capture("previous")
            db = store.folder / "history.db"
            store.close()
        with patch.dict(os.environ, {"UNDOCORE_HOME": "", LEGACY_HOME: ""}), \
                patch("undocore.storage.home", return_value=self.area / "undocore"):
            self.assertEqual(location(self.root), db.parent)
            self.assertEqual(self.cli("status", "--json")[0], 0)
            self.assertFalse((self.area / "undocore").exists())
        with patch.dict(os.environ, {"UNDOCORE_HOME": "", LEGACY_HOME: str(previous)}):
            self.assertEqual(location(self.root), db.parent)
        self.assertNotEqual(location(self.root), db.parent)

    def test_previous_and_current_ignore_rules_both_apply(self):
        from undocore.storage import LEGACY_NAME
        self.source(f".{LEGACY_NAME}ignore", "private.txt")
        self.source(".undocoreignore", "notes.txt")
        for name in ("private.txt", "notes.txt", "keep.txt"):
            self.source(name, "example")
        names = self.store().capture("test")[2]
        self.assertIn("keep.txt", names)
        self.assertNotIn("private.txt", names)
        self.assertNotIn("notes.txt", names)

    def test_ignore_case_follows_platform_for_preview_and_save(self):
        from undocore.storage import inventory, LEGACY_NAME
        self.source(".undocoreignore", "notes.txt\nbuild/\ndocs/Drafts/*.txt\nsrc/tmp/\n")
        self.source(f".{LEGACY_NAME}ignore", "Old.md\n")
        mixed = {"a/NOTES.TXT", "Build/out", "Docs/drafts/INDEX.TXT", "src/TMP/copy", "old.md"}
        for path in mixed | {"keep.txt"}:
            self.source(path, "sample")
        selected = set(inventory(self.root, "plain"))
        self.assertEqual(selected & mixed, set() if os.name == "nt" else mixed)
        self.assertIn("keep.txt", selected)
        self.assertEqual(set(self.store().capture("one")[2]), selected)

    @unittest.skipUnless(os.name == "posix", "POSIX history permissions")
    def test_private_history_on_creation_and_reopening(self):
        import stat
        parent = Path(os.environ["UNDOCORE_HOME"])
        parent.mkdir()
        parent.chmod(0o755)
        self.source("work.txt", "present")
        store = self.store()
        folder = store.folder
        db = folder / "history.db"
        store.capture("saved")
        store.close()
        for reopen in (False, True):
            if reopen:
                folder.chmod(0o755)
                db.chmod(0o644)
                self.assertEqual(self.cli("status", "--json")[0], 0)
            self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(db.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(parent.stat().st_mode), 0o755)
        self.assertEqual(self.store().ids(), [1])

    @unittest.skipUnless(shutil.which("git"), "requires Git")
    def test_git_inventory_keeps_normal_user_excludes_and_ignores_job_overrides(self):
        from undocore.storage import inventory
        home = self.area / "git home"
        home.mkdir()
        excludes = home / "global.ignore"
        excludes.write_text("draft.txt\n", encoding="utf8")
        with patch.dict(os.environ, {"HOME": str(home), "XDG_CONFIG_HOME": str(home / "config")}):
            subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
            subprocess.run(["git", "config", "--file", str(home / ".gitconfig"),
                            "core.excludesFile", excludes.as_posix()], cwd=self.root, check=True)
            self.source("draft.txt", "skip")
            self.source("public.txt", "save")
            before = set(inventory(self.root, "git"))
            self.assertEqual(before, {"public.txt"})
            overrides = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.excludesFile",
                         "GIT_CONFIG_VALUE_0": str(home / "other"), "GIT_CONFIG_GLOBAL": str(home / "job")}
            with patch.dict(os.environ, overrides):
                self.assertEqual(set(json.loads(self.cli("init", "--dry-run", "--json")[1])["included"]), before)
                self.assertEqual(set(self.store("git").capture("first")[2]), before)
                self.assertEqual(os.environ["GIT_CONFIG_COUNT"], "1")

    def test_no_implicit_plain_mode(self):
        with self.assertRaises(Problem):
            project(self.root)
        self.assertEqual(self.cli("init", "--plain")[0], 0)
        self.assertEqual(project(self.root), (self.root, "plain"))

    def test_dedup_and_binary(self):
        store = self.store()
        self.source("level/planet α", b"\x00\x01\xff")
        self.source("level/moon", b"\x00\x01\xff")
        self.assertEqual(store.capture("one")[:2], (1, True))
        self.assertEqual(store.capture("two")[:2], (1, False))
        self.assertEqual(store.db.execute("SELECT count(*) FROM blobs").fetchone()[0], 1)
        self.source("level/moon", "abc")
        store.capture("three")
        self.assertIn("Binary file", list(store.diff(1, 2))[0][2])
        self.assertEqual((store.restore(1) / "level/moon").read_bytes(), b"\x00\x01\xff")

    def test_ignore_patterns(self):
        store = self.store()
        self.source(".undocoreignore", "# local\nnotes/*.txt\noutput/\nprivate/bin/\n")
        for name in ("notes/a.txt", "output/tmp", "private/bin/chunk", "a/.env.local", ".env",
                     "dep/node_modules/index.js", "key.pem", "__pycache__/a", "id_rsa", "nested/.git/config"):
            self.source(name, "ignored")
        self.source("keep", "yes")
        self.assertEqual(set(store.capture("one")[2]), {".undocoreignore", "keep"})
        self.source(".git/config", "new repository marker")
        with self.assertRaisesRegex(Problem, "New Git"):
            store.capture("plain capture must stop")
        self.assertEqual(store.ids(), [1])

    def test_links_skipped(self):
        external = self.area / "external"
        external.mkdir()
        (external / "text").write_text("outside")
        try:
            (self.root / "alias").symlink_to(external, target_is_directory=True)
            (self.root / "alias.txt").symlink_to(external / "text")
        except OSError:
            self.skipTest("Symbolic links unavailable")
        self.assertFalse(self.store().scan())

    def test_oversize_does_not_create_false_checkpoint(self):
        store = self.store()
        self.source("small", "abc")
        store.capture("one")
        self.source("too-big", "12345")
        with patch("undocore.storage.MAX_FILE", 4), self.assertRaises(Problem):
            store.capture("two")
        self.assertEqual(store.ids(), [1])

    def test_racing_writes_rollback(self):
        store = self.store()
        self.source("main", "hello")
        with patch.object(store, "scan", side_effect=[store.scan(), {}]), self.assertRaises(Changing):
            store._capture("moving")
        self.assertEqual(store.ids(), [])
        self.assertEqual(store.db.execute("SELECT count(*) FROM blobs").fetchone()[0], 0)

    def test_restore_refuses_existing_and_in_tree(self):
        store = self.store()
        self.source("state", "v1")
        store.capture("one")
        self.source("state", "v2")
        for target in (self.root / "other", self.area, store.folder / "other"):
            with self.assertRaises(Problem):
                store.restore(1, target)
        restored = store.restore(1)
        self.assertEqual((restored / "state").read_text(), "v1")
        self.assertEqual((self.root / "state").read_text(), "v2")
        with self.assertRaises(Problem):
            store.restore(1)

    def test_deleted_added_diff(self):
        store = self.store()
        before = self.source("a", "old")
        store.capture("one")
        before.rename(self.root / "b")
        store.capture("two")
        self.assertEqual([(n, k) for n, k, _ in store.diff(1, 2)], [("a", "deleted"), ("b", "added")])

    def test_damaged_blob_refuses_recovery(self):
        import zlib
        store = self.store()
        self.source("a", "ok")
        store.capture("one")
        with store.db:
            store.db.execute("UPDATE blobs SET compressed=?", (zlib.compress(b"other"),))
        with self.assertRaises(Problem):
            store.restore(1, self.area / "copy")
        self.assertFalse((self.area / "copy").exists())

    @unittest.skipIf(os.name == "nt", "POSIX permissions")
    def test_executable_flag(self):
        store = self.store()
        self.source("tool", "test").chmod(0o755)
        store.capture("one")
        self.assertEqual((store.restore(1) / "tool").stat().st_mode & 0o777, 0o755)

    @unittest.skipUnless(shutil.which("git"), "requires Git")
    def test_real_git_staged_untracked_and_deleted(self):
        def git(*args):
            return subprocess.check_output(["git", *args], cwd=self.root)
        git("init", "-q")
        self.source(".gitignore", "*.cache\n")
        self.source("track", "base")
        self.source("gone", "old")
        git("add", ".")
        git("-c", "user.name=Local", "-c", "user.email=local@example.invalid", "commit", "-qm", "base")
        self.source("track", "staged")
        git("add", "track")
        self.source("track", "current")
        self.source("sub/new", "new")
        self.source("ignored.cache", "ignore")
        (self.root / "gone").unlink()
        state = lambda: [git("rev-parse", "HEAD"), git("status", "--porcelain"), git("show", ":track")]
        initial = state()
        self.assertEqual(project(self.root / "sub"), (self.root, "git"))
        store = self.store("git")
        store.capture("one")
        self.assertEqual(set(store.get(1)), {"track", "sub/new", ".gitignore"})
        dest = store.restore(1)
        self.assertEqual((dest / "track").read_text(), "current")
        self.assertFalse((dest / ".git").exists())
        self.assertEqual(state(), initial)

    def test_autosave_after_change(self):
        store = self.store()
        self.source("example", "a")
        stop = threading.Event()
        timer = threading.Timer(4, stop.set)
        timer.start()
        self.addCleanup(timer.cancel)
        events = []

        def save(point, new):
            events.append(point)
            if point == 1:
                self.source("example", "b")
            else:
                stop.set()

        watch(store, "Auto", .05, .05, save, stop=stop)
        self.assertEqual(events, [1, 2])


class ReplayTests(Case):
    def test_failing_test_added_after_checkpoints(self):
        store = self.store()
        for value in [1, 0, 1, 0]:
            self.source("app.py", f"WORKS = {value}")
            store.capture("edit")
        self.source("tests/new.py", "import app\nassert app.WORKS")
        result = execute(store, store.ids(), ["@python", "-c", "exec(open('tests/new.py').read())"],
                         overlay=["tests"])
        self.assertEqual(result["last_pass"], 3)
        self.assertEqual(result["regressions"], [(1, 2), (3, 4)])
        self.assertNotIn("tests/new.py", store.get(1))
        self.assertEqual(exit_code(result), 1)

    def test_missing_binary(self):
        store = self.store()
        store.capture("baseline")
        result = execute(store, [1], ["undocore-command-does-not-exist-1234"])
        self.assertEqual(result["results"][0]["status"], "error")
        self.assertEqual(exit_code(result), 2)

    def test_timeout_excluded(self):
        store = self.store()
        store.capture("baseline")
        result = execute(store, [1], ["@python", "-c", "import time; time.sleep(10)"], timeout=.1)
        self.assertEqual(result["results"][0]["status"], "timeout")
        self.assertEqual(exit_code(result), 2)

    def test_repeat_disagreement(self):
        store = self.store()
        store.capture("baseline")
        flag = self.area / "flip"
        cmd = ["@python", "-c", "import pathlib,sys; p=pathlib.Path(sys.argv[1]);"
               " seen=p.exists(); p.touch(); sys.exit(int(seen))", str(flag)]
        result = execute(store, [1], cmd, repeat=2)
        self.assertEqual(result["results"][0]["status"], "flaky")
        self.assertEqual(exit_code(result), 2)

    def test_no_claim_across_gaps(self):
        rows = [{"point": i, "status": s} for i, s in [(1, "pass"), (3, "fail"),
                                                        (4, "pass"), (5, "timeout"), (6, "fail")]]
        self.assertEqual(summarize(rows), {"last_pass": 4, "regressions": []})

    def test_working_tree_clean_and_test_log_bounded(self):
        store = self.store()
        path = self.source("state", "clean")
        store.capture("one")
        result = execute(store, [1], ["@python", "-c", "open('state','w').write('changed'); print('x'*60000)"])
        self.assertEqual(path.read_text(), "clean")
        self.assertLessEqual(len(result["results"][0]["detail"]), 8192)
        self.assertEqual(list(store.folder.glob("lg-*")), [])

    def test_reject_overlay_outside_and_excluded(self):
        store = self.store()
        self.source(".env", "example")
        for path in ("../bad", ".env", ".", "missing"):
            with self.assertRaises(Problem):
                overlays(store, [path])

    def test_watch_appends_same_run(self):
        store = self.store()
        cmd = ["@python", "a.py"]
        self.source("a.py", "pass")
        store.capture("start")
        first = execute(store, [1], cmd)
        self.source("a.py", "raise SystemExit(1)")
        store.capture("changed")
        execute(store, [2], cmd, append_run=first["run"])
        runs = describe(store)["runs"]
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["regressions"], [(1, 2)])

    def test_report_and_html_escaping(self):
        store = self.store()
        store.capture("baseline")
        self.source("notes", "</script><b>HELLO</b>")
        store.capture("special <note>")
        page = report(store)
        doc = page.read_text(encoding="utf-8")
        self.assertNotIn("<b>HELLO</b>", doc)
        self.assertIn(r"\u003c/script>", doc)
        self.assertNotIn("__LG_JSON__", doc)
        with self.assertRaises(FileExistsError):
            report(store, page)

    def test_report_hashes_match_the_bundled_script_and_style(self):
        from base64 import b64encode
        from hashlib import sha256
        store = self.store()
        store.capture("baseline")
        doc = report(store).read_text(encoding="utf8")
        self.assertNotIn("'unsafe-inline'", doc)
        for tag in ("script", "style"):
            content = doc.split(f"<{tag}>")[1].split(f"</{tag}>")[0]
            fingerprint = b64encode(sha256(content.encode("utf8")).digest()).decode("ascii")
            self.assertIn(f"{tag}-src 'sha256-{fingerprint}'", doc)

    def test_json_cli_range(self):
        self.source("file", "ver1")
        self.cli("init", "--plain")
        self.source("file", "ver2")
        self.cli("snap", "v2")
        status, output = self.cli("replay", "--from", "2", "--json", "--", "@python", "-c", "print('ok')")
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(output)["last_pass"], 2)
        self.assertEqual(len(json.loads(self.cli("log", "--json")[1])), 2)

    def test_demo(self):
        game, recovered, html = demo()
        self.assertTrue(html.is_file())
        self.assertNotEqual((game / "gate.py").read_bytes(), (recovered / "gate.py").read_bytes())


if __name__ == "__main__":
    unittest.main()
