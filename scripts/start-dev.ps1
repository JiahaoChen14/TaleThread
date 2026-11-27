$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$python = Join-Path $root '.venv/Scripts/python.exe'
if ([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port -contains 18080) {
    throw 'Port 18080 is already in use. Stop the existing backend before starting development mode.'
}
$api = Start-Process $python -ArgumentList '-m uvicorn app.main:app --app-dir backend --reload --reload-dir backend/app --host 127.0.0.1 --port 18080' -WorkingDirectory $root -WindowStyle Hidden -PassThru
Push-Location (Join-Path $root frontend)
try { npm.cmd run dev } finally {
    if (-not $api.HasExited) { taskkill.exe /PID $api.Id /T /F | Out-Null }
    Pop-Location
}
