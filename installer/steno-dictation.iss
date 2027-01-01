; Inno Setup script for Steno Dictation Generator (docs/release-plan.md, part 7).
; Build with installer\build.ps1, which stages the files into installer\stage first and passes
; the version from pyproject.toml.
;
; What it does:
; - installs the app's files per user only (no administrator rights; an all-users install would
;   put the environment in the admin's profile): the source, the voice engines' worker code,
;   the voice library, a portable uv and Python 3.12;
; - marks the copy as installed (steno-installed), so data goes to %LOCALAPPDATA% and jobs to
;   %USERPROFILE%\Steno Dictation Generator, out of OneDrive (src/steno_dictation/_paths.py;
;   jobs an earlier version left in Documents stay there until Settings moves them);
; - says up front what it downloads (before-install.txt), then runs setup-env.cmd, which
;   downloads the app's packages (about 3.5 GB) into %LOCALAPPDATA%\Steno Dictation Generator\venv
;   and writes venv\.steno-ok only if that succeeded; it runs without blocking the wizard, so
;   a Stop button can end it (what's downloaded stays in uv's cache for the next try);
;   install-progress.ps1 measures how far it has got for the progress bar (sizes from
;   download-size.txt, which build.ps1 writes);
; - waits for a running copy of the app to close first (the app and its steno
;   command each hold an AppMutex), since its files in the environment would be locked;
; - the voice engines and models are installed from the app's Set up page, when clicked.
;
; Release practices (researched 2026-11-03, docs/findings/2026-11-03-installer-release.md):
; - torch and ctranslate2 need the Microsoft Visual C++ Runtime, which a fresh Windows lacks
;   (import torch fails: "c10.dll ... WinError 126/1114"). Microsoft's terms only let licensed
;   Visual Studio users redistribute it, so Setup downloads it from Microsoft's permalink when
;   it's missing or older than 14.44, checks it's signed by Microsoft, and runs it (one
;   Windows permission prompt; the runtime is machine-wide). setup-env.cmd then checks that
;   the libraries load, so a missing runtime is caught here, not at the first start;
; - a user folder with a long path (MAX_PATH, 260 characters) can break Python's imports from
;   the environment: Setup offers to turn on Windows' long paths (needs permission);
; - Setup writes a log (SetupLogging), messages are suppressible (/SUPPRESSMSGBOXES), and the
;   files carry version information; signing is optional (build.ps1 -SignCommand).

#define AppName "Steno Dictation Generator"
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define AppId "StenoDictation.App"
; the jobs folder chosen in the app's Settings, in the data folder (_paths.FOLDER_FILE_NAME)
#define JobsFolderFile "jobs-folder.txt"
#define Pythonw "{localappdata}\Steno Dictation Generator\venv\Scripts\pythonw.exe"
#define AppIcon "{app}\src\steno_dictation\gui\assets\steno.ico"
; the libraries' download in MB (build.ps1 measures both; these are fallbacks): everything for
; this computer's graphics card, and the much smaller RunPod-only set (no local-gpu group)
#ifndef LocalMB
  #define LocalMB "3600"
#endif
#ifndef CoreMB
  #define CoreMB "700"
#endif

