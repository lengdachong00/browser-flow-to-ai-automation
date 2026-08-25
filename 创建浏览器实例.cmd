@echo off
title Create Browser Automation Instance
cd /d "%~dp0"
python create_browser_instance.py
if errorlevel 1 (
  echo.
  echo Creation failed. Keep this window for troubleshooting.
  pause
)
