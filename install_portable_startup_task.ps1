$ErrorActionPreference = "Stop"

$project = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = Join-Path $project "runtime\python.exe"
$script = Join-Path $project "src\web_server.py"

if (!(Test-Path $python)) {
    throw "Portable Python was not found: $python"
}

$taskName = "ETF Rotation Dashboard Portable"
$argument = "`"$script`" --host 0.0.0.0 --port 8000"
$action = New-ScheduledTaskAction -Execute $python -Argument $argument -WorkingDirectory $project
$trigger = New-ScheduledTaskTrigger -AtStartup
$principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
Start-ScheduledTask -TaskName $taskName

Write-Host "Installed startup task: ETF Rotation Dashboard Portable"
Write-Host "Public URL: http://101.34.72.123:8000"
