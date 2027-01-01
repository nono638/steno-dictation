"""Job folder layout (requested 2026-10-23: subfolders "to keep the generated folders a bit
organized", files named after the recording; 2026-10-30: media in one folder with descriptive
names) and the conversion of older folders."""

import json

import pytest

from steno_dictation.layout import Take, claim_media_name, migrate_job, recording_dir, script_meta
from steno_dictation.naming import media_name, safe_filename, short_topic, unique_name
from steno_dictation.service.jobservice import LOCK_NAME
from steno_dictation.service.locks import FileLock
from steno_dictation.service.results import list_takes
from steno_dictation.service.scripts import tidy_jobs

OLD_TAKE = ("take.wav", "take.mp3", "take.mp4", "answer_key.txt", "report.md", "script.txt",
            "script.json", "timeline.json", "result.json", "windows.csv", "overlay.png",
            "illustrations.json", "scene_01.png", "scene_02.png")  # fmt: skip


def _old_job(root, name="fire"):
    """A job folder as earlier versions made it."""
    job = root / name
    for name in ("script.txt", "script.json", "llm_log.json"):
        (job / "drafts" / "qa-1").mkdir(parents=True, exist_ok=True)
        (job / "drafts" / "qa-1" / name).write_text(name, encoding="utf-8")
    (job / "drafts" / "index.md").write_text("# Drafts", encoding="utf-8")
    take = job / "qa-1-225wpm"
    take.mkdir()
    for name in OLD_TAKE:
        (take / name).write_text(name, encoding="utf-8")
    (take / "result.json").write_text('{"target_wpm": 225, "passed": true}', encoding="utf-8")
    utts = [{"speaker": s, "voice": v} for s, v in (("MR. HARRIS", "prosecutor"), ("A", "witness"))]
    (take / "timeline.json").write_text(json.dumps({"target_wpm": 225, "method": "syllabic",
                                                    "utterances": utts}))  # fmt: skip
    cast = [{"designation": "A", "name": "Rebecca Vance", "role": "fire investigator"}]
    (take / "script.json").write_text(json.dumps({"caption": "State v. Doe", "cast": cast}))
    old = job / "earlier-scripts" / "20261021-090000" / "qa-2"
    old.mkdir(parents=True)
    (old / "script.txt").write_text("Q. Old?\n", encoding="utf-8")
    (old / "llm_log.json").write_text("[]", encoding="utf-8")
    for name in ("job.yaml", "summary.md", "sources/01.txt", "logs/run-1.log"):
        (job / name).parent.mkdir(parents=True, exist_ok=True)
        (job / name).write_text(name, encoding="utf-8")
    return job


@pytest.fixture
def migrated(tmp_path):
    job = _old_job(tmp_path)
    assert migrate_job(job)
    return job


def test_a_recording_kept_among_the_jobs_is_not_taken_for_an_old_job(tmp_path):
    """`steno take --out outputs/jobs/x`: its details/ look like an old recording's folder."""
    take = Take(tmp_path / "x")
    take.details.mkdir(parents=True)
    take.timeline.write_text("{}", encoding="utf-8")
    take.script.write_text("Q. Hi?", encoding="utf-8")
    assert migrate_job(take.folder) == []
    assert take.timeline.is_file() and not (take.folder / "recordings").exists()


def test_an_old_jobs_drafts_become_its_scripts(migrated):
    job = migrated
    assert not (job / "drafts").exists()
    draft = job / "scripts" / "qa-1"
    assert {p.name for p in draft.iterdir()} == {"script.txt", "script.json", "writer-log.json"}
    assert (job / "scripts" / "index.md").exists()
    assert (job / "earlier-scripts" / "20261021-090000" / "qa-2" / "writer-log.json").exists()
    assert script_meta(draft / "script.txt").parent == draft


def test_an_old_recordings_files_get_the_new_names_and_folders(migrated):
    job = migrated
    assert not (job / "qa-1-225wpm").exists()
    t = Take(recording_dir(job, "qa-1-225wpm"))
    on_top = {p.name for p in t.folder.iterdir() if p.is_file()}
    assert on_top == {"qa-1-225wpm.wav", "report.md", "script.txt"}
    assert {p.name for p in t.details.iterdir()} == {
        "script.json",
        "timeline.json",
        "result.json",
        "windows.csv",
        "overlay.png",
        "media.json",
    }
    assert {p.name for p in t.pictures.iterdir()} == {"illustrations.json", "scene_01.png",
                                                      "scene_02.png"}  # fmt: skip
    assert script_meta(t.script) == t.meta
    for name in ("job.yaml", "summary.md", "sources/01.txt", "logs/run-1.log"):
        assert (job / name).exists()  # left where they are


