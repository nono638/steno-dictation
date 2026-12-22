# Builds the Windows installer (docs/release-plan.md, part 7).
#   .\installer\build.ps1            (the version comes from pyproject.toml)
# 1. Stages the files an installed copy needs into installer\stage: the source, the engines'
#    worker code (no environments), examples, the lock file, a portable uv and Python 3.12
#    (from .tools\, made by scripts\bootstrap.ps1), docs, and the steno-installed marker;
#    plus download-size.txt (installer\download_size.py: needs this checkout's .venv synced
#    and the internet, for the PyTorch wheel's size) for Setup's progress bar.
# 2. Compiles installer\steno-dictation.iss with Inno Setup (ISCC.exe), if it's installed.
#    Inno Setup is a build tool for the person making releases, not part of the app; install
#    it from https://jrsoftware.org/isdl.php, or pass -Iscc <path to ISCC.exe>.
# 3. Writes <installer>.sha256 next to it, so people can check their download.
# Signing (optional): -SignCommand is the sign tool command Inno Setup runs for Setup and the
# uninstaller, with $f for the file, e.g.
#   -SignCommand 'signtool.exe sign /fd sha256 /tr http://timestamp.digicert.com /td sha256 /a $f'
# Unsigned installers make Windows SmartScreen warn ("Windows protected your PC").
# Versions: scripts\bump-version.ps1 (minor by default) changes pyproject.toml and CHANGELOG.md.
param(
    [string]$Version = "",
    [string]$Iscc = "",
    [string]$SignCommand = ""
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
if (-not $Version) {  # one place for the version: pyproject.toml
    $m = Select-String -Path (Join-Path $Root "pyproject.toml") -Pattern '^version\s*=\s*"([^"]+)"' | Select-Object -First 1
    $Version = $m.Matches[0].Groups[1].Value
}
$Stage = Join-Path $PSScriptRoot "stage"
if (Test-Path $Stage) { Remove-Item -Recurse -Force $Stage }
New-Item -ItemType Directory -Force $Stage | Out-Null

function Copy-Tree($From, $To, [string[]]$Exclude = @()) {
    $src = Join-Path $Root $From
    $dst = Join-Path $Stage $To
    New-Item -ItemType Directory -Force $dst | Out-Null
    # /XJD: don't follow junctions (uv's cpython-3.12 alias would copy Python twice)
    $args = @($src, $dst, "/E", "/XJD", "/NFL", "/NDL", "/NJH", "/NJS", "/NP", "/XF", ".lock", "*.pyc")
    if ($Exclude.Count) { $args += "/XD"; $args += $Exclude }
    robocopy @args | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "copy failed: $From" }
}

Copy-Tree "src" "src" @("__pycache__")
Copy-Tree "engines" "engines" @(".venv", "__pycache__")
Copy-Tree "examples" "examples"
Copy-Tree ".tools\uv" ".tools\uv"
Copy-Tree ".tools\python" ".tools\python" @("__pycache__", ".temp", ".cache")
foreach ($f in "pyproject.toml", "uv.lock", "README.md", "THIRD_PARTY_NOTICES.md", "LICENSE") {
    $p = Join-Path $Root $f
    if (Test-Path $p) { Copy-Item $p $Stage }
}
Copy-Item (Join-Path $PSScriptRoot "setup-env.cmd") $Stage
Copy-Item (Join-Path $PSScriptRoot "install-progress.ps1") $Stage
# the download's size, for Setup's progress bar and its pages (installer\download_size.py);
# without it the bar only animates. Two installs (2026-11-21): download-size.txt for this
# computer's graphics card (the local-gpu group), download-size-core.txt for RunPod only.
$export = Join-Path $Stage "release-packages.txt"
$uvPs1 = Join-Path $Root "scripts\uv.ps1"
$sizeMB = @{}
Push-Location $Root
try {
    foreach ($kind in @(@("download-size.txt", @("--group", "local-gpu")), @("download-size-core.txt", @()))) {
        $out = Join-Path $Stage $kind[0]
        $extra = $kind[1]
        & $uvPs1 export --frozen --no-default-groups @extra --no-hashes --no-emit-project --no-header --no-annotate --format requirements.txt -o $export | Out-Null
        if ($LASTEXITCODE -eq 0) {
            & $uvPs1 run --frozen python (Join-Path $PSScriptRoot "download_size.py") (Join-Path $Root "uv.lock") $export $out
        }
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path $out)) {
            Write-Warning "Couldn't work out the download's size ($($kind[0])): Setup's progress bar will only animate."
        } else {
            $sizeMB[$kind[0]] = [long]([long]((Get-Content $out -TotalCount 1) -split "\s+")[1] / 1MB)
        }
    }
} finally {
    Pop-Location
    Remove-Item $export -ErrorAction SilentlyContinue
}
Set-Content -Path (Join-Path $Stage "steno-installed") -Value "Installed copy: data in %LOCALAPPDATA%\Steno Dictation Generator, jobs in %USERPROFILE%\Steno Dictation Generator (src\steno_dictation\_paths.py)." -Encoding utf8
Write-Host "Staged version $Version in $Stage"

if (-not $Iscc) {
    $found = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if ($found) { $Iscc = $found.Source }
    $candidates = foreach ($v in 7, 6) {
        "$env:ProgramFiles\Inno Setup $v\ISCC.exe"
        "${env:ProgramFiles(x86)}\Inno Setup $v\ISCC.exe"
        "$env:LOCALAPPDATA\Programs\Inno Setup $v\ISCC.exe"
    }
    foreach ($c in $candidates) {
        if (-not $Iscc -and (Test-Path $c)) { $Iscc = $c }
    }
}
if (-not $Iscc) {
    Write-Warning "Inno Setup (ISCC.exe) not found: the files are staged, but no installer was built. Install Inno Setup (6 or 7), or pass -Iscc."
    exit 0
}
if (-not (Select-String -Path (Join-Path $Root "CHANGELOG.md") -Pattern "^## \[?$([regex]::Escape($Version))\b" -Quiet)) {
    Write-Warning "CHANGELOG.md has no '## $Version' section yet (scripts\bump-version.ps1 adds it)."
}
$isccArgs = @("/DAppVersion=$Version")
# the pages' "about X GB" (MB, download); the .iss has fallbacks if these are missing
if ($sizeMB["download-size.txt"]) { $isccArgs += "/DLocalMB=$($sizeMB['download-size.txt'])" }
if ($sizeMB["download-size-core.txt"]) { $isccArgs += "/DCoreMB=$($sizeMB['download-size-core.txt'])" }
if ($SignCommand) { $isccArgs += @("/DSign", "/Ssteno=$SignCommand") }
& $Iscc @isccArgs (Join-Path $PSScriptRoot "steno-dictation.iss")
if ($LASTEXITCODE -ne 0) { throw "ISCC failed" }
$exe = Join-Path $PSScriptRoot "output\Steno-Dictation-Generator-Setup-$Version.exe"
$hash = (Get-FileHash -Algorithm SHA256 $exe).Hash.ToLower()
# the sha256sum format: "<hash> *<file>", checked with: Get-FileHash <file> (or sha256sum -c)
Set-Content -Path "$exe.sha256" -Value "$hash *$(Split-Path -Leaf $exe)" -Encoding ascii
$signed = (Get-AuthenticodeSignature $exe).Status
Write-Host "Installer: $exe ($([math]::Round((Get-Item $exe).Length / 1MB)) MB, signature: $signed)"
Write-Host "SHA-256:   $hash"
