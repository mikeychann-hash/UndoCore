"""Presentation for the native dashboard. Requires only Python and Tk."""
from __future__ import annotations

import os
import sys
import tkinter as tk
from importlib.resources import files
from tkinter import ttk

BG = "#0d1015"
PANEL = "#151920"
FIELD = "#0f1319"
BUTTON = "#222832"
EDGE = "#2c343f"
INK = "#eef2f8"
DIM = "#a3afc0"
MINT = "#64ebb0"
RED = "#ff857f"
GOLD = "#f5c372"
SELECT = "#293541"
COLORS = {"pass": MINT, "fail": RED, "error": GOLD, "timeout": GOLD,
          "flaky": GOLD, "untested": DIM}
FACE = "Segoe UI" if os.name == "nt" else ("Helvetica Neue" if sys.platform == "darwin" else "Inter")
MONO = "Consolas" if os.name == "nt" else ("Menlo" if sys.platform == "darwin" else "DejaVu Sans Mono")


def icons(root):
    """Use one small, pre-rendered sheet, including from an installed wheel or zipapp."""
    data = files(__package__).joinpath("desktop-icons.png").read_bytes()
    sheet = tk.PhotoImage(master=root, data=data, format="png")

    def cut(x, y, size):
        part = tk.PhotoImage(master=root, width=size, height=size)
        root.tk.call(str(part), "copy", str(sheet), "-from", x, y, x + size, y + size)
        return part

    names = ("folder agents play plus watch auto replay recover terminal pin shield storage "
             "left right project clock stop pause inactive").split()
    result = {name: cut(20*i, 0, 20) for i, name in enumerate(names)}
    for i, name in enumerate(("pass", "fail", "error", "untested")):
        result[name] = cut(i*20, 20, 20)
        result["node_" + name] = cut(38 + i*24, 40, 24)
    for name in ("timeout", "flaky"):
        result[name] = result["error"]
        result["node_" + name] = result["node_error"]
    result.update(logo=cut(0, 40, 34), ring=cut(134, 40, 36), large=cut(174, 40, 54))
    return result


def frame(parent, bg=PANEL, **kw):
    return tk.Frame(parent, bg=bg, bd=0, **kw)


def panel(parent):
    return frame(parent, highlightthickness=1, highlightbackground=EDGE)


def label(parent, text="", *, size=13, color=INK, bold=False, mono=False, **kw):
    return tk.Label(parent, text=text, bg=parent.cget("bg"), fg=color, anchor="w",
                    font=(MONO if mono else FACE, -size, "bold" if bold else "normal"),
                    padx=0, pady=0, bd=0, **kw)


def button(parent, text, command, *, primary=False, icon=None, quiet=False, small=False):
    bg = MINT if primary else parent.cget("bg") if quiet else BUTTON
    fg = "#09241a" if primary else INK
    return tk.Button(parent, text=text, command=command, relief="flat", bd=0, bg=bg, fg=fg,
                     image=icon or "", compound="left",
                     activebackground="#90f5c4" if primary else "#313b48", activeforeground=fg,
                     disabledforeground="#7f8b9c", highlightthickness=1, highlightcolor=MINT,
                     highlightbackground=bg if quiet or primary else "#36404c",
                     padx=7 if small else 10, pady=3 if small else 6, cursor="hand2",
                     font=(FACE, -12 if small else -13, "normal" if quiet else "bold"))


def entry(parent, variable, column):
    field = frame(parent, FIELD, highlightthickness=1, highlightbackground=EDGE)
    field.grid(row=1, column=column, sticky="ew", padx=(0, 14))
    edit = tk.Entry(field, textvariable=variable, bg=FIELD, fg=INK, insertbackground=MINT,
                    highlightthickness=0, disabledbackground=FIELD, disabledforeground=DIM,
                    width=8, bd=0, selectbackground="#255d49", relief="flat", font=(MONO, -13))
    edit.pack(fill="x", padx=10, pady=8)
    edit.bind("<FocusIn>", lambda _event: field.configure(highlightbackground=MINT))
    edit.bind("<FocusOut>", lambda _event: field.configure(highlightbackground=EDGE))
    return edit


def configure_style(root):
    style = ttk.Style(root)
    style.theme_use("clam")
    style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
    style.layout("Treeview.Item", [("Treeitem.image", {"side": "left", "sticky": ""}),
                                  ("Treeitem.text", {"sticky": "nswe"})])
    style.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=INK,
                    font=(FACE, -14), rowheight=40, borderwidth=0, relief="flat", indent=0,
                    lightcolor=PANEL, darkcolor=PANEL, padding=0)
    style.map("Treeview", background=[("selected", SELECT)], foreground=[("selected", "#ffffff")])
    for axis, direction in (("Vertical", "ns"), ("Horizontal", "we")):
        style.layout(axis + ".TScrollbar", [
            (axis + ".Scrollbar.trough", {"sticky": direction, "children": [
                (axis + ".Scrollbar.thumb", {"sticky": "nswe"})]})])
    style.configure("TScrollbar", background="#495766", troughcolor=FIELD, bordercolor=FIELD,
                    arrowcolor=DIM, darkcolor="#495766", lightcolor="#495766", arrowsize=10,
                    width=10, gripcount=0)
    style.map("TScrollbar", background=[("active", "#708298")])
    style.configure("TCombobox", fieldbackground=FIELD, foreground=INK, arrowcolor=DIM,
                    background=BUTTON, bordercolor=EDGE, darkcolor=EDGE, lightcolor=EDGE, padding=5)
    style.map("TCombobox", fieldbackground=[("readonly", FIELD)],
              foreground=[("readonly", INK)], selectbackground=[("readonly", FIELD)],
              selectforeground=[("readonly", INK)])
    root.option_add("*TCombobox*Listbox.background", PANEL)
    root.option_add("*TCombobox*Listbox.foreground", INK)
    root.option_add("*TCombobox*Listbox.selectBackground", SELECT)


def scrollable(parent, widget, horizontal=False):
    """Show a slim scrollbar only when the view overflows."""
    def attach(axis, orient, row, col, sticky):
        bar = ttk.Scrollbar(parent, orient=orient, command=getattr(widget, axis+"view"))
        bar.grid(row=row, column=col, sticky=sticky)

        def update(start, end):
            if float(start) <= 0 and float(end) >= 1:
                bar.grid_remove()
            else:
                bar.grid()
            bar.set(start, end)

        widget.configure(**{axis+"scrollcommand": update})

    parent.rowconfigure(0, weight=1)
    parent.columnconfigure(0, weight=1)
    widget.grid(row=0, column=0, sticky="nsew")
    attach("y", "vertical", 0, 1, "ns")
    if horizontal:
        attach("x", "horizontal", 1, 0, "ew")


def status_text(status):
    return {"pass": "Passed", "fail": "Failed"}.get(status, status.capitalize())


def badge(widget, status):
    bg = {"pass": "#16342b", "fail": "#3b2228", "untested": BUTTON}.get(status, "#382e21")
    widget.configure(text=status_text(status), fg=COLORS.get(status, GOLD), bg=bg, padx=9, pady=4)
