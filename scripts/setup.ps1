$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
Push-Location $root
try {
    if (-not (Test-Path '.venv/Scripts/python.exe')) {
        if (Get-Command py -ErrorAction SilentlyContinue) { py -3.12 -m venv .venv }
        else { python -m venv .venv }
        if ($LASTEXITCODE) { throw 'Install Python 3.12 x64 first.' }
    }
    $python = Join-Path $root '.venv/Scripts/python.exe'
    & $python -c "import sys; assert sys.version_info[:2] == (3,12), 'Python 3.12 required'"
    if ($LASTEXITCODE) { throw 'Python version mismatch.' }
    node -e "if (!process.release.lts || Number(process.versions.node.split('.')[0]) < 22) process.exit(1)"
    if ($LASTEXITCODE) { throw 'Install Node.js LTS 22.18+ or 24.12+.' }
    & $python -m pip install -r backend/requirements.txt
    if ($LASTEXITCODE) { throw 'Python dependency installation failed.' }
    npm.cmd install --prefix frontend --no-fund --no-audit
    if ($LASTEXITCODE) { throw 'Frontend dependency installation failed.' }
    if (-not (Test-Path backend/.env)) { Copy-Item backend/.env.example backend/.env }
    Set-Location backend
    & $python -c "from app.storage import ensure_default; ensure_default()"
    if ($LASTEXITCODE) { throw 'Database initialization failed.' }
} finally { Pop-Location }
