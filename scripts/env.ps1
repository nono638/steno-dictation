# Activate the project environment in the CURRENT PowerShell session only.
# Usage (note the leading dot):   . .\scripts\env.ps1
# Close the terminal (or run `deactivate`) to leave it. Nothing is persisted.
. (Join-Path $PSScriptRoot "project-env.ps1")

$env:PATH = (Join-Path $ProjectRoot ".tools\uv") + ";" + $env:PATH

$activate = Join-Path $ProjectRoot ".venv\Scripts\Activate.ps1"
if (Test-Path $activate) {
    . $activate
    Write-Host "Steno Dictation Generator env active: $(python --version) at $ProjectRoot\.venv"
} else {
    Write-Warning "No .venv yet. Run .\scripts\bootstrap.ps1 first."
}
