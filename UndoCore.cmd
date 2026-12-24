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
set "UC_APP=%~dp0UndoCore.pyz"
if exist "%UC_APP%" goto start
echo Missing UndoCore.pyz. Extract the complete UndoCore ZIP before running this shortcut. 1>&2
echo For a source checkout, run python scripts\build_undocore.py first. 1>&2
goto setup_failed
:start
if "%~1"=="" goto desktop
%UC_PYTHON% -I -X utf8 "%UC_APP%" %*
exit /b %errorlevel%
:desktop
title UndoCore Desktop
%UC_PYTHON% -I -X utf8 "%UC_APP%" ui --demo
set "result=%errorlevel%"
if "%result%"=="0" exit /b 0
echo The desktop needs Python with Tcl/Tk. You can also open UndoCore Terminal.cmd. 1>&2
pause
exit /b %result%
:setup_failed
if "%~1"=="" pause
exit /b 2
