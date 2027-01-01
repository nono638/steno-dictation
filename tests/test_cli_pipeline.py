"""The whole pipeline from the command line: ``steno make``, ``steno batch --set/--dry-run``, and
``steno settings``. Most tests stand in for ``run_job`` and look at the job it was given; the ones
at the end run the real one, with fakes only for the writer's replies and the voices."""

import json
import logging
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from steno_dictation import cli, layout
from steno_dictation.cli import main
from steno_dictation.commands.pipeline import short_name
from steno_dictation.jobs import load_job, parse_job

IDEA = "A deposition of a fire investigator about a warehouse fire"
NAME = "deposition-fire-investigator-warehouse-fire"
SCRIPT = "BY MR. HARRIS:\nQ. Where were you?\nA. At home.\n"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """A jobs folder of our own, our own run lock, and a computer where everything's installed
    (the checks before a run are the real ones)."""
    import steno_dictation.jobs as jobs
    import steno_dictation.service.installer as installer
    import steno_dictation.service.jobservice as js
    import steno_dictation.service.preflight as pf
    import steno_dictation.service.recommend as rec
    import steno_dictation.service.system as system
    from steno_dictation.llm.ollama import OllamaModel
    from steno_dictation.service.system import GpuInfo, Hardware

    real_locks = js.RunLocks
    monkeypatch.setenv("STENO_KEYS_FILE", str(tmp_path / "keys.env"))
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(layout, "OUTPUT_DIR", tmp_path / "outputs")
    monkeypatch.setattr(jobs, "OUTPUT_DIR", tmp_path / "outputs")
    monkeypatch.setattr(js, "RunLocks", lambda out: real_locks(out, tmp_path / "run.lock"))
    monkeypatch.setattr(rec, "engine_installed", lambda spec: True)
    monkeypatch.setattr(installer, "model_finished", lambda engine: True)
    monkeypatch.setattr(pf, "_hf_cached", lambda repo: True)
    monkeypatch.setattr(pf, "_free_gb", lambda path: 500.0)
    monkeypatch.setattr(pf, "_vram_used_by_others", lambda: 1.0)
    card = Hardware("Windows", "cpu", 8, 16, 32.0, (GpuInfo(0, "RTX", 32.0, "580"),))
    monkeypatch.setattr(system, "probe_hardware", lambda: card)
    writers = (OllamaModel("gemma4:26b", 9e9, "?", "?", "?"),)
    monkeypatch.setattr(rec, "ollama_status", lambda host=None: rec.OllamaStatus(
        True, "http://127.0.0.1:9", models=writers))  # fmt: skip
    return tmp_path


@pytest.fixture
def ran(monkeypatch):
    """The runs that were started, in place of ``run_job``."""
    import steno_dictation.jobs as jobs

    runs = []

    def run_job(job, out, scripts_only=False, regenerate=False, **kw):
        runs.append(SimpleNamespace(job=job, out=out, scripts_only=scripts_only,
                                    regenerate=regenerate, **kw))  # fmt: skip

    monkeypatch.setattr(jobs, "run_job", run_job)
    return runs


def files_in(folder: Path) -> dict[str, bytes]:
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


# --- the job that's built ------------------------------------------------------------------------
@pytest.mark.parametrize(
    "category, wpm, speakers", [("qa", 225, 3), ("jury_charge", 200, 2), ("literary", 180, 2)]
)
def test_an_idea_alone_makes_what_quick_start_would(ran, tmp_path, category, wpm, speakers):
    assert main(["make", "--idea", IDEA, "--category", category]) == 0
    (run,) = ran
    assert run.out == tmp_path / "outputs" / "jobs" / NAME == layout.job_dir(run.job.name)
    (draft,), (v,) = run.job.drafts, run.job.variants
    assert (draft.category, draft.minutes, draft.wpm, draft.count) == (category, 5, wpm, 1)
    assert draft.speakers == speakers and run.job.idea == IDEA
    assert v.draft == draft.name and v.wpm == wpm and v.wpm_locked and v.minutes is None
    assert run.job.asr and run.job.mp3 and not run.job.video and run.job.llm.model is None
    assert not (run.scripts_only or run.regenerate or run.rerecord)


def test_several_speeds_share_a_script_written_for_the_fastest(ran, capsys):
    assert main(["make", "--idea", IDEA, "--wpm", "180", "225,200", "--minutes", "4"]) == 0
    job = ran[0].job
    assert [(d.wpm, d.minutes) for d in job.drafts] == [(225, 4)]
    assert [(v.wpm, v.minutes, v.wpm_locked) for v in job.variants] == [
        (180, 4, False), (225, None, True), (200, 4, False)]  # fmt: skip
    assert "warning" not in capsys.readouterr().out  # they all run 4 minutes, as asked


def test_a_slower_recording_may_miss_the_words_to_include(ran, capsys):
    """It reads the first part of the script, and run_job refuses one without the words."""
    assert main(["make", "--idea", IDEA, "--wpm", "225", "180", "--include", "smoke"]) == 0
    out = capsys.readouterr().out
    assert "warning: qa-5min-180wpm: reads only the first part" in out


def test_options_reach_the_job(ran, tmp_path, monkeypatch):
    (tmp_path / "notes.txt").write_text("The panel was scorched.", encoding="utf-8")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-" + "x" * 40)
    monkeypatch.chdir(tmp_path)
    argv = ["make", "--idea", IDEA, "--guidance", "Keep it tense.", "--source", "notes.txt",
            "https://example.com/fire", "The store closed at nine.", "--source-mode", "reimagine",
            "--keep-names", "--include", "testify:2", "blood spatter, trajectory", "--exclude",
            "murder", "--scripts", "2", "--temperature", "0.7", "--seed", "4", "--speakers", "4",
            "--llm-provider", "anthropic", "--llm-model", "claude-x", "--method", "both",
            "--engine", "chatterbox", "--voice", "a=irish_f", "THE COURT=judge", "--introductions",
            "--noise-dbfs", "-45", "--no-asr", "--no-mp3", "--video", "--no-pictures", "--name",
            "drill", "--rerecord", "--set", "auto_retry=false", "llm.allow_cloud=true"]  # fmt: skip
    assert main(argv) == 0
    (run,) = ran
    job = run.job
    assert run.out == layout.job_dir("drill") and run.rerecord
    assert [(s.file, s.url, s.text) for s in job.sources] == [
        (str(tmp_path / "notes.txt"), None, None), (None, "https://example.com/fire", None),
        (None, None, "The store closed at nine.")]  # fmt: skip
    assert (job.source_mode, job.keep_names, job.guidance) == ("reimagine", True, "Keep it tense.")
    assert [(k.term, k.min) for k in job.include] == [("testify", 2), ("blood spatter", 3),
                                                      ("trajectory", 3)]  # fmt: skip
    assert [k.term for k in job.exclude] == ["murder"]
    assert [(t, s.speakers) for s, t, _ in job.draft_index().values()] == [(0.7, 4), (0.7, 4)]
    assert (job.llm.provider, job.llm.model, job.llm.allow_cloud) == ("anthropic", "claude-x", True)
    assert job.voices == {"A": "irish_f", "THE COURT": "judge"} and job.engine == "chatterbox"
    assert [(v.draft, v.method, v.noise_dbfs) for v in job.variants] == [
        ("qa-1", "syllabic", -45), ("qa-1", "actual", -45),
        ("qa-2", "syllabic", -45), ("qa-2", "actual", -45)]  # fmt: skip
    assert (job.seed, job.introductions, job.asr, job.mp3, job.video, job.illustrate,
            job.auto_retry) == (4, True, False, False, True, False, False)  # fmt: skip


