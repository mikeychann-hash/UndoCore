# UndoCore command reference

Run `undocore --help` to list commands. To work on another folder, use `undocore -C "path to project" COMMAND`. In Git, file selections start at the worktree root. When you choose an output path for a report, backup or recovery, relative paths start in your terminal’s current folder.

## Terminal, desktop and client commands

- `tui [--demo] [--run N] [--once] [--no-color] [--overlay PATH] [-- COMMAND ...]` opens the [terminal dashboard](../terminal.md). Alias `timeline`. Supply a trusted command for optional checks or replay. Redirected output is plain text.

- `ui` (alias `dashboard`) opens the current project. Use `dashboard --pick` to start with a chooser or `dashboard --demo` for a separate example. See [Desktop](desktop.md).
- `agent status [--json]` shows local client availability and configuration status.
- `agent launch codex` or `agent launch claude` runs a foreground CLI with monitoring. Forward CLI arguments after `--`.
- `agent config CLIENT` prints the proposed hook definitions. `agent install CLIENT` creates a missing local configuration. `agent remove CLIENT` removes only an unchanged configuration recorded by UndoCore. See [event handlers and permissions](integrations.md).

## Choosing files

Run `undocore init --dry-run` before your first save. If you see a file you want to keep out of history, add it to `.undocoreignore` and check again.

- **Git** includes tracked files as they are on disk and untracked files that Git doesn’t ignore. Adding an already tracked file to `.gitignore` won’t remove it from this list.
- File selection in Git uses the usual system, user and project configuration files, including global excludes. UndoCore drops `GIT_*` environment overrides for the file listing only. Check `init --dry-run` if your shell normally redirects Git to a different config file.
- **Plain folders** use `undocore init --plain --dry-run` and skip Git ignore rules.

Both modes skip links, reparse points, special files, Git metadata, some common credential filenames, caches and dependency directories. The root paths `.codex/hooks.json` and `.claude/settings.local.json` are excluded even when tracked or customized. See [storage.py](../undocore/storage.py) for the list.

Create `.undocoreignore` in the root before the first capture. Use one glob per line. Windows matches ignore patterns without regard to case, including patterns in legacy ignore files. Linux matches case exactly. Single names match path components anywhere. Patterns containing slashes match root-relative paths and their prefixes. A star may span slashes. Outer slashes are trimmed. Comments start with `#`. Negated rules are unsupported.

```text
build/
dist/
assets/raw/
*.psd
*.local.json
```

Files above 32 MiB stop the capture until you exclude them. Recheck the selection after changing project structure. Exclusions affect future captures only. Empty directories, links, extended file attributes and submodule contents are outside the snapshot format. POSIX file modes are preserved.

## Recording and inspection

- `init [--plain] [--dry-run] [--json]` records a baseline or shows the eligible paths. Repeating init keeps existing history. If a plain folder becomes a Git project, run init again to adopt Git file selection.
- `save [LABEL] [--json]` (alias `snap`) reads the eligible files. Identical consecutive states share one ID, including the original label.
- `watch [--allow-host-tests] [--interval 0.5] [--settle 1.5] [--max-wait 30] [-- COMMAND ...]` polls metadata. All three options use seconds. A quiet period triggers a snapshot. The maximum wait triggers an attempt during continuous edits. On Windows, watching also rereads file contents at the maximum wait interval during idle periods to catch edits that preserve size and timestamps. Changing files can defer a save. Ctrl+C attempts one last capture without running a new test. A crash or forced stop can lose unsaved edits.
- `status [--json]` compares current file contents against the latest checkpoint and reports history size and path.
- `history [-n N] [--json]` (alias `log`) displays the most recent recorded result for each point, which may span several commands. Compare related results within the same run.
- `diff A B [--stat] [--json]` shows changed paths or a unified text diff. Large and binary files have limited previews.

## Testing

```sh
undocore check -- "@python" -m unittest discover -s tests
undocore check 4 --overlay test_gate.py -- "@python" test_gate.py
undocore replay --from 1 --to 7 --repeat 2 --timeout 15 --fail-exit 1 --overlay test_gate.py -- "@python" test_gate.py
undocore replay --pins-from 2 -- "@python" test_gate.py
```

