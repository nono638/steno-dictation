"""Where the app's files go: a source checkout vs an installed copy (``steno-installed``)."""

import os
import sys
from pathlib import Path

import pytest

from steno_dictation import _paths

CACHE_VARS = ("HF_HOME", "TORCH_HOME", "XDG_CACHE_HOME")


def load(tmp_path, monkeypatch, installed: bool, **env) -> dict:
    """Run ``_paths.py`` as if it lived in ``<tmp>/app/src/steno_dictation/``, under ``env``."""
    pkg = tmp_path / "app" / "src" / "steno_dictation"
    pkg.mkdir(parents=True)
    if installed:
        (tmp_path / "app" / "steno-installed").write_text("", encoding="utf-8")
    for name in ("STENO_DATA_DIR", "STENO_OUTPUT_DIR", *CACHE_VARS, *_paths.ONEDRIVE_VARS):
        monkeypatch.delenv(name, raising=False)  # also undoes what the module sets
    for name, value in env.items():
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, str(value))
    real = Path(_paths.__file__)
    code = compile(real.read_text(encoding="utf-8"), str(real), "exec")
    ns = {"__file__": str(pkg / "_paths.py"), "__name__": "_paths_under_test"}
    exec(code, ns)
    return ns


@pytest.mark.skipif(sys.platform != "win32", reason="the installer is Windows-only")
def test_installed_copy_writes_to_the_users_folders(tmp_path, monkeypatch):
    import ctypes

    local, home = tmp_path / "LocalAppData", tmp_path / "home"
    monkeypatch.delattr(ctypes, "windll")  # Documents: the home folder's, not this computer's
    ns = load(tmp_path, monkeypatch, True, LOCALAPPDATA=local, USERPROFILE=home)
    app = (tmp_path / "app").resolve()
    assert ns["INSTALLED"] and ns["APP_ROOT"] == app
    data = local / "Steno Dictation Generator"
    assert ns["DATA_DIR"] == data
    assert ns["CACHE_DIR"] == data / "cache"
    assert ns["LOG_DIR"] == data / "logs"
    assert ns["ENGINE_ENVS"] == data / "engines"
    assert ns["engine_env"]("qwen3tts") == data / "engines" / "qwen3tts" / ".venv"
    # jobs: the home folder, out of OneDrive
    assert (ns["OUTPUT_DIR"], ns["OUTPUT_DIR_REASON"]) == (home / "Steno Dictation Generator",
                                                           "default")  # fmt: skip
    assert ns["JOBS_FOLDER_FILE"] == data / "jobs-folder.txt"
    for p in ("DATA_DIR", "CACHE_DIR", "OUTPUT_DIR", "LOG_DIR", "ENGINE_ENVS"):
        assert not ns[p].is_relative_to(app), p  # Program Files may be read-only
    assert os.environ["HF_HOME"] == str(data / "cache" / "hf")
    assert os.environ["TORCH_HOME"] == str(data / "cache" / "torch")
    assert os.environ["XDG_CACHE_HOME"] == str(data / "cache")


def test_installed_copy_ignores_another_pythons_settings(tmp_path, monkeypatch):
    """A PYTHONPATH left by another Python program would make runs and engine workers load
    its packages; the installed copy drops it. A checkout keeps it (a developer's choice)."""
    load(tmp_path / "a", monkeypatch, True, PYTHONPATH=r"C:\OtherApp\lib", PYTHONHOME=r"C:\Py")
    assert "PYTHONPATH" not in os.environ and "PYTHONHOME" not in os.environ
    load(tmp_path / "b", monkeypatch, False, PYTHONPATH=r"C:\OtherApp\lib")
    assert os.environ["PYTHONPATH"] == r"C:\OtherApp\lib"


def test_installed_copy_honours_overrides(tmp_path, monkeypatch):
    data, out = tmp_path / "data", tmp_path / "jobs"
    ns = load(tmp_path, monkeypatch, True, STENO_DATA_DIR=data, STENO_OUTPUT_DIR=out)
    assert ns["DATA_DIR"] == data and ns["CACHE_DIR"] == data / "cache"
    assert ns["OUTPUT_DIR"] == out and ns["LOG_DIR"] == data / "logs"
    assert ns["ENGINE_ENVS"] == data / "engines"


def test_cache_variables_already_set_win(tmp_path, monkeypatch):
    mine = tmp_path / "my-hf"
    ns = load(tmp_path, monkeypatch, True, STENO_DATA_DIR=tmp_path / "d", HF_HOME=mine)
    assert os.environ["HF_HOME"] == str(mine)
    assert os.environ["TORCH_HOME"] == str(ns["CACHE_DIR"] / "torch")


