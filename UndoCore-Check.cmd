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
title UndoCore Local Checks
%UC_PYTHON% -X utf8 "%~dp0scripts\check_local.py" --extended --report
set "result=%errorlevel%"
if not "%result%"=="0" echo Review the failed checks above. The full local check needs Python with Tk, Git and Node.js. 1>&2
goto finish
:setup_failed
set "result=2"
:finish
if /i not "%~1"=="--no-pause" pause
exit /b %result%
