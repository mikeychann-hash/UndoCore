"""Evaluate a user-selected command against independent copies of saved trees."""
from __future__ import annotations

import json
import ntpath
import os
import selectors
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import nullcontext
from pathlib import Path

from .output import write_new
from .storage import Changing, Problem, digest, now, read_file, safe_name

LOG_BYTES = 8192


def overlays(store, names):
    """Freeze selected, currently eligible project files once, before running any tests."""
    if not names:
        return {}
    files = store.scan()
    pins = {}
    for item in names:
        name = Path(item).as_posix()
        safe_name(name)
        selected = [n for n in files if n == name or n.startswith(name + "/")]
        if not selected:
            raise Problem(f"No included files match {item!r}. Use paths relative to the project root.")
        for n in selected:
            pins[n] = (read_file(store.root, n, files[n]), files[n][-1] & 0o777)
    after = store.scan()
    if files != after:
        raise Problem("Workspace changed while pinning test files. Retry the replay.")
    return pins


def options(store, run):
    row = store.db.execute("SELECT options FROM runs WHERE id=?", (run,)).fetchone()
    if not row:
        raise Problem(f"Unknown run {run}.")
    return json.loads(row[0])


def saved_tests(store, run):
    expected = options(store, run)["overlay"]
    rows = list(store.db.execute("SELECT name,digest,mode FROM pins WHERE run=?", (run,)))
    if not expected:
        raise Problem(f"Run {run} had no pinned files.")
    if expected != {name: key for name, key, _ in rows}:
        raise Problem("Pinned files unavailable. This run lacks matching saved file contents.")
    result = {}
    for name, key, mode in rows:
        safe_name(name)
        if not isinstance(mode, int) or not 0 <= mode <= 0o777:
            raise Problem("Invalid pinned file mode.")
        result[name] = (store.blob(key), mode)
    return result


def last_passing(store, run):
    options(store, run)
    point = store.db.execute(
        "SELECT MAX(point) FROM results WHERE run=? AND status='pass'", (run,)).fetchone()[0]
    if point is None:
        raise Problem(f"No passing checkpoint recorded for run {run}.")
    return point


def _pipe_reader(stream):
    """Return bytes, None if no output is ready, or b'' at EOF."""
    if os.name != "nt":
        os.set_blocking(stream.fileno(), False)
        return lambda: stream.read(32768)

    # Windows select() only supports sockets, and Python 3.10/3.11 cannot
    # make pipe handles nonblocking. There is only one reader of this pipe.
    import ctypes
    import msvcrt
    handle = ctypes.c_void_p(msvcrt.get_osfhandle(stream.fileno()))
    pending = ctypes.c_ulong()
    peek = ctypes.WinDLL("kernel32", use_last_error=True).PeekNamedPipe

    def read():
        if not peek(handle, None, 0, None, ctypes.byref(pending), None):
            error = ctypes.get_last_error()
            if error == 109:  # ERROR_BROKEN_PIPE, all writers have closed
                return b""
            raise ctypes.WinError(error)
        return stream.read(min(32768, pending.value)) if pending.value else None
    return read


class OutputTail:
    """Drain output without leaving a blocked thread if a descendant holds stdout."""

    def __init__(self, stream):
        self.read = _pipe_reader(stream)
        self.data = b""
        self.total = 0
        self.eof = False

    def drain(self):
        # Limit each batch so continuous output cannot starve cancellation.
        before = self.total
        for _ in range(32):
            block = self.read()
            if not block:
                self.eof = block == b""
                break
            self.total += len(block)
            self.data = (self.data + block)[-LOG_BYTES:]
        return self.total != before

    def finish(self, note):
        self.drain()
        if not self.eof:
            note += " (output stream still open)"
        if self.total > LOG_BYTES:
            note += " · last 8 KiB"
        return (note + "\n" + self.data.decode("utf-8", "replace").strip()).strip()


def terminate(proc):
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/pid", str(proc.pid), "/t", "/f"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass
        if proc.poll() is None:
            proc.kill()
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    proc.wait()


class Cancelled(Problem):
    """An explicitly cancelled test stops the run, preserving completed results."""


def _check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise Cancelled("Checks stopped. Completed results were saved.")


