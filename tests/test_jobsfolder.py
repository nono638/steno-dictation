"""Moving the jobs folder out of OneDrive (Settings, 2026-11-11): copy, check, remember, and
only then delete the old folder; never during a run; never half done."""

import shutil
import sys
from collections import namedtuple
from pathlib import Path

import pytest

from steno_dictation import _paths, jobsfolder
from steno_dictation.errors import UserError
from steno_dictation.service.locks import FileLock, LockBusy


@pytest.fixture
def where(tmp_path, monkeypatch):
    """Old jobs (two jobs and a grade) in ``old``; the choice file and run lock in tmp."""
    monkeypatch.setattr(_paths, "JOBS_FOLDER_FILE", tmp_path / "data" / "jobs-folder.txt")
    monkeypatch.setattr(jobsfolder, "RUN_LOCK", tmp_path / "run.lock")
    old = tmp_path / "OneDrive - Contoso" / "Documents" / "Steno Dictation Generator"
    for rel, data in {"jobs/fire/job.yaml": b"name: fire\n",
                      "jobs/fire/media/225wpm Q&A 2-voice Fire.mp3": b"\x01" * 5000,
                      "jobs/theft/recordings/qa-1/qa-1.wav": b"\x02" * 9000,
                      "practice/2026-11-01 0900/grade.json": b"{}"}.items():  # fmt: skip
        (old / rel).parent.mkdir(parents=True, exist_ok=True)
        (old / rel).write_bytes(data)
    (old / "jobs" / "empty-job" / "scripts").mkdir(parents=True)
    return old, tmp_path / "home" / "Steno Dictation Generator"


def _tree(folder: Path) -> dict:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*")
            if p.is_file()}  # fmt: skip


def test_moving_copies_everything_checks_it_then_deletes_the_old_folder(where):
    old, new = where
    before = _tree(old)
    seen = []
    moved = jobsfolder.move_jobs(old, new, progress=lambda d, t: seen.append((d, t)))
    assert _tree(new) == before
    assert (new / "jobs" / "empty-job" / "scripts").is_dir()  # empty folders too
    assert not old.exists()
    assert moved == jobsfolder.Moved(new, 4, 14_000 + len(b"name: fire\n") + 2, [])
    assert seen[0] == (0, moved.size) and seen[-1] == (moved.size, moved.size)
    assert _paths.chosen_jobs_folder(_paths.JOBS_FOLDER_FILE) == new  # from the next start
    assert jobsfolder.pending_folder(old) == new and jobsfolder.pending_folder(new) is None


def test_a_cancelled_move_keeps_the_old_folder_and_drops_the_copy(where):
    old, new = where
    before = _tree(old)
    with pytest.raises(jobsfolder.MoveCancelled):
        jobsfolder.move_jobs(old, new, cancelled=lambda: True)
    assert _tree(old) == before and not new.exists()
    assert not _paths.JOBS_FOLDER_FILE.exists()


def test_a_copy_that_fails_partway_leaves_an_empty_chosen_folder_as_it_was(where, monkeypatch):
    old, new = where
    before = _tree(old)
    real, calls = shutil.copy2, []

    def flaky(src, dst):
        calls.append(src)
        if len(calls) == 3:
            raise OSError(28, "No space left on device")
        return real(src, dst)

    new.mkdir(parents=True)  # an empty folder that was already there stays
    monkeypatch.setattr(shutil, "copy2", flaky)
    with pytest.raises(OSError):
        jobsfolder.move_jobs(old, new)
    assert _tree(old) == before and new.is_dir() and not any(new.iterdir())
    assert not _paths.JOBS_FOLDER_FILE.exists()


def test_files_that_dont_copy_whole_stop_the_move(where, monkeypatch):
    old, new = where
    (old / "a note.txt").write_text("loose in the folder", encoding="utf-8")
    before = _tree(old)
    new.mkdir(parents=True)
    monkeypatch.setattr(shutil, "copy2", lambda s, d: Path(d).write_bytes(b"short"))  # cut off
    with pytest.raises(UserError, match="didn't copy correctly"):
        jobsfolder.move_jobs(old, new)
    assert _tree(old) == before and new.is_dir() and not any(new.iterdir())
    assert not _paths.JOBS_FOLDER_FILE.exists()


def test_no_move_during_a_run(where):
    old, new = where
    run = FileLock(jobsfolder.RUN_LOCK)
    run.acquire("a run")
    try:
        with pytest.raises(UserError, match="Recordings are being made"):
            jobsfolder.move_jobs(old, new)
    finally:
        run.release()
    assert old.is_dir() and not new.exists()


def test_a_move_holds_the_run_lock_so_no_run_starts_meanwhile(where):
    old, new = where
    held = []

    def progress(done, total):
        probe = FileLock(jobsfolder.RUN_LOCK)
        try:
            probe.acquire("a run", wait_s=0)
            held.append(False)
            probe.release()
        except LockBusy:
            held.append(True)

    jobsfolder.move_jobs(old, new, progress=progress)
    assert held and all(held)


def test_not_enough_space_says_so_before_copying(where, monkeypatch):
    old, new = where
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: usage(10**12, 10**12, 1000))
    with pytest.raises(UserError, match="enough free space"):
        jobsfolder.move_jobs(old, new)
    assert old.is_dir() and not new.exists()


