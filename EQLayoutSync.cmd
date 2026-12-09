@echo off
rem Starts the app with the Python that is installed on this machine.
rem Any arguments go to the command line tool (e.g. EQLayoutSync.cmd apply --to 1920x1080).
setlocal
cd /d "%~dp0"
if "%~1"=="" (
  start "" pythonw "%~dp0eqlayout_gui.py"
) else (
  python "%~dp0eqlayout.py" %*
)
