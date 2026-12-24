"""Keyboard dashboard. No Tk, third-party dependencies or background service."""
from __future__ import annotations

import os
import queue
import shutil
import sqlite3
import sys
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

from . import live
from .console import ESC, clean, color_enabled, screen
from .demo import demo
from .replay import Cancelled, execute, watch
from .storage import Problem, project
from .terminal_view import render

ERRORS = (Problem, sqlite3.Error, OSError, ValueError, RuntimeError, zlib.error)


class Dashboard:
    """The UI owns the selection. Each worker opens its own database connection."""

    def __init__(self, workspace, *, run=None, example=False, command=(), overlay=()):
        self.workspace = workspace
        self.run = run
        self.example = example
        self.command = tuple(command)
        self.overlay = tuple(overlay)
        self.state = None
        self.index = self.scroll = self.pan = 0
        self.visible = 1
        self.show_target = False
        self.logs = self.help = self.watching = False
        self.confirm = self.job = None
        self.notice = ""
        self.error = False
        self.events = queue.SimpleQueue()
        self.cancel = threading.Event()
        self.stop = threading.Event()
        self.recovered = []
        self.refresh()
        self.workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix="undocore-ui")

    @property
    def point(self):
        return self.state.points[self.index]

    @property
    def target(self):
        return self.state.target(self.point.id)

    def refresh(self, *, page=None, reset=False, follow=False):
        old = self.state
        if page is None:
            page = old.page if old else 0
        new = live.timeline(self.workspace, self.run, page)
        if not new.points:
            raise Problem("No checkpoints. Capture a baseline with undocore init first.")
        if not reset and not follow and old == new:
            return False
        if follow:
            chosen = new.points[0].id
        elif reset or old is None or new.run != old.run or old.page != new.page:
            chosen = new.initial()
        elif self.index == 0 and old.page == 0:
            chosen = new.points[0].id
        else:
            chosen = self.point.id
        index = next((i for i, p in enumerate(new.points) if p.id == chosen), 0)
        when_changed = old is None or new.run != old.run or new.points[index] != self.point
        if when_changed:
            self.detail = live.detail(self.workspace, new.run, new.points[index].id)
            self.scroll = self.pan = 0
        self.state, self.index = new, index
        return True

    def choose_run(self, number):
        previous, self.run = self.run, number
        try:
            self.refresh(page=0, reset=True)
        except Exception:
            self.run = previous
            raise

    def select(self, index):
        i = min(max(index, 0), len(self.state.points)-1)
        if self.index != i:
            self.detail = live.detail(self.workspace, self.state.run, self.state.points[i].id)
            self.index = i
            self.scroll = self.pan = 0

    def note(self, message, error=False):
        self.notice, self.error = str(message), error

    def status(self):
        if self.confirm:
            return self.confirm[0] + "  [y/N]", "gold"
        if self.notice:
            return self.notice, "red" if self.error else "mint"
        if self.job:
            return self.job + ("…  Esc cancels" if self.job == "Checking" else "…"), "gold"
        if self.target:
            hint = f"Recover #{self.target} in a new folder"
            if self.show_target:
                follow = "Latest run" if self.run is None else f"Run #{self.run} selected"
                hint = f"{follow}  ·  {self.state.pinned} pinned file" + ("" if self.state.pinned == 1 else "s")
            return hint, "muted"
        return "No earlier pass in this run. Use P to replay a trusted test.", "muted"

    def _submit(self, kind, fn):
        def work():
            try:
                self.events.put((kind, fn(), None))
            except Exception as exc:
                self.events.put((kind, None, exc))

        if kind == "watch":
            self.stop.clear()
            self.watching = True
        else:
            self.cancel.clear()
            self.job = kind
        self.workers.submit(work)

    def _save(self):
        with closing(self.workspace.connect()) as store:
            return store.capture("Terminal checkpoint")[:2]

    def _monitor(self):
        def saved(point, created):
            if created:
                self.events.put(("note", f"Saved #{point}  ·  W stops watching", None))
        with closing(self.workspace.connect()) as store:
            watch(store, "Terminal · Autosave", .5, 1.5, saved, stop=self.stop)
            return store.capture("Terminal · Watch stopped")[0]

    def _test(self, ids):
        def progress(row, at, total):
            self.events.put(("note", f"Checking {at}/{total}  ·  #{row['point']} {row['status']}  ·  Esc cancels", None))

        def started(run):
            self.events.put(("run", run, None))

        with closing(self.workspace.connect()) as store:
            if ids is None:
                ids = [store.capture("Terminal · Check")[0]]
            return execute(store, ids, list(self.command), overlay=self.overlay,
                           notify=progress, on_start=started, cancel=self.cancel)

    def poll(self):
        changed = False
        while not self.events.empty():
            kind, result, err = self.events.get()
            changed = True
            if kind == "note":
                self.note(result)
                continue
            if kind == "run":
                self.choose_run(result)
                continue
            if kind == "watch":
                self.watching = False
            else:
                self.job = None
            if err:
                self.note(err, not isinstance(err, Cancelled))
                self.refresh()
            elif kind == "Saving":
                number, created = result
                self.refresh(page=0, follow=True)
                self.note(f"Saved checkpoint #{number}" if created else f"No changes since #{number}")
            elif kind == "Recovering":
                self.recovered.append(result)
                self.note("Verified new copy  ·  " + str(result))
            elif kind == "Checking":
                self.choose_run(result["run"])
                self.note(f"Run #{result['run']} finished  ·  {len(result['results'])} checked")
            elif kind == "watch":
                self.refresh()
                self.note(f"Watching stopped  ·  Last checkpoint #{result}")
        return changed

    def _request(self, key):
        state, target = self.state, self.target
        if self.job:
            self.note(f"{self.job} in progress. Wait for it to finish.", True)
        elif key == "r":
            if target is None:
                self.note("No pass up to this point. Try another run.", True)
            else:
                self.confirm = (f"Recover #{target} from run #{state.run} next to your project?",
                                "Recovering", lambda: live.recover(state, target))
        elif key == "s":
            self.confirm = ("Save current project files as a checkpoint?", "Saving", self._save)
        elif key == "w":
            if self.watching:
                self.stop.set()
                self.note("Saving your last edits before stopping…")
            else:
                self.confirm = ("Save now and watch edits? Press W again to stop.", "watch", self._monitor)
        elif key in ("p", "t"):
            if not self.command:
                self.note("Supply a test at startup with undocore tui -- @python test.py", True)
                return
            ids = [pt.id for pt in reversed(state.points)] if key == "p" else None
            task = f"Replay {len(ids)} checkpoints" if ids else "Save and test current files"
            self.confirm = (f"{task} with {' '.join(self.command)}?", "Checking", lambda: self._test(ids))

    def key(self, key):
        key = key.lower()
        if key in ("q", "\x03", "\x04"):
            return False
        if self.confirm:
            _, kind, fn = self.confirm
            self.confirm = None
            if key == "y":
                self.note("Watching edits  ·  W stops" if kind == "watch" else "")
                self._submit(kind, fn)
            else:
                self.note("Cancelled")
            return True
        if self.help:
            if key in ("?", "esc", "\r", "\n"):
                self.help = False
            return True
        self.note("")
        if key == "?":
            self.help = True
        elif key in ("up", "k", "right"):
            self.select(self.index-1)
        elif key in ("down", "j", "left"):
            self.select(self.index+1)
        elif key in ("home", "end"):
            self.select(0 if key == "home" else len(self.state.points)-1)
        elif key in ("\t", "\r", "\n"):
            self.logs = not self.logs
            self.scroll = self.pan = 0
        elif key in ("pgdn", "pgup"):
            self.scroll += (1 if key == "pgdn" else -1) * max(1, self.visible-1)
        elif key in ("h", "f"):
            self.pan += 12 if key == "f" else -12
        elif key in ("[", "]"):
            page = self.state.page + (1 if key == "[" else -1)
            if 0 <= page and page*live.WINDOW < self.state.total:
                self.refresh(page=page, reset=True)
        elif key in (",", ".", "l"):
            if key == "l":
                self.choose_run(None)
                self.note("Following the latest run")
            elif self.state.run is not None:
                runs = self.state.runs
                ix = runs.index(self.state.run) + (1 if key == "," else -1)
                if 0 <= ix < len(runs):
                    self.choose_run(runs[ix])
                else:
                    self.note("No other run in this direction")
        elif key == "esc" and self.job == "Checking":
            self.cancel.set()
            self.note("Stopping after the current process exits…")
        elif key in ("t", "p", "s", "w", "r"):
            self._request(key)
        return True

    def close(self):
        self.cancel.set()
        self.stop.set()
        self.workers.shutdown(wait=True)
        self.poll()


