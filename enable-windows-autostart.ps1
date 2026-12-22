param(
    [string]$Distro = "Ubuntu",
    [string]$TaskName = "Start-WSL2-Gemini-MCP"
)

# Run once in Windows PowerShell (as Administrator) to auto-start WSL2 on Windows login
# so that systemd inside WSL2 immediately brings up gemini-wsl-mcp.service & watchdog.

$Action   = New-ScheduledTaskAction -Execute "wsl.exe" -Argument "-d $Distro --exec /bin/sh -c 'sleep infinity'"
$Trigger  = New-ScheduledTaskTrigger -AtLogOn
$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit (New-TimeSpan -Days 0)

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -RunLevel Highest `
    -Force

Write-Host "Scheduled task '$TaskName' registered for WSL2 distro '$Distro'."
Write-Host "WSL2 and gemini-wsl-mcp.service will now start automatically on Windows login."
