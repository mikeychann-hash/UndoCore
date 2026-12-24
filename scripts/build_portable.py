"""Create an offline zipapp from the reviewed runtime files."""
import argparse
import os
from pathlib import Path
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = (
    "__init__.py", "__main__.py", "console.py", "demo.py", "desktop-icons.png",
    "desktop.py", "desktop_style.py", "diff_view.py", "health.py", "integrations.py",
    "live.py", "recovery.py", "replay.py", "report.py", "storage.py", "terminal_view.py",
    "tui.py", "viewer.html", "output.py", "winfiles.py", "protection.py", "execution.py",
)


def add(archive, name, data):
    info = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
    info.create_system = 3
    info.external_attr = 0o100644 << 16
    archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def build(target, root=ROOT):
    """Keep the source import name inside the app for run_undocore.py."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        staged = Path(folder) / "UndoCore.pyz"
        with zipfile.ZipFile(staged, "w") as archive:
            add(archive, "__main__.py", (root / "run_undocore.py").read_bytes())
            add(archive, "LICENSE", (root / "LICENSE").read_bytes())
            for name in RUNTIME:
                path = root / "undocore" / name
                if path.is_symlink() or not path.is_file():
                    raise ValueError(f"Missing regular runtime file: {name}")
                add(archive, f"undocore/{name}", path.read_bytes())
        os.replace(staged, target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "UndoCore.pyz")
    target = parser.parse_args().out
    build(target)
    print(target)


if __name__ == "__main__":
    main()
