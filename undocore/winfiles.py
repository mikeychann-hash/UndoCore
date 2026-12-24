"""Windows access controls and non-replaceable directory handles for local files."""
from __future__ import annotations

import ctypes as c
import os
from contextlib import contextmanager
from ctypes import wintypes as w

import msvcrt

kernel = c.WinDLL("kernel32", use_last_error=True)
security = c.WinDLL("advapi32", use_last_error=True)
P = c.c_void_p
D = w.DWORD
H = w.HANDLE
INVALID = P(-1).value
READ_CONTROL, WRITE_DAC = 0x20000, 0x40000
OWNER, DACL, PROTECTED = 1, 4, 0x80000000
OPEN_REPARSE, BACKUP_SEMANTICS = 0x200000, 0x2000000
OPEN_EXISTING, CREATE_NEW = 3, 1


class _Attributes(c.Structure):
    _fields_ = [("size", D), ("descriptor", P), ("inherit", w.BOOL)]


def _api(dll, name, result, *args):
    fn = getattr(dll, name)
    fn.restype, fn.argtypes = result, args
    return fn


_close = _api(kernel, "CloseHandle", w.BOOL, H)
_free = _api(kernel, "LocalFree", P, P)
_open = _api(kernel, "CreateFileW", H, w.LPCWSTR, D, D, P, D, D, H)
_mkdir = _api(kernel, "CreateDirectoryW", w.BOOL, w.LPCWSTR, P)
_info = _api(kernel, "GetFileInformationByHandleEx", w.BOOL, H, c.c_int, P, D)
_token = _api(security, "OpenProcessToken", w.BOOL, H, D, P)
_token_info = _api(security, "GetTokenInformation", w.BOOL, H, D, P, D, P)
_sid_text = _api(security, "ConvertSidToStringSidW", w.BOOL, P, P)
_descriptor = _api(security, "ConvertStringSecurityDescriptorToSecurityDescriptorW",
                   w.BOOL, w.LPCWSTR, D, P, P)
_get = _api(security, "GetSecurityInfo", D, H, D, D, P, P, P, P, P)
_set = _api(security, "SetSecurityInfo", D, H, D, D, P, P, P, P)
_dacl = _api(security, "GetSecurityDescriptorDacl", w.BOOL, P, P, P, P)
_control = _api(security, "GetSecurityDescriptorControl", w.BOOL, P, P, P)


def _check(ok):
    if not ok:
        raise c.WinError(c.get_last_error())


def _sid_value(sid):
    text = w.LPWSTR()
    _check(_sid_text(sid, c.byref(text)))
    try:
        return text.value
    finally:
        _free(text)


def _user(info_class=1):
    token = H()
    _check(_token(H(-1), 8, c.byref(token)))  # TOKEN_QUERY
    try:
        size = D()
        _token_info(token, info_class, None, 0, c.byref(size))
        buf = c.create_string_buffer(size.value)
        _check(_token_info(token, info_class, buf, size, c.byref(size)))
        return _sid_value(P.from_buffer(buf))
    finally:
        _close(token)


@contextmanager
def _private_descriptor(directory):
    user = _user()
    inherit = "OICI" if directory else ""
    sddl = f"O:{user}D:P(A;{inherit};FA;;;{user})(A;{inherit};FA;;;SY)"
    descriptor = P()
    _check(_descriptor(sddl, 1, c.byref(descriptor), None))
    try:
        yield user, _Attributes(c.sizeof(_Attributes), descriptor, False)
    finally:
        _free(descriptor)


def private_mkdir(path):
    with _private_descriptor(True) as (_, attrs):
        _check(_mkdir(str(path), c.byref(attrs)))


def new_file(path):
    """Create without an interval of inherited access, then transfer ownership to Python."""
    with _private_descriptor(False) as (_, attrs):
        handle = _open(str(path), 0x40000000, 0, c.byref(attrs), CREATE_NEW, OPEN_REPARSE, None)
        _check(handle != INVALID)
    try:
        return msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_BINARY)
    except BaseException:
        _close(handle)
        raise


@contextmanager
def hold(path, *, directory=True, update_acl=False):
    # Don't share DELETE. Keep this handle until all operations below it finish.
    access = 0x80 | (READ_CONTROL | WRITE_DAC if update_acl else 0)
    share = 3 if update_acl else 1  # Recovery directories also deny shared writes.
    handle = _open(str(path), access, share, None, OPEN_EXISTING,
                   OPEN_REPARSE | BACKUP_SEMANTICS, None)
    _check(handle != INVALID)
    try:
        attrs = (D * 2)()
        _check(_info(handle, 9, attrs, c.sizeof(attrs)))  # FileAttributeTagInfo
        if attrs[0] & 0x400 or bool(attrs[0] & 0x10) != directory:
            raise PermissionError(f"Expected a local path without reparse points. Check {path}.")
        yield handle
    finally:
        _close(handle)


def _acl_bytes(ptr):
    # ACL.AclSize is a WORD at offset two in the ACL header.
    return c.string_at(ptr.value, c.c_ushort.from_address(ptr.value + 2).value) if ptr.value else None


def restrict(path, *, directory):
    """Only change this account's own UndoCore folder or file. Check the result."""
    with hold(path, directory=directory, update_acl=True) as handle, _private_descriptor(directory) as (user, attrs):
        if not directory and path.lstat().st_nlink != 1:
            raise PermissionError(f"Use a private file with one name. Check {path}.")
        wanted = P()
        present, defaulted = w.BOOL(), w.BOOL()
        _check(_dacl(attrs.descriptor, c.byref(present), c.byref(wanted), c.byref(defaulted)))
        for attempt in range(2):
            owner, acl, sd = P(), P(), P()
            error = _get(handle, 1, OWNER | DACL, c.byref(owner), None, c.byref(acl), None, c.byref(sd))
            if error:
                raise c.WinError(error)
            try:
                # Older files created under elevation may have TokenOwner
                # (Administrators) instead of TokenUser as their default owner.
                sid = _sid_value(owner) if owner else None
                if sid != user and not (sid == "S-1-5-32-544" and _user(4) == sid):
                    raise PermissionError(f"Use a private location owned by your Windows account. Check {path}.")
                control, revision = w.WORD(), D()
                _check(_control(sd, c.byref(control), c.byref(revision)))
                if control.value & 0x1000 and _acl_bytes(acl) == _acl_bytes(wanted):
                    return
                if attempt:
                    raise PermissionError(f"Windows could not confirm private permissions on {path}.")
            finally:
                _free(sd)
            error = _set(handle, 1, DACL | PROTECTED, None, None, wanted, None)
            if error:
                raise c.WinError(error)


def history(folder, create):
    try:
        private_mkdir(folder)
    except FileExistsError:
        pass
    restrict(folder, directory=True)
    path = folder / "history.db"
    if create:
        try:
            os.close(new_file(path))
        except FileExistsError:
            pass
    restrict(path, directory=False)
