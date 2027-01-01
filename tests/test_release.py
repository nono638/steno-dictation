"""What a release relies on (2026-11-07): the licences of what it installs, the names shared between
the installer and the app, and how an installed copy behaves. The installer itself can't run in a
test, so these read its files, and run a real copy of the program in installed mode."""

import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from packaging.markers import Marker

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "installer"
# Copyleft or non-commercial: never in a release (CLAUDE.md, licensing watch-list).
FORBIDDEN = {"espeakng-loader", "phonemizer", "pymupdf", "pyrubberband", "rubberband", "cmudict",
             "av", "kokoro"}  # fmt: skip
WINDOWS = {"sys_platform": "win32", "platform_system": "Windows", "os_name": "nt",
           "python_version": "3.12", "python_full_version": "3.12.0",
           "platform_machine": "AMD64", "implementation_name": "cpython",
           "platform_python_implementation": "CPython", "extra": ""}  # fmt: skip


def _installed_from(start: str) -> set[str]:
    """Everything installing ``start`` brings in on Windows, from the lock file: its dependencies
    and theirs, with the extras asked for. A dependency group isn't a dependency, so
    `uv sync --frozen --no-default-groups` from the project is the release's whole set."""
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    by_name = {}
    for p in lock["package"]:
        by_name.setdefault(p["name"], []).append(p)
    seen: set[tuple[str, str]] = set()
    todo = [(start, "")]
    while todo:
        name, extra = todo.pop()
        if (name, extra) in seen:
            continue
        seen.add((name, extra))
        for pkg in by_name.get(name, []):
            deps = (pkg.get("optional-dependencies", {}).get(extra, []) if extra
                    else pkg.get("dependencies", []))  # fmt: skip
            for dep in deps:
                if "marker" in dep and not Marker(dep["marker"]).evaluate(WINDOWS):
                    continue  # PyAV's override is one of these: "sys_platform == 'never'"
                todo.append((dep["name"], ""))
                todo += [(dep["name"], e) for e in dep.get("extra", [])]
    return {name for name, _ in seen}


def _local_gpu_group() -> set[str]:
    """The local-gpu group (Setup adds it unless the person chose RunPod only)."""
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    app = next(p for p in lock["package"] if p["name"] == "steno-dictation")
    out: set[str] = set()
    for dep in app["dev-dependencies"]["local-gpu"]:
        out |= _installed_from(dep["name"])
    return out


def test_a_release_installs_nothing_on_the_forbidden_list():
    core = _installed_from("steno-dictation")
    assert "torch" not in core  # RunPod only: no graphics card libraries
    packages = core | _local_gpu_group()
    assert {"torch", "pyside6-essentials", "faster-whisper"} <= packages  # the walk really walked
    assert not packages & FORBIDDEN, packages & FORBIDDEN


def test_the_walk_would_catch_a_forbidden_package():
    """Kokoro, for checkouts only, is what brings GPL espeak-ng in, through an extra."""
    assert "espeakng-loader" in _installed_from("kokoro")


def test_setup_installs_the_locked_release_set_only():
    cmd = (INSTALLER / "setup-env.cmd").read_text(encoding="utf-8")
    sync = next(line for line in cmd.splitlines() if 'uv.exe" sync ' in line)
    assert "--frozen" in sync and "--no-default-groups" in sync
    assert ".steno-ok" in cmd and "install-exit.txt" in cmd
    # a retry adds to the log, so the first failure's details survive it
    assert not re.search(r'[^>]> "%LOG%"', cmd), "something starts install.log over"


def test_setup_env_never_echoes_a_value_straight_into_a_redirection():
    """2026-11-11: `echo %RC%> file` with a one-digit RC is `echo  0> file` (a handle
    redirection), so the exit code was never written and Setup always said "check the internet
    connection". An echo's redirection goes first: `>file echo %RC%`."""
    cmd = (INSTALLER / "setup-env.cmd").read_text(encoding="utf-8")
    code = [line for line in cmd.splitlines() if not line.lstrip().lower().startswith("rem")]
    echoes = [line for line in code if re.search(r"\becho\b", line, re.I)]
    assert echoes
    for line in echoes:
        assert not re.search(r"(\d|%\w+%|!\w+!)\s*>", line), line


