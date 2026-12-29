# Restarts the listener on Windows, and sets up the scheduled task that keeps it running.
# The task starts it, never the caller: a listener started from an agent's shell can die with that shell.
# To turn the listener off for good: restart.ps1 -Off
param([switch]$Off)
$ErrorActionPreference = 'Stop'
$name = 'HeyClaude'

if ($Off) {
    Disable-ScheduledTask $name | Out-Null
} else {
    $action = New-ScheduledTaskAction -Execute (Join-Path $PSScriptRoot 'venv\Scripts\pythonw.exe') `
        -Argument "`"$(Join-Path $PSScriptRoot 'HeyClaude.py')`"" -WorkingDirectory $PSScriptRoot
    # Every minute; ignored if it is already running.
    $trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 1)
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -DontStopOnIdleEnd -StartWhenAvailable -Priority 5
    Register-ScheduledTask $name -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
}

Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" |
    Where-Object { $_.CommandLine -match 'HeyClaude\.py' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

# Remove stale bridge metadata so coding-agent hooks exit immediately while Talkdive is stopped.
Remove-Item (Join-Path $PSScriptRoot 'agent-bridge.json') -Force -ErrorAction SilentlyContinue
Remove-Item (Join-Path $PSScriptRoot 'agent-url.txt') -Force -ErrorAction SilentlyContinue

if ($Off) {
    'Listener off. Run restart.ps1 to turn it back on.'
} else {
    Start-ScheduledTask $name
    'Starting. HeyClaude.log says "listening on" when it is ready, usually within 15 s.'
}
