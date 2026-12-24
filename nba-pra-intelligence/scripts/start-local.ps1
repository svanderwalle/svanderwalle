# Sets up whatever is missing, then starts the app at http://localhost:8000 (demo mode until .env says otherwise).
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
function Check($what) { if ($LASTEXITCODE -ne 0) { throw "$what failed" } }

if (-not (Test-Path .env)) { Copy-Item .env.example .env }
$py = ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { python -m venv .venv; Check "Creating the Python environment" }
$mark = ".venv\requirements.installed"
if (-not (Test-Path $mark) -or (Get-FileHash $mark).Hash -ne (Get-FileHash backend\requirements.txt).Hash) {
    & $py -m pip install -q --require-hashes -r backend\requirements.txt; Check "Installing Python packages"
    Copy-Item backend\requirements.txt $mark
}
$built = Get-Item frontend\dist\index.html -ErrorAction SilentlyContinue
$newest = Get-ChildItem frontend\src, frontend\package-lock.json -Recurse -File | Sort-Object LastWriteTime | Select-Object -Last 1
if (-not $built -or $newest.LastWriteTime -gt $built.LastWriteTime) {
    Push-Location frontend
    npm ci --no-audit --no-fund; Check "Installing web packages"
    npm run build; Check "Building the web app"
    Pop-Location
}
Set-Location backend
& "..\$py" -m app.cli serve