def test_an_old_recordings_media_move_to_media_under_a_descriptive_name(migrated):
    """Named by pace, kind, voices, and the topic (scripts from before topics: the witness's
    role)."""
    t = Take(recording_dir(migrated, "qa-1-225wpm"))
    name = "225wpm Q&A 2-voice Fire Investigator"
    assert t.media_name == name
    media = {p.name for p in (migrated / "media").iterdir()}
    assert media == {f"{name}.mp3", f"{name}.mp4", f"{name} answer key.txt"}
    assert t.answer_key.read_text(encoding="utf-8") == "answer_key.txt"  # moved, not rewritten


def test_a_converted_job_is_listed_and_left_alone_next_time(migrated):
    t = Take(recording_dir(migrated, "qa-1-225wpm"))
    takes = list_takes(migrated)
    assert [x.name for x in takes] == ["qa-1-225wpm"] and takes[0].passed
    assert takes[0].audio == t.mp3 and takes[0].video == t.video
    assert migrate_job(migrated) == []  # already in shape


def test_tidying_skips_a_job_folder_in_use_and_goes_on_to_the_next(tmp_path):
    busy, free = _old_job(tmp_path, "a"), _old_job(tmp_path, "b")
    lock = FileLock(busy / LOCK_NAME)
    lock.acquire("a run")
    try:
        moved = tidy_jobs(tmp_path)
    finally:
        lock.release()
    assert (busy / "drafts").exists()  # a run has it: left for next time
    assert not (free / "drafts").exists() and moved
    assert all(free in p.parents for p in moved)
    assert tidy_jobs(tmp_path / "missing") == []


@pytest.mark.parametrize("args, name", [
    ((225, "syllabic", "qa", 4, "blood spatter expert"), "225wpm Q&A 4-voice Blood Spatter Expert"),
    ((225, "actual", "qa", 4, "Blood Spatter"), "225wpm actual Q&A 4-voice Blood Spatter"),
    ((180, "syllabic", "literary", 1, "Gettysburg Address"),
     "180wpm Literary 1-voice Gettysburg Address"),
    ((200, "syllabic", "jury_charge", 1), "200wpm Jury Charge 1-voice"),
    ((97.5, "syllabic", "qa", 0, ""), "97.5wpm Q&A"),  # voices unknown
])  # fmt: skip
def test_media_names_say_pace_kind_voices_and_topic(args, name):
    assert media_name(*args) == name


def test_file_names_lose_what_windows_wont_take_and_stay_unique():
    assert safe_filename('What? A "fire": 1/2  ') == "What A fire 1 2"
    assert unique_name("a", {"A", "a (2)"}) == "a (3)"  # Windows ignores case


def test_recordings_get_distinct_media_names_and_a_new_name_replaces_the_old_files(tmp_path):
    one, two = (Take(recording_dir(tmp_path, n)) for n in ("qa-1-225wpm", "qa-2-225wpm"))
    for t in (one, two):
        t.details.mkdir(parents=True)
    assert claim_media_name(one, "225wpm Q&A 2-voice Fire") == "225wpm Q&A 2-voice Fire"
    assert claim_media_name(two, "225wpm Q&A 2-voice Fire") == "225wpm Q&A 2-voice Fire (2)"
    assert claim_media_name(one, "225wpm Q&A 2-voice Fire") == "225wpm Q&A 2-voice Fire"  # kept
    one.mp3.write_bytes(b"x")
    one.answer_key.write_text("key", encoding="utf-8")
    assert one.mp3.parent == tmp_path / "media"
    old_mp3 = one.mp3
    assert claim_media_name(one, "225wpm Q&A 2-voice Arson") == "225wpm Q&A 2-voice Arson"
    assert not old_mp3.exists() and one.mp3.name == "225wpm Q&A 2-voice Arson.mp3"
    outside = Take(tmp_path / "takes" / "lincoln_180")  # `steno take`: files in its own folder
    assert outside.media_folder is None and outside.mp3 == outside.folder / "lincoln_180.mp3"


