# Connect Codex or Claude Code

If you want to save edits during one coding session, start with the **launcher**. It watches the project while your usual client runs. You can try it without changing client settings.

If you usually start the client directly, **project hooks** can save checkpoints before and after selected actions. These hooks are in beta. Both options write to the same history you see in the desktop app.

UndoCore never signs in for you. The launcher passes your profile, proxy and selected client settings. It omits unrelated variables, including API keys and custom UndoCore key paths. If you use a custom key location, keep the launcher watcher running and check hook delivery separately. The client needs the same key location for its hooks. The selected client uses its usual account, permissions, network and billing settings. Review the project's file selection before recording.

## Upgrading from earlier builds

UndoCore recognizes existing checkpoint histories and exclusions. It treats hooks created with a different command as custom configuration. Keep the old command available or remove the original unmodified hook through the original client integration before installing the new one. Review the commands and client permissions again. Never discard a shared settings file.

## Try it in a temporary project

The full release includes **UndoCore-Clients.cmd** on Windows. On Linux, use `python3 scripts/check_clients.py --guided`. This starts with offline checks. Live sessions are optional and use your own account. Use [the local checklist](../START-HERE.txt) to test an actual edit in a temporary project and recover it from a backup. Project hooks remain in beta. No live checks run automatically.

## Set up your project

Start in the project folder. Pause after the first command to check the file list. Add any exclusions to `.undocoreignore` and preview again before saving.

```sh
undocore init --dry-run
undocore init
undocore agent status
```

Outside Git, add `--plain` to both init commands. Each Git worktree has a separate history. Run the launcher from the project you intend to edit.

### Save edits while your client runs

Choose one of these commands.

```sh
undocore agent launch codex
undocore agent launch claude
```

The launcher resolves `codex` or `claude` from your PATH, captures the workspace, starts a watcher, and runs the native client in the project root with your terminal attached. It attempts another capture when the foreground process exits. It never writes either client's preferences. Launching also works from a source checkout or portable archive, for example `python UndoCore.pyz -C ../project agent launch codex`.

Append a literal `--` to forward arguments. The following commands ask only for client versions.

```sh
undocore agent launch codex -- --version
undocore agent launch claude -- --version
```

Use an interactive prompt for sensitive text. On Windows, batch launchers reject shell metacharacters in forwarded arguments. Use a native executable or enter the prompt interactively. Keep the client in the selected workspace. If you direct it to another folder, start a second UndoCore instance for that folder. A detached process can outlive the watcher.

UndoCore writes launcher messages to stderr and leaves client stdout connected. The client exit status is preserved on normal exit. A watcher failure after an otherwise successful session returns 2. Inspect `undocore status` and use `undocore snap` if an edit still needs recording.

## Add native event hooks

Install UndoCore and put it on PATH in the terminal where you set up hooks. Run `undocore agent status` first. Check the full path and any permission warnings. New hooks use that exact executable, even when the client starts with a different PATH.

On Linux, UndoCore warns if another account owns the executable or its directory. It won't install hooks if the file or directory allows group or public writes. On Windows, it checks ownership and common broad write grants on the executable and folder. These checks are advisory and don't calculate every account's access. If the check is unavailable, review the permissions yourself.

The hook file contains a machine-specific path that might include your username. Keep it out of commits. If you move the installation, remove the hooks and reinstall them from the new location. Earlier hooks that use PATH remain unchanged until you remove them.

| Local client | File created in your project | Tool matcher |
| --- | --- | --- |
| Codex | `.codex/hooks.json` | apply_patch, Edit, Write, Bash |
| Claude Code | `.claude/settings.local.json` | Edit, Write, MultiEdit, NotebookEdit, Bash, PowerShell |

Preview the exact configuration, then install it for your client.

```sh
undocore agent config codex
undocore agent install codex
```

Or for Claude Code

```sh
undocore agent config claude
undocore agent install claude
```

