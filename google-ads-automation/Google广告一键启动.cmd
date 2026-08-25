@echo off
title Google Ads Automation
cd /d "%~dp0"
python --version >nul 2>&1
if errorlevel 1 goto no_python
python google_ads_one_click.py
if errorlevel 1 goto run_failed
goto finished

:no_python
echo.
echo Python 3.11 or 3.12 is required. Enable "Add Python to PATH" during installation.
echo https://www.python.org/downloads/
goto failed

:run_failed
echo.
echo Automation failed. Keep this window and the diagnostics folder for troubleshooting.

:failed
echo.
pause
exit /b 1

:finished
echo.
pause
