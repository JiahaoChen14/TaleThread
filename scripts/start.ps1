$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
Push-Location $root
try {
    npm.cmd run build --prefix frontend
    if ($LASTEXITCODE) { throw 'Frontend build failed.' }
    & ./.venv/Scripts/python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 18080
} finally { Pop-Location }
