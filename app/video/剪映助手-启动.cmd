@echo off
chcp 65001 >nul
title Jianying Agent
cd /d "%~dp0"
echo.
echo ============================================
echo   Jianying Agent
echo   Let the workbench import projects into
echo   YOUR OWN Jianying Pro.
echo ============================================
echo.
echo Starting. Keep this window OPEN.
echo Closing this window stops the agent.
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0jianying_agent.ps1"
echo.
echo Agent stopped.
pause
