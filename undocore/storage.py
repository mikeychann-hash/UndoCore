"""A per-workspace history outside the working tree. Only regular files are saved."""
from __future__ import annotations

import difflib
import errno
import fnmatch
import hashlib
import json
import os
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import zlib
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

# Read pre-release settings and exclusions without moving existing databases.
LEGACY_NAME = "lastgreen"
LEGACY_HOME = LEGACY_NAME.upper() + "_HOME"
LEGACY_LIMIT = LEGACY_NAME.upper() + "_MAX_HISTORY_MIB"

MAX_FILE = 32 * 1024 * 1024
SKIP_DIRS = {".git", ".hg", ".svn", ".undocore", "." + LEGACY_NAME, "node_modules", "__pycache__",
             ".pytest_cache", ".venv", ".tox", ".mypy_cache", ".ruff_cache", ".next",
             ".gradle", ".godot", ".cache", ".idea", ".vs", ".turbo"}
SKIP_NAMES = {".env", ".envrc", ".netrc", ".npmrc", ".pypirc", ".git-credentials",
              "id_rsa", "id_ed25519", "id_ecdsa", "credentials.json", ".ds_store"}
SKIP_ENDINGS = (".pem", ".key", ".p12", ".pfx", ".pyc", ".pyo", ".jks")
_WINDOWS_DEVICES = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    port + number for port in ("COM", "LPT") for number in "123456789¹²³"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS blobs(digest TEXT PRIMARY KEY, compressed BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS points(
    id INTEGER PRIMARY KEY, captured TEXT NOT NULL, label TEXT NOT NULL, manifest TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs(
    id INTEGER PRIMARY KEY, started TEXT NOT NULL, options TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS results(
    run INTEGER REFERENCES runs(id), point INTEGER REFERENCES points(id),
    status TEXT, elapsed REAL, detail TEXT, PRIMARY KEY(run,point)
);
CREATE INDEX IF NOT EXISTS results_by_point ON results(point,run);
CREATE TABLE IF NOT EXISTS pins(
    run INTEGER REFERENCES runs(id), name TEXT NOT NULL,
    digest TEXT NOT NULL REFERENCES blobs(digest), mode INTEGER NOT NULL,
    PRIMARY KEY(run,name)
);
CREATE TABLE IF NOT EXISTS manifests(
    point INTEGER PRIMARY KEY REFERENCES points(id), digest TEXT NOT NULL
);
"""


class Problem(Exception):
    """A user-facing error."""


class Changing(Problem):
    """A concurrent edit needs another capture attempt."""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def home():
    configured = os.environ.get("UNDOCORE_HOME") or os.environ.get(LEGACY_HOME)
    if configured:
        return Path(configured).expanduser().resolve()
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library/Application Support"
    else:
        base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
    return (base / "undocore").resolve()


def location(root):
    key = digest(os.fsencode(os.path.normcase(str(root))))[:24]
    folder = home() / key
    if not (os.environ.get("UNDOCORE_HOME") or os.environ.get(LEGACY_HOME)):
        previous = folder.parent.parent / LEGACY_NAME / key
        if not (folder / "history.db").exists() and (previous / "history.db").is_file():
            folder = previous
    if folder.is_relative_to(root):
        raise Problem("Set UNDOCORE_HOME to a location outside this project.")
    return folder


def project(path, plain=False):
    root = Path(path).expanduser().resolve(strict=True)
    if not root.is_dir() or root == root.parent:
        raise Problem("Choose a project directory below the filesystem root.")
    if plain and any((d / ".git").exists() for d in (root, *root.parents)):
        raise Problem("Inside a Git workspace. Omit --plain to respect Git ignores.")
    for p in (root,) if plain else (root, *root.parents):
        if (p / ".git").exists():
            if p == p.parent:
                raise Problem("Refusing to capture an entire drive.")
            return p, "git"
        if p != p.parent and not home().is_relative_to(p) and (location(p) / "history.db").is_file():
            return p, "plain"
    if plain:
        return root, "plain"
    raise Problem("No Git workspace found. In a trusted source folder use 'undocore init --plain'.")


def linked(st):
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)


_KEY_FIELDS = ("size", "mtime", "device", "inode", "ctime", "mode")


def key_for(st):
    # In-memory only. Keep size first and mode last for the inventory callers.
    return st.st_size, st.st_mtime_ns, st.st_dev, st.st_ino, st.st_ctime_ns, st.st_mode


def excluded(name, patterns):
    if name.casefold() in {".claude/settings.local.json", ".codex/hooks.json"}:
        return True
    parts = PurePosixPath(name).parts
    base = parts[-1].lower()
    if any(p.lower() in SKIP_DIRS for p in parts):
        return True
    if base in SKIP_NAMES or base.startswith(".env.") or base.endswith(SKIP_ENDINGS):
        return True
    # fnmatch normalizes both operands on Windows and preserves case on Linux.
    return any(fnmatch.fnmatch(name, pat) or
               ("/" not in pat and any(fnmatch.fnmatch(p, pat) for p in parts))
               or ("/" in pat and any(fnmatch.fnmatch("/".join(parts[:i]), pat)
                                       for i in range(1, len(parts))))
               for pat in patterns)


def _check_windows_component(name):
    # Check every component, including devices with extensions and names
    # Win32 silently trims. os.path.isreserved isn't available before 3.13.
    if (name.endswith((".", " ")) or name.partition(".")[0].rstrip(" ").upper() in _WINDOWS_DEVICES
            or any(ord(c) < 32 or c in '<>:"/\\|?*' for c in name)):
        raise Problem(f"Invalid Windows filename: {name!r}.")


def safe_name(name):
    if not isinstance(name, str) or "\x00" in name:
        raise Problem("Invalid filename in snapshot.")
    p = PurePosixPath(name)
    if (not p.parts or any(part.lower() == ".git" for part in p.parts)
            or p.is_absolute() or ".." in p.parts or p.as_posix() != name):
        raise Problem("Invalid relative filename in snapshot.")
    if os.name == "nt":
        for part in p.parts:
            _check_windows_component(part)


def plain_files(root, patterns):
    def failed(e):
        raise e

    for directory, dirs, files in os.walk(root, onerror=failed):
        start = Path(directory)
        dirs[:] = [d for d in dirs if not excluded((start / d).relative_to(root).as_posix(), patterns)
                   and not linked((start / d).lstat()) and not (start / d / ".git").exists()]
        for f in files:
            yield (start / f).relative_to(root).as_posix()


def git_files(root):
    try:
        result = subprocess.run(
            ["git", "--no-optional-locks", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            cwd=root, capture_output=True, check=False,
            # Keep normal system, user and repository config files, including
            # core.excludesFile. Ignore overrides inherited from a parent Git job.
            env={k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")})
    except FileNotFoundError as e:
        raise Problem("This workspace requires Git on PATH.") from e
    if result.returncode:
        raise Problem(result.stderr.decode(errors="replace").strip())
    return result.stdout.decode("utf-8", "strict").split("\0")[:-1]


def inventory(root, mode):
    try:
        return _inventory(root, mode)
    except (NotADirectoryError, FileNotFoundError) as exc:
        raise Changing("Directory changed during scan. Retry when edits have settled.") from exc


def _inventory(root, mode):
    if not root.is_dir():
        raise Problem("Workspace unavailable. Refusing to record a missing folder.")
    # Long-lived desktop and client connections can outlast a Git mode change.
    if mode == "plain":
        # A generated demo lives under the history directory. An enclosing
        # checkout above that boundary does not own its synthetic files.
        state = home()
        for directory in (root, *root.parents):
            if directory == state:
                break
            if (directory / ".git").exists():
                raise Problem("New Git workspace detected. Review 'undocore init --dry-run', "
                              "run 'undocore init' and reopen the project.")
    if mode == "git" and not (root / ".git").exists():
        raise Problem("Git workspace changed. Reopen the project and review file selection.")
    patterns = []
    for rules in (root / ".undocoreignore", root / f".{LEGACY_NAME}ignore"):
        if rules.is_file() and not linked(rules.lstat()):
            if rules.stat().st_size > 1024 * 1024:
                raise Problem(f"{rules.name} exceeds 1 MiB.")
            patterns.extend(s.strip("/") for line in rules.read_text(encoding="utf-8-sig").splitlines()
                            if (s := line.strip()) and not s.startswith("#") and s.strip("/"))
    names = git_files(root) if mode == "git" else plain_files(root, patterns)
    files = {}
    checked = {root: True}
    for name in names:
        if name.endswith("/") or excluded(name, patterns):
            continue
        safe_name(name)
        path = root / name
        try:
            parent = root
            for piece in PurePosixPath(name).parts[:-1]:
                parent /= piece
                if parent not in checked:
                    s = parent.lstat()
                    checked[parent] = stat.S_ISDIR(s.st_mode) and not linked(s)
                if not checked[parent]:
                    break
            else:
                st = path.lstat()
                if linked(st) or not stat.S_ISREG(st.st_mode):
                    continue
                if st.st_size > MAX_FILE:
                    raise Problem(f"{name} exceeds 32 MiB. Exclude it in .undocoreignore and retry.")
                files[name] = key_for(st)
        except (FileNotFoundError, NotADirectoryError):
            # git ls-files --cached includes tracked paths deleted from disk.
            continue
    return dict(sorted(files.items()))


def _check_file(st, expected, name, stage, *, opening=False):
    if linked(st) or not stat.S_ISREG(st.st_mode):
        raise Changing(f"File changed during capture: {name} ({stage}, file type)")
    actual = key_for(st)
    # On Windows the path can report creation time for ctime while the handle
    # reports change time (CPython #157671). Only paths infer executable bits
    # from extensions. Compare these two fields within each API, never across
    # APIs. Still require size, write time, volume and file ID to agree.
    if opening and os.name == "nt":
        expected, actual = expected[:4], actual[:4]
    if actual != expected:
        fields = ", ".join(k for k, a, b in zip(_KEY_FIELDS, actual, expected) if a != b)
        raise Changing(f"File changed during capture: {name} ({stage}, {fields})")


def read_file(root, name, signature):
    path = root / name
    try:
        if not path.resolve(strict=True).is_relative_to(root):
            raise Problem(f"Path left the workspace during capture: {name}")
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
        with os.fdopen(fd, "rb") as source:
            start = os.fstat(source.fileno())
            _check_file(start, signature, name, "open", opening=True)
            data = source.read(MAX_FILE + 1)
            if len(data) != signature[0]:
                raise Changing(f"File changed during capture: {name} (read length)")
            _check_file(os.fstat(source.fileno()), key_for(start), name, "read")
            if os.name == "nt":
                _check_file(path.lstat(), signature, name, "path")
            return data
    except (FileNotFoundError, NotADirectoryError) as e:
        raise Changing(f"File moved during capture: {name}") from e


def sync_directory(path):
    """Flush directory entries where supported, without hiding actual I/O errors."""
    if os.name != "posix":
        return
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        try:
            os.fsync(fd)
        except OSError as exc:
            if exc.errno not in {errno.EINVAL, errno.ENOTSUP}:
                raise
    finally:
        os.close(fd)


def _readonly_uri(uri):
    if uri.startswith("file://") and not uri.startswith("file:///"):
        # Put a Windows share in the path. SQLite rejects a remote URI authority.
        uri = "file://" + uri.removeprefix("file:")
    return uri + "?mode=ro"


def _private_history(folder, create):
    """Restrict our project folder and database before SQLite touches the file."""
    if os.name == "nt":
        from .winfiles import history
        history(folder, create)
        return

    def restrict(fd, mode, path):
        meta = os.fstat(fd)
        if meta.st_uid != os.geteuid():
            raise Problem(f"Choose a history location owned by your account. Check {path}.")
        if stat.S_IMODE(meta.st_mode) != mode:
            os.fchmod(fd, mode)
            if stat.S_IMODE(os.fstat(fd).st_mode) != mode:
                raise Problem(f"Cannot set private permissions on {path}.")

    # Never change permissions on the user-selected parent directory or on
    # standalone backups. Resolve database operations from the open directory.
    directory = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        restrict(directory, 0o700, folder)
        path = folder / "history.db"
        flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
        if create:
            try:
                new = os.open("history.db", flags | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
            except FileExistsError:
                pass
            else:
                os.close(new)
        # Closing another descriptor for an active SQLite file can release
        # this process's record locks. Inspect existing files without opening.
        meta = os.stat("history.db", dir_fd=directory, follow_symlinks=False)
        if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or meta.st_uid != os.geteuid():
            raise Problem(f"Use a private database file owned by your account. Check {path}.")
        if stat.S_IMODE(meta.st_mode) != 0o600:
            os.chmod("history.db", 0o600, dir_fd=directory, follow_symlinks=False)
            if stat.S_IMODE(os.stat("history.db", dir_fd=directory, follow_symlinks=False).st_mode) != 0o600:
                raise Problem(f"Cannot set private permissions on {path}.")
    finally:
        os.close(directory)


class Store:
    def __init__(self, root, mode, create=False, *, protected=None):
        self.root, self.mode = root, mode
        self.folder = location(root)
        self._cache = {}
        self._cache_version = None
        path = self.folder / "history.db"
        if not create and not path.is_file():
            raise Problem("No history here yet. Run 'undocore init' first.")
        # Connecting to SQLite creates a file even if initialization then fails.
        # Validate first so a corrected setting can retry from a clean preview.
        limit = os.environ.get("UNDOCORE_MAX_HISTORY_MIB", os.environ.get(LEGACY_LIMIT))
        if limit is not None and not (limit.isascii() and limit.isdecimal()
                and len(limit) <= 7 and 1 <= int(limit) <= 1048576):
            raise Problem("Set UNDOCORE_MAX_HISTORY_MIB to an integer from 1 to 1048576.")
        self.folder.parent.mkdir(exist_ok=True, parents=True, mode=0o700)
        if os.name != "nt":
            self.folder.mkdir(exist_ok=True, mode=0o700)
        if (self.folder.exists() and linked(self.folder.lstat())) or path.is_symlink():
            raise Problem("History cannot be stored through a filesystem link.")
        from .protection import Protection, save_private
        marker = self.folder / "protected-v1"
        requested = protected or (protected is None and create and os.environ.get("UNDOCORE_PROTECT") == "1")
        if requested and path.exists() and not marker.exists() and path.stat().st_size:
            raise Problem("Existing history is unencrypted. Use backup --protected or a new UNDOCORE_HOME.")
        self.protection = Protection(root) if requested or marker.exists() else None
        _private_history(self.folder, create)
        if self.protection and not marker.exists():
            save_private(marker, b"UndoCore protected history v1\n")
        self.db = self.protection.connect(path) if self.protection else sqlite3.connect(path, timeout=15)
        try:
            if not self.protection:
                self.db.row_factory = sqlite3.Row
            self.db.execute("PRAGMA foreign_keys=ON")
            self.db.execute("PRAGMA synchronous=EXTRA")
            self.db.execute("PRAGMA fullfsync=ON")
            if limit is not None:
                page_size = self.db.execute("PRAGMA page_size").fetchone()[0]
                pages = int(limit) * 1024 * 1024 // page_size
                # SQLite never shrinks an existing history below its current size.
                self.db.execute(f"PRAGMA max_page_count={pages}").fetchone()
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                tables = self._tables()
                meta = {}
                root_name = os.path.normcase(str(root))
                if tables:
                    meta = self._read_layout(tables)
                    if meta["root"] != root_name:
                        raise Problem("History location mismatch.")
                    if meta["mode"] != mode:
                        if not (create and mode == "git" and meta["mode"] == "plain"):
                            raise Problem("Workspace mode changed. Run 'undocore init' to review it.")
                        self.db.execute("UPDATE settings SET value='git' WHERE name='mode'")
                elif not create:
                    raise Problem("History is empty or incomplete. Recover a verified backup.")
                else:
                    self.legacy_through = 0
                # executescript would commit before running DDL. Keep legacy migration
                # and its metadata in a single transaction, even on abrupt termination.
                for statement in SCHEMA.split(";"):
                    if statement.strip():
                        self.db.execute(statement)
                if not tables:
                    self.db.executemany("INSERT INTO settings VALUES (?,?)",
                                        [("root", root_name), ("mode", mode), ("schema", "1")])
                if "legacy_through" not in meta:
                    self.db.execute("INSERT INTO settings VALUES ('legacy_through', ?)",
                                    (str(self.legacy_through),))
                self._legacy_layout = False
        except BaseException:
            self.db.close()
            raise

    def _tables(self):
        return {r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def _read_layout(self, tables):
        """Recognize legacy files without making any changes to a read-only backup."""
        if not {"settings", "points", "blobs", "runs", "results"} <= tables:
            raise Problem("Incomplete or unrecognized checkpoint database.")
        meta = dict(self.db.execute("SELECT name,value FROM settings"))
        if (meta.get("schema") != "1" or not isinstance(meta.get("root"), str)
                or not meta["root"] or meta.get("mode") not in {"git", "plain"}):
            raise Problem("Unsupported database metadata.")
        modern = tables & {"pins", "manifests"}
        if len(modern) == 1 or (not modern and "legacy_through" in meta):
            raise Problem("A required history table is missing.")
        self._legacy_layout = not modern
        if self._legacy_layout:
            self.legacy_through = self.db.execute("SELECT COALESCE(MAX(id),0) FROM points").fetchone()[0]
        elif "legacy_through" in meta:
            try:
                self.legacy_through = int(meta["legacy_through"])
            except (ValueError, TypeError) as exc:
                raise Problem("Invalid history metadata.") from exc
            latest = self.db.execute("SELECT COALESCE(MAX(id),0) FROM points").fetchone()[0]
            if (not 0 <= self.legacy_through <= latest or self.db.execute(
                    "SELECT 1 FROM manifests WHERE point<=? LIMIT 1", (self.legacy_through,)).fetchone()):
                raise Problem("Invalid history metadata.")
        else:
            # Some preview builds did not record where legacy checkpoints stopped.
            self.legacy_through = self.db.execute(
                "SELECT COALESCE((SELECT MIN(point)-1 FROM manifests), "
                "(SELECT MAX(id) FROM points), 0)").fetchone()[0]
        return meta

    def close(self):
        self.db.close()

    def scan(self):
        return inventory(self.root, self.mode)

    def capture(self, label, *, incremental=False, allowed_paths=None):
        for attempt in range(4):
            try:
                return self._capture(label, incremental=incremental, allowed_paths=allowed_paths)
            except Changing:
                if attempt == 3:
                    raise
                time.sleep(0.12)

    def save_blob(self, data):
        key = digest(data)
        row = self.db.execute("SELECT compressed FROM blobs WHERE digest=?", (key,)).fetchone()
        if row is None:
            self.db.execute("INSERT INTO blobs VALUES (?,?)", (key, zlib.compress(data, 3)))
        else:
            # A matching key alone cannot prove an older payload still works.
            self._decode_blob(key, row[0])
        return key

    def _capture(self, label, *, incremental=False, allowed_paths=None):
        before = self.scan()
        if allowed_paths is not None and tuple(before) != allowed_paths:
            raise Problem("Project files changed. Review the file selection again before recording.")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            previous = self.db.execute("SELECT id,manifest FROM points ORDER BY id DESC LIMIT 1").fetchone()
            # data_version covers commits from other connections. total_changes
            # also invalidates trust in cached blobs after local database edits.
            version = self.db.execute("PRAGMA data_version").fetchone()[0]
            db_changed = self._cache_version != (version, self.db.total_changes)
            files, cache, checked = {}, {}, set()
            for name, signature in before.items():
                # POSIX ctime changes even for an edit that preserves size and mtime.
                # Windows ctime may represent creation time. Read the bytes there.
                cached = self._cache.get(name) if incremental and os.name == "posix" else None
                if cached and signature == cached[0]:
                    key = cached[1]
                    if db_changed and key not in checked:
                        self.blob(key)
                        checked.add(key)
                else:
                    key = self.save_blob(read_file(self.root, name, signature))
                files[name] = [key, stat.S_IMODE(signature[-1]) & 0o777]
                cache[name] = (signature, key)
            if self.scan() != before:
                raise Changing("Files changed during capture. Retry when edits have settled.")
            doc = json.dumps(files, separators=(",", ":"))
            if previous and previous["manifest"] == doc:
                self.get(previous["id"])
                point, created = previous["id"], False
            else:
                point = self.db.execute(
                    "INSERT INTO points(captured,label,manifest) VALUES(?,?,?)",
                    (now(), label, doc)).lastrowid
                self.db.execute("INSERT INTO manifests VALUES (?,?)", (point, digest(doc.encode())))
                created = True
        self._cache = cache
        self._cache_version = (version, self.db.total_changes)
        return point, created, before

    def ids(self):
        return [r[0] for r in self.db.execute("SELECT id FROM points ORDER BY id")]

    def get(self, point):
        query = ("SELECT manifest, NULL FROM points WHERE id=?" if self._legacy_layout else
                 "SELECT p.manifest,m.digest FROM points p LEFT JOIN manifests m ON m.point=p.id "
                 "WHERE p.id=?")
        row = self.db.execute(query, (point,)).fetchone()
        if not row:
            raise Problem(f"Checkpoint {point} does not exist.")
        if row[1] is None and point > self.legacy_through:
            raise Problem(f"Missing manifest checksum at checkpoint {point}.")
        if not isinstance(row[0], str) or (row[1] is not None and digest(row[0].encode()) != row[1]):
            raise Problem(f"Damaged manifest at checkpoint {point}.")
        try:
            files = json.loads(row[0])
        except ValueError as exc:
            raise Problem(f"Invalid manifest at checkpoint {point}.") from exc
        if not isinstance(files, dict):
            raise Problem(f"Invalid manifest at checkpoint {point}.")
        for name, info in files.items():
            safe_name(name)
            if not (isinstance(info, list) and len(info) == 2 and isinstance(info[0], str)
                    and type(info[1]) is int and 0 <= info[1] <= 0o777):
                raise Problem(f"Invalid file metadata at checkpoint {point}.")
        return files

    def blob(self, key):
        row = self.db.execute("SELECT compressed FROM blobs WHERE digest=?", (key,)).fetchone()
        if not row:
            raise Problem("Snapshot content missing.")
        return self._decode_blob(key, row[0])

    @staticmethod
    def _decode_blob(key, compressed):
        reader = zlib.decompressobj()
        try:
            data = reader.decompress(compressed, MAX_FILE + 1)
        except (zlib.error, TypeError) as exc:
            raise Problem("Damaged snapshot content. Recovery stopped.") from exc
        if not reader.eof or reader.unused_data or len(data) > MAX_FILE:
            raise Problem("Invalid compressed snapshot. Recovery stopped.")
        if digest(data) != key:
            raise Problem("Snapshot content damaged. Recovery stopped.")
        return data

    def selected_files(self, point, selected=None):
        manifest = self.get(point)
        if selected:
            selected = {Path(n).as_posix() for n in selected}
            for prefix in selected:
                safe_name(prefix)
                if not any(n == prefix or n.startswith(prefix + "/") for n in manifest):
                    raise Problem(f"Nothing saved under {prefix!r} at checkpoint {point}.")
            manifest = {n: v for n, v in manifest.items()
                        if any(n == p or n.startswith(p + "/") for p in selected)}
        return manifest

    def write_tree(self, point, target, selected=None, *, durable=False, identity=None):
        from .output import write_new
        identity = identity or target.lstat()
        for name, (key, mode) in self.selected_files(point, selected).items():
            write_new(target, name, self.blob(key), mode, identity, durable=durable)

    def restore(self, point, destination=None, *, selected=None):
        from .recovery import export_verified

        manifest = self.selected_files(point, selected)
        dest = Path(destination).expanduser() if destination else (
            self.root.parent / f"{self.root.name}-recovered-{point}")
        if dest.name in ("", ".", ".."):
            raise Problem("Choose a new destination folder.")
        if os.name == "nt":
            _check_windows_component(dest.name)
        dest = dest.parent.resolve(strict=True) / dest.name
        if dest.is_relative_to(self.root) or (not hasattr(self, "_backup") and dest.is_relative_to(self.folder)):
            raise Problem("Choose a new folder outside the project and its history.")
        try:
            from .output import reserve
            reserve(dest)
        except FileExistsError as e:
            raise Problem(f"Will not overwrite {dest}. Use --to with a new destination.") from e
        return export_verified(self, point, dest, manifest, selected=selected)

    def backup(self, target, *, protected=False):
        """Publish a verified SQLite backup without exposing a partial destination."""
        from .health import verify

        from .protection import Protection, signature_path
        protection = self.protection or (Protection(self.root) if protected else None)
        path = Path(target).expanduser()
        if os.name == "nt":
            _check_windows_component(path.name)
        path = path.parent.resolve(strict=True) / path.name
        if path.is_relative_to(self.root) or path.is_relative_to(self.folder):
            raise Problem("Back up to a new file outside this project and its history.")
        if os.path.lexists(path) or os.path.lexists(signature_path(path)):
            raise FileExistsError(f"Backup destination already exists: {path}")
        if self.db.in_transaction:
            raise Problem("Finish the current database operation before backing up.")
        with tempfile.TemporaryDirectory(prefix=".undocore-backup-", dir=path.parent) as tmp:
            from .output import new_private
            stage = Path(tmp) / "pending.db"
            os.close(new_private(stage))
            if protection:
                protection.backup(self, stage)
            else:
                other = sqlite3.connect(stage)
                try:
                    self.db.backup(other)
                    other.execute("PRAGMA journal_mode=DELETE")
                finally:
                    other.close()
            if os.name == "posix":
                stage.chmod(0o600)
            check = Store.from_backup(stage)
            try:
                verify(check)
            finally:
                check.close()
            with stage.open("rb+") as stream:
                os.fsync(stream.fileno())
            # POSIX rename can replace another writer's file. A hard link is
            # atomic and exclusive. Windows rename is exclusive by default.
            publish = os.rename if os.name == "nt" else os.link
            if protection:
                with signature_path(stage).open("rb+") as signature:
                    os.fsync(signature.fileno())
                publish(signature_path(stage), signature_path(path))
            try:
                publish(stage, path)
            except BaseException:
                if protection:
                    signature_path(path).unlink(missing_ok=True)
                raise
            sync_directory(path.parent)
        return path

    @classmethod
    def from_backup(cls, path, *, require_signed=False, working=False):
        """Read-only standalone history access, even if the original tree was lost."""
        src = Path(path).expanduser().resolve(strict=True)
        obj = cls.__new__(cls)
        obj.folder = src.parent
        from .protection import Protection, signature_path
        if working:
            obj.protection = Protection() if (src.parent / "protected-v1").is_file() else None
        else:
            signed = signature_path(src).exists()
            with src.open("rb") as probe:
                plain = probe.read(16) == b"SQLite format 3\0"
            if require_signed and not signed:
                raise Problem("A signed backup and its .sig file are required.")
            if not plain and not signed and src.stat().st_size >= 4096:
                raise Problem("Missing backup signature. Check the database and companion .sig file.")
            obj.protection = Protection() if signed else None
            if obj.protection:
                obj.protection.verify_signature(src)
        if obj.protection:
            obj.db = obj.protection.connect(src, readonly=True)
        else:
            obj.db = sqlite3.connect(_readonly_uri(src.as_uri()), uri=True)
            obj.db.row_factory = sqlite3.Row
        try:
            obj.db.execute("PRAGMA query_only=ON")
            meta = obj._read_layout(obj._tables())
            obj.root = Path(meta["root"])
            obj.mode = meta.get("mode")
            obj._backup = src
            return obj
        except BaseException:
            obj.close()
            raise

    def diff(self, old, new, limit=None, max_files=None):
        left, right = self.get(old) if old else {}, self.get(new)
        seen = 0
        for name in sorted(left.keys() | right.keys()):
            a, b = left.get(name), right.get(name)
            if a == b:
                continue
            kind = "added" if not a else "deleted" if not b else "modified"
            seen += 1
            if limit == 0 or (max_files is not None and seen > max_files):
                yield name, kind, ""
                continue
            x = self.blob(a[0]) if a else b""
            y = self.blob(b[0]) if b else b""
            note = f"Mode {a[1]:o} -> {b[1]:o}\n" if a and b and a[1] != b[1] else ""
            if max(len(x), len(y)) > 256 * 1024:
                text = "Large file · preview omitted"
            elif b"\0" in x or b"\0" in y:
                text = f"Binary file · {len(x)} to {len(y)} bytes"
            else:
                def lines(data):
                    return data.decode(errors="replace").splitlines(keepends=True)
                changes = difflib.unified_diff(lines(x), lines(y), "a/" + name, "b/" + name)
                text = "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
                               for line in changes)
                if limit and len(text) > limit:
                    text = text[:limit] + "\n… preview truncated"
            yield name, kind, note + text
