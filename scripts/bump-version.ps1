# Raises the app's version (2026-11-03). pyproject.toml is the one place it lives: the app
# (steno_dictation.__version__), problem reports, the installer's name and file properties,
# and Help -> Check for updates all read it from there.
#   .\scripts\bump-version.ps1               0.2.0 -> 0.3.0 (minor: the default)
#   .\scripts\bump-version.ps1 -Part patch   0.2.0 -> 0.2.1 (only when asked for)
#   .\scripts\bump-version.ps1 -Part major   0.2.0 -> 1.0.0 (only when asked for)
# It also turns CHANGELOG.md's "## Unreleased" into "## <version> (<date>)" under a new, empty
# "## Unreleased", and refreshes uv.lock and the installed package so __version__ matches.
# If uv is missing or fails, the files are put back as they were, so running it again doesn't
# raise the number twice.
# Then: .\installer\build.ps1, and commit.
param(
    [ValidateSet("minor", "patch", "major")]
    [string]$Part = "minor"
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$pyproject = Join-Path $Root "pyproject.toml"
$changelog = Join-Path $Root "CHANGELOG.md"
$lock = Join-Path $Root "uv.lock"
. (Join-Path $PSScriptRoot "project-env.ps1")
if (-not (Test-Path $UvExe)) {  # before anything changes
    throw "Project uv not found at $UvExe, so the version wasn't changed. Run .\scripts\bootstrap.ps1 first (in a git worktree: link .tools and .cache to the main checkout's)."
}
$before = @{}
foreach ($f in $pyproject, $changelog, $lock) { $before[$f] = [IO.File]::ReadAllBytes($f) }

$text = [IO.File]::ReadAllText($pyproject)
$m = [regex]::Match($text, '(?m)^version\s*=\s*"(\d+)\.(\d+)\.(\d+)"')
if (-not $m.Success) { throw "no version = ""X.Y.Z"" line in pyproject.toml" }
$major, $minor, $patch = [int]$m.Groups[1].Value, [int]$m.Groups[2].Value, [int]$m.Groups[3].Value
$old = "$major.$minor.$patch"
switch ($Part) {
    "major" { $major += 1; $minor = 0; $patch = 0 }
    "minor" { $minor += 1; $patch = 0 }
    "patch" { $patch += 1 }
}
$new = "$major.$minor.$patch"
$utf8 = New-Object Text.UTF8Encoding $false
$text = $text.Substring(0, $m.Index) + "version = ""$new""" + $text.Substring($m.Index + $m.Length)
try {
    [IO.File]::WriteAllText($pyproject, $text, $utf8)

    $log = [IO.File]::ReadAllText($changelog)
    $date = Get-Date -Format "yyyy-MM-dd"
    if ($log -match '(?m)^## Unreleased\r?$') {
        $log = [regex]::Replace($log, '(?m)^## Unreleased(\r?)$', "## Unreleased`$1`n`$1`n## $new ($date)`$1", 1)
        [IO.File]::WriteAllText($changelog, $log, $utf8)
    } else {
        Write-Warning "CHANGELOG.md has no '## Unreleased' heading; add '## $new ($date)' by hand."
    }

    & (Join-Path $PSScriptRoot "uv.ps1") lock --quiet
    if ($LASTEXITCODE -ne 0) { throw "uv lock failed" }
    & (Join-Path $PSScriptRoot "uv.ps1") sync --quiet  # the installed package's metadata: __version__
    if ($LASTEXITCODE -ne 0) { throw "uv sync failed" }
} catch {
    foreach ($f in $before.Keys) { [IO.File]::WriteAllBytes($f, $before[$f]) }
    Write-Warning "The version wasn't changed: it's still $old."
    throw
}
Write-Host "Version $old -> $new. Next: .\installer\build.ps1, then commit."
