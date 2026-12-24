"""UndoCore command-line interface."""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import webbrowser
import zlib
from contextlib import closing

from . import __version__
from .console import RESET, STATUS, clean, colors, paint
from .demo import demo
from .health import status, verify
from .replay import execute, exit_code, last_passing, watch
from .report import history, report
from .storage import Problem, Store, inventory, project


def positive(value):
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Expected a positive integer.") from exc
    if not 1 <= number <= 2**63 - 1:
        raise argparse.ArgumentTypeError("Expected an integer from 1 to 9223372036854775807.")
    return number


def machine_output(p):
    p.add_argument("--json", action="store_true", help="machine-readable output")


def client_commands(sub, client, name):
    """Offer direct client commands while sharing the agent dispatcher."""
    group = sub.add_parser(client, help=f"manage {name} integration")
    group.set_defaults(action="agent", client=client)
    commands = group.add_subparsers(dest="agent_action", required=True)
    machine_output(commands.add_parser("status", help="show availability and project hook status"))
    commands.add_parser("launch", help=f"watch edits while running {name}, append -- to pass arguments")
    commands.add_parser("config", help="preview the project hook configuration")
    commands.add_parser("install", help="add hooks to a project without an existing configuration")
    commands.add_parser("remove", help="remove only unchanged hooks installed by UndoCore")


