# Project-local uv wrapper. Use this instead of any global uv:
#   .\scripts\uv.ps1 run pytest
#   .\scripts\uv.ps1 add <package>
. (Join-Path $PSScriptRoot "project-env.ps1")

if (-not (Test-Path $UvExe)) {
    Write-Error "Project uv not found at $UvExe. Run .\scripts\bootstrap.ps1 first."
    exit 1
}

& $UvExe @args
exit $LASTEXITCODE
