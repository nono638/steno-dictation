# One-time (idempotent) setup of the project-local toolchain.
# Downloads a portable uv into .tools\uv, installs Python 3.12 into .tools\python,
# and syncs .venv. Touches nothing outside this folder (no PATH, registry, or AppData).
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "project-env.ps1")

$UvVersion = "0.13.1"
$UvDir = Join-Path $ProjectRoot ".tools\uv"

if (-not (Test-Path $UvExe)) {
    $dl = Join-Path $ProjectRoot ".tools\dl"
    New-Item -ItemType Directory -Force $dl, $UvDir | Out-Null
    $base = "https://github.com/astral-sh/uv/releases/download/$UvVersion"
    $zip = Join-Path $dl "uv.zip"
    Invoke-WebRequest "$base/uv-x86_64-pc-windows-msvc.zip" -OutFile $zip
    Invoke-WebRequest "$base/uv-x86_64-pc-windows-msvc.zip.sha256" -OutFile "$zip.sha256"
    $expected = ((Get-Content "$zip.sha256" -Raw).Trim() -split '\s+')[0]
    $actual = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
    if ($expected -ne $actual) { throw "uv download hash mismatch: $actual != $expected" }
    Expand-Archive $zip -DestinationPath $UvDir -Force
}
& $UvExe --version

& $UvExe python install 3.12 --no-bin --no-registry
if ($LASTEXITCODE -ne 0) { throw "python install failed" }

Push-Location $ProjectRoot
try {
    & $UvExe sync
    if ($LASTEXITCODE -ne 0) { throw "uv sync failed" }
} finally {
    Pop-Location
}
# Isolated TTS engine envs (engines/<name>/, own torch + torchaudio). Qwen3-TTS is the default.
# OmniVoice is not synced by default: its weights are CC-BY-NC and its tokenizer is under the
# Boson Higgs Audio 2 license (personal use only). Opt in: .\scripts\engine-uv.ps1 omnivoice sync
foreach ($engine in "qwen3tts", "chatterbox") {
    & (Join-Path $PSScriptRoot "engine-uv.ps1") $engine sync
    if ($LASTEXITCODE -ne 0) { Write-Warning "engine '$engine' env failed to sync" }
}
Write-Host "Done. Activate with:  . .\scripts\env.ps1"