def parser():
    cli = argparse.ArgumentParser(
        prog="undocore", description="Find the edit that broke a test and recover a passing copy.",
        epilog="Try the sample project with undocore tui --demo or undocore ui --demo.")
    cli.add_argument("--version", action="version", version="%(prog)s " + __version__)
    cli.add_argument("-C", "--project", default=".", help="project directory (default: current)")
    sub = cli.add_subparsers(dest="action", required=True)
    sub.add_parser("keygen", help="create a local encryption and backup signing key once")
    unlock = sub.add_parser("open-report", help="decrypt a protected report to a new private HTML file")
    unlock.add_argument("file")
    unlock.add_argument("--out", required=True, metavar="NEW_FILE")
    init = sub.add_parser("init", help="save your first checkpoint (use --plain outside Git)")
    init.add_argument("--plain", action="store_true", help="use this directory outside Git")
    init.add_argument("--dry-run", action="store_true", help="list the files UndoCore would save")
    init.add_argument("--protected", action="store_true", help="start an encrypted history with your local key")
    machine_output(init)
    snap = sub.add_parser("save", aliases=["snap"], help="save a checkpoint now")
    snap.set_defaults(action="snap")
    snap.add_argument("label", nargs="?", default="Manual checkpoint")
    machine_output(snap)
    machine_output(sub.add_parser("status", help="compare current files with the latest checkpoint"))
    log = sub.add_parser("history", aliases=["log"], help="list checkpoints with the latest result for each")
    log.set_defaults(action="log")
    log.add_argument("-n", "--limit", type=positive, help="show only the most recent N checkpoints", metavar="N")
    machine_output(log)
    audit = sub.add_parser("verify", help="check the database, references and all saved content")
    audit.add_argument("--backup", metavar="FILE", help="check backup contents (only use backups from a source you trust)")
    audit.add_argument("--require-signed", action="store_true", help="require a backup signed with your local key")
    machine_output(audit)
    backup = sub.add_parser("backup", help="export a standalone history database")
    backup.add_argument("file", help="new filename outside the workspace")
    backup.add_argument("--protected", action="store_true", help="encrypt and sign even from a plain history")
    machine_output(backup)
    diff = sub.add_parser("diff", help="compare checkpoints")
    diff.add_argument("old", type=positive)
    diff.add_argument("new", type=positive)
    diff.add_argument("--stat", action="store_true", help="show changed paths only")
    machine_output(diff)

    for name, desc in [("watch", "capture edits until Ctrl+C, optionally run a check"),
                       ("check", "test current files or one saved checkpoint"),
                       ("replay", "test a range of saved checkpoints")]:
        p = sub.add_parser(name, help=desc, epilog=(
            "Put your test command after --. Use @python for this interpreter. Tests run with your permissions. Only run code you trust."))
        p.add_argument("--timeout", type=float, default=60, help="seconds per attempt (default 60)")
        p.add_argument("--repeat", type=positive, default=1, help="1–10 attempts per checkpoint")
        p.add_argument("--fail-exit", type=positive, help="only this exit code counts as test failure")
        p.add_argument("--verbose", "-v", action="store_true", help="print test output")
        if name != "watch":
            machine_output(p)
            group = p.add_mutually_exclusive_group()
            group.add_argument("--overlay", action="append", default=[], metavar="PATH",
                               help="use this test file or folder in every copy (repeatable)")
            group.add_argument("--pins-from", type=positive, metavar="RUN",
                               help="reuse the exact test files saved in a past run")
        if name == "watch":
            p.add_argument("--allow-host-tests", action="store_true",
                           help="approve automatic tests outside a container for this session")
            p.add_argument("--interval", default=.5, type=float, help="poll period in seconds")
            p.add_argument("--settle", default=1.5, type=float, help="quiet time before capture")
            p.add_argument("--max-wait", default=30, type=float, help="try saving during sustained edits")
        elif name == "check":
            p.add_argument("id", nargs="?", type=positive)
        else:
            p.add_argument("--from", dest="first", type=positive, help="first ID (inclusive)")
            p.add_argument("--to", dest="last", type=positive, help="last ID (inclusive)")
    rec = sub.add_parser("recover", aliases=["restore"], help="recover files into a new folder without overwriting")
    rec.set_defaults(action="restore")
    choice = rec.add_mutually_exclusive_group(required=True)
    choice.add_argument("id", nargs="?", type=positive)
    choice.add_argument("--last-pass", metavar="RUN", type=positive,
                        help="most recent passing checkpoint in a specific run")
    rec.add_argument("--to", metavar="NEW_DIRECTORY")
    rec.add_argument("--path", action="append", help="only restore this file or subtree, repeatable")
    rec.add_argument("--backup", metavar="FILE", help="recover from a trusted backup (requires --to)")
    rec.add_argument("--require-signed", action="store_true", help="only recover from a signed backup")
    machine_output(rec)
    for name, desc in [("report", "build an interactive offline HTML timeline"),
                       ("demo", "find a bug in a sample game and recover a working copy")]:
        p = sub.add_parser(name, help=desc)
        p.add_argument("--open", action="store_true", help="open the HTML file in the default browser")
        if name == "report":
            p.add_argument("--protected", action="store_true", help="encrypt the report with your local key")
            p.add_argument("--out", metavar="NEW_FILE")
            p.add_argument("--limit", type=positive, default=100, help="number of recent points, up to 1000")
            p.add_argument("--run", type=positive, help="focus on a specific run, including older history")
            p.add_argument("--summary", action="store_true",
                           help="omit code, filenames, labels, commands and logs")
    term = sub.add_parser("tui", aliases=["timeline"], help="browse checkpoints in the terminal",
                          epilog="Use -- COMMAND [ARGS] to enable on-demand tests. Press ? for shortcuts.")
    term.set_defaults(action="tui")
    term.add_argument("--demo", action="store_true", help="explore seven versions of a sample game")
    term.add_argument("--once", action="store_true", help="print the current selection and exit")
    term.add_argument("--no-color", action="store_true", help="disable colored text and backgrounds")
    term.add_argument("--run", type=positive, help="start with a specific run")
    term.add_argument("--overlay", action="append", default=[], metavar="PATH",
                      help="include current test files when starting tests, repeatable")
    ui = sub.add_parser("ui", aliases=["dashboard"], help="open the live desktop application")
    ui.set_defaults(action="dashboard")
    start = ui.add_mutually_exclusive_group()
    start.add_argument("--demo", action="store_true", help="try the sample game in a separate folder")
    start.add_argument("--pick", action="store_true", help="choose a project at startup")
    from .integrations import CLIENTS, add_parsers
    for client, (name, _, _) in CLIENTS.items():
        client_commands(sub, client, name)
    add_parsers(sub)
    return cli


