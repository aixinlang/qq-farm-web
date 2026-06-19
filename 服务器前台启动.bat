@echo off
setlocal
chcp 65001 >nul

set "WORKDIR=%~dp0"
cd /d "%WORKDIR%"
if errorlevel 1 (
    echo [ERROR] Failed to enter project directory: %WORKDIR%
    pause
    exit /b 1
)

if not exist "%WORKDIR%config" mkdir "%WORKDIR%config"

set "PYTHON=%WORKDIR%\.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
    echo [INFO] Creating local Python virtual environment...
    python -m venv "%WORKDIR%\.venv"
    if errorlevel 1 (
        py -3 -m venv "%WORKDIR%\.venv"
    )
)

if not exist "%PYTHON%" (
    echo [ERROR] Python is not installed or not in PATH.
    echo Please install Python 3.12 for Windows, then run this file again.
    pause
    exit /b 1
)

echo ============================================================
echo   ETF基金轮动看板 - 腾讯云服务器前台启动
echo ============================================================
echo   本机访问: http://127.0.0.1:8000
echo   公网访问: http://101.34.72.123:8000
echo   默认账号: admin
echo   默认密码: admin
echo ============================================================
echo.
echo 停止服务请在本窗口按 Ctrl+C。
echo.
"%PYTHON%" "%WORKDIR%src\web_server.py" --host 0.0.0.0 --port 8000

pause
