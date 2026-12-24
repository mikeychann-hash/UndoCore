# UndoCore on the command line

Start with `undocore tui --demo` if you've already installed UndoCore. You'll get a small game with a broken test and seven saved versions to explore. Press **Tab** to read the failure, **R** then **Y** to recover the last pass, and **Q** to quit.

## Run it from the ZIP

Extract **UndoCore-0.1.0.zip**. You need Python 3.10 or newer, Git for Git projects and Tk for the desktop app. The terminal works without Tk.

- **Windows** — Double-click **UndoCore Terminal.cmd** for the demo. You can also drag a project folder onto it once you've run `init`. Double-click **UndoCore.cmd** for the desktop.
- **Linux** — From the extracted folder, run `python3 UndoCore.pyz tui --demo` or `python3 UndoCore.pyz ui --demo`.

For any example below, you can replace `undocore` with `py -3 UndoCore.pyz` on Windows or `python3 UndoCore.pyz` on Linux. Use the full path to `UndoCore.pyz` when working in a different folder. Run `undocore --help` to see all commands.

## Install the shorter command offline

The full ZIP includes a wheel. Open a terminal in the extracted UndoCore folder. These commands put the app in its own Python environment and make `undocore` available in your current terminal.

**Windows PowerShell**

```powershell
py -3 -m venv "$env:LOCALAPPDATA\UndoCore\venv"
& "$env:LOCALAPPDATA\UndoCore\venv\Scripts\python.exe" -m pip install --no-index --no-deps .\undocore-0.1.0-py3-none-any.whl
$env:Path = "$env:LOCALAPPDATA\UndoCore\venv\Scripts;$env:Path"
undocore --version
```

**Linux**

```sh
python3 -m venv "$HOME/.local/share/undocore/venv"
"$HOME/.local/share/undocore/venv/bin/python" -m pip install --no-index --no-deps ./undocore-0.1.0-py3-none-any.whl
export PATH="$HOME/.local/share/undocore/venv/bin:$PATH"
undocore --version
```

Repeat the PATH line in a new terminal. If your tests need packages from a different Python environment, give UndoCore the path to that interpreter when you run them.

## Protected mode

Choose this before saving your first checkpoint if you want encryption. The offline install above uses standard Python and saves unencrypted history by default. For protected mode, stay in the extracted folder and use the same Python environment as the installed command. The next step downloads the pinned binary packages.

```sh
python -m pip install --require-hashes --only-binary=:all: -r .github/ci/protected.txt
undocore keygen
```

Keep a private copy of the key somewhere separate from your backups. By default it's in `.undocore-keys/v1.key` in your home folder. To choose another location, set `UNDOCORE_KEY_FILE` to an absolute path ending in `.key` in an existing private folder outside the project. Use that setting every time you open this history. **If you lose the key, UndoCore can't recover your protected files.** Anyone with a copy can read them and sign backups.

In your project, run the preview first. Add `--plain` to both `init` commands outside Git. That flag controls file selection and works with encryption.

```sh
undocore init --dry-run
undocore init --protected
undocore status
```

You can also select **Encrypt this history** in the desktop preview. Set `UNDOCORE_PROTECT=1` to request encryption whenever you initialize a real project. Existing protected histories reopen with the key. The built-in game uses sample data and produces a regular HTML demo.

A protected history automatically produces encrypted backups and reports. Keep the `.db` and `.db.sig` files together. Use `--require-signed` to refuse unsigned backups.

```sh
undocore backup ../saved.db
undocore verify --backup ../saved.db --require-signed
undocore recover 1 --backup ../saved.db --require-signed --to ../restored
undocore report --out ../timeline.uc
undocore open-report ../timeline.uc --out ../review.html
```

The recovered files and decrypted HTML are readable copies. Choose private destinations. For protected reports use `open-report` in place of `report --open`.

Already have an unencrypted history? Use `undocore backup --protected ../saved.db` or `undocore report --protected --out ../timeline.uc` to protect a new export. The originals stay unchanged. To start fresh with encrypted history, verify your backup, stop your watchers, set `UNDOCORE_HOME` to a new private directory outside the project and run `init --protected` there using the same project folder. Keep that setting when you restart your watchers.

## Start recording edits

Change to your project folder, or put `-C "path to project"` before the command. First, see which files UndoCore would save.

```sh
undocore init --dry-run
```

