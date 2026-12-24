"""Run offline UndoCore release checks using temporary workspaces."""
from __future__ import annotations

import argparse
from contextlib import nullcontext
from datetime import datetime
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
VERSION = re.search(r'__version__ = "([^"]+)"', (ROOT / "undocore/__init__.py").read_text("utf-8"))[1]
ENGINES = ("chromium", "firefox", "webkit")


def open_report():
    prefix = datetime.now().strftime("UndoCore-Check-%Y%m%d-%H%M%S-")
    for folder in (ROOT, None):
        try:
            return tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", prefix=prefix,
                                               suffix=".txt", dir=folder, delete=False)
        except OSError:
            if folder is None:
                raise


def local_paths(text, scratch):
    for folder, alias in ((scratch, "<temp>"), (ROOT, "<release>"), (Path.home(), "<home>")):
        for path in (str(folder), folder.as_posix()):
            if len(path) > 1:
                text = text.replace(path, alias)
    return text


class Checks:
    def __init__(self, scratch, report):
        self.scratch = scratch
        self.report = report
        self.failures = []
        self.omissions = []
        self.env = {**os.environ, "UNDOCORE_HOME": str(scratch / "state"), "PYTHONUTF8": "1",
                    "PYTHONDONTWRITEBYTECODE": "1", "PIP_NO_INDEX": "1",
                    "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PYTHON_MANAGER_AUTOMATIC_INSTALL": "false",
                    "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
        for key in ("UNDOCORE_MAX_HISTORY_MIB", "PYTHONHOME", "PYTHONPATH", "UNDOCORE_TEST_INSTALL", "GIT_DIR", "GIT_INDEX_FILE",
                    "GIT_WORK_TREE", "GIT_COMMON_DIR", "PYTHONOPTIMIZE", "PYLAUNCHER_ALLOW_INSTALL",
                    "PYLAUNCHER_ALWAYS_INSTALL", "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS"):
            self.env.pop(key, None)

    def log(self, text):
        print(text, flush=True)
        if self.report is not None:
            print(local_paths(text, self.scratch), file=self.report, flush=True)

    def unavailable(self, name):
        self.omissions.append(name)
        self.log(f"UNAVAILABLE  {name}")

    def fail(self, name, detail):
        self.failures.append(name)
        self.log(f"FAIL  {name} ({detail})")
        return False

    def run(self, name, command, *, optional=False, check_terminal=False):
        self.log(f"\nRUN  {name}")
        try:
            result = subprocess.run(command, cwd=ROOT, env=self.env, timeout=900,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    encoding="utf-8", errors="replace")
        except (OSError, subprocess.SubprocessError) as exc:
            return self.fail(name, str(exc))
        if result.stdout:
            if len(result.stdout) > 64000:
                self.log("Earlier output truncated.")
            self.log(result.stdout[-64000:].rstrip())
        if optional and result.returncode == 77:
            self.unavailable(name)
            return False
        if result.returncode:
            return self.fail(name, f"exit {result.returncode}")
        if check_terminal and ("Recovery target: #4" not in result.stdout.splitlines() or "\x1b" in result.stdout):
            return self.fail(name, "expected recovery target #4 and plain text")
        self.log(f"PASS  {name}")
        return True

    def packaged_clients(self):
        wheel = ROOT / f"undocore-{VERSION}-py3-none-any.whl"
        if not wheel.is_file():
            self.unavailable("Installed client checks (use the complete release ZIP with its wheel)")
            return
        venv = self.scratch / "venv"
        python = str(venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
        if not self.run("Temporary Python environment", [sys.executable, "-m", "venv", str(venv)]):
            return
        if not self.run("Offline wheel installation", [python, "-I", "-m", "pip", "--isolated",
                        "install", "--no-index", "--no-deps", "--no-cache-dir", str(wheel)]):
            return
        handler = [python, "tests/clients_check.py"]
        self.run("Eight synthetic hook events", [*handler, "--handlers-only"])
        for exe, title, option in (("codex", "Codex discovery and launcher", "--skip-claude"),
                                   ("claude", "Claude Code launcher", "--skip-codex")):
            if shutil.which(exe):
                self.run(title, [*handler, option])
            else:
                self.unavailable(f"{title} ({exe} missing from PATH)")

    def execute(self, args):
        python = sys.executable
        self.log(f"UndoCore {VERSION} | {platform.system()} {platform.release()} | "
                 f"Python {platform.python_version()} | {datetime.now().astimezone().isoformat()}")
        self.log("A completed report ends with RESULT. All example projects are temporary.")
        self.run("File capture after edit", [python, "tests/windows_check.py", "--probe"])
        for dependency in ("git", "node"):
            if not shutil.which(dependency):
                self.fail(dependency, "missing from PATH")
        self.run("Automated suite", [python, "-W", "error::ResourceWarning", "-m",
                                    "unittest", "discover", "-s", "tests", "-v"])
        self.run("Viewer logic", ["node", "tests/viewer.cjs", "docs/UndoCore-Demo.html"])
        if args.no_desktop:
            self.unavailable("Native desktop (omitted by request)")
        else:
            self.run("Native desktop", [python, "tests/desktop_check.py"])
            self.run("Native window, preview and shutdown", [python, "tests/native_check.py"])
        portable = self.scratch / "UndoCore.pyz"
        if self.run("Portable build", [python, "scripts/build_portable.py", "--out", str(portable)]):
            self.run("Portable recovery", [python, str(portable), "demo"])
            self.run("Terminal dashboard", [python, str(portable), "tui", "--demo", "--once"],
                     check_terminal=True)
        if args.extended:
            if os.name == "nt":
                self.run("Windows command launcher and recovery", [python, "tests/windows_check.py"])
            else:
                self.unavailable("Windows command launcher (requires Windows)")
            bundled = ROOT / "UndoCore.pyz"
            if bundled.exists():
                self.run("Bundled portable recovery", [python, str(bundled), "demo"])
            else:
                self.unavailable("Bundled portable archive (requires release ZIP)")
            self.packaged_clients()
            for engine in ENGINES:
                self.run(f"Playwright {engine}", [python, "tests/browser_check.py", engine,
                                                  "--if-available"], optional=True)
        elif args.clients or args.codex_only:
            flags = ["--skip-claude"] if args.codex_only else []
            self.run("Installed client checks", [python, "tests/clients_check.py", *flags])
            if args.codex_only:
                self.unavailable("Claude Code executable (omitted by request)")
        self.log("\nNo model sessions or hosted checks were requested.")
        if self.omissions:
            self.log("Unverified checks — " + ", ".join(self.omissions))
        if self.failures:
            self.log("RESULT  FAILED — " + ", ".join(self.failures))
            return 1
        if self.omissions:
            self.log("RESULT  PARTIAL — selected checks passed, some checks were unavailable.")
        else:
            self.log("RESULT  Selected local checks passed. See docs/verification.md for release coverage.")
        return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-desktop", action="store_true", help="omit both native Tk checks")
    parser.add_argument("--report", action="store_true", help="save a new local text report")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--clients", action="store_true", help="require installed UndoCore, Codex and Claude CLIs")
    mode.add_argument("--codex-only", action="store_true", help="require installed UndoCore and Codex CLIs")
    mode.add_argument("--extended", action="store_true", help="check release ZIP and available local tools")
    args = parser.parse_args()
    if sys.version_info < (3, 10):
        parser.error("Use Python 3.10 or newer.")
    with open_report() if args.report else nullcontext() as report:
        if report:
            print(f"Local report — {report.name}", flush=True)
        with tempfile.TemporaryDirectory(prefix="uc-") as folder:
            result = Checks(Path(folder).resolve(), report).execute(args)
        if report:
            print(f"Local report — {report.name}", flush=True)
        return result


if __name__ == "__main__":
    raise SystemExit(main())
