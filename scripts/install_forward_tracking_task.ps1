[CmdletBinding(PositionalBinding = $false)]
param(
    # Bot configuration outside the repository (DEMO_ONLY=True).
    [string]$Config = "",
    # When the routine runs. "Daily" (the default) keeps the demo account in step
    # with the paper book every day, so a stop loss, take-profit or rebalance is
    # mirrored the next morning. The tracker always drops the last bar (it may be
    # forming), so a weekday name runs it once a week instead.
    [ValidateSet("Daily", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")]
    [string]$Day = "Daily",
    [string]$At = "10:00",
    # Worktree pinned at the freeze commit; by default ..\ares-forward-v1.
    [string]$Worktree = "",
    [string]$TaskName = "AresForwardTracking",
    # Send the messages; set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID with setx first.
    [switch]$Telegram,
    # Also run 3 minutes after you log on (after a reboot of the server).
    [switch]$AtLogon,
    # Delete the scheduled task instead of creating it.
    [switch]$Remove
)

# Registers a Windows task (daily by default) that runs scripts\run_forward_tracking.ps1.
# It runs only while you are logged on, because MT5 needs your desktop session;
# a run missed while the PC was off starts as soon as it is available. After
# setx, sign out and back in so the task sees the Telegram variables.
# Demo orders are sent only when DEMO_EXECUTION_ENABLED=True (scripts\enable_demo_trading.ps1).
$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path

if ($Remove) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Scheduled task $TaskName removed."
    exit 0
}
if (-not $Config -or -not (Test-Path -LiteralPath $Config -PathType Leaf)) {
    Write-Host "Config file not found: $Config"
    exit 2
}
if ($Telegram -and (-not [Environment]::GetEnvironmentVariable("TELEGRAM_BOT_TOKEN", "User") -or
        -not [Environment]::GetEnvironmentVariable("TELEGRAM_CHAT_ID", "User"))) {
    Write-Host "Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID with setx first (see docs\COMANDOS_SEGUIMIENTO.md)."
    exit 2
}

$script = Join-Path $repoRoot "scripts\run_forward_tracking.ps1"
$configFull = (Resolve-Path -LiteralPath $Config).ProviderPath
$argument = "-NoProfile -ExecutionPolicy Bypass -File `"$script`" -Config `"$configFull`""
if ($Worktree) {
    if (-not (Test-Path -LiteralPath $Worktree -PathType Container)) {
        Write-Host "Frozen worktree not found: $Worktree"
        exit 2
    }
    $argument += " -Worktree `"$((Resolve-Path -LiteralPath $Worktree).ProviderPath)`""
}
if ($Telegram) { $argument += " -Telegram" }

$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $argument -WorkingDirectory $repoRoot
$triggers = @()
if ($Day -eq "Daily") {
    $triggers += New-ScheduledTaskTrigger -Daily -At $At
} else {
    $triggers += New-ScheduledTaskTrigger -Weekly -DaysOfWeek $Day -At $At
}
if ($AtLogon) {
    $logon = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
    $logon.Delay = "PT3M"
    $triggers += $logon
}
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 2)
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggers -Settings $settings `
    -Principal $principal -Description "Forward value book: paper tracking and demo-only execution" -Force | Out-Null
Write-Host "Scheduled task $TaskName registered: $Day at $At. Test it now with:"
Write-Host "  Start-ScheduledTask -TaskName $TaskName"
