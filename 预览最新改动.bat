@echo off
setlocal
cd /d "%~dp0"

findstr /L /C:"def _walk_target(" "engine\automation\core\navigator.py" >nul
if errorlevel 1 (
  echo [X] Local route follower missing. Check the project folder.
  pause
  exit /b 1
)
findstr /L /C:"class ExplorationSession" "engine\automation\core\exploration_session.py" >nul
if errorlevel 1 (
  echo [X] Shared exploration controller missing. Check the project folder.
  pause
  exit /b 1
)
findstr /L /C:"class TeleportController" "engine\automation\core\teleport_v2.py" >nul
if errorlevel 1 (
  echo [X] Start teleport controller missing. Check the project folder.
  pause
  exit /b 1
)
if /I "%~1"=="--check-route" (
  echo [OK] Local route follower and shared exploration controller found.
  exit /b 0
)
set "APTOOLS_ROUTE_PREVIEW=1"
set "APTOOLS_ROUND005_V2=1"
rem Debug rollback switch is opt-in only; preview defaults to the shared controller.
if defined APTOOLS_LEGACY_ROUND005 (
  if "%APTOOLS_LEGACY_ROUND005%"=="1" (
    echo [OK] Legacy comparison control requested.
  )
)
echo [OK] Local route follow preview (shared exploration control)

rem ---- admin (needed for window binding / input into the game) ----
net session >nul 2>&1
if %errorlevel% neq 0 (
  echo Requesting administrator privileges...
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)

echo ============================================
echo  APtools - run local changes (dev mode)
echo ============================================

where npm >nul 2>&1
if errorlevel 1 (
  echo [X] npm not found. Install Node.js 20+ first.
  pause
  exit /b 1
)

if not exist "node_modules" (
  echo [*] node_modules missing, running npm install ...
  call npm install
  if errorlevel 1 (
    echo [X] npm install failed.
    pause
    exit /b 1
  )
)

set "PATH=%USERPROFILE%\.cargo\bin;%PATH%"

echo [*] Stopping old dev server on port 1420 / old app ...
powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 1420 -State Listen -ErrorAction SilentlyContinue | ForEach-Object { $p = Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue; if ($p -and $p.ProcessName -eq 'node') { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue } }" >nul 2>&1
taskkill /F /IM aptools.exe >nul 2>&1

echo [*] Starting tauri dev. First build can take a few minutes...
echo [*] Close the APtools window to stop.
echo.
call npm run tauri dev

echo.
echo [*] APtools exited.
pause
