"""Exercise the Windows batch launcher in a disposable checkout and project."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))


def capture_probe(base):
    """Report only metadata field names, then exercise the release's reader."""
    from undocore.storage import key_for, read_file

    path = base / "probe.cmd"
    path.write_bytes(b"@echo one\r\n")
    time.sleep(.05)
    current = b"@echo two\r\n"
    path.write_bytes(current)
    info = path.lstat()
    with path.open("rb") as stream:
        handle = os.fstat(stream.fileno())
    fields = ("st_size", "st_mtime_ns", "st_dev", "st_ino", "st_ctime_ns", "st_mode")
    different = [key for key in fields if getattr(info, key) != getattr(handle, key)]
    print("Path and handle differences — " + (", ".join(different) or "none"), flush=True)
    require(read_file(base, path.name, key_for(info)) == current, "Wrong file contents after edit")
    print("Read the exact bytes after a same-size edit.")


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def contents(folder):
    return {path.relative_to(folder).as_posix(): path.read_bytes()
            for path in folder.rglob("*") if path.is_file()}


def exercise(base, launcher):
    project = base / "My project"
    backup = base / "Saved history.db"
    restored = base / "Recovered copy"
    original = {
        "nested folder/bytes.bin": bytes(range(256)) * 16,
        "nested folder/example.cmd": b"@echo off\r\necho hello\r\n",
        "gate.txt": b"open\r\nready\r\n",
        "check gate.py": (b"from pathlib import Path\r\n"
                          b"raise SystemExit(Path('gate.txt').read_bytes() != b'open\\r\\nready\\r\\n')\r\n"),
    }
    for name, data in original.items():
        path = project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    env = {**os.environ, "UNDOCORE_HOME": str(base / "Local history"), "PYTHONUTF8": "1",
           "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHON_MANAGER_AUTOMATIC_INSTALL": "false"}
    for key in ("PYTHONPATH", "PYTHONHOME", "PYLAUNCHER_ALLOW_INSTALL", "PYLAUNCHER_ALWAYS_INSTALL"):
        env.pop(key, None)

    def run(*args, code=0):
        prefix = [] if args == ("--version",) else ["-C", project.name]
        result = subprocess.run([*launcher, *prefix, *args], cwd=base, env=env, timeout=60,
                                stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8",
                                errors="replace")
        require(result.returncode == code, f"{args} returned {result.returncode}, expected {code}\n"
                f"{result.stdout}\n{result.stderr}")
        return result.stdout.strip()

    version = run("--version")
    metadata = (ROOT / "undocore/__init__.py").read_text(encoding="utf-8")
    expected = re.search(r'__version__ = "([^"]+)"', metadata).group(1)
    require(version == f"undocore {expected}", f"Wrong version: {version!r}")
    first = json.loads(run("init", "--plain", "--json"))
    require(first["point"] == 1 and first["files"] == len(original), "Unexpected baseline")
    require(Path(first["history"]).parent == base / "Local history", "Unexpected history location")
    changed = {**original, "gate.txt": b"closed\r\nready\r\n"}
    (project / "gate.txt").write_bytes(changed["gate.txt"])
    require(json.loads(run("save", "Close gate", "--json"))["point"] == 2, "Missing second save")
    result = json.loads(run("replay", "--json", "--", "@python", "check gate.py", code=1))
    require(result["regressions"] == [[1, 2]] and result["last_pass"] == 1, "Wrong replay result")
    run("backup", backup.name)
    stats = json.loads(run("verify", "--backup", backup.name, "--json"))
    require(stats["checkpoints"] == 2 and stats["runs"] == 1, "Incomplete backup")
    restore = ("recover", "--backup", backup.name, "--last-pass", str(result["run"]), "--to", restored.name)
    run(*restore)
    require(contents(restored) == original, "Backup recovery changed file bytes or paths")
    (restored / "keep.txt").write_bytes(b"preserve")
    run(*restore, code=2)
    require(contents(restored) == {**original, "keep.txt": b"preserve"}, "Existing recovery overwritten")
    require(contents(project) == changed, "Recovery modified the active project")


# Clients and Playwright have their own required jobs. The GUI and bundled
# distributions must be exercised here even when a developer tool is absent.
REQUIRED_CHECKS = {
    "File capture after edit", "Automated suite", "Viewer logic", "Native desktop",
    "Native window, preview and shutdown", "Portable build", "Portable recovery", "Terminal dashboard",
    "Windows command launcher and recovery", "Bundled portable recovery",
    "Temporary Python environment", "Offline wheel installation", "Eight synthetic hook events",
}


