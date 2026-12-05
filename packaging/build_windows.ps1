$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RootDir = Resolve-Path (Join-Path $ScriptDir "..")
Set-Location $RootDir

$PyBin = if (Test-Path ".\venv\Scripts\python.exe") { ".\venv\Scripts\python.exe" } else { "python" }

Write-Host "Installing build dependencies..."
& $PyBin -m pip install --quiet -r requirements.txt pyinstaller

Write-Host "Building standalone Windows bundle..."
& $PyBin -m PyInstaller packaging\pokodler.spec --clean --noconfirm

Write-Host "Build complete: dist\PokoDler\PokoDler.exe"
