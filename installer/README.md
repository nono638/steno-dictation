# Building the installer

```powershell
.\scripts\bootstrap.ps1            # once: makes .tools\ (uv, Python 3.12)
.\scripts\bump-version.ps1         # a new release: minor version bump (-Part patch|major on request)
.\installer\build.ps1              # version from pyproject.toml; writes the .exe and its .sha256
.\installer\build.ps1 -SignCommand 'signtool.exe sign /fd sha256 /tr <timestamp url> /td sha256 /a $f'
```

What a release needs and why: `docs/findings/2026-11-03-installer-release.md` (the Visual C++
Runtime, isolation from the computer's Python and uv settings, system certificates, long
paths, signing, silent installs).

`build.ps1` stages the files into `installer\stage` and compiles `steno-dictation.iss` with
[Inno Setup](https://jrsoftware.org/isdl.php) (6 or 7) if `ISCC.exe` is found (Inno Setup is only
needed on the computer that builds releases). The installer lands in `installer\output`.

## How the installed app works

| What | Where |
|---|---|
| Program files (source, engines' worker code, voices, uv, Python 3.12) | `%LOCALAPPDATA%\Programs\Steno Dictation Generator` (per user, no admin) |
| The app's Python environment (downloaded at install, about 3.5 GB) | `%LOCALAPPDATA%\Steno Dictation Generator\venv` |
| Voice engines (installed from Set up) | `%LOCALAPPDATA%\Steno Dictation Generator\engines\<name>\.venv` |
| Models, caches, settings, logs | `%LOCALAPPDATA%\Steno Dictation Generator` |
| Jobs and recordings | `%USERPROFILE%\Steno Dictation Generator` (see below) |

The `steno-installed` marker next to `src\` switches `_paths.py` to these locations.

**The jobs folder** (2026-11-11) is out of Documents, which OneDrive syncs on many computers
(Known Folder Move): gigabytes of recordings in people's cloud storage, and an "OneDrive -
<organization>" path that pushed file paths past 260 characters. `_paths.py` picks, first
match wins: `STENO_OUTPUT_DIR`; the folder chosen in Settings (`jobs-folder.txt` in the data
folder, one line, UTF-8 with a BOM so Inno Setup 6 reads it too); `Documents\Steno Dictation
Generator` if versions before 0.5 left jobs there and the new folder has none (never moved
silently: Settings → *Where jobs are saved* → **Move my jobs** copies, checks, saves the
choice, then deletes the old folder, holding the run lock, and the app restarts to use it);
else `%USERPROFILE%\Steno Dictation Generator`, or, if even that is inside OneDrive (its
`OneDrive*` environment variables), `%LOCALAPPDATA%\Steno Dictation Generator\jobs`. Media
names are shortened when the folder's path is long (`naming.fit_name`). Before
installing, the wizard shows `before-install.txt` (what's downloaded during setup and later),
and Next on the checklist compares what's ticked (and not there yet) with the free space
(`EnoughSpace` in the `.iss`; `ExtraDiskSpaceRequired` is only the smallest install). The installer then runs
`setup-env.cmd` (`uv sync --frozen --no-default-groups`: no Kokoro, so no GPL espeak-ng, and
no development tools; then `uv cache prune`) without waiting on it: a progress page watches
for `logs\install-exit.txt` and has a **Stop download** button, which kills this copy's
`uv.exe` (matched by its path) and its children. It checks `venv\.steno-ok`, written only
when the sync succeeded; running it again repairs a broken environment, and packages already
downloaded stay in uv's cache, so a stopped download continues. Output: `logs\install.log`.

**The progress bar**: `uv` doesn't report progress to a hidden window, so Setup starts
`install-progress.ps1` next to it. uv unpacks each package into its cache while downloading,
so its process's write counter (`WriteTransferCount`, one query a second, no adding up of
files) grows to the unpacked size of everything. `build.ps1` writes that total and the
download size to `download-size.txt` (`download_size.py`: the release's packages from
`uv export --no-default-groups`, unpacked sizes from this checkout's `.venv`, download sizes
from `uv.lock` or, for the PyTorch index, from the server). A try after a Stop counts what's
already in the cache; an upgrade over a finished install shows no percentage (its cache
holds the old packages too), only how much it downloaded. After the downloads, compiling and
the library check take a few minutes ("Almost done"). Readings go to
`logs\install-progress.txt`; without them (no sizes, or the helper didn't start) the bar only
animates, as before. Rebuild after `uv.lock` changes, so the sizes stay right.

Other details (from the installer audit, 2026-11-01):

- **Per user only**: an all-users install would put the environment in the admin's profile.
- **The app must be closed** to upgrade: it holds the `StenoDictation.Running` mutex
  (`AppMutex`), and its environment's files would be locked.
- **One window at a time**: a second launch hands its job file to the open window
  (`gui/app.py`, `QLocalServer`).
- **No console windows**: runs start `python.exe` with `CREATE_NO_WINDOW` (not `pythonw.exe`,
  for which that flag is ignored), so engine workers and ffmpeg share its hidden console
  (`_procs.py`).
- **Shortcuts** start in `{app}\src`, so the package is found even if Python 3.12 can't read
  the editable install's `.pth` (non-ASCII user folder); they carry the app icon and the
  `StenoDictation.App` AppUserModelID (taskbar grouping, notifications).
- **Upgrades** delete `{app}\src` and `{app}\engines` first, so removed modules don't
  linger. **Uninstall** removes the program folder and the environment, and asks before
  deleting the downloaded models.
- The build backend is pinned (`hatchling==1.33.0`): installs build the project.

Packages and models are downloaded from PyPI, the PyTorch index, Hugging Face, and Ollama on
the user's computer; the installer itself contains only this project's files plus uv and
Python.

Before installing, Setup checks the Microsoft Visual C++ Runtime (14.44 or newer); if it's
missing, it downloads it from Microsoft, checks the signature, and runs it (one permission
prompt). It also offers to turn on long paths when `%LOCALAPPDATA%` is long. After `uv sync`,
`setup-env.cmd` imports the app and the libraries its runs use; exit code 2 means they don't
load, and Setup says what to do. Setup's own log: `%TEMP%\Setup Log <date> #NNN.txt`.
Unattended: `Setup.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART` (the runtime still needs an
elevated prompt or an administrator).

Fixes from the installer review (2026-11-11), each with a test in `tests/test_release.py` or
`tests/test_installer.py` (the `.cmd` tests run a copy of `setup-env.cmd` with stand-ins for
uv and Python):

- `setup-env.cmd` puts redirections before `echo` (`>file echo %RC%`): `echo %RC%> file` with
  a one-digit code is a handle redirection, so the exit code was never written and Setup always
  blamed the internet connection. Exit codes: 0 ready, 1 the download failed, 2 the libraries
  don't load (Visual C++ Runtime), 3 files in use (the app was open, or antivirus).
- uv ignores the person's `uv.toml` files (`UV_NO_CONFIG=1`, here and in Set up's installs;
  the project's own `pyproject.toml` settings still apply, checked with uv 0.13.1).
- While it runs, `setup-env.cmd` keeps `logs\install-running.lock` open; once Setup can
  delete it, the script has ended, so a script that dies without an exit code (and
  `/VERYSILENT` has no Stop) doesn't keep Setup waiting forever.
- Setup removes `venv\.steno-ok` as it starts installing; the launcher (`launch.py`) won't
  start an installed copy without it and says to run Setup again. Before the download, Setup
  checks the app's mutex again (the app can be opened after Setup started).
- No folder page (`DisableDirPage`): uninstalling deletes `{app}`, which must never be (or hold)
  the jobs (the home folder's, Documents' from earlier versions, or the one chosen in
  Settings) or the data folder; a `/DIR=` or earlier folder that would is refused.
- Silent installs return a non-zero exit code when the components didn't install: 10 stopped
  or unknown, 11 download failed, 12 libraries don't load, 13 files in use.
- Engines kept from an earlier install: Set up counts one as installed only if the Python its
  `pyvenv.cfg` names still exists and (installed copy) its marker names the hash of the
  engine's `uv.lock` in this version; otherwise it offers **Repair** (an environment whose
  Python is gone is set aside first: `uv sync` would keep it as it is).
