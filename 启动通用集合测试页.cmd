@echo off
setlocal
cd /d "%~dp0generic-collection-test"
where python >nul 2>nul
if errorlevel 1 (
  py serve_test_page.py
) else (
  python serve_test_page.py
)
if errorlevel 1 pause
endlocal
