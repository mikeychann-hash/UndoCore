"""Desktop operations independent of the graphics toolkit.

Each operation owns its SQLite connection. The main thread receives values via
a queue and never waits on locks, scans, child processes, or filesystem writes.
"""
from __future__ import annotations

import json
import os
import shlex
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from .recovery import recover_pass
from .replay import Cancelled, execute, watch
from .storage import Problem, Store, inventory, location, project

WINDOW = 100


@dataclass(frozen=True)
class Workspace:
    root: Path
    mode: str

    @property
    def database(self):
        return location(self.root) / "history.db"

    def connect(self):
        return Store(self.root, self.mode)

    def reader(self):
        # Read in a short transaction. Never contend for the writer slot on a tick.
        path = self.database
        if path.is_symlink() or path.parent.is_symlink():
            raise Problem("History must be a regular local file.")
        store = Store.from_backup(path, working=True)
        store.db.execute("PRAGMA busy_timeout=500")
        if os.path.normcase(str(store.root)) != os.path.normcase(str(self.root)) or store.mode != self.mode:
            store.close()
            raise Problem("Project or history changed. Reopen the project.")
        return store


@dataclass(frozen=True)
class Preview:
    workspace: Workspace
    paths: tuple[str, ...]
    size: int


def inspect_project(path):
    folder = Path(path).expanduser().resolve(strict=True)
    try:
        root, mode = project(folder)
    except Problem:
        root, mode = project(folder, plain=True)
    workspace = Workspace(root, mode)
    if workspace.database.exists():
        with closing(workspace.connect()) as store:
            if store.ids():
                return workspace
    files = inventory(root, mode)
    return Preview(workspace, tuple(files), sum(info[0] for info in files.values()))


def initialize(preview, *, protected=None):
    ws = preview.workspace
    if tuple(inventory(ws.root, ws.mode)) != preview.paths:
        raise Problem("File selection changed during review. Reopen this folder and preview it again.")
    with closing(Store(ws.root, ws.mode, create=True, protected=protected)) as store:
        store.capture("Desktop baseline", allowed_paths=preview.paths)
    return ws


def command_args(text, *, windows=None):
    """Parse direct argv, retaining drive separators and quoted Windows paths."""
    if not text.strip() or any(c in text for c in ("\x00", "\r", "\n")):
        raise Problem("Enter a single test command, for example @python test_gate.py")
    if windows is None:
        windows = os.name == "nt"
    lexer = shlex.shlex(text, posix=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    if windows:
        lexer.escape = ""
    try:
        args = list(lexer)
    except ValueError as exc:
        raise Problem(f"Check command quoting. {exc}") from exc
    if not args or not args[0]:
        raise Problem("Enter an executable or @python.")
    return args


@dataclass(frozen=True)
class Point:
    id: int
    captured: str
    label: str
    status: str


@dataclass(frozen=True)
class Timeline:
    workspace: Workspace
    points: tuple[Point, ...]  # newest first
    total: int
    runs: tuple[int, ...]
    run: int | None
    passes: tuple[int, ...]
    command: str
    pinned: int
    tested: int
    planned: int
    page: int

    def target(self, selected):
        """Do not recover a future pass when inspecting an earlier failure."""
        return next((n for n in self.passes if n <= selected), None)

    def initial(self):
        for newer, older in zip(self.points, self.points[1:]):
            if newer.status == "fail" and older.status == "pass" and newer.id == older.id + 1:
                return newer.id
        return self.points[0].id if self.points else None


def timeline(ws, run=None, page=0):
    with closing(ws.reader()) as store:
        db = store.db
        db.execute("BEGIN")
        total = db.execute("SELECT count(*) FROM points").fetchone()[0]
        page = min(max(page, 0), max(0, (total - 1) // WINDOW))
        runs = tuple(row[0] for row in db.execute("SELECT id FROM runs ORDER BY id DESC LIMIT 100"))
        if run is None and runs:
            run = runs[0]
        passes = ()
        pinned = tested = planned = 0
        cmd = ""
        if run is not None:
            row = db.execute("SELECT options FROM runs WHERE id=?", (run,)).fetchone()
            if not row:
                raise Problem("Selected test run is unavailable. Switch to Latest.")
            if run not in runs:
                runs += (run,)
            meta = json.loads(row[0])
            cmd = " ".join(meta["command"])[:500]
            pinned, planned = len(meta["overlay"]), len(meta["points"])
            tested = db.execute("SELECT COUNT(*) FROM results WHERE run=?", (run,)).fetchone()[0]
            passes = tuple(row[0] for row in db.execute(
                "SELECT point FROM results WHERE run=? AND status='pass' ORDER BY point DESC", (run,)))
        points = tuple(Point(*row) for row in db.execute("""
            SELECT p.id, p.captured, p.label, COALESCE(r.status, 'untested')
            FROM points AS p LEFT JOIN results AS r ON r.point=p.id AND r.run=?
            ORDER BY p.id DESC LIMIT ? OFFSET ?
        """, (run, WINDOW, page * WINDOW)))
        return Timeline(ws, points, total, runs, run, passes, cmd, pinned, tested, planned, page)


def detail(ws, run, point):
    with closing(ws.reader()) as store:
        db = store.db
        db.execute("BEGIN")
        result = db.execute("SELECT detail, elapsed FROM results WHERE point=? AND run=?",
                            (point, run)).fetchone()
        output = (f"Run {run}  ·  {result['elapsed']:.3f}s\n\n{result['detail']}"
                  if result else "No result for this checkpoint in the selected run.")
        if point == 1:
            return f"Baseline  ·  {len(store.get(point))} saved files", output
        changes = []
        for name, kind, text in store.diff(point - 1, point, limit=12000, max_files=15):
            if len(changes) == 15:
                changes.append(f"More files available with undocore diff {point - 1} {point}")
                break
            changes.append(f"{kind.upper()}   {name}\n{text}")
        return "\n\n".join(changes), output


def snapshot(ws):
    with closing(ws.connect()) as store:
        return store.capture("Desktop checkpoint")[:2]


def monitor(ws, stop, notify, interval=.5, settle=1.5, *, command=None, overlay="", tested=None, on_start=None):
    """Capture and optionally test each observed save with a single frozen test plan."""
    args = command_args(command) if command is not None else None
    pin = overlay.strip()
    run = None
    with closing(ws.connect()) as store:
        def saved(point, created):
            nonlocal run
            notify(point, created)
            if args and not stop.is_set():
                result = execute(store, [point], args, append_run=run, cancel=stop,
                                 overlay=[pin] if pin and run is None else [],
                                 pins_from=run if pin else None, on_start=on_start)
                run = result["run"]
                if tested:
                    tested(result["results"][0])
        try:
            watch(store, "Desktop · Autosave", interval, settle, saved, stop=stop)
        except Cancelled:
            if not stop.is_set():
                raise
        return store.capture("Desktop · Watch stopped")[:2]


def run_checks(ws, command, overlay, ids, notify, cancel, on_start=None):
    args = command_args(command)
    with closing(ws.connect()) as store:
        if ids is None:
            ids = [store.capture("Desktop · Check")[0]]
        return execute(store, list(ids), args, overlay=[overlay.strip()] if overlay.strip() else [],
                       notify=notify, cancel=cancel, on_start=on_start)


def recover(state, point):
    if state.run is None or point not in state.passes:
        raise Problem("Select a passing checkpoint first.")
    with closing(state.workspace.connect()) as store:
        return recover_pass(store, state.run, point)
