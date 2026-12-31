# Project-local uv wrapper for an isolated TTS engine environment under engines/<name>/.
# Engines whose deps conflict with the main env (e.g. torchaudio, torch pins) live there
# and run as subprocess workers. Same uv, Python, and model caches as the main env.
#   .\scripts\engine-uv.ps1 qwen3tts sync
#   .\scripts\engine-uv.ps1 qwen3tts run python worker.py render jobs.json
param(
    [Parameter(Mandatory = $true, Position = 0)][string]$Engine,
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$UvArgs
)
. (Join-Path $PSScriptRoot "project-env.ps1")

$EngineDir = Join-Path $ProjectRoot "engines\$Engine"
if (-not (Test-Path (Join-Path $EngineDir "pyproject.toml"))) {
    Write-Error "No engine environment at $EngineDir"
    exit 1
}
$env:UV_PROJECT_ENVIRONMENT = Join-Path $EngineDir ".venv"

Push-Location $EngineDir
try {
    & $UvExe @UvArgs
    $code = $LASTEXITCODE
    # an install that `steno setup` or Set up started and didn't finish is finished now
    if ($code -eq 0 -and $UvArgs[0] -eq "sync") {
        Remove-Item (Join-Path $EngineDir ".engine-unfinished") -ErrorAction SilentlyContinue
    }
} finally {
    Pop-Location
}
exit $code
