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


# --- mutation sweep, 2026-12-31 ---------------------------------------------------------------
def test_free_space_is_read_on_the_drive_the_new_folder_will_be_on(where, monkeypatch):
    """The folder isn't there yet, and Windows can't say how full a missing folder is: the
    nearest one that exists answers for it. Otherwise the copy fills the drive."""
    old, new = where
    asked = []

    def usage(path):
        asked.append(Path(path))
        if not Path(path).exists():
            raise FileNotFoundError(path)
        return namedtuple("usage", "total used free")(10**12, 10**12, 1000)

    monkeypatch.setattr(shutil, "disk_usage", usage)
    with pytest.raises(UserError, match="enough free space"):
        jobsfolder.move_jobs(old, new / "deeper" / "still")
    assert asked == [new.parent.parent]
    asked.clear()
    new.mkdir(parents=True)
    with pytest.raises(UserError, match="enough free space"):
        jobsfolder.move_jobs(old, new)
    assert asked == [new]


def test_the_space_message_says_how_much_and_some_is_left_over(tmp_path, monkeypatch):
    gb = 1024**3
    free = [0]
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: usage(0, 0, free[0]))
    free[0] = int(1.5 * gb)
    with pytest.raises(UserError, match=r"jobs need 2\.3 GB and the drive has 1\.5 GB free"):
        jobsfolder._check_space(tmp_path, int(2.3 * gb))
    free[0] = 2 * gb + 50 * 1024**2  # it would fit, and leave the drive full
    with pytest.raises(UserError):
        jobsfolder._check_space(tmp_path, 2 * gb)
    free[0] = 3 * gb
    jobsfolder._check_space(tmp_path, 2 * gb)


@pytest.mark.parametrize("reason, pending", [
    ("env", False),  # STENO_OUTPUT_DIR decides at the next start too
    ("chosen", True), ("earlier", True), ("default", True),
])  # fmt: skip
def test_a_chosen_folder_waits_for_the_next_start_unless_the_environment_decides(
    where, monkeypatch, reason, pending
):
    old, new = where
    jobsfolder.save_choice(new)
    monkeypatch.setattr(_paths, "OUTPUT_DIR_REASON", reason)
    assert jobsfolder.pending_folder(old) == (new if pending else None)


@pytest.mark.parametrize("name", ["Archive", "Zebra"])
def test_any_folder_with_files_in_it_gets_a_folder_for_the_jobs(tmp_path, name):
    (tmp_path / name).mkdir()
    (tmp_path / name / "notes.txt").write_text("mine", encoding="utf-8")
    assert jobsfolder.target_for(tmp_path / name) == tmp_path / name / _paths.APP_NAME


def _half_copy(old: Path, new: Path) -> None:
    """``new`` as a move that was cut short left it: marked, with everything copied so far."""
    shutil.copytree(old, new)  # keeps the times, as the move does
    (new / jobsfolder.MOVING).write_text("moving", encoding="utf-8")
    (new / jobsfolder.COPYING).write_bytes(b"\x02" * 10)


def test_what_people_put_or_changed_in_a_half_copy_is_never_deleted(where):
    """Only a plain copy of a file that's still in the old folder is: the same size, and the
    same time (to the 2 seconds a USB drive keeps)."""
    import os

    old, new = where
    _half_copy(old, new)
    (new / "!read me first.txt").write_text("mine", encoding="utf-8")  # sorts before our marks
    job, grade = "jobs/fire/job.yaml", "practice/2026-11-01 0900/grade.json"
    wav = "jobs/theft/recordings/qa-1/qa-1.wav"
    when = (old / job).stat().st_mtime_ns
    (new / job).write_bytes(b"name\n")  # shorter, its time put back (a restored backup, say)
    os.utime(new / job, ns=(when, when))
    os.utime(new / grade, ns=(when, when - 60 * 10**9))  # a minute older
    os.utime(old / wav, ns=(when, when))
    os.utime(new / wav, ns=(when, when + 10**9))  # a second off: the drive's rounding
    before = _tree(old)
    moved = jobsfolder.move_jobs(old, new)
    assert _tree(new) == before and not old.exists()
    assert moved.set_aside == new.with_name(f"{new.name} (unfinished move)")
    assert _tree(moved.set_aside) == {"!read me first.txt": b"mine", job: b"name\n", grade: b"{}"}