def _wait(proc, timeout, cancel, tail):
    deadline = time.monotonic() + timeout
    with (selectors.DefaultSelector() if os.name != "nt" else nullcontext()) as selector:
        if selector is not None:
            selector.register(proc.stdout, selectors.EVENT_READ)
        while True:
            _check_cancel(cancel)
            output = tail.drain()
            if proc.poll() is not None:
                return proc.returncode
            left = deadline - time.monotonic()
            if left <= 0:
                raise subprocess.TimeoutExpired(proc.args, timeout)
            if output:
                continue
            if selector is not None and not tail.eof:
                selector.select(min(.1, left))
                continue
            try:
                return proc.wait(timeout=min(.1 if tail.eof else .005, left))
            except subprocess.TimeoutExpired:
                continue


def _windows_executable(name, work):
    # CreateProcess resolves a relative program against the caller's directory
    # even when cwd is supplied. Keep bare executable names on the normal search
    # path. Join first because isabs(r"\tools\run.exe") changed in Python 3.13.
    if not ntpath.dirname(name):
        return name
    path = ntpath.join(str(work), name)
    if not ntpath.isabs(path):
        # D:run.exe on another drive depends on hidden per-drive working state.
        raise OSError(f"Ambiguous drive-relative executable {name!r}. Use a full path "
                      "or a path relative to the checkpoint.")
    return path


def _status(code, fail_exit):
    if code == 0:
        return "pass"
    # Windows reports fatal NTSTATUS codes as unsigned DWORDs.
    if code < 0 or code >= 0xC0000000 or (fail_exit is not None and code != fail_exit):
        return "error"
    return "fail"


def run_once(store, point, command, pins, timeout, fail_exit=None, *, cancel=None):
    with tempfile.TemporaryDirectory(prefix="lg-", dir=store.folder) as tmp:
        work = Path(tmp)
        identity = work.lstat()
        store.write_tree(point, work)
        for name, (data, mode) in pins.items():
            write_new(work, name, data, mode, identity, overlay=True)
        from .execution import test_process
        _check_cancel(cancel)
        with test_process(command, work) as (args, env):
            return _run_process(args, env, work, timeout, fail_exit, cancel)


def _run_process(args, env, work, timeout, fail_exit, cancel):
    _check_cancel(cancel)
    proc = subprocess.Popen(args, cwd=work, env=env, stdout=subprocess.PIPE, bufsize=0,
                            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            start_new_session=os.name != "nt")
    with proc.stdout:
        try:
            tail = OutputTail(proc.stdout)
            code = _wait(proc, timeout, cancel, tail)
            status, note = _status(code, fail_exit), f"Exit {code}"
        except subprocess.TimeoutExpired:
            terminate(proc)
            status, note = "timeout", f"Timed out after {timeout:g}s"
        except BaseException:
            if proc.poll() is None:
                terminate(proc)
            raise
        return status, tail.finish(note).replace(str(work), ".")


def summarize(rows):
    """Only compare neighboring points from the same run. Unknowns break the chain."""
    pairs = [(a["point"], b["point"]) for a, b in zip(rows, rows[1:])
             if a["status"] == "pass" and b["status"] == "fail" and b["point"] == a["point"] + 1]
    passing = [r["point"] for r in rows if r["status"] == "pass"]
    return {"last_pass": passing[-1] if passing else None, "regressions": pairs}