def test_your_own_scripts_are_recorded_and_none_is_written(ran, tmp_path, monkeypatch):
    for folder, text in (("a", SCRIPT), ("b", "The keeper climbed the stairs at dusk.\n")):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "Exam no. 1.txt").write_text(text, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    argv = ["make", "--script", "a/Exam no. 1.txt", "b/Exam no. 1.txt"]
    assert main(argv) == 0
    job = ran[0].job
    assert job.drafts == [] and job.name == "exam-no-1"
    # a full path, the kind (so the test speed) from who speaks, and a name each
    assert [(v.script, v.category, v.wpm, v.name) for v in job.variants] == [
        (str(tmp_path / "a" / "Exam no. 1.txt"), "qa", 225, "Exam-no-1-225wpm"),
        (str(tmp_path / "b" / "Exam no. 1.txt"), "literary", 180, "Exam-no-1-2-180wpm"),
    ]  # fmt: skip
    assert main([*argv, "--wpm", "200", "--name", "x", "--category", "jury_charge"]) == 0
    assert [(v.category, v.wpm) for v in ran[1].job.variants] == [("jury_charge", 200)] * 2


def test_a_script_the_app_wrote_is_named_after_its_folder(ran, tmp_path):
    script = tmp_path / "scripts" / "qa-3" / "script.txt"
    script.parent.mkdir(parents=True)
    script.write_text(SCRIPT, encoding="utf-8")
    assert main(["make", "--script", str(script), "--method", "actual"]) == 0
    job = ran[0].job
    assert job.name == "qa-3" and [v.label() for v in job.variants] == ["qa-3-225wpm-actual"]


def test_surprise_says_which_topic_it_picked(ran, capsys):
    from steno_dictation.generate.inspirations import by_idea

    assert main(["make", "--surprise", "--category", "jury_charge"]) == 0
    pick = by_idea(ran[0].job.idea)
    assert pick.category == "jury_charge" and f"Topic: {pick.title}" in capsys.readouterr().out


@pytest.mark.parametrize(
    "idea, name",
    [("The CON.", "job-con"),  # Windows can't have a folder called con
     ("Señor Núñez's café", "senor-nunezs-cafe"),
     ("of the", "of-the"),
     ("x" * 80, "x" * 48)],
)  # fmt: skip
def test_the_name_from_an_idea_is_a_safe_folder(ran, idea, name):
    assert main(["make", "--idea", idea]) == 0 and ran[0].job.name == name


def test_a_topic_in_another_alphabet_still_gets_a_folder(ran):
    assert main(["make", "--idea", "Пожар на складе"]) == 0
    assert ran[0].job.name.startswith("job-") and ran[0].job.idea == "Пожар на складе"
    assert short_name("Пожар на складе") == ran[0].job.name != short_name("Кража")


# --- mistakes ------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "argv, said",
    [([], "say what it's about"),
     (["--idea", "  "], "say what it's about"),
     (["--idea", "x", "--script", "a.txt"], "not allowed with"),
     (["--script", "a.txt", "--minutes", "5", "--scripts", "2"], "--minutes, --scripts can't go"),
     (["--idea", "x", "--category", "literary", "--speakers", "3"], "--speakers is for Q&A"),
     (["--idea", "x", "--dry-run", "--save-job", "j.yaml"], "not allowed with")],
)  # fmt: skip
def test_options_that_dont_go_together_are_usage_errors(ran, capsys, argv, said):
    with pytest.raises(SystemExit) as e:
        main(["make", *argv])
    assert e.value.code == 2 and said in capsys.readouterr().err and ran == []


@pytest.mark.parametrize(
    "argv, said",
    [(["--minutes", "90"], "--minutes: 90 isn't between 0.5 and 60"),
     (["--minutes", "0"], "--minutes: 0 isn't between"),
     (["--wpm", "225", "500"], "--wpm: 500 isn't between 60 and 350"),
     (["--wpm", "fast"], "--wpm: 'fast' isn't a number"),
     (["--scripts", "0"], "--scripts: 0 isn't between 1 and 20"),
     (["--scripts", "3", "--temperature", "0.5", "1"], "--temperature: 2 numbers for 3 scripts"),
     (["--noise-dbfs", "-5"], "--noise-dbfs: -5.0 isn't between -80 and -30"),
     (["--include", "fire:9"], "1 to 5 times, not 9"),
     (["--include", "fire", "--exclude", "fire"], "--include: 'fire' is also a word to avoid"),
     (["--voice", "irish_f"], "--voice: write it as SPEAKER=VOICE"),
     (["--name", "a/b"], "--name: 'a/b' can't name the job's folder"),
     (["--source", "gone.pdf"], "there's no file"),
     (["--set", "llm.provider=gemini"], "llm.provider: 'gemini' is not one of")],
)  # fmt: skip
def test_a_value_that_wont_do_is_said_in_terms_of_the_option(ran, capsys, tmp_path, argv, said):
    assert main(["make", "--idea", "x", *argv]) == 1
    out, err = capsys.readouterr()
    assert said in out and "Traceback" not in out + err and "job." not in out
    assert ran == [] and not (tmp_path / "outputs").exists()


def test_a_missing_script_file_is_said_plainly(ran, capsys):
    assert main(["make", "--script", "gone.txt"]) == 1
    assert "There's no script file (or built-in passage) gone.txt" in capsys.readouterr().out


# --- --set ---------------------------------------------------------------------------------------
JOB = """name: mine
idea: a bakery fire
llm:
drafts: [{name: qa, minutes: 2, wpm: 200}]
variants: [{draft: qa, wpm_locked: true}]
"""


@pytest.fixture
def job_file(tmp_path):
    path = tmp_path / "mine.yaml"
    path.write_text(JOB, encoding="utf-8")
    return path


def test_set_changes_any_job_setting_for_a_run(ran, job_file):
    argv = ["batch", str(job_file), "--set", "video=true", "seed=7", "llm.model=gemma4:31b",
            "guidance=Exhibit #4: the knife", "voices.A=irish_f",
            "include=[smoke, {term: ash}]"]  # fmt: skip
    assert main(argv) == 0
    job = ran[0].job
    assert (job.video, job.seed, job.llm.model) == (True, 7, "gemma4:31b")
    assert job.guidance == "Exhibit #4: the knife"  # as typed, not cut at the #
    assert job.voices == {"A": "irish_f"} and [k.term for k in job.include] == ["smoke", "ash"]
    assert job.idea == "a bakery fire" and job.variants[0].wpm == 200  # the rest stays


@pytest.mark.parametrize(
    "pair, said",
    [("vidoe=true", "Did you mean 'video'?"),
     ("wpm=200", "(drafts) or recording (variants)"),
     ("llm.modle=x", "`steno settings` lists them"),
     ("video", "NAME=VALUE"),
     ("video=maybe", "should be true or false"),
     ("engine=siri", "is not one of qwen3tts"),
     ("name=a/b", "can't name the job's folder"),
     ("include=[a", "can't be read")],
)  # fmt: skip
def test_set_refuses_what_a_job_cant_have(ran, capsys, job_file, pair, said):
    assert main(["batch", str(job_file), "--set", pair]) == 1
    assert said in capsys.readouterr().out and ran == []
    assert main(["make", "--idea", "x", "--set", pair]) == 1
    assert said in capsys.readouterr().out and ran == []


@pytest.mark.parametrize(
    "pair", ["llm.api_key=hunter2hunter2", "guidance=sk-ant-api03-" + "x" * 40]
)
def test_set_never_takes_or_repeats_a_key(ran, capsys, caplog, job_file, pair):
    for argv in (["batch", str(job_file)], ["make", "--idea", "x"]):
        assert main([*argv, "--set", pair]) == 1
        said = "".join(capsys.readouterr()) + caplog.text
        assert "steno keys set" in said and pair.split("=")[1] not in said
    assert ran == []


