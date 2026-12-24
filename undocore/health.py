"""Local state inspection. Status and verification never run project code."""
from __future__ import annotations

import json

from .storage import Problem, digest, read_file, safe_name


def status(store):
    ids = store.ids()
    before = store.get(ids[-1]) if ids else {}
    files = store.scan()
    changed = {"added": [], "modified": [], "deleted": []}
    for name in sorted(before.keys() | files.keys()):
        if name not in files:
            changed["deleted"].append(name)
        elif name not in before:
            changed["added"].append(name)
        elif (before[name][1] != (files[name][-1] & 0o777)
              or before[name][0] != digest(read_file(store.root, name, files[name]))):
            changed["modified"].append(name)
    if files != store.scan() or ids != store.ids():
        raise Problem("Workspace or history changed during inspection. Try again.")
    size = (store.folder / "history.db").stat().st_size
    return {"root": str(store.root), "mode": store.mode, "history": str(store.folder), "protected": bool(store.protection),
            "latest": ids[-1] if ids else None, "checkpoints": len(ids),
            "files": len(files), "bytes": size, "dirty": any(changed.values()), **changed}


def verify(store):
    """Check all references and file bytes in one consistent database view."""
    with store.db:
        store.db.execute("BEGIN")
        if store.db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise Problem("SQLite integrity check failed.")
        if store.db.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise Problem("Broken database reference.")
        points = set(store.ids())
        blobs = {r[0] for r in store.db.execute("SELECT digest FROM blobs")}
        checked = set() if store._legacy_layout else {
            r[0] for r in store.db.execute("SELECT point FROM manifests")}
        for point in points:
            manifest = store.get(point)
            if any(meta[0] not in blobs for meta in manifest.values()):
                raise Problem(f"Missing file data for checkpoint {point}.")
        for key in blobs:
            store.blob(key)
        runs = incomplete = 0
        for run, raw in store.db.execute("SELECT id,options FROM runs"):
            try:
                opts = json.loads(raw)
            except (TypeError, ValueError) as exc:
                raise Problem(f"Unreadable options for run {run}.") from exc
            if not isinstance(opts, dict) or not isinstance(opts.get("points"), list):
                raise Problem(f"Missing checkpoint list for run {run}.")
            plan = opts["points"]
            if (not plan or any(type(p) is not int or p not in points for p in plan)
                    or sorted(set(plan)) != plan):
                raise Problem(f"Invalid checkpoint references in run {run}.")
            rows = list(store.db.execute("SELECT point,status FROM results WHERE run=? ORDER BY point", (run,)))
            if [r[0] for r in rows] != plan[:len(rows)] or any(
                    r[1] not in {"pass", "fail", "error", "flaky", "timeout"} for r in rows):
                raise Problem(f"Unexpected results for run {run}.")
            if opts.get("pins_saved"):
                if store._legacy_layout:
                    raise Problem(f"Missing pinned files in run {run}.")
                saved = {}
                for name, key, mode in store.db.execute("SELECT name,digest,mode FROM pins WHERE run=?", (run,)):
                    safe_name(name)
                    if not isinstance(mode, int) or not 0 <= mode <= 0o777:
                        raise Problem(f"Malformed pinned file metadata in run {run}.")
                    saved[name] = key
                if saved != opts.get("overlay"):
                    raise Problem(f"Missing pinned files in run {run}.")
            runs += 1
            incomplete += len(rows) != len(plan)
    return {"checkpoints": len(points), "legacy_manifests": len(points - checked),
            "blobs": len(blobs), "runs": runs, "incomplete_runs": incomplete}
