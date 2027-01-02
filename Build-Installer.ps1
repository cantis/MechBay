# MechBay Build Script
# Bumps the version, builds the executable with PyInstaller and packages it as an installer.
# Run the installer on a PC that has MechBay to update it in place.
#
#   .\Build-Installer.ps1            bump the patch version and build
#   .\Build-Installer.ps1 -NoBump    build the version already in pyproject.toml

param([switch]$NoBump)

# Stop on first error
$ErrorActionPreference = "Stop"

function Assert-LastExit([string]$step) {
    if ($LASTEXITCODE -ne 0) {
        Write-Host "ERROR: $step failed" -ForegroundColor Red
        exit 1
    }
}

# Find the installer compiler before changing anything.
$iscc = @(
    (Get-Command iscc -ErrorAction SilentlyContinue).Source,
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if (-not $iscc) {
    Write-Host "ERROR: Inno Setup 6 is required. Install it with:" -ForegroundColor Red
    Write-Host "  winget install JRSoftware.InnoSetup"
    exit 1
}

if (-not $NoBump) {
    Write-Host "Bumping patch version..." -ForegroundColor Yellow
    uv version --bump patch
    Assert-LastExit "Version bump"
}
$version = uv version --short
Assert-LastExit "Reading the version"
Write-Host "Building MechBay $version" -ForegroundColor Green

Write-Host "Syncing dependencies..." -ForegroundColor Yellow
uv sync
Assert-LastExit "Dependency sync"

Write-Host "Building executable with PyInstaller..." -ForegroundColor Yellow
uv run python -m PyInstaller mechbay.spec --clean --noconfirm
Assert-LastExit "PyInstaller build"

Write-Host "Building installer..." -ForegroundColor Yellow
& $iscc "/DAppVersion=$version" /Qp installer\MechBay.iss
Assert-LastExit "Installer build"

Write-Host ""
Write-Host "Installer ready: dist\MechBay-Setup-$version.exe" -ForegroundColor Green