def execute(store, points, command, *, overlay=(), timeout=60, repeat=1, notify=None,
            append_run=None, pins_from=None, fail_exit=None, cancel=None, on_start=None):
    if not command:
        raise Problem("Supply a test command after --, for example -- @python -m unittest")
    if not points:
        raise Problem("The selected checkpoint range is empty.")
    if not (0 < timeout <= 86400 and 1 <= repeat <= 10):
        raise Problem("Use a timeout up to 86400 seconds and 1–10 repetitions.")
    if fail_exit is not None and not 1 <= fail_exit <= 255:
        raise Problem("Use a failure exit code from 1 to 255.")
    if pins_from is not None and overlay:
        raise Problem("Use --overlay or --pins-from separately.")
    if points != sorted(set(points)) or not set(points).issubset(store.ids()):
        raise Problem("Select existing checkpoint numbers in ascending order.")
    pins = saved_tests(store, pins_from) if pins_from is not None else overlays(store, overlay)
    opts = {"test_image": os.environ.get("UNDOCORE_TEST_IMAGE"), "command": list(command), "fail_exit": fail_exit, "pins_saved": True,
            "overlay": {n: digest(data) for n, (data, _) in pins.items()},
            "repeat": repeat, "timeout": timeout, "points": points}
    with store.db:
        if append_run is None:
            run = store.db.execute("INSERT INTO runs(started,options) VALUES(?,?)",
                                   (now(), json.dumps(opts))).lastrowid
            for name, (data, mode) in pins.items():
                store.db.execute("INSERT INTO pins VALUES (?,?,?,?)",
                                 (run, name, store.save_blob(data), mode))
        else:
            run = append_run
            previous = options(store, run)
            saved = previous.pop("points")
            if previous != {k: v for k, v in opts.items() if k != "points"} or min(points) <= max(saved):
                raise Problem("Watch session settings or ordering changed.")
            opts["points"] = saved + points
            store.db.execute("UPDATE runs SET options=? WHERE id=?", (json.dumps(opts), run))
    if on_start is not None and append_run is None:
        on_start(run)
    rows = []
    for index, point in enumerate(points):
        started = time.monotonic()
        attempts = []
        for _ in range(repeat):
            try:
                _check_cancel(cancel)
                attempts.append(run_once(store, point, command, pins, timeout, fail_exit, cancel=cancel))
            except OSError as e:
                attempts.append(("error", str(e)))
                break
        statuses = {x[0] for x in attempts}
        status = ("error" if "error" in statuses else "flaky" if len(statuses) > 1 else attempts[0][0])
        # Preserve the outcome of every attempt, even if an earlier log was long.
        budget = LOG_BYTES // len(attempts) - 4
        fragments = []
        for idx, (outcome, log) in enumerate(attempts, 1):
            heading = f"Attempt {idx} · {outcome}\n" if repeat > 1 else ""
            available = budget - len(heading.encode())
            raw = log.encode("utf-8", "replace")
            if len(raw) > available:
                marker = "\n…\n".encode()
                log = (raw[:40] + marker + raw[-(available - 40 - len(marker)):]).decode("utf-8", "ignore")
            else:
                log = raw.decode("utf-8")
            fragments.append(heading + log)
        detail = "\n\n".join(fragments)
        row = dict(run=run, point=point, status=status,
                   elapsed=round(time.monotonic() - started, 3), detail=detail)
        # Stop may arrive during a short final wait or workspace cleanup.
        _check_cancel(cancel)
        with store.db:
            store.db.execute("INSERT INTO results VALUES(:run,:point,:status,:elapsed,:detail)", row)
        rows.append(row)
        if notify:
            notify(row, index + 1, len(points))
    run_rows = rows if append_run is None else list(store.db.execute(
        "SELECT point,status FROM results WHERE run=? ORDER BY point", (run,)))
    return {"run": run, "results": rows, **summarize(run_rows)}


def exit_code(result):
    statuses = {r["status"] for r in result["results"]}
    if statuses - {"pass", "fail"}:
        return 2
    return int("fail" in statuses)


def watch(store, label, interval, settle, on_save, *, stop=None, max_wait=30):
    """Group edits after a quiet period and keep trying after concurrent writes."""
    if not (0.05 <= interval <= 3600 and 0 <= settle <= 3600 and 0 < max_wait <= 86400):
        raise Problem("Use --interval 0.05–3600, --settle 0–3600 and --max-wait up to 86400.")
    point, created, saved = store.capture(label)
    on_save(point, created)
    # On Windows an in-place edit can preserve size, write time and creation
    # time. Bound the gap between full reads while the watcher is idle.
    refresh = time.monotonic() + max_wait if os.name == "nt" else None
    candidate = dirty_since = last_edit = None
    while stop is None or not stop.wait(interval):
        if stop is None:
            time.sleep(interval)
        try:
            current = store.scan()
            if current == saved:
                candidate = dirty_since = None
                if refresh is None or time.monotonic() < refresh:
                    continue
            else:
                timestamp = time.monotonic()
                if candidate is None:
                    dirty_since = timestamp
                if current != candidate:
                    candidate, last_edit = current, timestamp
                if timestamp - last_edit < settle and timestamp - dirty_since < max_wait:
                    continue
            previous_point = point
            point, created, saved = store.capture(label, incremental=True)
            if refresh is not None:
                refresh = time.monotonic() + max_wait
        except Changing:
            candidate = dirty_since = None
            continue
        candidate = dirty_since = None
        # A hook or a manual snapshot may have won the same edit race.
        if point != previous_point:
            on_save(point, created)