- An upgrade keeps the last install's answers (`setup-choices.txt`: compute, writer, voices),
  also when silent; the graphics card decides only on a first install.
- Uninstall's "also delete" includes the saved API keys (the app's entries in Windows Credential
  Manager, removed by `steno_dictation.forget_keys` while its Python is still there, and
  `%APPDATA%\steno-dictation\keys.env`) and says that a writer model downloaded in Ollama stays there. It keeps the data folder's
  `jobs` (the OneDrive fallback) and `jobs-folder.txt`, and names the jobs folder it keeps.

Clean-PC fixes (2026-12-24), tested in the same two files:

- **No Visual C++ Runtime**: PySide6 brings its own copy, so the old check passed while runs
  (which don't load PySide6) failed. The app now loads PySide6's copy when Windows has none
  (`_vcruntime.py`), so a RunPod-only install needs no administrator rights, and the check imports
  what a run needs. The voice engines' own environments still need the real runtime: Set up's
  installs end by loading the engine (`installer.CHECKS`), and it isn't "installed" until that works.
- **A download that fails is tried once more**, after uv's own 8 tries per file. If the output
  names a certificate, the second try uses uv's own certificates (`UV_SYSTEM_CERTS=0`), and
  `venv\.steno-own-certs` makes Set up's downloads do the same. **Stop** writes
  `logs\install-stop.txt` before it ends uv, so nothing starts again.
- **Signature checks** say whether the file is badly signed or the check couldn't run. Neither
  is ever run. PowerShell, `find`, `more`, and `findstr` are called by their full paths.
- **Ollama's installer** (2.1 GB) is deleted as soon as it has run. `OllamaDiskGB` counts it and
  the 3.8 GB it installs.
- **Windows 10 before 22H2**: Ollama doesn't run there, so its rows are off, with the reason.

## Before a public release

- Sign the installer (unsigned installers trigger Windows SmartScreen warnings): build with
  `-SignCommand`. SignPath offers free code signing for open-source projects:
  https://signpath.org/
- Try it on a clean PC: `.\installer\sandbox\test.ps1 <installer.exe> [-Voices]` installs it in
  Windows Sandbox as José, who isn't an administrator, without the Visual C++ Runtime, opens it,
  and with `-Voices` makes a recording. The sandbox has no graphics card.
- Try it on cards other than the RTX 5090.
- Check paths near Windows' 260-character limit (engine environments and model caches under a
  long user name); if they fail, document turning on long paths.
- `en-core-web-sm` downloads from GitHub at install; networks that block GitHub's file host
  would fail. Bundling that 12 MB wheel would avoid it.
