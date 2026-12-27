@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8

echo ============================================
echo   安装依赖：playwright==1.49.1
echo   （使用系统已装的 Edge，无需下载内核）
echo ============================================
echo.

python -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
if errorlevel 1 (
    echo.
    echo [失败] 依赖安装失败，请检查网络或 Python 环境。
    echo.
    set CLOSE_DELAY=15
    timeout /t !CLOSE_DELAY! >nul
    exit /b 1
)

echo.
echo [完成] 依赖已安装好，可以运行「登录.bat」了。
echo.
set CLOSE_DELAY=5
timeout /t !CLOSE_DELAY! >nul
exit /b 0
