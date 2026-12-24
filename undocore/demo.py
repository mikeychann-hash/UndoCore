"""A real, throwaway offline regression. Does not touch the user's source tree."""
import tempfile
from pathlib import Path

from .replay import execute
from .report import report
from .storage import Store, home

GATE = '''"""Unlock the next sector when the pilot can afford it."""

def can_unlock(stars, cost):
    return stars >= cost
'''

TEST = '''from gate import can_unlock

if can_unlock(9, 10):
    raise AssertionError("A pilot with 9 stars should stay locked")
if not can_unlock(10, 10):
    raise AssertionError("A pilot with exactly 10 stars should unlock the gate")
if not can_unlock(11, 10):
    raise AssertionError("A pilot with 11 stars should unlock the gate")
print("All 3 gate checks passed.")
'''


def demo(notify=None):
    workspace = Path(tempfile.mkdtemp(prefix="demo-", dir=make_home()))
    game = workspace / "Moonrunner"
    game.mkdir()
    store = Store(game, "plain", create=True, protected=False)  # The public sample includes plain HTML.
    try:
        def save(label, name, content):
            (game / name).write_text(content, encoding="utf-8")
            store.capture(label)

        save("Create the gate", "gate.py", GATE)
        save("Add sector names", "sectors.py", 'NAMES = ["Luna", "Atlas", "Io"]\n')
        save("Show remaining stars", "hud.py", 'def remaining(stars, cost):\n    return max(0, cost - stars)\n')
        save("Tune the unlock cost", "sectors.py", 'NAMES = ["Luna", "Atlas", "Io"]\nCOST = [0, 10, 20]\n')
        save("Change the gate condition", "gate.py", GATE.replace(" >= ", " > "))
        save("Add a bonus sector", "sectors.py", 'NAMES = ["Luna", "Atlas", "Io", "Tethys"]\nCOST = [0, 10, 20, 30]\n')
        save("Update the score display", "hud.py", 'def remaining(stars, cost):\n    return max(0, cost - stars)\n\ndef score(stars):\n    return f"{stars:03d}"\n')
        # The test didn't exist in any of the seven checkpoints.
        (game / "test_gate.py").write_text(TEST, encoding="utf-8")
        result = execute(store, store.ids(), ["@python", "test_gate.py"],
                         overlay=["test_gate.py"], notify=notify)
        if result["regressions"] != [(4, 5)] or result["last_pass"] != 4:
            raise RuntimeError("Demo did not reproduce the expected regression.")
        restored = store.restore(4, workspace / "Verified-copy")
        if (restored / "gate.py").read_text() != GATE or " >= " in (game / "gate.py").read_text():
            raise RuntimeError("Demo recovery failed verification.")
        return game, restored, report(store, workspace / "UndoCore-Demo.html")
    finally:
        store.close()


def make_home():
    parent = home()
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    return parent