def snapshot(app):
    """Script-friendly output contains no cursor movement or decorative borders."""
    state = app.state
    print("UndoCore  |  " + clean(state.workspace.root.name))
    if state.run:
        print(f"Run #{state.run}  |  {clean(state.command)}  |  {state.tested}/{state.planned} checked")
    for p in state.points:
        print(f"{'>' if p.id == app.point.id else ' '} #{p.id:<5} {p.status.upper():<9} {clean(p.label)}")
    print(f"\nChanges at #{app.point.id}")
    for line in app.detail[0].splitlines():
        print(clean(line))
    print(f"\nRecovery target: #{app.target}" if app.target else "\nNo passing copy for this selection.")


def interact(app, read, color):
    old = []
    previous = None
    refresh_at = time.monotonic()+1
    redraw = True
    ascii_only = (sys.stdout.encoding or "").lower().replace("-", "") != "utf8"
    while True:
        cols, rows = shutil.get_terminal_size()
        cols, rows = max(1, min(400, cols-1)), max(1, min(160, rows))
        size = (cols, rows)
        try:
            if not app.confirm:
                redraw |= app.poll()
                if time.monotonic() >= refresh_at:
                    refresh_at = time.monotonic()+1
                    redraw |= app.refresh()
        except ERRORS as exc:
            app.note(exc, True)
            redraw = True
            refresh_at = time.monotonic()+1
        # A disconnected terminal must exit instead of retrying writes forever.
        if redraw or size != previous:
            frame = render(app, cols, rows, color, ascii_only)
            changed = not old or previous != size
            pieces = [ESC+"2J"] if changed else []
            for i, row in enumerate(frame):
                if changed or old[i] != row:
                    pieces.extend((f"{ESC}{i+1};1H", row))
            sys.stdout.write("".join(pieces))
            sys.stdout.flush()
            redraw, old, previous = False, frame, size
        key = read(.12)
        try:
            if key:
                if (cols < 56 or rows < 19) and key.lower() not in ("q", "esc", "\x03", "\x04"):
                    continue
                if not app.key(key):
                    return
                redraw = True
        except ERRORS as exc:
            app.note(exc, True)
            redraw = True
            refresh_at = time.monotonic()+1


def launch(path, args, command):
    overlay = args.overlay
    if args.demo:
        game, _, _ = demo()
        workspace = live.Workspace(game, "plain")
        if not command:
            command = ["@python", "test_gate.py"]
            if not overlay:
                overlay = ["test_gate.py"]
    else:
        workspace = live.Workspace(*project(path))
        if not workspace.database.is_file():
            raise Problem("No history. Review with undocore init --dry-run, then use undocore init.")
    app = Dashboard(workspace, run=args.run, example=args.demo, command=command, overlay=overlay)
    try:
        if args.once or not (sys.stdin.isatty() and sys.stdout.isatty()) or os.environ.get("TERM") == "dumb":
            snapshot(app)
        else:
            with screen() as read:
                if read is None:
                    snapshot(app)
                else:
                    interact(app, read, color_enabled() and not args.no_color)
    except EOFError:
        pass
    finally:
        app.close()
        for path in app.recovered:
            print("Verified recovery: " + clean(path))
    return 0
