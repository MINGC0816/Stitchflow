@echo off
chcp 65001 >nul
title Jianying Agent - Uninstall
cd /d "%~dp0"

echo.
echo ============================================================
echo   Jianying Agent - uninstall
echo ============================================================
echo.
echo This will stop the agent and remove it from this computer.
echo Your Jianying drafts are NOT touched.
echo.
choice /c YN /m "Continue"
if errorlevel 2 exit /b 0

echo.
echo [1/3] Stopping the agent...
powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command "Get-CimInstance Win32_Process -Filter \"Name='powershell.exe'\" | Where-Object { $_.CommandLine -like '*jianying_agent*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
echo        OK

echo [2/3] Removing auto-start...
set "LNK=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\JianyingAgent.lnk"
if exist "%LNK%" (
    del /f /q "%LNK%"
    echo        OK
) else (
    echo        Not registered, skipped
)

echo [3/3] Removing files...
if exist "%LOCALAPPDATA%\JianyingAgent" (
    rmdir /s /q "%LOCALAPPDATA%\JianyingAgent" >nul 2>&1
    echo        OK
) else (
    echo        Not installed, skipped
)

echo.
echo ============================================================
echo   Done. The agent has been removed.
echo ============================================================
echo.
pause
