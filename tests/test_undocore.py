"""Exercise public UndoCore command names and machine-readable output."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import sys
from pathlib import Path
from unittest.mock import patch

from undocore import __version__
from undocore.__main__ import main
from test_history import Case


class Commands(Case):
    def read_json(self, *args, expected=0):
        code, text = self.cli(*args, "--json")
        self.assertEqual(code, expected)
        self.assertNotIn("\x1b", text)
        return json.loads(text)

    def test_help_and_version_need_no_project(self):
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main([]), 0)
        self.assertIn("undocore tui --demo", output.getvalue())
        version = io.StringIO()
        with redirect_stdout(version), self.assertRaises(SystemExit) as done:
            main(["--version"])
        self.assertEqual(done.exception.code, 0)
        self.assertEqual(version.getvalue().strip(), f"undocore {__version__}")

    def test_aliases_and_recent_history(self):
        self.source("text", "baseline")
        self.assertEqual(self.read_json("init", "--plain")["point"], 1)
        for number, command in enumerate(("save", "snap", "save"), 2):
            self.source("text", str(number))
            self.assertEqual(self.read_json(command, f"version {number}")["point"], number)
        all_rows = self.read_json("log")
        latest = self.read_json("history", "-n", "2")
        self.assertEqual([row["id"] for row in latest], [3, 4])
        self.assertEqual(latest, all_rows[-2:])
        self.assertEqual(self.read_json("log", "--limit", "1"), all_rows[-1:])
        self.assertEqual(self.read_json("history", "-n", "10"), all_rows)
        self.assertFalse(self.read_json("status")["dirty"])
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as invalid:
            self.cli("history", "-n", "0")
        self.assertEqual(invalid.exception.code, 2)

    def test_diff_json_and_stat(self):
        name = "two words.txt"
        self.source(name, "before\n")
        self.cli("init", "--plain")
        self.source(name, "after\n")
        self.cli("save")
        diff, = self.read_json("diff", "1", "2")
        self.assertEqual(diff["name"], name)
        self.assertEqual(diff["kind"], "modified")
        self.assertIn("-before\n+after", diff["diff"])
        self.assertEqual(self.read_json("diff", "1", "2", "--stat"), [dict(diff, diff="")])
        self.assertEqual(self.read_json("diff", "2", "2"), [])

    def test_replay_backup_and_recover_json(self):
        original = self.source("state", "pass")
        self.cli("init", "--plain")
        self.source("state", "fail")
        self.cli("save", "regression")
        code, text = self.cli("replay", "--json", "--", "@python", "-c",
                              "from pathlib import Path; raise SystemExit(Path('state').read_text() != 'pass')")
        self.assertEqual(code, 1)
        run = json.loads(text)
        self.assertEqual(run["last_pass"], 1)
        backup = self.area / "archive.db"
        self.assertEqual(Path(self.read_json("backup", str(backup))["path"]), backup)
        self.assertEqual(self.read_json("verify", "--backup", str(backup))["checkpoints"], 2)
        for command in ("recover", "restore"):
            destination = self.area / command
            data = self.read_json(command, "--last-pass", str(run["run"]), "--backup", str(backup),
                                  "--to", str(destination))
            self.assertEqual(data["point"], 1)
            self.assertEqual(Path(data["path"]), destination)
            self.assertEqual((destination / "state").read_bytes(), b"pass")
            self.assertEqual(original.read_bytes(), b"fail")

    @patch("undocore.integrations.hook_command", return_value=sys.executable)
    def test_short_client_commands_share_agent_configuration(self, _command):
        self.cli("init", "--plain")
        for client in ("codex", "claude"):
            with self.subTest(client=client):
                self.assertEqual(self.cli(client, "config"), self.cli("agent", "config", client))
                self.assertEqual(self.read_json(client, "status"), self.read_json("agent", "status")[client])
                self.cli(client, "install")
                self.assertEqual(self.read_json(client, "status")["hooks"], "installed")
                self.cli(client, "remove")
                self.assertEqual(self.read_json(client, "status")["hooks"], "missing")

    def test_client_launch_forwards_arguments_verbatim(self):
        for name in ("codex", "claude"):
            with patch("undocore.integrations.launch", return_value=17) as launch:
                self.assertEqual(self.cli(name, "launch", "--", "--version", "two words")[0], 17)
                launch.assert_called_once_with(str(self.root), name, ["--version", "two words"])