def _launcher_copy(to: Path) -> None:
    """A venv's python.exe (CPython's venv launcher) runs ``home`` from the pyvenv.cfg next to
    it or one folder up, whatever its own name: so it can stand in for uv.exe too."""
    to.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(Path(sys.prefix) / "Scripts" / "python.exe", to)


def _home() -> str:
    cfg = (Path(sys.prefix) / "pyvenv.cfg").read_text(encoding="utf-8")
    return next(v.strip() for k, _, v in (line.partition("=") for line in cfg.splitlines())
                if k.strip() == "home")  # fmt: skip


FAKE_SYNC = """import os, sys
lock = os.path.join(os.environ["LOCALAPPDATA"], "Steno Dictation Generator", "logs",
                    "install-running.lock")
try:
    os.remove(lock)
    print("lock free")
except OSError:
    print("lock held")
print("UV_NO_CONFIG=" + os.environ.get("UV_NO_CONFIG", ""), "UV_OFFLINE" in os.environ)
what = os.environ["FAKE_SYNC"]
print("TRY certs=" + os.environ["UV_SYSTEM_CERTS"], os.environ["UV_HTTP_TIMEOUT"],
      os.environ["UV_HTTP_RETRIES"], os.environ["UV_CONCURRENT_DOWNLOADS"])
once = os.path.join(os.getcwd(), "failed-once")  # these fail the first time only
if what in ("dropped", "certificate") and not os.path.exists(once):
    open(once, "w").close()
    if what == "certificate":
        print("error: invalid peer certificate: UnknownIssuer")
    sys.exit(2)
if what in ("dropped", "certificate"):
    what = "ok"
if what == "stopped":  # Setup's Stop: it leaves this file, then ends uv
    open(os.path.join(os.path.dirname(lock), "install-stop.txt"), "w").close()
if what == "locked":
    print("error: failed to remove file `torch\\\\lib\\\\c10.dll`: Access is denied. (os error 5)")
sys.exit(0 if what == "ok" else 2)
"""


