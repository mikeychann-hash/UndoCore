"""Native-only dashboard tests. Run in a graphical session or with xvfb-run.

Set UNDOCORE_TEST_INSTALL=1 to test the installed package outside a checkout.
The chooser is answered programmatically. All project files are disposable.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import tkinter as tk
import traceback
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

if os.environ.get("UNDOCORE_TEST_INSTALL") != "1":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from undocore.desktop import Dashboard
from undocore.live import Workspace
from undocore.health import verify


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def exercise(base):
    project = base / "Example with spaces"
    project.mkdir()
    (project / "included.txt").write_text("one", encoding="utf8")
    (project / ".env").write_text("excluded", encoding="utf8")
    workspace = Workspace(project, "plain")
    root = tk.Tk()
    errors = []
    root.report_callback_exception = lambda *err: errors.append("".join(traceback.format_exception(*err)))
    ui = Dashboard(root)
    closed = False

    def wait(title, predicate, timeout=20):
        deadline = time.monotonic() + timeout
        while True:
            root.update()
            if errors:
                raise AssertionError(f"{title}: {errors[0]}")
            if predicate():
                return
            if time.monotonic() > deadline:
                raise AssertionError(f"{title} timed out. Last message: {ui.notice.get()}")
            time.sleep(.015)

    def review():
        with patch(Dashboard.__module__ + ".filedialog.askdirectory", return_value=str(project)):
            ui.pick_main.invoke()
        wait("project preview", lambda: ui.dialog and ui.dialog.winfo_ismapped())
        panel = ui.dialog
        protection, = [widget for widget in panel.children.values() if isinstance(widget, tk.Checkbutton)]
        require(protection.winfo_ismapped(), "Missing history encryption option")
        text, = [child for parent in panel.children.values()
                 for child in parent.children.values() if isinstance(child, tk.Text)]
        require(text.get("1.0", "end").strip() == "included.txt", "Preview leaked excluded paths")
        return {item.cget("text"): item for item in panel.children.values() if isinstance(item, tk.Button)}

    try:
        wait("welcome", ui.pick_main.winfo_ismapped)
        review()["Cancel"].invoke()
        require(not workspace.database.exists(), "Cancelling preview wrote history")
        review()["Create baseline"].invoke()
        wait("first save", lambda: ui.state and ui.state.total == 1 and ui.tree.winfo_ismapped())
        require(ui.workspace == workspace, "Wrong project loaded")
        require(ui.latest_badge.cget("text") == "Untested", "Unexpected baseline status")
        require(str(ui.recover_button.cget("state")) == "disabled", "Untested baseline has a target")
        ui.auto_button.invoke()
        require(not ui.watching and "command" in ui.notice.get(), "Empty test command started a run")
        with closing(workspace.connect()) as store:
            for revision in range(2, 104):
                (project / "included.txt").write_text(str(revision), encoding="utf8")
                store.capture("Edit " + "long project label " * 8)
        wait("external history refresh", lambda: ui.state and ui.state.total == 103)
        ui.older.invoke()
        wait("older page", lambda: not ui.switching and ui.state.page == 1)
        require(ui.tree.get_children() == ("3", "2", "1"), "Unexpected prior page")
        ui.newer.invoke()
        wait("newer page", lambda: not ui.switching and ui.state.page == 0)
        require(len(ui.tree.get_children()) == 100, "History page limit changed")
        ui.demo_button.invoke()
        wait("demo switch", lambda: ui.state and ui.state.total == 7 and ui.selected == 5
             and "stars >= cost" in ui.text.get("1.0", "end"))
        require(str(ui.workspace.root) not in root.title(), "Temporary path shown in title")
        require(ui.headline.cget("text") == "Latest #7" and ui.selected_id.cget("text") == "#5",
                "The most recent and selected checkpoints must be distinct")
        require(ui.recover_button.cget("text") == "Recover #4", "Incorrect displayed target")
        require(ui.latest_badge.cget("text") == ui.detail_badge.cget("text") == "Failed",
                "Missing failure indicators")
        require(ui.removed_count.cget("text") == "−1" and ui.added_count.cget("text") == "+1",
                "Incorrect counts for a one-line replacement")
        for tag, token in (("removed_focus", ">="), ("added_focus", ">")):
            require(ui.text.get(*ui.text.tag_ranges(tag)) == token, "Wrong changed operator")
        ui.log_button.invoke()
        require(not ui.added_count.cget("text") and "exactly 10 stars" in ui.text.get("1.0", "end"),
                "Changes leaked into the test output")
        ui.diff_button.invoke()
        for width, height in ((870, 590), (1180, 810), (900, 650)):
            root.geometry(f"{width}x{height}+0+0")
            # Window managers can clamp a requested height to the work area.
            # Wait for the new width before inspecting the actual client height.
            wait(f"window resize to {width}x{height}", lambda: (
                root.winfo_width() == width and ui.fit_job is None
                and ui.compact == (root.winfo_height() < 710)))
            if height < 710 or root.winfo_screenheight() >= 900:
                require(ui.compact == (height < 710), f"Unexpected geometry {root.winfo_geometry()}")
            print(f"Requested {width}x{height}, received {root.winfo_geometry()}")
            root.update_idletasks()
            require(ui.text.winfo_height() >= 64, "Diff panel is too small")
            if not ui.compact:
                captions = [ui.chart.itemcget(item, "text") for item in ui.chart.find_all()
                            if ui.chart.type(item) == "text"]
                require("First failure" in captions and "Last pass" in captions, "Missing timeline labels")
            require(ui.narrow == (width < 1020), "History did not adapt to the available width")
            for widget in (ui.recover_button, ui.watch_button, ui.auto_button,
                           ui.check_button, ui.replay_button, ui.tree, ui.reveal, ui.text):
                require(widget.winfo_ismapped(), f"{widget} is hidden")
                x = widget.winfo_rootx() - root.winfo_rootx()
                y = widget.winfo_rooty() - root.winfo_rooty()
                require(0 <= x and x + widget.winfo_width() <= root.winfo_width() + 1,
                        f"{widget} exceeds the horizontal bounds")
                require(0 <= y and y + widget.winfo_height() <= root.winfo_height() + 1,
                        f"{widget} exceeds the vertical bounds")
        ui.chart.event_generate("<Button-1>", x=22, y=10)
        wait("chart selection", lambda: ui.selected == 1 and ui.recover_button.cget("text") == "Recover #1")
        ui.chart.event_generate("<Button-1>", x=ui.chart.winfo_width() - 22, y=20)
        wait("newest point", lambda: ui.selected == 7 and ui.recover_button.cget("text") == "Recover #4")
        active = ui.workspace
        ui.command.set('@python -c "import time; time.sleep(40)"')
        ui.overlay.set("")
        with patch("tkinter.messagebox.askokcancel", return_value=True):
            ui.auto_button.invoke()
        wait("check startup", lambda: ui.state and ui.state.run == 2 and ui.watching)
        (active.root / "pending.txt").write_text("preserve me", encoding="utf8")
        ui.close()
        wait("shutdown", lambda: not ui.watching and not ui.busy, timeout=15)
        closed = True
        with closing(active.connect()) as store:
            latest = store.get(store.ids()[-1])
            require(store.blob(latest["pending.txt"][0]) == b"preserve me", "Final edit lost on close")
            require(verify(store)["incomplete_runs"] == 1, "Cancelled run recorded a result")
        require(not list(active.database.parent.glob("lg-*")), "Left a temporary test tree")
    finally:
        if not closed and not ui.closing:
            ui.close()
        ui.workers.shutdown(wait=True, cancel_futures=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="undocore-native-") as tmp:
        folder = Path(tmp).resolve()
        with patch.dict(os.environ, {"UNDOCORE_HOME": str(folder / "state")}):
            exercise(folder)
    print(f"Native Tk {tk.TkVersion} passed preview, paging, layout, navigation and shutdown checks")