def validate_packaged_report(report):
    lines = report.splitlines()
    results = [line for line in lines if line.startswith("RESULT  ")]
    require(len(results) == 1 and results[0] == lines[-1] and
            results[0].startswith(("RESULT  PARTIAL ", "RESULT  Selected local checks passed.")),
            "Expected one completed Windows report")
    require(not any(line.startswith("FAIL  ") for line in lines), "Failed Windows check")
    passed = [line.removeprefix("PASS  ") for line in lines if line.startswith("PASS  ")]
    unavailable = {line.removeprefix("UNAVAILABLE  ").split(" (", 1)[0]
                   for line in lines if line.startswith("UNAVAILABLE  ")}
    require(len(passed) == len(set(passed)) and not unavailable.intersection(passed),
            "Duplicate or contradictory Windows check results")
    missing = REQUIRED_CHECKS - set(passed)
    require(not missing, "Windows ZIP checks missing or unavailable: " + ", ".join(sorted(missing)))


def check_packaged(folder):
    metadata = (ROOT / "undocore/__init__.py").read_text(encoding="utf-8")
    version = re.search(r'__version__ = "([^"]+)"', metadata).group(1)
    with tempfile.TemporaryDirectory(prefix="UndoCore ZIP ") as tmp:
        with ZipFile(folder / f"UndoCore-{version}.zip") as z:
            z.extractall(tmp)
        release = Path(tmp) / "UndoCore"
        cmd = Path(os.environ["SystemRoot"]) / "System32" / "cmd.exe"
        subprocess.run([str(cmd), "/d", "/v:off", "/c", "call", "UndoCore-Check.cmd",
                        "--no-pause"], cwd=release, check=True, timeout=720)
        reports = list(release.glob("UndoCore-Check-*.txt"))
        require(len(reports) == 1, "Windows checker did not create a single local report")
        report = reports[0].read_text(encoding="utf-8")
        require(report.startswith(f"UndoCore {version} | Windows "), "Wrong OS or candidate version")
        validate_packaged_report(report)
        print("Verified all required Windows ZIP checks.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", action="store_true", help="check file capture on this operating system")
    parser.add_argument("--packaged", type=Path, help="check the complete ZIP in a staging folder")
    args = parser.parse_args()
    if args.probe and args.packaged:
        parser.error("Choose one check.")
    if args.probe:
        with tempfile.TemporaryDirectory(prefix="uc-probe-") as folder:
            capture_probe(Path(folder).resolve())
        return
    if sys.platform != "win32":
        raise SystemExit("This check requires native Windows and cmd.exe.")
    if args.packaged:
        check_packaged(args.packaged)
        return
    with tempfile.TemporaryDirectory(prefix="UndoCore Windows ") as temporary:
        base = Path(temporary).resolve()
        # Exercise the actual launcher from a path with spaces, outside its own directory.
        source = base / "UndoCore portable"
        source.mkdir()
        for name in ("UndoCore.cmd", "UndoCore Terminal.cmd"):
            shutil.copyfile(ROOT / name, source / name)
        archive = source / "UndoCore.pyz"
        if (ROOT / archive.name).is_file():
            shutil.copyfile(ROOT / archive.name, archive)
        else:  # Bare source checkout
            subprocess.run([sys.executable, str(ROOT / "scripts/build_portable.py"), "--out",
                            str(archive)], check=True, timeout=30)
        cmd = Path(os.environ["SystemRoot"]) / "System32" / "cmd.exe"
        prefix = [str(cmd), "/d", "/v:off", "/c", "call"]
        exercise(base, [*prefix, r"UndoCore portable\UndoCore.cmd"])
        output = subprocess.check_output([*prefix, r"UndoCore portable\UndoCore Terminal.cmd"],
                                         cwd=base, env={**os.environ, "UNDOCORE_HOME": str(base / "Demo")},
                                         timeout=60, stdin=subprocess.DEVNULL, encoding="utf-8")
        require("Recovery target: #4" in output.splitlines() and "\x1b" not in output, "Wrong terminal demo")
    print("Windows launchers passed version, init, replay, backup, recovery and terminal demo checks")


if __name__ == "__main__":
    main()