@pytest.mark.skipif(sys.platform != "win32", reason="LOCALAPPDATA is Windows-only")
def test_installed_without_localappdata_uses_the_home_folder(tmp_path, monkeypatch):
    ns = load(tmp_path, monkeypatch, True, LOCALAPPDATA=None)
    assert ns["DATA_DIR"] == Path.home() / "AppData" / "Local" / "Steno Dictation Generator"


def test_checkout_keeps_everything_in_the_project(tmp_path, monkeypatch):
    ns = load(tmp_path, monkeypatch, False, LOCALAPPDATA=tmp_path / "LocalAppData")
    app = (tmp_path / "app").resolve()
    assert not ns["INSTALLED"]
    assert ns["DATA_DIR"] == app and ns["CACHE_DIR"] == app / ".cache"
    assert ns["OUTPUT_DIR"] == app / "outputs" and ns["LOG_DIR"] == app / "outputs" / "logs"
    assert ns["ENGINE_ENVS"] == app / "engines"
    assert os.environ["HF_HOME"] == str(app / ".cache" / "hf")


def test_checkout_honours_overrides(tmp_path, monkeypatch):
    data = tmp_path / "data"
    ns = load(tmp_path, monkeypatch, False, STENO_DATA_DIR=data)
    assert ns["CACHE_DIR"] == data / ".cache" and ns["OUTPUT_DIR"] == data / "outputs"
    assert ns["ENGINE_ENVS"] == (tmp_path / "app").resolve() / "engines"  # code, not data
    ns = load(tmp_path / "2", monkeypatch, False, STENO_OUTPUT_DIR=tmp_path / "out")
    assert ns["OUTPUT_DIR"] == tmp_path / "out" and ns["LOG_DIR"] == tmp_path / "out" / "logs"


def test_this_checkout_is_not_installed():
    assert not _paths.INSTALLED
    assert _paths.APP_ROOT == Path(__file__).resolve().parents[1]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows known-folder lookup")
def test_documents_folder_is_found(monkeypatch):
    import ctypes

    docs = _paths._documents()
    assert docs.is_absolute() and docs.is_dir()
    monkeypatch.delattr(ctypes, "windll")  # the lookup fails: fall back to the home folder
    assert _paths._documents() == Path.home() / "Documents"


