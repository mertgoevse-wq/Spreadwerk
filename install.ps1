# Spreadwerk Paper · Installation für Windows
# Aufruf:  powershell -NoProfile -ExecutionPolicy Bypass -File install.ps1
# Oder:    Install-Spreadwerk.cmd
[CmdletBinding()]
param(
    [int]$Port = 8766,
    [switch]$Browser,
    [switch]$NoAutostart,
    [switch]$NoShortcut,
    [switch]$NoStart,
    [switch]$SkipDeps
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root
$Version = (Get-Content (Join-Path $Root "version.py") | Select-String '__version__ = "(.+)"').Matches[0].Groups[1].Value

Write-Host ""
Write-Host "Spreadwerk Paper $Version" -ForegroundColor Cyan
Write-Host "Lokales Papier-Trading. Keine Boerse, kein Schluessel, kein Echtgeld."
Write-Host ""

function Find-Python {
    foreach ($candidate in @("py -3.12", "py -3.11", "python")) {
        $parts = $candidate.Split(" ")
        $exe = $parts[0]
        if (Get-Command $exe -ErrorAction SilentlyContinue) {
            try {
                $arguments = @()
                if ($parts.Length -gt 1) { $arguments += $parts[1] }
                $arguments += @("-c", "import sys; print('%d.%d' % sys.version_info[:2])")
                $value = & $exe @arguments 2>$null
                if ($LASTEXITCODE -eq 0) {
                    $major, $minor = $value.Trim().Split(".")
                    if ([int]$major -ge 3 -and [int]$minor -ge 11) {
                        return @{ Exe = $exe; Prefix = ($parts[1..($parts.Length - 1)]); Version = $value.Trim() }
                    }
                }
            } catch { }
        }
    }
    return $null
}

$python = Find-Python
if (-not $python) {
    Write-Host "Python 3.11 oder neuer fehlt." -ForegroundColor Red
    Write-Host "Installiere Python von https://www.python.org/downloads/windows/ und starte erneut."
    exit 1
}
Write-Host "[ok] Python $($python.Version)"

$venv = Join-Path $Root ".venv"
$venvPython = Join-Path $venv "Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    Write-Host "Erstelle virtuelle Umgebung ..."
    $arguments = @()
    if ($python.Prefix) { $arguments += $python.Prefix }
    $arguments += @("-m", "venv", $venv)
    & $python.Exe @arguments
    if ($LASTEXITCODE -ne 0) { Write-Host "venv konnte nicht erstellt werden." -ForegroundColor Red; exit 1 }
}
Write-Host "[ok] Virtuelle Umgebung: $venv"

if (-not $SkipDeps) {
    Write-Host "Installiere Abhaengigkeiten (einmalig, einige Minuten) ..."
    & $venvPython -m pip install --upgrade pip --quiet
    $requirements = if ($Browser) { "requirements.txt" } else { "requirements-desktop.txt" }
    if (Test-Path (Join-Path $Root $requirements)) {
        & $venvPython -m pip install -r (Join-Path $Root $requirements)
        if ($LASTEXITCODE -ne 0) { Write-Host "pip ist fehlgeschlagen." -ForegroundColor Red; exit 1 }
    }
    Write-Host "[ok] Abhaengigkeiten"
}

if (-not $NoShortcut) {
    $desktop = [Environment]::GetFolderPath("Desktop")
    $shortcutPath = Join-Path $desktop "Spreadwerk.lnk"
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($shortcutPath)
    $shortcut.TargetPath = Join-Path $Root "Spreadwerk.cmd"
    $shortcut.WorkingDirectory = $Root
    $shortcut.Description = "Spreadwerk Paper"
    $shortcut.Save()
    Write-Host "[ok] Verknuepfung: $shortcutPath"
}

if (-not $NoAutostart) {
    & $venvPython (Join-Path $Root "tools\ops.py") --install-autostart
    if ($LASTEXITCODE -ne 0) { Write-Host "Autostart konnte nicht eingerichtet werden." -ForegroundColor Yellow }
    else { Write-Host "[ok] Autostart mit Watchdog" }
}

if (-not $NoStart) {
    Write-Host "Starte den Dienst ..."
    & $venvPython (Join-Path $Root "tools\ops.py") --start --port $Port
    Start-Sleep -Seconds 3
    try {
        $health = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/health" -TimeoutSec 5
        Write-Host "[ok] Dienst laeuft: Version $($health.version), Modus $($health.mode)" -ForegroundColor Green
        if (-not $Browser) {
            Start-Process (Join-Path $Root "Spreadwerk.cmd")
        } else {
            Start-Process "http://127.0.0.1:$Port/"
        }
    } catch {
        Write-Host "Der Dienst antwortet noch nicht. Log: data\ops\service.log" -ForegroundColor Yellow
    }
}

Write-Host ""
Write-Host "Fertig. Status:  .\.venv\Scripts\python.exe tools\ops.py --status"
Write-Host "Entfernen:       .\uninstall.ps1"
