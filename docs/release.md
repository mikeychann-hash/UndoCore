# How to prepare a release

Test the exact ZIP you plan to share. Start with the unit tests and the packaged demo, then check the desktop, browser reports and client integrations below.

Build and test jobs have read-only repository permissions. The separate attestation job can request an identity token and write attestations only on version tag pushes. It downloads the checked artifacts without checking out or executing the project. Publishing a release, pushing a tag and uploading to a Python index are separate steps.

## Desktop and client checks

Use Python 3.10 or newer with Tk, Git and Node.js. From the release or source folder run `python scripts/check_local.py` or double-click **UndoCore-Check.cmd** on Windows. This offline check runs the suite, report logic, native desktop checks and portable demo. In the sample game, checkpoints 5 through 7 should fail. That’s the bug the demo is meant to find. The command returns a nonzero exit status on a missing prerequisite or unsuccessful check.

The first check edits a temporary file, reports the metadata fields that differ between the path and the open handle and verifies the bytes read by UndoCore. A difference alone is informational. Run just that check with `python tests/windows_check.py --probe`. If it fails, diagnose capture before interpreting failures in tests that require checkpoints.

The Windows launcher runs `python scripts/check_local.py --extended --report`. Use `UndoCore-Check.cmd --no-pause` in a Command Prompt to return immediately after the checks finish. Keep the release ZIP contents together. Extended mode exercises the Windows batch launcher in a temporary path with spaces, checks the packaged archive and installs the bundled wheel into a temporary environment with package indexes disabled. It tests all eight handlers, checks each available client independently and uses any installed Playwright engines. It does not install browsers, clients or system packages.

The local report is a new `UndoCore-Check-*.txt` next to the launcher, or in the system temp directory if the folder is read-only. The terminal prints the exact path. Review the file before sharing it. Diagnostic output may contain local paths. A report without a final `RESULT` line is incomplete. A failure returns a nonzero exit code. `PARTIAL` means the selected checks succeeded and some checks were unavailable. This returns zero so missing optional software can be reviewed separately. Review individual skipped tests as well. Keep the local results separate from the hosted workflow results.

The Windows CI job stages and extracts a full distribution and runs `python tests/windows_check.py --packaged windows-stage`. It requires all thirteen core checks, including the terminal dashboard, both desktop checks, recovery through the Windows launcher and bundled archive, offline wheel installation and synthetic events. It checks the saved report because the interactive checker can return zero when optional software is missing. The browser and client jobs independently require their respective tools. The Windows staging build is separate from the final Linux package. Confirm the exact candidate ZIP locally before publication.

Use `--no-desktop` for a terminal-only environment. On Linux with Xvfb, run `xvfb-run -a -s "-screen 0 1600x1000x24" python scripts/check_local.py`. The individual test commands below can be run separately. The headless controller uses simulated widgets. The final two commands require a real Tk display.

```sh
python -m unittest discover -s tests -v
python tests/headless_desktop.py
python tests/desktop_check.py
python tests/native_check.py
```

With UndoCore and both clients installed on PATH, run `python tests/clients_check.py`. This verifies native Codex hook discovery and removal through the local app server, tests the generated event commands against synthetic payloads and calls the actual client launchers with `--version` in temporary profiles. Use `--skip-claude` or `--skip-codex` to omit one launcher. Use `--handlers-only` to run both sets of generated commands without either CLI. The combined local checker accepts `--clients` or `--codex-only` for these additional checks. CI requires both clients. No model credentials belong in CI.

Keep the hooks labeled beta until you’ve checked each client in a trusted temporary project. Follow the [integration guide](integrations.md) to install and review the hooks. With all other watchers stopped, make an approved edit through the client, verify a labeled checkpoint from the event, inspect the saved contents and remove the hooks. Run the launcher separately and verify the session exit capture. Record the client version and OS. Live sessions may use network access and incur charges.

## Protection checks

In a fresh environment, install `.github/ci/protected.txt` with `python -m pip install --require-hashes --only-binary=:all: -r .github/ci/protected.txt` before running the suite. The Windows and Linux test matrix includes these checks. The Linux Python 3.13 job also runs the sample replay through Docker with external networking disabled.

