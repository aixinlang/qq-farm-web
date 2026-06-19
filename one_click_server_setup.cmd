@echo off
setlocal

set "WORKDIR=%~dp0"
set "PYTHON=%WORKDIR%runtime\python.exe"
set "PORT=8088"

net session >nul 2>&1
if not "%errorlevel%"=="0" (
    echo Requesting administrator permission...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)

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
echo ETF Rotation Dashboard - One Click Server Setup
echo ============================================================
echo This script will:
echo   1. Try to enable Windows firewall service
echo   2. Open TCP ports 8000 and 8088
echo   3. Start dashboard on port %PORT%
echo ============================================================
echo.

echo [1/3] Enabling Windows firewall service if possible...
sc config bfe start= auto >nul 2>&1
net start bfe >nul 2>&1
sc config mpssvc start= auto >nul 2>&1
net start mpssvc >nul 2>&1

echo [2/3] Adding Windows firewall rules...
netsh advfirewall firewall add rule name="ETF Dashboard 8000" dir=in action=allow protocol=TCP localport=8000 >nul 2>&1
netsh advfirewall firewall add rule name="ETF Dashboard 8088" dir=in action=allow protocol=TCP localport=8088 >nul 2>&1
echo Firewall rule command finished. If Windows firewall is disabled, this can be ignored.
echo.

echo [3/3] Starting dashboard...
echo Local:  http://127.0.0.1:%PORT%
echo Public: http://101.34.72.123:%PORT%
echo User:   admin
echo Pass:   admin
echo.
echo Keep this window open. Press Ctrl+C to stop.
echo ============================================================
echo.

"%PYTHON%" "%WORKDIR%src\web_server.py" --host 0.0.0.0 --port %PORT%

pause
