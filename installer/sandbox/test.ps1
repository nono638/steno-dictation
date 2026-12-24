# Tries an installer on a clean Windows PC: Windows Sandbox, a fresh Windows each time.
#   .\installer\sandbox\test.ps1 installer\output\<installer>.exe            (about 3 minutes)
#   .\installer\sandbox\test.ps1 installer\output\<installer>.exe -Voices    (about 20: it also
#       downloads the voices, about 14 GB, and makes a short recording on the processor)
# The person in the sandbox is called José and isn't an administrator, and the PC has no Visual
# C++ Runtime: the three things that broke earlier versions (docs/findings/2026-12-24-clean-windows.md).
# Needs "Windows Sandbox" turned on in Windows' optional features. Only one sandbox can run.
# 24 GB of memory: the voices need about 14 on the processor, and the sandbox has a small page file.
# Prints the report; exit code 0 = everything worked. Files: build\sandbox\out.
param([Parameter(Mandatory)][string]$Installer, [switch]$Voices, [int]$Minutes = 45)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$Work = Join-Path $Root "build\sandbox"
$In = Join-Path $Work "in"; $Out = Join-Path $Work "out"
if (Get-Process WindowsSandboxRemoteSession, WindowsSandboxClient -ErrorAction SilentlyContinue) {
    throw "A Windows Sandbox is already open. Close it first."
}
foreach ($d in $In, $Out) {
    if (Test-Path $d) { Remove-Item -Recurse -Force $d }
    New-Item -ItemType Directory -Force $d | Out-Null
}
Copy-Item $Installer (Join-Path $In "setup.exe")
Copy-Item (Join-Path $PSScriptRoot "*") $In -Include admin.ps1, user.ps1, checks.py, script.txt
if ($Voices) { New-Item -ItemType File (Join-Path $In "voices") | Out-Null }
$wsb = Join-Path $Work "test.wsb"
@"
<Configuration>
  <MappedFolders>
    <MappedFolder><HostFolder>$In</HostFolder><SandboxFolder>C:\in</SandboxFolder><ReadOnly>true</ReadOnly></MappedFolder>
    <MappedFolder><HostFolder>$Out</HostFolder><SandboxFolder>C:\out</SandboxFolder><ReadOnly>false</ReadOnly></MappedFolder>
  </MappedFolders>
  <LogonCommand><Command>powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\in\admin.ps1</Command></LogonCommand>
  <MemoryInMB>24576</MemoryInMB><vGPU>Disable</vGPU><Networking>Enable</Networking>
</Configuration>
"@ | Out-File $wsb -Encoding utf8
Start-Process $wsb
$report = Join-Path $Out "report.txt"; $done = Join-Path $Out "done.txt"
$until = (Get-Date).AddMinutes($Minutes)
while (-not (Test-Path $done) -and (Get-Date) -lt $until) { Start-Sleep 3 }
if (Test-Path $report) { Get-Content $report -Encoding utf8 }
$wsbExe = "$env:LOCALAPPDATA\Microsoft\WindowsApps\wsb.exe"
if (Test-Path $wsbExe) {  # only this one can be running
    & $wsbExe list | Select-String '[0-9a-f-]{36}' | ForEach-Object { & $wsbExe stop --id $_.Matches[0].Value }
}
if (-not (Test-Path $done)) { Write-Output "FAILED: not finished after $Minutes minutes (the report above is as far as it got)."; exit 1 }
if ((Get-Content $done) -ne "ok") { Write-Output "FAILED: see the report above."; exit 1 }
Write-Output "Everything worked."
exit 0
