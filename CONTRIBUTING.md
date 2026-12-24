# Contributing

If you're fixing a bug, start with the smallest example that shows it. The bundled game is a good place to try changes to replay or recovery. For anything else, use a temporary project with made-up data.

## Run the tests

You'll need Python 3.10 or newer, Git and Node.js. From the project root, run

```sh
python -m unittest discover -s tests -v
python scripts/build_portable.py
python UndoCore.pyz demo
node tests/viewer.cjs docs/UndoCore-Demo.html
```

To run the combined local checks with a graphical desktop, use `python scripts/check_local.py`. For desktop changes run `python tests/desktop_check.py` on a graphical desktop. You can also run `python tests/headless_desktop.py` with a Tcl interpreter to check the controller without rendering. For client changes, run the installed-client verification in [release checks](docs/release.md).

If you change the HTML report, generate a fresh demo and check it at 320, 390 and 1366 pixels wide. See [release checks](docs/release.md) for browser commands. When modifying the shipped example, replace the file in `docs` with a report from the bundled synthetic demo only.

## Where to make a change

| Component | Responsibility |
| --- | --- |
| `undocore/storage.py` | File selection, stable reads, content storage, comparisons and recovery |
| `undocore/replay.py` | Temporary trees, pinned files, test subprocesses and the watcher |
| `undocore/desktop.py` and `live.py` | Native Tk window, background tasks and read-only timeline queries |
| `undocore/integrations.py` | Client launchers, local event handlers and project configuration |
| `undocore/recovery.py` | Run-scoped recovery and read-back verification |
| `undocore/health.py` | Working tree comparisons and history verification |
| `undocore/report.py` and `viewer.html` | Offline data export and report controls |
| `undocore/__main__.py` | CLI parsing, exit codes and command dispatch |
| `scripts/release.py` | Explicit distribution file list and build checks |

## Before opening a pull request

- For changes to capture, replay or recovery, add a test that checks the original files stay intact. For storage changes, test the upgrade from an earlier history.
- If a new file needs to ship, add it to `scripts/release.py` and `MANIFEST.in`.
- Keep the basic app runnable with standard Python. Keep protected-mode dependencies optional and update their hashes and tests together. Keep commands offline unless the user starts a test or coding client that uses the network.
- Tell us what you tried and which checks you couldn't run.
