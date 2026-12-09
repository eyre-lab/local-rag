# ASCII-only for compatibility with Windows PowerShell 5.1 and PowerShell 7.
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$utf8 = New-Object System.Text.UTF8Encoding($false)
[Console]::InputEncoding = $utf8
[Console]::OutputEncoding = $utf8
$OutputEncoding = $utf8
$pythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'
try {
    if (!(Test-Path -LiteralPath $pythonPath)) { throw 'Project .venv is missing. See README.md.' }
    & (Join-Path $PSScriptRoot 'start_ollama.ps1')
    Write-Host ''
    Write-Host 'Starting PDF chat. Wait for the prompt before typing a question.'
    & $pythonPath -u -m app.cli chat
    if ($LASTEXITCODE -ne 0) {
        Write-Host ('Chat exited with code ' + $LASTEXITCODE + '. Review the message above.') -ForegroundColor Red
    }
} catch {
    New-Item -ItemType Directory -Force -Path (Join-Path $projectRoot 'runs') | Out-Null
    $_ | Out-File -LiteralPath (Join-Path $projectRoot 'runs\launch-error.log') -Encoding utf8 -Append
    Write-Host $_.Exception.Message -ForegroundColor Red
    Write-Host 'Details were saved to runs/launch-error.log.'
}
Write-Host ''
Write-Host 'Chat has stopped. This PowerShell window stays open so errors remain visible.'
