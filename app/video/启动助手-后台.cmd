@echo off
rem Start the Jianying Agent in the background (no terminal window stays open).
rem Safe to run repeatedly: a second run detects the running agent and exits.
chcp 65001 >nul
cd /d "%~dp0"

set "AGENT=%~dp0jianying_agent.ps1"
set "LOGDIR=%LOCALAPPDATA%\JianyingAgent\logs"

if not exist "%AGENT%" (
    echo [ERROR] jianying_agent.ps1 not found next to this file.
    pause
    exit /b 1
)

if not exist "%LOGDIR%" mkdir "%LOGDIR%" >nul 2>&1

powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command ^
  "Start-Process powershell -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-WindowStyle','Hidden','-File','%AGENT%','-Quiet' -WindowStyle Hidden"

powershell -NoProfile -Command "Start-Sleep -Seconds 3"

rem Verify it came up
powershell -NoProfile -Command ^
  "try{ $r=Invoke-WebRequest -Uri 'http://127.0.0.1:8799/health' -UseBasicParsing -TimeoutSec 5; if($r.StatusCode -eq 200){ Write-Host 'Jianying Agent is running.' -ForegroundColor Green; exit 0 } }catch{}; Write-Host 'Agent did not start. Check the log folder.' -ForegroundColor Red; exit 1"

echo.
echo The agent keeps running in the background.
echo Closing this window is fine.
echo.
pause
