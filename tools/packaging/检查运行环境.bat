@echo off
cd /d "%~dp0"
set ok=1
if exist "APtools.exe" (echo [OK] APtools.exe) else (echo [X] missing APtools.exe & set ok=0)
if exist "engine\live_tracker.py" (echo [OK] engine folder) else (echo [X] missing engine folder & set ok=0)
if exist "python\python.exe" (echo [OK] python runtime) else (echo [X] missing python runtime & set ok=0)
if "%ok%"=="1" (
  echo.
  echo Environment OK. Double-click APtools.exe or the launcher bat to start.
) else (
  echo.
  echo Please extract the WHOLE zip into ONE folder. Do not move APtools.exe alone.
)
pause
