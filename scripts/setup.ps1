# Prepares AL&T on this computer: Python environment, backend, frontend build, tests.
# Works in Windows PowerShell 5.1 and PowerShell 7. Safe to run again after `git pull`.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

$OnWindows = $env:OS -eq "Windows_NT"
$VenvPython = if ($OnWindows) { ".venv\Scripts\python.exe" } else { ".venv/bin/python" }
$Npm = if ($OnWindows) { "npm.cmd" } else { "npm" }
$MinPython = [version]"3.12"

function Invoke-Step([string]$Name, [scriptblock]$Command) {
    Write-Host ""
    Write-Host "== $Name"
    $global:LASTEXITCODE = 0
    & $Command
    if ($LASTEXITCODE -ne 0) { throw "$Name failed (exit code $LASTEXITCODE)" }
}

# Returns the version a Python command reports, or $null when it is missing or broken.
# The try/catch matters: Windows ships a `python` stub that only prints a Store advert.
# A 32-bit Python counts as missing, because NumPy and PyTorch have no packages for it.
function Get-PythonVersion([string]$Exe, [string[]]$Before) {
    try {
        $out = & $Exe @Before -c "import sys; assert sys.maxsize > 2**32; print('%d.%d.%d' % sys.version_info[:3])" 2>$null
        if ($LASTEXITCODE -eq 0 -and $out) { return [version]("$out".Trim()) }
    }
    catch { }
    return $null
}

function Find-Python {
    $candidates = @(
        @{ Exe = "py"; Before = @("-3.12") },
        @{ Exe = "py"; Before = @("-3") },
        @{ Exe = "python"; Before = @() },
        @{ Exe = "python3"; Before = @() }
    )
    foreach ($candidate in $candidates) {
        if (-not (Get-Command $candidate.Exe -ErrorAction SilentlyContinue)) { continue }
        $version = Get-PythonVersion $candidate.Exe $candidate.Before
        if ($version -and $version -ge $MinPython) {
            Write-Host "Using Python $version ($($candidate.Exe) $($candidate.Before))"
            return $candidate
        }
    }
    return $null
}

function Assert-Node {
    if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
        throw "Node.js was not found. Install Node.js 22.12 or newer, open a new terminal and run this script again."
    }
    $text = (& node --version)
    $version = [version]("$text".Trim().TrimStart("v"))
    $ok = ($version.Major -eq 20 -and $version -ge [version]"20.19") -or ($version -ge [version]"22.12")
    if (-not $ok) { throw "Node.js $version is too old for the frontend build. Install Node.js 22.12 or newer." }
    Write-Host "Using Node.js $version"
}

Write-Host "== Check what is installed"
if (Test-Path $VenvPython) {
    $existing = Get-PythonVersion $VenvPython @()
    if (-not $existing -or $existing -lt $MinPython) {
        throw "The .venv folder uses Python $existing, but AL&T needs 64-bit Python $MinPython or newer. Delete the .venv folder and run this script again."
    }
    Write-Host "Using the existing .venv (Python $existing)"
}
else {
    $python = Find-Python
    if (-not $python) {
        throw "Python $MinPython or newer was not found. Install Python 3.12 (64-bit), open a new terminal and run this script again."
    }
}
Assert-Node

if (-not (Test-Path $VenvPython)) {
    Invoke-Step "Create the Python environment in .venv" { & $python.Exe @($python.Before) -m venv .venv }
}
Invoke-Step "Install the backend" { & $VenvPython -m pip install --disable-pip-version-check -c backend/constraints.txt -e "./backend[dev]" }

Push-Location frontend
try {
    Invoke-Step "Install the frontend packages" { & $Npm ci --no-audit --no-fund }
    Invoke-Step "Build the frontend" { & $Npm run build }
    Invoke-Step "Test the frontend" { & $Npm test }
}
finally { Pop-Location }

Invoke-Step "Test the backend" { & $VenvPython -m pytest -q backend }

Write-Host ""
Write-Host "AL&T is ready. Start it with:"
Write-Host "    $VenvPython -m alt"
Write-Host "Then open http://127.0.0.1:8000 in a browser on this computer."