@pytest.fixture
def setup_env(tmp_path):
    """A copy of setup-env.cmd in a program folder laid out as Setup leaves it, with stand-ins for
    uv (a script per subcommand: ``sync``, ``cache``) and for the environment's Python (stub
    libraries in ``src``). Returns run(sync=..., load=...) -> (exit code, data folder)."""
    if sys.platform != "win32":
        pytest.skip("setup-env.cmd is Windows-only")
    app, local, work = tmp_path / "Program", tmp_path / "Local", tmp_path / "work"
    data = local / "Steno Dictation Generator"
    app.mkdir()
    shutil.copy(INSTALLER / "setup-env.cmd", app)
    _launcher_copy(app / ".tools" / "uv" / "uv.exe")
    _launcher_copy(data / "venv" / "Scripts" / "python.exe")
    for cfg in (app / ".tools" / "pyvenv.cfg", data / "venv" / "pyvenv.cfg"):
        cfg.write_text(f"home = {_home()}\n", encoding="utf-8")
    stubs = {"torch.py": "import os\nif os.environ['FAKE_LOAD'] != 'ok':\n"
                         "    raise ImportError('DLL load failed: c10.dll')\n",
             "ctranslate2.py": "", "PySide6/__init__.py": "", "PySide6/QtWidgets.py": "",
             # a run's own process: fails without the C++ runtime unless the app is imported first
             "spacy.py": "import os, sys\nif os.environ['FAKE_LOAD'] == 'no-spacy' or "
                         "'steno_dictation' not in sys.modules:\n"
                         "    raise ImportError('DLL load failed while importing cython')\n",
             "soxr.py": "", "python_stretch.py": "", "soundfile.py": "",
             "steno_dictation/__init__.py": "", "steno_dictation/gui/__init__.py": "",
             "steno_dictation/gui/app.py": "", "steno_dictation/audio/__init__.py": "",
             "steno_dictation/audio/vad.py": "def _model():\n    print('speech check loads')\n",
             }  # fmt: skip
    for name, text in stubs.items():
        (app / "src" / name).parent.mkdir(parents=True, exist_ok=True)
        (app / "src" / name).write_text(text, encoding="utf-8")
    work.mkdir()
    (work / "sync").write_text(FAKE_SYNC, encoding="utf-8")
    (work / "cache").write_text("print('pruned')\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "UV_", "VIRTUAL"))}
    env.update(LOCALAPPDATA=str(local), UV_OFFLINE="1")  # a person's own setting: cleared

    def run(sync="ok", load="ok", *args):
        (work / "failed-once").unlink(missing_ok=True)
        out = subprocess.run(["cmd.exe", "/d", "/c", str(app / "setup-env.cmd"), *args], cwd=work,
                             env={**env, "FAKE_SYNC": sync, "FAKE_LOAD": load},
                             capture_output=True, text=True, timeout=120)  # fmt: skip
        return out.returncode, data

    return run


def _exit_file(data: Path) -> str:
    return (data / "logs" / "install-exit.txt").read_text(encoding="ascii").strip()


def test_setup_env_writes_its_exit_code_for_setup_to_read(setup_env):
    """The real script, end to end: the exit code Setup reads, the marker only on success, a
    log that's added to, and uv run without the person's own settings."""
    code, data = setup_env(sync="ok")
    assert code == 0 and _exit_file(data) == "0"
    assert (data / "venv" / ".steno-ok").read_text(encoding="ascii").strip() == "ok"
    log = (data / "logs" / "install.log").read_text(encoding="utf-8", errors="replace")
    assert "finished, exit code 0" in log and "libraries load" in log and "pruned" in log
    assert "UV_NO_CONFIG=1 False" in log  # uv.toml files ignored, UV_OFFLINE cleared
    assert "lock held" in log  # Setup can tell it's still running
    (data / "logs" / "install-running.lock").unlink()  # and that it has ended

    code, data = setup_env(sync="fail")
    assert code == 1 and _exit_file(data) == "1"
    assert not (data / "venv" / ".steno-ok").exists()  # a failed repair isn't "ready"
    log = (data / "logs" / "install.log").read_text(encoding="utf-8", errors="replace")
    assert "finished, exit code 0" in log and "finished, exit code 1" in log  # added to


def test_setup_env_tells_a_missing_runtime_and_files_in_use_apart(setup_env):
    code, data = setup_env(sync="ok", load="fail")
    assert code == 2 and _exit_file(data) == "2"  # Setup: install the Visual C++ Runtime
    assert not (data / "venv" / ".steno-ok").exists()
    code, data = setup_env(sync="locked")
    assert code == 3 and _exit_file(data) == "3"  # Setup: close the app
    # the earlier try's "Access is denied" is in install.log too; only this try's output counts
    code, data = setup_env(sync="fail")
    assert code == 1 and _exit_file(data) == "1"


def _log(data: Path) -> str:
    return (data / "logs" / "install.log").read_text(encoding="utf-8", errors="replace")


def test_setup_env_tries_a_dropped_download_once_more(setup_env):
    code, data = setup_env("dropped")
    log = _log(data)
    assert code == 0 and _exit_file(data) == "0" and log.count("TRY certs=1 120 8 4") == 2
    assert not (data / "venv" / ".steno-own-certs").exists()
    code, _ = setup_env("fail")
    assert code == 1 and _log(data).count("TRY") == 4  # twice, no more


def test_a_certificate_windows_doesnt_accept_makes_the_second_try_use_uvs_own(setup_env):
    """And Set up's later downloads start with those (service/installer.py)."""
    from steno_dictation.service import installer

    code, data = setup_env("certificate")
    log = _log(data)
    assert code == 0 and log.index("TRY certs=1") < log.index("TRY certs=0")
    assert (data / "venv" / installer.OWN_CERTS).exists()
    code, data = setup_env("ok")  # Windows' certificates work again
    assert code == 0 and not (data / "venv" / installer.OWN_CERTS).exists()


def test_stop_never_starts_the_download_again(setup_env):
    """Setup ends uv once: a second try would go on downloading behind "Stopping..."."""
    code, data = setup_env("stopped")
    assert code == 1 and _exit_file(data) == "1" and _log(data).count("TRY") == 1
    iss = _installer_file("steno-dictation.iss")
    assert "logs\\install-stop.txt" in _installer_file("setup-env.cmd")
    kill = _routine(iss, "KillDownload")
    assert kill.index("install-stop.txt") < kill.index("taskkill")
    download = _routine(iss, "DownloadComponents")  # one left from last time must not count
    assert download.index("DeleteFile(StopFile)") < download.index("setup-env.cmd'")


@pytest.mark.parametrize("args", [(), ("core",)])
def test_setup_env_checks_what_a_runs_own_process_needs(setup_env, args):
    """2026-12-24: PySide6 brings its own C++ runtime, so importing the window's modules worked
    on a new Windows where every run then failed on spaCy."""
    code, data = setup_env("ok", "ok", *args)
    assert code == 0 and ("speech check loads" in _log(data)) == (not args)
    compute = (data / "venv" / ".steno-compute").read_text(encoding="ascii").strip()
    assert compute == ("runpod" if args else "local")
    code, data = setup_env("ok", "no-spacy", *args)
    assert code == 2 and not (data / "venv" / ".steno-ok").exists()


def test_what_setup_env_imports_is_in_the_smallest_install():
    from steno_dictation.audio import vad

    assert callable(vad._model)  # named in setup-env.cmd
    cmd = _installer_file("setup-env.cmd")
    core = _installed_from("steno-dictation")
    for module, package in (("spacy", "spacy"), ("soxr", "soxr"), ("soundfile", "soundfile"),
                            ("python_stretch", "python-stretch")):  # fmt: skip
        assert cmd.count(module) >= 2 and package in core, module


def _installer_file(name: str) -> str:
    return (INSTALLER / name).read_text(encoding="utf-8")


def _source(name: str) -> str:
    return (ROOT / "src" / "steno_dictation" / name).read_text(encoding="utf-8")


def test_setup_waits_for_the_running_app_to_close():
    from steno_dictation.gui.app import RUNNING_MUTEX

    iss = _installer_file("steno-dictation.iss")
    from steno_dictation.cli import RUNNING_MUTEX as COMMAND_MUTEX

    both = f"{RUNNING_MUTEX},{COMMAND_MUTEX}"
    assert RUNNING_MUTEX != COMMAND_MUTEX  # the app would wait for a window that isn't coming
    assert f"AppMutex={both}\n" in iss
    # checked again before the download: the app can be opened after Setup started
    assert f"CheckForMutexes('{both}')" in iss


def test_the_shortcuts_have_the_apps_taskbar_identity():
    from steno_dictation.gui.app import APP_ID

    iss = _installer_file("steno-dictation.iss")
    assert f'#define AppId "{APP_ID}"' in iss
    shortcuts = re.findall(r"^Name: .*-m steno_dictation\.launch.*$", iss, re.MULTILINE)
    assert shortcuts and all('AppUserModelID: "{#AppId}"' in s for s in shortcuts)


def test_the_installer_leaves_the_marker_the_app_looks_for():
    assert '"steno-installed"' in _installer_file("build.ps1")
    assert '(APP_ROOT / "steno-installed")' in _source("_paths.py")


def test_setup_env_installs_into_the_apps_data_folder():
    from steno_dictation import _paths

    assert f"%LOCALAPPDATA%\\{_paths.APP_NAME}" in _installer_file("setup-env.cmd")


def test_setup_and_the_launcher_agree_on_the_environments_ready_marker():
    """Written by setup-env.cmd, removed by Setup, read by the launcher."""
    from steno_dictation import launch

    marker = f"venv\\{launch.READY_MARKER}"
    assert marker in _installer_file("setup-env.cmd")
    assert marker in _installer_file("steno-dictation.iss")


def test_setup_knows_setup_env_has_ended_by_the_same_file():
    """Even when setup-env.cmd ended without writing its exit code."""
    lock = "logs\\install-running.lock"
    assert lock in _installer_file("setup-env.cmd")
    assert lock in _installer_file("steno-dictation.iss")


def _routine(iss: str, name: str) -> str:
    """One procedure or function of the installer's script."""
    code = iss[re.search(rf"^(?:procedure|function) {name}\b", iss, re.M).start() :]
    return code[: code.index("\nend;")]


def test_also_delete_settings_includes_the_saved_api_keys():
    """Both places: the plain-text file, and Windows Credential Manager (2026-12-23: the keys
    there stayed). The second needs the app's Python, so it's done before the files go."""
    from steno_dictation import credentials

    iss = _installer_file("steno-dictation.iss")
    keys = f"{{userappdata}}\\{credentials.APP_DIR_NAME}\\{credentials.KEYS_FILENAME}"
    step = _routine(iss, "CurUninstallStepChanged")
    assert keys in step
    before, after = step.split("usPostUninstall")
    assert "usUninstall then" in before and "DeleteKeys(Data, Keys)" in before
    assert "DeleteDataKeepingJobs(Data)" in after
    delete = _routine(iss, "DeleteKeys")
    module = re.search(r"-m ([\w.]+)", delete)[1]
    assert (ROOT / "src" / Path(*module.split("."))).with_suffix(".py").is_file()
    assert credentials.VAULT_SERVICE == re.search(r'#define AppName "(.+)"', iss)[1]  # by hand
    assert "DeleteFile(Keys)" in delete


def test_an_upgrade_keeps_how_the_app_was_set_up():
    """2026-12-23: Setup went by the graphics card alone, so upgrading a computer without one
    removed the libraries that make recordings on it (uv sync is exact)."""
    from steno_dictation.service import compute, recommend

    iss = _installer_file("steno-dictation.iss")
    earlier = _routine(iss, "ReadEarlierChoices")
    assert compute.CHOICES_FILE in earlier and compute.CHOICES_FILE in _routine(iss, "SaveChoices")
    pages = _routine(iss, "CreateChoicePages")
    order = [pages.index(f"EarlierCompute = '{c}'") for c in compute.COMPUTES]
    assert pages.index("ReadEarlierChoices") < min(order)
    assert max(order) < pages.index("else if LocalOk then")  # the card: only on a first install
    first = _routine(iss, "FirstWriter")
    offered = set(re.findall(r"AddWriter\('([^']+)'", pages))
    assert offered == set(re.findall(r"EarlierWriter = '([^']+)'", first))
    assert offered == {n for n, _, _ in recommend.GEMMA_TIERS} - {"gemma4:31b"}


def test_setup_doesnt_mistake_its_own_search_for_the_downloads():
    """The PowerShell that looks for firstrun.py by command line has that name in its own, so it
    always found itself, and Setup waited forever for a download that had crashed."""
    iss = _installer_file("steno-dictation.iss")
    for name in ("KillExtras", "ExtrasRunning"):
        code = _routine(iss, name)
        assert "firstrun" in code and "$_.ProcessId -ne $PID" in code, name


def test_setup_runs_windows_own_powershell_by_its_full_path():
    """PATH can lack it, and then a good download was called "not signed by Microsoft"."""
    iss = _installer_file("steno-dictation.iss")
    assert re.findall(r".*powershell\.exe.*", iss) == [
        r"  Result := ExpandConstant('{sysnative}\WindowsPowerShell\v1.0\powershell.exe');"
    ]
    assert not re.search(r"(?<!System32\\)taskkill\.exe", iss)
    problem = _routine(iss, "SignatureProblem")
    assert "couldn''t check who signed" in problem and "isn''t signed by" in problem
    for name, run in (("InstallVCRuntime", "ShellExec('runas'"), ("InstallOllama", "Exec(F")):
        code = _routine(iss, name)
        check = code.index("Problem := SignatureProblem(")
        assert check < code.index("if Problem = ''", check) < code.index(run)  # never unverified


def test_setup_and_the_app_agree_on_the_runtimes_address():
    from steno_dictation import _vcruntime

    assert f"VCUrl = '{_vcruntime.VC_URL}'" in _installer_file("steno-dictation.iss")


def test_setups_disk_check_counts_what_the_app_says_each_part_takes():
    from steno_dictation.service import installer, recommend

    iss = _installer_file("steno-dictation.iss")
    disk = {k: int(v) for k, v in re.findall(r"^  (\w+)DiskGB = (\d+);", iss, re.M)}
    for name, engine in (("Voices", "qwen3tts"), ("Pictures", "imagegen")):
        size = installer.ENGINE_SIZES_GB[engine] + installer.MODEL_SIZES_GB[engine]
        assert size <= disk[name] < size + 1, name
    writers = dict(re.findall(r"Tag = '([^']+)' then\n    Result := (\d+)",
                              _routine(iss, "WriterDiskGB")))  # fmt: skip
    sizes = {n: s for n, s, _ in recommend.GEMMA_TIERS if n != "gemma4:31b"}
    assert set(writers) == set(sizes)
    assert all(sizes[n] <= int(gb) < sizes[n] + 1 for n, gb in writers.items())
    next_click = _routine(iss, "NextButtonClick")
    assert "not WizardSilent" in next_click and "not EnoughSpace" in next_click


def test_setups_first_page_says_rented_gpus_make_recordings():
    text = _installer_file("before-install.txt")
    assert "later version" not in text and "40 GB" in text and "80 GB" in text


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell")
@pytest.mark.parametrize("uv, raised", [(None, False), (1, False), (0, True)])
def test_a_failed_version_bump_changes_nothing(tmp_path, uv, raised):
    """Without uv (a worktree), or when it fails, a second try mustn't raise the number twice."""
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for name in ("bump-version.ps1", "project-env.ps1"):
        shutil.copy(ROOT / "scripts" / name, scripts)
    (scripts / "uv.ps1").write_text(f"exit {uv or 0}\n", encoding="utf-8")
    if uv is not None:
        (tmp_path / ".tools" / "uv").mkdir(parents=True)
        (tmp_path / ".tools" / "uv" / "uv.exe").touch()
    files = {"pyproject.toml": b'version = "0.13.0"\n', "uv.lock": b"lock\n",
             "CHANGELOG.md": b"# Changelog\n\n## Unreleased\n\n- A fix.\n"}  # fmt: skip
    for name, data in files.items():
        (tmp_path / name).write_bytes(data)
    r = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
         str(scripts / "bump-version.ps1")], capture_output=True,
        text=True, timeout=60)  # fmt: skip
    now = {name: (tmp_path / name).read_bytes() for name in files}
    assert (r.returncode == 0) == raised, r.stdout + r.stderr
    if raised:
        assert b'"0.14.0"' in now["pyproject.toml"] and b"## 0.14.0 (" in now["CHANGELOG.md"]
    else:
        assert now == files


