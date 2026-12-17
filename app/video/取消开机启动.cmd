@echo off
rem Remove the auto-start shortcut created by ??????.cmd
chcp 65001 >nul

set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
set "LNK=%STARTUP%\JianyingAgent.lnk"

if exist "%LNK%" (
    del /f /q "%LNK%"
    echo Auto-start removed.
) else (
    echo Auto-start was not enabled.
)

echo.
pause