def test_each_half_copy_is_set_aside_under_a_name_of_its_own(where, tmp_path):
    old, new = where
    keep = tmp_path / "keep"
    shutil.copytree(old, keep)
    names = []
    for k in range(3):
        if new.exists():
            shutil.rmtree(new)
        _half_copy(keep, new)
        (new / "mine.txt").write_text(str(k), encoding="utf-8")
        shutil.copytree(keep, old, dirs_exist_ok=True)
        moved = jobsfolder.move_jobs(old, new)
        names.append(moved.set_aside.name.removeprefix(new.name))
    assert names == [" (unfinished move)", " (unfinished move 2)", " (unfinished move 3)"]
    kept = [new.with_name(new.name + n) / "mine.txt" for n in names]
    assert [f.read_text(encoding="utf-8") for f in kept] == ["0", "1", "2"]


def test_folders_only_the_half_copy_has_dont_come_back(where):
    old, new = where
    _half_copy(old, new)
    (new / "jobs" / "deleted since" / "recordings").mkdir(parents=True)
    moved = jobsfolder.move_jobs(old, new)
    assert moved.set_aside is None and not (new / "jobs" / "deleted since").exists()


def test_a_folder_with_only_empty_folders_in_it_will_do(where):
    old, new = where
    (new / "jobs" / "fire").mkdir(parents=True)
    before = _tree(old)
    jobsfolder.move_jobs(old, new)
    assert _tree(new) == before and not old.exists()


@pytest.mark.parametrize("wrong", [b"", b"\x00" * 20_000], ids=["cut off", "too long"])
def test_one_file_that_copied_wrong_stops_the_move_and_is_named(where, monkeypatch, wrong):
    old, new = where
    before = _tree(old)
    real = shutil.copy2

    def copy(src, dst):
        real(src, dst)
        if Path(src).suffix in (".mp3", ".wav"):
            Path(dst).write_bytes(wrong)

    monkeypatch.setattr(shutil, "copy2", copy)
    with pytest.raises(UserError, match=r"^2 file\(s\).*the first: 225wpm Q&A 2-voice Fire\.mp3"):
        jobsfolder.move_jobs(old, new)
    assert _tree(old) == before and not new.exists() and not _paths.JOBS_FOLDER_FILE.exists()


def test_a_job_made_while_the_jobs_are_copied_moves_whole(where):
    old, new = where
    late = old / "jobs" / "new one" / "scripts" / "qa-1" / "script.txt"

    def progress(done, total):
        if done == total and not late.exists():
            late.parent.mkdir(parents=True)
            late.write_text("Q. Hi?\n", encoding="utf-8")

    assert jobsfolder.move_jobs(old, new, progress=progress).left_behind == []
    assert (new / late.relative_to(old)).read_text(encoding="utf-8") == "Q. Hi?\n"
    assert not old.exists()


# --- bugs found by the 2026-12-31 sweep --------------------------------------------------------
@pytest.mark.skipif(sys.platform != "win32", reason="Windows can't delete a read-only file")
def test_a_cancelled_move_says_so_and_goes_even_if_a_copy_is_read_only(where):
    """A copy of a read-only file is read-only too: it stayed in the new folder, which then
    "already has files in it", or the person got "Windows wouldn't let the app change a file"."""
    import stat

    old, new = where
    for rel in ("a note.txt", "jobs/fire/b note.txt"):
        (old / rel).write_text("mine", encoding="utf-8")
        (old / rel).chmod(stat.S_IREAD)
    before = _tree(old)
    for there in (False, True):
        if there:
            new.mkdir(parents=True)
        done = []
        with pytest.raises(jobsfolder.MoveCancelled):
            jobsfolder.move_jobs(old, new, progress=lambda d, t, done=done: done.append(d),
                                 cancelled=lambda done=done: len(done) > 4)  # fmt: skip
        assert len(done) > 4 and _tree(old) == before
        assert not any(new.iterdir()) if there else not new.exists()
    for f in old.rglob("*note.txt"):  # so pytest can clear the folder
        f.chmod(stat.S_IWRITE)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows can't delete an open file")