[Setup]
AppId={{6B0F4C1E-3D2A-4B7E-9C51-2E8A7F3D9B10}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Steno Dictation Generator contributors
AppCopyright=Copyright (C) 2026 Steno Dictation Generator contributors. Apache License 2.0.
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}
VersionInfoDescription={#AppName} Setup
DefaultDirName={autopf}\{#AppName}
; no folder page (2026-11-11): uninstalling deletes {app}, so a folder holding the jobs (the home
; folder's, Documents for earlier versions, or one chosen in Settings) would lose them; the
; per-user default is fine. /DIR= is still checked: FolderProblem
DisableDirPage=yes
DefaultGroupName={#AppName}
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=output
OutputBaseFilename=Steno-Dictation-Generator-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
DisableProgramGroupPage=yes
LicenseFile=stage\LICENSE
; says how much is downloaded during setup and later, before anything is installed
InfoBeforeFile=before-install.txt
; the smallest environment setup-env.cmd downloads (RunPod only); what the other choices need is
; checked against the free space in [Code] (EnoughSpace), since it depends on what's picked
ExtraDiskSpaceRequired=1500000000
SetupIconFile=stage\src\steno_dictation\gui\assets\steno.ico
UninstallDisplayIcon={#AppIcon}
UninstallDisplayName={#AppName}
AppMutex=StenoDictation.Running,StenoDictation.Command
CloseApplications=yes
; Windows 10 1809: the oldest Qt 6 supports
MinVersion=10.0.17763
; a log in %TEMP% ("Setup Log <date> #001.txt"), for troubleshooting an install
SetupLogging=yes
#ifdef Sign
; build.ps1 -SignCommand passes /Ssteno=<command> and /DSign; the uninstaller is signed too
SignTool=steno
SignedUninstaller=yes
#endif

[InstallDelete]
; an upgrade replaces the code entirely, so modules a newer version dropped don't linger
Type: filesandordirs; Name: "{app}\src"
Type: filesandordirs; Name: "{app}\engines"

[Files]
Source: "stage\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
; where a keys file goes (Settings and Help point here): a starter keys.env that explains
; itself; never replaced, and left behind on uninstall (it may hold the person's keys)
Source: "keys.env.template"; DestDir: "{userappdata}\steno-dictation"; DestName: "keys.env"; Flags: onlyifdoesntexist uninsneveruninstall

[Dirs]
Name: "{userappdata}\steno-dictation"; Flags: uninsneveruninstall

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{#Pythonw}"; Parameters: "-E -m steno_dictation.launch"; WorkingDir: "{app}\src"; IconFilename: "{#AppIcon}"; AppUserModelID: "{#AppId}"; Comment: "Dictation practice recordings"
Name: "{autodesktop}\{#AppName}"; Filename: "{#Pythonw}"; Parameters: "-E -m steno_dictation.launch"; WorkingDir: "{app}\src"; IconFilename: "{#AppIcon}"; AppUserModelID: "{#AppId}"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"

[Run]
Filename: "{#Pythonw}"; Parameters: "-E -m steno_dictation.launch"; WorkingDir: "{app}\src"; Description: "Open Steno Dictation Generator"; Flags: postinstall nowait skipifsilent; Check: EnvironmentReady

[UninstallDelete]
; the program folder (including files Python wrote there, like __pycache__) and the app's own
; environment; downloads and settings are offered below; the jobs folder (your recordings:
; %USERPROFILE%\Steno Dictation Generator, Documents\... for earlier versions, or one chosen in
; Settings) is never touched
Type: filesandordirs; Name: "{app}"
Type: filesandordirs; Name: "{localappdata}\Steno Dictation Generator\venv"

[Code]
const
  VCKey = 'SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64';
  VCUrl = 'https://aka.ms/vc14/vc_redist.x64.exe';  { Microsoft's permalink to the latest }
  { 14.44+: programs built with newer compilers crash on older runtimes. The permalink gave
    14.52 on 2026-12-24 }
  VCMinMinor = 44;
  OllamaMinBuild = 19045;  { Windows 10 22H2, the oldest Ollama runs on (docs.ollama.com/windows) }
  { on disk, in GB, a little over what was measured; the engines and models as in
    src\steno_dictation\service\installer.py (ENGINE_SIZES_GB + MODEL_SIZES_GB) }
  CoreDiskGB = 2;
  LocalDiskGB = 7;
  OllamaDiskGB = 6;  { while it installs: its 2.1 GB installer and 3.8 GB of files (2026-12-24) }
  VoicesDiskGB = 10;
  PicturesDiskGB = 38;
  SignatureGood = 0;
  SignatureBad = 3;  { anything else: the check itself didn't run }
  LongPathsKey = 'SYSTEM\CurrentControlSet\Control\FileSystem';
  LongLocalAppData = 50;  { characters; the deepest file in the environment is ~200 below it }

var
  EnvOk: Boolean;
  EnvExit: Integer;  { setup-env.cmd's exit code; -1 = it didn't say }
  WasReady: Boolean;  { a finished environment was there before this Setup }
  StopRequested: Boolean;
  RestartNeeded: Boolean;
  DownloadPage: TOutputProgressWizardPage;
  VCDownloadPage: TDownloadWizardPage;
  StopButton: TNewButton;
  { the first question and the checklist (2026-11-21, docs/installer-plan.md) }
  UsePage: TInputOptionWizardPage;
  PartsPage: TWizardPage;
  Parts: TNewCheckListBox;
  GpuName: String;  { '' = no NVIDIA card found }
  GpuMiB: Integer;  { its memory in MiB, as nvidia-smi says (16376 for a 16 GB card) }
  LocalOk: Boolean;  { the card can run the voices (at least 5 GB, like recommend.card_problem) }
  OllamaThere: Boolean;
  OllamaRuns: Boolean;  { it's here already, or this Windows is new enough for it }
  { the last install's answers, so an upgrade keeps them (ReadEarlierChoices); '' = first install }
  EarlierCompute, EarlierWriter: String;
  EarlierVoices: Boolean;
  ItemOllama, ItemWriter, ItemNoWriter, ItemVoices, ItemPictures: Integer;
  WriterTags: TArrayOfString;  { the writer radio items' Ollama tags, by item index }
  ExtrasPage: TOutputProgressWizardPage;
  SkipButton: TNewButton;
  SkipRequested: Boolean;
  ExtrasResult: String;  { what firstrun.py reported: one "ok|skipped|failed <part>" per line }
  OllamaDownloadPage: TDownloadWizardPage;
  DeleteAll: Boolean;  { uninstalling: the person said to delete the downloads and keys too }

function GetTickCount: DWord; external 'GetTickCount@kernel32.dll stdcall';
function GetCurrentProcessId: Integer; external 'GetCurrentProcessId@kernel32.dll stdcall';

function RunPodOnly: Boolean; forward;
function EnoughSpace: Boolean; forward;

function EnvironmentReady(): Boolean;
begin
  Result := EnvOk;
end;

function NeedRestart(): Boolean;
begin
  Result := RestartNeeded;  { the Visual C++ Runtime replaced files in use }
end;

function VCRuntimeOk(): Boolean;
var
  Installed, Major, Minor: Cardinal;
begin
  Result := False;
  if RegQueryDWordValue(HKLM64, VCKey, 'Installed', Installed) and (Installed = 1) and
     RegQueryDWordValue(HKLM64, VCKey, 'Major', Major) and
     RegQueryDWordValue(HKLM64, VCKey, 'Minor', Minor) then
    Result := (Major > 14) or ((Major = 14) and (Minor >= VCMinMinor));
end;

(* Windows' own PowerShell by its full path: a computer's PATH can lack it, or have another
   program first. Setup is a 32-bit program, so {sysnative} is the real System32. *)
function PowerShell: String;
begin
  Result := ExpandConstant('{sysnative}\WindowsPowerShell\v1.0\powershell.exe');
end;

{ '' if the file is validly signed and the signer's name matches Signer (a PowerShell -like
  pattern); otherwise why it can't be run: badly signed, or the check itself didn't work
  (PowerShell blocked, say). Either way the file must not be run. }
function SignatureProblem(const FileName, Signer, Who: String): String;
var
  F: String;
  Code: Integer;
begin
  F := FileName;
  StringChangeEx(F, '''', '''''', True);
  if not Exec(PowerShell, '-NoProfile -ExecutionPolicy Bypass -Command "try { $s = ' +
    'Get-AuthenticodeSignature -LiteralPath ''' + F + ''' -ErrorAction Stop } catch ' +
    '{ exit 4 }; if (-not $s) { exit 4 }; if ($s.Status -eq ''Valid'' -and ' +
    '$s.SignerCertificate.Subject -like ''' + Signer + ''') { exit 0 } else { exit 3 }"', '',
    SW_HIDE, ewWaitUntilTerminated, Code) then
    Code := -1;
  Log('Signature check of ' + FileName + ': ' + IntToStr(Code));
  if Code = SignatureGood then
    Result := ''
  else if Code = SignatureBad then
    Result := 'The downloaded file isn''t signed by ' + Who + ', so it wasn''t run.'
  else
    Result := 'Setup couldn''t check who signed the downloaded file, so it wasn''t run. ' +
      '(Windows PowerShell, which does the check, may be blocked on this computer.)';
end;

{ The Visual C++ Runtime, if it's missing or old: downloaded from Microsoft, then installed
  (Windows asks for permission). A failure doesn't stop Setup: the library check at the end
  says what to do. }
procedure InstallVCRuntime;
var
  FileName, Params, Problem, Effect: String;
  Code: Integer;
begin
  if VCRuntimeOk() then
    Exit;
  Problem := '';
  VCDownloadPage.Clear;
  VCDownloadPage.Add(VCUrl, 'vc_redist.x64.exe', '');
  VCDownloadPage.Show;
  try
    try
      VCDownloadPage.Download;
    except
      if VCDownloadPage.AbortedByUser then
        Problem := 'The download was stopped.'
      else
        Problem := 'It could not be downloaded (' + GetExceptionMessage + ').';
    end;
  finally
    VCDownloadPage.Hide;
  end;
  FileName := ExpandConstant('{tmp}\vc_redist.x64.exe');
  if Problem = '' then
    Problem := SignatureProblem(FileName, '*O=Microsoft Corporation*', 'Microsoft');
  if Problem = '' then
  begin
    if WizardSilent then
      Params := '/install /quiet /norestart'
    else
      Params := '/install /passive /norestart';
    if not ShellExec('runas', FileName, Params, '', SW_SHOW, ewWaitUntilTerminated, Code) then
      Problem := 'Windows didn''t give permission to install it.'
    else if Code = 3010 then
      RestartNeeded := True
    else if (Code <> 0) and (Code <> 1638) then  { 1638: a newer one is already installed }
      Problem := 'Its installer stopped with code ' + IntToStr(Code) + '.';
  end;
  if Problem = '' then
    Exit;
  { the app itself has a stand-in for it (src\steno_dictation\_vcruntime.py), the voices don't }
  if RunPodOnly then
    Effect := 'Setup continues, and the app should work without it. '
  else
    Effect := 'Setup continues, but recordings can''t be made on this computer until it''s ' +
      'installed. ';
  SuppressibleMsgBox('This app uses the Microsoft Visual C++ Runtime, which is missing on this ' +
      'computer or too old. ' + Problem + #13#10#13#10 + Effect +
      'To install it yourself, download it from ' + VCUrl + ', run it, then run this Setup again.',
      mbError, MB_OK, IDOK);
end;

{ A long user folder can put files in the environment past Windows' 260-character limit,
  which Python can't open unless long paths are on. Offer to turn them on. }
procedure CheckLongPaths;
var
  Enabled: Cardinal;
  Code: Integer;
begin
  if Length(ExpandConstant('{localappdata}')) <= LongLocalAppData then
    Exit;
  if RegQueryDWordValue(HKLM64, LongPathsKey, 'LongPathsEnabled', Enabled) and (Enabled = 1) then
    Exit;
  if SuppressibleMsgBox('Your user folder''s path is long, so some of the app''s files will ' +
       'have paths longer than Windows allows by default. Turn on Windows'' long paths ' +
       'setting? Windows will ask for permission.', mbConfirmation, MB_YESNO, IDNO) = IDYES then
  begin
    if not ShellExec('runas', ExpandConstant('{sys}\reg.exe'), 'add "HKLM\' + LongPathsKey + '" /v LongPathsEnabled ' +
                     '/t REG_DWORD /d 1 /f', '', SW_HIDE, ewWaitUntilTerminated, Code) or
       (Code <> 0) then
      SuppressibleMsgBox('Long paths weren''t turned on. If the app doesn''t start, ask ' +
        'whoever manages this computer to turn on "Enable Win32 long paths".', mbInformation,
        MB_OK, IDOK);
  end;
end;

{ True if the folders are the same or one is inside the other. }
function Overlap(const A, B: String): Boolean;
var
  X, Y: String;
begin
  X := Lowercase(AddBackslash(ExpandFileName(A)));
  Y := Lowercase(AddBackslash(ExpandFileName(B)));
  Result := (Copy(X, 1, Length(Y)) = Y) or (Copy(Y, 1, Length(X)) = X);
end;

{ The jobs folder chosen in the app's Settings (src\steno_dictation\jobsfolder.py save_choice:
  one line, UTF-8 with a BOM, in the data folder), or '' if none was chosen. }
function ChosenJobsFolder(): String;
var
  Lines: TArrayOfString;
begin
  Result := '';
  if LoadStringsFromFile(ExpandConstant('{localappdata}\{#AppName}\{#JobsFolderFile}'), Lines) and
     (GetArrayLength(Lines) > 0) then
    Result := Trim(Lines[0]);
end;

{ Where the app keeps the jobs (src\steno_dictation\_paths.py, leaving out STENO_OUTPUT_DIR and
  the rare OneDrive fallback in the data folder, which the uninstaller keeps): the folder chosen
  in Settings, else the home folder's, or Documents' if an earlier version's jobs are there. }
function JobsFolder(): String;
begin
  Result := ChosenJobsFolder();
  if Result = '' then
  begin
    Result := ExpandConstant('{%USERPROFILE}\{#AppName}');
    if (not DirExists(Result)) and DirExists(ExpandConstant('{userdocs}\{#AppName}')) then
      Result := ExpandConstant('{userdocs}\{#AppName}');
  end;
end;

{ A message if installing in App would put Folder (what) at risk, else ''. }
function Clash(const App, Folder, What: String): String;
begin
  Result := '';
  if (Folder <> '') and Overlap(App, Folder) then
    Result := 'Setup can''t install the app in ' + App + ': uninstalling it deletes that ' +
      'folder, and ' + What + ' (' + Folder + ') would go with it. Install it in its usual ' +
      'folder instead (' + ExpandConstant('{autopf}\{#AppName}') + '); if an earlier copy is ' +
      'installed in ' + App + ', move your jobs somewhere safe, uninstall it, then run this ' +
      'Setup again.';
end;

{ Uninstalling deletes the program folder, so it must not hold (or be) the jobs or the app's
  data. The folder page is off, but /DIR= or an earlier install's folder still choose one.
  Every place the jobs may be: the home folder's (since 0.5), Documents' (earlier versions),
  and a folder chosen in Settings. }
function FolderProblem(): String;
var
  App: String;
begin
  App := WizardDirValue;
  Result := Clash(App, ExpandConstant('{localappdata}\{#AppName}'), 'the app''s data');
  if Result = '' then
    Result := Clash(App, ExpandConstant('{%USERPROFILE}\{#AppName}'), 'your jobs and recordings');
  if Result = '' then
    Result := Clash(App, ExpandConstant('{userdocs}\{#AppName}'),
                    'your jobs and recordings from earlier versions');
  if Result = '' then
    Result := Clash(App, ChosenJobsFolder(), 'your jobs and recordings');
end;

{ Delete the data folder except what holds or finds the jobs: "jobs" (where they go if the home
  folder is inside OneDrive) and the folder chosen in Settings ({#JobsFolderFile}). }
{ Keeps everything whose name starts with "jobs": the folder, the file that says where the chosen
  one is, and what a move that was cut short set aside ("jobs (unfinished move)", jobsfolder.py). }
procedure DeleteDataKeepingJobs(const Data: String);
var
  Found: TFindRec;
  Name: String;
begin
  if FindFirst(Data + '\*', Found) then
  try
    repeat
      Name := Found.Name;
      if (Name <> '.') and (Name <> '..') and
         (CompareText(Copy(Name, 1, 4), 'jobs') <> 0) then
      begin
        if Found.Attributes and FILE_ATTRIBUTE_DIRECTORY <> 0 then
          DelTree(Data + '\' + Name, True, True, True)
        else
          DeleteFile(Data + '\' + Name);
      end;
    until not FindNext(Found);
  finally
    FindClose(Found);
  end;
  RemoveDir(Data);  { only if nothing was kept }
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := FolderProblem();  { not empty: Setup stops with this message (exit code 7) }
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  if (not WizardSilent) and ((CurPageID = PartsPage.ID) or
     ((CurPageID = UsePage.ID) and RunPodOnly)) and not EnoughSpace then
  begin
    Result := False;  { stay on the page, to pick less }
    Exit;
  end;
  { also called for silent installs, which "click" Next }
  if (CurPageID = wpReady) and (FolderProblem() = '') then
  begin
    CheckLongPaths;
    InstallVCRuntime;
  end;
  Result := True;
end;

procedure StopClick(Sender: TObject);
begin
  if MsgBox('Stop the download? What''s downloaded so far is kept: run Setup again later to ' +
            'finish. The app won''t start until then.', mbConfirmation,
            MB_YESNO or MB_DEFBUTTON2) = IDYES then
  begin
    StopRequested := True;
    StopButton.Enabled := False;
  end;
end;

{ --- where the work runs, and what to download (2026-11-21) ------------------------------- }

{ "3.5 GB" / "700 MB" from MB }
function SizeText(MB: Integer): String;
var
  Tenths: Integer;
begin
  if MB < 1000 then
    Result := Format('%d MB', [((MB + 50) div 100) * 100])
  else
  begin
    Tenths := (MB * 10 + 512) div 1024;
    Result := Format('%d.%d GB', [Tenths div 10, Tenths mod 10]);
  end;
end;

{ The first NVIDIA card, from nvidia-smi (it comes with NVIDIA's driver; the app's own Python
  isn't there yet). No card or no driver: GpuName stays ''. }
procedure DetectGpu;
var
  Output: TExecOutput;
  Code, P: Integer;
  Line, Exe: String;
begin
  GpuName := '';
  GpuMiB := 0;
  (* Setup is a 32-bit program: {sys} is SysWOW64 for it, which has no nvidia-smi (0.9.0 found
     no card on a computer with an RTX 5090). {sysnative} is the real System32. *)
  Exe := ExpandConstant('{sysnative}\nvidia-smi.exe');
  if not FileExists(Exe) then  { older drivers }
    Exe := ExpandConstant('{commonpf64}\NVIDIA Corporation\NVSMI\nvidia-smi.exe');
  if not FileExists(Exe) then
    Exe := 'nvidia-smi.exe';  { on the PATH }
  try
    if ExecAndCaptureOutput(Exe, '--query-gpu=name,memory.total --format=csv,noheader,nounits',
         '', SW_HIDE, ewWaitUntilTerminated, Code, Output) and (Code = 0) and
       (GetArrayLength(Output.StdOut) > 0) then
    begin
      Line := Trim(Output.StdOut[0]);
      P := Pos(',', Line);
      if P > 0 then
      begin
        GpuName := Trim(Copy(Line, 1, P - 1));
        GpuMiB := StrToIntDef(Trim(Copy(Line, P + 1, Length(Line))), 0);
      end;
    end;
  except
    GpuName := '';
  end;
  { the voice model needs about 4.5 GB (service/recommend.py SMALLEST_VOICE_CARD_GB) }
  LocalOk := (GpuName <> '') and (GpuMiB >= 4608);
end;

function GpuGBText: String;
begin
  Result := IntToStr((GpuMiB + 512) div 1024) + ' GB';
end;

function OllamaInstalled: Boolean;
begin
  Result := FileExists(ExpandConstant('{localappdata}\Programs\Ollama\ollama.exe')) or
            FileExists(ExpandConstant('{commonpf64}\Ollama\ollama.exe'));
end;

{ Ollama's installer refuses to run on an older Windows. }
function WindowsRunsOllama: Boolean;
var
  Version: TWindowsVersion;
begin
  GetWindowsVersionEx(Version);
  Result := (Version.Major > 10) or ((Version.Major = 10) and (Version.Build >= OllamaMinBuild));
end;

{ The writer that suits this card: the same table as src\steno_dictation\service\recommend.py
  (GEMMA_TIERS, WRITER_MIN_VRAM_GB), tested on RunPod 2026-11-21. Keep the two together. }
function SuggestedWriter: String;
begin
  if GpuMiB >= 22 * 1024 then
    Result := 'gemma4:26b'
  else if GpuMiB >= 15 * 1024 then
    Result := 'gemma4:26b-a4b-it-qat'
  else if GpuMiB >= 7680 then
    Result := 'gemma4:e4b-it-qat'
  else
    Result := 'gemma4:e2b-it-qat';
end;

{ How the installed copy was set up, from the file SaveChoices wrote (the app's Set up page
  changes it too), so running a new version's Setup doesn't change it, silent or not: it once
  went by the graphics card alone, and removed the local libraries where it found none
  (2026-12-23). Before 0.8 there was no file, and every install had PyTorch. }
procedure ReadEarlierChoices;
var
  Data, Line: String;
  Lines: TArrayOfString;
  I: Integer;
begin
  EarlierCompute := '';
  EarlierWriter := '?';  { not known: an install before 0.8 }
  EarlierVoices := True;
  Data := ExpandConstant('{localappdata}\{#AppName}');
  if LoadStringsFromFile(Data + '\setup-choices.txt', Lines) then
    for I := 0 to GetArrayLength(Lines) - 1 do
    begin
      Line := Trim(Lines[I]);
      if Pos('compute=', Line) = 1 then
        EarlierCompute := Copy(Line, 9, Length(Line))
      else if Pos('writer=', Line) = 1 then
        EarlierWriter := Copy(Line, 8, Length(Line))
      else if Line = 'voices=no' then
        { unless they were added since, from Set up }
        EarlierVoices := DirExists(Data + '\engines\qwen3tts\.venv');
    end;
  if (EarlierCompute <> 'local') and (EarlierCompute <> 'runpod') and
     (EarlierCompute <> 'both') then
  begin
    EarlierCompute := '';
    if DirExists(Data + '\venv\Lib\site-packages\torch') then
      EarlierCompute := 'local';
  end;
end;

{ The writer to pick at first: the last install's ('' = none, chosen on purpose), or on a first
  install, or after a RunPod-only one or with a writer not offered now, what suits the card. }
function FirstWriter: String;
begin
  if not OllamaRuns then
  begin
    Result := '';
    Exit;
  end;
  Result := SuggestedWriter;
  if (EarlierCompute = 'local') or (EarlierCompute = 'both') then
    if (EarlierWriter = '') or (EarlierWriter = 'gemma4:26b') or
       (EarlierWriter = 'gemma4:26b-a4b-it-qat') or (EarlierWriter = 'gemma4:e4b-it-qat') or
       (EarlierWriter = 'gemma4:e2b-it-qat') then
      Result := EarlierWriter;
end;

function Compute: String;
begin
  if UsePage.Values[1] then
    Result := 'runpod'
  else if UsePage.Values[2] then
    Result := 'both'
  else
    Result := 'local';
end;

function RunPodOnly: Boolean;
begin
  Result := Compute = 'runpod';
end;

procedure AddWriter(const Tag, Text: String);
var
  I: Integer;
begin
  I := Parts.AddRadioButton(Text, '', 1, Tag = FirstWriter, OllamaRuns, nil);
  if I >= GetArrayLength(WriterTags) then
    SetArrayLength(WriterTags, I + 1);
  WriterTags[I] := Tag;
end;

function Mark(const Tag: String): String;
begin
  Result := '';
  if (Tag = SuggestedWriter) and (GpuName <> '') then
    Result := ' (recommended for your ' + GpuGBText + ' card)';
end;

procedure CreateChoicePages;
var
  Card, Picked: String;
  Info: TNewStaticText;
begin
  DetectGpu;
  ReadEarlierChoices;
  OllamaThere := OllamaInstalled;
  OllamaRuns := OllamaThere or WindowsRunsOllama;
  if GpuName = '' then
    Card := 'Setup couldn''t find an NVIDIA graphics card (or its driver isn''t installed). ' +
      'Without one, a recording can take hours on this computer; a card rented from RunPod is ' +
      'much faster.'
  else if not LocalOk then
    Card := 'This computer has an ' + GpuName + ' with ' + GpuGBText + ' of graphics ' +
      'memory: probably too little to make recordings on it (they need at least 5 GB).'
  else
    Card := 'This computer has an ' + GpuName + ' with ' + GpuGBText + ' of graphics memory.';
  if EarlierCompute <> '' then
    Picked := 'Your last choice is picked. '
  else
    Picked := 'Choose one. ';
  UsePage := CreateInputOptionPage(wpInfoBefore, 'How will you use the app?',
    'Where the scripts and recordings will be made.',
    Card + #13#10#13#10 + Picked + 'You can add the other later from the app''s Set up page.',
    True, False);
  UsePage.Add('On this computer: free, uses your graphics card. The app''s libraries are ' +
    'about ' + SizeText({#LocalMB}) + '; you pick the rest on the next page.');
  UsePage.Add('On rented cloud GPUs (RunPod) only: no graphics card needed, you pay RunPod ' +
    'by the minute. Downloads only about ' + SizeText({#CoreMB}) + '.');
  UsePage.Add('Both: this computer, and RunPod when you choose it.');
  if EarlierCompute = 'local' then  { an upgrade keeps how the app is used }
    UsePage.SelectedValueIndex := 0
  else if EarlierCompute = 'runpod' then
    UsePage.SelectedValueIndex := 1
  else if EarlierCompute = 'both' then
    UsePage.SelectedValueIndex := 2
  else if LocalOk then  { a first install: by the graphics card }
    UsePage.SelectedValueIndex := 0
  else
    UsePage.SelectedValueIndex := 1;
  { never locked (2026-11-22): detection can miss a card, so the person can always choose }
  { the list fills the page by default, which hid this note in 0.9.0 }
  UsePage.CheckListBox.Height := ScaleY(130);
  Info := TNewStaticText.Create(UsePage);
  Info.Parent := UsePage.Surface;
  Info.AutoSize := False;
  Info.WordWrap := True;
  Info.Width := UsePage.SurfaceWidth;
  Info.Height := ScaleY(60);
  Info.Top := UsePage.CheckListBox.Top + UsePage.CheckListBox.Height + ScaleY(8);
  Info.Caption := 'RunPod: you pay RunPod for the minutes a GPU works. A RunPod-only install writes ' +
    'scripts with Claude or ChatGPT (your own key) and grades transcripts too. Connect your ' +
    'RunPod account on the app''s Rent a GPU page.';

  PartsPage := CreateCustomPage(UsePage.ID, 'What to download',
    'Pick what Setup downloads now. Anything you leave out can be downloaded later from the ' +
    'app''s Set up page.');
  Parts := TNewCheckListBox.Create(PartsPage);
  Parts.Parent := PartsPage.Surface;
  Parts.Width := PartsPage.SurfaceWidth;
  Parts.Height := PartsPage.SurfaceHeight;
  Parts.Flat := True;
  Parts.AddCheckBox('The app''s libraries, including PyTorch for your graphics card (about ' +
    SizeText({#LocalMB}) + ')', 'needed', 0, True, False, False, False, nil);
  if OllamaThere then
    ItemOllama := Parts.AddCheckBox('Ollama: runs the script writer on this computer', 'already installed',
      0, True, False, False, False, nil)
  else if not OllamaRuns then
    ItemOllama := Parts.AddCheckBox('Ollama, which runs the script writer, needs Windows 10 ' +
      'version 22H2 or newer, and this Windows is older. Use Claude or ChatGPT to write ' +
      'scripts, or update Windows and get Ollama later from the app''s Set up page.', '', 0,
      False, False, False, False, nil)
  else
    ItemOllama := Parts.AddCheckBox('Ollama: a free program that runs the script writer on ' +
      'this computer (from ollama.com, about 2 GB)', '', 0, True, True, False, True, nil);
  ItemWriter := Parts.AddCheckBox('Script writer: Gemma 4, by Google. Pick a size:', '', 0,
    True, OllamaRuns, True, True, nil);
  AddWriter('gemma4:26b', 'Gemma 4 26B: best scripts, needs a 24 GB card (18 GB download)' + Mark('gemma4:26b'));
  AddWriter('gemma4:26b-a4b-it-qat', 'Gemma 4 26B, compressed: nearly as good, for 16 GB cards (16 GB download)' + Mark('gemma4:26b-a4b-it-qat'));
  AddWriter('gemma4:e4b-it-qat', 'Gemma 4 E4B: smaller and faster, weaker scripts; for 8 to 12 GB cards (6 GB download)' + Mark('gemma4:e4b-it-qat'));
  AddWriter('gemma4:e2b-it-qat', 'Gemma 4 E2B: smallest, weakest scripts (4 GB download)' + Mark('gemma4:e2b-it-qat'));
  ItemNoWriter := Parts.AddRadioButton('None: I''ll use Claude or ChatGPT instead (your own ' +
    'key; a few cents per script; your topic is sent to that company)', '', 1, FirstWriter = '', True, nil);
  ItemVoices := Parts.AddCheckBox('Voices: the Qwen3-TTS voice engine and its voice data ' +
    '(about 10 GB). Needed to make recordings on this computer.', '', 0, EarlierVoices, True, False,
    False, nil);
  ItemPictures := Parts.AddCheckBox('Pictures for videos (optional): an AI-drawn picture for ' +
    'each scene (about 38 GB). Without it, videos show a title card.', '', 0, False, True,
    False, False, nil);
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := (PartsPage <> nil) and (PageID = PartsPage.ID) and RunPodOnly;
end;

{ The writer to download ('' = none), from the checklist. }
function ChosenWriter: String;
var
  I: Integer;
begin
  Result := '';
  if RunPodOnly or not OllamaRuns or not Parts.Checked[ItemWriter] or Parts.Checked[ItemNoWriter] then
    Exit;
  for I := ItemWriter + 1 to ItemNoWriter - 1 do
    if Parts.Checked[I] then
      Result := WriterTags[I];
end;

function WantOllama: Boolean;
begin
  Result := (not RunPodOnly) and (not OllamaThere) and OllamaRuns and Parts.Checked[ItemOllama];
end;

function WantVoices: Boolean;
begin
  Result := (not RunPodOnly) and Parts.Checked[ItemVoices];
end;

function WantPictures: Boolean;
begin
  Result := (not RunPodOnly) and Parts.Checked[ItemPictures];
end;

{ On disk, in GB: the download sizes in the app's list (service\recommend.py GEMMA_TIERS). }
function WriterDiskGB(const Tag: String): Integer;
begin
  if Tag = 'gemma4:26b' then
    Result := 18
  else if Tag = 'gemma4:26b-a4b-it-qat' then
    Result := 16
  else if Tag = 'gemma4:e4b-it-qat' then
    Result := 7
  else if Tag = 'gemma4:e2b-it-qat' then
    Result := 5
  else
    Result := 0;
end;

{ Where Ollama keeps its models: the user folder, or where the person told it to. }
function OllamaModels: String;
begin
  Result := GetEnv('OLLAMA_MODELS');
  if Result = '' then
    Result := ExpandConstant('{%USERPROFILE}\.ollama\models');
end;

{ GB free on the folder's drive; -1 if Windows doesn't say. }
function FreeGB(const Folder: String): Integer;
var
  Free, Total: Int64;
begin
  Result := -1;
  if GetSpaceOnDisk64(AddBackslash(ExtractFileDrive(Folder)), Free, Total) then
    Result := Integer(Free div 1073741824);
end;

{ An engine's environment or model from an earlier install is there and finished (the markers
  in src\steno_dictation\service\installer.py). }
function EngineHas(const Engine, Marker: String): Boolean;
begin
  Result := FileExists(ExpandConstant('{localappdata}\{#AppName}\engines\') + Engine +
                       '\.venv\' + Marker);
end;

{ Compare what's picked (and isn't here yet) with the free space, and ask if it doesn't fit.
  False: go back and pick less. }
function EnoughSpace: Boolean;
var
  Data, Models, Text: String;
  App, Writer, Free: Integer;
begin
  Result := True;
  Data := ExpandConstant('{localappdata}\{#AppName}');
  Models := OllamaModels;
  App := 0;
  Writer := 0;
  if RunPodOnly then
  begin
    if not FileExists(Data + '\venv\.steno-ok') then
      App := CoreDiskGB;
  end
  else
  begin
    if not DirExists(Data + '\venv\Lib\site-packages\torch') then
      App := LocalDiskGB;
    if WantOllama then
      App := App + OllamaDiskGB;
    if WantVoices and not (EngineHas('qwen3tts', '.steno-ok') and
                           EngineHas('qwen3tts', '.model-ok')) then
      App := App + VoicesDiskGB;
    if WantPictures and not (EngineHas('imagegen', '.steno-ok') and
                             EngineHas('imagegen', '.model-ok')) then
      App := App + PicturesDiskGB;
    if ChosenWriter <> '' then
    begin
      { "gemma4:26b" is manifests\registry.ollama.ai\library\gemma4\26b }
      Text := ChosenWriter;
      StringChangeEx(Text, ':', '\', True);
      if not FileExists(Models + '\manifests\registry.ollama.ai\library\' + Text) then
        Writer := WriterDiskGB(ChosenWriter);
    end;
  end;
  if CompareText(ExtractFileDrive(Models), ExtractFileDrive(Data)) = 0 then
  begin
    App := App + Writer;
    Text := '';
    if Writer > 0 then
      Text := ' (' + IntToStr(Writer) + ' GB of that is the script writer, which Ollama keeps ' +
        'in ' + Models + ')';
    Writer := 0;
  end
  else
    Text := '';
  Free := FreeGB(Data);
  if (Free >= 0) and (App > Free) then
    Text := 'What you picked needs about ' + IntToStr(App) + ' GB of disk space' + Text +
      ', but drive ' + ExtractFileDrive(Data) + ' has only ' + IntToStr(Free) + ' GB free.'
  else
  begin
    Free := FreeGB(Models);
    if (Writer = 0) or (Free < 0) or (Writer <= Free) then
      Exit;
    Text := 'The script writer you picked needs about ' + IntToStr(Writer) + ' GB of disk ' +
      'space where Ollama keeps its models (' + Models + '), but drive ' +
      ExtractFileDrive(Models) + ' has only ' + IntToStr(Free) + ' GB free.';
  end;
  Log(Text);
  if RunPodOnly then
    Text := Text + ' Setup may not be able to finish.' + #13#10#13#10 + 'Go on anyway? ' +
      'Choose No to go back, then free some space.'
  else
    Text := Text + ' Some of it may not download.' + #13#10#13#10 + 'Go on anyway? Choose No ' +
      'to go back and pick less, or free some space first.';
  Result := MsgBox(Text, mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
end;

{ What the app reads at its first start (src\steno_dictation\service\compute.py). }
procedure SaveChoices;
var
  Data, Voices: String;
begin
  Data := ExpandConstant('{localappdata}\{#AppName}');
  if RunPodOnly or WantVoices then
    Voices := 'yes'  { RunPod only: never asked, so ticked if it's asked later }
  else
    Voices := 'no';
  ForceDirectories(Data);
  SaveStringToFile(Data + '\setup-choices.txt', 'compute=' + Compute + #13#10 + 'writer=' +
    ChosenWriter + #13#10 + 'voices=' + Voices + #13#10, False);
end;

procedure SkipClick(Sender: TObject);
begin
  if MsgBox('Skip the rest of these downloads? What''s finished is kept, and the rest can be ' +
            'downloaded later from the app''s Set up page.', mbConfirmation,
            MB_YESNO or MB_DEFBUTTON2) = IDYES then
  begin
    SkipRequested := True;
    SkipButton.Enabled := False;
  end;
end;

procedure InitializeWizard;
begin
  CreateChoicePages;
  DownloadPage := CreateOutputProgressPage('Downloading the app''s components',
    'Don''t open the app until Setup has finished.');
  StopButton := TNewButton.Create(DownloadPage);
  StopButton.Parent := DownloadPage.Surface;
  StopButton.Caption := 'Stop download';
  StopButton.Width := ScaleX(120);
  StopButton.Height := WizardForm.CancelButton.Height;
  StopButton.Top := DownloadPage.ProgressBar.Top + DownloadPage.ProgressBar.Height + ScaleY(16);
  StopButton.OnClick := @StopClick;
  VCDownloadPage := CreateDownloadPage('Downloading the Microsoft Visual C++ Runtime',
    'The app''s libraries need it. It comes from Microsoft (about 20 MB).', nil);
  OllamaDownloadPage := CreateDownloadPage('Downloading Ollama',
    'The free program that runs the script writer on this computer, from ollama.com.', nil);
  ExtrasPage := CreateOutputProgressPage('Downloading what you picked',
    'You can keep using your computer. Anything skipped or stopped can be downloaded later ' +
    'from the app''s Set up page.');
  SkipButton := TNewButton.Create(ExtrasPage);
  SkipButton.Parent := ExtrasPage.Surface;
  SkipButton.Caption := 'Skip the rest';
  SkipButton.Width := ScaleX(120);
  SkipButton.Height := WizardForm.CancelButton.Height;
  SkipButton.Top := ExtrasPage.ProgressBar.Top + ExtrasPage.ProgressBar.Height + ScaleY(16);
  SkipButton.OnClick := @SkipClick;
end;

{ Ends the download: kills this copy's uv (found by its path, so another program's uv is never
  touched) and everything it started. setup-env.cmd then writes its exit code and ends:
  install-stop.txt, written first, tells it not to try the download again. }
procedure KillDownload;
var
  Uv: String;
  Code: Integer;
begin
  SaveStringToFile(ExpandConstant('{localappdata}\{#AppName}\logs\install-stop.txt'), 'stop',
                   False);
  Uv := ExpandConstant('{app}\.tools\uv\uv.exe');
  StringChangeEx(Uv, '''', '''''', True);
  Exec(PowerShell, '-NoProfile -ExecutionPolicy Bypass -Command "Get-CimInstance ' +
       'Win32_Process | Where-Object { $_.ExecutablePath -eq ''' + Uv + ''' } | ' +
       'ForEach-Object { & $env:SystemRoot\System32\taskkill.exe /F /T /PID $_.ProcessId }"', '', SW_HIDE,
       ewWaitUntilTerminated, Code);
end;

{ The next space-separated word of S, removed from S. }
function NextWord(var S: String): String;
var
  P: Integer;
begin
  S := Trim(S);
  P := Pos(' ', S);
  if P = 0 then
  begin
    Result := S;
    S := '';
  end
  else
  begin
    Result := Copy(S, 1, P - 1);
    S := Copy(S, P + 1, Length(S));
  end;
end;

{ MB as GB with one decimal, the way Windows counts them: 1434 -> '1.4' }
function GB(MB: Integer): String;
var
  Tenths: Integer;
begin
  Tenths := (MB * 10 + 512) div 1024;
  Result := Format('%d.%d', [Tenths div 10, Tenths mod 10]);
end;

function TimeLeft(Seconds: Integer): String;
begin
  if Seconds < 60 then
    Result := 'less than a minute left'
  else if Seconds < 5400 then
    Result := Format('about %d min left', [(Seconds + 59) div 60])
  else
    Result := Format('about %d hours left', [(Seconds + 1800) div 3600]);
end;

procedure SetBar(Style: TNewProgressBarStyle);
begin
  if DownloadPage.ProgressBar.Style <> Style then
    DownloadPage.ProgressBar.Style := Style;
  DownloadPage.ProgressBar.Visible := True;
end;

{ Shows a reading from install-progress.ps1: "<state> <per mille> <done MB> <total MB>
  <seconds left>" (state checking, downloading or finishing; -1 = unknown). Without one
  (the helper didn't start, or no sizes in this build) the bar animates and counts minutes.
  SetText also keeps the wizard responsive, so it runs every time round the wait loop. }
procedure ShowProgress(Reading: String; Minutes: Integer);
var
  State, Detail: String;
  PerMille, DoneMB, TotalMB, Left: Integer;
begin
  State := NextWord(Reading);
  PerMille := StrToIntDef(NextWord(Reading), -1);
  DoneMB := StrToIntDef(NextWord(Reading), 0);
  TotalMB := StrToIntDef(NextWord(Reading), 0);
  Left := StrToIntDef(NextWord(Reading), -1);
  Detail := Format('%d min so far', [Minutes]);
  if State = 'finishing' then
  begin
    SetBar(npbstMarquee);
    DownloadPage.SetText('Almost done: setting up what was downloaded. This takes a few ' +
      'more minutes.', Detail);
  end
  else if (State = 'downloading') and (PerMille >= 0) and (TotalMB > 0) then
  begin
    if PerMille > 1000 then
      PerMille := 1000;
    SetBar(npbstNormal);
    DownloadPage.SetProgress(PerMille, 1000);
    Detail := Format('%s of %s GB (%d%%)', [GB(DoneMB), GB(TotalMB), PerMille div 10]);
    if Left >= 0 then
      Detail := Detail + ', ' + TimeLeft(Left);
    DownloadPage.SetText('Downloading. You can keep using your computer.', Detail);
  end
  else
  begin
    SetBar(npbstMarquee);
    if (State = 'downloading') and (DoneMB > 0) then
      Detail := Detail + Format(', about %s GB downloaded', [GB(DoneMB)]);
    DownloadPage.SetText('Downloading. You can keep using your computer.', Detail);
  end;
end;

{ AppMutex is only checked when Setup starts, so the app can have been opened since (from the
  wizard's pages, say). Open, it locks files in its environment and the download fails. }
procedure WaitForAppToClose;
var
  Waited: Integer;
begin
  Waited := 0;
  while CheckForMutexes('StenoDictation.Running,StenoDictation.Command') do
  begin
    if WizardSilent then
    begin
      if Waited >= 300 then
        Exit;  { 30 s, then try anyway: setup-env.cmd says (exit code 3) if files were in use }
      Sleep(100);
      Waited := Waited + 1;
    end
    else if MsgBox('Steno Dictation Generator is open, or one of its steno commands is running. ' +
                   'Close it, then click OK: Setup can''t ' +
                   'install the app''s components while it''s running.', mbError,
                   MB_OKCANCEL) = IDCANCEL then
      Exit;
  end;
end;

{ setup-env.cmd keeps logs\install-running.lock open while it runs, so it can't be deleted. Once
  it can (or if it never appeared in two minutes), the script has ended: with /VERYSILENT there's
  no Stop button, so without this a script that died before writing install-exit.txt would
  keep Setup waiting forever. It writes that file before letting the lock go. }
function EnvScriptEnded(const LockFile: String; var Seen: Boolean; Started: DWord): Boolean;
begin
  if FileExists(LockFile) then
  begin
    Seen := True;
    Result := DeleteFile(LockFile);
  end
  else
    Result := Seen or (GetTickCount - Started > 120000);
end;

{ Download the app's packages (setup-env.cmd) without blocking the wizard: install-progress.ps1
  measures how far it has got, and the page's Stop button works while setup-env.cmd runs. }
procedure DownloadComponents;
var
  Data, ExitFile, ProgressFile, LockFile, StopFile, LogFile, Flags, Reading, Mode: String;
  ExitText, ProgressText: AnsiString;
  Code, Loops: Integer;
  Started, Killed: DWord;
  SeenLock: Boolean;
begin
  Data := ExpandConstant('{localappdata}\Steno Dictation Generator');
  ExitFile := Data + '\logs\install-exit.txt';
  ProgressFile := Data + '\logs\install-progress.txt';
  LockFile := Data + '\logs\install-running.lock';
  StopFile := Data + '\logs\install-stop.txt';
  DeleteFile(ExitFile);
  DeleteFile(ProgressFile);
  DeleteFile(LockFile);
  DeleteFile(StopFile);
  SeenLock := False;
  StopRequested := False;
  StopButton.Enabled := True;
  if RunPodOnly then
    DownloadPage.Description := 'About ' + SizeText({#CoreMB}) + ' from the internet: the ' +
      'app itself, without the graphics card libraries (RunPod only). Don''t open the app ' +
      'until Setup has finished.'
  else
    DownloadPage.Description := 'About ' + SizeText({#LocalMB}) + ' from the internet: the ' +
      'app itself and PyTorch with NVIDIA''s libraries for your graphics card. On a fast ' +
      'connection this takes 10 to 20 minutes. Don''t open the app until Setup has finished.';
  Reading := '';
  ShowProgress(Reading, 0);
  DownloadPage.Show;
  try
    WaitForAppToClose;
    { a finished install's cache also holds the old version's packages: no percentage }
    Flags := '';
    if WasReady then
      Flags := ' -Upgrade';
    Mode := '';
    if RunPodOnly then
    begin
      Mode := 'core';
      Flags := Flags + ' -SizeFile download-size-core.txt';
    end;
    if Exec(ExpandConstant('{app}\setup-env.cmd'), Mode, ExpandConstant('{app}'), SW_HIDE,
            ewNoWait, Code) then  { if it can't start, no venv\.steno-ok: the error below }
    begin
      { only measures; if it doesn't start, the bar just animates }
      Exec(PowerShell, '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' +
           ExpandConstant('{app}\install-progress.ps1') + '" -App "' +
           ExpandConstant('{app}') + '" -Data "' + Data + '" -SetupPid ' +
           IntToStr(GetCurrentProcessId) + Flags, '', SW_HIDE, ewNoWait, Code);
      Started := GetTickCount;
      Killed := 0;
      Loops := 0;
      while not FileExists(ExitFile) do
      begin
        if StopRequested and (Killed = 0) then
        begin
          DownloadPage.SetText('Stopping...', '');
          KillDownload;
          Killed := GetTickCount;
        end;
        if (Killed <> 0) and (GetTickCount - Killed > 60000) then
          Break;  { stopped, but setup-env.cmd never wrote its exit code: don't wait forever }
        if (Loops mod 20 = 0) and EnvScriptEnded(LockFile, SeenLock, Started) then
          Break;  { ended without writing its exit code (or just wrote it: read below) }
        if Killed = 0 then
        begin
          if (Loops mod 10 = 0) and LoadStringFromFile(ProgressFile, ProgressText) then
            Reading := String(ProgressText);  { once a second; the helper writes that often }
          ShowProgress(Reading, (GetTickCount - Started) div 60000);
        end
        else
        begin
          SetBar(npbstMarquee);
          DownloadPage.SetText('Stopping...', '');
        end;
        Loops := Loops + 1;
        Sleep(100);
      end;
    end;
  finally
    DownloadPage.Hide;
  end;
  DeleteFile(LockFile);
  DeleteFile(StopFile);
  EnvOk := (not StopRequested) and FileExists(Data + '\venv\.steno-ok');
  EnvExit := -1;
  if LoadStringFromFile(ExitFile, ExitText) then
    EnvExit := StrToIntDef(Trim(String(ExitText)), -1);
  if not EnvOk then
  begin
    LogFile := Data + '\logs\install.log';
    if StopRequested then
      SuppressibleMsgBox('The download was stopped. Run Setup again to finish it; what''s ' +
        'downloaded so far is kept.', mbInformation, MB_OK, IDOK)
    else if EnvExit = 3 then
      SuppressibleMsgBox('Some of the app''s files were in use, so Setup couldn''t replace ' +
        'them. Close Steno Dictation Generator if it''s open (and don''t open it until Setup ' +
        'has finished), then run Setup again; it continues where it stopped. Antivirus ' +
        'checking the new files can also cause this: wait a minute before trying ' +
        'again.' + #13#10#13#10 + 'Details: ' + LogFile, mbError, MB_OK, IDOK)
    else if (EnvExit = 2) and VCRuntimeOk() then
      SuppressibleMsgBox('The app''s components were downloaded, but they don''t start on this ' +
        'computer: some files are missing or blocked, often by antivirus. Run Setup again. If ' +
        'this message comes back, let your antivirus allow the folder ' + Data + ', then run ' +
        'Setup once more.' + #13#10#13#10 + 'Details: ' + LogFile, mbError, MB_OK, IDOK)
    else if EnvExit = 2 then
      SuppressibleMsgBox('The app''s components were downloaded, but they don''t start on this ' +
        'computer. This usually means the Microsoft Visual C++ Runtime is missing: install ' +
        'it from ' + VCUrl + ', restart Windows, then run Setup again.' + #13#10#13#10 +
        'Details: ' + LogFile, mbError, MB_OK, IDOK)
    else
      SuppressibleMsgBox('The app''s components could not be downloaded. Check the internet ' +
        'connection and the free disk space, then run Setup again (it continues where it ' +
        'stopped).' + #13#10#13#10 + 'If you ask for help, send this file: ' + LogFile + #13#10 +
        'and the newest "Setup Log" file in ' + ExpandConstant('{%TEMP}'), mbError, MB_OK, IDOK);
  end;
end;

{ Ollama, if it was ticked: its own installer, from ollama.com, signature checked, run
  silently (it installs per user, no permission prompt). A failure doesn't stop Setup: the
  app's Set up page offers it again. }
procedure InstallOllama;
var
  FileName, Problem: String;
  Code: Integer;
begin
  Problem := '';
  OllamaDownloadPage.Clear;
  OllamaDownloadPage.Add('https://ollama.com/download/OllamaSetup.exe', 'OllamaSetup.exe', '');
  OllamaDownloadPage.Show;
  try
    try
      OllamaDownloadPage.Download;
    except
      if OllamaDownloadPage.AbortedByUser then
        Problem := 'The download was stopped.'
      else
        Problem := 'It could not be downloaded (' + GetExceptionMessage + ').';
    end;
  finally
    OllamaDownloadPage.Hide;
  end;
  FileName := ExpandConstant('{tmp}\OllamaSetup.exe');
  if Problem = '' then
    Problem := SignatureProblem(FileName, '*Ollama*', 'Ollama');
  if Problem = '' then
  begin
    ExtrasPage.SetText('Installing Ollama...', '');
    ExtrasPage.Show;
    try
      if not Exec(FileName, '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART', '', SW_HIDE,
                  ewWaitUntilTerminated, Code) then
        Problem := 'Its installer didn''t start.'
      else if Code <> 0 then
        Problem := 'Its installer stopped with code ' + IntToStr(Code) + '.';
    finally
      ExtrasPage.Hide;
    end;
  end;
  DeleteFile(FileName);  { 2 GB: without this it stays until Setup ends }
  OllamaThere := OllamaInstalled;
  if (Problem <> '') or not OllamaThere then
    SuppressibleMsgBox('Ollama wasn''t installed. ' + Problem + #13#10#13#10 + 'Setup ' +
      'continues without it. Get it later from the app''s Set up page (or ollama.com); the ' +
      'script writer downloads after that.', mbInformation, MB_OK, IDOK);
end;

{ Ends firstrun.py and everything it started (uv, an engine's Python), found by its command
  line, so nothing else is touched. ($PID: not this search, whose own command line has the
  name in it too.) }
procedure KillExtras;
var
  Code: Integer;
begin
  Exec(PowerShell, '-NoProfile -ExecutionPolicy Bypass -Command "Get-CimInstance ' +
       'Win32_Process | Where-Object { $_.ProcessId -ne $PID -and ' +
       '$_.CommandLine -like ''*steno_dictation.service.firstrun*'' } | ' +
       'ForEach-Object { & $env:SystemRoot\System32\taskkill.exe /F /T /PID $_.ProcessId }"', '', SW_HIDE,
       ewWaitUntilTerminated, Code);
end;

procedure SetExtrasBar(Style: TNewProgressBarStyle);
begin
  if ExtrasPage.ProgressBar.Style <> Style then
    ExtrasPage.ProgressBar.Style := Style;
  ExtrasPage.ProgressBar.Visible := True;
end;

{ firstrun.py is still running (asked of Windows by its command line; $PID leaves out the
  asking PowerShell, which has the name in its own) }
function ExtrasRunning: Boolean;
var
  Code: Integer;
begin
  Result := not (Exec(PowerShell, '-NoProfile -ExecutionPolicy Bypass -Command "if ' +
    '(Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and ' +
    '$_.CommandLine -like ''*steno_dictation.service.firstrun*'' }) { exit 0 } else { exit 1 }"', '', SW_HIDE,
    ewWaitUntilTerminated, Code) and (Code = 1));
end;

{ "<part> <of> <per mille|-1> <text>" from firstrun.py }
procedure ShowExtras(Reading: String; Minutes: Integer);
var
  Part, Total, PerMille: Integer;
  Detail: String;
begin
  Part := StrToIntDef(NextWord(Reading), 0);
  Total := StrToIntDef(NextWord(Reading), 0);
  PerMille := StrToIntDef(NextWord(Reading), -1);
  Detail := Format('%d min so far', [Minutes]);
  if Total > 0 then
    Detail := Format('Part %d of %d. ', [Part, Total]) + Detail;
  if PerMille >= 0 then
  begin
    if PerMille > 1000 then
      PerMille := 1000;
    SetExtrasBar(npbstNormal);
    ExtrasPage.SetProgress(PerMille, 1000);
    Detail := Detail + Format(' (%d%%)', [PerMille div 10]);
  end
  else
    SetExtrasBar(npbstMarquee);
  if Trim(Reading) = '' then
    Reading := 'Starting...';
  ExtrasPage.SetText(Reading, Detail);
end;

{ The parts ticked on the checklist (service\firstrun.py, the same code as the app's Set up
  page). Each is skipped if it's already there. Never stops Setup: what fails or is skipped
  shows in the app's Set up page with a Download button. }
procedure DownloadExtras;
var
  Data, Py, Params, ProgressFile, DoneFile, Writer, Reading: String;
  Text: AnsiString;
  Code, Loops: Integer;
  Started, Killed: DWord;
begin
  ExtrasResult := '';
  Writer := ChosenWriter;
  if not OllamaThere then
    Writer := '';  { nothing to run it: the app offers both later }
  if (Writer = '') and not WantVoices and not WantPictures then
    Exit;
  Data := ExpandConstant('{localappdata}\{#AppName}');
  ProgressFile := Data + '\logs\setup-downloads-progress.txt';
  DoneFile := Data + '\logs\setup-downloads-done.txt';
  DeleteFile(ProgressFile);
  DeleteFile(DoneFile);
  Py := Data + '\venv\Scripts\python.exe';
  Params := '-E -s -m steno_dictation.service.firstrun --progress "' + ProgressFile +
    '" --done "' + DoneFile + '"';
  if Writer <> '' then
    Params := Params + ' --writer ' + Writer;
  if WantVoices then
    Params := Params + ' --voices';
  if WantPictures then
    Params := Params + ' --pictures';
  SkipRequested := False;
  SkipButton.Enabled := True;
  ShowExtras('', 0);
  ExtrasPage.Show;
  try
    if Exec(Py, Params, ExpandConstant('{app}\src'), SW_HIDE, ewNoWait, Code) then
    begin
      Started := GetTickCount;
      Killed := 0;
      Loops := 0;
      while not FileExists(DoneFile) do
      begin
        if SkipRequested and (Killed = 0) then
        begin
          ExtrasPage.SetText('Stopping...', '');
          KillExtras;
          Killed := GetTickCount;
        end;
        if (Killed <> 0) and (GetTickCount - Killed > 30000) then
          Break;
        if (Killed = 0) and (Loops mod 10 = 0) then
        begin
          if LoadStringFromFile(ProgressFile, Text) then
            Reading := String(Text);
          ShowExtras(Reading, (GetTickCount - Started) div 60000);
        end
        else
          ExtrasPage.SetText(ExtrasPage.Msg1Label.Caption, ExtrasPage.Msg2Label.Caption);
        Loops := Loops + 1;
        Sleep(100);
        { the helper ended without a report (it crashed): don't wait forever }
        if (Loops mod 100 = 0) and not ExtrasRunning then
          Break;
      end;
    end;
  finally
    ExtrasPage.Hide;
  end;
  if LoadStringFromFile(DoneFile, Text) then
    ExtrasResult := String(Text);
  if SkipRequested then
    SuppressibleMsgBox('The rest was skipped. Download it later from the app''s Set up page.',
      mbInformation, MB_OK, IDOK)
  else if (ExtrasResult = '') or (Pos('failed', ExtrasResult) > 0) then
    SuppressibleMsgBox('Some of what you picked didn''t download. The app works without it; ' +
      'its Set up page shows what''s missing, with a Download button.' + #13#10#13#10 +
      'Details: ' + Data + '\logs\setup-downloads.log', mbInformation, MB_OK, IDOK);
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Marker: String;
begin
  if CurStep = ssInstall then
  begin
    { from here until setup-env.cmd succeeds, the environment doesn't count as finished, so
      the app won't start on it (src\steno_dictation\launch.py) }
    Marker := ExpandConstant('{localappdata}\Steno Dictation Generator\venv\.steno-ok');
    WasReady := FileExists(Marker);
    DeleteFile(Marker);
  end
  else if CurStep = ssPostInstall then
  begin
    SaveChoices;
    DownloadComponents;
    { a silent install (/VERYSILENT) gets only the libraries, as before 0.9: no one ticked
      anything, so nothing tens of GB is downloaded unasked }
    if EnvOk and not RunPodOnly and not WizardSilent then
    begin
      if WantOllama then
        InstallOllama;
      DownloadExtras;
    end;
  end;
end;

{ Setup finished, but did the app's components install? A silent install (/VERYSILENT) has no
  one to read the message, so its exit code says: 0 ready, 10 stopped or unknown, 11 the
  download failed, 12 the libraries don't load (Visual C++ Runtime), 13 files were in use. }
function GetCustomSetupExitCode: Integer;
begin
  if EnvOk then
    Result := 0
  else if (not StopRequested) and (EnvExit >= 1) and (EnvExit <= 3) then
    Result := 10 + EnvExit
  else
    Result := 10;
end;

{ Ends the saved API keys: the app's entries in Windows Credential Manager (forget_keys.py, with
  the app's own Python, so before the files are removed) and the plain-text file. }
procedure DeleteKeys(const Data, Keys: String);
var
  Code: Integer;
begin
  if not (Exec(Data + '\venv\Scripts\python.exe', '-E -s -m steno_dictation.forget_keys',
               ExpandConstant('{app}\src'), SW_HIDE, ewWaitUntilTerminated, Code) and
          (Code = 0)) then
    SuppressibleMsgBox('Saved API keys may still be on this computer. To remove them, open ' +
      'Credential Manager from the Start menu, choose Windows Credentials, and remove each ' +
      'entry with "{#AppName}" in its name.', mbInformation, MB_OK, IDOK);
  DeleteFile(Keys);
  RemoveDir(ExtractFileDir(Keys));  { only if nothing else is in it }
end;

{ Offer to remove the downloaded models and settings too (tens of GB), and the saved API keys
  (src\steno_dictation\credentials.py: Windows Credential Manager, and keys_file,
  %APPDATA%\steno-dictation\keys.env). Asked before anything is removed, since the keys need the
  app's Python. The jobs are never deleted (JobsFolder, DeleteDataKeepingJobs). }
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Data, Keys: String;
begin
  Data := ExpandConstant('{localappdata}\Steno Dictation Generator');
  Keys := ExpandConstant('{userappdata}\steno-dictation\keys.env');
  if CurUninstallStep = usUninstall then
  begin
    DeleteAll := (DirExists(Data) or FileExists(Keys)) and (SuppressibleMsgBox('Also delete ' +
        'the downloaded voice engines and models, settings, and logs (' + Data + '), and any ' +
        'API keys saved in the app (for Claude, ChatGPT, or RunPod)? Your jobs and recordings (' +
        JobsFolder() + ') are kept either way.' + #13#10#13#10 + 'A script writer model ' +
        'downloaded in Ollama stays in Ollama; remove it there if you don''t need it.',
        mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES);
    if DeleteAll then
      DeleteKeys(Data, Keys);
  end
  else if (CurUninstallStep = usPostUninstall) and DeleteAll then
    DeleteDataKeepingJobs(Data);  { the jobs folder chosen in Settings, or jobs\, stay }
end;