Add private or generated files to `.undocoreignore`, then preview again. Outside Git, add `--plain` to both `init` commands. New exclusions leave earlier checkpoints intact.

```sh
undocore init
undocore status
undocore save "Before changing the gate"
undocore watch
```

`init` saves the first checkpoint. If you haven't edited anything yet, `save` reuses that checkpoint. Leave `watch` running while you work, then press **Ctrl+C** to stop. You can also save by hand whenever you reach a point you'd like to revisit.

Use `undocore history -n 10` to see recent edits. Run `undocore ui` to browse them on the desktop or `undocore tui` to stay in your terminal. See the [keyboard shortcuts](terminal.md).

## Test older code with a new test

Suppose you added `test_gate.py` after you noticed a bug. Use `--overlay` to put today's test in each temporary copy, even if that file didn't exist when you made the checkpoint. `@python` runs it with the interpreter that runs UndoCore.

```sh
undocore replay --overlay test_gate.py -- "@python" test_gate.py
undocore report --open
```

## Running tests

Local tests use a temporary home folder and a limited set of environment variables. They still run as you and can access your files and network. Only use trusted code. A full report can include code and test output. [Read about data handling](SECURITY.md) before sharing one.

`undocore watch` alone records edits. For automatic local tests, explicitly allow them for this session with `undocore watch --allow-host-tests -- "@python" test_gate.py`. The desktop asks for confirmation each time you start **Watch + test**.

For container tests, use a local Docker engine with Linux containers. Choose a trusted image with your tools installed, pull it yourself and set `UNDOCORE_TEST_IMAGE` to its full name and digest, such as `registry.example/team/tests@sha256:…` with all 64 hex digits. Use a location Docker can mount. Run `undocore demo` to check that Python and file access work before using it with real projects.

In this mode, `@python` means `python3` inside the container. The test gets the temporary project copy at `/work`, a temporary `/tmp`, a read-only container filesystem and no external network. UndoCore won't pull an image or retry a failed container test on the host. Remove the setting to return to local testing. This setting applies to tests only.

## Recover a copy

In the demo, the test passed at checkpoint 4 and failed at 5. Substitute the numbers from your own report.

```sh
undocore diff 4 5
undocore recover 4
```

To pick the latest pass in a particular run, use the **run number** after `--last-pass`. For example, these commands open the report for run 1 and recover its last pass.

```sh
undocore report --run 1 --open
undocore recover --last-pass 1 --to ../working-copy
```

Recovery creates a new folder and verifies the saved files. Your working folder stays intact. You'll need to supply any excluded dependencies yourself. Git metadata and tests added only for replay stay out of the copy.

## Keep a backup

```sh
undocore backup ../history.db
undocore verify --backup ../history.db
```

Pick an unused filename outside the project. Only recover from backups you trust. An unsigned backup can only be checked for internal consistency. Use [protected mode](#protected-mode) to verify a signature made with your key. Keep all backups private. `UNDOCORE_HOME` selects where histories live and `UNDOCORE_MAX_HISTORY_MIB` sets a size limit. Each demo gets its own project under the history folder.

## Optional coding clients

Try `undocore codex status`, then `undocore codex launch -- --version` to check the launcher without starting a model session. Run `undocore codex launch` when you're ready to use your account and quota. For Claude Code, substitute `claude` for `codex`.

The launcher works on its own. If you'd like checkpoints when you start the client directly, see [project hooks](docs/integrations.md). They're in beta. Run `undocore codex status` and review the executable and any permission warnings. Preview the exact commands with `undocore codex config` before using `undocore codex install`. New hooks store the absolute path to UndoCore. Keep that file local. Restart the client and review `/hooks`. An installed file alone doesn't tell you whether the client ran the hook. `undocore codex remove` only removes unchanged hooks installed by UndoCore. Earlier hooks still need their original command on the client's PATH.

## Scripting

- `check` and `replay` return `0` for a pass, `1` for a test failure and `2` for errors or inconclusive results. An interruption returns `130`.
- Use `--json` with `init`, `save`, `status`, `history`, `diff`, `check`, `replay`, `recover`, `verify`, `backup` or client status. `undocore agent status --json` covers both clients.
- The aliases `snap`, `log`, `restore`, `timeline` and `dashboard` still work. See the [command reference](docs/reference.md) for all options.