Restart the client in the project. Inspect the definitions in `/hooks` and complete the client's normal review process. Codex requires trust for the project and the exact local hook definition. Claude Code settings or organizational policies may restrict project hooks. Use a Claude Code version that supports [direct command arguments](https://code.claude.com/docs/en/hooks) and `onFailure: continue`. The Windows Codex command uses the default command shell. Check the command in your client if you use a custom shell.

UndoCore creates only a missing project file and a local receipt in its history folder. It never overwrites or merges existing settings. If you already have a configuration, use `agent config` to review the proposed event groups. Merge only the desired entries manually and keep any other hooks. Manually merged files remain marked **custom**. Review your Git status before committing. A project hook file can be visible to Git, including a local settings file created outside the client.

### What does a checkpoint label mean?

The fixed hook commands request a snapshot at session start, before and after a matched tool call, and at turn end. A changed workspace receives a label such as `Claude Code · PostToolUse` or `Codex · Stop`. Each request reads the actual working directory and looks for an initialized UndoCore project. A missing project results in a warning rather than initialization.

The handler discards standard input without interpreting client JSON. It does not save supplied prompts, transcripts, tool arguments or command results. Your own project files may contain similar data. Normal UndoCore file selection still applies. The handler emits no model context, approval or blocking decision. Its configured timeout is 30 seconds.

If two saves have identical files, they share a checkpoint. When you run the watcher and hooks together, whichever saves first supplies the label. A label tells you what triggered the save. It can’t tell you who wrote each line. For large repositories or edits through tools outside the matchers, use the launcher or dashboard watcher.

### Check and remove

```sh
undocore agent status --json
undocore log
undocore agent remove codex
undocore agent remove claude
```

Status reports client availability separately from the local hook files. In JSON, `hook_command` is the candidate found today, `installed_command` is the path saved with the hook, and `hook_warning` explains any permission or compatibility concern. A missing saved path on an older installation means it still uses PATH.

| Hook status | Meaning |
| --- | --- |
| `missing` | No configuration exists. Installation can create one. |
| `installed` | The file matches an UndoCore template and its local installation receipt. |
| `custom` | A configuration already exists without a matching receipt or its contents have changed. Review it manually. |
| `unavailable` | Check permissions, linked paths and the local installation receipt. The CLI installation command reports the affected path. |

An `installed` result tells you the file is in place. Check the client to see whether it accepted the hook and ran it. UndoCore only removes a file when its contents and installation record still match. It leaves edited and shared files alone. Restart the client after removal.

### Try a hook without starting a client

Change one included file in a temporary project where you’ve run `undocore init`. On Linux, you can simulate a Codex event with these commands.

```sh
printf '{}' | undocore agent hook codex PostToolUse
undocore log
```

On Windows Command Prompt, run

```bat
echo {} | undocore agent hook claude PostToolUse
undocore log
```

Look for the new checkpoint. These tests verify the handler independently of the client. For an end-to-end check, start the actual reviewed client in the disposable project, make a permitted edit through it and inspect the new entry. Real model sessions may incur charges and send content according to the client's settings.

### Check the installed clients without a model session

From the UndoCore source checkout, with UndoCore and both client CLIs installed on PATH, run

```sh
python tests/clients_check.py
```

The script creates an isolated history and temporary client profiles. It marks only the disposable example project as trusted in its temporary Codex profile. It asks the real Codex app server over standard input and output to list the project hooks before and after removal. It checks the event names, commands, matchers and timeouts without approving any hooks.

The script also invokes all eight generated handlers with synthetic JSON, checks the resulting history and launches both clients with `--version`. Pass `--skip-claude` when Claude Code is unavailable locally. This skips only the Claude Code version check. The script does not test Claude Code's native discovery or delivery of events during a real coding session.

## Official references

- [Codex hooks and trust review](https://developers.openai.com/codex/hooks)
- [Codex app server and local hook discovery](https://developers.openai.com/codex/app-server)
- [Codex CLI reference](https://developers.openai.com/codex/cli/reference)
- [Claude Code hooks and lifecycle events](https://code.claude.com/docs/en/hooks)
- [Claude Code CLI reference](https://code.claude.com/docs/en/cli-reference)