def test_the_program_folder_can_never_be_one_with_jobs_in_it():
    """Uninstalling deletes {app}. There's no folder page, so it can't be Documents, nor any
    folder the jobs may be in (2026-11-11, _paths): the home folder's, Documents' (earlier
    versions), and the one chosen in Settings, whose file the installer reads."""
    from steno_dictation import _paths

    iss = _installer_file("steno-dictation.iss")
    assert "DisableDirPage=yes" in iss and "FolderProblem()" in iss
    assert _paths.FOLDER_FILE_NAME == "jobs-folder.txt"  # earlier installs' files keep working
    assert f'#define JobsFolderFile "{_paths.FOLDER_FILE_NAME}"' in iss
    problem = iss[iss.index("function FolderProblem") :]
    problem = problem[: problem.index("\nend;")]
    for where in ("{localappdata}\\{#AppName}", "{%USERPROFILE}\\{#AppName}",
                  "{userdocs}\\{#AppName}", "ChosenJobsFolder()"):  # fmt: skip
        assert where in problem, where
    paths = _source("_paths.py")
    assert '_user_data() / "jobs"' in paths and "Path.home() / APP_NAME" in paths


def test_also_delete_settings_keeps_the_jobs():
    """It keeps the OneDrive fallback (data\\jobs) and the chosen folder's file, and names where
    the jobs are instead of "Documents"."""
    iss = _installer_file("steno-dictation.iss")
    keep = iss[iss.index("procedure DeleteDataKeepingJobs") :]
    assert "CompareText(Copy(Name, 1, 4), 'jobs')" in keep  # and a cut-short move's leftovers
    assert re.search(r'#define JobsFolderFile "jobs', iss)
    uninstall = iss[iss.index("procedure CurUninstallStepChanged") :]
    assert "DeleteDataKeepingJobs(Data)" in uninstall and "DelTree(Data" not in uninstall
    assert "JobsFolder()" in uninstall and "Documents" not in uninstall


