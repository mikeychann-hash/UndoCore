# UndoCore

You notice a bug halfway through a change. Your last commit was hours ago, but UndoCore has been saving checkpoints as you work. Write a test now, run it against the earlier checkpoints and compare the last pass with the first failure. You can recover one file or the whole checkpoint in a new folder.

## Try the sample game

Run `undocore tui --demo` with Python 3.10 or newer. At checkpoint 5, a pilot with exactly ten stars can't open a gate that costs ten. Press **Tab** to see the failure, **R** then **Y** to recover checkpoint 4 and **Q** to quit.

Prefer the desktop? Run `undocore ui --demo` with Tk and choose **Recover #4**. To explore the same example in your browser, run `undocore demo --open`. The HTML report works offline.

## Record a Git project

Run `undocore init --dry-run` in the project folder. Review what would be saved and add exclusions to `.undocoreignore` before recording.

```sh
undocore init
undocore watch
```

Edit the project, then press **Ctrl+C** to stop watching. If you've written a new test called `test_gate.py`, copy it into every temporary replay with `--overlay`.

```sh
undocore replay --overlay test_gate.py -- "@python" test_gate.py
undocore report --open
```

Use your own checkpoint numbers with `undocore diff 4 5` or `undocore recover 4`. Recovery leaves the working folder alone. Use `undocore --help` for more commands.

Local tests can use your files and network. Only run code you trust. The default history, backups and reports can contain readable code, arguments and logs. See [protected mode](../CLI.md#protected-mode) for encryption and signed backups.

## Optional integrations

Launch your installed client with `undocore agent launch codex` or `undocore agent launch claude`. Each client uses its usual account and permissions. To preview the optional beta hooks, run `undocore agent config codex` or `undocore agent config claude`.

[MIT license](../LICENSE)
