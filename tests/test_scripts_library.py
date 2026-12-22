import os
import sys
import time

import pytest

from steno_dictation.service.scripts import EARLIER_DIR, archive, prune, script_folders


def _script(folder, days_old=0.0):
    folder.mkdir(parents=True)
    (folder / "script.txt").write_text("Q. Hi?\nA. Hi.\n", encoding="utf-8")
    (folder / "script.json").write_text("{}", encoding="utf-8")
    t = time.time() - days_old * 86400
    for p in (*folder.iterdir(), folder):
        os.utime(p, (t, t))
    return folder


def test_archive_moves_drafts_under_a_timestamp(tmp_path):
    job = tmp_path / "jobs" / "fire"
    a = _script(job / "scripts" / "qa-1")
    b = _script(job / "scripts" / "qa-2")
    moved = archive([a, b], job, now=time.mktime((2026, 10, 22, 9, 30, 0, 0, 0, -1)))
    assert [m.relative_to(job).as_posix() for m in moved] == [
        f"{EARLIER_DIR}/20261022-093000/qa-1",
        f"{EARLIER_DIR}/20261022-093000/qa-2",
    ]
    assert not a.exists() and (moved[0] / "script.txt").exists()
    assert archive([], job) == []


def test_prune_deletes_only_old_script_folders(tmp_path):
    jobs = tmp_path / "jobs"
    old_draft = _script(jobs / "a" / "scripts" / "qa-1", 200)
    new_draft = _script(jobs / "a" / "scripts" / "qa-2", 10)
    old_earlier = _script(jobs / "a" / EARLIER_DIR / "20260101-000000" / "qa-1", 300)
    kept = _script(jobs / "b" / "scripts" / "lit-1", 400)
    take = _script(jobs / "a" / "recordings" / "qa-1-225wpm", 500)  # never touched
    (take / "qa-1-225wpm.wav").write_bytes(b"")
    assert set(script_folders(jobs)) == {old_draft, new_draft, old_earlier, kept}
    removed = prune(jobs, 180, keep=[kept])
    assert set(removed) == {old_draft, old_earlier}
    assert not old_draft.exists() and not old_earlier.parent.exists()  # empty stamp removed
    assert new_draft.exists() and kept.exists() and take.exists()
    assert prune(tmp_path / "missing", 180) == []


def test_an_edit_counts_as_recent(tmp_path):
    jobs = tmp_path / "jobs"
    d = _script(jobs / "a" / "scripts" / "qa-1", 400)
    (d / "script.txt").write_text("Q. Edited today?\n", encoding="utf-8")
    assert prune(jobs, 180) == [] and d.exists()


def test_a_job_that_cannot_be_tidied_is_left_for_next_time(tmp_path, monkeypatch):
    import steno_dictation.service.scripts as scripts
    from steno_dictation.service.jobservice import LOCK_NAME
    from steno_dictation.service.locks import FileLock

    jobs = tmp_path / "jobs"
    for name in ("a", "b"):
        (jobs / name).mkdir(parents=True)
    (jobs / "notes.txt").write_text("not a job", encoding="utf-8")  # skipped, not tidied

    def migrate(job):
        if job.name == "a":
            raise PermissionError("take.wav is open in a media player")
        return [job / "recordings"]

    monkeypatch.setattr(scripts, "migrate_job", migrate)
    assert scripts.tidy_jobs(jobs) == [jobs / "b" / "recordings"]
    for name in ("a", "b"):  # neither lock was kept: a run can start right after
        lock = FileLock(jobs / name / LOCK_NAME)
        lock.acquire("a run", wait_s=0)
        lock.release()


# --- the Library: finished recordings -------------------------------------------------------------
REPORT = """# Take report

- Target: **225 WPM** (actual words), tolerance ±10%, seed 7
- Words: 1132.0 | duration (first word → last word): 5:00.4
- Achieved nominal WPM: **226.4** | speech-only WPM: 260.1

## Rolling 30 s windows

- Timeline: **PASS**: 9 windows, 210–240 WPM (max deviation 6.5%, 100% within ±10%)
- ASR (whisper): **FAIL**: 9 windows, 190–250 WPM (max deviation 15.5%, 80% within ±10%); \
take WER 3.2%, 95% of key words heard exactly
"""


