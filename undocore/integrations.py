"""Opt-in local client hooks and foreground launchers for Codex and Claude Code."""
from __future__ import annotations

import json
import os
import shlex
import shutil
import sqlite3
import stat
import subprocess
import sys
import threading
import zlib
from contextlib import closing
from pathlib import Path

from .console import clean
from .execution import client_environment
from .replay import watch
from .storage import Problem, Store, digest, linked, location, project

CLIENTS = {
    "codex": ("Codex", ".codex/hooks.json", "apply_patch|Edit|Write|Bash"),
    "claude": ("Claude Code", ".claude/settings.local.json",
               "Edit|Write|MultiEdit|NotebookEdit|Bash|PowerShell"),
}
EVENTS = ("SessionStart", "PreToolUse", "PostToolUse", "Stop")
ERRORS = (Problem, OSError, ValueError, sqlite3.Error, zlib.error, RuntimeError)


def _client(name):
    if name not in CLIENTS:
        raise Problem("Choose codex or claude.")
    return CLIENTS[name]


def configuration(name, executable=None):
    """Keep the old portable template only to recognize previous installs."""
    _, _, matcher = _client(name)
    groups = {}
    for event in EVENTS:
        handler = {"type": "command", "command": f"undocore agent hook {name} {event}",
                   "timeout": 30}
        if executable:
            args = ["agent", "hook", name, event]
            if name == "claude":
                # Exec form passes the path and arguments separately, even on Windows.
                handler.update(command=executable, args=args)
            elif os.name == "nt":
                # Codex uses cmd.exe by default on Windows. Require a native entry point.
                if not executable.lower().endswith(".exe") or any(
                        c in executable for c in '"&|%<>!^$`\r\n'):
                    raise Problem("Choose a simple path to undocore.exe for Codex hooks.")
                handler["command"] = f'"{executable}" ' + " ".join(args)
            else:
                handler["command"] = shlex.join([executable, *args])
        if name == "claude":
            # In particular, keep PowerShell-only Windows setups observational.
            handler["onFailure"] = "continue"
        group = {"hooks": [handler]}
        if event in ("PreToolUse", "PostToolUse"):
            group["matcher"] = f"^({matcher})$"
        groups[event] = [group]
    return {"hooks": groups}


def _contents(name, executable=None):
    return (json.dumps(configuration(name, executable), indent=2) + "\n").encode("utf-8")


def _path(root, name):
    """Reject directory links, junctions and non-regular hook files."""
    target = root / _client(name)[1]
    for path in (target.parent, target):
        try:
            meta = path.lstat()
        except FileNotFoundError:
            continue
        is_regular = stat.S_ISREG(meta.st_mode) if path == target else stat.S_ISDIR(meta.st_mode)
        if linked(meta) or not is_regular:
            raise Problem(f"Unsupported configuration path: {path}")
    return target


def _receipt(root, name):
    _client(name)
    return location(root) / f"agent-{name}.receipt"


def _stamp(data, executable=None):
    # An old receipt consists of just the digest. A new one also records the
    # original executable so status/removal don't depend on today's PATH.
    stamp = digest(data).encode("ascii")
    if executable:
        stamp += b"\n" + json.dumps(executable).encode("ascii")
    return stamp


def _hook_record(root, name):
    try:
        target = _path(root, name)
        marker = _receipt(root, name)
        try:
            meta = marker.lstat()
        except FileNotFoundError:
            return ("custom" if target.exists() else "missing"), None
        if linked(meta) or not stat.S_ISREG(meta.st_mode) or meta.st_size > 65536:
            return "unavailable", None
        stamp = marker.read_bytes()
        _, sep, raw = stamp.partition(b"\n")
        executable = json.loads(raw) if sep else None
        if sep and (not isinstance(executable, str) or not os.path.isabs(executable)):
            return "unavailable", None
        data = _contents(name, executable)
        if stamp != _stamp(data, executable):
            return ("custom" if target.exists() else "unavailable"), None
        if not target.exists():
            return "missing", executable
        if target.stat().st_size != len(data) or target.read_bytes() != data:
            return "custom", None
        return "installed", executable
    except (Problem, OSError, ValueError, RecursionError):
        return "unavailable", None


