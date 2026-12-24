# Your files, your tests and private reports

## How to report a security concern

On GitHub, open **Security and quality** and choose **Report a vulnerability** if it's available. [GitHub explains how private reports work](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/report-privately). If you don't see the button, ask for a private contact method in a public issue. Keep the details private.

In your private report, tell us which version of UndoCore and which operating system you used, what you expected and what happened. A small example with made-up data helps. Please leave out credentials, private code, real history databases, full logs and project reports.

## Before you save a checkpoint

Run `undocore init --dry-run` in your project. Outside Git, use `undocore init --plain --dry-run`. Read the file list. Add project-specific exclusions to `.undocoreignore` and check again before running `init` without `--dry-run`.

Git projects can include both tracked files and untracked files that Git doesn't ignore. Adding a tracked file to `.gitignore` alone won't exclude it. Plain folders don't use Git's ignore rules. UndoCore skips some common filenames by default. See [which files it saves](docs/reference.md#choosing-files).

On Windows, exclusion patterns ignore letter case. On Linux, case matters. Git file selection uses the normal configuration files and ignores temporary `GIT_*` environment overrides. If you normally select a different global configuration through the environment, check the preview carefully and put private paths in `.undocoreignore`.

**Exclusions only affect future saves.** Adding an exclusion today leaves old checkpoints, backups and reports intact.

## What a file can reveal

| File | What someone who opens it could see |
| --- | --- |
| History database or backup | Captured files, pinned tests, paths, commands and arguments, results and test output |
| Full HTML report | Source changes, paths, labels, commands and logs |
| Summary HTML report | Checkpoint counts, dates, results and durations |

On Linux, UndoCore sets the project history folder to `0700` and its database to `0600` when opening them for recording, including older histories. It leaves your chosen parent directory and standalone backups alone. On Windows, UndoCore creates the project history folder and database with access for your account and SYSTEM. It checks ownership and reapplies private access to older histories when needed. If it can't confirm those permissions, choose a private local filesystem that supports Windows access controls. Keep the parent directory private too.

Run `undocore status` to find your history. Standard mode stores readable data. [Protected mode](CLI.md#protected-mode) uses SQLCipher for databases, Fernet for reports and Ed25519 signatures for encrypted backups. The key file contains separate keys for each purpose. Keep it private and back it up separately. Encryption leaves the working project, temporary test copies, recovered files, decrypted HTML and previous exports readable. It cannot protect you from someone who can use your account or key. To share a smaller report, run `undocore report --summary --out ../summary.html` and read it before sending it. For a public example, use the [sample game](docs/UndoCore-Demo.html).

## What can run on your computer?

**Tests.** Local tests run as you in a temporary project copy with a temporary profile and a limited environment. They can still read files outside the copy and use the network. A temporary folder doesn't isolate a process. [Container tests](CLI.md#running-tests) use a local image identified by digest, turn off external networking and mount only the temporary project copy from UndoCore. Use a trusted image and Docker installation.

**Automatic checks.** Choose **Watch edits** to record changes without testing. **Watch + test** asks before running the command now and after subsequent saves. The CLI requires `--allow-host-tests` for automatic tests outside Docker. Stop it before bringing in code you haven't reviewed.

**Optional coding clients.** New project hooks save the absolute path to UndoCore. Review the path with `undocore agent status` and check who can change that installation. The path can contain your username. Keep project hook files local and out of Git. If the program moves, remove and reinstall its hooks. Older hooks may still use PATH. Hooks save checkpoints. They don't start your tests. Review the commands and approval prompts. A launcher starts the client with your usual permissions. It keeps profile, proxy and selected client settings and drops unrelated variables. It doesn't pass API key variables or a custom UndoCore key path. The client's own settings govern its network use and data handling.

## Before you use a recovered copy

Use `verify --backup FILE --require-signed` and `recover ID --backup FILE --require-signed --to NEW_FOLDER` for protected backups. UndoCore checks the signature against your local key. This confirms that a holder of that key signed the file. It cannot identify a particular person or establish which backup is newest. Older unsigned backups only have consistency checks.

Recovery reserves a private destination, holds the directories open during file creation and reads the results back before reporting success. Use a folder under your control and inspect files before running them.
