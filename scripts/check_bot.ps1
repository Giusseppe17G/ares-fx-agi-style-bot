[CmdletBinding(PositionalBinding = $false)]
param(
    # Bot configuration outside the repository (DEMO_ONLY=True).
    [string]$Config = "C:\ares-config\bot.ini",
    # Worktree pinned at the freeze commit; by default ..\ares-forward-v1.
    [string]$Worktree = "",
    [string]$TaskName = "AresForwardTracking"
)

# One-screen diagnosis: why the bot is or is not trading on the demo account.
# Read only: it never changes the configuration and never sends an order.
# Exit code 0 when every check is OK, 1 when something needs fixing.
$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $repoRoot
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$venvPython = Join-Path $repoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    Write-Host "[MAL] Python: no existe .venv. Ejecuta scripts\windows_setup.ps1"
    exit 1
}
foreach ($name in @("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")) {
    if (-not [Environment]::GetEnvironmentVariable($name, "Process")) {
        $value = [Environment]::GetEnvironmentVariable($name, "User")
        if ($value) { [Environment]::SetEnvironmentVariable($name, $value, "Process") }
    }
}

Write-Host "=== Tarea programada ==="
$task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
$taskOk = $true
if (-not $task) {
    Write-Host "[MAL] La tarea $TaskName no existe. Ejecuta scripts\enable_demo_trading.ps1"
    $taskOk = $false
} else {
    $info = Get-ScheduledTaskInfo -TaskName $TaskName
    $trigger = $task.Triggers | Select-Object -First 1
    $daily = $trigger.CimClass.CimClassName -eq "MSFT_TaskDailyTrigger"
    Write-Host "Estado: $($task.State) - diaria: $daily - ultima: $($info.LastRunTime) (resultado $($info.LastTaskResult)) - proxima: $($info.NextRunTime)"
    if ($task.State -eq "Disabled") { Write-Host "[MAL] La tarea esta deshabilitada."; $taskOk = $false }
    if (-not $daily) { Write-Host "[MAL] La tarea no es diaria. Ejecuta scripts\enable_demo_trading.ps1"; $taskOk = $false }
}

$log = Get-ChildItem (Join-Path $repoRoot "data\logs\forward") -Filter "routine-*.log" -ErrorAction SilentlyContinue |
    Sort-Object LastWriteTime | Select-Object -Last 1
if ($log) {
    Write-Host ""
    Write-Host "=== Final del ultimo log ($($log.Name)) ==="
    Get-Content $log.FullName -Tail 12
}

Write-Host ""
$env:PYTHONPATH = "src/python"
$env:PYTHONIOENCODING = "utf-8"
$arguments = @("-m", "agi_style_forex_bot_mt5.research.daily_fx.forward_doctor", "check",
    "--project", $repoRoot, "--config", $Config)
if ($Worktree) { $arguments += @("--worktree", $Worktree) }
& $venvPython @arguments
$code = $LASTEXITCODE
if (-not $taskOk -and $code -eq 0) { $code = 1 }
exit $code
