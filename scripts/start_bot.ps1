[CmdletBinding(PositionalBinding = $false)]
param(
    # Bot configuration outside the repository (DEMO_ONLY=True); created with safe defaults when missing.
    [string]$Config = "C:\ares-config\bot.ini",
    # Time of the daily run.
    [string]$At = "10:00"
)

# Everything the bot needs, in order, without typing commands. Started by
# INICIAR_BOT.bat (double click). Safe to run again: each step skips what is
# already done.
#  1. Python environment, configuration and the one-time data files.
#  2. Telegram variables (asked once, stored in Windows, never in the repository).
#  3. MetaTrader 5 open, logged in, with Algo Trading on.
#  4. Demo execution on for the connected DEMO account (a real account is refused).
#  5. Daily scheduled task (and at logon, after a reboot).
#  6. The routine now, then the diagnosis on screen, on the Desktop and on Telegram.
$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $repoRoot
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
. (Join-Path $PSScriptRoot "mt5_helpers.ps1")

$FrozenCommit = "a81a4ca03c892d07b6d065c155e7b727bf7371bd"
$CpiCommit = "3750e45064a99b0452deb1423a416e4d5473a58e"
$CpiHash = "182BAA44C536079BEA07BB8700C37C85441C3D7D5F8E6DD68FB92FCB4A7815E8"
$Worktree = Join-Path (Split-Path $repoRoot -Parent) "ares-forward-v1"
$venvPython = Join-Path $repoRoot ".venv\Scripts\python.exe"
$env:PYTHONPATH = "src/python"
$env:PYTHONIOENCODING = "utf-8"

function Step([string]$Text) { Write-Host ""; Write-Host "=== $Text ===" -ForegroundColor Cyan }
function Stop-Here([string]$Text) {
    Write-Host ""
    Write-Host "DETENIDO: $Text" -ForegroundColor Red
    Write-Host "Corrigelo y vuelve a hacer doble clic en INICIAR_BOT.bat"
    exit 2
}
function Invoke-Doctor([string[]]$Arguments) {
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $output = & $venvPython -m agi_style_forex_bot_mt5.research.daily_fx.forward_doctor @Arguments 2>&1 | ForEach-Object { "$_" }
    $script:DoctorCode = $LASTEXITCODE
    $ErrorActionPreference = $previous
    return $output
}
function Get-Checks {
    $json = Invoke-Doctor @("check", "--project", $repoRoot, "--config", $Config, "--json")
    try { return (($json | Where-Object { $_ -notmatch "^Telegram:" }) -join "`n") | ConvertFrom-Json } catch { return @() }
}
function Test-Check($Checks, [string]$Name) {
    $item = $Checks | Where-Object { $_.name -eq $Name } | Select-Object -First 1
    return ($item -and $item.ok)
}

