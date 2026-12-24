"""Exercise the native desktop via Tk's own event loop and real button commands.

Run with Python on a graphical desktop, or with xvfb-run on Linux. A missing
display is a failed check, never a silent skip. Everything is in a temporary
demo directory. No AI tools, external windows or services are required.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import traceback
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__" and os.environ.get("UNDOCORE_TEST_INSTALL") != "1":
    sys.path.insert(0, str(ROOT))

from undocore.demo import GATE, demo
from undocore.live import Workspace
from undocore import integrations
from undocore.replay import execute
from undocore.desktop import Dashboard


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def contents(directory):
    return {path.relative_to(directory).as_posix(): path.read_bytes()
            for path in directory.rglob("*") if path.is_file()}


def check_recovery(destination, source, expected, before):
    require(destination is not None and destination.is_dir(), "No recovery directory was created")
    require(destination.parent == source.parent, "Recovery should use a sibling folder")
    require(destination not in {source, expected}, "Recovery selected an existing directory")
    require(contents(destination) == contents(expected), "Recovery did not reproduce checkpoint 4")
    require(contents(source) == before, "Recovery modified the active workspace")


def run_checks(root, game, expected):
    import tkinter as tk

    errors = []

    def record_error(*exc):
        errors.append("".join(traceback.format_exception(*exc)))

    root.report_callback_exception = record_error
    ws = Workspace(game, "plain")
    ui = Dashboard(root, game)

    def wait_for(action, ready, timeout=30):
        deadline = time.monotonic() + timeout
        while True:
            root.update()
            if errors:
                raise AssertionError("Tk callback failed during " + action + "\n" + errors[0])
            if ready():
                return
            if time.monotonic() >= deadline:
                raise AssertionError(
                    f"Timed out during {action}. State: busy={ui.busy}, watching={ui.watching}, "
                    f"rows={ui.tree.get_children()}, notice={ui.notice.get()!r}"
                )
            time.sleep(.025)

    def click(button, action):
        wait_for(action + " button", lambda: button.winfo_ismapped()
                 and str(button.cget("state")) != "disabled")
        button.invoke()

    def expect_point(number, action):
        wait_for(action, lambda: not ui.busy and ui.tree.exists(str(number)))

    def outcome(run):
        with closing(ws.reader()) as store:
            return dict(store.db.execute(
                "SELECT point, status FROM results WHERE run=? ORDER BY point", (run,)))

    def select(point, target):
        ui.tree.selection_set(str(point))
        ui.tree.see(str(point))
        wait_for(f"recovery target for #{point}", lambda: ui.selected == point
                 and ui.recover_button.cget("text") == f"Recover #{target}")

    def edit_hooks(config, action):
        click(ui.agents_button, "open agents")
        wait_for("agents panel", lambda: ui.dialog is not None and not ui.busy)
        for tile in ui.dialog.children.values():
            controls = list(tile.children.values())
            if any(isinstance(w, tk.Label) and w.cget("text").startswith(config) for w in controls):
                control, = (w for w in controls if isinstance(w, tk.Button))
                require(control.cget("text") == action, f"Unexpected action for {config}")
                with patch("tkinter.messagebox.askokcancel", return_value=True) as confirm:
                    click(control, action)
                    confirm.assert_called_once()
                wait_for(action, lambda: ui.dialog is None and not ui.busy)
                return
        raise AssertionError(f"No agent controls for {config}")

    try:
        expect_point(7, "initial load")
        require(ui.tree.winfo_ismapped(), "Timeline is hidden")
        require(all(ui.tree.exists(str(n)) for n in range(1, 8)), "Missing demo history")
        require(not ui.watching, "Opening the dashboard started a watcher unexpectedly")
        wait_for("regression diff", lambda: "return stars > cost" in ui.text.get("1.0", "end"))
        click(ui.log_button, "show test output")
        wait_for("failure details", lambda: "exactly 10 stars" in ui.text.get("1.0", "end"))
        click(ui.diff_button, "show changes")

        # A second click after completion must create another copy, even if
        # the first recovery folder is still present.
        before = contents(game)
        click(ui.recover_button, "first recovery")
        wait_for("first recovery", lambda: not ui.busy and ui.last_recovery is not None)
        first = ui.last_recovery
        check_recovery(first, game, expected, before)
        click(ui.recover_button, "second recovery")
        wait_for("second recovery", lambda: not ui.busy and ui.last_recovery not in (None, first))
        check_recovery(ui.last_recovery, game, expected, before)
        check_recovery(first, game, expected, before)

        marker = game / "score.txt"
        marker.write_text("manual", encoding="utf-8")
        click(ui.snapshot_button, "snapshot")
        expect_point(8, "manual snapshot")
        click(ui.watch_button, "start watching")
        wait_for("watch startup", lambda: ui.watching)
        marker.write_text("watched", encoding="utf-8")
        expect_point(9, "watch capture")
        click(ui.watch_button, "stop watching")
        wait_for("watch shutdown", lambda: not ui.watching and not ui.busy)
        with closing(ws.reader()) as store:
            require(store.blob(store.get(8)["score.txt"][0]) == b"manual", "Wrong manual checkpoint")
            require(store.blob(store.get(9)["score.txt"][0]) == b"watched", "Missed live change")

        # The same test that caught the original regression now passes.
        (game / "gate.py").write_text(GATE, encoding="utf-8")
        ui.command.set("@python test_gate.py")
        ui.overlay.set("test_gate.py")
        click(ui.check_button, "check current files")
        expect_point(10, "new passing check")
        require(outcome(2) == {10: "pass"}, "The check did not test the repaired code")
        click(ui.replay_button, "replay")
        wait_for("completed replay", lambda: not ui.busy and ui.state
                 and ui.state.run == 3 and ui.state.tested == 10, timeout=60)
        results = outcome(3)
        require(results[4] == "pass" and results[5] == "fail" and results[10] == "pass",
                f"Unexpected replay outcomes: {results}")
        require(ui.run == 3, "Replay did not stay on the run it created")
        select(10, 10)
        select(5, 4)
        previous = ui.last_recovery
        before = contents(game)
        click(ui.recover_button, "recover earlier pass")
        wait_for("earlier recovery", lambda: not ui.busy and ui.last_recovery not in (None, first, previous))
        check_recovery(ui.last_recovery, game, expected, before)
        require(contents(first) == contents(expected), "New activity changed an earlier recovery")

        # Wait until the run exists before stopping it. A cancelled test must
        # never inherit the previous run's pass or publish a new result.
        ui.command.set('@python -c "import time; time.sleep(30)"')
        ui.overlay.set("")
        click(ui.check_button, "start a long check")
        wait_for("running check", lambda: ui.busy and ui.state and ui.state.run == 4)
        click(ui.cancel_button, "cancel check")
        wait_for("cancellation", lambda: not ui.busy, timeout=15)
        require(outcome(4) == {}, "Cancelled check recorded a result")
        require(str(ui.recover_button.cget("state")) == "disabled", "Stale recovery target")

        # Use the real watcher and run the same pinned test on subsequent edits.
        ui.command.set("@python test_gate.py")
        ui.overlay.set("test_gate.py")
        with patch("tkinter.messagebox.askokcancel", return_value=False) as confirm:
            click(ui.auto_button, "decline automatic testing")
            require(confirm.called and not ui.watching, "Declining must leave automatic checks off")
        with patch("tkinter.messagebox.askokcancel", return_value=True):
            click(ui.auto_button, "watch and test")
        wait_for("initial automatic pass", lambda: ui.state and ui.state.run == 5
                 and ui.state.passes == (10,))
        # An independent CLI run must not take over the dashboard's active check.
        with closing(ws.connect()) as other:
            competing = execute(other, [10], ["@python", "-c", "raise SystemExit(1)"])
            require(competing["run"] == 6, "Expected an independent sixth run")
        (game / "gate.py").write_text(GATE.replace(" >= ", " > "), encoding="utf-8")
        wait_for("automatic failure", lambda: ui.state and ui.state.run == 5
                 and ui.state.tested == 2 and ui.state.points[0].status == "fail")
        select(11, 10)
        before = contents(game)
        previous = ui.last_recovery
        click(ui.recover_button, "recover while watching")
        wait_for("live recovery", lambda: not ui.busy and ui.last_recovery not in (None, previous))
        require((ui.last_recovery / "gate.py").read_text(encoding="utf-8") == GATE,
                "Failed to restore the most recent passing check")
        require(contents(game) == before, "Automatic recovery changed the working folder")
        click(ui.watch_button, "stop automatic tests")
        wait_for("watch and test shutdown", lambda: not ui.watching)
        ui.run_box.set("Run 1")
        ui.choose_run()
        require(str(ui.recover_button.cget("state")) == "disabled", "Stale run during navigation")
        wait_for("old run selection", lambda: ui.state and ui.state.run == 1 and not ui.switching)
        select(5, 4)

        # Simulate installed executables and confirmation only. The dashboard
        # reads and writes real hook files inside this disposable workspace.
        with patch.object(integrations.shutil, "which", return_value=sys.executable):
            for name, config in (("codex", ".codex/hooks.json"), ("claude", ".claude/settings.local.json")):
                path = game / config
                edit_hooks(config, "Install hooks")
                require(json.loads(path.read_bytes()) == integrations.configuration(name, integrations.hook_command()),
                        f"Invalid {name} hook configuration")
                edit_hooks(config, "Remove hooks")
                require(not path.exists(), f"{name} hook file was left behind")
    finally:
        ui.close()
        ui.workers.shutdown(wait=True, cancel_futures=True)
    if errors:
        raise AssertionError("Tk callback failed at shutdown\n" + errors[0])


def exercise(root):
    with tempfile.TemporaryDirectory(prefix="undocore desktop ") as folder:
        env = {"UNDOCORE_HOME": str(Path(folder).resolve() / "local state")}
        with patch.dict(os.environ, env):
            game, expected, _ = demo()
            run_checks(root, game, expected)


def main():
    import tkinter as tk

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        raise SystemExit(f"No working Tk display. On Linux run xvfb-run -a python tests/desktop_check.py. {exc}") from exc
    exercise(root)
    print(f"Tk {tk.TkVersion} passed recovery, watch, snapshot, check, replay, cancellation and agent hooks")


if __name__ == "__main__":
    main()
