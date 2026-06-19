@echo off
setlocal

set "WORKDIR=%~dp0"
set "PYTHON=%WORKDIR%runtime\python.exe"

cd /d "%WORKDIR%"
if errorlevel 1 (
    echo [ERROR] Failed to enter project directory: %WORKDIR%
    pause
    exit /b 1
)

if not exist "%PYTHON%" (
    echo [ERROR] Portable Python was not found: %PYTHON%
    pause
    exit /b 1
)

echo ============================================================
echo ETF Rotation Dashboard - Portable
echo ============================================================
echo Local:  http://127.0.0.1:8000
echo Public: http://101.34.72.123:8000
echo User:   admin
echo Pass:   admin
echo ============================================================
echo.
echo Keep this window open. Press Ctrl+C to stop the server.
echo.

"%PYTHON%" "%WORKDIR%src\web_server.py" --host 0.0.0.0 --port 8000

pause
