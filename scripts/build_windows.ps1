# PowerShell build wrapper for Windows (.exe)
# Usage: .\scripts\build_windows.ps1 [-Version "1.0.0"]
param(
    [string]$Version = ""
)

$ErrorActionPreference = "Stop"
$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
Push-Location $RepoRoot

try {
    python -m pip install --upgrade pip
    python -m pip install -r requirements-build.txt
    python -m pip uninstall -y opencv-python 2>$null
    python -m pip install --force-reinstall --no-deps opencv-python-headless

    if ($Version -ne "") {
        python scripts/build_windows.py --clean --version $Version
    } else {
        python scripts/build_windows.py --clean
    }
} finally {
    Pop-Location
}
