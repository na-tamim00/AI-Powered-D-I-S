$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv/Scripts/python.exe"

if (-not (Test-Path -LiteralPath $python)) {
    throw "Create the project's .venv and install backend dependencies first. See README.md."
}

& $python -m uvicorn app.main:create_app --factory --app-dir (Join-Path $root "backend") --host 127.0.0.1 --port 8000 --no-access-log
exit $LASTEXITCODE