def test_a_silent_install_reports_a_failure():
    assert "function GetCustomSetupExitCode" in _installer_file("steno-dictation.iss")


def test_every_shortcut_starts_the_launcher():
    """Both shortcuts, and Setup's "Open" at the end: the launcher can report a failure to
    start; the app itself can't."""
    starts = re.findall(r'Parameters: "-E -m ([\w.]+)"', _installer_file("steno-dictation.iss"))
    assert len(starts) == 3 and set(starts) == {"steno_dictation.launch"}
    assert (ROOT / "src" / Path(*starts[0].split("."))).with_suffix(".py").is_file()


def _files(folder: Path) -> set[str]:
    return {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}


def test_an_installed_copy_writes_only_to_the_users_folders(tmp_path):
    """A real copy of the program with the marker, as the installer lays it out: a command and a
    run each write to the user's folders and leave the (maybe read-only) program folder alone,
    and it finds the voice library and engine code there."""
    import shutil

    app = tmp_path / "Program"
    ignore = shutil.ignore_patterns("__pycache__", ".venv", "*.pyc")
    shutil.copytree(ROOT / "src", app / "src", ignore=ignore)
    shutil.copytree(ROOT / "engines", app / "engines", ignore=ignore)
    (app / "steno-installed").write_text("installed\n", encoding="utf-8")
    before = _files(app)
    local, docs = tmp_path / "AppData", tmp_path / "Docs"
    script = tmp_path / "s.txt"
    script.write_text("Q. Where were you?\nA. At home.\n", encoding="utf-8")
    job = tmp_path / "job.yaml"
    job.write_text(f"name: t\nvariants: [{{script: '{script.as_posix()}', wpm: 180}}]\n",
                   encoding="utf-8")  # fmt: skip
    # the installed copy removes PYTHONPATH itself, so the working folder is how it's found
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("STENO_", "HF_", "TORCH_", "XDG_", "COV_",
                                "COVERAGE"))}  # fmt: skip
    env.update(LOCALAPPDATA=str(local), STENO_OUTPUT_DIR=str(docs), PYTHONDONTWRITEBYTECODE="1",
               PYTHONIOENCODING="utf-8")  # fmt: skip
    env.pop("PYTHONPATH", None)
    probe = ("import steno_dictation, steno_dictation._paths as p, steno_dictation.voicelib as v; "
             "from steno_dictation.tts.worker import ENGINES_DIR; "
             "print(p.INSTALLED, steno_dictation.__file__, len(v.library()), "
             "ENGINES_DIR)")  # fmt: skip
    out = subprocess.run([sys.executable, "-c", probe], cwd=app / "src", env=env, text=True,
                         capture_output=True, timeout=120)  # fmt: skip
    assert out.returncode == 0, out.stderr
    installed, where, voices, engines = out.stdout.split()[-4:]
    assert installed == "True" and Path(where).is_relative_to(app)
    assert int(voices) > 0 and Path(engines) == app / "engines"

    (venv := tmp_path / "venv").mkdir()
    cmd = [sys.executable, "-c",
           f"import sys; sys.prefix = {str(venv)!r}; from steno_dictation.cli import entry; "
           "sys.exit(entry(['count', '--text', 'The witness testified.']))"]  # fmt: skip
    out = subprocess.run(cmd, cwd=app / "src", env=env, text=True, capture_output=True, timeout=120)
    assert out.returncode == 1 and "Setup hasn't finished" in out.stderr  # as the window says
    (venv / ".steno-ok").write_text("ok\n", encoding="utf-8")
    out = subprocess.run(cmd, cwd=app / "src", env=env, text=True, capture_output=True, timeout=120)
    assert out.returncode == 0, out.stderr
    data = local / "Steno Dictation Generator"
    assert (data / "logs" / "cli.log").is_file()

    run = [sys.executable, "-u", "-m", "steno_dictation.service.runner", str(job),
           str(docs / "jobs" / "t"), "--scripts-only"]  # fmt: skip
    out = subprocess.run(run, cwd=app / "src", env=env, input="go\n", text=True, encoding="utf-8",
                         capture_output=True, timeout=180)  # fmt: skip
    assert out.returncode == 0, out.stderr
    assert (docs / "jobs" / "t" / "job.yaml").is_file()
    assert _files(app) == before, _files(app) - before


