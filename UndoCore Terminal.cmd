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
title UndoCore Terminal
set "TERM=xterm-256color"
set "NO_COLOR="
if /i "%~1"=="--check" goto check
if not "%~1"=="" goto project
%UC_PYTHON% -I -X utf8 "%UC_APP%" tui --demo
goto finish
:project
%UC_PYTHON% -I -X utf8 "%UC_APP%" -C "%~f1" tui
:finish
set "result=%errorlevel%"
if not "%result%"=="0" pause
exit /b %result%
:check
%UC_PYTHON% -I -X utf8 "%UC_APP%" --version
exit /b %errorlevel%
:setup_failed
if /i not "%~1"=="--check" pause
exit /b 2
