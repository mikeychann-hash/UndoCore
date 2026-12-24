"""Small terminal adapter for pipes, POSIX terminals and Windows Console."""
from __future__ import annotations

import os
import sys
import time
import unicodedata
from contextlib import contextmanager

ESC = "\x1b["
RESET = ESC + "0m"
COLORS = {
    "bg": "0d1118", "panel": "121923", "raised": "192332", "selection": "263947",
    "edge": "415267", "text": "e4ebf4", "muted": "9aadc4", "mint": "64edb1",
    "red": "ff8b87", "gold": "ffd078", "blue": "8fcaff", "ink": "071f1a",
    "add": "103229", "del": "392128", "hot_add": "226449", "hot_del": "8e3844",
}
STATUS = {"pass": "mint", "fail": "red", "untested": "muted"}


def _rgb(code):
    return ";".join(str(c) for c in bytes.fromhex(code))


def paint(fg="text", bg=None, bold=False):
    parts = ["0", "1" if bold else "22", "38;2", _rgb(COLORS[fg])]
    if bg:
        parts += ["48;2", _rgb(COLORS[bg])]
    return ESC + ";".join(parts) + "m"


def clean(value):
    """Keep terminal escapes, direction overrides and line breaks out of display cells."""
    text = str(value).expandtabs(4)
    if text.isascii() and text.isprintable():
        return text
    return "".join(" " if unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Zl", "Zp")
                   else ch for ch in unicodedata.normalize("NFC", text))


def cells(ch):
    return 0 if unicodedata.combining(ch) else 2 if unicodedata.east_asian_width(ch) in "WF" else 1


def width(text):
    return len(text) if text.isascii() else sum(cells(c) for c in text)


def clip(text, size, mark="…"):
    if size <= 0:
        return ""
    if width(text) <= size:
        return text
    used = 0
    for i, char in enumerate(text):
        used += cells(char)
        if used > size - width(mark):
            return text[:i] + mark
    return text


def color_enabled():
    return (sys.stdout.isatty() and not os.environ.get("NO_COLOR")
            and os.environ.get("TERM") != "dumb")


def _windows_vt():
    """Enable ANSI output and return a function that restores the old mode."""
    import ctypes
    import msvcrt
    from ctypes import wintypes

    console = ctypes.WinDLL("kernel32", use_last_error=True)
    output = wintypes.HANDLE(msvcrt.get_osfhandle(sys.stdout.fileno()))
    mode = wintypes.DWORD()
    if not console.GetConsoleMode(output, ctypes.byref(mode)):
        return None
    if not console.SetConsoleMode(output, mode.value | 0x0005):
        return None
    return lambda: console.SetConsoleMode(output, mode.value)


@contextmanager
def colors():
    """An opt-out color layer for line-oriented commands. Never used for JSON."""
    enabled = color_enabled()
    restore = _windows_vt() if enabled and os.name == "nt" else None
    try:
        yield enabled and (os.name != "nt" or restore is not None)
    finally:
        if restore:
            try:
                sys.stdout.flush()
            finally:
                restore()


_KEYS = {"A": "up", "B": "down", "C": "right", "D": "left", "H": "home", "F": "end",
         "5~": "pgup", "6~": "pgdn", "1~": "home", "4~": "end"}
_WIN_KEYS = {"H": "up", "P": "down", "M": "right", "K": "left", "G": "home", "O": "end",
             "I": "pgup", "Q": "pgdn"}


def _posix_key(timeout):
    import select
    fd = sys.stdin.fileno()

    def read(delay):
        if not select.select([fd], [], [], delay)[0]:
            return ""
        raw = os.read(fd, 1)
        if not raw:
            raise EOFError
        return raw.decode("ascii", "replace")

    ch = read(timeout)
    if ch != "\x1b":
        return ch
    prefix = read(.035)
    if not prefix:
        return "esc"
    if prefix not in ("[", "O"):
        return ""
    seq = ""
    while len(seq) < 24:
        c = read(.035)
        if not c:
            return ""
        seq += c
        if "@" <= c <= "~":
            break
    if seq == "200~":
        # Treat a bracketed paste as text, never as a burst of action keys.
        end = ""
        while not end.endswith(ESC + "201~"):
            c = read(.3)
            if not c:
                break
            end = end[-5:] + c
        return ""
    return _KEYS.get(seq, "")


def _windows_key(timeout):
    import msvcrt
    until = time.monotonic() + timeout
    while not msvcrt.kbhit():
        if time.monotonic() >= until:
            return ""
        time.sleep(.012)
    ch = msvcrt.getwch()
    if ch in ("\x00", "\xe0"):
        return _WIN_KEYS.get(msvcrt.getwch(), "")
    return "esc" if ch == "\x1b" else ch


@contextmanager
def screen():
    """Restore the original screen, mode and cursor even on a callback error."""
    if os.name == "nt":
        restore = _windows_vt()
        if not restore:
            yield None
            return
        read = _windows_key
    else:
        import termios
        import tty
        fd = sys.stdin.fileno()
        previous = termios.tcgetattr(fd)
        tty.setcbreak(fd)
        read = _posix_key

        def restore():
            termios.tcsetattr(fd, termios.TCSADRAIN, previous)

    paste = os.name != "nt"
    try:
        sys.stdout.write(ESC + "?1049h" + ESC + "?25l" + (ESC + "?2004h" if paste else "") + ESC + "2J")
        sys.stdout.flush()
        yield read
    finally:
        try:
            sys.stdout.write(RESET + (ESC + "?2004l" if paste else "") + ESC + "?25h" + ESC + "?1049l")
            sys.stdout.flush()
        finally:
            restore()
