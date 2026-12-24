"""Offline contract tests. Client fixtures never create or use model sessions."""
from __future__ import annotations

import io
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import unittest
import zlib
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

import clients_check
from undocore import integrations as agents
from undocore.storage import LEGACY_NAME, Problem
from test_history import Case

SOURCE = Path(__file__).resolve().parents[1]


class HookTests(Case):
    def setUp(self):
        super().setUp()
        self.history = self.store()
        self.history.capture("Baseline")
        folder = self.area / "test tools"
        folder.mkdir(mode=0o700)
        self.entry = folder / ("undocore.exe" if os.name == "nt" else "undocore")
        self.entry.write_bytes(b"test fixture")
        self.entry.chmod(0o700)
        tools = patch.dict(os.environ, {"PATH": str(folder) + os.pathsep + os.environ["PATH"]})
        tools.start()
        self.addCleanup(tools.stop)

    def test_fixed_commands_and_event_matchers(self):
        for name, expected in (("codex", "apply_patch"), ("claude", "NotebookEdit")):
            with self.subTest(client=name):
                code, text = self.cli("agent", "config", name)
                self.assertEqual(code, 0)
                self.assertNotIn(str(self.root), text)
                events = json.loads(text)["hooks"]
                self.assertEqual(set(events), {"SessionStart", "PreToolUse", "PostToolUse", "Stop"})
                for event, (group,) in events.items():
                    handler, = group["hooks"]
                    self.assertEqual(handler["type"], "command")
                    if name == "claude":
                        self.assertEqual(handler["onFailure"], "continue")
                        self.assertEqual(handler["command"], str(self.entry))
                        self.assertEqual(handler["args"], ["agent", "hook", name, event])
                    else:
                        self.assertEqual(shlex.split(handler["command"]),
                                         [str(self.entry), "agent", "hook", name, event])
                    if event in {"PreToolUse", "PostToolUse"}:
                        for tool in (expected, "Bash", "Edit", "Write"):
                            self.assertRegex(tool, group["matcher"])
                        self.assertIsNone(re.search(group["matcher"], "Read"))
                    else:
                        self.assertNotIn("matcher", group)
                self.assertEqual(agents.status(self.root)[name]["hooks"], "missing")

    def test_project_install_status_and_removal(self):
        for name, target in (("codex", ".codex/hooks.json"), ("claude", ".claude/settings.local.json")):
            with self.subTest(client=name):
                path = self.root / target
                self.assertEqual(self.cli("agent", "install", name)[0], 0)
                self.assertEqual(json.loads(path.read_bytes()), agents.configuration(name, str(self.entry)))
                stamp = path.stat().st_mtime_ns
                self.cli("agent", "install", name)
                self.assertEqual(path.stat().st_mtime_ns, stamp)
                row = json.loads(self.cli("agent", "status", "--json")[1])[name]
                self.assertEqual((row["config"], row["hooks"]), (target, "installed"))
                self.assertEqual(self.cli("agent", "remove", name)[0], 0)
                self.assertFalse(path.exists())
                self.assertEqual(self.cli("agent", "remove", name)[0], 0)
                self.assertEqual(agents.status(self.root)[name]["hooks"], "missing")

    def test_install_records_path_and_removal_survives_a_path_change(self):
        for name in agents.CLIENTS:
            with self.subTest(client=name):
                text = agents.install(self.root, name)
                self.assertIn(str(self.entry), text)
                self.assertEqual(json.loads(self.cli(name, "config")[1]),
                                 json.loads((self.root / agents.CLIENTS[name][1]).read_bytes()))
                with patch.dict(os.environ, {"PATH": ""}):
                    row = agents.status(self.root)[name]
                    self.assertEqual(row["hooks"], "installed")
                    self.assertIsNone(row["hook_command"])
                    self.assertEqual(row["installed_command"], str(self.entry))
                    agents.remove(self.root, name)

    def test_old_portable_receipts_still_allow_removal(self):
        for name in agents.CLIENTS:
            data = agents._contents(name)
            path = self.source(agents.CLIENTS[name][1], data)
            agents._receipt(self.root, name).write_bytes(agents.digest(data).encode("ascii"))
            row = agents.status(self.root)[name]
            self.assertEqual(row["hooks"], "installed")
            self.assertIn("PATH", row["hook_warning"])
            agents.remove(self.root, name)
            self.assertFalse(path.exists())

    def test_no_hook_config_if_executable_missing_or_changed(self):
        with patch.dict(os.environ, {"PATH": ""}), self.assertRaisesRegex(Problem, "PATH"):
            agents.install(self.root, "codex")
        with self.assertRaisesRegex(Problem, "path changed"):
            agents.install(self.root, "codex", expected="another installation")
        self.assertFalse((self.root / ".codex/hooks.json").exists())

    @unittest.skipUnless(os.name == "posix", "POSIX installation permissions")
    def test_hooks_require_a_private_or_managed_installation(self):
        self.entry.parent.chmod(0o775)
        self.assertIn("Other accounts", agents.status(self.root)["claude"]["hook_warning"])
        with self.assertRaisesRegex(Problem, "private installation"):
            agents.install(self.root, "claude")
        self.assertFalse((self.root / ".claude/settings.local.json").exists())

    def test_hook_command_ignores_relative_path_entries(self):
        with patch.object(agents.os, "get_exec_path", return_value=["", ".", "bin"]), \
                patch.object(agents.shutil, "which") as lookup:
            self.assertIsNone(agents.hook_command())
            lookup.assert_not_called()

    def test_previous_hooks_and_receipts_are_preserved(self):
        for name in agents.CLIENTS:
            legacy = agents._contents(name).replace(b"undocore agent hook", (LEGACY_NAME + " agent hook").encode())
            target = self.source(agents.CLIENTS[name][1], legacy)
            receipt = agents._receipt(self.root, name)
            stamp = agents.digest(legacy).encode("ascii")
            receipt.write_bytes(stamp)
            self.assertEqual(agents.status(self.root)[name]["hooks"], "custom")
            for action in (agents.install, agents.remove):
                with self.assertRaises(Problem):
                    action(self.root, name)
                self.assertEqual(target.read_bytes(), legacy)
                self.assertEqual(receipt.read_bytes(), stamp)

    def test_restore_manually_deleted_hook_file(self):
        agents.install(self.root, "codex")
        target = self.root / ".codex/hooks.json"
        target.unlink()
        agents.install(self.root, "codex")
        self.assertEqual(agents.status(self.root)["codex"]["hooks"], "installed")

    def test_refuse_preexisting_custom_config_even_with_identical_bytes(self):
        for name in agents.CLIENTS:
            with self.subTest(client=name):
                target = self.source(agents.CLIENTS[name][1], agents._contents(name))
                for data in (target.read_bytes(), b'{"hooks": {}}', b"{invalid", b""):
                    target.write_bytes(data)
                    self.assertEqual(agents.status(self.root)[name]["hooks"], "custom")
                    for action in ("install", "remove"):
                        with self.assertRaises(Problem):
                            self.cli("agent", action, name)
                        self.assertEqual(target.read_bytes(), data)

    def test_refuse_edited_config_after_install(self):
        for name in agents.CLIENTS:
            agents.install(self.root, name)
            path = self.root / agents.CLIENTS[name][1]
            data = path.read_bytes() + b"\n"
            path.write_bytes(data)
            with self.assertRaises(Problem):
                agents.remove(self.root, name)
            with self.assertRaises(Problem):
                agents.install(self.root, name)
            self.assertEqual(path.read_bytes(), data)

    def test_skip_symlinked_config_directory(self):
        outside = self.area / "other directory"
        outside.mkdir()
        try:
            (self.root / ".codex").symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("Local filesystem cannot create links")
        self.assertEqual(agents.status(self.root)["codex"]["hooks"], "unavailable")
        for action in (agents.install, agents.remove):
            with self.assertRaises(Problem):
                action(self.root, "codex")
        self.assertFalse((outside / "hooks.json").exists())

    def test_failed_receipt_does_not_leave_active_configuration(self):
        marker = self.history.folder / "agent-claude.receipt"
        marker.write_text("different")
        self.assertEqual(agents.status(self.root)["claude"]["hooks"], "unavailable")
        with self.assertRaises(Problem):
            agents.install(self.root, "claude")
        self.assertEqual(marker.read_text(), "different")
        self.assertFalse((self.root / ".claude/settings.local.json").exists())

    def test_receipt_write_error_rolls_back_new_configuration(self):
        write = agents._new_file

        def fail_receipt(path, data):
            if path.suffix == ".receipt":
                raise OSError("no space left")
            write(path, data)

        with patch.object(agents, "_new_file", fail_receipt), self.assertRaises(OSError):
            agents.install(self.root, "codex")
        self.assertFalse((self.root / ".codex/hooks.json").exists())
        self.assertEqual(agents.status(self.root)["codex"]["hooks"], "missing")

    def test_no_global_config_writes(self):
        with patch.dict(os.environ, {"CODEX_HOME": str(self.area / "prefs"),
                                     "CLAUDE_CONFIG_DIR": str(self.area / "prefs")}):
            for name in agents.CLIENTS:
                agents.install(self.root, name)
                agents.remove(self.root, name)
        self.assertFalse((self.area / "prefs").exists())

    def test_cli_hook_runs_in_actual_project_and_ignores_payload(self):
        subdir = self.root / "src"
        subdir.mkdir()
        payload = json.dumps({"cwd": str(self.area), "prompt": "private-text-never-save",
                              "tool_input": {"command": "ignored"}, "session_id": "fictional"})
        for name, label in [("codex", "Codex"), ("claude", "Claude Code")]:
            for event in agents.EVENTS:
                self.source("src/main.py", f"# {name} {event}")
                with patch.object(sys, "stdin", io.StringIO(payload)):
                    self.assertEqual(agents._hook(subdir, name, event), 0)
                last = self.history.db.execute("SELECT label FROM points ORDER BY id DESC LIMIT 1").fetchone()
                self.assertEqual(last[0], f"{label} · {event}")
                previous = self.history.ids()
                with patch.object(sys, "stdin", io.StringIO(payload)):
                    self.assertEqual(self.cli("agent", "hook", name, event), (0, ""))
                self.assertEqual(previous, self.history.ids())
        self.assertNotIn(b"private-text-never-save", (self.history.folder / "history.db").read_bytes())

    def test_hook_skips_uninitialized_workspaces_without_blocking(self):
        unrelated = self.area / "fresh"
        unrelated.mkdir()
        err = io.StringIO()
        with patch.object(sys, "stdin", io.StringIO("{}")), redirect_stderr(err):
            self.assertEqual(agents._hook(unrelated, "codex", "Stop"), 1)
        self.assertNotIn(str(unrelated), err.getvalue())
        self.assertFalse(list(unrelated.iterdir()))

    def test_hook_capture_error_is_nonblocking_and_private(self):
        err = io.StringIO()
        with patch.object(sys, "stdin", io.StringIO("{}")), redirect_stderr(err), \
                patch.object(agents.Store, "capture", side_effect=zlib.error("sensitive path")):
            self.assertEqual(self.cli("agent", "hook", "claude", "PreToolUse"), (1, ""))
        self.assertNotIn("sensitive path", err.getvalue())
        self.assertIn("undocore status", err.getvalue())

    def test_real_portable_hook_in_another_directory(self):
        location = self.area / "portable copy.pyz"
        subprocess.run([sys.executable, str(SOURCE / "scripts/build_portable.py"),
                        "--out", str(location)], check=True, capture_output=True)
        self.source("src/check", "ready")
        for name in agents.CLIENTS:
            self.source("src/check", name)
            args = shlex.split(agents.configuration(name)["hooks"]["Stop"][0]["hooks"][0]["command"])
            proc = subprocess.run([sys.executable, str(location), *args[1:]], cwd=self.root / "src",
                                  input=b'{"hook_event_name": "Stop"}', capture_output=True, timeout=30)
            self.assertEqual((proc.returncode, proc.stdout), (0, b""), proc.stderr)
        self.assertEqual(self.history.ids(), [1, 2, 3])


