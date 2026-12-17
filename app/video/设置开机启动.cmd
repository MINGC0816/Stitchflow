@echo off
rem Register the Jianying Agent to start automatically when you sign in.
rem Writes a shortcut into the current user's Startup folder (no admin needed).
rem To undo: run "??????.cmd".
chcp 65001 >nul
cd /d "%~dp0"

set "AGENT=%~dp0jianying_agent.ps1"
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
set "LNK=%STARTUP%\JianyingAgent.lnk"

if not exist "%AGENT%" (
    echo [ERROR] jianying_agent.ps1 not found next to this file.
    pause
    exit /b 1
)
if not exist "%STARTUP%" (
    echo [ERROR] Startup folder not found: %STARTUP%
    pause
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ws = New-Object -ComObject WScript.Shell;" ^
  "$s = $ws.CreateShortcut('%LNK%');" ^
  "$s.TargetPath = 'powershell.exe';" ^
  "$s.Arguments = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File \"%AGENT%\" -Quiet';" ^
  "$s.WorkingDirectory = '%~dp0';" ^
  "$s.WindowStyle = 7;" ^
  "$s.Description = 'Jianying Agent - import projects into local Jianying Pro';" ^
  "$s.Save();"

if exist "%LNK%" (
    echo.
    echo Registered: %LNK%
    echo The agent will start automatically next time you sign in.
    echo.
    echo To start it right now, run ????-??.cmd
) else (
    echo.
    echo [FAILED] Could not create the startup shortcut.
)

echo.
pause
