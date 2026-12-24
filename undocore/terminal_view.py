"""Render the same checkpoint data for wide, compact and non-interactive terminals."""
from __future__ import annotations

from functools import lru_cache

from .console import RESET, STATUS, cells, clean, clip, paint, width
from .diff_view import diff_rows
from .live import WINDOW

ASCII = str.maketrans("╭╮╰╯─│✓×›·…↑↓↵←→", "++++-|vx>..^v<<>")
SIGNS = {"pass": "✓", "fail": "×", "untested": "·", "timeout": "!", "error": "!", "flaky": "~"}
HELP = [
    ("Up / Down", "Select a newer or older checkpoint. k / j also work."),
    ("Left / Right", "Move backward or forward on the timeline."),
    ("Home / End", "Newest or oldest checkpoint on this page."),
    ("[ / ]", "Older or newer history page (100 checkpoints each)."),
    (", / .", "Older or newer test run. L follows the latest run."),
    ("Tab", "Switch between changes and saved test output."),
    ("PgUp / PgDn", "Scroll details. H / F scroll left or right."),
    ("S", "Save the current project as a checkpoint."),
    ("W", "Start or stop watching edits. No automatic tests."),
    ("T / P", "Test current files or replay this page with your command."),
    ("R", "Recover the indicated passing copy in a new folder."),
    ("Esc", "Dismiss a prompt or cancel a running test."),
    ("? / Q", "Return to the dashboard or quit."),
]


@lru_cache(maxsize=128)
def _style(fg, bg, bold):
    return paint(fg, bg, bold)


class Screen:
    """Cell canvas. Only our own style codes can reach the terminal unescaped."""

    def __init__(self, columns, rows, color=True, ascii_only=False):
        self.w, self.h = columns, rows
        self.color, self.ascii = color, ascii_only
        self.grid = [[(" ", "text", "bg", False)] * columns for _ in range(rows)]

    def put(self, x, y, text, fg="text", bg="panel", bold=False, limit=None, *, skip=0):
        if not 0 <= y < self.h or x < 0 or x >= self.w:
            return
        text = clean(text)
        if self.ascii:
            text = text.translate(ASCII).encode("ascii", "replace").decode()
        if limit is not None:
            text = clip(text, limit, "." if self.ascii else "…")
        row = self.grid[y]
        for ch in text:
            span = cells(ch)
            if skip > 0:
                skip -= span
                if skip < 0:
                    x += 1
                continue
            if span == 0:
                if x and row[x-1][0].strip():
                    row[x-1] = (row[x-1][0]+ch, *row[x-1][1:])
                continue
            if x + span > self.w:
                break
            row[x] = (ch, fg, bg, bold)
            if span == 2:
                row[x+1] = ("", fg, bg, bold)
            x += span

    def fill(self, x, y, n, bg):
        if 0 <= y < self.h and 0 <= x < self.w:
            n = max(0, min(self.w-x, n))
            self.grid[y][x:x+n] = [(" ", "text", bg, False)] * n

    def panel(self, x, y, w, h, name, side=""):
        self.put(x, y, "╭" + "─"*(w-2) + "╮", "edge", "bg")
        self.put(x+2, y, f" {name} ", "text", "bg", True, w-5)
        if side and w > len(name)+len(side)+9:
            self.put(x+w-len(side)-4, y, f" {side} ", "muted", "bg")
        for j in range(y+1, y+h-1):
            self.fill(x, j, w, "panel")
            self.put(x, j, "│", "edge")
            self.put(x+w-1, j, "│", "edge")
        self.put(x, y+h-1, "╰" + "─"*(w-2) + "╯", "edge", "bg")

    def lines(self):
        for row in self.grid:
            parts, style = [], None
            for text, fg, bg, bold in row:
                if self.color and style != (fg, bg, bold):
                    style = (fg, bg, bold)
                    parts.append(_style(*style))
                parts.append(text)
            yield "".join(parts) + RESET if self.color else "".join(parts)


