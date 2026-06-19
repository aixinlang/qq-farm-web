@echo off
setlocal
chcp 65001 >nul

set "WORKDIR=%~dp0"
set "PYTHON=%WORKDIR%\.venv\Scripts\python.exe"
if not exist "%PYTHON%" set "PYTHON=py"

cd /d "%WORKDIR%"
if errorlevel 1 (
    echo [ERROR] Failed to enter project directory: %WORKDIR%
    pause
    exit /b 1
)

if not exist "%WORKDIR%config" mkdir "%WORKDIR%config"
if not exist "%WORKDIR%results" mkdir "%WORKDIR%results"

echo ============================================================
echo   ETF基金轮动看板 - 一键启动
echo ============================================================
echo   访问地址: http://127.0.0.1:8000
echo   局域网访问: http://本机IP:8000
echo   默认账号: admin
echo   默认密码: admin
echo ============================================================
echo.
echo [1/2] 生成最新静态看板数据...
"%PYTHON%" "%WORKDIR%dashboards\etf_rotation_dashboard\build_dashboard.py"
if errorlevel 1 (
    echo [ERROR] 看板数据生成失败
    pause
    exit /b 1
)

echo.
echo [2/2] 启动带登录保护的 Web 服务...
echo 浏览器打开 http://127.0.0.1:8000 后登录。
echo 停止服务请在本窗口按 Ctrl+C。
echo.
"%PYTHON%" "%WORKDIR%src\web_server.py" --host 0.0.0.0 --port 8000

pause
