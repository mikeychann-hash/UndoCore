"""Explicit environments for local tests, optional Docker tests and client launches."""
from __future__ import annotations

import os
import re
import secrets
import shutil
import subprocess
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from .storage import Problem

_COMMON = {
    "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "PROGRAMFILES",
    "PROGRAMFILES(X86)", "PROGRAMW6432", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS",
    "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TERM", "COLORTERM", "NO_COLOR",
}
_PROFILE = {
    "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "USER", "USERNAME", "TEMP", "TMP", "TMPDIR",
    "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME",
    "XDG_RUNTIME_DIR", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "SSL_CERT_FILE",
    "SSL_CERT_DIR", "DISPLAY", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS",
}


def environment(extra=()):
    allowed = _COMMON.union(extra)
    env = {name: value for name, value in os.environ.items() if name.upper() in allowed}
    env["PATH"] = os.pathsep.join(p for p in os.get_exec_path() if os.path.isabs(p))
    env["NoDefaultCurrentDirectoryInExePath"] = "1"
    return env


def client_environment():
    # Keep the client's interactive profile. Do not pass arbitrary application
    # secrets or the location of UndoCore's signing key to another program.
    return environment(_PROFILE | {
        "CODEX_HOME", "CLAUDE_CONFIG_DIR", "DISABLE_AUTOUPDATER", "DO_NOT_TRACK",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "UNDOCORE_HOME",
        "UNDOCORE_MAX_HISTORY_MIB", "UNDOCORE_PROTECT", "PYTHONUTF8",
    })


def _docker_args(engine, image, work, args, name):
    if not re.fullmatch(r"[a-z0-9][a-z0-9.:/_-]*@sha256:[0-9a-f]{64}", image):
        raise Problem("Set UNDOCORE_TEST_IMAGE to a local image name with an @sha256 digest.")
    if "," in str(work):
        raise Problem("Use a history folder without commas for container tests.")
    user = f"{os.getuid()}:{os.getgid()}" if os.name == "posix" and os.getuid() else "65534:65534"
    program = "python3" if args[0] == "@python" else args[0]
    return [engine, "run", "--rm", "--name", name, "--pull=never", "--network=none",
            "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges", "--user", user,
            "--pids-limit=128", "--memory=1g", "--cpus=2", "--tmpfs", "/tmp:rw,nosuid,nodev,size=256m",
            "--mount", f"type=bind,source={work},target=/work", "--workdir", "/work",
            "--env", "HOME=/tmp", "--entrypoint", program, image, *args[1:]]


@contextmanager
def test_process(command, work):
    image = os.environ.get("UNDOCORE_TEST_IMAGE")
    if image:
        engine = None
        for folder in os.get_exec_path():
            if os.path.isabs(folder):
                engine = shutil.which(str(Path(folder) / ("docker.exe" if os.name == "nt" else "docker")))
                if engine:
                    break
        if not engine:
            raise Problem("Docker is missing. No test was run on the host.")
        name = "undocore-" + secrets.token_hex(16)
        args = _docker_args(engine, image, work, command, name)
        env = environment(_PROFILE)
        try:
            yield args, env
        finally:
            # A stopped Docker CLI can leave its container running. Only
            # address the unique name allocated for this specific attempt.
            try:
                subprocess.run([engine, "rm", "--force", name], env=env, capture_output=True,
                               stdin=subprocess.DEVNULL, timeout=10)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise Problem(f"Check that Docker stopped {name}.") from exc
        return

    args = list(command)
    if args[0] == "@python":
        import sys
        args[0] = sys.executable
    elif os.name == "nt":
        from .replay import _windows_executable
        args[0] = _windows_executable(args[0], work)
    with TemporaryDirectory(prefix="test-profile-", dir=work.parent) as profile:
        env = environment()
        for key in ("HOME", "USERPROFILE", "TEMP", "TMP", "TMPDIR", "APPDATA", "LOCALAPPDATA",
                    "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME"):
            env[key] = profile
        env.update(PWD=str(work), PYTHONNOUSERSITE="1", PYTHONUTF8="1")
        yield args, env
