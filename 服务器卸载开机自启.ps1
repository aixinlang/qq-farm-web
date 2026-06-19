$ErrorActionPreference = "SilentlyContinue"
Unregister-ScheduledTask -TaskName "ETF Rotation Dashboard" -Confirm:$false
Write-Host "ETF Rotation Dashboard startup task removed."
