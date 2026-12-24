# UndoCore Desktop

Start with the sample game if you want to see how recovery works. You can try every step without opening your own project. The desktop app needs Python 3.10 or newer, Tk and a graphical session.

| Start from | Action |
| --- | --- |
| Extracted Windows folder | Double-click **UndoCore.cmd** for the demo |
| Extracted Linux folder | Run `python3 UndoCore.pyz ui --demo` |
| Installed command in your project | Run `undocore dashboard` |
| Another folder | Run `undocore -C "path to project" dashboard` |
| Standalone Python archive | Run `python UndoCore.pyz dashboard --pick` |
| Fresh example | Run `undocore dashboard --demo` |

## First recovery

1. If you see the welcome screen, choose **Explore demo**. UndoCore builds seven checkpoints of a small game and runs the same test against each one.
2. Select **#5**. The diff shows a change from `>=` to `>`. Open **Test output** to see why a player with exactly ten stars could no longer unlock the gate.
3. Click **Recover #4**. When verification finishes, choose **Open recovery**. The new folder contains the original gate code. The test was written later, so it stays in history and `gate.py` comes back as it was at #4.
4. Click **Recover #4** again to create a separate copy. Existing folders are never reused.

## Record your project

Choose **Open folder**. Check the folder name, file list and total size before you save. Inside a Git project, choosing a subfolder still selects the whole worktree. Plain folders skip Git ignore rules. Use [file-selection rules](reference.md#choosing-files) to exclude private or generated files. Cancel and reopen after editing the rules.

Set up [protected mode](../CLI.md#protected-mode) and check **Encrypt this history** to encrypt your saved files and logs. Leaving the box clear stores a readable database. **Create baseline** saves the first checkpoint. If the file list changes while you review it, UndoCore asks you to preview it again. It saves the contents as they are when you click. Later checkpoints can include new files.

When you reopen a project, you can browse its history right away. Recording and testing stay off until you start them.

The dashboard refreshes approximately once a second, including when another terminal or [client hook](integrations.md) saves a checkpoint. **Manual** means the dashboard itself is idle. A separate watcher can still be active.

| Action | What happens |
| --- | --- |
| **Save now** | Capture the current files. Consecutive identical states reuse a checkpoint. |
| **Watch edits** | Capture now and after edits settle. Poll every half second and wait for about 1.5 seconds of quiet. Attempt a capture after 30 seconds of continuous change. |
| **Watch + test** | Start a new run, check the current checkpoint and automatically check each subsequent save observed by this watcher. The command and optional pinned files stay fixed for the session. |
| **Stop watching** | Stop recording, interrupt an automatic check if needed and attempt a final save of pending edits. The final save may be untested. |
| **Check now** | Capture the current working folder and test just that checkpoint in a new run. |
| **Replay shown** | Test the current page of up to 100 checkpoints from oldest to newest in a new run. |
| **Stop** | Interrupt a manual check or replay. Finished results remain visible. |
| **Agents** | See local clients, then review the executable path and any permission warnings before installing hooks. Stop the dashboard watcher before changing connections. |

## Choose a test

Use a short, trusted command such as `@python test_gate.py`, `@python -m unittest discover -s tests` or `node check.cjs`. **Watch + test** shows your command and asks permission before starting. Cancel leaves it off. Local tests run in a temporary copy with a temporary profile and limited environment. They can still use your files and network. Use trusted projects and review changes before testing. For a container with external networking disabled, [configure Docker](../CLI.md#running-tests) before opening the app.

Use quotes around arguments with spaces. Commands are split into arguments directly. Shell operators, pipes and environment variable expansion are unavailable. On Windows, backslashes in paths are preserved. The dashboard runs one attempt with a 60-second timeout per checkpoint. Use [CLI testing options](reference.md#testing) for longer timeouts, filtering or repeated checks.

If the test was added later, enter a relative path such as `test_gate.py` or `tests` under **Pin file or folder**. This overlays the current eligible files in temporary test copies. During **Watch + test**, editing that test on disk will not change the pinned version. Stop and restart to use a different test. Automated checks run sequentially, so rapid changes or edits made during a long check can be grouped. Use the hooks or a second watcher when intermediate saves matter.

## Read and recover

The newest checkpoint is on the right of the timeline and at the top of the history list. Click a dot or a row to see what changed. The ring and the highlighted row mark the same checkpoint.

When space permits, **First failure** marks a failed checkpoint immediately after a passing one. **Last pass** marks the latest passing checkpoint when it’s the recovery target. If you select an earlier checkpoint, **Recover here** can mark an earlier pass. The number on the recovery button always identifies the copy you’ll get.

**Changes** compares the selection with the immediately preceding checkpoint. The gutters show the old and new line numbers. Red and green counts include only lines in the displayed preview. A one-line replacement with a single changed token gets an extra highlight. **Test output** shows the result in the selected run. The pass and fail totals cover the visible page. The checked count covers the whole run.

**Latest run** follows new runs. Starting a check, replay or automatic check in the dashboard selects the run it created, so a second terminal cannot unexpectedly take over the result. Choose a specific run to hold the comparison steady. The dropdown lists the newest 100 runs. Use **Older** and **Newer** for history pages. The CLI supports longer ranges and older runs.

**Recover #N** selects the most recent passing checkpoint at or before your selection within that same run, even if it is on another page. If you checked just one version and it failed, that run has no earlier pass. Choose **Replay shown** or pick a run that covered more checkpoints. The number on the button tells you exactly which version you’ll get.

Recovery creates a new sibling folder, checks every saved file against the recorded content and checks POSIX permission bits where supported. It leaves the active project, Git index and commits alone. Only captured files return. Extra test overlays, dependencies excluded from history, Git metadata and external systems are outside recovery. Verification compares the copy with the checkpoint. Rerun the relevant tests before adopting changes.

If you see `UNDOCORE-INCOMPLETE-*.txt` in a recovered folder, the copy may be incomplete. Leave it alone. Retry recovery into a fresh folder. See [interrupted operations](reference.md#interrupted-operations).

## Troubleshooting

- Check Tk with `python -m tkinter` in your chosen Python environment. On Windows, include Tcl/Tk when installing Python. On Linux, install the matching Tk package for your interpreter and use a graphical session. The CLI and offline reports work without Tk.
- If the folder became a Git repository, run `undocore init --dry-run` and then `undocore init` before reopening.
- If recovery cannot create a sibling, use `undocore recover N --to "new destination"` with a writable existing parent outside the project.
- If history is unavailable, check `undocore status` and `undocore verify`. Back up history separately. See [backup and recovery](reference.md).
