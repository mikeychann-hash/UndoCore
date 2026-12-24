"""Optional protected histories, signed encrypted backups and private reports."""
from __future__ import annotations

import base64
import hashlib
import os
import secrets
import stat
from contextlib import closing
from pathlib import Path

from .output import new_private, reserve
from .storage import Problem, _readonly_uri, linked, sync_directory


def _libraries():
    try:
        from sqlcipher3 import dbapi2
        from cryptography.fernet import Fernet, InvalidToken
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    except (ImportError, OSError) as exc:
        raise Problem("Install the protected extra in this Python environment. See CLI.md.") from exc
    return dbapi2, Fernet, Ed25519PrivateKey, InvalidToken, InvalidSignature


def key_path():
    path = os.environ.get("UNDOCORE_KEY_FILE")
    if path:
        path = Path(path).expanduser()
        if not path.is_absolute():
            raise Problem("Set UNDOCORE_KEY_FILE to an absolute path outside the project.")
        return path
    return Path.home() / ".undocore-keys" / "v1.key"


def _check_location(path, root):
    if root is not None and path.resolve().is_relative_to(root.resolve()):
        raise Problem("Choose an UNDOCORE_KEY_FILE outside your project.")


def save_private(target, data):
    fd = new_private(target)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        sync_directory(target.parent)
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def keygen():
    _libraries()
    path = key_path()
    if not path.parent.exists() and not os.environ.get("UNDOCORE_KEY_FILE"):
        reserve(path.parent)
    if not path.name.lower().endswith(".key"):
        raise Problem("Use a filename ending in .key so the key is excluded from capture.")
    if os.path.lexists(path):
        raise Problem(f"A key already exists at {path}. Keep it and back it up privately.")
    # Independent random keys for SQLCipher, reports and Ed25519 signatures.
    save_private(path, b"UndoCore key v1\n" + secrets.token_bytes(96))
    return path


class Protection:
    def __init__(self, root=None):
        sql, fernet, signing, self.invalid_token, self.invalid_signature = _libraries()
        path = key_path()
        _check_location(path, root)
        try:
            meta = path.lstat()
        except FileNotFoundError as exc:
            raise Problem("Key unavailable. Restore your original key. For a new setup run undocore keygen.") from exc
        if (linked(meta) or not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1
                or not path.name.lower().endswith(".key") or meta.st_size != 112):
            raise Problem("Expected an UndoCore v1 private .key file.")
        if os.name == "posix":
            if meta.st_uid != os.geteuid() or meta.st_mode & 0o077:
                raise Problem("Keep the key private. Use a file owned by you with mode 0600.")
        elif os.name == "nt":
            from .winfiles import restrict
            restrict(path, directory=False)
        raw = path.read_bytes()
        if not raw.startswith(b"UndoCore key v1\n") or len(raw) != 112:
            raise Problem("Invalid UndoCore key file.")
        material = raw[16:]
        self.sql = sql
        self._dbkey = material[:32].hex()
        self._reports = fernet(base64.urlsafe_b64encode(material[32:64]))
        self._signer = signing.from_private_bytes(material[64:])

    def connect(self, path, *, readonly=False):
        source = _readonly_uri(path.as_uri()) if readonly else str(path)
        db = None
        try:
            db = self.sql.connect(source, uri=readonly, timeout=15)
            # Only hex derived from the fixed-size key above enters this pragma.
            db.execute(f"""PRAGMA key = "x'{self._dbkey}'" """)
            if not db.execute("PRAGMA cipher_version").fetchone():
                raise Problem("SQLCipher is unavailable.")
            db.execute("PRAGMA temp_store=MEMORY")
            db.execute("SELECT count(*) FROM sqlite_master").fetchone()
            db.row_factory = self.sql.Row
            return db
        except BaseException as exc:
            if db is not None:
                db.close()
            if isinstance(exc, self.sql.Error):
                raise Problem("Cannot open protected history. Check the original key and database.") from exc
            raise

    def backup(self, store, target):
        try:
            if store.protection:
                with closing(self.connect(target)) as destination:
                    store.db.backup(destination)
                    destination.execute("PRAGMA journal_mode=DELETE")
            else:
                # Read the existing database without changing its contents or format.
                uri = _readonly_uri((store.folder / "history.db").as_uri())
                with closing(self.sql.connect(uri, uri=True)) as source:
                    source.execute("PRAGMA temp_store=MEMORY")
                    source.execute("ATTACH DATABASE ? AS secured KEY ?",
                                   (str(target), "x'" + self._dbkey + "'"))
                    source.execute("SELECT sqlcipher_export('secured')").fetchone()
                    source.execute("DETACH DATABASE secured")
        except self.sql.Error as exc:
            raise Problem("Could not write the encrypted backup.") from exc
        save_private(signature_path(target), self._signer.sign(_fingerprint(target)))

    def verify_signature(self, path):
        signature = signature_path(path)
        if not signature.is_file() or signature.is_symlink() or signature.stat().st_size != 64:
            raise Problem("Keep the original .sig file beside the protected backup.")
        try:
            self._signer.public_key().verify(signature.read_bytes(), _fingerprint(path))
        except self.invalid_signature as exc:
            raise Problem("The backup signature does not match this key and file.") from exc

    def seal_report(self, html):
        return self._reports.encrypt(html.encode("utf8"))

    def open_report(self, source, destination):
        try:
            data = self._reports.decrypt(Path(source).read_bytes())
        except self.invalid_token as exc:
            raise Problem("The report does not match this key or is incomplete.") from exc
        save_private(Path(destination).expanduser().absolute(), data)


def _fingerprint(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return b"UndoCore backup v1\0" + value.digest()


def signature_path(path):
    return path.with_name(path.name + ".sig")