def test_which_folders_will_do(where, tmp_path):
    old, new = where
    assert jobsfolder.problem(old, new) is None
    assert "already in" in jobsfolder.problem(old, old)
    assert "inside the current" in jobsfolder.problem(old, old / "jobs" / "x")
    assert "is inside that folder" in jobsfolder.problem(old, old.parent)
    assert "full path" in jobsfolder.problem(old, Path("relative"))
    (tmp_path / "busy").mkdir()
    (tmp_path / "busy" / "notes.txt").write_text("mine", encoding="utf-8")
    assert "already has files" in jobsfolder.problem(old, tmp_path / "busy")
    assert "is a file" in jobsfolder.problem(old, tmp_path / "busy" / "notes.txt")


def test_a_folder_with_files_gets_the_jobs_in_a_folder_of_their_own(where, tmp_path):
    old, _ = where
    (tmp_path / "busy").mkdir()
    (tmp_path / "busy" / "notes.txt").write_text("mine", encoding="utf-8")
    assert jobsfolder.target_for(tmp_path / "busy") == tmp_path / "busy" / _paths.APP_NAME
    assert jobsfolder.target_for(tmp_path / "fresh") == tmp_path / "fresh"
    assert jobsfolder.target_for(old) == old  # already named for the app


def test_an_installed_copy_keeps_jobs_out_of_its_program_and_data_folders(where, tmp_path,
                                                                          monkeypatch):  # fmt: skip
    """Uninstalling deletes them; the data folder's "jobs" (the OneDrive fallback, which the
    uninstaller keeps) is fine."""
    old, _ = where
    app, data = tmp_path / "Programs" / "Steno", tmp_path / "Local" / "Steno"
    monkeypatch.setattr(_paths, "INSTALLED", True)
    monkeypatch.setattr(_paths, "APP_ROOT", app)
    monkeypatch.setattr(_paths, "DATA_DIR", data)
    assert "program folder" in jobsfolder.problem(old, app / "jobs")
    assert "data folder" in jobsfolder.problem(old, data)
    assert "data folder" in jobsfolder.problem(old, data / "cache")
    assert "data folder" in jobsfolder.problem(old, tmp_path / "Local")  # holds it
    assert jobsfolder.problem(old, data / "jobs") is None


def test_a_folder_that_wont_do_is_refused_before_anything_moves(where):
    old, _ = where
    before = _tree(old)
    with pytest.raises(UserError, match="inside the current"):
        jobsfolder.move_jobs(old, old / "jobs" / "x")
    assert _tree(old) == before and not (old / "jobs" / "x").exists()
    assert not _paths.JOBS_FOLDER_FILE.exists()


def test_free_space_that_cant_be_read_doesnt_stop_the_move(where, monkeypatch):
    old, new = where

    def unreadable(path):
        raise OSError("drive not ready")

    monkeypatch.setattr(shutil, "disk_usage", unreadable)
    assert jobsfolder.move_jobs(old, new).files == 4 and not old.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows can't delete an open file")
def test_old_files_that_cant_be_deleted_are_reported_and_the_move_still_counts(where):
    old, new = where
    mp3 = old / "jobs" / "fire" / "media" / "225wpm Q&A 2-voice Fire.mp3"
    with open(mp3, "rb"):  # playing in a media player
        moved = jobsfolder.move_jobs(old, new)
    assert mp3 in moved.left_behind and mp3.exists()
    assert _tree(new)["jobs/fire/media/225wpm Q&A 2-voice Fire.mp3"] == b"\x01" * 5000
    assert _paths.chosen_jobs_folder(_paths.JOBS_FOLDER_FILE) == new


def test_nothing_to_move_just_remembers_the_folder(where, tmp_path):
    old, new = where
    shutil.rmtree(old)
    assert jobsfolder.move_jobs(old, new) == jobsfolder.Moved(new, 0, 0, [])
    assert _paths.chosen_jobs_folder(_paths.JOBS_FOLDER_FILE) == new


def test_paths_into_the_old_folder_follow_the_move(tmp_path):
    old, new = tmp_path / "Old", tmp_path / "New"
    job = old / "jobs" / "fire" / "job.yaml"
    assert jobsfolder.rebase(job, old, new) == new / "jobs" / "fire" / "job.yaml"
    other = tmp_path / "elsewhere" / "job.yaml"
    assert jobsfolder.rebase(other, old, new) == other
    assert jobsfolder.usual_folder() == _paths.DATA_DIR / "outputs"  # this checkout


def test_what_is_saved_while_the_jobs_are_copied_moves_too(where):
    """2026-12-23: the old folder was deleted whole, with anything saved during the copy."""
    old, new = where
    saved = []

    def progress(done, total):
        if done == total and not saved:  # everything is copied; the old folder isn't deleted yet
            saved.append(1)
            (old / "practice" / "today").mkdir()
            (old / "practice" / "today" / "grade.json").write_bytes(b"new grade")
            (old / "jobs" / "fire" / "job.yaml").write_bytes(b"name: fire\nidea: edited\n")

    moved = jobsfolder.move_jobs(old, new, progress=progress)
    tree = _tree(new)
    assert saved and tree["practice/today/grade.json"] == b"new grade"
    assert tree["jobs/fire/job.yaml"] == b"name: fire\nidea: edited\n"
    assert moved.left_behind == [] and not old.exists()


def test_a_late_file_that_cant_be_copied_is_kept(where, monkeypatch):
    old, new = where
    real = shutil.copy2

    def copy(src, dst):
        if Path(src).name == "late.txt":
            raise PermissionError(13, "in use")
        return real(src, dst)

    monkeypatch.setattr(jobsfolder.shutil, "copy2", copy)
    late = old / "jobs" / "late.txt"
    moved = jobsfolder.move_jobs(old, new, progress=lambda d, t: d == t and late.write_text("x"))
    assert moved.left_behind == [late] and late.read_text() == "x"
