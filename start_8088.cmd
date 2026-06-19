@echo off
setlocal

set "WORKDIR=%~dp0"
set "PYTHON=%WORKDIR%runtime\python.exe"
set "PORT=8088"

cd /d "%WORKDIR%"
if errorlevel 1 (
    echo [ERROR] Failed to enter project directory: %WORKDIR%
    pause
    exit /b 1
)

if not exist "%PYTHON%" (
    echo [ERROR] Portable Python was not found:
    echo %PYTHON%
    pause
    exit /b 1
)

echo ============================================================
echo ETF Rotation Dashboard - Port 8088
echo ============================================================
echo Local:  http://127.0.0.1:%PORT%
echo Public: http://101.34.72.123:%PORT%
echo User:   admin
echo Pass:   admin
echo ============================================================
echo.

"%PYTHON%" "%WORKDIR%src\web_server.py" --host 0.0.0.0 --port %PORT%

pause