def progress(row, index, total):
    with colors() as enabled:
        if not enabled:
            print(f"  [{index}/{total}]  #{row['point']:<4} {row['status'].upper():<8} {row['elapsed']:.3f}s", flush=True)
            return
        tone = STATUS.get(row["status"], "gold")
        print(f"  {paint('muted')}[{index}/{total}]{RESET}  #{row['point']:<4} "
              f"{paint(tone, bold=True)}{row['status'].upper():<8}{RESET} {row['elapsed']:.3f}s", flush=True)


def run_tests(store, args, command, ids):
    def notify(row, index, total):
        progress(row, index, total)
        if args.verbose:
            if sys.stdout.isatty():
                print("\n".join(clean(line) for line in row["detail"].splitlines()))
            else:
                print(row["detail"])

    machine = getattr(args, "json", False)
    result = execute(store, ids, command, overlay=getattr(args, "overlay", ()),
                     pins_from=getattr(args, "pins_from", None), fail_exit=args.fail_exit,
                     timeout=args.timeout, repeat=args.repeat, notify=None if machine else notify,
                     append_run=getattr(args, "watchrun", None))
    run = result["run"]
    if args.action == "watch":
        args.watchrun = run
    if machine:
        print(json.dumps(result))
        return exit_code(result)
    print(f"Run {run} · {len(ids)} checked")
    for a, b in result["regressions"]:
        if args.action == "watch" and b != ids[-1]:
            continue
        print(f"Pass to failure: #{a} -> #{b}   |   undocore diff {a} {b}")
        for name, kind, _ in store.diff(a, b, limit=0):
            print(f"  {kind:9} {name}")
    if len(ids) > 1 and not result["regressions"]:
        print("No adjacent pass-to-fail transition observed.")
    if result["last_pass"] is not None:
        print(f"Last pass in run {run}: #{result['last_pass']}   |   undocore recover --last-pass {run}")
    if exit_code(result):
        suffix = "" if store.protection else " --open"
        print(f"Inspect the test output with: undocore report --run {run}{suffix}")
    return exit_code(result)


def show_report(path, launch):
    print(f"Timeline: {path}")
    if launch and not webbrowser.open(path.as_uri()):
        print("Open the timeline file in a browser to view it.", file=sys.stderr)


def capture(store, args):
    label = "Baseline" if args.action == "init" else args.label
    point, created, files = store.capture(label)
    if args.json:
        print(json.dumps({"root": str(store.root), "history": str(store.folder), "point": point,
                          "created": created, "files": len(files), "protected": bool(store.protection)}))
        return
    print(f"{'Saved' if created else 'Unchanged'} #{point} · {len(files)} files · {store.root}")
    if args.action == "init":
        kind = "encrypted" if store.protection else "unencrypted"
        print(f"Local history ({kind}): {store.folder}\nNext: undocore watch")