def _recording(job, name, result=None, report=None, meta=None, wav=True):
    from steno_dictation.layout import Take

    t = Take(job / "recordings" / name)
    t.details.mkdir(parents=True)
    if wav:
        t.wav.write_bytes(b"RIFF")
    for path, text in ((t.result, result), (t.report, report), (t.meta, meta)):
        if text is not None:
            path.write_text(text, encoding="utf-8")
    return t


def test_older_recordings_are_read_from_their_report(tmp_path):
    from steno_dictation.service.results import list_takes

    _recording(tmp_path / "job", "qa-1-225wpm", report=REPORT)
    _recording(tmp_path / "job", "qa-2-225wpm", report="# Take report\n\n- ASR: skipped\n")
    old, bare = list_takes(tmp_path / "job")
    assert (old.target_wpm, old.wpm, old.speech_wpm, old.words) == (225, 226.4, 260.1, 1132)
    assert old.duration_s == 300.4 and old.duration_text == "5:00"
    assert old.method == "actual" and old.passed is False  # one check failed
    assert old.wer == 0.032 and old.max_dev_pct == 15.5
    assert old.title == "qa-1-225wpm" and old.job == "job" and old.video is None
    assert (bare.passed, bare.wer, bare.max_dev_pct, bare.duration_text) == (None, None, None, "?")
    assert bare.method == "syllabic"


def test_recordings_are_read_from_result_json(tmp_path):
    import json

    from steno_dictation.service.results import list_takes

    result = {"target_wpm": 225, "nominal_wpm": 224.1, "words": 1120.4, "duration_s": 3540.2,
              "passed": True, "method": "syllabic", "timeline": {"max_abs_dev_pct": 4.0},
              "asr": {"max_abs_dev_pct": 7.5, "wer": 0.021}}  # fmt: skip
    t = _recording(tmp_path / "job", "qa-1-225wpm", json.dumps(result), REPORT,
                   json.dumps({"caption": "Fire investigator, cross"}))  # fmt: skip
    _recording(tmp_path / "job", "qa-0-225wpm", wav=False)  # unfinished: no master yet
    (take,) = list_takes(tmp_path / "job")
    assert take.wpm == 224.1 and take.passed and take.wer == 0.021 and take.max_dev_pct == 7.5
    assert take.caption == "Fire investigator, cross" and take.duration_text == "59:00"
    assert take.audio == t.wav  # no MP3 yet


def test_words_the_speech_check_missed_are_read_with_each_recording(tmp_path):
    """A gap count only when the check ran and recorded it: None means nothing is known."""
    import json

    from steno_dictation.service.results import list_takes

    gap = {"line": 37, "designation": "A.", "words": 4, "audio_s": 73.2}
    checked = {
        "target_wpm": 225,
        "nominal_wpm": 224.1,
        "passed": True,
        "asr": {"max_abs_dev_pct": 7.5, "wer": 0.021, "gap_count": 1, "gaps": [gap]},
    }
    clean = {**checked, "asr": {"max_abs_dev_pct": 2.0, "wer": 0.0, "gap_count": 0, "gaps": []}}
    older = {**checked, "asr": {"max_abs_dev_pct": 2.0, "wer": 0.0}}  # before gaps were found
    for name, r in (("a", checked), ("b", clean), ("c", older), ("d", {**checked, "asr": None})):
        _recording(tmp_path / "job", name, json.dumps(r))
    a, b, c, d = list_takes(tmp_path / "job")
    assert a.gaps == 1 and a.gap_notes == (gap,) and a.passed  # pace only
    assert (b.gaps, b.gap_notes) == (0, ())
    assert c.gaps is None and d.gaps is None


