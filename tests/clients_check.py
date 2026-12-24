"""Opt-in installed CLI smoke test. No prompts, login, or model sessions.

Install UndoCore and put both client CLIs on PATH for the default CI checks.
All modes exercise the eight generated handlers using synthetic event payloads.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory


CLIENTS = {
    "codex": ("Codex", ".codex/hooks.json"),
    "claude": ("Claude Code", ".claude/settings.local.json"),
}
EVENTS = ("SessionStart", "PreToolUse", "PostToolUse", "Stop")


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def isolated_environment(base):
    # Whitelist the minimum OS settings. Never inherit API keys, user profiles,
    # Python import paths, client sessions or a developer's UndoCore history.
    env = {key: os.environ[key] for key in ("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC",
                                           "PROCESSOR_ARCHITECTURE", "PROCESSOR_ARCHITEW6432")
           if key in os.environ}
    paths = os.get_exec_path()
    if os.name == "nt":
        # Windows npm installs .cmd shims alongside the extensionless shell scripts.
        env["PATHEXT"] = ".COM;.EXE;.BAT;.CMD"
        paths = [p.strip('"') for p in paths]
    if sys.prefix != sys.base_prefix:
        # A runner may invoke the venv interpreter directly without activating it.
        paths.insert(0, str(Path(sys.executable).parent))
    env["PATH"] = os.pathsep.join(p for p in paths if os.path.isabs(p))
    for dirname, keys in {
        "home": ("HOME", "USERPROFILE"),
        "tmp": ("TMPDIR", "TMP", "TEMP"),
        "config": ("XDG_CONFIG_HOME", "APPDATA"),
        "cache": ("XDG_CACHE_HOME", "LOCALAPPDATA"),
        "history": ("UNDOCORE_HOME",),
        "codex": ("CODEX_HOME",),
        "claude": ("CLAUDE_CONFIG_DIR",),
    }.items():
        folder = base / dirname
        folder.mkdir(mode=0o700)
        for key in keys:
            env[key] = str(folder)
    env.update(PYTHONUTF8="1", PYTHONNOUSERSITE="1", DISABLE_AUTOUPDATER="1",
               CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", DO_NOT_TRACK="1",
               HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1",
               NoDefaultCurrentDirectoryInExePath="1")
    return env


async def codex_hooks(executable, project, env):
    """Ask the installed client to parse the project hooks. Never start a thread or turn."""
    proc = await asyncio.create_subprocess_exec(
        executable, "app-server", "--listen", "stdio://", cwd=project, env=env,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    async def rpc(method, params, request_id=None):
        request = {"method": method, "params": params}
        if request_id is not None:
            request["id"] = request_id
        proc.stdin.write((json.dumps(request) + "\n").encode("utf-8"))
        await proc.stdin.drain()
        if request_id is None:
            return
        while line := await proc.stdout.readline():
            reply = json.loads(line)
            if reply.get("id") == request_id and "method" not in reply:
                check("result" in reply, f"Codex {method} failed: {reply.get('error')}")
                return reply["result"]
        raise RuntimeError(f"Codex app-server closed before responding to {method}")

    try:
        client = {"name": "undocore_check", "title": "UndoCore offline check", "version": "1.0.0"}
        server = await asyncio.wait_for(rpc("initialize", {"clientInfo": client}, 1), 20)
        check(Path(server["codexHome"]).resolve() == Path(env["CODEX_HOME"]),
              "Codex did not select the temporary profile")
        await rpc("initialized", {})
        result = await asyncio.wait_for(rpc("hooks/list", {"cwds": [str(project)]}, 2), 20)
        item, = result["data"]
        check(not item.get("errors") and not item.get("warnings"),
              f"Codex hook discovery errors: {item.get('errors')}, warnings: {item.get('warnings')}")
        return [hook for hook in item["hooks"] if hook["source"] == "project"]
    finally:
        proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), 5)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()


def check_codex_discovery(executable, project, env, config, groups):
    hooks = asyncio.run(codex_hooks(executable, project, env))
    check(len(hooks) == len(groups), f"Codex discovered {len(hooks)} of {len(groups)} project hooks")
    by_event = {hook["eventName"]: hook for hook in hooks}
    for event, (group,) in groups.items():
        hook = by_event[event[0].lower() + event[1:]]
        handler, = group["hooks"]
        check(Path(hook["sourcePath"]).resolve() == config and hook["enabled"]
              and hook["handlerType"] == "command" and hook["command"] == handler["command"]
              and hook.get("matcher") == group.get("matcher") and hook["timeoutSec"] == handler["timeout"],
              f"Codex parsed an unexpected {event} hook")
    print(f"Codex app-server discovered {len(hooks)} project hooks.")


def exercise(base, launchers):
    env = isolated_environment(base)
    # In particular, avoid resolving the source tree's undocore.cmd on Windows.
    entry = shutil.which("undocore.exe" if os.name == "nt" else "undocore", path=env["PATH"])
    check(entry, "Install UndoCore in the active environment and put it on PATH.")
    project = base / "example project"
    project.mkdir()
    if "codex" in launchers:
        # Trust only this disposable project. Leave each hook unapproved for review.
        profile = Path(env["CODEX_HOME"]) / "config.toml"
        profile.write_text('check_for_update_on_startup = false\n[analytics]\nenabled = false\n'
                           f'[projects.{json.dumps(str(project), ensure_ascii=False)}]\ntrust_level = "trusted"\n',
                           encoding="utf-8")
    source = project / "example.py"
    source.write_text("# baseline\n", encoding="utf-8")

    def run(*args, payload=""):
        proc = subprocess.run([entry, *args], cwd=project, env=env, text=True, encoding="utf-8",
                              input=payload, capture_output=True, timeout=45)
        check(proc.returncode == 0,
              f"undocore {' '.join(args)} exited {proc.returncode}: {proc.stderr.strip()}")
        return proc.stdout.strip()

    def info(*args):
        return json.loads(run(*args, "--json"))

    print(run("--version"))
    baseline = info("init", "--plain")
    check(baseline["files"] == 1 and Path(baseline["history"]).is_relative_to(base / "history"),
          "Expected one file and an isolated history")
    initial = info("agent", "status")
    for name in launchers:
        check(initial[name]["executable"], f"Install {CLIENTS[name][0]} and put {name} on PATH.")
    expected = ["Baseline"]
    for name, (label, relative) in CLIENTS.items():
        config = project / relative
        check(initial[name]["hooks"] == "missing", f"Unexpected pre-existing {relative}")
        run("agent", "install", name)
        row = info("agent", "status")[name]
        check(row["hooks"] == "installed" and os.path.samefile(row["installed_command"], entry),
              f"Bad {label} hook status or executable")
        groups = json.loads(config.read_text(encoding="utf-8"))["hooks"]
        check(set(groups) == set(EVENTS), f"Unexpected {label} events")
        if name == "codex" and name in launchers:
            check_codex_discovery(initial[name]["executable"], project, env, config, groups)
        for event in EVENTS:
            group, = groups[event]
            handler, = group["hooks"]
            if name == "claude":
                args = [handler["command"], *handler["args"]]
            else:
                args = shlex.split(handler["command"])
            check(args == [str(Path(entry).resolve()), "agent", "hook", name, event],
                  f"Unexpected {label} command for {event}")
            source.write_text(f"# {name} {event}\n", encoding="utf-8")
            payload = json.dumps({"cwd": str(project), "hook_event_name": event,
                                  "session_id": "offline-fixture", "tool_name": "Write"})
            check(run(*args[1:], payload=payload) == "", f"{label} emitted hook output")
            expected.append(f"{label} · {event}")
        run("agent", "remove", name)
        check(not config.exists() and info("agent", "status")[name]["hooks"] == "missing",
              f"{label} removal failed")
        if name == "codex" and name in launchers:
            check_codex_discovery(initial[name]["executable"], project, env, config, {})

    for name in launchers:
        version = run("agent", "launch", name, "--", "--version")
        check(re.search(r"\d+\.\d+\.\d+", version), f"Unexpected {name} version output")
        print(f"{CLIENTS[name][0]} launcher passed ({version})")
    for name, (label, _) in CLIENTS.items():
        if name not in launchers:
            print(f"{label} CLI checks skipped by request. Its four handlers were still exercised.")
    labels = [row["label"] for row in info("log")]
    check(labels == expected, f"Unexpected checkpoint history: {labels}")
    stats = info("verify")
    check(stats["checkpoints"] == stats["blobs"] == len(expected), f"Unexpected history: {stats}")
    check(not info("status")["dirty"], "Project differs from the final hook checkpoint")
    print("Verified eight generated hook commands, nine checkpoints and both removals.")


def selected_clients(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.set_defaults(launchers=tuple(CLIENTS))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--skip-codex", action="store_const", dest="launchers", const=("claude",),
                      help="run only the Claude Code launcher, skip native Codex discovery")
    mode.add_argument("--skip-claude", action="store_const", dest="launchers", const=("codex",),
                      help="run only the Codex launcher and its native discovery checks")
    mode.add_argument("--handlers-only", action="store_const", dest="launchers", const=(),
                      help="run the installed UndoCore handler checks without either client CLI")
    return parser.parse_args(argv).launchers


def main():
    launchers = selected_clients()
    with TemporaryDirectory(prefix="undocore-clients-") as temp:
        exercise(Path(temp).resolve(), launchers)


if __name__ == "__main__":
    main()