def window(index, count, length):
    return max(0, min(index - length//2, count - length))


def timeline(s, app, y, captions):
    items = app.state.points[::-1]
    current = len(items)-1-app.index
    widest = len(str(items[-1].id)) + 6
    visible = min(len(items), max(1, (s.w-8)//(widest+2)))
    start = window(current, len(items), visible)
    spacing = min(22, (s.w-12)//max(1, visible))
    first = (s.w - spacing*(visible-1))//2
    if start:
        s.put(3, y, "…", "muted")
    if start + visible < len(items):
        s.put(s.w-4, y, "…", "muted")
    for i, p in enumerate(items[start:start+visible]):
        x = first + i*spacing
        selected = i+start == current
        fg = STATUS.get(p.status, "gold")
        title = f"{SIGNS.get(p.status, '!')} #{p.id}"
        if i:
            prev = items[start+i-1]
            left = x-spacing + (len(str(prev.id))+6)//2
            right = x - (len(title)+2)//2
            s.put(left, y, "─"*(right-left), fg if prev.status == p.status else "edge")
        tag = f"[{title}]" if selected and not s.color else f" {title} "
        s.put(x - len(tag)//2, y, tag, "ink" if selected else fg,
              fg if selected else "panel", selected)
        if captions and spacing >= 14:
            caption = ""
            if p.id == app.target:
                caption = "last pass" if app.state.passes[0] == p.id else "recover here"
            elif (start+i > 0 and p.status == "fail" and items[start+i-1].status == "pass"
                  and p.id == items[start+i-1].id+1):
                caption = "first failure"
            if caption:
                s.put(x-len(caption)//2, y+1, caption, fg)


def history(s, app, x, y, w, h):
    state = app.state
    pages = (state.total + WINDOW-1)//WINDOW
    sub = f"{state.page+1}/{pages}" if pages > 1 else str(state.total)
    s.panel(x, y, w, h, "History", sub)
    stride = 2 if len(state.points) <= (h-3)//2 else 1
    count = (h-2)//stride
    start = window(app.index, len(state.points), count)
    top = y + 1 + (h-2-min(len(state.points), count)*stride)//2 if stride == 2 else y+1
    num = max(3, len(str(state.points[0].id))+1)
    for i, pt in enumerate(state.points[start:start+count]):
        j = top + i*stride
        active = i+start == app.index
        bg = "selection" if active else "panel"
        if active:
            s.fill(x+1, j, w-2, bg)
            s.put(x+1, j, "›", "mint", bg, True)
        s.put(x+3, j, SIGNS.get(pt.status, "!"), STATUS.get(pt.status, "gold"), bg, True)
        s.put(x+5, j, f"#{pt.id}", "text" if active else "muted", bg, active)
        s.put(x+6+num, j, pt.label, "text", bg, active, w-8-num)


def _rows(text, logs):
    if logs:
        for line in text.splitlines():
            yield [(clean(line), "log")]
        return
    parts = []
    for span, kind in diff_rows(text):
        parts.append((clean(span.rstrip("\n")), kind))
        if span.endswith("\n"):
            yield parts
            parts = []
    if parts:
        yield parts


STYLES = {
    "file": ("text", "raised"), "kind": ("muted", "raised"), "muted": ("muted", "panel"),
    "gutter": ("muted", "panel"), "added": ("mint", "add"), "removed": ("red", "del"),
    "added_focus": ("text", "hot_add"), "removed_focus": ("text", "hot_del"),
}


@lru_cache(maxsize=2)
def details(text, logs):
    lines = list(_rows(text, logs))
    totals = {k: sum(any(tag == k for _, tag in row) for row in lines)
              for k in ("added", "removed")}
    longest = max((sum(width(t) for t, _ in row) for row in lines), default=0)
    return lines, totals, longest


def detail(s, app, x, y, w, h):
    pt = app.point
    app.show_target = spacious = h >= 15
    s.panel(x, y, w, h, "Changes    Test output")
    s.put(x+3, y, "Changes", "muted" if app.logs else "mint", "bg", not app.logs)
    s.put(x+14, y, "Test output", "mint" if app.logs else "muted", "bg", app.logs)
    active = x+13 if app.logs else x+2
    if not s.color:
        s.put(active, y, ">", "text", "bg")
    top = y+1+int(spacious)
    s.put(x+2, top, f"#{pt.id}  {pt.label}", bold=True, limit=w-14)
    s.put(x+w-3-len(pt.status), top, pt.status.upper(), STATUS.get(pt.status, "gold"), bold=True)
    lines, totals, longest = details(app.detail[int(app.logs)], app.logs)
    start = top + 1 + int(spacious)
    room = h - (start-y) - (4 if spacious else 2)
    app.visible = max(1, room)
    app.scroll = min(max(0, app.scroll), max(0, len(lines)-room))
    app.pan = min(max(0, app.pan), max(0, longest - (w-4)))
    if len(lines) > room or app.pan:
        indicator = f" {app.scroll+1}–{min(len(lines),app.scroll+room)}/{len(lines)} "
        s.put(x+w-2-len(indicator), y, indicator, "muted", "bg")
    spacer = int(spacious and len(lines) < room and lines and lines[0][0][1]=="file")
    for offset, row in enumerate(lines[app.scroll:app.scroll+room]):
        j = start+offset+(spacer if offset else 0)
        bg = STYLES.get(row[-1][1], ("text", "panel"))[1]
        s.fill(x+1, j, w-2, bg)
        pos = -app.pan
        for part, kind in row:
            fg, shade = STYLES.get(kind, ("text", "panel"))
            if kind == "gutter":
                shade = bg
            col = max(0, pos)
            length = width(part)
            if pos+length > 0 and col < w-4:
                s.put(x+2+col, j, part, fg, shade, kind=="file" or kind.endswith("_focus"),
                      limit=w-4-col+max(0,-pos), skip=max(0,-pos))
            pos += length
    if not app.logs and len(lines) <= room and not app.pan and any(totals.values()) and w > 44:
        plus, minus = f" +{totals['added']} ", f" -{totals['removed']} "
        s.put(x+w-len(plus+minus)-2, y, plus, "mint", "bg")
        s.put(x+w-len(minus)-2, y, minus, "red", "bg")
    if spacious:
        s.put(x+2, y+h-4, "─"*(w-4), "edge")
        target = f"Recover #{app.target}" if app.target else "No pass yet in this run"
        s.put(x+3, y+h-3, target, "mint" if app.target else "muted", bold=True, limit=w-6)
        if app.target:
            s.put(x+len(target)+5, y+h-3, "│  Copy to a new folder", "muted", limit=w-8-len(target))


def legend(s, app):
    row = s.h - 1 - int(s.h >= 29)
    if app.help:
        pairs = [("?", "Back"), ("Q", "Quit")]
    elif app.confirm:
        pairs = [("Y", "Confirm"), ("Esc", "Cancel")]
    else:
        pairs = [("↑↓", "Select"), ("Tab", "View"), ("R", "Recover"), ("?", "Help"), ("Q", "Quit")]
        if s.w < 62:
            pairs[0] = ("↑↓", "Move")
        if s.w >= 76:
            pairs.insert(2, ("S", "Save"))
        if s.w >= 92:
            pairs.insert(3, ("W", "Stop" if app.watching else "Watch"))
        if s.w >= 107:
            pairs.insert(4, ("P", "Replay"))
    x = 2
    for key, action in pairs:
        if x+len(key)+len(action)+4 > s.w:
            break
        s.put(x, row, f" {key} ", "mint", "raised", True)
        s.put(x+len(key)+3, row, action, "text", "bg")
        x += len(key)+len(action)+4 + int(s.w >= 112) * 2


def render(app, cols, rows, color=True, ascii_only=False):
    s = Screen(cols, rows, color, ascii_only)
    state = app.state
    if cols < 56 or rows < 19:
        s.put(0, 0, " UndoCore ", "ink", "mint", True)
        s.put(0, 2, "Resize to 57 × 19 or larger. Q quits.", "text", "bg", limit=cols)
        return list(s.lines())
    wide = cols >= 90
    tall = rows >= 29
    y = int(tall)
    s.put(1, y, " ✓ UndoCore ", "ink", "mint", True)
    s.put(16, y, "│", "edge", "bg")
    s.put(19, y, state.workspace.root.name, "text", "bg", True, cols-47)
    env = "WATCHING" if app.watching else "DEMO" if app.example else state.workspace.mode.upper()
    s.put(cols-len(env)-19, y, env, "mint" if app.watching else "muted", "bg", True)
    s.put(cols-17, y, "· LOCAL HISTORY", "muted", "bg")
    top = 3 if tall else 1
    if app.help:
        s.panel(1, top, cols-2, rows-top-2-int(tall), "Keyboard shortcuts")
        for i, (keys, desc) in enumerate(HELP):
            j = top+1+i*(2 if rows >= 34 else 1)
            s.put(4, j, keys, "mint", bold=True)
            s.put(20, j, desc, "text", limit=cols-24)
        legend(s, app)
        return list(s.lines())
    run = f"Run #{state.run}" if state.run else "No test run"
    title = f"{state.tested}/{state.planned} checked" if state.run else "Local checkpoints"
    size = 6 if tall else 4
    s.panel(1, top, cols-2, size, run, title)
    counts = [(key, sum(p.status == key for p in state.points)) for key in ("pass", "fail")]
    cmd = state.command or "No tests recorded yet"
    s.put(4, top+1, cmd, "text", limit=cols-30 if state.run else cols-9)
    if state.run:
        s.put(cols-26, top+1, f"{counts[0][1]:>3} passed", "mint", bold=True)
        s.put(cols-14, top+1, f"{counts[1][1]:>3} failed", "red", bold=True)
    timeline(s, app, top+size-2-int(tall), tall)
    body = top+size+int(tall)
    height = rows-body-3-int(tall)
    if wide:
        left = min(54, max(35, int(cols*.37)))
        history(s, app, 1, body, left, height)
        detail(s, app, left+2, body, cols-left-3, height)
    else:
        # Leave room for the selected change even at 80 × 24.
        n = min(9, max(0, height-11))
        if n >= 4:
            history(s, app, 1, body, cols-2, n)
        else:
            n = 0
        detail(s, app, 1, body+n, cols-2, height-n)
    message, fg = app.status()
    s.put(2, rows-3-int(tall), message, fg, "bg", limit=cols-4)
    legend(s, app)
    return list(s.lines())
