"""Build a self-contained report with bounded log and source previews."""
from __future__ import annotations

import json
import os
import tempfile
from importlib.resources import files
from pathlib import Path

from .replay import options, summarize
from .storage import Problem, now

MAX_COMMAND = 2000
MAX_FILES = 100
MAX_LOG_CHARS = 4 * 1024 * 1024
MAX_DIFF_CHARS = 6 * 1024 * 1024


def history(store, limit=None):
    """Return the newest entries in chronological order without reading older rows."""
    rows = store.db.execute("""
        SELECT p.id,p.label,p.captured,r.status,r.run FROM points p
        LEFT JOIN results r ON r.point=p.id AND r.run=(
          SELECT MAX(run) FROM results WHERE point=p.id)
        ORDER BY p.id DESC LIMIT ?
    """, (-1 if limit is None else limit,))
    result = [dict(r) for r in rows]
    result.reverse()
    return result


def describe(store, limit=100, *, run=None, summary=False):
    if not 1 <= limit <= 1000:
        raise Problem("Report limit must be 1–1000.")
    with store.db:
        store.db.execute("BEGIN")
        return _describe(store, limit, run, summary)


def _describe(store, limit, run, summary):
    ids = store.ids()
    if not ids:
        raise Problem("No saved checkpoints.")
    first, last = ids[0], ids[-1]
    if run is not None:
        plan = options(store, run)["points"]
        first, last = min(plan), max(plan)
    selected = [dict(p) for p in store.db.execute(
        "SELECT id,label,captured FROM points WHERE id BETWEEN ? AND ? ORDER BY id DESC LIMIT ?",
        (first, last, limit))]
    if not selected:
        raise Problem("No checkpoints available in the selected range.")
    budget = MAX_DIFF_CHARS
    for p in selected:
        p["changes"] = []
        if summary:
            p["label"] = "Checkpoint " + str(p["id"])
        if p["id"] == ids[0]:
            p["count"] = len(store.get(p["id"]))
            continue
        p["count"] = 0
        # Compare metadata first so a huge edit cannot render unbounded diffs.
        if summary or budget <= 0:
            changes = store.diff(p["id"] - 1, p["id"], limit=0)
        else:
            changes = store.diff(p["id"] - 1, p["id"], limit=16000, max_files=MAX_FILES)
        for name, kind, text in changes:
            p["count"] += 1
            if summary or p["count"] > MAX_FILES:
                continue
            if budget <= 0:
                text = ""
            budget -= len(text)
            p["changes"].append({"name": name, "kind": kind, "diff": text})
    selected.reverse()
    runs, log_budget = [], MAX_LOG_CHARS
    query = "SELECT id,started,options FROM runs"
    if run is not None:
        query += " WHERE id=?"
    query += " ORDER BY id DESC LIMIT 100"
    for row in store.db.execute(query, (run,) if run is not None else ()):
        results = []
        for entry in store.db.execute(
                "SELECT point,status,elapsed,detail FROM results "
                "WHERE run=? AND point BETWEEN ? AND ? ORDER BY point",
                (row["id"], selected[0]["id"], selected[-1]["id"])):
            item = dict(entry)
            if summary:
                item["detail"] = ""
            elif log_budget <= 0:
                item["detail"] = "Output omitted. Use --run to focus on this run."
            else:
                log_budget -= len(item["detail"])
            results.append(item)
        if results or run is not None:
            opts = json.loads(row["options"])
            command = [] if summary else [" ".join(opts["command"])[:MAX_COMMAND]]
            runs.append({"id": row["id"], "started": row["started"], "results": results,
                         "command": command, "pins": [] if summary else list(opts["overlay"])[:4],
                         "pin_count": len(opts["overlay"]), "repeat": opts["repeat"],
                         "planned": len(opts["points"]), **summarize(results)})
    return {"project": "Summary" if summary else store.root.name,
            "points": selected, "total": len(ids), "summary": summary,
            "runs": runs, "generated": now()}


def report(store, output=None, limit=100, *, run=None, summary=False, protected=False):
    payload = describe(store, limit, run=run, summary=summary)
    tpl = files(__package__).joinpath("viewer.html").read_text(encoding="utf-8")
    html = tpl.replace("__LG_JSON__", json.dumps(payload, ensure_ascii=True).replace("<", "\\u003c"))
    from .protection import Protection, save_private
    protection = store.protection or (Protection(store.root) if protected else None)
    data = protection.seal_report(html) if protection else html.encode("utf8")
    name = "summary.html" if summary else "timeline.html"
    if protection:
        name += ".uc"
    if output:
        target = Path(output).expanduser().absolute()
        save_private(target, data)
        return target
    target = store.folder / name
    with tempfile.NamedTemporaryFile(mode="wb", delete=False, dir=store.folder) as f:
        temp = Path(f.name)
        try:
            f.write(data)
            f.close()
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)
    return target
