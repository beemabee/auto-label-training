# Prepares AL&T on Windows. Safe to run again.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

function Invoke-Step([string]$Name, [scriptblock]$Command) {
    Write-Host "== $Name"
    & $Command
    if ($LASTEXITCODE -ne 0) { throw "$Name failed (exit code $LASTEXITCODE)" }
}

if (-not (Test-Path ".venv")) {
    Invoke-Step "Create Python 3.12 environment" { py -3.12 -m venv .venv }
}
Invoke-Step "Install backend" { .venv\Scripts\python.exe -m pip install -e "./backend[dev]" }

if (Test-Path "frontend\package.json") {
    Push-Location frontend
    try {
        Invoke-Step "Install frontend" { npm.cmd ci }
        Invoke-Step "Build frontend" { npm.cmd run build }
    }
    finally { Pop-Location }
}

Invoke-Step "Run tests" { .venv\Scripts\python.exe -m pytest -q backend }
Write-Host "Done. Start with: .venv\Scripts\python -m alt"