class LauncherTests(Case):
    def test_offline_client_check_modes(self):
        self.assertEqual(clients_check.selected_clients([]), ("codex", "claude"))
        self.assertEqual(clients_check.selected_clients(["--skip-codex"]), ("claude",))
        self.assertEqual(clients_check.selected_clients(["--skip-claude"]), ("codex",))
        self.assertEqual(clients_check.selected_clients(["--handlers-only"]), ())
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            clients_check.selected_clients(["--skip-codex", "--skip-claude"])

    def test_version_launcher_uses_installed_shim_in_path_with_spaces(self):
        home = self.area / "temporary profiles"
        home.mkdir()
        shims = self.area / "npm shims"
        shims.mkdir()
        env = clients_check.isolated_environment(home)
        env["PATH"] = str(shims)  # Never run a real client from the developer's PATH.
        env["UNDOCORE_HOME"] = os.environ["UNDOCORE_HOME"]
        self.source("test.txt", "example")
        history = self.store()
        for name in agents.CLIENTS:
            with self.subTest(name=name):
                if os.name == "nt":
                    # Windows npm installs an extensionless shell script beside the .cmd shim.
                    (shims / name).write_text("#!/bin/sh\nexit 9\n", encoding="ascii")
                    (shims / f"{name}.cmd").write_text(
                        '@echo off\nif not "%~1"=="--version" exit /b 8\n'
                        'if not "%~2"=="" exit /b 7\necho %~n0 1.2.3\n', encoding="ascii")
                else:
                    shim = shims / name
                    shim.write_text('#!/bin/sh\n[ "$#" -eq 1 ] && [ "$1" = "--version" ] || exit 8\n'
                                    f'echo "{name} 1.2.3"\n', encoding="ascii")
                    shim.chmod(0o700)
                args = [sys.executable, str(SOURCE / "run_undocore.py"), "agent", "launch",
                        name, "--", "--version"]
                proc = subprocess.run(args, cwd=self.root, env=env, capture_output=True, timeout=30)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(proc.stdout.strip(), f"{name} 1.2.3".encode())
        self.assertEqual(history.ids(), [1])

    def test_cli_missing_client_is_actionable(self):
        self.store()
        with patch.object(agents.shutil, "which", return_value=None):
            with self.assertRaisesRegex(Problem, "not found"):
                agents.launch(self.root, "claude")
            self.assertIsNone(agents.status(self.root)["codex"]["executable"])

    def test_client_arguments_only_after_launch(self):
        self.store()
        with self.assertRaisesRegex(Problem, "Only agent launch"):
            self.cli("agent", "status", "--", "--version")

    def test_wrapper_records_start_and_exit_and_preserves_client_exit_code(self):
        history = self.store()
        script = self.area / "toy agent.py"
        script.write_text(
            "import pathlib,sys\n"
            "assert sys.argv[1:]==['--example', 'with spaces', '--', 'end']\n"
            "pathlib.Path('app.py').write_text('change')\n"
            "raise SystemExit(17)\n"
        )
        for name in agents.CLIENTS:
            with self.subTest(name=name):
                self.source("app.py", "prepare " + name)
                with patch.object(agents.shutil, "which", return_value=sys.executable), redirect_stderr(io.StringIO()):
                    result, _ = self.cli("agent", "launch", name, "--", str(script),
                                         "--example", "with spaces", "--", "end")
                self.assertEqual(result, 17)
                old, new = history.ids()[-2:]
                self.assertEqual(history.blob(history.get(old)["app.py"][0]), ("prepare " + name).encode())
                self.assertEqual(history.blob(history.get(new)["app.py"][0]), b"change")
                self.assertFalse(any(t.name == "undocore-monitor" for t in threading.enumerate()))

    def test_wrapper_captures_intermediate_edits_before_exit(self):
        history = self.store()
        self.source("main", "start")
        script = self.area / "toy.py"
        script.write_text(
            "import pathlib,sys,sqlite3,time\n"
            "p=pathlib.Path('main')\n"
            "p.write_text('intermediate')\n"
            "db=sqlite3.connect(sys.argv[1])\n"
            "limit=time.monotonic()+15\n"
            "while db.execute('SELECT count(*) FROM points').fetchone()[0]<2:\n"
            "    if time.monotonic()>limit: sys.exit(6)\n"
            "    time.sleep(.1)\n"
            "db.close()\n"
            "p.write_text('finished')\n"
        )
        with patch.object(agents.shutil, "which", return_value=sys.executable), redirect_stderr(io.StringIO()):
            result = agents.launch(self.root, "codex", [str(script), str(history.folder / "history.db")])
        self.assertEqual(result, 0)
        self.assertEqual([history.blob(history.get(p)["main"][0]) for p in history.ids()],
                         [b"start", b"intermediate", b"finished"])

    def test_nonzero_monitor_error_before_launch(self):
        self.store()
        with patch.object(agents.shutil, "which", return_value=sys.executable), \
                patch.object(agents, "watch", side_effect=Problem("watch disabled")), \
                patch.object(agents.subprocess, "run") as run, redirect_stderr(io.StringIO()):
            with self.assertRaisesRegex(Problem, "Could not start"):
                agents.launch(self.root, "codex", [])
            run.assert_not_called()

    def test_capture_after_client_interruption(self):
        history = self.store()
        self.source("code", "original")

        def client(*args, **kwargs):
            self.source("code", "late write")
            raise KeyboardInterrupt

        with patch.object(agents.shutil, "which", return_value=sys.executable), \
                patch.object(agents.subprocess, "run", client), redirect_stderr(io.StringIO()):
            with self.assertRaises(KeyboardInterrupt):
                agents.launch(self.root, "claude", [])
        self.assertEqual(history.blob(history.get(2)["code"][0]), b"late write")
        self.assertFalse(any(t.name == "undocore-monitor" for t in threading.enumerate()))
