@echo off
setlocal
cd /d "%~dp0"

echo ============================================
echo  APtools - Game Data preview (Vite dev)
echo  Tabs:  Home Kibo / Mounts / Probability
echo ============================================
echo.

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

echo [*] Stopping old dev server on port 1420 ...
powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 1420 -State Listen -ErrorAction SilentlyContinue | ForEach-Object { $p = Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue; if ($p -and $p.ProcessName -eq 'node') { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue } }" >nul 2>&1

echo [*] Opening http://127.0.0.1:1420/ in ~8s (game data module) ...
start "" cmd /c "timeout /t 8 /nobreak >nul & start "" http://127.0.0.1:1420/"

echo [*] Starting dev server. Keep this window open; close it to stop.
echo.
call npm run dev

echo.
echo [*] Dev server stopped.
pause
