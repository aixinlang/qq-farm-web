$ErrorActionPreference = "Stop"

$project = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = Join-Path $project ".venv\Scripts\python.exe"
$script = Join-Path $project "src\web_server.py"

if (!(Test-Path $python)) {
    Write-Host "[INFO] Creating local Python virtual environment..."
    try {
        python -m venv (Join-Path $project ".venv")
    } catch {
        py -3 -m venv (Join-Path $project ".venv")
    }
}

if (!(Test-Path $python)) {
    throw "Python is not installed or not in PATH. Install Python 3.12 first."
}

$taskName = "ETF Rotation Dashboard"
$argument = "`"$script`" --host 0.0.0.0 --port 8000"
$action = New-ScheduledTaskAction -Execute $python -Argument $argument -WorkingDirectory $project
$trigger = New-ScheduledTaskTrigger -AtStartup
$principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
Start-ScheduledTask -TaskName $taskName

Write-Host "============================================================"
Write-Host "  ETF Rotation Dashboard installed as a startup task."
Write-Host "============================================================"
Write-Host "  Local:  http://127.0.0.1:8000"
Write-Host "  Public: http://101.34.72.123:8000"
Write-Host "  User:   admin"
Write-Host "  Pass:   admin"
Write-Host "============================================================"