# --- --dry-run, --save-job, and the checks before a run ------------------------------------------
def test_a_dry_run_shows_the_plan_and_touches_nothing(ran, tmp_path, capsys):
    argv = ["make", "--idea", IDEA, "--wpm", "225", "180", "--minutes", "4", "--video"]
    assert main([*argv, "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert ran == [] and list(tmp_path.iterdir()) == []
    assert str(layout.job_dir(NAME)) in out and "qa: Q&A, 3 speakers, 4 minutes at 225 WPM" in out
    assert "qa-225wpm: 225 WPM (NCRA), about 4.0 minutes: to make" in out
    assert "qa-4min-180wpm: 180 WPM (NCRA), about 4.0 minutes: to make" in out
    assert "videos with pictures" in out and "ready to run" in out


def test_a_dry_run_fails_when_the_run_would(ran, job_file, monkeypatch, capsys):
    import steno_dictation.service.recommend as rec

    monkeypatch.setattr(rec, "ollama_status", lambda host=None: rec.OllamaStatus(False, "x"))
    before = files_in(job_file.parent)
    for argv, length in ((["batch", str(job_file)], "2.0"), (["make", "--idea", IDEA], "5.0")):
        assert main([*argv, "--dry-run"]) == 1
        out = capsys.readouterr().out
        assert "problem: Ollama" in out and f"about {length} minutes: to make" in out
    assert ran == [] and files_in(job_file.parent) == before


def test_a_dry_run_counts_the_length_of_your_own_script(ran, tmp_path, capsys):
    script = tmp_path / "long.txt"
    script.write_text("Q. One two three four five?\nA. Six seven eight nine ten.\n" * 60,
                      encoding="utf-8")  # fmt: skip
    argv = ["make", "--script", str(script), "--wpm", "200", "--method", "actual", "--dry-run"]
    assert main(argv) == 0
    assert "200 WPM (actual words), about 3.0 minutes" in capsys.readouterr().out  # 600 words


def test_make_stops_at_a_problem_and_goes_on_past_a_warning(ran, tmp_path, monkeypatch, capsys):
    from steno_dictation.service import preflight

    found = preflight.Preflight(["The disk is full."], ["It may be slow."])
    monkeypatch.setattr(preflight, "check", lambda *a, **kw: found)
    assert main(["make", "--idea", IDEA]) == 1
    out = capsys.readouterr().out
    assert "problem: The disk is full." in out and "warning: It may be slow." in out
    assert ran == [] and not (tmp_path / "outputs").exists()
    found.problems.clear()
    assert main(["make", "--idea", IDEA]) == 0 and len(ran) == 1
    assert "warning: It may be slow." in capsys.readouterr().out


def test_a_voice_that_doesnt_exist_stops_before_the_script_is_written(ran, capsys):
    assert main(["make", "--idea", IDEA, "--voice", "A=zorro"]) == 1
    assert "no voice called 'zorro'" in capsys.readouterr().out and ran == []


def test_make_waits_for_another_run_to_finish(ran, tmp_path, capsys):
    from steno_dictation.service.locks import FileLock

    lock = FileLock(tmp_path / "run.lock")
    lock.acquire("steno batch other")
    try:
        assert main(["make", "--idea", IDEA]) == 1
    finally:
        lock.release()
    assert "another run is active" in capsys.readouterr().out and ran == []
    assert main(["make", "--idea", IDEA]) == 0  # and lets go of it itself
    assert main(["make", "--idea", IDEA]) == 0


def test_a_saved_job_runs_the_same_in_batch_from_any_folder(ran, tmp_path, monkeypatch, capsys):
    (tmp_path / "mine").mkdir()
    (tmp_path / "mine" / "exam.txt").write_text(SCRIPT, encoding="utf-8")
    monkeypatch.chdir(tmp_path / "mine")
    argv = ["make", "--script", "exam.txt", "--wpm", "180", "200", "--no-asr"]
    assert main([*argv, "--save-job", "exam.yaml"]) == 0
    assert "steno batch" in capsys.readouterr().out
    assert ran == [] and not (tmp_path / "outputs").exists()
    assert main(argv) == 0
    saved = tmp_path / "mine" / "exam.yaml"
    monkeypatch.chdir(tmp_path)
    assert main(["batch", str(saved)]) == 0
    assert ran[0].job == ran[1].job and ran[0].out == ran[1].out
    saved.write_text("# edited by hand\n", encoding="utf-8")
    assert main([*argv[:2], str(saved.with_name("exam.txt")), "--save-job", str(saved)]) == 1
    assert "is there already" in capsys.readouterr().out
    assert saved.read_text(encoding="utf-8") == "# edited by hand\n"


@pytest.fixture
def rental(monkeypatch):
    """RunPod, ready to rent; notes how often it was asked and the minutes in the estimate."""
    from steno_dictation.service import rental, runpod

    seen = SimpleNamespace(checks=0, minutes=[])

    def check(job, out, remake=False):
        seen.checks += 1
        return [], ["The credit is low."]

    real = runpod.estimate
    monkeypatch.setattr(rental, "check", check)
    monkeypatch.setattr(
        runpod, "estimate", lambda minutes, c: seen.minutes.append(minutes) or real(minutes, c)
    )
    return seen


def test_make_rents_only_after_a_yes(ran, rental, monkeypatch, capsys):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    argv = ["make", "--idea", IDEA, "--compute", "runpod", "--minutes", "20"]
    assert main(argv) == 1 and ran == []
    out = capsys.readouterr().out
    assert "Add --yes" in out and out.count("The credit is low.") == 1 and rental.checks == 1
    assert rental.minutes == [20]  # the price is for what was asked, not for 5 minutes
    assert main([*argv, "--yes"]) == 0 and ran[0].job.compute == "runpod"
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda prompt: "n")
    assert main(argv) == 1 and len(ran) == 1


def test_batch_estimates_the_same_minutes_as_make(ran, rental, tmp_path, monkeypatch, capsys):
    argv = ["make", "--idea", IDEA, "--compute", "runpod", "--minutes", "30"]
    job = tmp_path / "j.yaml"
    assert main([*argv, "--save-job", str(job)]) == 0
    assert main([*argv, "--yes"]) == 0 and main(["batch", str(job), "--yes"]) == 0
    assert rental.minutes == [30, 30]
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda q: (_ for _ in ()).throw(EOFError))
    assert main(["batch", str(job)]) == 1 and "Add --yes" in capsys.readouterr().out


def test_a_dry_run_or_scripts_only_never_asks_to_rent(ran, rental, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("asked"))
    argv = ["make", "--idea", IDEA, "--compute", "runpod"]
    assert main([*argv, "--dry-run"]) == 0 and ran == []
    assert "on a rented GPU" in capsys.readouterr().out
    assert main([*argv, "--scripts-only"]) == 0 and ran[0].scripts_only
    assert rental.minutes == []


# --- steno settings ------------------------------------------------------------------------------
def test_settings_lists_every_setting_a_job_file_can_have(capsys):
    from dataclasses import fields

    from steno_dictation import jobs

    assert main(["settings", "--json"]) == 0
    rows = {r["name"]: r for r in json.loads(capsys.readouterr().out)}
    for prefix, cls in (("", jobs.Job), ("llm.", jobs.LLMSettings), ("drafts.", jobs.DraftSpec),
                        ("variants.", jobs.Variant), ("include.", jobs.KeywordSpec),
                        ("sources.", jobs.SourceSpec)):  # fmt: skip
        names = {prefix + f.name for f in fields(cls)} - {"llm"}
        assert names <= set(rows) and all(rows[n]["help"] for n in names)
    assert (rows["drafts.wpm"]["lo"], rows["drafts.wpm"]["hi"]) == (60, 350)
    assert rows["video"]["type"] == "true or false" and rows["video"]["default"] is False
    assert main(["settings"]) == 0
    text = capsys.readouterr().out
    assert max(map(len, text.splitlines())) < 100
    assert all(f"  {n}: " in text for n in rows)


def test_settings_can_be_asked_for_by_name_or_group(capsys):
    assert main(["settings", "wpm", "llm"]) == 0
    out = capsys.readouterr().out
    assert "drafts.wpm: a number, 60 to 350 (default: 225)" in out and "variants.wpm:" in out
    assert "llm.provider: one of ollama, anthropic, openai (default: ollama)" in out
    assert "video" not in out
    assert main(["settings", "--json", "wpm", "nosuch"]) == 1
    out, err = capsys.readouterr()
    assert out == "" and "no setting called nosuch" in err


# --- the real run, with fakes at the writer and the voices ---------------------------------------
PLAN = {"caption": "People v. Doe", "examiner_last_name": "Dan Harris", "witness_name": "Ann Lee",
        "witness_role": "neighbor", "witness_gender": "female", "topic": "boundary dispute",
        "beats": ["background", "the night"]}  # fmt: skip


@pytest.fixture
def studio(monkeypatch):
    """The writer's replies and the voices' sound, counted; everything between is the real code."""
    import numpy as np

    import steno_dictation.llm as llm_mod
    import steno_dictation.tts as tts_mod
    from steno_dictation.llm import ChatResult
    from steno_dictation.tts.base import SynthesisResult

    pytest.importorskip("silero_vad")
    seen = SimpleNamespace(scripts=0, lines=0, prompts=[])

    class Writer:
        name, model, local, host = "fake", "fake-1", True, "http://127.0.0.1:9"

        def chat(self, messages, *, schema=None, **kw):
            seen.prompts.append(str(messages))
            if schema is not None:
                seen.scripts += 1
                return ChatResult(json.dumps(PLAN), self.model, seconds=0.1)
            n = len(seen.prompts) * 8
            return ChatResult("BY MR. HARRIS:\n" + "".join(
                f"Q. Where were you at {i} o'clock on the night in question?\n"
                f"A. I was walking home along Main Street with my sister, number {i}.\n"
                for i in range(n, n + 8)), self.model, seconds=0.1)  # fmt: skip

        def unload(self):
            pass

    class Voices:
        name, sample_rate = "fake", 24000

        def synthesize_many(self, requests):
            seen.lines += len(requests)
            out = []
            for text, _voice, _speed in requests:
                t = np.arange(int(max(0.4, 0.3 * len(text.split())) * 24000)) / 24000
                tone = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
                out.append(SynthesisResult(tone, 24000))
            return out

        def unload(self):
            pass

    monkeypatch.setattr(llm_mod, "get_llm", lambda *a, **k: Writer())
    monkeypatch.setattr(tts_mod, "get_provider", lambda *a, **k: Voices())
    return seen


FAST = ["--no-asr", "--wpm", "180", "--minutes", "0.5", "--speakers", "2"]


