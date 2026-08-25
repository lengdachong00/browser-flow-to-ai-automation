@echo off
title Google Ads Dedicated Chrome
cd /d "%~dp0"
python --version >nul 2>&1
if errorlevel 1 goto no_python
python google_ads_one_click.py --browser-only
if errorlevel 1 goto failed
goto finished

:no_python
echo Python 3.11 or 3.12 is required. Enable "Add Python to PATH" during installation.
goto failed

:failed
echo.
pause
exit /b 1

:finished
echo.
pause
