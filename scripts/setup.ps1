$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot)
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
. "$PSScriptRoot\load-env.ps1"
Invoke-WithoutExpresserSecrets {
    if (-not (Test-Path .venv)) {
        py -3.13 -m venv .venv
        if ($LASTEXITCODE) { throw 'Virtual environment creation failed.' }
    }
}
$py = (Resolve-Path .\.venv\Scripts\python.exe).Path
Invoke-WithoutExpresserSecrets {
    & $py -m pip install -r backend\requirements.txt
    if ($LASTEXITCODE) { throw 'Python dependency installation failed.' }
}
Push-Location backend
try {
    & $py -m alembic upgrade head
    if ($LASTEXITCODE) { throw 'Database migration failed.' }
    & $py -m app.bootstrap
    if ($LASTEXITCODE) { throw 'Catalog initialization failed.' }
} finally { Pop-Location }
Push-Location frontend
try {
    Invoke-WithoutExpresserSecrets {
        npm ci
        if ($LASTEXITCODE) { throw 'Frontend dependency installation failed.' }
    }
} finally { Pop-Location }
Write-Host 'Setup complete. Keep PostgreSQL running and run scripts/start.ps1.'
