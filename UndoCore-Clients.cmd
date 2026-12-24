@echo off
setlocal DisableDelayedExpansion
set "PYTHONUTF8=1"
set "PYLAUNCHER_ALLOW_INSTALL="
set "PYLAUNCHER_ALWAYS_INSTALL="
set "PYTHON_MANAGER_AUTOMATIC_INSTALL=false"
set "UC_PYTHON=py -3"
py -3 -I -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1
if not errorlevel 1 goto ready
set "UC_PYTHON=python"
python -I -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1
if not errorlevel 1 goto ready
echo UndoCore requires Python 3.10 or newer on PATH. 1>&2
goto setup_failed
:ready
title UndoCore - Codex and Claude Code checks
%UC_PYTHON% -I -X utf8 "%~dp0scripts\check_clients.py" --guided
set "result=%errorlevel%"
goto finish
:setup_failed
set "result=1"
:finish
set "result=%errorlevel%"
if "%result%"=="2" echo An unavailable or skipped check is still open.
if "%result%"=="1" echo Review the failed step above. Requires Python 3.10 or newer with venv, pip and Git.
pause
exit /b %result%
