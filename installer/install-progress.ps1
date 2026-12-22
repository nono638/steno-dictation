# Measures how far setup-env.cmd's download has got, for Setup's progress bar. Setup starts
# this hidden, next to setup-env.cmd, and reads what it writes to logs\install-progress.txt
# about once a second:
#   <state> <per mille> <done MB> <total MB> <seconds left>
# state: checking (measuring what an earlier, stopped try already downloaded), downloading,
# finishing (downloads done: compiling and checking that the libraries load); -1 = unknown.
# MB are download MB (what the headline's "about 3.5 GB" counts), not MB on disk.
#
# How: uv unpacks each package into its cache while it downloads, so its process's
# WriteTransferCount (one cheap query, no adding up of files) grows from 0 to the unpacked
# size of everything. download-size.txt (build.ps1, installer\download_size.py) holds that
# total and the download size. A try after a Stop starts from what's already in the cache;
# an upgrade over a finished install (-Upgrade) can't (its cache also holds the old
# version's packages), so it shows no percentage, only how much it downloaded.
# It exits when setup-env.cmd writes logs\install-exit.txt or Setup closes. It never stops
# the download: any error here only means Setup shows its animated bar instead.
param(
    [Parameter(Mandatory)] [string]$App,
    [Parameter(Mandatory)] [string]$Data,
    [Parameter(Mandatory)] [int]$SetupPid,
    [switch]$Upgrade,
    # download-size-core.txt for a RunPod-only install (no local-gpu group)
    [string]$SizeFile = "download-size.txt"
)
$ErrorActionPreference = "SilentlyContinue"
$Logs = Join-Path $Data "logs"
$Out = Join-Path $Logs "install-progress.txt"
$ExitFile = Join-Path $Logs "install-exit.txt"
$Uv = Join-Path $App ".tools\uv\uv.exe"
$VenvScripts = (Join-Path $Data "venv\Scripts") + "\"
$Cache = Join-Path $Data "cache\uv"

function Write-Progress-File([string]$State, [int]$PerMille, [long]$DoneMB, [long]$TotalMB, [long]$SecondsLeft) {
    $tmp = "$Out.tmp"
    try {
        [IO.File]::WriteAllText($tmp, "$State $PerMille $DoneMB $TotalMB $SecondsLeft")
        Move-Item -LiteralPath $tmp -Destination $Out -Force -ErrorAction Stop
    } catch {}  # Setup is reading it right now: the next second's reading replaces it
}

# Bytes already unpacked in uv's cache (not its .tmp* folders: a download that was stopped
# halfway is started over).
function Get-CachedBytes {
    [long]$sum = 0
    if (-not (Test-Path -LiteralPath $Cache)) { return $sum }
    foreach ($entry in Get-ChildItem -LiteralPath $Cache -Force) {
        if ($entry.Name -like ".tmp*") { continue }
        if ($entry.PSIsContainer) {
            try {
                foreach ($f in $entry.EnumerateFiles("*", [IO.SearchOption]::AllDirectories)) { $sum += $f.Length }
            } catch {}
        } else {
            $sum += $entry.Length
        }
    }
    return $sum
}

[long]$Unpacked = 0
[long]$Download = 0
$sizes = (Get-Content -LiteralPath (Join-Path $App $SizeFile) -TotalCount 1) -split "\s+"
if ($sizes.Count -ge 2) {
    [long]$Unpacked = 0 + $sizes[0]
    [long]$Download = 0 + $sizes[1]
}
$Known = ($Unpacked -gt 0) -and ($Download -gt 0)
$Ratio = if ($Known) { $Download / $Unpacked } else { 0.55 }  # download bytes per unpacked byte

Write-Progress-File "checking" -1 0 0 -1
[long]$Base = 0
if ($Known -and -not $Upgrade) { $Base = Get-CachedBytes }

$ByProcess = @{}  # uv process id -> bytes it has written (uv sync, then uv cache prune)
$FirstSeen = $null
$Deadline = (Get-Date).AddHours(6)
while ((Get-Date) -lt $Deadline) {
    if (Test-Path -LiteralPath $ExitFile) { break }
    if (-not (Get-Process -Id $SetupPid -ErrorAction SilentlyContinue)) { break }
    $uvAlive = $false
    $pyAlive = $false
    foreach ($p in Get-CimInstance Win32_Process -Filter "Name='uv.exe' OR Name='python.exe'") {
        if ($p.Name -eq "uv.exe" -and $p.ExecutablePath -eq $Uv) {
            $uvAlive = $true
            $ByProcess[[int]$p.ProcessId] = [long]$p.WriteTransferCount
        } elseif ($p.Name -eq "python.exe" -and $p.ExecutablePath -and
                  $p.ExecutablePath.StartsWith($VenvScripts, [StringComparison]::OrdinalIgnoreCase)) {
            $pyAlive = $true  # compiling the packages, or the check that they load
        }
    }
    if ($uvAlive -and -not $FirstSeen) { $FirstSeen = Get-Date }
    [long]$written = 0
    foreach ($v in $ByProcess.Values) { $written += $v }

    if (-not $FirstSeen) {
        Write-Progress-File "checking" -1 0 0 -1
    } else {
        [long]$done = $Base + $written
        if ($Known -and $done -gt $Unpacked) { $done = $Unpacked }
        $fraction = if ($Known) { $done / $Unpacked } else { 0 }
        $finishing = (-not $uvAlive) -or ($Known -and $fraction -ge 0.99) -or
                     ($pyAlive -and $Known -and $fraction -ge 0.9)
        $state = if ($finishing) { "finishing" } else { "downloading" }
        $perMille = if ($Known -and -not $Upgrade) { [int][math]::Floor($fraction * 1000) } else { -1 }
        $doneMB = [long]($done * $Ratio / 1MB)
        $totalMB = if ($Known) { [long]($Download / 1MB) } else { 0 }
        [long]$left = -1
        $elapsed = ((Get-Date) - $FirstSeen).TotalSeconds
        if ($perMille -ge 0 -and $elapsed -ge 20 -and $written -ge 20MB) {
            $left = [long](($Unpacked - $done) / ($written / $elapsed))
        }
        Write-Progress-File $state $perMille $doneMB $totalMB $left
    }
    Start-Sleep -Seconds 1
}
