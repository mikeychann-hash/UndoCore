"""Independent check for a frozen UndoCore package. Interactive clients are opt-in."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile, BadZipFile

HERE = Path(__file__).resolve().parents[1]
NAMES = {"codex": "Codex", "claude": "Claude Code"}
WINDOWS = os.name == "nt"
PROMPT = "Follow TASK.txt"
VERSION = re.search(r'__version__ = "([^"]+)"', (HERE / "undocore/__init__.py").read_text(encoding="utf-8"))[1]


class CheckFailed(Exception):
    pass


def require(ok, reason):
    if not ok:
        raise CheckFailed(reason)


def run(args, folder, env, description, timeout=100):
    p = subprocess.run(args, env=env, cwd=folder, stdin=subprocess.DEVNULL, capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if p.returncode:
        # Keep raw child output, paths, prompts and transcripts out of the report.
        if p.stderr:
            print(p.stderr.strip()[-550:], file=sys.stderr)
        raise CheckFailed(f"{description} failed with exit code {p.returncode}")
    return p.stdout.strip()


def release_wheel(src):
    """Catch missing, stale or mixed release files before starting any client."""
    wheel = src / f"undocore-{VERSION}-py3-none-any.whl"
    portable = src / "UndoCore.pyz"
    require(wheel.is_file() and portable.is_file(), "Extract the complete release ZIP with the wheel and portable app.")
    with ZipFile(wheel) as whl, ZipFile(portable) as app:
        require(whl.testzip() is None and app.testzip() is None, "Damaged distribution file.")
        package = {n.removeprefix("undocore/") for n in whl.namelist() if n.startswith("undocore/")}
        runtime = {n.removeprefix("undocore/") for n in app.namelist() if n.startswith("undocore/")}
        require(package == runtime and {"__init__.py", "__main__.py", "viewer.html", "desktop-icons.png"} <= package,
                "The wheel and portable contents differ.")
        for name in runtime:
            require("/" not in name and chr(92) not in name and name not in ("", ".", ".."), "Unexpected runtime file")
            source = (src / "undocore" / name).read_bytes()
            require(source == app.read("undocore/" + name) == whl.read("undocore/" + name),
                    "The wheel, portable app and source differ.")
    return wheel


def prepare(base, record):
    src = HERE
    wheel = release_wheel(src)
    record("PASS  Matching runtime files. Wheel SHA-256 " + hashlib.sha256(wheel.read_bytes()).hexdigest())
    env = dict(os.environ, UNDOCORE_HOME=str(base/"history"), PYTHONUTF8="1",
               PIP_DISABLE_PIP_VERSION_CHECK="1", PIP_NO_INDEX="1", PYTHONDONTWRITEBYTECODE="1",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    for k in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_CONFIG_COUNT",
              "GIT_CONFIG_PARAMETERS", "GIT_TEMPLATE_DIR", "UNDOCORE_MAX_HISTORY_MIB", "PYTHONPATH",
              "PYTHONHOME", "PYTHONOPTIMIZE", "UNDOCORE_TEST_INSTALL", "VIRTUAL_ENV"):
        env.pop(k, None)
    require(shutil.which("git") is not None, "Install Git or put it on PATH first.")
    venv = base/"venv"
    run([sys.executable, "-I", "-m", "venv", str(venv)], base, env, "Temporary Python setup")
    binpath = venv/("Scripts" if WINDOWS else "bin")
    py = str(binpath/("python.exe" if WINDOWS else "python"))
    entry = str(binpath/("undocore.exe" if WINDOWS else "undocore"))
    run([py, "-I", "-m", "pip", "--isolated", "install", "--no-index", "--no-deps",
         "--no-cache-dir", str(wheel)], base, env, "Offline wheel installation")
    env["PATH"] = str(binpath) + os.pathsep + os.environ["PATH"]
    require(run([entry, "--version"], base, env, "Version") == "undocore " + VERSION, "Unexpected UndoCore version")
    record("PASS  Temporary offline install")
    script = src/"tests"/"clients_check.py"
    out = run([py, str(script), "--handlers-only"], base, env, "Synthetic hooks")
    require("Verified eight generated hook commands, nine checkpoints and both removals." in out,
            "Synthetic hook test was incomplete")
    record("PASS  Eight synthetic events, nine checkpoints and both hook removals")
    return env, entry, py, script


def available(name, base, setup, record):
    env, entry, py, script = setup
    if not shutil.which(name, path=env["PATH"]):
        record("MISSING  " + NAMES[name] + " is not on PATH")
        return False
    opt = "--skip-claude" if name == "codex" else "--skip-codex"
    out = run([py, str(script), opt], base, env, "Isolated " + NAMES[name] + " offline checks", 160)
    version = re.search(re.escape(NAMES[name]) + r" launcher passed \([^\n]*?(\d+\.\d+\.\d+[\w.-]*)", out)
    require(version and "Verified eight generated hook commands" in out, "Missing launcher evidence")
    if name == "codex":
        require("discovered 4 project hooks" in out and "discovered 0 project hooks" in out,
                "Codex discovery check incomplete")
        record("PASS  Codex discovered four hooks and zero after removal")
    record("PASS  " + NAMES[name] + " " + version[1] + " offline version launch")
    return True


def check_phase(base, setup, name, mode, record):
    env, entry, _, _ = setup
    label = NAMES[name]
    hook = mode == "hooks"
    work = base / (name + "-" + mode)
    work.mkdir()
    root = work / "Project"
    root.mkdir()
    run(["git", "init", "-q"], root, env, "Disposable Git project")
    text = root/"sample.txt"
    task = root/"TASK.txt"
    token = f"green-{name}-{mode}"
    editor = "apply_patch" if name == "codex" else "Edit"
    instructions = (f"Make just one edit using your built-in {editor} tool. Change the single line in sample.txt "
                    f"from ready to {token}. Keep the newline. Do not run shell commands, change any other "
                    "files or settings, or call UndoCore. When done, reply Done.\n").encode()
    task.write_bytes(instructions)
    text.write_bytes(b"baseline\n")
    run(["git", "add", "--", "sample.txt", "TASK.txt"], root, env, "Select two harmless test files")

    def lg(*args):
        return run([entry, *args], root, env, "UndoCore " + args[0])

    def info(*args):
        return json.loads(lg(*args, "--json"))

    first = info("init")
    require(first["files"] == 2 and first["point"] == 1 and Path(first["history"]).is_relative_to(base/"history"),
            "The disposable project was not initialized as expected")
    status = info("agent", "status")[name]
    require(status["hooks"] == "missing" and status["executable"], "Unexpected existing hooks or missing client")
    require(status["hook_command"] and os.path.samefile(status["hook_command"], entry), "The client PATH resolves another UndoCore")
    if hook:
        lg("agent", "install", name)
    try:
        if hook:
            require(info("agent","status")[name]["hooks"] == "installed", "Hook setup did not complete")
            print("\n1 / 2    PROJECT HOOKS    " + label)
            print("Only review this temporary project and its four UndoCore commands.")
            print("In the client, open /hooks and review the project hooks before the edit.")
            print("Expected commands for this project:")
            groups = json.loads((root / status["config"]).read_text(encoding="utf8"))["hooks"]
            for event in ("SessionStart", "PreToolUse", "PostToolUse", "Stop"):
                handler = groups[event][0]["hooks"][0]
                print("  ", handler["command"], *handler.get("args", []))
            args = [status["executable"]]
        else:
            print("\n2 / 2    LAUNCHER    " + label)
            print("This is a second, separate project with no UndoCore hooks.")
            args = [entry, "agent", "launch", name]
        print("Project", root)
        print("In the client enter exactly:", PROMPT)
        print("Allow only the sample.txt edit. When done, exit the client normally with /exit.")
        print("Do not make the edit yourself or start a watcher.")
        input("Press Enter to open the client, or Ctrl+C to cancel. ")
        text.write_bytes(b"ready\n")
        result = subprocess.run(args, cwd=root, env=env)
        require(result.returncode == 0, f"{label} exited with status {result.returncode}. Use /exit after the edit.")
        require(text.is_file() and not text.is_symlink(), "Missing or replaced sample file")
        actual = text.read_bytes()
        require(actual in (token.encode()+b"\n", token.encode()+b"\r\n"),
                "Expected edit missing. In the client enter Follow TASK.txt and allow the requested change.")
        require(task.read_bytes() == instructions, "The client modified the task instructions")
        rows = sorted(info("log"), key=lambda row: row["id"])
        prefix = label + " · "
        allowed = {"SessionStart","PreToolUse","PostToolUse","Stop"} if hook else {"Before launch","Editing","Exit"}
        require(rows and rows[0]["label"] == "Baseline" and
                all(r["label"] in {prefix+x for x in allowed} for r in rows[1:]),
                "Unexpected capture source. Stop any extra watchers or integrations.")
        events = [r["label"][len(prefix):] for r in rows[1:]]
        record(f"INFO  {label} {mode} saved labels — " + (", ".join(events) or "none"))
        if hook:
            require("PostToolUse" in events, "Missing PostToolUse. Check /hooks, client PATH and tool choice. A Stop alone is insufficient.")
            point = next(r["id"] for r in reversed(rows) if r["label"] == prefix+"PostToolUse")
        else:
            require(events and events[0]=="Before launch" and events[-1] in ("Editing","Exit"),
                    "Launcher did not record the final change")
            point = rows[-1]["id"]
        current = info("status")
        require(not current["dirty"], "The project changed after the latest checkpoint")
        require(current["files"] == 2, "Unexpected additional files in the disposable project")
        require(info("verify")["checkpoints"] == len(rows), "History verification failed")
        db = work/"backup.db"
        lg("backup", str(db))
        require(info("verify","--backup",str(db))["checkpoints"] == len(rows), "Backup verification failed")
        points = {1:b"baseline\n",point:actual,rows[-1]["id"]:actual}
        if not hook:
            points[rows[1]["id"]] = b"ready\n"
        for n, expected in points.items():
            target = work / ("copy-"+str(n))
            lg("restore",str(n),"--backup",str(db),"--to",str(target))
            require({p.name for p in target.iterdir()} == {"TASK.txt","sample.txt"} and
                    (target/"TASK.txt").read_bytes() == instructions, "Unexpected backup file selection")
            require((target/"sample.txt").read_bytes()==expected and text.read_bytes()==actual,
                    "Restore mismatch or original file changed")
        record(f"PASS  {label} {mode} edit at #{point}, clean exit, backup and exact restoration")
    finally:
        if hook:
            lg("agent", "remove", name)
            require(info("agent","status")[name]["hooks"] == "missing" and not (root/status["config"]).exists(),
                    "Could not confirm removal of the test project hooks")
            record("PASS  Temporary project hooks removed")


def approved(name):
    print("\n" + NAMES[name] + "    Optional live test")
    print("Two interactive sessions use your normal account and client settings.")
    print("The client may send prompts, project context and configured instructions to")
    print("its provider, save local history and use paid quota. Test projects contain")
    print("only generated fixtures and project settings. No prompts are sent by this script.")
    print("Keep local-only mode by pressing Enter. No change to your working projects.")
    word = "LIVE " + name.upper()
    return input(f"Type {word} to authorize these sessions, or press Enter to skip: ").strip() == word


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--guided",action="store_true",help="offer each interactive test after offline checks")
    parser.add_argument("--client",choices=tuple(NAMES),help="limit to a single client")
    args=parser.parse_args()
    if sys.version_info < (3,10):
        print("Use Python 3.10+.")
        return 1
    with tempfile.NamedTemporaryFile("w", prefix="UndoCore-results-",suffix=".txt",dir=HERE,
                                     encoding="utf-8",delete=False) as report:
        def record(s):
            print(s,flush=True)
            print(s,file=report,flush=True)
        print("Results file",report.name)
        record(f"UndoCore {VERSION} | "+platform.system()+" | Python "+platform.python_version()+" | "+datetime.now(timezone.utc).isoformat(timespec="seconds"))
        failed, missing = False, False
        clients = [args.client] if args.client else list(NAMES)
        try:
            with tempfile.TemporaryDirectory(prefix="lg-test-") as folder:
                base=Path(folder).resolve()
                setup=prepare(base,record)
                ready=[]
                for name in clients:
                    try:
                        if available(name,base,setup,record):
                            ready.append(name)
                        else:
                            missing=True
                    except (CheckFailed, OSError, subprocess.SubprocessError) as exc:
                        record("FAIL  "+NAMES[name]+" offline check — "+(str(exc) if isinstance(exc,CheckFailed) else type(exc).__name__))
                        failed=True
                for name in ready:
                    if not args.guided or not approved(name):
                        record("SKIPPED  "+NAMES[name]+" live sessions")
                        missing=True
                        continue
                    ok=True
                    for phase in ("hooks","launcher"):
                        try:
                            check_phase(base,setup,name,phase,record)
                        except (CheckFailed, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
                            record("FAIL  "+NAMES[name]+" "+phase+" — "+(str(exc) if isinstance(exc,CheckFailed) else type(exc).__name__))
                            failed=True
                            ok=False
                    if ok:
                        record("PASS  "+NAMES[name]+" interactive project hook and launcher checks")
        except (EOFError,KeyboardInterrupt):
            record("CANCELLED  Session interrupted")
            missing=True
        except (CheckFailed,OSError,ValueError,KeyError,BadZipFile,subprocess.SubprocessError) as exc:
            record("FAIL  "+(str(exc) if isinstance(exc,CheckFailed) else type(exc).__name__))
            failed=True
        verdict="FAILED" if failed else "INCOMPLETE" if missing else "PASSED"
        record("RESULT  "+verdict+" | Requested clients "+", ".join(clients))
        print("Local results",report.name)
        return 1 if failed else 2 if missing else 0


if __name__=="__main__":
    raise SystemExit(main())