def hook_command():
    """Find a native installation on an absolute PATH entry, ignoring the working directory."""
    entry = "undocore.exe" if os.name == "nt" else "undocore"
    for folder in os.get_exec_path():
        if os.path.isabs(folder):
            found = shutil.which(os.path.join(folder, entry))
            if found:
                return str(Path(found).resolve())
    return None


def _windows_warning(path):
    """Check the native launcher and its directory for ownership and broad write grants."""
    import ctypes

    unknown = "Windows couldn't confirm permissions. Review the command and folder before use."
    # Use only the system PowerShell, with fixed code. Pass the path as data.
    folder = ctypes.create_unicode_buffer(32768)
    if not ctypes.windll.kernel32.GetSystemDirectoryW(folder, len(folder)):
        return unknown
    system = Path(folder.value)
    powershell = system / "WindowsPowerShell/v1.0/powershell.exe"
    script = r"""
$ErrorActionPreference = 'Stop'
$sid = [System.Security.Principal.SecurityIdentifier]
$me = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$groups = @('S-1-1-0','S-1-5-11','S-1-5-32-545','S-1-5-32-546','S-1-5-4')
$rights = [System.Security.AccessControl.FileSystemRights]'WriteData,AppendData,Delete,DeleteSubdirectoriesAndFiles,ChangePermissions,TakeOwnership'
$other = $false
$shared = $false
foreach ($p in @($env:UNDOCORE_ENTRY, [System.IO.Path]::GetDirectoryName($env:UNDOCORE_ENTRY))) {
    $acl = Get-Acl -LiteralPath $p
    if ($acl.GetOwner($sid).Value -ne $me) { $other = $true }
    foreach ($rule in $acl.GetAccessRules($true, $true, $sid)) {
        if ($rule.AccessControlType -eq 'Allow' -and $rule.IdentityReference.Value -in $groups -and
                ($rule.FileSystemRights -band $rights)) { $shared = $true }
    }
}
if ($shared) { 'shared' } elseif ($other) { 'other' } else { 'owned' }
"""
    try:
        result = subprocess.run(
            [str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
            cwd=system, stdin=subprocess.DEVNULL, capture_output=True, timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW,
            env={**os.environ, "UNDOCORE_ENTRY": str(path),
                 "PSModulePath": str(powershell.parent / "Modules")})
    except (OSError, subprocess.TimeoutExpired):
        return unknown
    if result.returncode:
        return unknown
    return {b"owned": "", b"other": "Another account owns the command or its folder.",
            b"shared": "Windows reports a broad write grant on the command or its folder."
            }.get(result.stdout.strip(), unknown)


def _hook_warning(executable, *, installing=False):
    if not executable:
        return "Install UndoCore and put its command on PATH before adding hooks."
    path = Path(executable)
    if not path.is_file() or not os.access(path, os.X_OK):
        message = "The UndoCore executable is unavailable. Check the installation."
        if installing:
            raise Problem(message)
        return message
    if os.name == "nt":
        return _windows_warning(path)
    try:
        entries = path.stat(), path.parent.stat()
    except OSError:
        if installing:
            raise Problem("Cannot check permissions on the UndoCore installation.")
        return "Could not check the installation permissions."
    if any(item.st_mode & (stat.S_IWGRP | stat.S_IWOTH) for item in entries):
        message = "Other accounts may be able to change this installation."
        if installing:
            raise Problem(f"{message} Use a private installation. Check {executable}.")
        return message
    if any(item.st_uid != os.geteuid() for item in entries):
        return "Another account owns the command or its folder."
    return ""


def status(root):
    """Show each recorded hook path separately from the current PATH lookup."""
    root = Path(root).resolve(strict=True)
    info = {}
    candidate = hook_command()
    warnings = {}
    for name, (label, path, _) in CLIENTS.items():
        executable = shutil.which(name)
        state, installed = _hook_record(root, name)
        path_to_check = installed or candidate
        if path_to_check not in warnings:
            warnings[path_to_check] = _hook_warning(path_to_check)
        warning = warnings[path_to_check]
        if state == "installed" and not installed:
            warning = "Older hooks use PATH. Remove and reinstall to record an absolute path."
        info[name] = {"name": label, "config": path,
                      "executable": os.path.abspath(executable) if executable else None,
                      "hooks": state, "hook_command": candidate,
                      "installed_command": installed if state == "installed" else None,
                      "hook_warning": warning}
    return info


def _new_file(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def install(root, name, *, expected=None):
    """Create a new opt-in project config. Never merge or overwrite an existing file."""
    root = Path(root).resolve(strict=True)
    target = _path(root, name)
    label, config, _ = _client(name)
    current, recorded = _hook_record(root, name)
    if current == "installed":
        return f"{label} hooks already installed. Review {clean(recorded or 'undocore on PATH')} in /hooks."
    if current == "unavailable":
        raise Problem(f"Check permissions on {config} and the installation record at {_receipt(root, name)}.")
    if current != "missing":
        raise Problem(f"Preserved existing {config}. Use 'undocore agent config {name}' to review a manual merge.")
    active, mode = project(root)
    if active != root:
        raise Problem("Select the initialized project root.")
    with closing(Store(root, mode)):
        marker = _receipt(root, name)
        executable = hook_command()
        if not executable:
            raise Problem(_hook_warning(None))
        if expected is not None and executable != expected:
            raise Problem("The UndoCore path changed. Reopen Agents and review the new path.")
        if clean(executable) != executable:
            raise Problem("Choose an UndoCore installation with a printable path.")
        warning = _hook_warning(executable, installing=True)
        data = _contents(name, executable)
        stamp = _stamp(data, executable)
        target.parent.mkdir(mode=0o700, exist_ok=True)
        _path(root, name)
        _new_file(target, data)
        try:
            # A manually deleted file can leave its matching receipt behind.
            if marker.exists():
                if recorded != executable or marker.read_bytes() != stamp:
                    raise Problem(f"Conflicting installation record: {marker}")
            else:
                _new_file(marker, stamp)
        except BaseException:
            if _path(root, name).read_bytes() == data:
                target.unlink()
            raise
    note = f"\n{warning}" if warning else ""
    return (f"Created {config}. Hooks run {executable}.{note}\n"
            f"Reopen {label} and review /hooks. Keep this machine-specific file local.")


def remove(root, name):
    """Remove only an unchanged file for which this workspace has a receipt."""
    root = Path(root).resolve(strict=True)
    label, config, _ = _client(name)
    target = _path(root, name)
    state, _ = _hook_record(root, name)
    if state == "missing":
        return f"No {label} hook file found."
    if state != "installed":
        raise Problem(f"Preserved {config}. Remove only the UndoCore entries manually.")
    target.unlink()
    _receipt(root, name).unlink(missing_ok=True)
    return f"Removed {config}. Reopen {label} to reload its hooks."


def _hook(path, name, event):
    """Hook handlers observe only the actual working folder and fixed event label."""
    label = _client(name)[0]
    if event not in EVENTS:
        raise Problem("Unsupported hook event.")
    try:
        # Input can include prompts, tool arguments and transcripts. Do not parse or log it.
        stream = getattr(sys.stdin, "buffer", sys.stdin)
        if stream is not None and not stream.isatty():
            while stream.read(65536):
                pass
        root, mode = project(path)
        with closing(Store(root, mode)) as store:
            store.capture(f"{label} · {event}")
    except ERRORS:
        # A hook must never block a tool call, inject model context or change approval.
        print("UndoCore could not save a checkpoint. Check undocore status.", file=sys.stderr)
        return 1
    return 0


def launch(root, name, command=()):
    """Keep the terminal attached to the native CLI and record local workspace edits."""
    root, mode = project(root)
    label, _, _ = _client(name)
    executable = shutil.which(name)
    if not executable:
        raise Problem(f"{label} CLI was not found. Put {name} on PATH and retry.")
    executable = os.path.abspath(executable)
    if os.name == "nt" and executable.lower().endswith((".bat", ".cmd")):
        if any(any(c in arg for c in '"&|%<>!^()\r\n') for arg in command):
            raise Problem("Use the interactive prompt for special characters with Windows batch launchers.")
    stop = threading.Event()
    ready = threading.Event()
    failures = []

    def monitor():
        try:
            with closing(Store(root, mode)) as watcher:
                watch(watcher, f"{label} · Editing", .4, 1, lambda *_: ready.set(), stop=stop)
        except Exception as exc:
            failures.append(str(exc))
        finally:
            ready.set()

    with closing(Store(root, mode)) as store:
        point, _, _ = store.capture(f"{label} · Before launch")
        guard = threading.Thread(target=monitor, name="undocore-monitor", daemon=True)
        guard.start()
        try:
            ready.wait()
            if failures:
                raise Problem(f"Could not start the watcher: {failures[0]}")
            print(f"UndoCore · {label} · starting from #{point}", file=sys.stderr, flush=True)
            result = subprocess.run([executable, *command], cwd=root, env=client_environment(), check=False)
        finally:
            stop.set()
            guard.join()
            try:
                last, _, _ = store.capture(f"{label} · Exit")
                print(f"UndoCore · {label} · latest checkpoint #{last}", file=sys.stderr)
            except ERRORS as exc:
                failures.append(f"Final capture failed: {exc}")
            for message in failures:
                print(f"UndoCore recording warning: {message}", file=sys.stderr)
    code = result.returncode
    return (128 - code if code < 0 else code) or (2 if failures else 0)


def add_parsers(sub):
    group = sub.add_parser("agent", help="use Codex or Claude Code with local checkpoints")
    commands = group.add_subparsers(dest="agent_action", required=True)
    show = commands.add_parser("status", help="show client availability and hook configuration")
    show.add_argument("--json", action="store_true", help="machine-readable output")
    for action, description in (
            ("launch", "start a client and watch edits, optionally append -- CLIENT_ARGUMENTS"),
            ("config", "print a project hook configuration without changing files"),
            ("install", "create a missing project hook configuration"),
            ("remove", "remove only the unchanged configuration UndoCore installed"),
            ("hook", "record a checkpoint for a native client event")):
        parser = commands.add_parser(action, help=description)
        parser.add_argument("client", choices=tuple(CLIENTS))
        if action == "hook":
            parser.add_argument("event", choices=EVENTS)


def dispatch(args, command=()):
    action = args.agent_action
    if command and action != "launch":
        raise Problem("Only agent launch accepts client arguments after --.")
    if action == "config":
        path = hook_command()
        if not path:
            raise Problem(_hook_warning(None))
        print(json.dumps(configuration(args.client, path), indent=2))
    elif action == "hook":
        return _hook(args.project, args.client, args.event)
    elif action == "launch":
        return launch(args.project, args.client, command)
    else:
        root, _ = project(args.project)
        if action == "status":
            info = status(root)
            selected = getattr(args, "client", None)
            if args.json:
                print(json.dumps(info[selected] if selected else info))
            else:
                for client in ([info[selected]] if selected else info.values()):
                    cli = client["executable"] or "not found"
                    print(f"{client['name']} · {cli} · {client['hooks']} · {client['config']}")
                    path = client["installed_command"] or client["hook_command"]
                    if path:
                        print(f"  UndoCore executable · {clean(path)}")
                    if client["hook_warning"]:
                        print("  " + client["hook_warning"])
        elif action == "install":
            print(install(root, args.client))
        elif action == "remove":
            print(remove(root, args.client))
        else:
            raise Problem("Unsupported agent command.")
    return 0