def test_from_a_topic_to_finished_files_then_again_then_another_topic(studio, capsys, caplog):
    caplog.set_level(logging.INFO)
    argv = ["make", "--idea", "a zzprivate boundary dispute", *FAST]
    assert main(argv) == 0
    job = layout.job_dir("zzprivate-boundary-dispute")
    media = job / "media"
    (mp3,) = media.glob("*.mp3")
    key = media / f"{mp3.stem}{layout.ANSWER_KEY}"
    assert "180wpm" in mp3.name and "walking home along Main Street" in key.read_text("utf-8")
    out = capsys.readouterr().out
    assert f"Finished: 1 recording, with the answer key, in {media}" in out and mp3.stem in out
    assert studio.scripts == 1 and studio.lines > 0
    # the log goes into problem reports: neither the topic nor the folder named after it
    assert caplog.records and "zzprivate" not in caplog.text

    # the same command again: nothing's written or recorded twice
    script = (job / "scripts" / "qa" / "script.txt").read_bytes()
    lines = studio.lines
    assert main(argv) == 0
    assert "continues the job that's there" in capsys.readouterr().out
    assert (studio.scripts, studio.lines) == (1, lines)

    # another speed: the same script and first recording, one more recording
    assert main([*argv, "--wpm", "160"]) == 0
    assert studio.scripts == 1 and studio.lines > lines
    assert len(list(media.glob("*.mp3"))) == 2 and mp3.is_file()
    assert (job / "scripts" / "qa" / "script.txt").read_bytes() == script

    # another topic whose folder would have the same name: a script and a folder of its own
    before = files_in(job)
    assert main(["make", "--idea", "The boundary dispute: zzprivate?", *FAST]) == 0
    assert main(["make", "--idea", "a zzprivate boundary dispute!", *FAST]) == 0
    out = capsys.readouterr().out
    assert "'zzprivate-boundary-dispute' is there already, with a different topic." in out
    assert studio.scripts == 3 and "boundary dispute!" in studio.prompts[-2]
    assert files_in(job) == before
    assert list((layout.jobs_dir() / "zzprivate-boundary-dispute-2" / "media").glob("*.mp3"))


def test_a_name_thats_taken_is_refused_or_rewritten_when_asked(studio, capsys):
    argv = ["make", "--name", "drill", "--scripts-only", *FAST]
    assert main([*argv, "--idea", "a boundary dispute"]) == 0
    script = layout.draft_dir(layout.job_dir("drill"), "qa") / layout.SCRIPT
    assert str(script) in capsys.readouterr().out
    before = files_in(layout.job_dir("drill"))
    for other, what in ((["--idea", "a stolen bicycle"], "topic"),
                        (["--idea", "a boundary dispute", "--minutes", "1"], "length or speed"),
                        (["--idea", "a boundary dispute", "--seed", "9"], "seed"),
                        (["--idea", "a boundary dispute", "--llm-provider", "openai"], "writer"),
                        (["--idea", "a boundary dispute", "--exclude", "murder"],
                         "words to avoid")):  # fmt: skip
        assert main([*argv, *other]) == 1
        out = capsys.readouterr().out
        assert (
            f"is there already, with a different {what}." in out
            and "--name" in out
            and "--regenerate" in out
        )
    assert studio.scripts == 1 and files_in(layout.job_dir("drill")) == before
    assert main([*argv, "--idea", "a stolen bicycle", "--regenerate"]) == 0
    assert studio.scripts == 2
    kept = list((layout.job_dir("drill") / layout.EARLIER).glob("*/qa/script.txt"))
    assert [p.read_bytes() for p in kept] == [before[str(Path("scripts", "qa", "script.txt"))]]
    made = yaml.safe_load(script.with_name(layout.MADE_FROM).read_text("utf-8"))
    assert made["idea"] == "a stolen bicycle"


def test_scripts_edited_after_scripts_only_are_what_gets_recorded(studio, capsys):
    argv = ["make", "--idea", "a boundary dispute", *FAST]
    assert main([*argv, "--scripts-only"]) == 0
    job = layout.job_dir("boundary-dispute")
    script = layout.draft_dir(job, "qa") / layout.SCRIPT
    script.write_text(script.read_text("utf-8").replace("sister", "cousin"), encoding="utf-8")
    capsys.readouterr()
    assert main([*argv, "--dry-run"]) == 0
    assert "qa: Q&A, 2 speakers, 0.5 minutes at 180 WPM (about 90 words), temperature 0.9: " \
           "already written, used as it is" in capsys.readouterr().out  # fmt: skip
    assert main(argv) == 0 and studio.scripts == 1
    (key,) = (job / "media").glob(f"*{layout.ANSWER_KEY}")
    assert "cousin" in key.read_text("utf-8") and "sister" not in key.read_text("utf-8")


def test_a_script_that_doesnt_say_what_its_from_is_never_reused(ran):
    out = layout.job_dir(NAME)
    script = layout.draft_dir(out, "qa") / layout.SCRIPT
    script.parent.mkdir(parents=True)
    script.write_text(SCRIPT, encoding="utf-8")
    assert main(["make", "--idea", IDEA]) == 0 and ran[0].out == layout.job_dir(f"{NAME}-2")
    assert main(["make", "--idea", IDEA, "--out", str(out)]) == 1 and len(ran) == 1


def test_another_file_with_the_same_name_gets_its_own_job(studio, tmp_path, capsys):
    paths = [tmp_path / d / "exam.txt" for d in ("a", "b")]
    for p, word in zip(paths, ("office", "harbor"), strict=True):
        p.parent.mkdir()
        p.write_text(f"Q. Where were you all evening?\nA. At the {word}, with my sister.\n" * 6,
                     encoding="utf-8")  # fmt: skip
        assert main(["make", "--script", str(p), "--no-asr", "--wpm", "180"]) == 0
    assert studio.scripts == 0  # no writer
    for name, word in (("exam", "office"), ("exam-2", "harbor")):
        (key,) = (layout.job_dir(name) / "media").glob(f"*{layout.ANSWER_KEY}")
        assert word in key.read_text("utf-8")
    capsys.readouterr()
    assert main(["make", "--script", str(paths[1]), "--no-asr", "--wpm", "180", "160"]) == 0
    assert len(list((layout.job_dir("exam-2") / "media").glob("*.mp3"))) == 2


def test_batch_never_records_another_jobs_scripts(studio, tmp_path, capsys):
    """Two saved jobs whose topics start alike get the same name, as neither folder is there yet."""
    start = "A deposition of a fire investigator about a warehouse fire "
    files = [tmp_path / "a.yaml", tmp_path / "b.yaml"]
    for f, rest in zip(files, ("in the office", "an arsonist set"), strict=True):
        assert main(["make", "--idea", start + rest, *FAST, "--save-job", str(f)]) == 0
    assert load_job(files[0]).name == load_job(files[1]).name
    assert main(["batch", str(files[0])]) == 0
    job = layout.job_dir(load_job(files[0]).name)
    before = files_in(job)
    capsys.readouterr()
    for more in ([], ["--dry-run"], ["--scripts-only"]):
        assert main(["batch", str(files[1]), *more]) == 1
        out = capsys.readouterr().out
        assert "written with a different topic" in out and "--regenerate" in out
    assert main(["batch", str(files[0]), "--set", "idea=a stolen bicycle"]) == 1
    assert studio.scripts == 1 and files_in(job) == before
    capsys.readouterr()
    assert main(["batch", str(files[0]), "--set", "guidance=Keep it tense"]) == 0
    assert "warning: the scripts already in" in (out := capsys.readouterr().out)
    assert "different guidance, and are used as they are" in out and studio.scripts == 1
    assert main(["batch", str(files[1]), "--regenerate"]) == 0 and studio.scripts == 2


def test_a_source_file_with_other_words_in_it_is_another_job(studio, tmp_path, capsys):
    f = tmp_path / "article.txt"
    f.write_text("A bridge closed for repairs on Monday.\n\nNobody was hurt.", encoding="utf-8")
    argv = ["make", "--source", str(f), *FAST]
    assert main(argv) == 0 and main(argv) == 0 and studio.scripts == 1
    f.write_text("A bakery won a prize for its rye bread.", encoding="utf-8")
    capsys.readouterr()
    assert main(["batch", str(layout.job_dir("article") / layout.JOB_FILE)]) == 1
    assert "different text in a source file" in capsys.readouterr().out
    script = layout.draft_dir(layout.job_dir("article"), "qa") / layout.SCRIPT
    kept = script.rename(script.with_name("kept"))  # stopped before it was written
    saved = str(layout.job_dir("article") / layout.JOB_FILE)
    assert main(["batch", saved, "--dry-run"]) == 0
    kept.rename(script)
    assert main(argv) == 0 and studio.scripts == 2 and layout.job_dir("article-2").is_dir()


def test_a_finished_recording_is_only_replaced_when_asked(studio, capsys):
    argv = ["make", "--idea", "a dispute", *FAST]
    assert main([*argv, "--voice", "A=irish_f"]) == 0
    job = layout.job_dir("dispute")
    before, lines = files_in(job), studio.lines
    for more in (["--wpm", "160"], ["--voice", "A=irish_f", "--introductions"], ["--dry-run"]):
        capsys.readouterr()
        assert main([*argv, *more]) == 1
        assert "already made, with other settings" in (out := capsys.readouterr().out)
        assert "--rerecord" in out and "--name" in out
    assert studio.lines == lines and files_in(job) == before
    assert main([*argv, "--rerecord"]) == 0 and studio.lines > lines


