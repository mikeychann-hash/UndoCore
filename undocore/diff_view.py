"""Shared formatting for terminal and desktop diffs."""
import re

_FILE = re.compile(r"^(MODIFIED|ADDED|DELETED)   (.+)$")
_HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def _single_edit(lines, index):
    """Emphasize one changed token only for an unambiguous one-line replacement."""
    start = index if lines[index][0] == "-" else index - 1
    if start < 0 or start + 1 >= len(lines):
        return None
    a, b = lines[start:start+2]
    if (not a.startswith("-") or not b.startswith("+") or max(len(a), len(b)) > 500
            or (start and lines[start-1].startswith("-"))
            or (start+2 < len(lines) and lines[start+2].startswith("+"))):
        return None
    left, right = (list(re.finditer(r"\S+", line[1:])) for line in (a, b))
    if len(left) == len(right):
        edits = [(x, y) for x, y in zip(left, right) if x.group() != y.group()]
        if len(edits) == 1:
            return edits[0][index-start].span()
    return None


def diff_rows(text):
    """Yield styled spans. Number each side independently, resetting at every hunk."""
    old = new = None
    filename = ""
    first_hunk = False
    lines = text.split("\n")
    for index, line in enumerate(lines):
        if index >= 1300:
            yield "… Use undocore diff for more.", "muted"
            return
        header = _FILE.match(line)
        hunk = _HUNK.match(line)
        if header:
            mode, filename = header.groups()
            old = new = None
            first_hunk = True
            yield f"  {filename}    ", "file"
            yield mode.lower() + "\n", "kind"
        elif filename and old is None and line in ("--- a/" + filename, "+++ b/" + filename):
            continue
        elif hunk:
            old, new = map(int, hunk.groups())
            if not first_hunk:
                yield "  " + line + "\n", "muted"
            first_hunk = False
        elif old is not None and line.startswith(("+", "-", " ")):
            marker = line[0]
            left = "" if marker == "+" else str(old)
            right = "" if marker == "-" else str(new)
            yield f"{left:>4} {right:>4}  ", "gutter"
            style = {"+": "added", "-": "removed"}.get(marker, "context")
            focus = _single_edit(lines, index) if marker != " " else None
            body = line[1:]
            if focus:
                begin, end = focus
                yield f" {marker} {body[:begin]}", style
                yield body[begin:end], style + "_focus"
                yield body[end:] + "\n", style
            else:
                yield f" {marker} {body}\n", style
            old += marker != "+"
            new += marker != "-"
        elif index < len(lines)-1 or line:
            yield "  " + line + "\n", "muted" if filename else "context"