def dispatch(store, args, command):
    op = args.action
    if op in ("init", "snap"):
        capture(store, args)
    elif op == "status":
        info = status(store)
        if args.json:
            print(json.dumps(info))
        else:
            with colors() as enabled:
                if enabled:
                    print(f"{paint('ink', 'mint', True)} UndoCore {RESET}  {clean(store.root.name)}"
                          f"  {paint('muted')}{store.mode}   ·   {info['files']} files   ·   "
                          f"{info['checkpoints']} checkpoints{RESET}")
                    print(f"Project  {clean(store.root)}")
                else:
                    print(f"{store.root} ({store.mode}) · {info['files']} files · {info['checkpoints']} checkpoints")
                print(f"History: {clean(store.folder) if enabled else store.folder} ({info['bytes']:,} bytes)")
                print("Storage: encrypted" if info["protected"] else "Storage: unencrypted")
                if not info["dirty"]:
                    print("No changes since the last capture." if info["latest"] else "No checkpoints yet.")
                for kind, tone in (("added", "mint"), ("modified", "gold"), ("deleted", "red")):
                    for name in info[kind]:
                        if enabled:
                            print(f"{paint(tone)}{kind:9}{RESET} {clean(name)}")
                        else:
                            print(f"{kind:9} {name}")
    elif op == "verify":
        stats = verify(store)
        print(json.dumps(stats) if args.json else "Verified · " + " · ".join(
            f"{v} {k.replace('_', ' ')}" for k, v in stats.items()))
    elif op == "backup":
        path = store.backup(args.file, protected=args.protected)
        result = {"path": str(path)}
        if store.protection or args.protected:
            from .protection import signature_path
            result["signature"] = str(signature_path(path))
        if args.json:
            print(json.dumps(result))
        else:
            print(f"History backup: {path}")
            if "signature" in result:
                print(f"Keep the signature with it: {result['signature']}")
    elif op == "log":
        rows = history(store, limit=args.limit)
        if args.json:
            print(json.dumps(rows))
        else:
            with colors() as enabled:
                if enabled:
                    print(f"{paint('ink', 'mint', True)} UndoCore {RESET}  {clean(store.root.name)}"
                          f"   {paint('muted')}{len(rows)} checkpoints{RESET}")
                for row in rows:
                    result = row["status"] or "untested"
                    outcome = result.upper()
                    run = f"run {row['run']}" if row["run"] else ""
                    if enabled:
                        tone = STATUS.get(result, "gold")
                        print(f"#{row['id']:<4} {paint(tone, bold=True)}{outcome:<9}{RESET} "
                              f"{paint('muted')}{row['captured'][:19]}Z  {run:<9}{RESET} {clean(row['label'])}")
                    else:
                        print(f"#{row['id']:<4} {row['captured'][:19]}Z  {outcome:<9} {run:<9} {row['label']}")
    elif op == "diff":
        changes = store.diff(args.old, args.new, limit=0 if args.stat else None)
        if args.json:
            print(json.dumps([{"name": name, "kind": kind, "diff": text} for name, kind, text in changes]))
            return 0
        with colors() as enabled:
            for name, kind, text in changes:
                if enabled:
                    print(f"{paint('blue', bold=True)}{kind} {clean(name)}{RESET}")
                    for line in text.splitlines():
                        tone = {"+": "mint", "-": "red", "@": "blue"}.get(line[:1], "text")
                        print(paint(tone) + clean(line) + RESET)
                else:
                    print(f"{kind} {name}")
                    if text:
                        print(text)
    elif op == "watch":
        def on_save(point, created):
            print(f"{'Saved' if created else 'Watching from'} #{point}", flush=True)
            if command:
                run_tests(store, args, command, [point])

        print(f"Watching {store.root} · Ctrl+C to stop", flush=True)
        try:
            watch(store, "Autosave", args.interval, args.settle, on_save, max_wait=args.max_wait)
        except KeyboardInterrupt:
            try:
                point, created, _ = store.capture("Watch stopped")
                if created:
                    print(f"Saved final checkpoint #{point} (untested).", file=sys.stderr)
            except (OSError, Problem, sqlite3.Error) as exc:
                print(f"Final save skipped: {exc}", file=sys.stderr)
            raise
    elif op == "check":
        point = args.id if args.id is not None else store.capture("Check")[0]
        return run_tests(store, args, command, [point])
    elif op == "replay":
        ids = store.ids()
        for endpoint in (args.first, args.last):
            if endpoint is not None and endpoint not in ids:
                raise Problem(f"Unknown checkpoint {endpoint}.")
        selected = [i for i in ids if (args.first is None or i >= args.first)
                    and (args.last is None or i <= args.last)]
        return run_tests(store, args, command, selected)
    elif op == "restore":
        point = args.id or last_passing(store, args.last_pass)
        path = store.restore(point, args.to, selected=args.path)
        print(json.dumps({"point": point, "path": str(path)}) if args.json else f"Recovered #{point}: {path}")
    elif op == "report":
        if args.open and (args.protected or store.protection):
            raise Problem("Protected reports need open-report to create a separate HTML copy. Omit --open.")
        path = report(store, args.out, args.limit, run=args.run, summary=args.summary, protected=args.protected)
        if store.protection or args.protected:
            print(f'Encrypted report: {path}\nView a private copy with undocore open-report "{path}" --out ../review.html')
        else:
            show_report(path, args.open)
    return 0


