# What's new in UndoCore

## v0.1.0

This is the first public release of UndoCore for Windows and Linux.

- Save edits between commits and replay the same test across earlier checkpoints. Compare the last pass with the first failure, then recover a file or a whole checkpoint in a new folder.
- Explore the seven-checkpoint game in the desktop app, terminal or offline HTML report. The full download includes the portable app, Windows launchers, Python wheel and source.
- Start Codex or Claude Code with a watcher, or try the optional project hooks in beta. The bundled client checker asks before it starts a signed-in session for each client.

### Before you start

- File exclusions ignore case on Windows. Git file selection reads your usual config files and skips temporary Git environment overrides. Review `undocore init --dry-run` after upgrading.
- Windows and Linux set private access on project histories. Recovery keeps directories open as files are created. [Protected mode](CLI.md#protected-mode) adds encrypted history and reports plus signed, encrypted backups.
- Local tests get a temporary profile and limited environment. Automatic local tests need approval. You can run tests in Docker with networking disabled.
- New client hooks use a full executable path. Review it before installing. The offline report now allows its specific script and stylesheet by hash.

### Coming from a preview?

Keep your project in the same folder. UndoCore recognizes earlier histories and exclusion rules. Existing hooks keep their original commands and installation records. New hooks call `undocore`.

Use `save`, `history -n 10` and `recover`, or keep using `snap`, `log` and `restore`. You can now read recent history without loading every checkpoint. Run `undocore ui` for the desktop and `undocore tui` for the terminal.
