$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'
$env:PYTHONUTF8 = '1'
$utf8 = New-Object System.Text.UTF8Encoding($false)
[Console]::InputEncoding = $utf8
[Console]::OutputEncoding = $utf8
$OutputEncoding = $utf8
Set-Location -LiteralPath $projectRoot
try {
    if (!(Test-Path -LiteralPath $pythonPath)) { throw 'Project Python is missing. See README.md.' }
    if (!(Test-Path -LiteralPath (Join-Path $projectRoot 'datasets\qasper\corpus\manifest.json'))) {
        throw 'QASPER corpus is missing. Run scripts/download_qasper.py and scripts/prepare_qasper.py first.'
    }
    & (Join-Path $PSScriptRoot 'start_ollama.ps1')
    Write-Host 'Starting the QASPER chat at http://127.0.0.1:8000/'
    Write-Host 'API reference: http://127.0.0.1:8000/docs'
    Write-Host 'Use one API/CLI process per local database. Press Ctrl+C to stop.'
    & $pythonPath -u -m app.cli --config config.qasper.json serve --corpus-dir datasets/qasper/corpus --index-dir data/qasper/index --port 8000
    if ($LASTEXITCODE -ne 0) { Write-Host ('API exited with code ' + $LASTEXITCODE) -ForegroundColor Red }
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
}
Write-Host 'The API has stopped. This window stays open so errors remain visible.'
