@echo off
chcp 65001 >nul
cd /d "%~dp0.."

net session >nul 2>&1
if %errorlevel% neq 0 (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -ArgumentList '%*' -Verb RunAs"
    exit /b
)

echo ========================================================
echo   APTools 通用自动打怪/采集/飞行路线录制器（管理员模式）
echo   热键：F8 人工接管/交还 AI  ^|  F10 随时急停松键
echo ========================================================
echo.
if "%~1"=="" (
    echo 未传入参数，默认启动：蝴蝶灭族优化方案（xysg_butterfly_v2.json）
    echo 也可拖入任意计划 JSON，或运行：
    echo   python tools\universal_route_recorder.py --from-route xysg_bat_112_shiny --import-to-library
    echo.
    python tools\universal_route_recorder.py --plan tools\route_plans\xysg_butterfly_v2.json --import-to-library
) else (
    python tools\universal_route_recorder.py %*
)
echo.
pause
