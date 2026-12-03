$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$repoRoot = Resolve-Path (Join-Path $scriptDir "..")

$venvPython = Join-Path $repoRoot "app\backend\.venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    Write-Host "Error: backend virtual environment not found."
    Write-Host "Please run .\scripts\install.ps1 first."
    exit 1
}

# Electron supervises the authenticated Python backend.
Push-Location (Join-Path $repoRoot "app\frontend")
try {
    & npm.cmd run dev
    $frontendExit = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $frontendExit