def test_other_systems_use_home_and_xdg(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert _paths._documents() == Path.home() / "Documents"
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert _paths._user_data() == tmp_path / "Steno Dictation Generator"
    monkeypatch.delenv("XDG_DATA_HOME")
    assert _paths._user_data() == Path.home() / ".local" / "share" / "Steno Dictation Generator"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows known-folder lookup")
def test_documents_folder_is_where_windows_keeps_it():
    """Wherever the user's Documents folder is (OneDrive moves it), asked another way."""
    import ctypes

    buf = ctypes.create_unicode_buffer(260)
    assert ctypes.windll.shell32.SHGetFolderPathW(0, 5, 0, 0, buf) == 0  # CSIDL_PERSONAL
    assert _paths._documents() == Path(buf.value)


def test_child_processes_use_the_console_python(tmp_path, monkeypatch):
    """The installed app runs as pythonw.exe; its children get python.exe, whose console
    window CREATE_NO_WINDOW can hide (_procs)."""
    from steno_dictation import _procs

    gui = tmp_path / "pythonw.exe"
    monkeypatch.setattr(sys, "executable", str(gui))
    assert _procs.console_python() == str(gui)  # no python.exe next to it: as it is
    (tmp_path / "python.exe").write_bytes(b"")
    assert _procs.console_python() == str(tmp_path / "python.exe")
    for console in ("python3.12.exe", "pyw.exe"):  # any other program: as it is
        monkeypatch.setattr(sys, "executable", str(tmp_path / console))
        assert _procs.console_python() == str(tmp_path / console)


def test_child_processes_open_no_window():
    import subprocess

    from steno_dictation import _procs

    hidden = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    assert _procs.no_window() == hidden


# --- the jobs folder (2026-11-11: out of OneDrive) ---------------------------------------------
APP = "Steno Dictation Generator"


@pytest.fixture
def homes(tmp_path, monkeypatch):
    """A home folder, Documents, and LOCALAPPDATA in tmp, and no OneDrive."""
    home, docs, local = tmp_path / "home", tmp_path / "docs", tmp_path / "local"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("XDG_DATA_HOME", str(local))
    monkeypatch.setattr(_paths, "_documents", lambda: docs)
    for name in ("STENO_OUTPUT_DIR", *_paths.ONEDRIVE_VARS):
        monkeypatch.delenv(name, raising=False)
    return home, docs, local, tmp_path / "choice.txt"


def _job(folder: Path, sub: str = "jobs") -> None:
    (folder / sub / "a-job").mkdir(parents=True)


def test_new_installs_keep_jobs_in_the_home_folder(homes):
    home, docs, local, choice = homes
    assert _paths._jobs_folder(True, choice, Path("unused")) == (home / APP, "default")
    assert _paths.default_jobs_folder() == home / APP
    assert _paths.earlier_jobs_folder() == docs / APP


def test_jobs_left_in_documents_by_an_earlier_version_are_used_until_moved(homes):
    home, docs, local, choice = homes
    _job(docs / APP, "practice")  # grades count too
    assert _paths._jobs_folder(True, choice, Path("unused")) == (docs / APP, "earlier")
    _job(home / APP)  # moved (or new jobs made there): the new folder wins
    assert _paths._jobs_folder(True, choice, Path("unused")) == (home / APP, "default")
    assert not _paths.holds_jobs(home / "nothing-here")


def test_empty_jobs_and_practice_folders_hold_no_jobs(tmp_path):
    (tmp_path / "jobs").mkdir()
    (tmp_path / "practice").mkdir()
    assert not _paths.holds_jobs(tmp_path)
    (tmp_path / "practice" / "2026-11-01 0900").mkdir()
    assert _paths.holds_jobs(tmp_path)


def test_a_folder_chosen_in_settings_wins(homes):
    home, docs, local, choice = homes
    _job(docs / APP)  # even over jobs an earlier version left
    mine = home / "D" / "Steno"
    choice.write_text(f"\ufeff{mine}\n", encoding="utf-8")  # a BOM (PowerShell) is fine
    assert _paths._jobs_folder(True, choice, Path("unused")) == (mine, "chosen")
    assert _paths._jobs_folder(False, choice, Path("checkout")) == (mine, "chosen")


def test_the_environment_wins_over_the_chosen_folder(homes, monkeypatch):
    home, docs, local, choice = homes
    choice.write_text(f"{home / 'D' / 'Steno'}\n", encoding="utf-8")
    monkeypatch.setenv("STENO_OUTPUT_DIR", str(home / "env"))
    assert _paths._jobs_folder(True, choice, Path("unused")) == (home / "env", "env")


@pytest.mark.parametrize("junk", [
    "relative\\folder", "C:\\a\nC:\\b", "", "\x00", b"\xff\xfe\x00bad",
])  # fmt: skip
def test_a_chosen_folder_file_that_isnt_one_full_path_is_ignored(tmp_path, junk):
    choice = tmp_path / "choice.txt"
    if isinstance(junk, bytes):
        choice.write_bytes(junk)
    else:
        choice.write_text(junk, encoding="utf-8")
    assert _paths.chosen_jobs_folder(choice) is None
    assert _paths._jobs_folder(False, choice, Path("co")) == (Path("co"), "default")


def test_no_chosen_folder_file_means_the_default(homes):
    home, docs, local, choice = homes
    assert _paths._jobs_folder(False, home / "missing.txt", Path("co")) == (Path("co"), "default")


def test_a_home_folder_inside_onedrive_falls_back_to_local_app_data(homes, monkeypatch):
    home, docs, local, choice = homes
    monkeypatch.setenv("OneDriveCommercial", str(home).upper())  # Windows ignores case
    if sys.platform == "win32":
        assert _paths.in_onedrive(home / APP)
        assert _paths.default_jobs_folder() == local / APP / "jobs"
    monkeypatch.setenv("OneDriveCommercial", str(home))
    assert _paths.in_onedrive(home / APP / "jobs" / "x")
    assert not _paths.in_onedrive(local / APP)
    monkeypatch.setenv("OneDriveCommercial", "  ")  # set but empty: no OneDrive
    assert not _paths.in_onedrive(home)


def test_an_installed_copy_reads_the_chosen_folder_at_start(tmp_path, monkeypatch):
    data, mine = tmp_path / "data", tmp_path / "My jobs"
    data.mkdir()
    (data / "jobs-folder.txt").write_text(f"{mine}\n", encoding="utf-8")
    ns = load(tmp_path, monkeypatch, True, STENO_DATA_DIR=data)
    assert (ns["OUTPUT_DIR"], ns["OUTPUT_DIR_REASON"]) == (mine, "chosen")
    assert ns["LOG_DIR"] == data / "logs"  # logs stay with the data