## Browser checks

In a development environment with Playwright installed, install the three browser engines and run the local-file checks.

```sh
python -m pip install --require-hashes --only-binary=:all: -r .github/ci/browser.txt
python -m playwright install chromium webkit firefox
python tests/browser_check.py chromium
python tests/browser_check.py webkit
python tests/browser_check.py firefox
```

Each test loads a real demo, a summary and a multi-run report at 1366, 390 and 320 pixels wide and checks navigation, overflow, the code diff, the error log and recovery instructions.

## Build

Use a clean checkout and a fresh Python environment. For the Linux packaging job, use Python 3.13 and `python -m pip install --require-hashes --only-binary=:all: -r .github/ci/publish.txt`. For a local build without Twine, use `.github/ci/build.txt`. The release script uses a temporary staging directory, constructs distributions, runs the portable demo and installs the wheel offline into a temporary directory. The target folder must be new.

```sh
python scripts/release.py --tag v0.1.0 --output artifacts
python -m twine check --strict artifacts/*.whl artifacts/*.tar.gz
```

On Windows Command Prompt, supply the two literal package filenames in place of shell wildcards. Use **UndoCore-0.1.0.zip** for the main download. It includes the wheel, portable app and source. For the first GitHub commit, extract **UndoCore-0.1.0-source.zip** and put the contents of its UndoCore folder at the repository root. Include the dotfiles and `.github`. Verify the generated SHA256SUMS.txt in the artifacts folder. Do not assume separate wheel or source distribution builds are byte-identical.

## Updating the CI tools

The workflow installs Python tools from hashed requirement files and the two clients from an npm lockfile in `.github/ci`. The base app uses the standard library. Protected mode requires the optional packages listed in `protected.in`. To refresh the tool versions, edit the matching `.in` files and `package.json` there. From that directory on Linux, use the following commands with the corresponding Python interpreters installed.

```sh
uv pip compile protected.in --universal --python-version 3.10 --no-header --generate-hashes -o protected.txt
uv pip compile build.in --python 3.10 --no-header --generate-hashes -o build.txt
uv pip compile browser.in --python 3.13 --no-header --generate-hashes -o browser.txt
uv pip compile publish.in --python 3.13 --no-header --generate-hashes -o publish.txt
npm install --package-lock-only --ignore-scripts --no-audit --no-fund
```

The workflow targets Ubuntu 24.04 and Windows 2025. GitHub still updates those images. The Linux desktop job uses the runner's display tools. Browser tests use a [Playwright image](https://playwright.dev/python/docs/docker) pinned by its Linux x86-64 digest. Update both workflow references and the browser lock together. CI installs no browser or operating system packages at runtime.

## Verify the release build

After a `v0.1.0` tag push, wait for the separate `attest` job. Use the exact downloads from that workflow, including `SHA256SUMS.txt`. In the download directory, replace `OWNER/REPO` with the repository name and run the following for each file.

```sh
gh attestation verify UndoCore-0.1.0.zip --repo OWNER/REPO --source-ref refs/tags/v0.1.0
```

Check the reported commit against the intended tag. [GitHub artifact attestations](https://docs.github.com/en/actions/how-tos/secure-your-work/use-artifact-attestations/use-artifact-attestations) apply to the tagged build. A local rebuild can have different hashes. Local checksums alone can't tell you who published a file.

## Before a public release

1. Review the MIT attribution, project name and desired visibility. Check the name separately on any intended package registry.
2. Confirm the full operating system, desktop, client and browser matrix passed for the exact revision. Review skipped tests and inspect all three report sizes.
3. Verify the Windows launchers from an extracted ZIP, including a path containing spaces, and run a recovery exercise on a disposable project.
4. Attach the tested artifacts and checksum file to a candidate release. Avoid rebuilding after the checks. Treat release candidates as prereleases.
5. For a stable version, update the package and CLI versions together, adjust install paths, release notes and documentation, and rerun all checks.
