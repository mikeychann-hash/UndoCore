"""Private history, opt-in encryption and execution settings, in disposable projects."""
import io
import os
import unittest
from contextlib import redirect_stderr
from importlib.util import find_spec
from unittest.mock import patch

from test_history import Case
from undocore.execution import _docker_args, client_environment, test_process as prepare_test
from undocore.replay import run_once
from undocore.storage import Problem, Store


class ExecutionTests(Case):
    def test_test_profile_is_private_and_temporary(self):
        store = self.store()
        self.source("sample", "ok")
        store.capture("ready")
        with patch.dict(os.environ, {"UNDOCORE_TEST_IMAGE": "", "UNDOCORE_SAMPLE_VAR": "example"}):
            script = ("import os; from pathlib import Path; "
                      "assert 'UNDOCORE_SAMPLE_VAR' not in os.environ; "
                      "assert Path.home() == Path(os.environ['TMP']); "
                      "assert Path('sample').read_text() == 'ok'; print(Path.home())")
            status, line = run_once(store, 1, ["@python", "-c", script], {}, 15)
            self.assertEqual(status, "pass", line)
            self.assertIn("test-profile-", line)
            self.assertFalse(list(store.folder.glob("test-profile-*")))
            self.assertNotIn("UNDOCORE_SAMPLE_VAR", client_environment())

    def test_automatic_host_tests_need_permission(self):
        with patch.dict(os.environ, {"UNDOCORE_TEST_IMAGE": ""}), redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit):
                self.cli("watch", "--", "@python", "hello.py")
            self.assertIn("--allow-host-tests", err.getvalue())

    def test_container_configuration_and_no_host_fallback(self):
        image = "example/tool@sha256:" + "a" * 64
        args = _docker_args("docker", image, self.root, ["@python", "hello.py"], "example")
        self.assertEqual(args[-3:], ["python3", image, "hello.py"])
        for flag in ("--network=none", "--pull=never", "--read-only", "--cap-drop=ALL"):
            self.assertIn(flag, args)
        with self.assertRaises(Problem):
            _docker_args("docker", "example/tool", self.root, ["hello"], "example")
        with patch.dict(os.environ, {"UNDOCORE_TEST_IMAGE": image}), patch("shutil.which", return_value=None):
            with self.assertRaisesRegex(Problem, "Docker is missing"):
                with prepare_test(["hello"], self.root):
                    self.fail("Expected the container request to stop")

    def test_private_history_reopens_and_restores_nested_files(self):
        self.source("src/sub/file", "saved")
        store = self.store()
        store.capture("original")
        if os.name == "nt":
            from undocore import winfiles
            with patch.object(winfiles, "_set", side_effect=AssertionError("unexpected ACL repair")):
                winfiles.restrict(store.folder, directory=True)
                winfiles.restrict(store.folder / "history.db", directory=False)
        else:
            self.assertEqual(store.folder.stat().st_mode & 0o777, 0o700)
            self.assertEqual((store.folder / "history.db").stat().st_mode & 0o777, 0o600)
        output = self.store().restore(1, self.area / "copy")
        self.assertEqual((output / "src/sub/file").read_text(), "saved")

    def test_require_signed_refuses_plain_backup(self):
        self.source("test", "example")
        store = self.store()
        store.capture("ready")
        path = store.backup(self.area / "plain.db")
        with self.assertRaisesRegex(Problem, "signed backup"):
            Store.from_backup(path, require_signed=True)


@unittest.skipUnless(find_spec("sqlcipher3") and find_spec("cryptography"), "requires protected extra")
class ProtectedTests(Case):
    def setUp(self):
        super().setUp()
        self.key = self.area / "project.key"
        env = patch.dict(os.environ, {"UNDOCORE_KEY_FILE": str(self.key), "UNDOCORE_PROTECT": ""})
        env.start()
        self.addCleanup(env.stop)
        self.source("src/sample", "first version")
        self.cli("keygen")

    def test_encrypted_history_backup_report_and_recovery(self):
        self.cli("init", "--plain", "--protected")
        self.source("src/sample", "second version")
        self.cli("save", "changed example")
        store = self.store()
        self.assertIsNotNone(store.protection)
        self.assertEqual(store.ids(), [1, 2])
        db = store.folder / "history.db"
        self.assertFalse(db.read_bytes().startswith(b"SQLite format 3"))
        saved = self.area / "archive.db"
        self.cli("backup", str(saved))
        self.assertTrue((self.area / "archive.db.sig").is_file())
        self.cli("verify", "--backup", str(saved), "--require-signed")
        copy = self.area / "recovery"
        self.cli("recover", "1", "--backup", str(saved), "--require-signed", "--to", str(copy))
        self.assertEqual((copy / "src/sample").read_text(), "first version")
        protected, html = self.area / "timeline.uc", self.area / "copy.html"
        self.cli("report", "--out", str(protected))
        self.assertNotIn(b"changed example", protected.read_bytes())
        self.cli("open-report", str(protected), "--out", str(html))
        self.assertIn(b"changed example", html.read_bytes())
        with self.assertRaisesRegex(Problem, "open-report"):
            self.cli("report", "--open")

    def test_encrypted_export_leaves_plain_database_unchanged(self):
        self.cli("init", "--plain")
        backup = self.area / "export.db"
        self.cli("backup", "--protected", str(backup))
        self.cli("verify", "--backup", str(backup), "--require-signed")
        self.assertFalse(backup.read_bytes().startswith(b"SQLite format 3"))
        self.assertIsNone(self.store().protection)
        with self.assertRaisesRegex(Problem, "Existing history"):
            self.cli("init", "--plain", "--protected")

    def test_desktop_protected_preview_and_reader(self):
        from contextlib import closing
        from undocore import live
        workspace = live.initialize(live.inspect_project(self.root), protected=True)
        with closing(workspace.reader()) as reader:
            self.assertIsNotNone(reader.protection)
            self.assertEqual(reader.ids(), [1])
        self.assertIn("Storage: encrypted", self.cli("status")[1])

    def test_original_key_and_signature_are_required(self):
        with patch.dict(os.environ, {"UNDOCORE_PROTECT": "1"}):
            self.cli("init", "--plain")
        with self.assertRaisesRegex(Problem, "already exists"):
            self.cli("keygen")
        saved = self.area / "saved.db"
        self.cli("backup", str(saved))
        with patch.dict(os.environ, {"UNDOCORE_KEY_FILE": str(self.area / "other.key")}):
            with self.assertRaisesRegex(Problem, "Key unavailable"):
                self.cli("status")
            self.cli("keygen")
            with self.assertRaisesRegex(Problem, "signature"):
                self.cli("verify", "--backup", str(saved))
        (self.area / "saved.db.sig").unlink()
        with self.assertRaisesRegex(Problem, "signature"):
            self.cli("verify", "--backup", str(saved))
