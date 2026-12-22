@echo off
rem Creates (or repairs) the app's Python environment for an installed copy. The installer runs
rem this after copying the files; running it again repairs a broken install. Everything it
rem downloads goes to %LOCALAPPDATA%\Steno Dictation Generator (the program folder may be read-only).
rem Kokoro (needs GPL espeak-ng) and the development tools are left out: --no-default-groups.
rem venv\.steno-ok is written only when the whole sync succeeded and the main libraries load.
rem When done, it writes the exit code to logs\install-exit.txt: the installer runs this without
rem waiting and watches for that file, so its Stop button keeps working. While it runs it keeps
rem logs\install-running.lock open (handle 9), so it can't be deleted: once Setup can delete it,
rem this script has ended, whether or not it wrote its exit code (2026-11-11).
rem Exit codes: 0 ready, 1 the download failed, 2 downloaded but the libraries don't load
rem (usually the Microsoft Visual C++ Runtime is missing), 3 files in the environment were in use
rem (the app was open, or antivirus was scanning them).
rem Argument 1 (2026-11-21): "core" for a RunPod-only install, which leaves out the local-gpu
rem group (PyTorch, Whisper, NVIDIA's libraries: most of the download) and doesn't check them;
rem anything else (or nothing) installs everything. venv\.steno-compute keeps the choice.
rem Redirections go before echo: "echo %RC%> file" with a one-digit RC is a handle redirection
rem ("0>", "1>", "2>"), which writes nothing (2026-11-11).
setlocal
rem the person's own uv and Python settings must not change this install (2026-11-03)
for /f "delims==" %%v in ('set UV_ 2^>nul') do set "%%v="
for %%v in (PYTHONPATH PYTHONHOME PYTHONSTARTUP PYTHONUSERBASE VIRTUAL_ENV) do set "%%v="
rem nor their uv.toml (%APPDATA%\uv, %PROGRAMDATA%\uv): uv reads those without any UV_ variable
set "UV_NO_CONFIG=1"
set "APP=%~dp0"
set "DATA=%LOCALAPPDATA%\Steno Dictation Generator"
set "UV_CACHE_DIR=%DATA%\cache\uv"
set "UV_PYTHON_INSTALL_DIR=%APP%.tools\python"
set "UV_PYTHON_INSTALL_REGISTRY=0"
set "UV_MANAGED_PYTHON=1"
set "UV_PYTHON_DOWNLOADS=manual"
set "UV_PROJECT_ENVIRONMENT=%DATA%\venv"
rem Windows' certificates: antivirus and company proxies that inspect HTTPS add their own
set "UV_SYSTEM_CERTS=1"
rem compiled now, so the first start isn't slow
set "UV_COMPILE_BYTECODE=1"
set "LOG=%DATA%\logs\install.log"
set "GROUPS=--group local-gpu"
set "CHECK=import torch, ctranslate2, PySide6.QtWidgets, steno_dictation.gui.app"
set "COMPUTE=local"
if /i "%~1"=="core" (
  set "GROUPS="
  set "CHECK=import PySide6.QtWidgets, steno_dictation.gui.app"
  set "COMPUTE=runpod"
)
if not exist "%DATA%\logs" mkdir "%DATA%\logs"
if exist "%DATA%\venv\.steno-ok" del "%DATA%\venv\.steno-ok"
if exist "%DATA%\logs\install-exit.txt" del "%DATA%\logs\install-exit.txt"
call :main 9>"%DATA%\logs\install-running.lock"
exit /b %errorlevel%

:main
rem added to, not started over: when a retry fails too, the first failure is still there
>>"%LOG%" echo %date% %time% started: "%APP%"
>>"%LOG%" ver
call :sync
set "RC=%errorlevel%"
>>"%LOG%" echo %date% %time% finished, exit code %RC%
>"%DATA%\logs\install-exit.txt" echo %RC%
exit /b %RC%

:sync
rem where this try's output starts in install.log, to look for "files in use" in it only
set "BEFORE=0"
for /f %%n in ('type "%LOG%" ^| find /c /v ""') do set "BEFORE=%%n"
"%APP%.tools\uv\uv.exe" sync --project "%APP%." --frozen --no-default-groups %GROUPS% --no-progress >> "%LOG%" 2>&1
if not errorlevel 1 goto synced
more +%BEFORE% "%LOG%" | findstr /l /i /c:"(os error 5)" /c:"(os error 32)" /c:"Access is denied" /c:"used by another process" >nul
if not errorlevel 1 exit /b 3
exit /b 1
:synced
rem the downloads are in the venv now; the cache copy isn't needed again (saves about 3 GB)
"%APP%.tools\uv\uv.exe" cache prune >> "%LOG%" 2>&1
rem check that the main libraries load: torch and ctranslate2 need the Visual C++ Runtime
>>"%LOG%" echo checking that the libraries load
pushd "%APP%src"
"%DATA%\venv\Scripts\python.exe" -E -s -c "%CHECK%; print('libraries load')" >> "%LOG%" 2>&1
set "LOADED=%errorlevel%"
popd
if not "%LOADED%"=="0" exit /b 2
>"%DATA%\venv\.steno-compute" echo %COMPUTE%
>"%DATA%\venv\.steno-ok" echo ok
exit /b 0
