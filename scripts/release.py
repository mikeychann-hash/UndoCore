"""Stage, validate and assemble an offline UndoCore release without publishing."""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

if __package__:
    from .build_portable import RUNTIME, add, build
else:
    from build_portable import RUNTIME, add, build

BASE = Path(__file__).resolve().parents[1]
VERSION = re.search(r'__version__ = "([^"]+)"', (BASE / "undocore/__init__.py").read_text())[1]
NAME = f"UndoCore-{VERSION}"
INCLUDE = [
    ".gitattributes", ".gitignore", ".github/workflows/test.yml", ".github/dependabot.yml",
    ".github/ci/protected.in", ".github/ci/protected.txt",
    ".github/ci/build.in", ".github/ci/build.txt", ".github/ci/browser.in", ".github/ci/browser.txt",
    ".github/ci/publish.in", ".github/ci/publish.txt", ".github/ci/package.json",
    ".github/ci/package-lock.json",
    ".github/ISSUE_TEMPLATE/bug_report.md", ".github/ISSUE_TEMPLATE/feature_request.md",
    ".github/pull_request_template.md", "README.md", "LICENSE", "START-HERE.txt",
    "CHANGELOG.md", "CONTRIBUTING.md", "SECURITY.md", "CLI.md", "terminal.md",
    "UndoCore.cmd", "UndoCore Terminal.cmd", "UndoCore-Check.cmd", "UndoCore-Clients.cmd",
    "run_undocore.py", "scripts/check_clients.py",
    "pyproject.toml", "MANIFEST.in", "docs/UndoCore-Demo.html", "docs/desktop-icons.svg",
    "docs/desktop.md", "docs/integrations.md", "docs/replay.svg", "docs/verification.md",
    "docs/package.md", "docs/reference.md", "docs/release.md",
    "scripts/build_portable.py", "scripts/build_undocore.py", "scripts/check_local.py",
    "scripts/release.py", "tests/test_history.py", "tests/test_protection.py", "tests/test_portable.py",
    "tests/test_live.py", "tests/test_integrations.py", "tests/test_recovery.py",
    "tests/test_windows_capture.py", "tests/test_durability.py", "tests/test_replay_platform.py",
    "tests/test_desktop_style.py", "tests/test_tui.py", "tests/test_undocore.py",
    "tests/native_check.py", "tests/clients_check.py", "tests/desktop_check.py",
    "tests/headless_desktop.py", "tests/windows_check.py", "tests/test_local.py",
    "tests/test_release.py", "tests/viewer.cjs", "tests/browser_check.py",
    *(f"undocore/{name}" for name in RUNTIME),
]


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def stage(root):
    sys.path.insert(0, str(BASE))
    try:
        from undocore.storage import LEGACY_NAME
    finally:
        sys.path.pop(0)
    for name in INCLUDE:
        check(LEGACY_NAME not in name.lower(), f"Obsolete path: {name}")
        source = BASE / name
        check(source.is_file() and source.resolve() == source, f"Missing regular file: {name}")
        dest = root / name
        dest.parent.mkdir(exist_ok=True, parents=True)
        raw = source.read_bytes()
        if name == "LICENSE":
            notice = f"Copyright (c) 2026 {LEGACY_NAME} contributors".encode()
            check(notice.lower() in raw.lower().splitlines(),
                  "Missing original MIT attribution")
        elif name != "undocore/storage.py":
            check(LEGACY_NAME.encode() not in raw.lower(), f"Obsolete name in {name}")
        if not name.endswith(".png"):
            raw = raw.replace(b"\r\n", b"\n")
        if name.endswith(".cmd"):
            raw = raw.replace(b"\n", b"\r\n")
        dest.write_bytes(raw)
    check(f'version = "{VERSION}"' in (root / "pyproject.toml").read_text(encoding="utf8"),
          "Package metadata and code version disagree")
    check(VERSION in (root / "START-HERE.txt").read_text(encoding="utf8"),
          "Update the quick start version")


def archive(root, names, dest):
    with zipfile.ZipFile(dest, "w") as zipped:
        for name in sorted(names):
            add(zipped, "UndoCore/" + name, (root / name).read_bytes())
    with zipfile.ZipFile(dest) as zipped:
        check(zipped.testzip() is None, "Archive damaged")


def normalize_sdist(source, epoch):
    """Strip the build account and per-file timestamps left by setuptools."""
    staged = source.with_suffix(".normalized")
    with tarfile.open(source, "r:gz") as original, staged.open("wb") as raw, \
            gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=epoch) as payload, \
            tarfile.open(fileobj=payload, mode="w", format=tarfile.PAX_FORMAT) as result:
        for member in sorted(original, key=lambda x: x.name):
            check(member.isfile() or member.isdir(), f"Unexpected tar member: {member.name}")
            data = original.extractfile(member) if member.isfile() else None
            member.uid = member.gid = 0
            member.uname = member.gname = ""
            member.mtime = epoch
            member.mode = 0o755 if member.isdir() else 0o644
            member.pax_headers = {}
            result.addfile(member, data)
    staged.replace(source)


