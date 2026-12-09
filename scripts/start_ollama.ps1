$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$runtimePath = Join-Path $projectRoot '.runtime\ollama\ollama.exe'
if (!(Test-Path -LiteralPath $runtimePath)) { throw 'Ollama executable is missing. See README.md for installation.' }
try {
    $existing = Invoke-RestMethod 'http://127.0.0.1:11434/api/version' -TimeoutSec 2
} catch { $existing = $null }
if ($null -ne $existing) {
    $matchingProcess = Get-Process -Name ollama -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $runtimePath }
    if ($matchingProcess) { Write-Output 'Project Ollama is already running at http://127.0.0.1:11434.'; return }
    throw 'Port 11434 is occupied by another Ollama instance. Check its model directory before using it.'
}
$env:OLLAMA_HOST = '127.0.0.1:11434'
$env:OLLAMA_MODELS = Join-Path $projectRoot '.runtime\models'
$env:OLLAMA_NUM_PARALLEL = '1'
$env:OLLAMA_MAX_LOADED_MODELS = '2'
# Embedding default; chat requests explicitly override num_ctx from config.json.
$env:OLLAMA_CONTEXT_LENGTH = '4096'
$env:OLLAMA_NO_CLOUD = '1'
New-Item -ItemType Directory -Force (Join-Path $projectRoot 'runs') | Out-Null
$ollamaProcess = Start-Process -FilePath $runtimePath -ArgumentList 'serve' -WindowStyle Hidden -WorkingDirectory $projectRoot -RedirectStandardOutput (Join-Path $projectRoot 'runs\ollama.stdout.log') -RedirectStandardError (Join-Path $projectRoot 'runs\ollama.stderr.log') -PassThru
$deadline = [DateTime]::UtcNow.AddSeconds(30)
Write-Output 'Waiting for Ollama to become ready...'
while ([DateTime]::UtcNow -lt $deadline) {
    try {
        $ready = Invoke-RestMethod 'http://127.0.0.1:11434/api/version' -TimeoutSec 2
        if ($ready.version) {
            $ollamaProcess.Id | Set-Content -LiteralPath (Join-Path $projectRoot 'runs\ollama.pid') -Encoding ascii
            Write-Output 'Ollama is ready at http://127.0.0.1:11434. Logs: runs/ollama.*.log'
            return
        }
    } catch { }
    if ($ollamaProcess.HasExited) { throw 'Ollama exited during startup. See runs/ollama.stderr.log.' }
    Start-Sleep -Milliseconds 500
}
throw 'Ollama was not ready within 30 seconds. See runs/ollama.stderr.log.'
