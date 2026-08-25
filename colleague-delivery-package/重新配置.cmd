@echo off
chcp 65001 >nul
title FB广告自动化 - 重新配置
cd /d "%~dp0"
python one_click.py --configure
if errorlevel 1 pause
