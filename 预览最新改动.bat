@echo off
setlocal
cd /d "%~dp0"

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