$logDir = Join-Path $repoRoot "data\logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
Start-Transcript -Path (Join-Path $logDir "start_bot-$(Get-Date -Format yyyyMMdd-HHmmss).log") | Out-Null
try {
    Step "1/6 Python, configuracion y datos"
    $needSetup = -not (Test-Path $venvPython)
    if (-not $needSetup) {
        # Windows PowerShell turns redirected stderr into errors; "Stop" would end the script here.
        $ErrorActionPreference = "Continue"
        & $venvPython -c "import MetaTrader5, numpy, pandas" 2>$null
        $needSetup = $LASTEXITCODE -ne 0
        $ErrorActionPreference = "Stop"
    }
    if ($needSetup) {
        Write-Host "Instalando el entorno de Python (solo la primera vez)..."
        & (Join-Path $PSScriptRoot "windows_setup.ps1")
        if (-not (Test-Path $venvPython)) { Stop-Here "no se pudo crear .venv (instala Python 3.11+ para todos los usuarios)" }
    }
    Write-Host "Python OK"
    if (-not (Test-Path -LiteralPath $Config)) {
        New-Item -ItemType Directory -Force -Path (Split-Path $Config -Parent) | Out-Null
        [IO.File]::WriteAllText($Config, "DEMO_ONLY=True`r`nLIVE_TRADING_APPROVED=False`r`nMT5_SERVER_TIME=NY_CLOSE`r`n")
        Write-Host "Configuracion creada: $Config"
    }
    New-Item -ItemType Directory -Force -Path data\runtime\forward, data\historical\forward, data\historical\worldbank | Out-Null
    $map = Join-Path $repoRoot "data\runtime\symbol_map_forward.json"
    if (-not (Test-Path $map)) {
        [IO.File]::WriteAllText($map, '{"AUDUSD": "AUDUSD", "USDCAD": "USDCAD", "USDCHF": "USDCHF", "USDDKK": "USDDKK", "GBPUSD": "GBPUSD", "USDJPY": "USDJPY", "USDNOK": "USDNOK", "NZDUSD": "NZDUSD", "USDSEK": "USDSEK"}')
    }
    if (-not (Test-Path (Join-Path $Worktree "docs\research\daily_fx_value_forward_v1\plan.json"))) {
        Write-Host "Creando la copia fija del seguimiento..."
        git fetch origin
        git worktree add $Worktree $FrozenCommit
        if ($LASTEXITCODE -ne 0) { Stop-Here "no se pudo crear $Worktree" }
    }
    $cpi = Join-Path $repoRoot "data\historical\worldbank\cpi.csv"
    if (-not (Test-Path $cpi)) {
        Write-Host "Descargando el archivo de inflacion fijado..."
        $cpiRepo = "C:\ares-data\cpi"
        if (-not (Test-Path $cpiRepo)) { git clone -c core.autocrlf=false https://github.com/datasets/cpi.git $cpiRepo }
        git -C $cpiRepo checkout $CpiCommit
        Copy-Item (Join-Path $cpiRepo "data\cpi.csv") $cpi
        if ((Get-FileHash $cpi -Algorithm SHA256).Hash -ne $CpiHash) {
            Remove-Item $cpi
            Stop-Here "la huella de cpi.csv no coincide"
        }
    }
    Write-Host "Configuracion y datos OK"

    Step "2/6 Telegram"
    foreach ($name in @("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")) {
        $value = [Environment]::GetEnvironmentVariable($name, "User")
        if (-not $value) {
            $value = Read-Host "Escribe $name (Enter para seguir sin Telegram)"
            if ($value) { [Environment]::SetEnvironmentVariable($name, $value.Trim(), "User") }
        }
        if ($value) { [Environment]::SetEnvironmentVariable($name, $value.Trim(), "Process") }
    }
    $telegram = [bool]($env:TELEGRAM_BOT_TOKEN -and $env:TELEGRAM_CHAT_ID)
    Write-Host $(if ($telegram) { "Telegram OK" } else { "Sin Telegram (puedes configurarlo la proxima vez)" })

    Step "3/6 MetaTrader 5"
    if (-not (Start-Mt5 -RepoRoot $repoRoot)) { Stop-Here "MetaTrader 5 no esta instalado" }
    Invoke-Doctor @("wait-mt5", "--timeout", "180") | Out-Null
    if ($DoctorCode -ne 0) { Stop-Here "MT5 no tiene una cuenta conectada. Inicia sesion en tu cuenta DEMO en MT5" }
    $checks = Get-Checks
    if (-not (Test-Check $checks "Cuenta es demo")) { Stop-Here "la cuenta conectada en MT5 NO es demo; el bot solo opera en demo" }
    if (-not (Test-Check $checks "Algo Trading encendido")) {
        # Only now, with the account verified as DEMO, restart MT5 with Algo Trading on.
        Start-Mt5 -RepoRoot $repoRoot -EnableAlgoTrading | Out-Null
        Invoke-Doctor @("wait-mt5", "--timeout", "180") | Out-Null
        $checks = Get-Checks
        if (-not (Test-Check $checks "Cuenta es demo")) {
            Get-Process -Name "terminal64" -ErrorAction SilentlyContinue | Stop-Process -Force
            Stop-Here "tras reiniciar, MT5 no esta en una cuenta demo; se cerro MT5 por seguridad"
        }
        if (-not (Test-Check $checks "Algo Trading encendido")) {
            Stop-Here "Algo Trading sigue apagado. Pulsa el boton 'Algo Trading' en MT5 (queda en verde y se recuerda)"
        }
    }
    Write-Host "MT5 conectado a la cuenta demo, Algo Trading encendido"

    Step "4/6 Ejecucion en la cuenta DEMO"
    Invoke-Doctor @("enable-demo", "--config", $Config) | ForEach-Object { Write-Host $_ }
    if ($DoctorCode -ne 0) { Stop-Here "no se pudo activar la ejecucion demo" }

    Step "5/6 Tarea diaria ($At y al iniciar sesion)"
    $taskArgs = @{ Config = $Config; Day = "Daily"; At = $At; AtLogon = $true }
    if ($telegram) { $taskArgs.Telegram = $true }
    & (Join-Path $PSScriptRoot "install_forward_tracking_task.ps1") @taskArgs

    Step "6/6 Rutina ahora"
    if ($telegram) {
        & (Join-Path $PSScriptRoot "run_forward_tracking.ps1") -Config $Config -Telegram | Out-Null
    } else {
        & (Join-Path $PSScriptRoot "run_forward_tracking.ps1") -Config $Config | Out-Null
    }
    Write-Host "Rutina terminada con codigo $LASTEXITCODE (0 = bien; detalle en data\logs\forward)"

    Step "Diagnostico"
    $doctorArgs = @("check", "--project", $repoRoot, "--config", $Config)
    if ($telegram) { $doctorArgs += "--telegram" }
    $report = Invoke-Doctor $doctorArgs
    $report | ForEach-Object { Write-Host $_ }
    $desktop = [Environment]::GetFolderPath("Desktop")
    [IO.File]::WriteAllText((Join-Path $desktop "Diagnostico_bot.txt"), ($report -join "`r`n"), [Text.Encoding]::UTF8)

    $shortcut = Join-Path $desktop "INICIAR_BOT.lnk"
    if (-not (Test-Path $shortcut)) {
        $shell = New-Object -ComObject WScript.Shell
        $link = $shell.CreateShortcut($shortcut)
        $link.TargetPath = Join-Path $repoRoot "INICIAR_BOT.bat"
        $link.WorkingDirectory = $repoRoot
        $link.Save()
    }
    Write-Host ""
    Write-Host "LISTO. Desde ahora el bot corre solo cada dia a las $At y al iniciar sesion." -ForegroundColor Green
    Write-Host "El diagnostico quedo en el Escritorio (Diagnostico_bot.txt) y en Telegram."
} finally {
    Stop-Transcript | Out-Null
}
