@echo off
cd /d "%~dp0"
set ok=1
if exist "APtools.exe" (echo [OK] APtools.exe) else (echo [X] missing APtools.exe & set ok=0)
if exist "engine\live_tracker.py" (echo [OK] engine folder) else (echo [X] missing engine folder & set ok=0)
if exist "python\python.exe" (echo [OK] python runtime) else (echo [X] missing python runtime & set ok=0)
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
if exist "python\python.exe" (
  python\python.exe -I -B -c "import windows_capture, cv2, numpy, PIL; from rapidocr_onnxruntime import RapidOCR; RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)"
  if errorlevel 1 (echo [X] OCR failed & set ok=0) else (echo [OK] OCR)
)
if "%ok%"=="1" (
  echo.
  echo Environment OK. Double-click APtools.exe or the launcher bat to start.
) else (
  echo.
  echo Please extract the WHOLE zip into ONE folder. Do not move APtools.exe alone.
)
pause