def test_the_job_file_before_is_kept_if_it_had_more_in_it(studio, capsys):
    argv = ["make", "--idea", "a dispute", *FAST]
    assert main([*argv, "--wpm", "160"]) == 0
    assert not list(layout.job_dir("dispute").glob("logs/job-*"))
    assert main(argv) == 0  # only the faster one
    (kept,) = layout.job_dir("dispute").glob("logs/job-*.yaml")
    assert len(load_job(kept).variants) == 2 and str(kept) in capsys.readouterr().out


@pytest.mark.parametrize("command", ["make", "batch"])
def test_a_folder_of_the_persons_own_is_never_rearranged(ran, tmp_path, job_file, capsys, command):
    mine = tmp_path / "Documents"
    (mine / "homework").mkdir(parents=True)
    (mine / "homework" / "script.txt").write_text(SCRIPT, encoding="utf-8")
    argv = ["make", "--idea", IDEA] if command == "make" else ["batch", str(job_file)]
    assert main([*argv, "--out", str(mine)]) == 1 and ran == []
    assert "has other files in it" in capsys.readouterr().out
    assert main([*argv, "--out", str(mine / "dictation")]) == 0


def test_what_to_run_next_keeps_the_folder_and_the_options(ran, tmp_path, capsys):
    out = tmp_path / "out"
    assert main(["make", "--surprise", "--scripts-only", "--out", str(out)]) == 0
    said = capsys.readouterr().out
    assert f'steno batch "{out / layout.JOB_FILE}" --out "{out}"' in said
    assert "same command" not in said
    job = tmp_path / "j.yaml"
    assert main(["make", "--idea", IDEA, "--regenerate", "--save-job", str(job)]) == 0
    assert f'steno batch "{job}" --regenerate' in capsys.readouterr().out


@pytest.mark.parametrize("start", [b"{\\rtf1\\ansi Q. Hello?", b"PK\x03\x04 docx", b"%PDF-1.7"])
def test_a_word_processor_file_isnt_read_aloud(ran, tmp_path, capsys, start):
    f = tmp_path / "exam.txt"
    f.write_bytes(start)
    assert main(["make", "--script", str(f)]) == 1 and ran == []
    assert main(["take", str(f), "--wpm", "200"]) == 1
    assert capsys.readouterr().out.count("save it as plain text (.txt)") == 2


def test_a_file_with_a_space_in_its_name_isnt_taken_for_text(ran, tmp_path, capsys):
    f = tmp_path / "Smith deposition.doc"
    f.write_bytes(b"x")
    assert main(["make", "--source", str(f)]) == 1 and ran == []
    assert "a kind of file the app can't read" in capsys.readouterr().out
    f = f.rename(tmp_path / "Smith deposition.txt")
    assert main(["make", "--source", str(f)]) == 0 and ran[0].job.sources[0].file == str(f)


def test_a_cloud_writer_without_a_key_stops_only_if_it_has_to_write(studio, monkeypatch, capsys):
    argv = ["make", "--idea", "a dispute", *FAST, "--set", "llm.provider=anthropic"]
    assert main([*argv, "--dry-run"]) == 1
    assert "no key for Claude" in capsys.readouterr().out
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-" + "x" * 40)
    assert main(argv) == 0
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert main(argv) == 0 and studio.scripts == 1


