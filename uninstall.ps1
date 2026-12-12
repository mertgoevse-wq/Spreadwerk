# Spreadwerk Paper · Deinstallation
# Entfernt Dienst, Autostart und Verknuepfung. Daten bleiben standardmaessig
# erhalten. Mit -RemoveData werden auch Ledger und Berichte geloescht.
[CmdletBinding()]
param(
    [switch]$RemoveData,
    [switch]$RemoveVenv
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root
$venvPython = Join-Path $Root ".venv\Scripts\python.exe"

Write-Host "Spreadwerk wird entfernt ..."

if (Test-Path $venvPython) {
    & $venvPython (Join-Path $Root "tools\ops.py") --stop
} else {
    Get-Process python -ErrorAction SilentlyContinue | Where-Object { $_.Path -like "$Root*" } | Stop-Process -Force -ErrorAction SilentlyContinue
}

if (Test-Path $venvPython) {
    & $venvPython (Join-Path $Root "tools\ops.py") --remove-autostart
}

$shortcut = Join-Path ([Environment]::GetFolderPath("Desktop")) "Spreadwerk.lnk"
if (Test-Path $shortcut) {
    Remove-Item $shortcut -Force
    Write-Host "[ok] Verknuepfung entfernt"
}

if ($RemoveData) {
    $answer = Read-Host "Wirklich alle Papierdaten (Ledger, Berichte) loeschen? JA eingeben"
    if ($answer -eq "JA") {
        Remove-Item (Join-Path $Root "data") -Recurse -Force -ErrorAction SilentlyContinue
        Remove-Item (Join-Path $Root "demo") -Recurse -Force -ErrorAction SilentlyContinue
        Write-Host "[ok] Daten geloescht"
    } else {
        Write-Host "Daten bleiben erhalten."
    }
}

if ($RemoveVenv -and (Test-Path (Join-Path $Root ".venv"))) {
    Remove-Item (Join-Path $Root ".venv") -Recurse -Force
    Write-Host "[ok] Virtuelle Umgebung entfernt"
}

Write-Host "Fertig. Der Quellcode bleibt im Ordner."
