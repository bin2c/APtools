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
if exist "WebView2\msedgewebview2.exe" goto wvready
for %%K in ("HKLM\SOFTWARE\WOW6432Node" "HKLM\SOFTWARE" "HKCU\Software") do (
  for /f "tokens=3" %%V in ('reg.exe query "%%~K\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}" /v pv 2^>nul') do if not "%%V"=="0.0.0.0" goto wvready
)
echo [X] Microsoft Edge WebView2 Runtime not detected.
echo Download Evergreen Runtime from https://developer.microsoft.com/zh-cn/microsoft-edge/webview2/
pause
exit /b 1
:wvready
echo [OK] WebView2
start "" "%~dp0APtools.exe"