def test_a_missing_video_or_check_isnt_called_finished(studio, monkeypatch, capsys):
    import steno_dictation.video as video

    def full(*a, **k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(video, "make_video", full)
    argv = ["make", "--idea", "a dispute", *FAST]
    assert main([*argv, "--video", "--no-pictures"]) == 1
    out = capsys.readouterr().out
    assert "warning: The videos couldn't be made." in out and "steno video" in out
    assert main(argv) == 0
    capsys.readouterr()
    assert main([a for a in argv if a != "--no-asr"]) == 1  # made without it: never listened to
    assert "To check it: steno check" in capsys.readouterr().out


def test_names_that_make_gives_itself_never_clash(ran, tmp_path):
    files = [tmp_path / p for p in ("a/exam.txt", "b/exam.txt", "a/exam-2.txt")]
    for f in files:
        f.parent.mkdir(exist_ok=True)
        f.write_text(SCRIPT, encoding="utf-8")
    assert main(["make", "--script", *map(str, files), "--wpm", "180"]) == 0
    assert len({v.name for v in ran[0].job.variants}) == 3


def test_an_actual_words_recording_goes_beside_the_ncra_one(studio, tmp_path):
    f = tmp_path / "exam.txt"
    f.write_text("Q. Where were you all evening?\nA. At home, with my sister.\n" * 6,
                 encoding="utf-8")  # fmt: skip
    argv = ["make", "--script", str(f), "--name", "exams", "--no-asr", "--wpm", "180"]
    assert main(argv) == 0 and main([*argv, "--method", "actual"]) == 0
    assert len(list(layout.media_dir(layout.job_dir("exams")).glob("*.mp3"))) == 2


def test_an_emptied_topic_is_said_plainly(ran, capsys):
    assert main(["make", "--idea", "x", "--set", "idea="]) == 1 and ran == []
    assert "left the topic (idea) empty" in capsys.readouterr().out


def test_a_voice_nobody_uses_is_pointed_out(studio, capsys):
    assert main(["make", "--idea", "a dispute", *FAST, "--voice", "Q=prosecutor", "A=irish_f"]) == 0
    out = capsys.readouterr().out
    assert "nobody in the script is called Q, so that voice isn't used" in out
    assert '--voice "MR. HARRIS=prosecutor"' in out


def test_a_recording_off_its_pace_is_exit_code_2(studio, capsys):
    argv = ["make", "--idea", "a dispute", *FAST]
    assert main(argv) == 0
    (rec,) = layout.recordings_dir(layout.job_dir("dispute")).iterdir()
    result = layout.Take(rec).result
    result.write_text(json.dumps({**layout.read_json(result), "passed": False}), encoding="utf-8")
    capsys.readouterr()
    assert main(argv) == 2  # used again as it is, and still not on pace
    assert "Not on pace" in capsys.readouterr().out


def test_a_finished_job_can_be_run_again_from_its_own_job_file(studio, capsys):
    assert main(["make", "--idea", "a dispute", *FAST, "--set", "auto_retry=false"]) == 0
    saved = layout.job_dir("dispute") / layout.JOB_FILE
    assert load_job(saved).auto_retry is False
    lines = studio.lines
    assert main(["batch", str(saved)]) == 0 and (studio.scripts, studio.lines) == (1, lines)
    capsys.readouterr()
    assert main(["batch", str(saved), "--dry-run"]) == 0
    assert "already made, used again" in capsys.readouterr().out
    assert main(["batch", str(saved), "--dry-run", "--regenerate"]) == 0
    out = capsys.readouterr().out
    assert "would be written again" in out and "would be made again" in out
    assert (studio.scripts, studio.lines) == (1, lines)


def test_the_run_options_batch_had_are_unchanged(ran, job_file):
    """A job file without --set goes through as it is, its paths made whole."""
    job_file.write_text("name: r\nvariants: [{script: mine.txt}]\n", encoding="utf-8")
    assert main(["batch", str(job_file), "--regenerate"]) == 0
    (run,) = ran
    job = parse_job(job_file.read_text("utf-8"))
    job.variants[0].script = str(Path("mine.txt").resolve())
    assert run.job == job and run.regenerate
    assert run.log is cli._say and not hasattr(run, "events")


def test_a_recording_0_17_made_from_an_rtf_doesnt_break_its_job(studio, tmp_path, monkeypatch,
                                                                capsys):  # fmt: skip
    """0.17.0 copied the file's codes into the recording's own script.txt."""
    import steno_dictation.jobs as jobs

    words = "Where were you on the night of the fire?"
    job = "name: old\nasr: false\nmp3: false\nvariants: [{{script: '{}', wpm: 180}}]\n"
    (rtf := tmp_path / "exam.rtf").write_text("{\\rtf1\n" + f"Q. {words}\n}}", encoding="utf-8")
    with monkeypatch.context() as m:
        m.setattr(jobs, "_NOT_TEXT", ())
        out = jobs.run_job(jobs.parse_job(job.format(rtf)), log=lambda *_: None)
    assert main(["list", "scripts"]) == 0 and main(["list", "jobs"]) == 0
    (txt := tmp_path / "exam.txt").write_text(f"Q. {words}\n", encoding="utf-8")
    jobs.run_job(jobs.parse_job(job.format(txt)), log=lambda *_: None)
    script = next((out / "recordings").glob("*/script.txt"))
    assert script.read_text(encoding="utf-8") == f"Q. {words}\n"


def test_a_rented_gpus_only_copy_rents_without_being_told_but_still_asks(
    ran, tmp_path, monkeypatch, capsys
):
    from steno_dictation.commands import pipeline

    monkeypatch.setattr(pipeline, "runpod_only", lambda: True)
    asked = []
    monkeypatch.setattr(pipeline, "check_first", lambda *a: True)
    monkeypatch.setattr(pipeline, "may_rent", lambda job, *a, **k: asked.append(job.compute))
    assert main(["make", "--idea", IDEA, "--wpm", "180"]) == 1
    (job := tmp_path / "j.yaml").write_text("name: j\nidea: x\nvariants: [{wpm: 180}]\n")
    assert main(["batch", str(job)]) == 1
    assert asked == ["runpod", "runpod"] and ran == []  # the answer was no


# --- from the 2026-12-31 mutation sweep ----------------------------------------------------------
@pytest.fixture
def batch(tmp_path):
    """Write a job file and give it to ``steno batch`` with these options; its exit code."""

    def run(text: str, *argv) -> int:
        path = tmp_path / "job.yaml"
        path.write_text(text, encoding="utf-8")
        return main(["batch", str(path), *argv])

    return run


@pytest.fixture
def left(monkeypatch):
    """Runs that leave only their job file behind, as one stopped before its first script does."""
    import steno_dictation.jobs as jobs

    runs = []

    def run_job(job, out, *a, **kw):
        out.mkdir(parents=True, exist_ok=True)
        (out / layout.JOB_FILE).write_text(jobs.job_to_yaml(job), encoding="utf-8")
        runs.append(SimpleNamespace(job=job, out=out))

    monkeypatch.setattr(jobs, "run_job", run_job)
    return runs


# --- options that must reach the job -------------------------------------------------------------
@pytest.mark.parametrize(
    "typed, taken",
    [("''", ""), ('"null"', "null"), ("'007'", "007"), ("'40 hours!", "'40 hours!"),
     ("'tis the season", "'tis the season"), ("'", "'"), ("No. 5: #1", "No. 5: #1"),
     ('"Fire!" she said, "Run!"', '"Fire!" she said, "Run!"')],
)  # fmt: skip
def test_text_given_to_set_is_taken_as_typed_without_its_quotes(ran, typed, taken):
    assert main(["make", "--idea", IDEA, "--set", f"guidance={typed}"]) == 0
    assert ran[0].job.guidance == taken


def test_writer_and_counting_options_reach_the_job(ran):
    argv = ["make", "--idea", IDEA, "--temperature", "0.7", "--method", "syllabic"]
    assert main([*argv, "--think", "--llm-url", "http://127.0.0.1:5"]) == 0
    assert main([*argv[:-1], "actual"]) == 0 and main([*argv[:-1], "both"]) == 0
    job, actual, both = (r.job for r in ran)
    assert job.llm.think and job.llm.base_url == "http://127.0.0.1:5" and not actual.llm.think
    assert [t for _, t, _ in job.draft_index().values()] == [0.7]  # one script, not two
    assert (job.method, actual.method, both.method) == ("syllabic", "actual", "syllabic")
    assert [v.method for v in both.variants] == ["syllabic", "actual"]


def test_a_temperature_for_each_script_or_one_for_all(ran, capsys):
    argv = ["make", "--idea", IDEA, "--scripts"]
    assert main([*argv, "2", "--temperature", "0.5", "1"]) == 0
    assert main([*argv, "20", "--temperature", "0.5"]) == 0
    assert [t for _, t, _ in ran[0].job.draft_index().values()] == [0.5, 1]
    assert [t for _, t, _ in ran[1].job.draft_index().values()] == [0.5] * 20
    for more, said in (
        (["2", "--temperature", "0.5", "1", "2"], "3 numbers for 2 scripts"),
        (["0", "--temperature", "0.5"], "--scripts: 0 isn't between 1 and 20"),
    ):
        assert main([*argv, *more]) == 1 and said in capsys.readouterr().out


def test_how_often_a_word_must_appear_goes_from_1_to_5(ran, capsys):
    assert main(["make", "--idea", IDEA, "--include", "smoke:1", "ash:5"]) == 0
    assert [(k.term, k.min) for k in ran[0].job.include] == [("smoke", 1), ("ash", 5)]
    assert main(["make", "--idea", IDEA, "--include", "smoke:0"]) == 1
    assert main(["make", "--idea", IDEA, "--include", "smoke:"]) == 1
    out = capsys.readouterr().out
    assert "1 to 5 times, not 0" in out and "--include: 'smoke:': Use letters only" in out


def test_your_own_file_comes_before_a_built_in_passage_of_that_name(ran, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["make", "--script", "qa_testimony"]) == 0
    (tmp_path / "qa_testimony").write_text(SCRIPT, encoding="utf-8")
    assert main(["make", "--script", "qa_testimony"]) == 0
    built_in, own = (r.job.variants[0].script for r in ran)
    assert built_in.endswith("qa_testimony.txt") and own == str(tmp_path / "qa_testimony")


def test_a_job_is_named_after_its_first_script_or_source(ran, tmp_path):
    for name in ("harbor.txt", "bakery.txt"):
        (tmp_path / name).write_text(SCRIPT, encoding="utf-8")
    files = [str(tmp_path / n) for n in ("harbor.txt", "bakery.txt")]
    assert main(["make", "--script", *files]) == 0
    assert main(["make", "--source", *reversed(files)]) == 0
    assert [r.job.name for r in ran] == ["harbor", "bakery"]


def test_a_saved_job_file_keeps_its_letters_readable(tmp_path):
    saved = tmp_path / "j.yaml"
    assert main(["make", "--idea", "Señor Núñez's café fire", "--save-job", str(saved)]) == 0
    assert "Señor Núñez's café fire" in saved.read_text(encoding="utf-8")


# --- what is said before a run -------------------------------------------------------------------
def test_a_problem_says_which_command_fixes_it(ran, monkeypatch, capsys):
    import steno_dictation.service.recommend as rec

    argv = ["make", "--idea", IDEA]
    assert main(argv) == 0
    assert "steno setup" not in capsys.readouterr().out
    with monkeypatch.context() as m:
        m.setattr(rec, "engine_installed", lambda spec: False)
        assert main(argv) == 1
    out = capsys.readouterr().out
    assert "(Set up is `steno setup` on the command line.)" in out and "steno keys" not in out
    assert main([*argv, "--llm-provider", "anthropic"]) == 1
    out = capsys.readouterr().out
    assert "steno keys set anthropic" in out and "steno setup" not in out


def test_only_a_recording_that_reads_less_of_its_script_may_miss_the_words(ran, batch, capsys):
    argv = ["make", "--idea", IDEA, "--include", "smoke", "--wpm", "225"]
    assert main([*argv, "220"]) == 0  # near enough the whole script
    assert "first part" not in capsys.readouterr().out
    assert main([*argv, "200", "180"]) == 0
    assert "qa-5min-200wpm, qa-5min-180wpm: read only the first part" in capsys.readouterr().out


def test_a_picked_voice_is_looked_up_in_the_engine_that_uses_it(ran, batch, capsys):
    job = "name: v\nidea: a fire\nvariants: [{{wpm: 180, engine: kokoro{}}}, {{wpm: 200{}}}]\n"
    af, nobody = ", voices: {A: af_heart}", ", voices: {A: zorro}"
    assert batch(job.format(af, ", voices: {A: irish_f}"), "--dry-run") == 0
    capsys.readouterr()
    assert batch(job.format("", nobody), "--dry-run") == 1  # the first has none picked
    said = "no voice called 'zorro'. `steno voices --engine qwen3tts`"
    assert capsys.readouterr().out.count(said) == 1
    assert batch(job.format("", af), "--dry-run") == 1  # kokoro's, not this engine's
    assert "no voice called 'af_heart'" in capsys.readouterr().out


OWN = """name: own
idea: a harbor fire
drafts: [{name: qa, minutes: 2, wpm: 200}]
variants:
- {draft: qa, name: qa}
- {script: 'SCRIPT', wpm: 190}
- {minutes: 2, wpm: 180, method: both}
- {minutes: 2, wpm: 160, category: literary}
"""


def test_a_dry_run_lists_each_script_it_would_write_once(ran, batch, tmp_path, capsys):
    (tmp_path / "mine.txt").write_text(SCRIPT, encoding="utf-8")
    job = OWN.replace("SCRIPT", str(tmp_path / "mine.txt"))

    def scripts() -> dict[str, str]:
        assert batch(job, "--dry-run") == 0
        out = capsys.readouterr().out.split("Scripts (writer: ollama, its usual model):\n")[1]
        lines = out.split("Recordings (")[0].splitlines()
        found = {ln.split(":")[0].strip(): ln for ln in lines}
        assert len(found) == len(lines)
        return found

    found = scripts()  # one for the set, one for the pair, one for the last; none for the file
    assert list(found) == ["qa", "qa-2min-180wpm", "literary-2min-160wpm"]
    assert all(ln.endswith("to write") for ln in found.values())
    assert "2 speakers" in found["qa"] and "speakers" not in found["literary-2min-160wpm"]

    # one that's there is used; a copy left by a recording of a script file is not this job's own
    own, copy = (layout.Take(layout.recording_dir(layout.job_dir("own"), n))
                 for n in ("qa-2min-180wpm", "literary-2min-160wpm"))  # fmt: skip
    for files in (own, copy):
        files.details.mkdir(parents=True)
        files.script.write_text(SCRIPT, encoding="utf-8")
    from steno_dictation.jobs import _script_hash

    copy.copied.write_text(json.dumps({"text": _script_hash(SCRIPT)}), encoding="utf-8")
    found = scripts()
    assert found["qa-2min-180wpm"].endswith("already written, used as it is")
    assert found["literary-2min-160wpm"].endswith("to write")


def test_a_dry_run_says_what_the_job_is_about_and_what_it_leaves_out(ran, tmp_path, capsys):
    argv = ["make", "--idea", IDEA, "--dry-run", "--llm-model", "gemma4:26b"]
    assert main(argv) == 0
    out = capsys.readouterr().out
    assert f"About: {IDEA}" in out and "(writer: ollama, gemma4:26b)" in out
    assert "on this computer" in out and "Sources" not in out and "--surprise" not in out
    assert main([*argv, "--scripts-only"]) == 0
    out = capsys.readouterr().out
    assert "Recordings: none in this run" in out and "to make" not in out

    assert main(["make", "--source", "The store closed at nine.", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "Sources: 1" in out and "About" not in out
    (tmp_path / "mine.txt").write_text(SCRIPT, encoding="utf-8")
    assert main(["make", "--script", str(tmp_path / "mine.txt"), "--dry-run"]) == 0
    assert "Scripts" not in capsys.readouterr().out
    assert main(["make", "--surprise", "--dry-run"]) == 0
    assert "--surprise picks another topic each time" in capsys.readouterr().out


def test_a_dry_run_says_why_a_recording_would_be_made_again(studio, tmp_path, capsys):
    f = tmp_path / "exam.txt"
    text = "Q. Where were you all evening?\nA. At home, with my sister.\n" * 6
    f.write_text(text, encoding="utf-8")
    argv = ["make", "--script", str(f), "--name", "x", "--no-asr", "--wpm", "180", "--method",
            "actual"]  # fmt: skip
    assert main(argv) == 0
    saved = str(layout.job_dir("x") / layout.JOB_FILE)
    lines = studio.lines

    def state(*more) -> str:
        capsys.readouterr()
        assert main(["batch", saved, *more, "--dry-run"]) == 0
        (line,) = [ln for ln in capsys.readouterr().out.splitlines() if "180 WPM" in ln]
        return line.split(": ")[-1]

    assert state() == "already made, used again"
    assert state("--set", "seed=8") == "already made, would be made again (its settings changed)"
    for word in ("aunt", "boss", "cousin", "doctor", "editor", "father"):
        f.write_text(text.replace("sister", word), encoding="utf-8")
        assert state() == "already made, would be made again (its script changed)"
    f.write_text(text, encoding="utf-8")
    (rec,) = layout.recordings_dir(layout.job_dir("x")).iterdir()
    layout.Take(rec).wav.unlink()
    assert state() == "to make" and studio.lines == lines


def test_a_recording_counted_both_ways_is_known_by_its_own_count(studio, tmp_path, capsys):
    f = tmp_path / "exam.txt"
    f.write_text("Q. Where were you all evening?\nA. At home, with my sister.\n" * 6, "utf-8")
    argv = ["make", "--script", str(f), "--no-asr", "--wpm", "180", "--method", "both"]
    assert main(argv) == 0
    capsys.readouterr()
    assert main([*argv, "--dry-run"]) == 0
    lines = [ln for ln in capsys.readouterr().out.splitlines() if "180 WPM" in ln]
    assert ["(NCRA)" in ln for ln in lines] == [True, False] and "(actual words)" in lines[1]
    assert all(ln.endswith("already made, used again") for ln in lines)


# --- renting -------------------------------------------------------------------------------------
@pytest.mark.parametrize("limit, said", [(25, "(limit $25)"), (0, "(no limit)")])
def test_the_question_before_renting_says_what_was_spent_and_the_limit(
    ran, rental, monkeypatch, capsys, limit, said
):
    from steno_dictation.service import runpod, spend

    choices = {**runpod.choices(None), "monthly_limit": limit}
    monkeypatch.setattr(spend, "saved_choices", lambda: choices)
    monkeypatch.setattr(spend, "month_spent", lambda: 3.5)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    assert main(["make", "--idea", IDEA, "--compute", "runpod"]) == 1 and ran == []
    assert f"Spent this month: $3.50 {said}." in capsys.readouterr().out


def test_the_price_counts_the_syllables_of_your_own_script(ran, rental, tmp_path, monkeypatch):
    """600 words of one syllable are 429 as NCRA counts: 2.1 minutes at 200 WPM, not 3."""
    f = tmp_path / "short.txt"
    f.write_text("Q. Where did the man go?\nA. Back to the old barn.\n" * 60, encoding="utf-8")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    argv = ["make", "--script", str(f), "--wpm", "200", "--compute", "runpod"]
    assert main(argv) == 1 and ran == []
    assert rental.minutes == [pytest.approx(600 / 1.4 / 200, rel=0.03)]


def test_nobody_is_asked_to_rent_for_what_this_computer_makes(studio, rental, monkeypatch, capsys):
    import steno_dictation.jobs as jobs

    argv = ["make", "--idea", "a dispute", *FAST]
    assert main(argv) == 0
    runs = []
    monkeypatch.setattr(jobs, "run_job", lambda *a, **kw: runs.append(kw["rent"]))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    argv += ["--compute", "runpod"]
    main([*argv, "--video"])  # only the video is left
    assert runs == [False] and rental.minutes == []
    # its speech check is still to do (the run was stopped there): on the rented GPU
    (rec,) = layout.recordings_dir(layout.job_dir("dispute")).iterdir()
    state = layout.Take(rec).render
    state.write_text(
        state.read_text("utf-8").replace('"checked": true', '"checked": false'), "utf-8"
    )
    assert main([a for a in argv if a != "--no-asr"]) == 1
    assert "Add --yes" in capsys.readouterr().out and runs == [False]


# --- which folder --------------------------------------------------------------------------------
@pytest.mark.parametrize("folder", ["Documents", "zebra/Documents"])
def test_no_folder_of_the_persons_own_is_rearranged_wherever_it_is(ran, tmp_path, capsys, folder):
    (tmp_path / folder / "homework").mkdir(parents=True)
    assert main(["make", "--idea", IDEA, "--out", str(tmp_path / folder)]) == 1 and ran == []
    assert "has other files in it" in capsys.readouterr().out


def test_a_stopped_jobs_folder_goes_only_to_the_same_job(left, capsys):
    """No script says yet what it's about: the job file does."""
    argv = ["make", "--idea", "fire at the mill"]
    assert main(argv) == 0
    assert "continues the job" not in capsys.readouterr().out
    assert main(argv) == 0 and left[1].out == left[0].out
    assert "continues the job that's there" in (out := capsys.readouterr().out)
    assert "--regenerate" in out and "is there already" not in out
    for idea in ("fire at the mill?", "Fire at the mill"):  # before and after it in order
        assert main(["make", "--idea", idea]) == 0
    assert len({r.out for r in left}) == 3
    for first, then in (("actual", "syllabic"), ("syllabic", "actual")):
        named = [*argv, "--name", f"{first} first", "--method"]
        assert main([*named, first]) == 0
        capsys.readouterr()
        assert main([*named, first]) == 0
        assert "continues the job that's there" in capsys.readouterr().out
        assert main([*named, then]) == 1
        assert "a different way of counting words" in capsys.readouterr().out


def test_a_folder_given_with_out_is_called_that(left, tmp_path, capsys):
    argv = ["make", "--out", str(tmp_path / "mine"), "--idea"]
    assert main([*argv, "a fire"]) == 0 and main([*argv, "a theft"]) == 1
    out = capsys.readouterr().out
    assert f"The folder {tmp_path / 'mine'} is there already" in out and "another --out" in out
    assert "--name" not in out


def test_script_files_with_the_same_names_are_never_mixed_up(left, tmp_path, capsys):
    a, b = (tmp_path / d / "exam.txt" for d in "ab")
    for f in (a, b):
        f.parent.mkdir()
        f.write_text(SCRIPT, encoding="utf-8")
    cases = [([a], [b, a]), ([b], [a, b]), ([a, b], [b, a]), ([a], [b])]
    for n, (first, then) in enumerate(cases):
        argv = ["make", "--name", f"job {n}", "--script"]
        assert main([*argv, *map(str, first)]) == 0
        capsys.readouterr()
        assert main([*argv, *map(str, first), "--wpm", "225", "180"]) == 0  # one speed more
        out = capsys.readouterr().out
        assert "continues the job" in out and "--regenerate" not in out  # no script was written
        assert main([*argv, *map(str, then)]) == 1, n
        assert "a different script file" in capsys.readouterr().out


def test_the_same_seed_goes_on_and_another_writer_doesnt(studio, capsys):
    argv = ["make", "--idea", "a dispute", "--scripts", "2", "--scripts-only", *FAST]
    assert main([*argv, "--seed", "4"]) == 0 and studio.scripts == 2
    assert main([*argv, "--seed", "4"]) == 0 and studio.scripts == 2  # both are there
    named = [*argv, "--name", "dispute", "--llm-provider"]
    for provider in ("openai", "anthropic"):
        capsys.readouterr()
        assert main([*named, provider]) == 1
        assert "with a different writer" in capsys.readouterr().out
    assert studio.scripts == 2


def test_a_source_file_is_the_same_however_its_path_is_written(studio, tmp_path, monkeypatch,
                                                               capsys):  # fmt: skip
    (tmp_path / "article.txt").write_text("A bridge closed on Monday.", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert main(["make", "--source", "article.txt", "--scripts-only", *FAST]) == 0
    saved = layout.job_dir("article") / layout.JOB_FILE
    data = yaml.safe_load(saved.read_text(encoding="utf-8"))
    assert data["sources"][0]["file"] == str(tmp_path / "article.txt")
    data["sources"] = [{"file": "article.txt"}]
    (tmp_path / "j.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    capsys.readouterr()
    assert main(["batch", "j.yaml", "--dry-run"]) == 0
    assert "warning" not in capsys.readouterr().out


def test_a_recordings_own_script_from_another_job_isnt_recorded(studio, batch, capsys):
    job = "name: w\nidea: a {}\nasr: false\nvariants: [{{wpm: 180, minutes: 0.5}}]\n"
    assert batch(job.format("fire"), "--scripts-only") == 0 and studio.scripts == 1
    capsys.readouterr()
    assert batch(job.format("fire"), "--dry-run") == 0
    assert "warning" not in capsys.readouterr().out
    assert batch(job.format("fire"), "--set", "guidance=sad", "--dry-run") == 0
    assert "written with a different guidance, and are used" in capsys.readouterr().out
    assert batch(job.format("ship")) == 1
    assert "written with a different topic" in capsys.readouterr().out
    own = ["--set", "variants=[{wpm: 180, minutes: 0.5}]", "drafts=[]", "asr=false"]
    assert main(["make", "--name", "w", "--idea", "a fire", "--dry-run", *own]) == 0
    assert main(["make", "--name", "w", "--idea", "a ship", *own]) == 1
    assert "with a different script." in capsys.readouterr().out and studio.scripts == 1


def test_scripts_can_be_written_beside_finished_recordings_with_other_voices(studio, capsys):
    argv = ["make", "--idea", "a dispute", *FAST]
    assert main([*argv, "--voice", "A=irish_f"]) == 0
    before = studio.lines
    assert main([*argv, "--scripts-only"]) == 0 and studio.lines == before


def test_a_job_file_is_kept_aside_only_when_something_is_left_out(left, tmp_path):
    argv = ["make", "--idea", "a dispute"]

    def kept() -> int:
        return len(list((layout.job_dir("dispute") / layout.LOGS).glob("job-*.yaml")))

    assert main([*argv, "--scripts", "2"]) == 0
    logs = layout.job_dir("dispute") / layout.LOGS
    logs.mkdir()  # as every real run leaves it
    assert main([*argv, "--scripts", "2"]) == 0 and kept() == 0  # the same
    assert main([*argv, "--scripts", "2", "--wpm", "225", "180"]) == 0 and kept() == 0  # more
    assert main([*argv, "--scripts", "3", "--wpm", "225", "180"]) == 0 and kept() == 0
    assert main([*argv, "--scripts", "2", "--wpm", "225", "180"]) == 0 and kept() == 1
    (old,) = logs.glob("job-*.yaml")
    assert len(load_job(old).draft_index()) == 3 and len({r.out for r in left}) == 1


# --- steno settings ------------------------------------------------------------------------------
def test_settings_are_found_by_their_last_name_or_a_part_of_it(capsys):
    assert main(["settings", "seed", "--json"]) == 0
    found = [r["name"] for r in json.loads(capsys.readouterr().out)]
    assert found == ["seed", "drafts.seed", "variants.seed"]
    assert main(["settings", "noise"]) == 0
    assert "variants.noise_dbfs: a number, -80 to -30 (default: none)" in capsys.readouterr().out


def test_settings_fit_a_narrow_window_under_one_heading_each(monkeypatch, capsys):
    from steno_dictation.commands.pipeline import _SECTIONS

    monkeypatch.setenv("COLUMNS", "60")
    assert main(["settings"]) == 0
    out = capsys.readouterr().out
    assert max(map(len, out.splitlines())) < 60  # a full line would wrap onto an empty one
    once = " ".join(out.split())
    assert all(once.count(text) == 1 for text in _SECTIONS.values())
    assert not out.startswith("\n") and out.count("\n\n") == len(_SECTIONS) - 1


def test_every_recordings_own_script_is_checked_not_just_the_first(studio, batch, capsys):
    """In a job with a set of scripts too, whose recording comes first."""
    job = ("name: w\nidea: a fire\nasr: false\ndrafts: [{{name: qa, minutes: 0.5, wpm: 180}}]\n"
           "variants: [{{draft: qa}}, {{wpm: 180, minutes: 0.5, temperature: {}}}]\n")  # fmt: skip
    assert batch(job.format(0.9), "--scripts-only") == 0
    capsys.readouterr()
    assert batch(job.format(0.5), "--dry-run") == 0
    assert "written with a different temperature" in capsys.readouterr().out


def test_the_end_names_every_recording_that_was_made(studio, capsys):
    argv = ["make", "--idea", "a dispute", "--no-asr", "--minutes", "0.5", "--speakers", "2"]
    assert main([*argv, "--wpm", "180"]) == 0
    assert "Finished: 1 recording, with the answer key, in " in capsys.readouterr().out
    assert main([*argv, "--wpm", "180", "150"]) == 0
    out = capsys.readouterr().out.split("Finished: ")[1]
    assert out.startswith("2 recordings, with the answer keys, in ")
    names = [layout.Take(f).media_name
             for f in layout.recordings_dir(layout.job_dir("dispute")).iterdir()]  # fmt: skip
    assert len(names) == 2 and all(f"\n  {n}\n" in out for n in names)


@pytest.mark.parametrize("command", ["make", "batch"])
def test_out_names_a_folder_not_a_file(ran, tmp_path, job_file, capsys, command):
    mine = tmp_path / "fire.txt"
    mine.write_text("my notes", encoding="utf-8")
    argv = ["make", "--idea", IDEA] if command == "make" else ["batch", str(job_file)]
    assert main([*argv, "--out", str(mine)]) == 1 and ran == []
    assert "is a file" in "".join(capsys.readouterr())
    assert mine.read_text(encoding="utf-8") == "my notes"


# --- from the sweep before 0.19.0 ----------------------------------------------------------------
@pytest.mark.parametrize("more", [[], ["--set", "seed=2"]])
@pytest.mark.parametrize("encoding", ["utf-8", "utf-16", "cp1252"])
def test_batch_keeps_whole_paths_and_reads_any_windows_text(ran, tmp_path, monkeypatch, encoding,
                                                            more):  # fmt: skip
    """The job saved with the recordings only worked from the folder it was run in."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "exam.txt").write_text(SCRIPT, encoding="utf-8")
    (tmp_path / "notes.txt").write_text("A fire at a café.", encoding="utf-8")
    (tmp_path / "week3.yaml").write_text(
        "name: week3\nidea: a café\nsources: [{file: notes.txt}]\n"
        "variants: [{script: exam.txt, wpm: 180}]\n",
        encoding=encoding,
    )
    assert main(["batch", "week3.yaml", *more]) == 0
    (run,) = ran
    assert run.job.idea == "a café"
    assert run.job.variants[0].script == str(tmp_path / "exam.txt")
    assert run.job.sources[0].file == str(tmp_path / "notes.txt")


def test_a_source_that_cant_be_read_is_said_plainly(tmp_path, monkeypatch, capsys):
    import steno_dictation.generate.sources as sources

    def held(item):
        raise PermissionError(13, "in use")

    monkeypatch.setattr(sources, "load_source", held)
    assert main(["source", "x.txt"]) == 1
    assert "Traceback" not in capsys.readouterr().out
