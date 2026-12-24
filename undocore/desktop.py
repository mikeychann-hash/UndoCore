"""Native UndoCore desktop. Import this module only when the GUI is requested."""
from __future__ import annotations

import os
import queue
import sqlite3
import subprocess
import sys
import threading
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from functools import partial
from tkinter import filedialog, messagebox, ttk

from . import __version__, integrations, live
from .demo import demo
from .storage import Problem
from .diff_view import diff_rows
from .desktop_style import (
    BG, BUTTON, DIM, EDGE, FACE, FIELD, INK, MINT, MONO, PANEL, RED, COLORS, GOLD,
    badge, button, configure_style, entry, frame, icons, label, panel,
    scrollable, status_text,
)


def folder_open(path):
    if os.name == "nt":
        os.startfile(str(path))
    else:
        subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", str(path)],
                       check=True, timeout=15)


class Dashboard:
    """Only the Tk thread changes widgets. Workers own and close their own stores."""

    def __init__(self, root, project_path=None, *, example=False):
        self.root = root
        self.busy = False
        self.watching = self.auto_test = False
        self.last_recovery = None
        self.state = self.workspace = self.selected = self.run = None
        self.page = self.details_seq = self.poll_seq = 0
        self.closing = self.polling = self.cancellable = self.switching = False
        self.dialog = None
        self.detail_text = ("", "")
        self.output_mode = False
        self.stop_watch = threading.Event()
        self.cancel = threading.Event()
        self.mail = queue.Queue()
        self.workers = ThreadPoolExecutor(max_workers=4, thread_name_prefix="undocore")
        self.command = tk.StringVar(root)
        self.overlay = tk.StringVar(root)
        self.notice = tk.StringVar(root, "Open a project or try the demo in a separate folder.")
        root.title("UndoCore  ·  Desktop")
        root.configure(bg=BG)
        root.minsize(870, 590)
        root.geometry(f"{min(1180, max(880, root.winfo_screenwidth()-80))}x"
                      f"{min(810, max(610, root.winfo_screenheight()-105))}")
        root.protocol("WM_DELETE_WINDOW", self.close)
        configure_style(root)
        self.fit_job = None
        self.compact = self.narrow = False
        self._widgets()
        root.bind("<Configure>", self._layout, add=True)
        self._sync()
        self.drain_job = root.after(50, self._drain)
        self.tick_job = root.after(1000, self._tick)
        if example:
            self.open_demo()
        elif project_path is not None:
            self.load(project_path)

    def _widgets(self):
        ico = self.icons = icons(self.root)
        self.root.iconphoto(True, ico["logo"])
        self.outer = outer = frame(self.root, BG)
        outer.pack(fill="both", expand=True, padx=20, pady=14)
        top = frame(outer, BG)
        top.pack(fill="x")
        label(top, image=ico["logo"]).pack(side="left", padx=(0, 7))
        label(top, "Undo", bold=True, size=22).pack(side="left")
        label(top, "Core", bold=True, size=22, color=MINT).pack(side="left")
        frame(top, "#3a4351", width=1, height=23).pack(side="left", padx=18)
        label(top, image=ico["folder"]).pack(side="left")
        self.project_title = label(top, "Desktop", size=15, color="#ced6e2")
        self.open_button = button(top, "Open folder", self.pick, icon=ico["folder"])
        self.open_button.pack(side="right")
        self.demo_button = button(top, "Try demo", self.open_demo, icon=ico["play"], quiet=True)
        self.demo_button.pack(side="right", padx=(4, 14))
        self.agents_button = button(top, "Agents", self.agents, icon=ico["agents"], quiet=True)
        self.agents_button.pack(side="right")
        self.project_title.pack(side="left", fill="x", expand=True, padx=(9, 12))
        self.rule = rule = frame(outer, BG, height=1)
        rule.pack(fill="x", pady=(7, 6))
        self.footer = footer = frame(outer, BG)
        footer.pack(side="bottom", fill="x", pady=(10, 0))
        self.reveal = button(footer, "Open recovery", self.reveal_recovery, small=True, quiet=True)
        self.reveal.pack(side="right")
        label(footer, image=ico["storage"]).pack(side="left", padx=(0, 8))
        self.status_label = label(footer, textvariable=self.notice, color=DIM, size=12, justify="left")
        self.status_label.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self.status_label.bind("<Configure>", lambda e: self.status_label.configure(wraplength=max(280, e.width-8)))

        self.welcome = panel(outer)
        self.welcome.pack(fill="both", expand=True)
        welcome = frame(self.welcome)
        welcome.place(relx=.5, rely=.48, anchor="center")
        label(welcome, image=ico["large"]).pack(pady=(0, 17))
        label(welcome, "Find the edit that broke your test.", bold=True, size=27).pack()
        label(welcome, "Run the same test on earlier edits. Recover a passing copy\n"
              "in a new folder. Your working files stay in place.", justify="center",
              color=DIM, size=15).pack(pady=(12, 22))
        choices = frame(welcome)
        choices.pack()
        self.pick_main = button(choices, "Choose project", self.pick, icon=ico["project"], primary=True)
        self.pick_main.pack(side="left")
        self.demo_main = button(choices, "Explore demo", self.open_demo, icon=ico["play"])
        self.demo_main.pack(side="left", padx=(12, 0))
        label(welcome, "UndoCore  " + __version__, mono=True, color=DIM, size=12).pack(pady=(32, 0))

        self.body = body = frame(outer, BG)
        self.graph = graph = panel(body)
        graph.pack(fill="x", pady=(0, 14))
        self.hdr = hdr = frame(graph)
        hdr.pack(fill="x", padx=16, pady=12)
        self.watch_button = button(hdr, "Watch edits", self.toggle_watch, icon=ico["watch"])
        self.watch_button.pack(side="right")
        self.auto_button = button(hdr, "Watch + test", lambda: self.toggle_watch(True), icon=ico["auto"])
        self.auto_button.pack(side="right", padx=8)
        self.snapshot_button = button(hdr, "Save now", self.save, icon=ico["plus"])
        self.snapshot_button.pack(side="right")
        self.indicator = label(hdr, "Manual", color=DIM, size=12, image=ico["pause"], compound="left")
        self.indicator.pack(side="right", padx=14)
        self.latest_icon = label(hdr)
        self.latest_icon.pack(side="left", padx=(0, 10))
        self.headline = label(hdr, "Loading history", bold=True, size=21)
        self.headline.pack(side="left")
        self.latest_badge = label(hdr, size=12, bold=True)
        self.latest_badge.pack(side="left", padx=12)
        frame(graph, EDGE, height=1).pack(fill="x")

        self.toolbar = toolbar = frame(graph)
        toolbar.pack(fill="x", padx=16, pady=(11, 0))
        self.run_box = ttk.Combobox(toolbar, state="readonly", width=12, font=(FACE, -13))
        self.run_box.pack(side="left")
        self.run_box.bind("<<ComboboxSelected>>", self.choose_run)
        self.stats = label(toolbar, color=DIM, size=12)
        self.stats.pack(side="right")
        self.fail_count = label(toolbar, color=RED, size=13)
        self.fail_count.pack(side="right", padx=(12, 20))
        self.pass_count = label(toolbar, color=MINT, size=13)
        self.pass_count.pack(side="right")
        self.run_info = label(toolbar, color=DIM, mono=True, size=12)
        self.run_info.pack(side="left", fill="x", expand=True, padx=14)
        self.chart = tk.Canvas(graph, height=84, bg=PANEL, highlightthickness=0, cursor="hand2")
        self.chart.pack(fill="x", padx=14, pady=(3, 5))
        self.chart.bind("<Configure>", self.plot)
        self.chart.bind("<Button-1>", self.chart_click)
        frame(graph, EDGE, height=1).pack(fill="x")
        self.controls = controls = frame(graph)
        controls.pack(fill="x", padx=16, pady=(10, 14))
        controls.columnconfigure(0, weight=3)
        controls.columnconfigure(1, weight=2)
        for col, title, key in ((0, "Test command (runs as you)", "terminal"), (1, "Pin file or folder (optional)", "pin")):
            label(controls, " " + title, image=ico[key], compound="left", size=12, color=DIM).grid(
                row=0, column=col, sticky="w", pady=(0, 3))
        self.test_entry = entry(controls, self.command, 0)
        self.pin_entry = entry(controls, self.overlay, 1)
        self.check_button = button(controls, "Check now", lambda: self.test(False), icon=ico["play"])
        self.check_button.grid(row=1, column=2)
        self.replay_button = button(controls, "Replay shown", lambda: self.test(True), icon=ico["replay"])
        self.replay_button.grid(row=1, column=3, padx=(8, 0))
        self.cancel_button = button(controls, "Stop", self.cancel_checks, icon=ico["stop"])
        self.cancel_button.grid(row=1, column=4, padx=(8, 0))
        self.cancel_button.grid_remove()
        area = frame(body, BG)
        area.pack(fill="both", expand=True)
        area.rowconfigure(0, weight=1)
        area.columnconfigure(0, weight=37, uniform="section")
        area.columnconfigure(1, weight=63, uniform="section")
        left = panel(area)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        right = panel(area)
        right.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        row = frame(left)
        row.pack(fill="x", padx=14, pady=11)
        label(row, "History", bold=True, size=17).pack(side="left")
        self.point_count = label(row, size=14, color=DIM)
        self.point_count.pack(side="left", padx=9)
        self.older = button(row, "Older", lambda: self.navigate(1), small=True, quiet=True)
        self.older.pack(side="right")
        self.newer = button(row, "Newer", lambda: self.navigate(-1), small=True, quiet=True)
        self.newer.pack(side="right", padx=4)
        frame(left, EDGE, height=1).pack(fill="x")
        table = frame(left)
        table.pack(fill="both", expand=True, padx=8, pady=6)
        tree = self.tree = ttk.Treeview(table, columns=("number", "label", "result"),
                                       show="tree", selectmode="browse", height=5)
        for key, width in (("#0", 30), ("number", 44), ("label", 120), ("result", 76)):
            tree.column(key, width=width, minwidth=30, anchor="w", stretch=key=="label")
        scrollable(table, tree)
        tree.bind("<<TreeviewSelect>>", self.select)
        tree.bind("<Configure>", self._queue_fit)
        row = frame(right)
        row.pack(fill="x", padx=16, pady=(12, 0))
        self.recover_button = button(row, "Recover copy", self.restore, primary=True, icon=ico["recover"])
        self.recover_button.pack(side="right", padx=(8, 0))
        self.selected_id = label(row, bold=True, size=16, color=DIM)
        self.selected_id.pack(side="left", padx=(0, 10))
        self.description = label(row, bold=True, size=17)
        self.description.pack(fill="x", expand=True, side="left")
        meta = frame(right)
        meta.pack(fill="x", padx=16, pady=(4, 5))
        self.detail_badge = label(meta, size=12, bold=True)
        self.detail_badge.pack(side="left")
        self.time_label = label(meta, size=12, color=DIM)
        self.time_label.pack(side="left", padx=10)
        tabs = frame(right)
        tabs.pack(fill="x", padx=16)
        self.diff_button = button(tabs, "Changes", lambda: self.display(False), quiet=True)
        self.diff_button.pack(side="left")
        self.removed_count = label(tabs, mono=True, color=RED, size=13)
        self.removed_count.pack(side="left", padx=(2, 0))
        self.added_count = label(tabs, mono=True, color=MINT, size=13)
        self.added_count.pack(side="left", padx=(9, 0))
        self.log_button = button(tabs, "Test output", lambda: self.display(True), quiet=True)
        self.log_button.pack(side="left", padx=(12, 0))
        label(tabs, " Recover to a new folder", image=ico["shield"], compound="left",
              color=DIM, size=12).pack(side="right")
        self.diff_line = frame(self.diff_button, MINT, height=2)
        self.log_line = frame(self.log_button, MINT, height=2)
        frame(right, EDGE, height=1).pack(fill="x")
        output = frame(right, FIELD)
        output.pack(fill="both", expand=True)
        self.text = tk.Text(output, font=(MONO, -13), height=4, width=20, fg=INK, bg=FIELD,
                            relief="flat", padx=0, pady=0, bd=0, highlightthickness=0, wrap="none",
                            spacing1=4, spacing3=4, insertbackground=MINT, selectbackground="#255d49",
                            state="disabled")
        self.text.tag_configure("added", foreground="#94f3c4", background="#113127")
        self.text.tag_configure("removed", foreground="#ffaba6", background="#392128")
        self.text.tag_configure("added_focus", foreground="#d0ffe5", background="#1c6b4d",
                                font=(MONO, -13, "bold"))
        self.text.tag_configure("removed_focus", foreground="#fff1ee", background="#923f48",
                                font=(MONO, -13, "bold"))
        self.text.tag_configure("muted", foreground=DIM, spacing1=7)
        self.text.tag_configure("gutter", foreground="#91a0b3", background="#141a22")
        self.text.tag_configure("file", font=(MONO, -13, "bold"), background="#1c222c",
                                foreground=INK, spacing1=9, spacing3=9)
        self.text.tag_configure("kind", font=(FACE, -12), foreground=DIM, background="#1c222c",
                                spacing1=9, spacing3=9)
        self.text.tag_configure("context", foreground="#d6deeb")
        self.text.tag_configure("log", lmargin1=14, lmargin2=14, spacing1=4, spacing3=1)
        scrollable(output, self.text, horizontal=True)

    def _layout(self, event):
        if event.widget is not self.root or self.closing:
            return
        compact = self.root.winfo_height() < 710
        narrow = self.root.winfo_width() < 1020
        if self.narrow != narrow:
            self.narrow = narrow
            self.tree.configure(displaycolumns=("number", "label") if narrow else "#all")
            self._queue_fit()
        if self.compact == compact:
            return
        self.compact = compact
        self.outer.pack_configure(pady=6 if compact else 14)
        self.rule.pack_configure(pady=3 if compact else (7, 6))
        self.footer.pack_configure(pady=(4 if compact else 10, 0))
        self.graph.pack_configure(pady=(0, 7 if compact else 14))
        self.hdr.pack_configure(pady=5 if compact else 12)
        self.toolbar.pack_configure(pady=(4 if compact else 11, 0))
        self.chart.configure(height=48 if compact else 84)
        self.controls.pack_configure(pady=5 if compact else (10, 14))
        ttk.Style(self.root).configure("Treeview", rowheight=30 if compact else 40)
        self.text.configure(spacing1=2 if compact else 4, spacing3=2 if compact else 4)

    def _queue_fit(self, _event=None):
        # Treeview applies the new column widths after its Configure callback.
        if not self.closing and self.fit_job is None:
            self.fit_job = self.root.after_idle(self._fit_labels)

    def _fit_labels(self):
        self.fit_job = None
        if not self.state or self.tree.winfo_width() < 10:
            return
        width = self.tree.column("label", "width")
        if not width:
            return
        limit = int(width) - 9
        def measure(text):
            return int(self.tree.tk.call("font", "measure", (FACE, -14), text))
        for point in self.state.points:
            name = point.label[:150].replace("\n", " ").replace("\r", " ")
            if measure(name) > limit:
                start, end = 0, len(name)
                while start < end:
                    mid = (start + end + 1) // 2
                    if measure(name[:mid] + "…") <= limit:
                        start = mid
                    else:
                        end = mid - 1
                name = name[:start].rstrip() + "…"
            self.tree.set(str(point.id), "label", name)

    def _sync(self):
        blocked = self.closing or self.busy or self.switching
        active = bool(self.state and self.workspace)
        can_choose = not blocked and not self.watching and self.dialog is None
        def enable(widget, ok):
            widget.configure(state="normal" if ok else "disabled")
        for widget in self.open_button, self.demo_button, self.pick_main, self.demo_main:
            enable(widget, can_choose)
        enable(self.agents_button, active and can_choose)
        enable(self.auto_button, active and not self.watching and not blocked)
        for widget in self.snapshot_button, self.check_button, self.replay_button, self.test_entry, self.pin_entry:
            enable(widget, active and not self.auto_test and not blocked)
        enable(self.watch_button, (self.watching and not self.stop_watch.is_set() and not self.closing)
               or (active and not self.watching and not blocked))
        mode = "Testing" if self.auto_test else "Watching" if self.watching else "Manual"
        self.indicator.configure(text=" " + mode, fg=MINT if self.watching else DIM,
                                 image=self.icons["auto" if self.watching else "pause"])
        self.watch_button.configure(text="Stop watching" if self.watching else "Watch edits",
                                    image=self.icons["stop" if self.watching else "watch"])
        enable(self.older, active and not blocked and (self.page+1)*live.WINDOW < self.state.total)
        enable(self.newer, active and not blocked and self.page > 0)
        enable(self.reveal, bool(self.last_recovery) and not blocked)
        self.run_box.configure(state="readonly" if active and not blocked else "disabled")
        self.reveal.configure(fg=MINT if self.last_recovery else DIM)
        target = self.state.target(self.selected) if active and self.selected else None
        self.recover_button.configure(text=f"Recover #{target}" if target else "No prior pass")
        ready = bool(target) and not blocked
        self.recover_button.configure(bg=MINT if ready else BUTTON, highlightbackground=MINT if ready else BUTTON,
                                      image=self.icons["recover" if ready else "inactive"])
        enable(self.recover_button, ready)
        if self.cancellable and not self.closing:
            self.cancel_button.grid()
        else:
            self.cancel_button.grid_remove()

    def _submit(self, work, callback):
        def run():
            try:
                result = work()
            except Exception as exc:
                self.mail.put((callback, None, exc))
            else:
                self.mail.put((callback, result, None))
        self.workers.submit(run)

    def _drain(self):
        self.drain_job = None
        for _ in range(60):
            try:
                callback, data, err = self.mail.get_nowait()
            except queue.Empty:
                break
            try:
                callback(data, err)
            except Exception as exc:
                self.root.report_callback_exception(type(exc), exc, exc.__traceback__)
        if self.closing and not self.busy and not self.watching:
            self._destroy()
            return
        self.drain_job = self.root.after(60, self._drain)

    def _note(self, text, error=False):
        self.status_label.configure(fg=RED if error else DIM)
        # Prevent lengthy tool errors from displacing the history and controls.
        message = " ".join(str(text).splitlines())
        self.notice.set(message if len(message) <= 210 else message[:114] + " … " + message[-92:])

    def _action(self, caption, work, finished, *, cancellable=False):
        if self.busy or self.closing or self.switching:
            return
        self.busy, self.cancellable = True, cancellable
        if cancellable:
            self.cancel.clear()
        self._note(caption)
        self._sync()

        def done(value, err):
            self.busy = self.cancellable = False
            if not self.closing:
                if err:
                    self._note(err, True)
                else:
                    finished(value)
                self.refresh()
            self._sync()
        self._submit(work, done)

    def _tick(self):
        self.tick_job = None
        if not self.closing:
            if self.workspace and not self.polling:
                self.refresh()
            self.tick_job = self.root.after(1000, self._tick)

    def refresh(self):
        if self.closing or not self.workspace:
            return
        self.poll_seq += 1
        token = self.poll_seq
        self.polling = True
        def done(value, err):
            if token != self.poll_seq or self.closing:
                return
            self.polling = False
            switching = self.switching
            self.switching = False
            if err:
                if not isinstance(err, sqlite3.OperationalError) or "locked" not in str(err):
                    self._note(f"History unavailable. {err}", True)
                    self.state = None
                    self.run = None
                    self.run_box.set("Latest run")
                    self._sync()
                elif switching:
                    # A transient lock cannot enable an action for a stale selection.
                    self.switching = True
            elif value != self.state:
                self._render(value)
            elif switching:
                self._sync()
        self._submit(partial(live.timeline, self.workspace, self.run, self.page), done)

    def _render(self, state):
        old = self.state
        previous_id = self.selected
        self.state = state
        self.page = state.page
        ids = {p.id for p in state.points}
        if not old or old.run != state.run or self.selected not in ids:
            self.selected = state.initial()
        elif old.points and state.points and self.selected == old.points[0].id:
            self.selected = state.points[0].id
        self.run_box.configure(values=("Latest run", *(f"Run {n}" for n in state.runs)))
        self.run_box.set(f"Run {self.run}" if self.run else "Latest run")
        self.run_info.configure(text=(f"Run #{state.run}   ·   {state.command}" if state.run else
                                      "Enter a test command below to get started"))
        passed = sum(p.status == "pass" for p in state.points)
        failed = sum(p.status == "fail" for p in state.points)
        self.pass_count.configure(text=f"{passed} passed" if state.run else "")
        self.fail_count.configure(text=f"{failed} failed" if state.run else "")
        count = f"{state.tested}/{state.planned} checked" if state.run else "No test run"
        if state.total > live.WINDOW:
            count = f"Page {state.page + 1}    ·    " + count
        self.stats.configure(text=count)
        if state.points:
            newest = state.points[0]
            self.headline.configure(text=f"Latest #{newest.id}")
            badge(self.latest_badge, newest.status)
            self.latest_icon.configure(image=self.icons.get("node_" + newest.status, self.icons["node_error"]))
        else:
            self.headline.configure(text="No checkpoints")
            self.latest_badge.configure(text="", bg=PANEL)
            self.latest_icon.configure(image="")
        self.point_count.configure(text=str(state.total))
        # Long-lived histories can have six or more digits.
        digits = len(str(state.points[0].id)) if state.points else 1
        self.tree.column("number", width=max(44, 13 + 10 * digits))
        prev = self.tree.yview()
        self.tree.delete(*self.tree.get_children())
        for p in state.points:
            self.tree.insert("", "end", iid=str(p.id), image=self.icons.get(p.status, self.icons["error"]),
                             values=(f"#{p.id}", p.label[:150], status_text(p.status)))
        self._queue_fit()
        if self.selected:
            self.tree.selection_set(str(self.selected))
            self.tree.focus(str(self.selected))
            if old and old.page == state.page and prev and self.selected == previous_id:
                self.tree.yview_moveto(prev[0])
            else:
                self.tree.see(str(self.selected))
            # Avoid resetting diff/log scroll when an unrelated save arrives.
            if (old is None or old.run != state.run or previous_id != self.selected
                    or next((p for p in old.points if p.id == self.selected), None)
                    != next((p for p in state.points if p.id == self.selected), None)):
                self._load_detail()
        self.plot()
        self._sync()

    def choose_run(self, _event=None):
        choice = self.run_box.get()
        self.run = None if choice == "Latest run" else int(choice.split()[-1])
        self.page = 0
        self._switch()

    def _switch(self):
        self.switching = True
        self._sync()
        self.refresh()

    def navigate(self, delta):
        self.page = max(0, self.page + delta)
        self._switch()

    def _chart_scale(self):
        count = len(self.state.points)
        width = self.chart.winfo_width()
        inset = 56 if count < 12 and not self.compact else 29
        step = max(1, width - inset*2) / max(1, count-1)
        return (inset if count > 1 else width/2), step

    def plot(self, _event=None):
        c = self.chart
        c.delete("all")
        if not self.state or not self.state.points:
            return
        items = self.state.points[::-1]
        start, step = self._chart_scale()
        y = 18 if self.compact else 22
        recovery = self.state.target(self.selected) if self.selected else None
        dense = step < 39
        for i, point in enumerate(items):
            if i:
                x = start + i*step
                a, b = items[i-1].status, point.status
                c.create_line(x-step, y, x, y, width=2,
                              fill=COLORS.get(b, GOLD) if a == b else "#566273")
        for i, point in enumerate(items):
            x = start + i*step
            color = COLORS.get(point.status, GOLD)
            chosen = self.selected == point.id
            if dense:
                r = min(5, step/3)
                c.create_oval(x-r, y-r, x+r, y+r, outline=PANEL, fill=color)
                if chosen:
                    c.create_oval(x-r-3, y-r-3, x+r+3, y+r+3, outline=INK, width=2)
            else:
                c.create_image(x, y, image=self.icons.get("node_" + point.status, self.icons["node_error"]))
                if chosen:
                    c.create_image(x, y, image=self.icons["ring"])
            text = f"#{point.id}"
            enough_room = step >= 18 + 8*len(str(items[-1].id))
            edge = i in (0, len(items)-1) and abs(point.id - (self.selected or 0)) * step > 70
            if chosen or enough_room or edge:
                c.create_text(x, 41 if self.compact else 50, text=text, fill=INK if chosen else DIM,
                              font=(MONO, -12, "bold" if chosen else "normal"))
            if self.compact or step < 108:
                continue
            caption = ""
            if point.id == recovery:
                caption = "Last pass" if recovery == self.state.passes[0] else "Recover here"
            elif (i and point.status == "fail" and items[i-1].status == "pass"
                  and point.id == items[i-1].id + 1):
                caption = "First failure"
            if caption:
                c.create_text(x, 70, text=caption, fill=color, font=(FACE, -12, "bold"))

    def chart_click(self, event):
        if self.state and self.state.points:
            items = self.state.points[::-1]
            start, step = self._chart_scale()
            i = min(len(items)-1, max(0, round((event.x-start) / step)))
            selected = str(items[i].id)
            self.tree.selection_set(selected)
            self.tree.focus(selected)
            self.tree.see(selected)

    def select(self, _event=None):
        choice = self.tree.selection()
        if self.state and choice and int(choice[0]) != self.selected:
            self.selected = int(choice[0])
            self._load_detail()
            self.plot()
            self._sync()

    def _load_detail(self):
        point = next((p for p in self.state.points if p.id == self.selected), None)
        if not point:
            return
        self.details_seq += 1
        token = self.details_seq
        self.selected_id.configure(text=f"#{point.id}")
        self.description.configure(text=" ".join(point.label.splitlines()))
        clock = datetime.fromisoformat(point.captured).astimezone().strftime("%b %d, %H:%M:%S")
        noun = "file" if self.state.pinned == 1 else "files"
        badge(self.detail_badge, point.status)
        self.time_label.configure(text=f"{clock}    ·    {self.state.pinned} pinned {noun}")
        self.detail_text = ("Loading changes…", "Loading output…")
        self.display(self.output_mode)
        def done(value, err):
            if token == self.details_seq and not self.closing:
                self.detail_text = value if not err else (str(err), str(err))
                self.display(self.output_mode)
        self._submit(partial(live.detail, self.workspace, self.state.run, point.id), done)

    def display(self, logs):
        self.output_mode = logs
        self.diff_button.configure(fg=DIM if logs else MINT)
        self.log_button.configure(fg=MINT if logs else DIM)
        active, idle = (self.log_line, self.diff_line) if logs else (self.diff_line, self.log_line)
        idle.place_forget()
        active.place(relx=0, rely=1, anchor="sw", relwidth=1)
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        text = self.detail_text[int(logs)]
        counts = {"added": 0, "removed": 0}
        if logs:
            self.text.insert("end", text, "log")
        else:
            for span, style in diff_rows(text):
                self.text.insert("end", span, style)
                if style in counts and span.endswith("\n"):
                    counts[style] += 1
        self.removed_count.configure(text=f"−{counts['removed']}" if counts["removed"] else "")
        self.added_count.configure(text=f"+{counts['added']}" if counts["added"] else "")
        self.text.configure(state="disabled")
        self.text.xview_moveto(0)
        self.text.yview_moveto(0)

    def pick(self):
        path = filedialog.askdirectory(parent=self.root, title="Choose a project you trust")
        if path:
            self.load(path)

    def load(self, path):
        self._action("Reading project…", partial(live.inspect_project, path), self._prepare)

    def open_demo(self):
        def make():
            game, _, _ = demo()
            return live.inspect_project(game)
        self._action("Testing seven versions of the game…", make, lambda ws: self._open(ws, example=True))

    def _open(self, workspace, example=False):
        self.workspace = workspace
        self.details_seq += 1
        self.selected = self.state = self.run = self.last_recovery = None
        self.page = 0
        self.command.set("@python test_gate.py" if example else "")
        self.overlay.set("test_gate.py" if example else "")
        self.project_title.configure(text=workspace.root.name)
        self.root.title(f"{workspace.root.name}  ·  UndoCore")
        self.welcome.pack_forget()
        self.body.pack(fill="both", expand=True)
        self.tree.delete(*self.tree.get_children())
        self.selected_id.configure(text="")
        self.latest_badge.configure(text="", bg=PANEL)
        self.detail_badge.configure(text="", bg=PANEL)
        self.latest_icon.configure(image="")
        self.pass_count.configure(text="")
        self.fail_count.configure(text="")
        self.description.configure(text="")
        self.time_label.configure(text="")
        self.stats.configure(text="")
        self.run_info.configure(text="")
        self.run_box.set("Latest run")
        self.headline.configure(text="Loading history", fg=INK)
        self.chart.delete("all")
        self.detail_text = ("", "")
        self.display(False)
        self._note("Demo   ·   Compare #4 and #5 to see why the gate stays locked." if example else str(workspace.root))
        self._sync()

    def _prepare(self, value):
        if isinstance(value, live.Workspace):
            self._open(value)
            return
        top = self._dialog("Files in your first checkpoint", "710x555")
        label(top, "Review files before recording", size=20, bold=True).pack(anchor="w", pady=(0, 8))
        label(top, str(value.workspace.root), mono=True, color=DIM, wraplength=630).pack(anchor="w")
        label(top, f"{len(value.paths)} files   ·   {value.size/1048576:.2f} MiB   ·   {value.workspace.mode} mode",
              color=MINT, bold=True).pack(anchor="w", pady=9)
        label(top, "To skip private files, add them to .undocoreignore and reopen this folder.\n"
              "Plain mode skips Git rules. Without encryption, anyone who can read the database can see your files.",
              justify="left", wraplength=660, color=DIM).pack(anchor="w")
        required = os.environ.get("UNDOCORE_PROTECT") == "1"
        encrypt = tk.BooleanVar(top, value=required)
        tk.Checkbutton(top, text="Encrypt this history with my UndoCore key (see CLI.md for setup)",
                       variable=encrypt, bg=PANEL, fg=INK, selectcolor=FIELD, activebackground=PANEL,
                       activeforeground=MINT, disabledforeground=MINT, font=(FACE, -13),
                       state="disabled" if required else "normal").pack(anchor="w", pady=(9, 0))
        box = frame(top, FIELD)
        box.pack(fill="both", expand=True, pady=13)
        sb = ttk.Scrollbar(box)
        sb.pack(side="right", fill="y")
        names = tk.Text(box, height=5, width=50, font=(MONO, -12), relief="flat", bg=FIELD, fg=INK,
                        wrap="char", yscrollcommand=sb.set)
        sb.configure(command=names.yview)
        names.pack(fill="both", expand=True)
        names.insert("end", "\n".join(value.paths))
        names.configure(state="disabled")

        def start():
            protected = encrypt.get()
            self._dismiss()
            self._action("Saving baseline…", partial(live.initialize, value, protected=protected), self._open)

        button(top, "Create baseline", start, primary=True).pack(side="right")
        button(top, "Cancel", self._dismiss).pack(side="right", padx=7)

    def _dialog(self, title, dimensions):
        win = self.dialog = tk.Toplevel(self.root)
        win.configure(bg=PANEL, padx=20, pady=18)
        win.title(title)
        win.geometry(dimensions)
        win.transient(self.root)
        win.protocol("WM_DELETE_WINDOW", self._dismiss)
        win.bind("<Escape>", lambda _e: self._dismiss())
        win.grab_set()
        self._sync()
        return win

    def _dismiss(self):
        if self.dialog:
            self.dialog.destroy()
            self.dialog = None
        self._note(str(self.workspace.root) if self.workspace else "Choose a project or try the demo.")
        self._sync()

    def agents(self):
        self._action("Checking local clients…", partial(integrations.status, self.workspace.root),
                     self._show_agents)

    def _show_agents(self, clients):
        panel = self._dialog("Coding agents", "720x475")
        label(panel, "Project connections", size=21, bold=True).pack(anchor="w")
        label(panel, "Hooks save checkpoints as your client works. Review them in the client.\n"
              "New hooks use the full path to UndoCore. Keep the settings file local.",
              color=DIM, justify="left").pack(anchor="w", pady=(6, 12))
        for key, info in clients.items():
            tile = frame(panel, FIELD, padx=12, pady=10)
            tile.pack(fill="x", pady=5)
            state = info["hooks"]
            action = "Remove hooks" if state == "installed" else "Install hooks"
            control = button(tile, action, partial(self.change_agent, key, info))
            control.pack(side="right", padx=(10, 0))
            if state not in ("missing", "installed") or (state == "missing" and not info["hook_command"]):
                control.configure(state="disabled")
            line = info["name"] + ("   ·   CLI found" if info["executable"] else "   ·   CLI unavailable")
            label(tile, line, bold=True, size=15, color=MINT if info["executable"] else INK).pack(anchor="w")
            label(tile, f"{info['config']}   ·   {state}", color=DIM, mono=True, size=12).pack(anchor="w", pady=6)
            label(tile, f"undocore agent launch {key}", mono=True, color=INK).pack(anchor="w")
        label(panel, "You can run either launch command in your terminal without installing hooks.\n"
              "For the portable build, replace undocore with python and the path to UndoCore.pyz.",
              justify="left", color=DIM, size=12).pack(anchor="w", pady=8)
        button(panel, "Done", self._dismiss).pack(side="right")

    def change_agent(self, name, info):
        remove = info["hooks"] == "installed"
        verb = "Remove" if remove else "Create"
        path = info["installed_command"] if remove else info["hook_command"]
        details = f"UndoCore command\n{path or 'undocore on PATH'}"
        if info["hook_warning"]:
            details += "\n\n" + info["hook_warning"]
        if messagebox.askokcancel(f"{verb} {info['name']} hooks",
                                  f"{verb} {self.workspace.root / info['config']}?\n\n"
                                  f"{details}\n\nThese hooks save local checkpoints during a client session.",
                                  parent=self.dialog):
            self._dismiss()
            operation = integrations.remove if remove else partial(integrations.install, expected=path)
            self._action("Updating project hooks…", partial(operation, self.workspace.root, name), self._note)

    def save(self):
        def done(value):
            point, created = value
            self._note(f"Saved checkpoint #{point}." if created else f"No changes since #{point}.")
        self._action("Saving changes…", partial(live.snapshot, self.workspace), done)

    def _started(self, run):
        # Called in a worker immediately after the run record is committed.
        self.mail.put((self._follow_started, run, None))

    def _follow_started(self, run, _err):
        if self.closing or self.run is not None:
            return
        self.run = run
        self.run_box.set(f"Run {run}")
        self._switch()

    def toggle_watch(self, with_tests=False):
        if self.watching:
            self.watch_button.configure(state="disabled")
            self.stop_watch.set()
            self._note("Saving any remaining edits…")
            return
        if self.busy or self.closing:
            return
        command = self.command.get() if with_tests else None
        overlay = self.overlay.get() if with_tests else ""
        if with_tests:
            try:
                live.command_args(command)
            except Problem as exc:
                self._note(exc, True)
                self.test_entry.focus_set()
                return
            image = os.environ.get("UNDOCORE_TEST_IMAGE")
            where = (f"Run in a container with networking off using {image}." if image else
                     "The command runs as you and can use your files and network.")
            if not messagebox.askokcancel(
                    "Run tests automatically?",
                    f"{command}\n\n{where}\n\nRun now and after each new checkpoint? "
                    "Choose Cancel and use Watch edits to record without testing.",
                    parent=self.root, default="cancel"):
                return
            self.run = None
            self.page = 0
            self.run_box.set("Latest run")
            self._switch()
        self.stop_watch.clear()
        self.auto_test = with_tests
        self.watching = True
        self._sync()
        self._note("Watching edits and running your test automatically…" if with_tests else "Watching edits…")
        def on_snapshot(point, created):
            self.mail.put((on_saved, (point, created), None))
        def on_saved(value, _err):
            if self.closing:
                return
            point, created = value
            if not self.busy:
                self._note(f"Autosaved #{point}." if created else f"Watching edits from #{point}.")
            self.refresh()
        def tested(row):
            self.mail.put((show_test, row, None))
        def show_test(row, _err):
            if not self.closing and not self.busy:
                self._note(f"Run {row['run']}   ·   #{row['point']}   ·   {row['status'].upper()}")
                self.refresh()
        def finished(value, err):
            self.watching = self.auto_test = False
            if err:
                self._note(f"Watcher stopped. {err}", True)
            else:
                self._note(f"Stopped watching at #{value[0]}.")
            self.refresh()
            self._sync()
        self._submit(partial(live.monitor, self.workspace, self.stop_watch, on_snapshot,
                             command=command, overlay=overlay, tested=tested, on_start=self._started), finished)

    def test(self, replay):
        try:
            live.command_args(self.command.get())
        except Problem as exc:
            self._note(exc, True)
            self.test_entry.focus_set()
            return
        points = [p.id for p in reversed(self.state.points)] if replay else None
        def notify(row, index, total):
            self.mail.put((progress, f"{index}/{total}   ·   #{row['point']}   ·   {row['status']}", None))
        def progress(message, _err):
            if not self.closing:
                self._note(message)
        def done(result):
            self.run = result["run"]
            self.switching = True
            self.run_box.set(f"Run {self.run}")
            transitions = result["regressions"]
            suffix = ("   ·   " + ", ".join(f"#{a} → #{b}" for a, b in transitions[:5])) if transitions else ""
            if not replay and result["results"][0]["status"] != "pass":
                suffix += "   ·   Use Replay shown to look for an earlier pass."
            self._note(f"Run {result['run']} completed   ·   {len(result['results'])} checked" + suffix)
        self.run = None
        if not replay:
            self.page = 0
        self.run_box.set("Latest run")
        self._action("Running checks in temporary copies…",
                     partial(live.run_checks, self.workspace, self.command.get(), self.overlay.get(),
                             points, notify, self.cancel, self._started), done, cancellable=True)

    def cancel_checks(self):
        self.cancel.set()
        self._note("Stopping checks and keeping completed results…")

    def restore(self):
        state = self.state
        if not state or not self.selected or self.switching:
            return
        point = state.target(self.selected)
        if point is None:
            return
        def done(path):
            self.last_recovery = path
            suffix = " Left out files added only for testing." if state.pinned else ""
            self._note(f"Verified #{point} in {path}.{suffix}")
        self._action(f"Recovering #{point} and verifying the new copy…",
                     partial(live.recover, state, point), done)

    def reveal_recovery(self):
        if self.last_recovery:
            self._action("Opening recovery folder…", partial(folder_open, self.last_recovery),
                         lambda _: self._note(str(self.last_recovery)))

    def _destroy(self):
        for job in (self.tick_job, self.drain_job, self.fit_job):
            if job is not None:
                self.root.after_cancel(job)
        self.workers.shutdown(wait=False, cancel_futures=True)
        self.root.destroy()

    def close(self):
        if self.closing:
            return
        if self.dialog:
            self._dismiss()
        self.closing = True
        self.cancel.set()
        self.stop_watch.set()
        self._note("Closing after active work finishes…")
        self._sync()
        if not self.busy and not self.watching:
            self._destroy()


def launch(path=".", *, example=False, pick=False):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        raise Problem("A working graphical desktop is required. Use the CLI or undocore report instead. "
                      f"({exc})") from exc
    app = Dashboard(root, None if example or pick else path, example=example)
    try:
        root.mainloop()
    except KeyboardInterrupt:
        app.close()
        if app.busy or app.watching:
            root.mainloop()
    return 0
