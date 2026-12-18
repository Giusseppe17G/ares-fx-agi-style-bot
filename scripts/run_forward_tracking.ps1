[CmdletBinding(PositionalBinding = $false)]
param(
    # Bot configuration outside the repository (DEMO_ONLY=True).
    [Parameter(Mandatory = $true)][string]$Config,
    # Worktree pinned at the freeze commit; by default ..\ares-forward-v1.
    [string]$Worktree = "",
    # Send the messages; TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID come from the environment.
    [switch]$Telegram,
    # Use the exports and swap snapshots already on disk (MT5 closed).
    [switch]$SkipMt5,
    # Only send a test message to check the Telegram setup.
    [switch]$TestTelegram
)

# Routine of the forward value book: export the 9 pairs, capture the broker
# swap, download new inflation when due, run the tracker from the frozen
# worktree, mirror the book on the demo account (only when
# DEMO_EXECUTION_ENABLED=True) and send the Telegram messages.
# Exit codes: 0 done, 2 stopped (the alert says why), 3 MT5 unavailable,
# 4 a Telegram message was not sent (retried on the next run).
$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $repoRoot

$venvPython = Join-Path $repoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    Write-Host "Virtual environment not found. Run scripts\windows_setup.ps1 first."
    exit 2
}
if (-not (Test-Path -LiteralPath $Config -PathType Leaf)) {
    Write-Host "Config file not found: $Config"
    exit 2
}
if (-not $Worktree) {
    $Worktree = Join-Path (Split-Path $repoRoot -Parent) "ares-forward-v1"
}
if (-not $TestTelegram -and -not (Test-Path -LiteralPath $Worktree -PathType Container)) {
    Write-Host "Frozen worktree not found: $Worktree (see docs\COMANDOS_SEGUIMIENTO.md, step 1)."
    exit 2
}

# MT5 must be open for the export and the demo orders: start it when it is closed (after a reboot).
if (-not $SkipMt5 -and -not $TestTelegram) {
    . (Join-Path $PSScriptRoot "mt5_helpers.ps1")
    if (Start-Mt5 -RepoRoot $repoRoot) {
        # Returns at once when MT5 is already logged in; waits for a terminal that is still starting.
        $env:PYTHONPATH = "src/python"
        & $venvPython -m agi_style_forex_bot_mt5.research.daily_fx.forward_doctor wait-mt5 --timeout 180 | Out-Null
    }
}

$logDir = Join-Path $repoRoot "data\logs\forward"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$log = Join-Path $logDir "routine-$(Get-Date -Format yyyyMMdd-HHmmss).log"

# setx only reaches new sessions; read the Telegram variables from the user scope when missing.
foreach ($name in @("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")) {
    if (-not [Environment]::GetEnvironmentVariable($name, "Process")) {
        $value = [Environment]::GetEnvironmentVariable($name, "User")
        if ($value) { [Environment]::SetEnvironmentVariable($name, $value, "Process") }
    }
}
$env:PYTHONPATH = "src/python"
$env:PYTHONIOENCODING = "utf-8"
$arguments = @(
    "-m", "agi_style_forex_bot_mt5.research.daily_fx.forward_routine",
    "--project", $repoRoot,
    "--worktree", $Worktree,
    "--config", (Resolve-Path -LiteralPath $Config).ProviderPath
)
if ($Telegram) { $arguments += "--telegram" }
if ($SkipMt5) { $arguments += "--skip-mt5" }
if ($TestTelegram) { $arguments += "--test-telegram" }

# Python writes errors to stderr; keep them in the log instead of stopping here.
$ErrorActionPreference = "Continue"
& $venvPython @arguments 2>&1 | ForEach-Object { "$_" } | Tee-Object -FilePath $log
$code = $LASTEXITCODE
Write-Host "Forward tracking routine exited with code $code (log: $log)"
exit $code
