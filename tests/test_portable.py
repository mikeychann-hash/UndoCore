"""End-to-end smoke test with a non-Python target and the portable distribution."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

from undocore import __version__
from scripts.build_portable import RUNTIME, build


ROOT = Path(__file__).resolve().parents[1]


class UndoCorePackageTests(unittest.TestCase):
    def test_default_build_sits_next_to_launchers_and_loads_assets(self):
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp).resolve() / "UndoCore source"
            (project / "scripts").mkdir(parents=True)
            (project / "undocore").mkdir()
            for name in ("LICENSE", "run_undocore.py", "scripts/build_undocore.py",
                         "scripts/build_portable.py", *("undocore/" + name for name in RUNTIME)):
                shutil.copyfile(ROOT / name, project / name)
            (project / "undocore" / "unrelated.py").write_text("# local scratch")
            subprocess.run([sys.executable, str(project / "scripts/build_undocore.py")],
                           cwd=temp, check=True, capture_output=True)
            app = project / "UndoCore.pyz"
            with zipfile.ZipFile(app) as bundle:
                self.assertIsNone(bundle.testzip())
                self.assertNotIn("undocore/unrelated.py", bundle.namelist())
                for asset in ("desktop-icons.png", "viewer.html"):
                    self.assertEqual(bundle.read("undocore/" + asset),
                                     (ROOT / "undocore" / asset).read_bytes())
            version = subprocess.check_output([sys.executable, "-I", str(app), "--version"],
                                              cwd=temp, text=True)
            self.assertEqual(version.strip(), f"undocore {__version__}")

    def test_missing_runtime_file_preserves_existing_build(self):
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp)
            for name in ("LICENSE", "run_undocore.py"):
                shutil.copyfile(ROOT / name, project / name)
            original = project / "UndoCore.pyz"
            original.write_bytes(b"previous build")
            with self.assertRaisesRegex(ValueError, "Missing regular runtime file"):
                build(original, project)
            self.assertEqual(original.read_bytes(), b"previous build")


@unittest.skipUnless(shutil.which("node") and shutil.which("git"), "requires Node and Git")
class PortableTest(unittest.TestCase):
    def test_node_regression_in_dirty_git_repo(self):
        with tempfile.TemporaryDirectory() as temp:
            area = Path(temp).resolve()
            root = area / "Arcade"
            root.mkdir()
            checkout = Path(__file__).resolve().parents[1]
            env = {**os.environ, "UNDOCORE_HOME": str(area / "store")}
            subprocess.run([sys.executable, str(checkout / "scripts/build_portable.py"),
                            "--out", str(area / "copy.pyz")], cwd=area, check=True, capture_output=True)

            def run(*args, code=0):
                proc = subprocess.run([sys.executable, str(area / "copy.pyz"), *args], cwd=root, env=env,
                                      capture_output=True, text=True, timeout=60)
                self.assertEqual(proc.returncode, code, proc.stderr + proc.stdout)
                return proc.stdout

            def git(*args):
                return subprocess.check_output(["git", *args], cwd=root)

            git("init", "-q")
            gate = root / "gate.cjs"
            good = "module.exports = n => n >= 10;"
            gate.write_text(good)
            git("add", "gate.cjs")
            run("init")
            (root / "note.txt").write_text("work in progress")
            run("snap", "step two")
            gate.write_text("module.exports = n => n > 10;")
            run("snap", "broken")
            (root / "check.cjs").write_text("require('node:assert')(require('./gate.cjs')(10));")
            before = git("status", "--porcelain")
            raw = run("replay", "--overlay", "check.cjs", "--json", "--", "node", "check.cjs", code=1)
            result = json.loads(raw)
            self.assertEqual(result["regressions"], [[2, 3]])
            self.assertEqual(result["last_pass"], 2)
            self.assertIn("gate.cjs", run("diff", "2", "3"))
            run("report", "--out", str(area / "test.html"))
            self.assertIn("broken", (area / "test.html").read_text(encoding="utf-8"))
            run("restore", "2")
            self.assertEqual((area / "Arcade-recovered-2/gate.cjs").read_text(), good)
            self.assertNotEqual(gate.read_text(), good)
            self.assertEqual(before, git("status", "--porcelain"))
            self.assertEqual(git("show", ":gate.cjs").decode(), good)
