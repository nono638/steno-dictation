# Runs inside the sandbox as its administrator (test.ps1): makes the person, José, and starts
# user.ps1 as them; later installs the Visual C++ Runtime when user.ps1 asks for it.
$ProgressPreference = "SilentlyContinue"
if ($env:USERNAME -ne "WDAGUtilityAccount") { throw "This is only for Windows Sandbox." }
# The sandbox checks every .msi against an application-control policy, which takes many minutes;
# an ordinary PC doesn't. Off, in the sandbox only.
reg.exe add HKLM\SYSTEM\CurrentControlSet\Control\CI\Policy /v VerifiedAndReputablePolicyState /t REG_DWORD /d 0 /f | Out-Null
"" | CiTool.exe --refresh --json | Out-Null
$name = "Jos$([char]0xE9)"
$password = ConvertTo-SecureString "Aa1!$([guid]::NewGuid())" -AsPlainText -Force
New-LocalUser -Name $name -Password $password | Out-Null
Add-LocalGroupMember -Group Users -Member $name
icacls.exe C:\out /grant "${name}:(OI)(CI)M" | Out-Null
$who = New-Object Management.Automation.PSCredential($name, $password)
Start-Process powershell.exe -Credential $who -LoadUserProfile -WorkingDirectory C:\ `
    -ArgumentList "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "C:\in\user.ps1"
while (-not (Test-Path C:\out\runtime-wanted.txt)) { Start-Sleep 1 }
$file = "$env:TEMP\vc_redist.x64.exe"
Invoke-WebRequest https://aka.ms/vc14/vc_redist.x64.exe -OutFile $file -UseBasicParsing
$p = Start-Process $file -ArgumentList "/install", "/quiet", "/norestart" -PassThru -Wait
"exit code $($p.ExitCode)" | Out-File C:\out\runtime-installed.txt
