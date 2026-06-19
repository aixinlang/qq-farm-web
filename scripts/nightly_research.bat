@echo off
setlocal
chcp 65001 >nul

set "WORKDIR=%~dp0.."
set "PYTHON=%WORKDIR%\.venv\Scripts\python.exe"
if not exist "%PYTHON%" set "PYTHON=py"
set "RESULTS_DIR=%WORKDIR%\results"
set "LOGFILE=%RESULTS_DIR%\scheduler_runs.log"

cd /d "%WORKDIR%"
if errorlevel 1 (
    echo [ERROR] Failed to enter working directory: %WORKDIR%
    exit /b 1
)
if not exist "%RESULTS_DIR%" mkdir "%RESULTS_DIR%"

echo ============================================================
echo [%DATE% %TIME%] Start nightly research pipeline
echo Order: download -^> backtest -^> signal -^> feishu
echo ============================================================
>> "%LOGFILE%" echo ============================================================
>> "%LOGFILE%" echo [%DATE% %TIME%] Start nightly research pipeline
>> "%LOGFILE%" echo Workdir: %WORKDIR%
>> "%LOGFILE%" echo Command: "%PYTHON%" "%WORKDIR%\src\run_all.py" --no-dashboard
>> "%LOGFILE%" echo ============================================================

"%PYTHON%" "%WORKDIR%\src\run_all.py" --no-dashboard >> "%LOGFILE%" 2>&1
set "EXITCODE=%ERRORLEVEL%"

if not "%EXITCODE%"=="0" (
    echo [ERROR] Pipeline failed with exit code %EXITCODE%
    >> "%LOGFILE%" echo [ERROR] Pipeline failed with exit code %EXITCODE%
    exit /b %EXITCODE%
)

echo ============================================================
echo [%DATE% %TIME%] Nightly research finished successfully
echo ============================================================
>> "%LOGFILE%" echo [%DATE% %TIME%] Nightly research finished successfully
>> "%LOGFILE%" echo ============================================================
exit /b 0
