[CmdletBinding(PositionalBinding = $false)]
param(
    # Bot configuration outside the repository (DEMO_ONLY=True).
    [string]$Config = "C:\ares-config\bot.ini",
    # Demo login; by default the account connected in MetaTrader 5 (it must be a demo account).
    [long]$Login = 0,
    # Worktree pinned at the freeze commit; by default ..\ares-forward-v1.
    [string]$Worktree = "",
    # Time of the daily run.
    [string]$At = "10:00"
)

# Everything needed for the bot to trade on the DEMO account, in one command:
#   1. writes DEMO_EXECUTION_ENABLED=True and the connected demo login to the
#      configuration (a backup is kept; a real account is refused);
#   2. registers the daily scheduled task with Telegram;
#   3. runs the routine now (it opens the paper book's positions on the demo account);
#   4. prints the diagnosis.
# MetaTrader 5 must be open, logged in to the demo account, with Algo Trading on.
$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $repoRoot
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$venvPython = Join-Path $repoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    Write-Host "No existe .venv. Ejecuta scripts\windows_setup.ps1 primero."
    exit 2
}
if (-not (Test-Path -LiteralPath $Config -PathType Leaf)) {
    Write-Host "No existe el archivo de configuracion: $Config"
    exit 2
}
$common = @{ Config = $Config }
if ($Worktree) { $common.Worktree = $Worktree }

Write-Host "=== 1/4 Activando la ejecucion en la cuenta DEMO ==="
$env:PYTHONPATH = "src/python"
$env:PYTHONIOENCODING = "utf-8"
$arguments = @("-m", "agi_style_forex_bot_mt5.research.daily_fx.forward_doctor", "enable-demo", "--config", $Config)
if ($Login -gt 0) { $arguments += @("--login", "$Login") }
$ErrorActionPreference = "Continue"
& $venvPython @arguments 2>&1 | ForEach-Object { "$_" }
$enabled = $LASTEXITCODE
$ErrorActionPreference = "Stop"
if ($enabled -ne 0) {
    Write-Host "No se activo. Abre MT5 con la cuenta demo (o pasa -Login 12345678) y repite."
    exit 2
}

Write-Host "=== 2/4 Registrando la tarea diaria ($At) con Telegram ==="
$telegram = [Environment]::GetEnvironmentVariable("TELEGRAM_BOT_TOKEN", "User") -and
    [Environment]::GetEnvironmentVariable("TELEGRAM_CHAT_ID", "User")
if ($telegram) {
    & (Join-Path $PSScriptRoot "install_forward_tracking_task.ps1") @common -Day Daily -At $At -Telegram
} else {
    Write-Host "Aviso: faltan TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID (setx). La tarea se registra sin Telegram."
    & (Join-Path $PSScriptRoot "install_forward_tracking_task.ps1") @common -Day Daily -At $At
}

Write-Host "=== 3/4 Ejecutando la rutina ahora ==="
if ($telegram) {
    & (Join-Path $PSScriptRoot "run_forward_tracking.ps1") @common -Telegram
} else {
    & (Join-Path $PSScriptRoot "run_forward_tracking.ps1") @common
}
Write-Host "La rutina termino con codigo $LASTEXITCODE (0 = bien)."

Write-Host "=== 4/4 Diagnostico ==="
& (Join-Path $PSScriptRoot "check_bot.ps1") @common
exit $LASTEXITCODE
