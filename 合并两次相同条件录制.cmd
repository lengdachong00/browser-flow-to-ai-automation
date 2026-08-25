@echo off
chcp 65001 >nul
title 合并两次相同条件业务录制
cd /d "%~dp0"
set /p REC_A=请粘贴第一次录制 JSON 的完整路径：
set /p REC_B=请粘贴第二次录制 JSON 的完整路径：
set /p REC_S=可选：请粘贴定向补录 JSON 的完整路径（没有则直接 Enter）：
set /p MERGED_OUT=输出文件完整路径（例如桌面合并录制证据.json）：
if "%REC_S%"=="" (
  python merge_same_condition_recordings.py "%REC_A%" "%REC_B%" -o "%MERGED_OUT%"
) else (
  python merge_same_condition_recordings.py "%REC_A%" "%REC_B%" --supplement "%REC_S%" -o "%MERGED_OUT%"
)
echo.
pause