def check_distributions(root, wheel, portable, source):
    for path in (wheel, portable):
        with zipfile.ZipFile(path) as package:
            check(package.testzip() is None, f"Corrupt package: {path.name}")
            for name in RUNTIME:
                check(package.read(f"undocore/{name}") == (root / "undocore" / name).read_bytes(),
                      f"Wrong {name} in {path.name}")
    with tarfile.open(source, "r:gz") as package:
        for name in INCLUDE:
            stream = package.extractfile(f"undocore-{VERSION}/{name}")
            check(stream is not None and stream.read() == (root / name).read_bytes(),
                  f"Wrong {name} in source distribution")


def smoke(command, workdir, env):
    def output(*args):
        return subprocess.check_output([*command, *args], cwd=workdir, env=env, encoding="utf-8", timeout=120)

    check(output("--version").strip() == f"undocore {VERSION}", "Version mismatch")
    output("ui", "--help")
    for client in ("codex", "claude"):
        preview = json.loads(output("agent", "config", client))
        groups = preview["hooks"]
        check(len(groups) == 4, f"Missing {client} hook events")
        for group in groups.values():
            handler = group[0]["hooks"][0]
            check(str(workdir) in handler["command"] or str(workdir.resolve()) in handler["command"],
                  f"Expected a local executable in {client} hook preview")
    output("demo")
    terminal = output("tui", "--demo", "--once")
    check("Recovery target: #4" in terminal and "\x1b" not in terminal, "Terminal smoke test failed")


def assemble(workdir, output):
    root = workdir / "UndoCore"
    stage(root)
    env = {**os.environ, "PYTHONUTF8": "1", "SOURCE_DATE_EPOCH": "1767225600",
           "UNDOCORE_HOME": str(workdir / "history"), "PIP_DISABLE_PIP_VERSION_CHECK": "1",
           "PIP_NO_INDEX": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    for key in ("UNDOCORE_MAX_HISTORY_MIB", "PYTHONPATH", "PYTHONHOME",
                "UNDOCORE_PROTECT", "UNDOCORE_TEST_IMAGE", "UNDOCORE_KEY_FILE"):
        env.pop(key, None)
    dist = root / "dist"
    portable = root / "UndoCore.pyz"
    build(portable, root)
    cmd = [sys.executable, "-c",
           "import setuptools.build_meta as m; m.build_wheel('dist'); m.build_sdist('dist')"]
    subprocess.run(cmd, cwd=root, env=env, check=True)
    wheel = dist / f"undocore-{VERSION}-py3-none-any.whl"
    source = dist / f"undocore-{VERSION}.tar.gz"
    check(wheel.is_file() and source.is_file(), "Unexpected Python distribution names")
    normalize_sdist(source, int(env["SOURCE_DATE_EPOCH"]))
    check_distributions(root, wheel, portable, source)
    subprocess.run(["node", "tests/viewer.cjs", "docs/UndoCore-Demo.html"], cwd=root,
                   env=env, check=True, timeout=60)
    tool_dir = workdir / "installed"
    subprocess.run([sys.executable, "-m", "pip", "install", "--no-index", "--no-deps",
                    "--target", str(tool_dir), str(wheel)], cwd=workdir, env=env, check=True)
    # Preview against the wheel just installed, independent of the builder's PATH.
    entry = "undocore.exe" if os.name == "nt" else "undocore"
    scripts = next((tool_dir / subdir for subdir in ("bin", "Scripts")
                    if (tool_dir / subdir / entry).is_file()), None)
    check(scripts is not None, "Installed wheel is missing its command")
    test_env = {**env, "PATH": str(scripts) + os.pathsep + env.get("PATH", "")}
    smoke([sys.executable, str(portable)], workdir, test_env)
    smoke([sys.executable, "-m", "undocore"], workdir, {**test_env, "PYTHONPATH": str(tool_dir)})
    out = workdir / "artifacts"
    out.mkdir()
    archive(root, INCLUDE, out / f"{NAME}-source.zip")
    shutil.copyfile(wheel, root / wheel.name)
    archive(root, INCLUDE + [portable.name, wheel.name], out / f"{NAME}.zip")
    for path in (wheel, source, portable):
        shutil.copyfile(path, out / path.name)
    shutil.copyfile(root / "docs/UndoCore-Demo.html", out / f"{NAME}-demo.html")
    records = []
    for item in sorted(out.iterdir()):
        records.append(f"{hashlib.sha256(item.read_bytes()).hexdigest()}  {item.name}\n")
    (out / "SHA256SUMS.txt").write_bytes("".join(records).encode())
    output.parent.mkdir(exist_ok=True, parents=True)
    output.mkdir()
    for item in out.iterdir():
        shutil.copyfile(item, output / item.name)
    print(f"Validated {VERSION} · {len(records)} artifacts in {output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=BASE / "release" / VERSION)
    parser.add_argument("--tag", help="if provided must match the package version")
    args = parser.parse_args()
    if args.tag and args.tag != "v" + VERSION:
        parser.error(f"Tag must be v{VERSION}")
    if args.output.exists():
        parser.error("Choose a new output folder. Release builds never overwrite existing files.")
    with tempfile.TemporaryDirectory(prefix="undocore-dist-") as tmp:
        assemble(Path(tmp), args.output.resolve())


if __name__ == "__main__":
    main()
