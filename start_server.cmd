@echo off
setlocal

set "WORKDIR=%~dp0"
cd /d "%WORKDIR%"
if errorlevel 1 (
    echo [ERROR] Failed to enter project directory: %WORKDIR%
    pause
    exit /b 1
)

set "PYTHON=python"
if exist "%WORKDIR%\.venv\Scripts\python.exe" set "PYTHON=%WORKDIR%\.venv\Scripts\python.exe"

echo ============================================================
echo ETF Rotation Dashboard
echo ============================================================
echo Local:  http://127.0.0.1:8000
echo Public: http://101.34.72.123:8000
echo User:   admin
echo Pass:   admin
echo ============================================================
echo.
echo If this is the first run, installing requirements may take a few minutes.
echo.

"%PYTHON%" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Failed to install requirements.
    pause
    exit /b 1
)

"%PYTHON%" src\web_server.py --host 0.0.0.0 --port 8000

pause
