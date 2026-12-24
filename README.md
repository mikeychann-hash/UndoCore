# UndoCore

Find the edit that broke a test, even if you wrote the test **after** the bug showed up.

UndoCore saves local checkpoints between commits. You can run a new test against those checkpoints, compare the last pass with the first failure, and recover a working copy in a new folder. Your current edits stay where they are.

**v0.1.0** · Windows and Linux · Python 3.10+ · [MIT](LICENSE)

![The gate test passes at checkpoint 4 and fails at 5 when the equals sign disappears.](docs/replay.svg)

## Try it on a small game

A gate costs ten stars. Your pilot has exactly ten, but the gate stays locked. There are seven checkpoints and the test came later. Which edit broke it?

Download **UndoCore-0.1.0.zip** from the release assets and extract the whole folder. Choose how you want to try it.

| Interface | Windows | Linux |
| --- | --- | --- |
| Desktop | Double-click **UndoCore.cmd** | `python3 UndoCore.pyz ui --demo` |
| Terminal | Double-click **UndoCore Terminal.cmd** | `python3 UndoCore.pyz tui --demo` |
| Browser | Open `docs/UndoCore-Demo.html` | Open `docs/UndoCore-Demo.html` |

The desktop needs Tk. The browser report is a saved example you can read offline. Both apps create a separate sample project, so you can try recovery without opening your own files.

1. Look at **#5**. Someone changed `stars >= cost` to `stars > cost`.
2. Open **Test output** or press **Tab** in the terminal. Now the pilot needs an extra star.
3. Click **Recover #4**, then **Open recovery**. In the terminal, press **R**, then **Y**, and quit with **Q** to see the path. Open `gate.py` in the recovered folder to see the original rule.

### Starting from source?

The source ZIP and Git checkout need one build step for the launchers. From the folder containing this README, run the following commands. On Windows you can use `py -3` in place of `python3`.

```sh
python3 scripts/build_undocore.py
python3 UndoCore.pyz tui --demo
```

## Use your own project

Choose **Open folder** in the desktop app, or [install the command line tool](CLI.md) and start in your project folder. Git projects need Git on your PATH.

```sh
undocore init --dry-run
```

Review the list **before saving anything**. Ignore patterns match regardless of case on Windows. Linux treats uppercase and lowercase as different. Add files you want to skip to [`.undocoreignore`](docs/reference.md#choosing-files) and preview again. Outside Git, add `--plain` to both `init` commands.

```sh
undocore init
undocore watch
```

Work as usual, then press **Ctrl+C** when you want to stop recording. Say you've now written `test_gate.py`. The first command below copies that test into each temporary project so you can run the same check on older code.

```sh
undocore replay --overlay test_gate.py -- "@python" test_gate.py
undocore report --open
```

Use the numbers in your report to [compare and recover files](CLI.md#recover-a-copy). UndoCore can only replay edits it captured. It doesn't rebuild work from before you started recording.

## What stays on disk?

**Before recording private work**, set up [protected mode](CLI.md#protected-mode) to encrypt history and reports and sign encrypted backups. The offline default stores readable data. Full reports can contain code, file paths and test output. Exclusions only affect future checkpoints. [See what UndoCore saves](SECURITY.md).

**Watch edits** only records changes. **Watch + test** asks before running a command after each save. Local tests can use your files and network. Use trusted code or [configure a Docker image](CLI.md#running-tests) for tests with networking disabled.

## Where to go next

- [Desktop guide](docs/desktop.md) · [Keyboard shortcuts](terminal.md) · [Command reference](docs/reference.md)
- [Codex and Claude Code](docs/integrations.md) are optional. Project hooks are in beta. Check the executable path before installing them and keep the hook files local. Each client uses its own account and network settings.
- Coming from a preview? Open the same project folder, run `undocore verify` and save a backup with `undocore backup ../history.db`. Earlier hooks still need their original command.
- [Check your download](docs/verification.md) · [Run the tests](CONTRIBUTING.md) · [Build a release](docs/release.md) · [What's new](CHANGELOG.md)