On Windows, a path such as `tools\check.exe` is relative to the replay copy. A rooted path such as `\tools\check.exe` uses its drive. Specify the full path with the drive and backslash when the executable is on another drive. UndoCore rejects ambiguous drive-relative commands such as `D:check.exe` when replaying on a different drive.

Pass test arguments after the literal `--`. UndoCore executes an argument list directly. Quote each argument for your shell. `@python` selects UndoCore's own interpreter. Choose another executable explicitly for another environment. Watch runs checks sequentially and may group several edits made during a check. Check without a number saves the latest state first. Replay examines all selected points, including both ends of the range.

| Option | Behavior |
| --- | --- |
| `--overlay PATH` | Freeze one current eligible file or subtree, relative to the project. Repeat to add more. Existing files at those paths are replaced only in temporary copies. Other old files remain. |
| `--pins-from RUN` | Use pinned bytes saved in an earlier run instead of current files. Supply the command again. Requires a run that saved the pinned file contents. Some preview builds saved only fingerprints. |
| `--fail-exit N` | Treat only this nonzero status as an ordinary test failure. Other nonzero statuses are errors. Useful for distinguishing test failures from discovery errors. |
| `--repeat N` | Run in 1–10 fresh copies and flag mixed outcomes as flaky. |
| `--timeout N` | Limit each subprocess to N seconds. Default 60, maximum 86400. |
| `-v` | Print captured output. Approximately 8 KiB of recent output per checkpoint is retained, shared across attempts. |
| `--json` | Emit results including `run`, `results`, `last_pass` and `regressions` on successful execution of check or replay, even when tests fail. Input errors go to stderr. |

