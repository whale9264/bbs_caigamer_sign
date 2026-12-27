@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8

echo ============================================
echo   打开浏览器登录菜玩社区（只需做一次）
echo   登录态会保存在 edge_profile 文件夹里
echo ============================================
echo.

python bbs_caigamer_sign.py --login
set RC=!errorlevel!

echo.
if !RC! EQU 0 (
    echo [完成] 登录态已保存。
) else (
    echo [提示] 登录没有完成，可以再运行一次。
)
set CLOSE_DELAY=5
timeout /t !CLOSE_DELAY! >nul
exit /b !RC!
