# UndoCore in the terminal

Use the arrow keys to pick a checkpoint, press **Tab** to see what failed, then press **R** to recover a passing copy. All you need for the demo is a terminal and Python 3.10 or newer.

## Open the demo

On Windows, extract the full ZIP and double-click **UndoCore Terminal.cmd**. On Linux, run `python3 UndoCore.pyz tui --demo`. From a source checkout, you can start the demo directly.

```sh
python run_undocore.py tui --demo
```

The demo opens at **#5**, the first of three failures. A missing equals sign means a pilot with ten stars can no longer open a ten-star gate. Press **Tab** to see the failed assertion, then **R** and **Y** to recover **#4**. Press **Q** to return to your shell and see the recovery path.

## Open your own project

Use `undocore tui` in a project with a baseline. The alias `undocore timeline` also works. On Windows you can drag an initialized project folder onto **UndoCore Terminal.cmd**.

For a new Git project, use `undocore init --dry-run` to review the paths. Update file exclusions in `.undocoreignore` if needed, then run `undocore init`. For a project outside Git, add `--plain` to both initialization commands.

```sh
undocore -C "path to project" tui
undocore tui --run 3
undocore tui --overlay test_gate.py -- "@python" test_gate.py
```

In the last example, `--overlay` puts today’s `test_gate.py` in each temporary copy. Press **T** to save and test the current project or **P** to replay the visible history page. Confirm with **Y**. Checks start a new run. You can read the command from an older run on screen. To run it again, supply it when you start the dashboard. The demo comes with its own command.

Local tests use a temporary project copy, a temporary profile and a limited environment. They can still use your files and network. [Container tests](CLI.md#running-tests) disable external networking. Use trusted code only. Repeated `--overlay` options can include multiple current files or directories. Test overlays are excluded from recovery. Use the [command line](CLI.md) for custom timeouts, repeated checks or reusing previously pinned bytes.

## Shortcuts

| Key | Action |
| --- | --- |
| ↑ / ↓ or K / J | Move to a newer or older history row |
| ← / → | Move backward or forward along the timeline |
| Home / End | Select the newest or oldest visible checkpoint |
| [ / ] | Move to an older or newer page of up to 100 checkpoints |
| , / . | Select an older or newer run from recent history |
| L | Follow the latest run |
| Tab or Enter | Switch between the selected change and test output |
| Page Up / Page Down | Scroll the detail pane |
| H / F | Pan left or right on long lines |
| S | Save a checkpoint |
| W | Start or stop watching edits without running tests |
| T / P | Check the current files or replay the visible page |
| R | Recover the displayed passing checkpoint in a fresh sibling folder |
| Y / Esc | Confirm a prompt or dismiss it. Esc also cancels a running check |
| ? / Q | Toggle help or quit |

You can browse history without starting a watcher or a test. If another window saves a checkpoint, it should appear here within about a second. Watching saves immediately, then after edits settle. Stopping the watcher or quitting attempts a final capture. Pass and fail counts cover the current page. The checked total covers the selected run. The timeline shows a window around the selection in large histories.

Recovery uses the latest pass at or before your selection in the same run. UndoCore verifies the recovered files, leaves your working tree alone and never reuses an existing destination.

## Terminal settings

Try 132 columns by 33 rows for a side-by-side view. The split layout needs at least 91 columns. The Windows shortcut enables color for its own window. Smaller terminals stack the panes or show the selection alone. The minimum window is 57 columns by 19 rows. Use `--no-color` for monochrome or set `NO_COLOR=1`.

`undocore tui --once` prints the current history page, selected diff and recovery target without cursor controls. Redirected input or output and basic terminals use this view automatically. The output can include source code, project labels and test commands. Review it before sharing. Continue using `undocore log --json` and `undocore status --json` for automation.
