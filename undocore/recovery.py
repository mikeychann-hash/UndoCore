"""One-click export of a tested checkpoint into a new, verified sibling folder."""
from __future__ import annotations

import errno
import json
import os
import shutil
import stat
import secrets
from pathlib import Path

from .output import reserve, write_new
from .storage import Problem, Store, digest, key_for, linked, read_file, sync_directory


def _id(value: int, label: str) -> None:
    if type(value) is not int or not 1 <= value <= 2**63 - 1:
        raise Problem(f"Select a valid {label} number.")


def _passing_point(store: Store, run: int, point: int | None) -> int:
    _id(run, "run")
    if point is not None:
        _id(point, "checkpoint")
    # Read the plan and its result together. A live watch can append a point
    # while the dashboard is open, but both values must describe the same run.
    row = store.db.execute(
        "SELECT runs.options, MAX(results.point) AS passing FROM runs "
        "LEFT JOIN results ON results.run=runs.id AND results.status='pass' "
        "AND (? IS NULL OR results.point=?) WHERE runs.id=? GROUP BY runs.id",
        (point, point, run),
    ).fetchone()
    if row is None:
        raise Problem(f"Unknown run {run}.")
    plan = json.loads(row["options"])
    planned = plan.get("points") if isinstance(plan, dict) else None
    if (not isinstance(planned, list) or not all(type(p) is int and p > 0 for p in planned)
            or sorted(set(planned)) != planned):
        raise Problem(f"Run {run} has an invalid checkpoint list.")
    selected = row["passing"]
    if selected is None:
        if point is None:
            raise Problem(f"No passing checkpoint recorded for run {run}.")
        raise Problem(f"Checkpoint {point} has no passing result in run {run}.")
    if selected not in planned:
        raise Problem(f"The passing result is outside the checkpoint list for run {run}.")
    return selected


def _reserve(store: Store, point: int) -> Path:
    root = store.root
    if (not root.is_absolute() or root == root.parent or root.resolve() != root
            or root.parent.is_relative_to(store.folder)):
        raise Problem("The original workspace location changed. Use restore with an explicit --to path.")
    # A single exclusive mkdir arbitrates competing clicks and independent processes.
    # Never reuse a destination, even if it appears empty.
    stem = f"{root.name}-recovered-{point}"
    for index in range(1, 101):
        target = root.with_name(stem if index == 1 else f"{stem}-{index}")
        try:
            reserve(target)
        except FileExistsError:
            continue
        except OSError as exc:
            # Windows reports ERROR_FILENAME_EXCED_RANGE as WinError 206,
            # which can arrive with ENOENT instead of ENAMETOOLONG.
            if exc.errno != errno.ENAMETOOLONG and getattr(exc, "winerror", None) != 206:
                raise
            break
        return target
    # Avoid endlessly probing busy folders and support long project names.
    fallback = root.parent / f"undocore-recovered-{point}-{secrets.token_hex(12)}"
    reserve(fallback)
    return fallback


def _verify(target: Path, manifest: dict, marker: Path) -> None:
    """Read back the exported bytes, independent of the original project and the DB."""
    def failed(exc):
        raise exc

    count = 0
    for current, directories, names in os.walk(target, topdown=False, onerror=failed):
        folder = Path(current)
        if any(linked((folder / d).lstat()) for d in directories):
            raise Problem("Unexpected link in recovered folder.")
        for name in names:
            if folder == target and name == marker.name:
                continue
            # Looking up each expected name can miss case-folded directories
            # on Windows. Compare the actual spelling returned by the OS.
            relative = (folder / name).relative_to(target).as_posix()
            if relative not in manifest:
                raise Problem(f"Recovered filename differs from checkpoint: {relative!r}.")
            count += 1
        sync_directory(folder)
    if count != len(manifest):
        raise Problem("The recovered file count differs from the checkpoint.")
    for name, (expected, mode) in manifest.items():
        info = (target / name).lstat()
        if linked(info) or not stat.S_ISREG(info.st_mode):
            raise Problem(f"Expected a regular file for {name}.")
        if digest(read_file(target, name, key_for(info))) != expected:
            raise Problem(f"Read-back verification failed for {name}.")
        if os.name == "posix" and stat.S_IMODE(info.st_mode) & 0o777 != mode:
            raise Problem(f"Permissions changed during recovery for {name}.")


def recover_pass(store: Store, run: int, point: int | None = None) -> Path:
    """Export the selected pass, defaulting to the last pass within this run.

    Only original snapshot files are included. Test overlays remain in history.
    Each caller uses its own Store connection in the thread that owns it.
    """
    if hasattr(store, "_backup"):
        raise Problem("Use restore --backup with an explicit --to path for a backup.")
    try:
        point = _passing_point(store, run, point)
        manifest = store.get(point)
    except (TypeError, ValueError) as exc:
        raise Problem("Cannot read the run or checkpoint metadata. Run undocore verify.") from exc
    return export_verified(store, point, _reserve(store, point), manifest)


def export_verified(store: Store, point: int, target: Path, manifest: dict, *, selected=None) -> Path:
    """Fill a newly reserved folder. A hard stop leaves an explicit warning."""
    identity = target.lstat()
    try:
        # Flush the warning before any snapshot files can become visible. A
        # crash cannot be handled by our normal exception cleanup.
        marker = target / f"UNDOCORE-INCOMPLETE-{secrets.token_hex(12)}.txt"
        write_new(target, marker.name,
                  b"UndoCore recovery did not finish. Recover again to a new folder.\n",
                  0o600, identity, durable=True)
        sync_directory(target)
        sync_directory(target.parent)
        store.write_tree(point, target, selected=selected, durable=True, identity=identity)
        _verify(target, manifest, marker)
        if not os.path.samestat(identity, target.lstat()):
            raise Problem("The recovery folder changed during export.")
        marker.unlink()
        sync_directory(target)
    except BaseException as exc:
        # Only the private folder reserved by this invocation may be removed.
        try:
            if os.path.samestat(identity, target.lstat()):
                shutil.rmtree(target)
        except FileNotFoundError:
            pass
        except OSError as cleanup_error:
            raise Problem(f"Recovery failed. Check the incomplete folder {target}: {cleanup_error}") from exc
        raise
    return target