def main(argv=None):
    raw = list(sys.argv[1:] if argv is None else argv)
    args_list, command = raw, []
    if "--" in raw:
        idx = raw.index("--")
        args_list, command = raw[:idx], raw[idx + 1:]
    cli = parser()
    if not raw:
        cli.print_help()
        return 0
    args = cli.parse_args(args_list)
    op = args.action
    if op == "agent":
        from .integrations import dispatch as agent_dispatch
        return agent_dispatch(args, command)
    if command and op not in ("watch", "replay", "check", "tui"):
        cli.error(f"{op} does not accept a test command")
    if (op in ("check", "replay") or "--" in raw) and not command:
        cli.error("Append a command, e.g. -- @python -m unittest")
    if op == "watch" and command and not args.allow_host_tests and not os.environ.get("UNDOCORE_TEST_IMAGE"):
        cli.error("Automatic tests need UNDOCORE_TEST_IMAGE or --allow-host-tests for trusted code.")
    if op == "keygen":
        from .protection import keygen
        print(f"Keep this private key separate from your backups and save a secure copy.\n{keygen()}")
        return 0
    if op == "open-report":
        from .protection import Protection
        Protection().open_report(args.file, args.out)
        print(f"Decrypted private HTML copy written to {args.out}")
        return 0
    if getattr(args, "require_signed", False) and not getattr(args, "backup", None):
        cli.error("--require-signed requires --backup FILE")
    if op == "tui":
        from .tui import launch
        return launch(args.project, args, command)
    if op == "dashboard":
        try:
            from .desktop import launch
        except ImportError as exc:
            raise Problem(f"Desktop requires Python with Tk support ({exc}). CLI commands still work.") from exc
        return launch(args.project, example=args.demo, pick=args.pick)
    if op == "demo":
        print("Moonrunner · replaying a new gate test against seven checkpoints")
        game, recovered, page = demo(progress)
        print("Regression: #4 -> #5 in gate.py. Recovered #4 into a separate folder.")
        print(f"Example: {game}\nRecovered: {recovered}")
        show_report(page, args.open)
        return 0
    if getattr(args, "backup", None):
        if op == "restore" and not args.to:
            cli.error("Select a new recovery folder with --to.")
        with closing(Store.from_backup(args.backup, require_signed=args.require_signed)) as store:
            return dispatch(store, args, command)
    root, mode = project(args.project, getattr(args, "plain", False))
    if op == "init" and args.dry_run:
        files = inventory(root, mode)
        if args.json:
            print(json.dumps({"root": str(root), "mode": mode, "included": list(files)}))
        else:
            for name in files:
                print(name)
            print(f"Preview only · {len(files)} files · {root}")
        return 0
    with closing(Store(root, mode, create=(op == "init"),
                       protected=True if op == "init" and args.protected else None)) as store:
        return dispatch(store, args, command)


def entry():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    try:
        return main()
    except KeyboardInterrupt:
        print("\nStopped. Completed checkpoints remain available.", file=sys.stderr)
        return 130
    except (Problem, sqlite3.Error, OSError, UnicodeError, zlib.error, RuntimeError, ValueError) as exc:
        print(f"undocore: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(entry())
