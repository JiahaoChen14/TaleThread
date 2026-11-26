$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$python = Join-Path $root '.venv/Scripts/python.exe'
$api = Start-Process $python -ArgumentList '-m uvicorn app.main:app --app-dir backend --reload --reload-dir backend/app --host 127.0.0.1 --port 8000' -WorkingDirectory $root -WindowStyle Hidden -PassThru
Push-Location (Join-Path $root frontend)
try { npm.cmd run dev } finally {
    if (-not $api.HasExited) { taskkill.exe /PID $api.Id /T /F | Out-Null }
    Pop-Location
}
