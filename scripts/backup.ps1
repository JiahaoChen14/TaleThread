$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
Push-Location (Join-Path $root backend)
try {
    & (Join-Path $root '.venv/Scripts/python.exe') -m app.backup
    if ($LASTEXITCODE) { throw 'Backup failed.' }
} finally { Pop-Location }
