@echo off
chcp 65001 >nul
title FB广告自动化 - 一键启动
cd /d "%~dp0"
python --version >nul 2>&1
if errorlevel 1 (
  echo.
  echo [缺少 Python] 请先安装 Python 3.11 或 3.12，并勾选 Add Python to PATH。
  echo 下载地址：https://www.python.org/downloads/
  echo.
  pause
  exit /b 1
)
python one_click.py
if errorlevel 1 (
  echo.
  echo 运行遇到错误。请保留本窗口文字和 screenshots\failure.png，交给维护人员。
)
echo.
pause
