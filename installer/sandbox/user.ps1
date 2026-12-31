# Runs inside the sandbox as José, who isn't an administrator (test.ps1). Writes C:\out\report.txt
# and, at the end, C:\out\done.txt ("ok" or "failed").
$ProgressPreference = "SilentlyContinue"
$env:PYTHONIOENCODING = "utf-8"; [Console]::OutputEncoding = [Text.Encoding]::UTF8
$App = "$env:LOCALAPPDATA\Programs\Steno Dictation Generator"
$Data = "$env:LOCALAPPDATA\Steno Dictation Generator"
$Python = "$Data\venv\Scripts\python.exe"
$script:Failed = 0
function Say($text) { "$(Get-Date -Format HH:mm:ss) $text" | Out-File C:\out\report.txt -Append -Encoding utf8 }
function Step($what, [scriptblock]$do) {  # $do's last output is an exit code
    $start = Get-Date
    $lines = @(& $do)
    $code = $lines[-1]
    if ($lines.Count -gt 1) { $lines[0..($lines.Count - 2)] | ForEach-Object { Say "    $_" } }
    if ("$code" -ne "0") { $script:Failed++ }
    $word = if ("$code" -eq "0") { "ok" } else { "FAILED (exit code $code)" }
    Say "$word  $what  $([int]((Get-Date) - $start).TotalSeconds) s"
}
function Install($log) {
    $p = Start-Process C:\in\setup.exe -PassThru -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/LOG=C:\out\$log"
    $p.WaitForExit()
    Copy-Item "$Data\logs" "C:\out\logs-$log" -Recurse -Force -ErrorAction SilentlyContinue
    $p.ExitCode
}
function Checks([string[]]$What) {
    Push-Location "$App\src"
    & $Python -E -X utf8 C:\in\checks.py @What 2>&1 | ForEach-Object { "$_" }
    Pop-Location
    $LASTEXITCODE
}
Say "$env:USERPROFILE, Windows $([Environment]::OSVersion.Version), Visual C++ Runtime: $(Test-Path "$env:SystemRoot\System32\msvcp140.dll")"
Step "Setup, for rented GPUs only, without administrator rights" { Install setup1.log }
Step "what a run needs loads, and every service answers" { Checks run, web }
Step "the app opens" {
    $start = Get-ChildItem "$env:APPDATA\Microsoft\Windows\Start Menu\Programs" -Recurse -Filter "Steno Dictation*.lnk" | Select-Object -First 1
    Start-Process $start.FullName
    $title = ""
    foreach ($i in 1..60) {
        Start-Sleep 1
        $app = Get-Process pythonw -ErrorAction SilentlyContinue | Where-Object MainWindowTitle | Select-Object -First 1
        if ($app) { $title = $app.MainWindowTitle; break }
    }
    "window: $title"
    $log = @(Get-Content "$Data\logs\app.log" -Encoding utf8)
    $log
    $wrong = @($log | Select-String " (WARNING|ERROR|CRITICAL) ").Count
    Get-Process pythonw -ErrorAction SilentlyContinue | Stop-Process -Force
    if ($title -and -not $wrong) { 0 } else { 1 }
}
Step "the steno command, set up for rented GPUs only" {  # as docs\cli.md says to start it
    Set-Alias steno "$env:LOCALAPPDATA\Steno Dictation Generator\venv\Scripts\steno.exe"
    $bad = 0
    foreach ($try in @(  # the exit code each should give, and words it should say
        @(0, "topic", @("--help")),
        @(2, "Still needed: RunPod", @("setup")),
        @(0, "1 idea", @("ideas", "--random")),
        @(1, "on a rented GPU", @("make", "--script", "C:\in\script.txt", "--wpm", "180", "--dry-run")),
        @(1, "steno make --script", @("take", "C:\in\script.txt", "--wpm", "180")))) {
        $code, $words, $line = $try
        $said = (steno @line 2>&1 | ForEach-Object { "$_" }) -join "`n"
        if ($LASTEXITCODE -ne $code -or $said -notmatch $words) {
            $bad = 1
            "steno $line gave exit code ${LASTEXITCODE}, not ${code}, or didn't say '$words':"
            $said -split "`n"
        }
    }
    $bad
}
if (Test-Path C:\in\voices) {
    New-Item -ItemType File C:\out\runtime-wanted.txt | Out-Null
    while (-not (Test-Path C:\out\runtime-installed.txt)) { Start-Sleep 1 }
    [IO.File]::WriteAllText("$Data\setup-choices.txt", "compute=local`r`nwriter=`r`nvoices=no`r`npictures=no`r`n")
    Step "Setup again, for recordings on this computer" { Install setup2.log }
    Step "what a run on this computer needs loads" { Checks run, local }
    Step "the voices download" {
        Push-Location "$App\src"
        & $Python -E -s -X utf8 -m steno_dictation.service.firstrun --progress C:\out\voices.txt --done C:\out\voices-done.txt --voices
        Pop-Location
        Get-Content C:\out\voices-done.txt
        $LASTEXITCODE
    }
    Step "a short recording on the processor" {
        Push-Location "$App\src"
        & $Python -E -X utf8 -m steno_dictation.cli take C:\in\script.txt --wpm 180 --out C:\out\take 2>&1 | ForEach-Object { "$_" }
        Pop-Location
        # 2: made, but a check says to listen (four lines are too few to pace exactly)
        if ($LASTEXITCODE -eq 2 -and (Get-ChildItem C:\out\take -Recurse -Filter *.wav)) { 0 } else { $LASTEXITCODE }
    }
}
Copy-Item "$Data\logs" C:\out\logs-last -Recurse -Force -ErrorAction SilentlyContinue
$(if ($script:Failed) { "failed" } else { "ok" }) | Out-File C:\out\done.txt -Encoding ascii