Overlay, pin reuse and JSON are for check and replay. Watch accepts timeout, repeat, verbose and failure exit options. Tests must be trusted. Local tests use the current toolchain, temporary profile folders and a filtered environment. Automatic local tests require `--allow-host-tests`. [Docker tests](../CLI.md#running-tests) use the image specified by `UNDOCORE_TEST_IMAGE` with networking off, and `@python` selects `python3` in that image. External services, ignored dependencies, the Git index and database state are not recreated. A test runner can report success even if it found no tests. Prefer a small test with explicit conditions.

Check and replay exit **0** when every check passes, **1** if an ordinary failure occurs and **2** for errors, inconsistent outcomes or timeouts. Interrupted commands return **130**. The demo instead returns 0 when the expected three failures and the recovery are confirmed. Each completed result is saved immediately. An interrupted run may be incomplete. Only an adjacent pass followed by a failure within a run is highlighted as a regression.

## Reports

```sh
undocore report --run 1 --open
undocore report --limit 250 --summary --out ../results.html
```

An HTML report shows results from the moment you made it. Run `undocore report` again to include newer checks. The default view includes the latest 100 checkpoints and up to 100 recent runs. Increase the window to at most 1,000 points or choose a historical run. For long runs, the newest part of the selected range is shown. **Copy command** copies a recovery command for the pass just before the selected failure. If there is no such pair, it uses the last visible pass. Run the command in your project folder to create the copy. Each point shows the diff against the previous snapshot, even when a pinned test later replaced a file for evaluation.

Previews are bounded to the first 100 changed paths per point. Very large files, logs and diffs may be truncated. Summary reports omit custom labels, project names, paths, commands, code and logs. They still show timestamps, durations, point counts, test outcomes and change counts. An explicit output filename must be new. Default full and summary reports use separate files in the history folder.

## Backup and recovery

```sh
undocore verify --json
undocore backup ../game-history.db
undocore verify --backup ../game-history.db
undocore recover 4 --backup ../game-history.db --to ../restored-game
undocore recover --last-pass 1 --path src --path docs --to ../partial-copy
```

The standard backup is a standalone SQLite copy. For [protected mode](../CLI.md#protected-mode), use `keygen` once and `init --protected`. A protected backup includes a companion `.sig` file and needs your original key. Use `backup --protected FILE` to export an encrypted copy from an existing unencrypted history. Both `verify` and `recover` accept `--require-signed` with `--backup FILE`. Use `report --protected --out FILE` for an encrypted report and `open-report FILE --out NEW.html` to decrypt a private copy. Stop the watcher first to include final edits. The backup destination must be new and outside the project and its data folder. Backup verification and recovery do not require the original project folder. Use a trusted backup. Verification checks SQLite integrity, references, content digests and recorded manifests. New UndoCore checkpoints include manifest checksums. The `legacy_manifests` count identifies older checkpoints without them.

Use `recover 4` to get checkpoint 4. Use `recover --last-pass 1` to get the last pass in run 1. Look up your run number in `history` or the replay results. The latest pass of a run can come after an earlier failure. The optional `--path` selectors preserve their original directory structure. Recovery creates a new sibling by default. Backup recovery requires an explicit new destination. The destination's parent must exist. Existing paths and destinations inside the original project are refused.

When transferring backups between systems, choose a destination filesystem that can represent every recorded name. Windows rejects device names such as `NUL.txt`, trailing dots or spaces and invalid path characters. Recovery also checks the spelling and case of restored paths. If names collide on a case-insensitive volume, use a compatible volume and recover into a new folder.

## Interrupted operations

UndoCore stages a backup in a temporary sibling directory, verifies the database and stored contents, flushes the file and then creates the requested destination exclusively. POSIX destinations must support hard links. Windows uses an exclusive rename. If an external volume lacks the required feature, back up to a compatible local filesystem first and verify the transferred copy with `verify --backup`.

The CLI and desktop both create an `UNDOCORE-INCOMPLETE-*.txt` warning before exporting snapshot files. A forced termination can leave this file or a `.undocore-backup-*` staging directory. Keep those folders private and retry into a new destination. Use only a successfully verified result. File data is flushed and directories are synchronized on supported systems. Hardware and filesystem durability guarantees vary.

Early preview histories contain no independent manifest checksums. Some earlier builds also lack a recorded boundary between legacy manifests and newer checksums. The first upgrade infers that boundary from existing checksum records. A missing initial checksum in an older file may be indistinguishable from a genuine legacy checkpoint. Retain the original backup and inspect `legacy_manifests` in `verify --json` when upgrading.

## Storage and retention

| Operating system | Default parent |
| --- | --- |
| Windows | `%LOCALAPPDATA%\undocore` |
| Linux | `$XDG_STATE_HOME/undocore` or `~/.local/state/undocore` |

Set `UNDOCORE_HOME` to choose a separate private parent outside your project. Absolute project paths determine history folders. Worktrees at different paths have separate histories. Branches sharing a folder share one history. Back up before moving a project. Restore the needed snapshots from the backup or move the project back to access the original history.

On Linux, opening a working history restricts its project directory to `0700` and `history.db` to `0600`. Use a directory and database owned by your account. UndoCore leaves permissions on the parent and standalone backups alone. On Windows, choose a private folder with appropriate access permissions.

Earlier preview histories can still be stored in their original location. Check `undocore status` to see the active directory.

Repeated file contents are compressed and stored once. Each checkpoint still contains a full file manifest. No automatic deletion occurs. To retire a history, stop recording, confirm the project-specific folder with `status`, export and verify a backup, and retain it somewhere separate before removing any local history you no longer need.

## Limiting history growth

Set `UNDOCORE_MAX_HISTORY_MIB` before starting UndoCore. For example, in PowerShell run
`$env:UNDOCORE_MAX_HISTORY_MIB = "2048"` then launch UndoCore from that shell.
On Linux use `export UNDOCORE_MAX_HISTORY_MIB=2048`. Set it for each
process that writes history, including agent clients, and restart existing watchers.

The optional limit is 1 to 1048576 MiB per SQLite database. Existing larger files
keep their current size. SQLite can reuse free pages. Writes that need more space
fail with `database or disk is full`. Check free disk space, increase the limit
or unset it, restart and capture again. A failed write does not save the new edit.
UndoCore never prunes checkpoints automatically. Journals, temporary workspaces,
backups and reports use additional space.

UndoCore validates the limit before creating a history. If you entered an
invalid value, correct or unset it, restart the process and reopen the project.

If an earlier build left an empty database **during the very first setup of a new
project**, first correct the setting and confirm that there have never been
saved checkpoints for this project. Review the file list with `undocore init
--dry-run` in the Git root and run `undocore init` to create the baseline.
For a plain folder, add `--plain` to both commands. If you expected earlier
history, keep the original files intact and check an independent backup
with `undocore verify --backup` before attempting recovery.
