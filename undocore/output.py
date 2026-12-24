"""Create private outputs and keep the parent directories open while writing files."""
from __future__ import annotations

import os
from contextlib import ExitStack, contextmanager
from pathlib import PurePosixPath


def reserve(folder):
    if os.name == "nt":
        from .winfiles import private_mkdir
        private_mkdir(folder)
    else:
        folder.mkdir(mode=0o700)


def new_private(path):
    if os.name == "nt":
        from .winfiles import new_file
        return new_file(path)
    return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)


@contextmanager
def _parent(root, parts, identity):
    # All path components have already passed safe_name. Each existing
    # component is opened as a directory before processing the next one.
    with ExitStack() as stack:
        if os.name == "nt":
            from .winfiles import hold
            stack.enter_context(hold(root))
            if not os.path.samestat(root.lstat(), identity):
                raise OSError("The export folder changed.")
            current = root
            for part in parts:
                current = current / part
                try:
                    current.mkdir(mode=0o700)
                except FileExistsError:
                    pass
                stack.enter_context(hold(current))
            yield current, None
        else:
            flags = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW
            fd = os.open(root, flags)
            stack.callback(os.close, fd)
            if not os.path.samestat(os.fstat(fd), identity):
                raise OSError("The export folder changed.")
            for part in parts:
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                fd = os.open(part, flags, dir_fd=fd)
                stack.callback(os.close, fd)
            yield None, fd


def write_new(root, name, data, mode, identity, *, durable=False, overlay=False):
    from .storage import safe_name
    safe_name(name)
    *parents, leaf = PurePosixPath(name).parts
    with _parent(root, parents, identity) as (path, fd):
        if overlay:
            try:
                if fd is None:
                    (path / leaf).unlink()
                else:
                    os.unlink(leaf, dir_fd=fd)
            except FileNotFoundError:
                pass
        if fd is None:
            stream = (path / leaf).open("xb")
        else:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            stream = os.fdopen(os.open(leaf, flags, 0o600, dir_fd=fd), "wb")
        with stream as out:
            out.write(data)
            if fd is not None:
                os.fchmod(out.fileno(), mode & 0o777)
            if durable:
                out.flush()
                os.fsync(out.fileno())
