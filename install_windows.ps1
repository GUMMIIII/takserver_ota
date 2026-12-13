#Requires -Version 5.1
<#
.SYNOPSIS
    TAKOTA – setup and start on Windows
.DESCRIPTION
    Checks for Python 3 (installs it with winget if missing) and opens the window.
    Run from PowerShell:  .\install_windows.ps1
    Nothing else is needed: TAKOTA reads the APKs itself, without the Android SDK.
#>

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path

function Find-Python {
    foreach ($cmd in @("python", "python3", "py")) {
        try {
            $v = & $cmd --version 2>&1
            if ($v -match "Python 3\.(\d+)" -and [int]$Matches[1] -ge 8) { return $cmd }
        } catch {}
    }
    return $null
}

$python = Find-Python
if (-not $python) {
    Write-Host "  Python 3 is missing - trying to install it with winget ..." -ForegroundColor Yellow
    if (Get-Command "winget" -ErrorAction SilentlyContinue) {
        try {
            winget install --id Python.Python.3.12 -e --accept-source-agreements --accept-package-agreements
            $env:PATH = [System.Environment]::GetEnvironmentVariable("PATH", "Machine") + ";" +
                        [System.Environment]::GetEnvironmentVariable("PATH", "User")
            $python = Find-Python
        } catch {
            Write-Host "  winget failed: $_" -ForegroundColor Red
        }
    }
}
if (-not $python) {
    Write-Host "  Python 3 could not be installed automatically." -ForegroundColor Red
    Write-Host "  Download it from https://www.python.org/downloads/ (tick 'Add Python to PATH'), then run this script again."
    Read-Host "`nPress Enter to exit"
    exit 1
}

$gui = Join-Path $ScriptDir "takota_gui.py"
if (-not (Test-Path $gui) -or -not (Test-Path (Join-Path $ScriptDir "takota.py"))) {
    Write-Host "  takota.py and takota_gui.py must lie next to this script ($ScriptDir)." -ForegroundColor Red
    Read-Host "Press Enter to exit"
    exit 1
}
Write-Host "  Starting TAKOTA ..." -ForegroundColor Green
& $python $gui