def test_damaged_details_do_not_hide_a_recording(tmp_path):
    from steno_dictation.service.results import list_takes

    _recording(tmp_path / "job", "qa-1-225wpm", result="{half written", report=REPORT,
               meta="not json")  # fmt: skip
    _recording(tmp_path / "job", "qa-2-225wpm", result='{"timeline": {"oops": 1}}')
    damaged, odd = list_takes(tmp_path / "job")
    assert damaged.name == "qa-1-225wpm" and damaged.caption == ""
    assert damaged.wpm is None and damaged.passed is None  # not guessed from the report
    assert odd.name == "qa-2-225wpm" and odd.max_dev_pct is None


def test_all_jobs_lists_the_newest_job_first(tmp_path):
    from steno_dictation.service.results import list_all_takes

    jobs = tmp_path / "jobs"
    _recording(jobs / "older", "qa-1-200wpm", report=REPORT)
    _recording(jobs / "newer", "qa-1-225wpm", report=REPORT)
    (jobs / "empty").mkdir()
    t = time.time()
    os.utime(jobs / "older", (t - 3600, t - 3600))
    os.utime(jobs / "newer", (t, t))
    os.utime(jobs / "empty", (t - 7200, t - 7200))
    assert [(r.job, r.name) for r in list_all_takes(jobs)] == [
        ("newer", "qa-1-225wpm"), ("older", "qa-1-200wpm")]  # fmt: skip
    assert list_all_takes(tmp_path / "missing") == []


def test_archiving_the_same_name_again_and_again_keeps_every_copy(tmp_path):
    job = tmp_path / "jobs" / "fire"
    now = time.mktime((2026, 10, 22, 9, 30, 0, 0, 0, -1))
    names = [archive([_script(job / "scripts" / "qa-1")], job, now=now)[0].name for _ in range(3)]
    assert names == ["qa-1", "qa-1-2", "qa-1-3"]


def test_prune_keeps_going_past_kept_folders_and_leaves_the_scripts_folder(tmp_path):
    jobs = tmp_path / "jobs"
    kept = _script(jobs / "a" / "scripts" / "qa-1", 400)  # first in order, kept
    old_a = _script(jobs / "a" / "scripts" / "qa-2", 400)
    old_z = _script(jobs / "zz" / "scripts" / "qa-1", 400)
    stamp = jobs / "zz" / EARLIER_DIR / "20260101-000000"
    old_earlier = _script(stamp / "qa-1", 400)
    new_earlier = _script(stamp / "qa-2", 1)
    only = _script(jobs / "b" / "scripts" / "qa-1", 400)  # its job's only draft
    (jobs / "0-notes.txt").write_text("not a job", encoding="utf-8")  # sorts first
    assert set(prune(jobs, 180, keep=[kept])) == {old_a, old_z, old_earlier, only}
    assert kept.exists() and new_earlier.exists()  # its stamp folder isn't empty: kept
    # only emptied earlier-scripts stamps go, never a job's scripts folder
    assert (jobs / "zz" / "scripts").is_dir() and (jobs / "b" / "scripts").is_dir()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows can't delete an open file")
def test_a_folder_that_cannot_be_deleted_is_not_counted_and_does_not_stop_pruning(tmp_path):
    jobs = tmp_path / "jobs"
    busy = _script(jobs / "a" / "scripts" / "qa-1", 400)
    old = _script(jobs / "a" / "scripts" / "qa-2", 400)
    with open(busy / "script.txt", encoding="utf-8"):  # open in another program
        removed = prune(jobs, 180)
    assert removed == [old] and not old.exists()  # Settings says how many really went
    assert (busy / "script.txt").exists()  # still listed; deleted at a later start
    assert prune(jobs, 180) == [busy] and not busy.exists()


def test_a_report_whose_checks_all_passed_reads_as_passed(tmp_path):
    from steno_dictation.service.results import list_takes

    _recording(tmp_path / "job", "qa-1-225wpm", report=REPORT.replace("**FAIL**", "**PASS**"))
    _recording(tmp_path / "job", "qa-2-225wpm", report=REPORT.replace("**PASS**", "**FAIL**"))
    passed, failed = list_takes(tmp_path / "job")
    assert passed.passed is True and failed.passed is False