def test_media_names_fit_windows_path_limit_when_the_folder_path_is_long():
    """2026-11-11: under "OneDrive - <a long organization name>\\Documents\\..." a 100-character
    name passed 260 characters once fileio's temporary name was added."""
    from steno_dictation import naming

    name = media_name(225, "actual", "jury_charge", 12,
                      "extraordinarily comprehensive pharmacological testimony")  # fmt: skip
    assert len(name) > 80
    short = "C:\\Users\\ann\\Steno Dictation Generator\\jobs\\fire\\media"
    assert naming.fit_name(name, short, " answer key.txt") == name  # room: unchanged
    for depth in (120, 150, 170, 200, 240):
        folder = "C:\\" + "x" * depth
        fitted = naming.fit_name(name, folder, " answer key.txt")
        assert name.startswith(fitted) and not fitted.endswith(" ")
        worst = len(folder) + 1 + len(fitted) + len(" (99)") + len(" answer key.txt") + 14
        assert worst <= 259 or len(fitted) <= naming.MIN_NAME, depth
        assert len(fitted) >= min(len(name), naming.MIN_NAME // 2)
    # cut at a word, not halfway through one
    fitted = naming.fit_name(name, "C:\\" + "x" * 170, " answer key.txt")
    assert name[len(fitted)] == " "


def test_the_temporary_name_overhead_is_what_fileio_adds(tmp_path):
    from steno_dictation import naming
    from steno_dictation.fileio import atomic_path

    dest = tmp_path / "225wpm Q&A 2-voice Fire answer key.txt"
    with atomic_path(dest) as tmp:
        tmp.write_text("x", encoding="utf-8")
        assert len(tmp.name) - len(dest.name) == naming.TEMP_EXTRA


def test_a_recording_in_a_deep_folder_gets_a_shorter_media_name(tmp_path):
    job = tmp_path / ("j" * max(1, 175 - len(str(tmp_path)) - len("\\media")))
    t = Take(recording_dir(job, "qa-1"))
    t.details.mkdir(parents=True)
    long_name = media_name(225, "actual", "jury_charge", 12, "comprehensive pharmacological "
                           "toxicology testimony")  # fmt: skip
    got = claim_media_name(t, long_name)
    assert long_name.startswith(got) and len(got) < len(long_name)
    assert len(str(t.answer_key)) + len(" (99)") + 14 <= 259
    assert t.media_name == got
    two = Take(recording_dir(job, "qa-2"))
    two.details.mkdir(parents=True)
    assert claim_media_name(two, long_name) == f"{got} (2)"  # still unique


@pytest.mark.parametrize("topic, short", [
    ("Café fire", "Café Fire"), ("García boundary dispute", "García Boundary Dispute"),
    ("Cafe\u0301 fire", "Café Fire"),  # the accent as a character of its own
    ("driver’s license fraud", "Driver's License Fraud"), ("U.S. mail fraud", "U.S. Mail Fraud"),
    ("a 3.5 percent raise", "A 3.5 Percent Raise"), ("fire.report_two", "Fire Report Two"),
])  # fmt: skip
def test_short_topics_keep_accents_apostrophes_and_abbreviations(topic, short):
    assert short_topic(topic) == short


def test_short_topics_keep_names_and_small_words_as_written():
    assert short_topic("fire in the hall") == "Fire in the Hall"
    assert short_topic("the case of the missing ledger, told slowly") == "The Case"
    assert short_topic("McDonald warehouse arson") == "McDonald Warehouse Arson"
    assert short_topic("fire at") == "Fire"  # a dangling small word goes
    assert short_topic("the") == "The"  # ...unless it's all there is
    assert short_topic("— ?") == ""  # nothing to name it by


def test_media_names_come_from_the_topic_then_the_title_then_the_witness(tmp_path):
    from steno_dictation.layout import describe

    t = Take(recording_dir(tmp_path, "qa-1-225wpm"))
    t.details.mkdir(parents=True)
    cast = [{"designation": "MR. HARRIS", "role": "examining attorney"},
            {"designation": "A", "role": "fire investigator"}]  # fmt: skip

    def name(**meta):
        t.meta.write_text(json.dumps(meta), encoding="utf-8")
        return describe(t, 225, "syllabic", ["MR. HARRIS", "A"], 2, fallback="my script")

    assert name(topic="blood spatter", category="qa", cast=cast) == (
        "225wpm Q&A 2-voice Blood Spatter")  # fmt: skip
    # a Q&A title is just the case name: the witness says more
    assert name(caption="State v. Doe", category="qa", cast=cast) == (
        "225wpm Q&A 2-voice Fire Investigator")  # fmt: skip
    assert name(caption="The Keepers of the Light", category="literary") == (
        "225wpm Literary 2-voice The Keepers")  # fmt: skip
    assert name(category="qa") == "225wpm Q&A 2-voice My Script"


def test_two_recordings_never_share_a_media_name_whichever_claims_first(tmp_path):
    one, two = (Take(recording_dir(tmp_path, n)) for n in ("qa-1-225wpm", "qa-2-225wpm"))
    for t in (one, two):
        t.details.mkdir(parents=True)
    assert claim_media_name(two, "225wpm Q&A 2-voice Fire") == "225wpm Q&A 2-voice Fire"
    assert claim_media_name(one, "225wpm Q&A 2-voice Fire") == "225wpm Q&A 2-voice Fire (2)"
    # an answer key left in media/ by a deleted recording keeps its name taken too
    media = tmp_path / "media"
    (media / "225wpm Q&A 2-voice Arson answer key.txt").write_text("key", encoding="utf-8")
    assert claim_media_name(one, "225wpm Q&A 2-voice Arson") == "225wpm Q&A 2-voice Arson (2)"
    (media / "225wpm Q&A 2-voice Theft youtube.txt").write_text("t", encoding="utf-8")
    assert claim_media_name(one, "225wpm Q&A 2-voice Theft") == "225wpm Q&A 2-voice Theft (2)"


def test_renaming_a_recording_removes_its_files_under_the_old_name(tmp_path):
    t = Take(recording_dir(tmp_path, "qa-1-225wpm"))
    t.details.mkdir(parents=True)
    claim_media_name(t, "225wpm Q&A 2-voice Arson")
    old = [t.mp3, t.video, t.answer_key, t.youtube]
    for p in old:
        p.write_bytes(b"x")
    assert claim_media_name(t, "225wpm Q&A 2-voice Fire") == "225wpm Q&A 2-voice Fire"
    assert not any(p.exists() for p in old)


def test_recordings_outside_a_job_keep_their_files_in_their_own_folder(tmp_path):
    from steno_dictation.layout import migrate_media

    t = Take(tmp_path / "bench" / "lincoln_180")  # a folder that sorts before "recordings"
    t.folder.mkdir(parents=True)
    t.details.mkdir()
    t.timeline.write_text(json.dumps({"target_wpm": 180, "utterances": []}), encoding="utf-8")
    assert t.media_folder is None and t.mp3.parent == t.folder
    t.mp3.write_bytes(b"x")
    assert migrate_media(t.folder) == [] and t.mp3.exists()


def test_an_old_job_with_a_recording_stopped_before_its_audio_is_tidied(tmp_path):
    job = _old_job(tmp_path)
    stopped = job / "qa-2-225wpm"  # only its script was saved
    stopped.mkdir()
    (stopped / "script.txt").write_text("Q. Hi?\n", encoding="utf-8")
    migrate_job(job)
    assert not stopped.exists() and (recording_dir(job, "qa-2-225wpm") / "script.txt").is_file()


def test_a_job_folder_that_isnt_there_has_nothing_to_convert(tmp_path):
    assert migrate_job(tmp_path / "gone") == []


def test_converting_never_overwrites_a_script_already_in_the_new_place(tmp_path):
    job = _old_job(tmp_path)
    newer = job / "scripts" / "qa-1"
    newer.mkdir(parents=True)
    (newer / "script.txt").write_text("Q. Newer?\n", encoding="utf-8")
    migrate_job(job)
    assert (newer / "script.txt").read_text(encoding="utf-8") == "Q. Newer?\n"
    assert (job / "drafts" / "qa-1" / "script.txt").exists()  # kept, so nothing is lost
    assert not (job / "drafts" / "index.md").exists()  # what could move, moved


def test_a_folder_of_the_users_own_in_a_job_isnt_taken_for_a_recording(tmp_path):
    job = _old_job(tmp_path)
    (job / "my notes").mkdir()
    (job / "my notes" / "todo.txt").write_text("call the reporter", encoding="utf-8")
    migrate_job(job)
    assert (job / "my notes" / "todo.txt").is_file()
    assert not recording_dir(job, "my notes").exists()


def test_media_of_an_unfinished_old_recording_stay_where_they_are(tmp_path):
    """No pace or kind to name it by: left in its folder rather than given a wrong name."""
    from steno_dictation.layout import migrate_media

    t = Take(recording_dir(tmp_path, "qa-1-225wpm"))
    t.details.mkdir(parents=True)
    old_mp3 = t.folder / "qa-1-225wpm.mp3"
    old_mp3.write_bytes(b"x")
    t.timeline.write_text(json.dumps({"utterances": []}), encoding="utf-8")  # no target_wpm
    assert migrate_media(t.folder) == [] and old_mp3.exists()
    assert not (tmp_path / "media").exists()


def test_a_recording_outside_a_job_cant_claim_a_media_name(tmp_path):
    t = Take(tmp_path / "takes" / "lincoln_180")  # `steno take`: no job, no media folder
    with pytest.raises(ValueError, match="not in a job's recordings folder"):
        claim_media_name(t, "180wpm Literary 1-voice Lincoln")


# --- mutation sweep, 2026-12-31 ---------------------------------------------------------------
def test_a_media_name_is_cut_no_shorter_than_windows_makes_it():
    """For every length of folder: unchanged while its files fit in Windows' 259 characters,
    then the most whole words that do."""
    from steno_dictation import naming

    name = "225wpm actual Jury Charge 12-voice Comprehensive Pharmacological Testimony"
    words = [name[:i] for i, c in enumerate(name) if c == " "] + [name]
    longest = " answer key.txt"
    seen = set()
    for depth in range(120, 198):
        folder = "C:\\" + "x" * depth
        room = 259 - len(folder) - 1 - len(longest) - len(".12345678.tmp.") - len(" (99)")
        assert room >= naming.MIN_NAME
        fitted = naming.fit_name(name, folder, longest)
        assert fitted == max((w for w in words if len(w) <= room), key=len), depth
        seen.add(fitted)
    assert name in seen and len(seen) > 4


def test_a_media_name_that_starts_with_one_long_word_is_cut_inside_it():
    """Cutting at a word would leave next to nothing ("225wpm")."""
    from steno_dictation import naming

    name = "225wpm Supercalifragilisticexpialidocious Testimony"
    fitted = naming.fit_name(name, "C:\\" + "x" * 200, " answer key.txt")
    assert fitted == name[: len(fitted)] and len(fitted) >= naming.MIN_NAME


def test_a_recording_with_no_media_name_yet_points_at_no_other_file(tmp_path):
    t = Take(recording_dir(tmp_path, "qa-1"))
    t.folder.mkdir(parents=True)
    assert t.media_name is None and t.media_folder is not None
    assert t.mp3 == t.folder / "qa-1.mp3" and t.video == t.folder / "qa-1.mp4"


def test_a_copy_of_a_recordings_folder_keeps_its_media_when_the_recording_is_made_again(tmp_path):
    """Copied in File Explorer to keep it before "Make them again": both folders then say the
    same media name, and the MP3, video, and answer key under it were deleted."""
    import shutil

    one = Take(recording_dir(tmp_path, "qa-1"))
    one.details.mkdir(parents=True)
    claim_media_name(one, "225wpm Q&A 2-voice Fire")
    files = [one.mp3, one.video, one.answer_key]
    for p in files:
        p.write_bytes(b"the recording they kept")
    copy = Take(shutil.copytree(one.folder, recording_dir(tmp_path, "qa-1 - Copy")))
    assert claim_media_name(one, "225wpm Q&A 2-voice Fire") == "225wpm Q&A 2-voice Fire (2)"
    assert [copy.mp3, copy.video, copy.answer_key] == files
    assert all(p.read_bytes() == b"the recording they kept" for p in files)
