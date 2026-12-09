@echo off
setlocal
cd /d "%~dp0"
if not exist .build-venv\Scripts\python.exe (
  echo Creating build environment...
  python -m venv .build-venv || exit /b 1
  .build-venv\Scripts\python -m pip install --quiet pyinstaller || exit /b 1
)
.build-venv\Scripts\python -m PyInstaller --noconfirm --clean --onefile --windowed --name EQLayoutSync --distpath dist --workpath "%TEMP%\EQLayoutSync-build" --specpath "%TEMP%\EQLayoutSync-build" eqlayout_gui.py
if errorlevel 1 exit /b 1
echo.
echo Built dist\EQLayoutSync.exe
