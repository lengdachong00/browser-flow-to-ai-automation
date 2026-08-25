@echo off
title Remove Legacy Google Shortcuts
cd /d "%~dp0"
python cleanup_legacy_google_shortcuts.py
echo.
pause