@pytest.fixture
def launcher(tmp_path, monkeypatch):
    """The launcher in an environment ``venv`` (no marker yet), with the app and the message box
    faked. Returns (venv, messages shown, the app's starts)."""
    import types

    from steno_dictation import launch

    shown, started = [], []
    app = types.SimpleNamespace(main=lambda argv: started.append(argv) or 0)
    monkeypatch.setitem(sys.modules, "steno_dictation.gui.app", app)
    monkeypatch.setattr(launch, "_show", shown.append)
    monkeypatch.setattr(launch, "LOG_DIR", tmp_path / "logs")
    venv = tmp_path / "venv"
    venv.mkdir()
    monkeypatch.setattr(sys, "prefix", str(venv))
    monkeypatch.setattr(sys, "base_prefix", str(tmp_path / "python"))
    return venv, shown, started


def test_a_checkout_never_looks_for_the_setup_marker(launcher, monkeypatch):
    from steno_dictation import launch

    _, shown, started = launcher
    monkeypatch.setattr(launch, "INSTALLED", False)
    assert launch.main([]) == 0 and started and not shown


def test_an_installed_copy_wont_start_on_an_environment_setup_didnt_finish(
    launcher, monkeypatch, tmp_path
):
    r"""2026-11-11: a Stop or failure during an upgrade deletes venv\.steno-ok, but the app
    started anyway on the half-synced environment (or, during Setup, locked the files it was
    replacing). The launcher says to run Setup again instead, and starts nothing."""
    from steno_dictation import launch

    _, shown, started = launcher
    monkeypatch.setattr(launch, "INSTALLED", True)
    assert launch.main([]) == 1 and not started
    assert "run Setup again" in shown[0] and "jobs and recordings are kept" in shown[0]
    assert ".steno-ok" in (tmp_path / "logs" / "startup-crash.log").read_text(encoding="utf-8")


def test_an_installed_copy_starts_once_setup_has_finished(launcher, monkeypatch):
    from steno_dictation import launch

    venv, shown, started = launcher
    monkeypatch.setattr(launch, "INSTALLED", True)
    (venv / ".steno-ok").write_text("ok\n", encoding="ascii")
    assert launch.main([]) == 0 and started and not shown


def test_outside_an_environment_there_is_no_marker_to_check(launcher, monkeypatch):
    from steno_dictation import launch

    venv, _, _ = launcher
    monkeypatch.setattr(launch, "INSTALLED", True)
    monkeypatch.setattr(sys, "base_prefix", str(venv))
    assert not launch.setup_unfinished()


@pytest.mark.skipif(sys.platform != "win32", reason="Setup is a Windows program")
def test_setup_can_tell_a_steno_command_is_running():
    import ctypes

    from steno_dictation import cli

    cli._tell_setup()
    found = ctypes.windll.kernel32.OpenMutexW(0x00100000, False, cli.RUNNING_MUTEX)
    assert found
    ctypes.windll.kernel32.CloseHandle(found)
