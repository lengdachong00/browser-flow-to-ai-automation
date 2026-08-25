@echo off
title Delete Browser Automation Instance
cd /d "%~dp0"
python delete_browser_instance.py
if errorlevel 1 (
  echo.
  echo Deletion failed. Keep this window for troubleshooting.
  pause
)
