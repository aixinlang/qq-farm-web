$ErrorActionPreference = "SilentlyContinue"
Unregister-ScheduledTask -TaskName "ETF Rotation Dashboard" -Confirm:$false
Write-Host "Removed startup task: ETF Rotation Dashboard"
