# Check your copy of UndoCore 0.1.0

## Before you extract the ZIP

Download `SHA256SUMS.txt` and `UndoCore-0.1.0.zip` from the same release. In PowerShell, run these commands and compare the two long strings. Uppercase and lowercase letters mean the same thing here.

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath .\UndoCore-0.1.0.zip
Select-String -SimpleMatch "  UndoCore-0.1.0.zip" -Path .\SHA256SUMS.txt
```

On Linux, run `sha256sum UndoCore-0.1.0.zip` and compare it with the ZIP's entry in `SHA256SUMS.txt`. If they differ, stop and check your download. A match tells you the file agrees with the list. It can't tell you who published it. For a tagged build, [verify the GitHub attestation](release.md#verify-the-release-build) against the expected repository and tag as well.

## Run the local checks

Extract the whole folder and leave the files together. The full desktop check needs Git, Node.js and Python with Tk. UndoCore runs the checks in temporary projects.

- **Windows** — Double-click **UndoCore-Check.cmd**.
- **Linux** — Run `python3 scripts/check_local.py --extended --report` from the extracted folder.

Open the report at the path the checker prints. Check the version and the last `RESULT` line. If the line is missing, the run didn't finish. If you see `PARTIAL`, look for `UNAVAILABLE` to find out what the checker skipped. For example, the Windows launcher only runs on Windows.

**Three failures in the game are intentional.** Checkpoints 5, 6 and 7 have a bug. The demo succeeds when it finds that change and recovers checkpoint 4.

## Try recovery yourself

Open the desktop or terminal demo. Checkpoint 5 should be selected. In the terminal, press **Tab** to read the failed test, **R** then **Y** to recover and **Q** to see the path. On the desktop, click **Recover #4** and **Open recovery**. In `gate.py`, check that the copy uses `>=` while the original still uses `>`.

## Optional client checks

Use **UndoCore-Clients.cmd** or `python3 scripts/check_clients.py --guided`. Press **Enter** at the live prompts to stay offline. Skipping the signed-in sessions gives an `INCOMPLETE` result. Each client can send data to its provider and use paid quota if you continue.

The offline checks cover simulated events and available launchers. A signed-in edit needs a separate check for each client. Follow the [client instructions](../START-HERE.txt) to check the edit, hook removal and launcher separately. If the launcher saved the final version during editing, the checkpoint may still say **Editing**. Identical consecutive saves share one checkpoint.

For maintainers, the [release checklist](release.md) separates local checks, Windows launchers, live sessions and hosted builds. The supported platforms for this release are Windows and Linux.
