@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8

echo ============================================
echo   菜玩社区 bbs.caigamer.cn 自动签到
echo ============================================
echo.

python bbs_caigamer_sign.py %*
set RC=!errorlevel!

echo.
if !RC! EQU 0 (
    echo [完成] 签到流程结束。
) else (
    echo [失败] 签到没有成功，详见 logs 文件夹里的日志。
)
echo.
set CLOSE_DELAY=8
echo 窗口将在 !CLOSE_DELAY! 秒后自动关闭...
timeout /t !CLOSE_DELAY! >nul
exit /b !RC!
