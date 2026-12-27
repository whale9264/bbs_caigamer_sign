@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8

echo ============================================
echo   打包成 exe（dist\菜玩签到.exe）
echo ============================================
echo.

python -m pip show pyinstaller >nul 2>&1
if errorlevel 1 (
    echo 未检测到 PyInstaller，正在安装...
    python -m pip install pyinstaller -i https://pypi.tuna.tsinghua.edu.cn/simple
    if errorlevel 1 (
        echo [失败] PyInstaller 安装失败。
        set CLOSE_DELAY=15
        timeout /t !CLOSE_DELAY! >nul
        exit /b 1
    )
)

python -m PyInstaller --noconfirm --clean --onefile --console --name "菜玩签到" ^
    --collect-all playwright ^
    --add-data "config.json;." ^
    --runtime-tmpdir "." ^
    --distpath dist ^
    --workpath _draft\tmp\build_onefile ^
    --specpath _draft\tmp\build_onefile ^
    bbs_caigamer_sign.py
if errorlevel 1 (
    echo.
    echo [失败] 打包失败，请查看上面的错误信息。
    set CLOSE_DELAY=20
    timeout /t !CLOSE_DELAY! >nul
    exit /b 1
)

echo.
echo [完成] 已生成 dist\菜玩签到.exe
echo        注意：把 config.json 一起放到 exe 同目录下再运行。
echo.
set CLOSE_DELAY=8
timeout /t !CLOSE_DELAY! >nul
exit /b 0