def test_a_copy_that_cant_be_taken_back_doesnt_block_the_next_move(where):
    old, new = where
    before = _tree(old)
    held = []

    def cancelled():
        copies = list(new.glob("jobs/fire/*.yaml"))
        if copies and not held:
            held.append(open(copies[0], "rb"))  # a virus checker, say
        return bool(held)

    with pytest.raises(jobsfolder.MoveCancelled):
        jobsfolder.move_jobs(old, new, cancelled=cancelled)
    held[0].close()
    assert _tree(old) == before
    assert jobsfolder.problem(old, new) is None
    assert jobsfolder.move_jobs(old, new).set_aside is None
    assert _tree(new) == before and not old.exists()


def test_a_file_put_in_the_new_folder_during_a_move_survives_its_cancel(where):
    old, new = where
    new.mkdir(parents=True)

    def cancelled():
        (new / "my own.txt").write_text("mine", encoding="utf-8")
        return bool(list(new.glob("jobs/*/job.yaml")))

    with pytest.raises(jobsfolder.MoveCancelled):
        jobsfolder.move_jobs(old, new, cancelled=cancelled)
    assert {k: v for k, v in _tree(new).items() if k != jobsfolder.MOVING} == {
        "my own.txt": b"mine"
    }


def test_a_late_change_that_doesnt_copy_whole_leaves_the_good_copy_there(where, monkeypatch):
    """The disk fills on the last file: the new folder's copy of the job was cut off, and the
    person was told only that an old file couldn't be deleted."""
    old, new = where
    job, real = old / "jobs" / "fire" / "job.yaml", shutil.copy2
    late = []

    def copy(src, dst):
        if late and Path(src) == job:
            Path(dst).write_bytes(b"na")
            raise OSError(28, "No space left on device")
        return real(src, dst)

    def progress(done, total):
        if done == total:
            late.append(job.write_bytes(b"name: fire\nidea: edited\n"))

    monkeypatch.setattr(shutil, "copy2", copy)
    moved = jobsfolder.move_jobs(old, new, progress=progress)
    assert _tree(new)["jobs/fire/job.yaml"] == b"name: fire\n"  # whole, as it was copied
    assert _tree(old) == {"jobs/fire/job.yaml": b"name: fire\nidea: edited\n"}
    assert moved.left_behind == moved.not_copied == [job]  # the only copy of the change
    assert not (new / jobsfolder.COPYING).exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows can't delete an open file")
def test_a_folder_that_couldnt_be_remembered_can_be_tried_again(where, monkeypatch):
    """Everything was copied, and then the choice couldn't be saved, with one copy in use."""
    old, new = where
    before, save = _tree(old), jobsfolder.save_choice
    held = []

    def no_room(folder):
        held.append(open(folder / "jobs" / "fire" / "job.yaml", "rb"))
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(jobsfolder, "save_choice", no_room)
    with pytest.raises(OSError, match="No space"):
        jobsfolder.move_jobs(old, new)
    held[0].close()
    assert _tree(old) == before and jobsfolder.problem(old, new) is None
    monkeypatch.setattr(jobsfolder, "save_choice", save)
    jobsfolder.move_jobs(old, new)
    assert _tree(new) == before and not old.exists()


def test_a_move_cut_short_goes_on_in_a_folder_of_any_name(tmp_path):
    """Picked again, the folder wasn't empty, so the jobs went to another one inside it."""
    from steno_dictation import jobsfolder

    picked = tmp_path / "Jobs"
    picked.mkdir()
    (picked / "half a copy.txt").write_text("x", encoding="utf-8")
    assert jobsfolder.target_for(picked) != picked  # the person's own folder
    (picked / jobsfolder.MOVING).write_text("", encoding="utf-8")
    assert jobsfolder.target_for(picked) == picked
