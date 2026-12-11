@echo off
cd /d "%~dp0"
if not exist "APtools.exe" (
  echo [X] APtools.exe not found.
  echo     Please extract the WHOLE zip into one folder first.
  pause
  exit /b 1
)
if not exist "engine\live_tracker.py" (
  echo [X] engine folder not found next to APtools.exe.
  echo     Extract the WHOLE zip into ONE folder. Do not move APtools.exe alone.
  pause
  exit /b 1
)
if not exist "python\python.exe" (
  echo [X] python runtime not found next to APtools.exe.
  echo     Extract the WHOLE zip into ONE folder. Do not move APtools.exe alone.
  pause
  exit /b 1
)
start "" "%~dp0APtools.exe"
