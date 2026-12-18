# Helpers to find and start the MetaTrader 5 terminal (dot-source this file).
# A plain start keeps the terminal's own Algo Trading setting. Only
# -EnableAlgoTrading starts it with a configuration that turns Algo Trading on,
# and callers use it only after the connected account was verified as DEMO:
# that setting would also let any other Expert Advisor in the terminal trade.

function Find-Mt5Terminal {
    $running = Get-Process -Name "terminal64" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($running -and $running.Path) { return $running.Path }
    $candidates = @(
        (Join-Path $env:ProgramFiles "MetaTrader 5\terminal64.exe"),
        (Join-Path $env:ProgramFiles "MetaTrader 5 MetaQuotes\terminal64.exe")
    )
    foreach ($path in $candidates) {
        if (Test-Path -LiteralPath $path) { return $path }
    }
    $found = Get-ChildItem -Path $env:ProgramFiles -Filter "terminal64.exe" -Recurse -Depth 2 -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($found) { return $found.FullName }
    return $null
}

function Test-Mt5Running {
    return [bool](Get-Process -Name "terminal64" -ErrorAction SilentlyContinue)
}

function Start-Mt5 {
    param(
        [Parameter(Mandatory = $true)][string]$RepoRoot,
        # Close a running terminal and start it again with Algo Trading on.
        # Only after the connected account was verified as DEMO.
        [switch]$EnableAlgoTrading
    )
    $terminal = Find-Mt5Terminal
    if (-not $terminal) {
        Write-Host "No se encontro MetaTrader 5 (terminal64.exe). Instalalo o abrelo a mano."
        return $false
    }
    if ($EnableAlgoTrading -and (Test-Mt5Running)) {
        Write-Host "Reiniciando MetaTrader 5 para encender Algo Trading (las posiciones quedan en el servidor)..."
        Get-Process -Name "terminal64" -ErrorAction SilentlyContinue | ForEach-Object { $_.CloseMainWindow() | Out-Null }
        Start-Sleep -Seconds 10
        Get-Process -Name "terminal64" -ErrorAction SilentlyContinue | Stop-Process -Force
        Start-Sleep -Seconds 3
    }
    if (Test-Mt5Running) { return $true }
    Write-Host "Abriendo MetaTrader 5..."
    if (-not $EnableAlgoTrading) {
        Start-Process -FilePath $terminal
        return $true
    }
    $runtime = Join-Path $RepoRoot "data\runtime"
    New-Item -ItemType Directory -Force -Path $runtime | Out-Null
    $startup = Join-Path $runtime "mt5_startup.ini"
    [IO.File]::WriteAllText($startup, "[Experts]`r`nEnabled=1`r`nAllowLiveTrading=1`r`nAllowDllImport=0`r`n")
    Start-Process -FilePath $terminal -ArgumentList "/config:`"$startup`""
    return $true
}
