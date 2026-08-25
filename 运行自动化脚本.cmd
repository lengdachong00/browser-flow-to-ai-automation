@echo off
title Browser Automation Workflow Launcher
cd /d "%~dp0"
python workflow_launcher.py
if errorlevel 1 (
  echo.
  echo Workflow launch failed. Keep this window for troubleshooting.
)
echo.
pause
