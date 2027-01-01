from pathlib import Path

import pytest
import yaml

from steno_dictation.jobs import JobError, cast_voices, parse_job, settings_schema
from steno_dictation.pipeline.script import parse_script

JOB = """
name: test
idea: a burglary trial
include:
  - term: blood spatter
    min: 2
  - trajectory
exclude: [murder]
variants:
  - {category: qa, minutes: 10, wpm: 200, speakers: 4}
  - {category: literary, minutes: 3, wpm: 180}
"""


def test_parse_job_shapes_and_defaults():
    job = parse_job(JOB)
    assert job.include[0].term == "blood spatter" and job.include[0].min == 2
    assert job.include[1].term == "trajectory" and job.include[1].min == 3  # the default
    assert job.exclude[0].term == "murder"
    assert job.engine == "qwen3tts" and job.llm.provider == "ollama"
    assert [v.label() for v in job.variants] == ["qa-10min-200wpm", "literary-3min-180wpm"]


@pytest.mark.parametrize(
    "bad, msg",
    [
        ("name: x\nidea: y\nvariants: [{categry: qa}]", "unknown setting"),
        ("name: x\nidea: y\nvariants: [{category: poem}]", "not one of"),
        ("name: x\nidea: y\nvariants: [{wpm: 900}]", "outside"),
        ("name: x\nvariants: [{category: qa}]", "needs a 'script'"),
        ("name: x\nidea: y\nvariants: []", "at least one"),
    ],
)
def test_parse_job_rejects_mistakes(bad, msg):
    with pytest.raises(JobError, match=msg):
        parse_job(bad)


@pytest.mark.parametrize("extra, msg", [
    ("note: sk-ant-api03-" + "x" * 40, "API key"),  # a key's value, anywhere
    ("llm: {api_key: abc}", "credential"),  # a key's setting name
])  # fmt: skip
def test_job_files_refuse_credentials(extra, msg):
    with pytest.raises(JobError, match=msg):
        parse_job("idea: y\nvariants: [{}]\n" + extra)


def test_settings_schema_has_help_and_ranges():
    from steno_dictation.jobs import Variant

    wpm = next(f for f in settings_schema(Variant) if f["name"] == "wpm")
    assert wpm["lo"] == 60 and wpm["hi"] == 350 and wpm["help"]


def test_cast_voices_by_role_and_title():
    script = parse_script(
        "THE COURT: Proceed.\nBY MR. HARRIS:\nQ. Your name?\nA. Ann.\n"
        "MS. OKAFOR: Objection.\nMR. LEE: Join.\nTHE WITNESS: Sorry.\n"
    )
    v = cast_voices(script, "qwen3tts", {})
    assert v["MR. HARRIS"] == "prosecutor" and v["THE COURT"] == "judge"
    assert v["A"] == "witness" and v["THE WITNESS"] == "witness"
    assert v["MS. OKAFOR"] == "defense" and v["MR. LEE"] not in ("prosecutor", "judge")
    assert cast_voices(script, "qwen3tts", {"A": "irish_f"})["A"] == "irish_f"


@pytest.mark.parametrize(
    "name", ["blood_spatter.yaml", "from_source.yaml", "drafts.yaml", "demo_qa.yaml",
             "demo_literary.yaml"],
)  # fmt: skip
def test_example_jobs_parse(name):
    from steno_dictation.jobs import load_job

    job = load_job(Path(__file__).parents[1] / "examples" / "jobs" / name)
    assert job.variants or job.drafts


DRAFTS = """
name: d
idea: a warehouse fire
drafts:
  - {name: qa, category: qa, minutes: 2, wpm: 200, speakers: 3, count: 3}
  - {name: lit, category: literary, minutes: 1, wpm: 180, temperatures: [0.5, 1.3]}
variants:
  - {draft: qa, wpm: 225}
  - {draft: lit-2, wpm: 160, minutes: 0.5, name: short-lit}
"""


def test_drafts_spread_temperatures_and_expand_variants():
    job = parse_job(DRAFTS)
    idx = job.draft_index()
    assert [(n, t) for n, (_, t, _) in idx.items()] == [
        ("qa-1", 0.6), ("qa-2", 0.9), ("qa-3", 1.2), ("lit-1", 0.5), ("lit-2", 1.3)
    ]  # fmt: skip
    assert [v.label() for v in job.variants] == ["qa-1-225wpm", "qa-2-225wpm", "qa-3-225wpm",
                                                 "short-lit"]  # fmt: skip
    assert all(v.category == "qa" and v.speakers == 3 for v in job.variants[:3])
    assert job.variants[3].category == "literary" and job.variants[3].draft == "lit-2"


@pytest.mark.parametrize(
    "bad, msg",
    [
        ("idea: y\ndrafts: [{name: a, count: 3, temperatures: [0.5, 1]}]", "one per draft"),
        ("idea: y\ndrafts: [{name: a}]\nvariants: [{draft: b}]", "no draft named 'b'"),
        ("idea: y\ndrafts: [{category: qa}]", "give it a 'name'"),
        ("drafts: [{name: a}]", "need the job's 'idea'"),
        ("idea: y\ndrafts: [{name: a, temperatures: [3]}]", "0 to 2"),
        ("idea: y\ndrafts: [{name: a}]\nvariants: [{draft: a, script: x.txt}]", "not both"),
    ],
)
def test_drafts_reject_mistakes(bad, msg):
    with pytest.raises(JobError, match=msg):
        parse_job(bad)


def test_run_job_writes_drafts_at_their_temperatures(tmp_path, monkeypatch):
    import steno_dictation.llm as llm_mod
    from steno_dictation.jobs import run_job

    temps, plans = [], []

    class Fake:
        name, model, local = "fake", "fake-1", True

        def chat(self, messages, *, schema=None, temperature=0.8, **kw):
            import json

            from steno_dictation.llm import ChatResult

            if schema is not None:
                plans.append(messages[-1]["content"])
                plan = {"title": f"T{temperature}", "topic": "t", "beats": ["a"]}
                return ChatResult(json.dumps(plan), "f")
            temps.append(temperature)
            return ChatResult("The keeper climbed the stairs at dusk. " * 12, "f")

        def unload(self):
            pass

    monkeypatch.setattr(llm_mod, "get_llm", lambda *a, **k: Fake())
    job = parse_job(
        "name: d\nidea: lighthouses\ndrafts:\n"
        "  - {name: lit, category: literary, minutes: 0.5, wpm: 180, count: 2}\n"
    )
    out = run_job(job, tmp_path, scripts_only=True, log=lambda s: None)
    assert sorted(set(temps)) == [0.6, 1.2]
    assert "Other drafts" not in plans[0] and "- T0.48" in plans[1]  # draft 2 sees draft 1
    index = (out / "scripts" / "index.md").read_text(encoding="utf-8")
    assert "lit-1" in index and "temperature 1.2" in index and "not checked" in index
    lit2 = out / "scripts" / "lit-2"
    assert (lit2 / "script.txt").exists() and (lit2 / "writer-log.json").exists()
    # requested 2026-10-23: are the inputs saved? Each script says what it was written from.
    made = yaml.safe_load((lit2 / "made-from.yaml").read_text(encoding="utf-8"))
    assert made["idea"] == "lighthouses" and made["kind"] == "literary"
    assert made["temperature"] == 1.2 and made["writer"]["provider"] == "ollama"
    assert made["instructions"] == "(the standard ones)"


def test_no_recording_starts_from_a_script_missing_a_required_word(tmp_path, monkeypatch):
    import steno_dictation.tts as tts_mod
    from steno_dictation.jobs import run_job, word_rule_problems

    job = parse_job("name: w\nidea: x\ninclude: [{term: cranium, min: 1}]\nexclude: [murder]\n"
                    "drafts: [{name: qa, category: qa, count: 2}]\n"
                    "variants: [{draft: qa, wpm: 225}]\n")  # fmt: skip
    for name, text in (("qa-1", "Q. Was it the cranium?\nA. Yes.\n"),
                       ("qa-2", "Q. Was it murder?\nA. No.\n")):  # fmt: skip
        (tmp_path / "scripts" / name).mkdir(parents=True)
        (tmp_path / "scripts" / name / "script.txt").write_text(text, encoding="utf-8")
    problems = dict(word_rule_problems(job, tmp_path))
    assert list(problems) == ["qa-2-225wpm"]
    assert "missing 'cranium'" in problems["qa-2-225wpm"] and "murder" in problems["qa-2-225wpm"]

    def no_tts(*a, **k):
        raise AssertionError("no voice should load")

    monkeypatch.setattr(tts_mod, "get_provider", no_tts)
    with pytest.raises(JobError, match="No recordings made.*qa-2-225wpm.*cranium"):
        run_job(job, tmp_path, log=lambda s: None)


def test_a_run_fills_the_job_folder_layout(tmp_path, monkeypatch):
    """Requested 2026-10-23: subfolders keep a job's folder organized, and the files people
    use are named after the recording. A folder from an earlier version is converted first."""
    import json

    import numpy as np

    import steno_dictation.tts as tts_mod
    from steno_dictation.jobs import run_job
    from steno_dictation.layout import Take
    from steno_dictation.tts.base import SynthesisResult

    pytest.importorskip("silero_vad")

    class FakeTTS:
        def synthesize_many(self, reqs):
            t = np.arange(int(0.8 * 24000)) / 24000
            tone = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
            return [SynthesisResult(tone, 24000) for _ in reqs]

    monkeypatch.setattr(tts_mod, "get_provider", lambda *a, **k: FakeTTS())
    job = parse_job("name: w\nidea: x\nasr: false\nmp3: false\nvideo: false\n"
                    "introductions: false\ndrafts: [{name: qa, category: qa, count: 2}]\n"
                    "variants: [{draft: qa-1, wpm: 180}]\n")  # fmt: skip
    draft = tmp_path / "scripts" / "qa-1"
    draft.mkdir(parents=True)
    (draft / "script.txt").write_text("Q. Where were you?\nA. At home all evening.\n" * 6,
                                      encoding="utf-8")  # fmt: skip
    (draft / "script.json").write_text(json.dumps({"caption": "State v. Doe"}), encoding="utf-8")
    (tmp_path / "scripts" / "qa-2").mkdir()
    (tmp_path / "scripts" / "qa-2" / "script.txt").write_text("Q. Hi?\nA. Hi.\n", encoding="utf-8")
    old = tmp_path / "qa-9-200wpm"  # made by an earlier version
    old.mkdir()
    (old / "take.wav").write_bytes(b"")
    run_job(job, tmp_path, log=lambda s: None)

    t = Take(tmp_path / "recordings" / "qa-1-180wpm")
    for f in (t.wav, t.answer_key, t.report, t.script, t.timeline, t.result, t.windows):
        assert f.exists(), f
    assert json.loads(t.meta.read_text(encoding="utf-8"))["caption"] == "State v. Doe"
    summary = (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert "`media/`" in summary and "180wpm Q&A 2-voice |" in summary
    # requested 2026-10-30: media in one folder, named by pace, kind, and voices
    assert t.answer_key == tmp_path / "media" / "180wpm Q&A 2-voice answer key.txt"
    assert not (t.folder / "qa-1-180wpm answer key.txt").exists()
    youtube = (tmp_path / "media" / "180wpm Q&A 2-voice youtube.txt").read_text(encoding="utf-8")
    assert youtube.startswith("Title:\n180 WPM Q&A Dictation") and "Case: State v. Doe" in youtube
    assert Take(tmp_path / "recordings" / "qa-9-200wpm").wav.exists()
    assert {p.name for p in tmp_path.iterdir()} >= {"job.yaml", "scripts", "recordings"}


class _Saving:
    """Two recordings (qa-1 "home", qa-2 "office") whose fake engine notes every line it says
    and the seed it was given, and can be told to fall over on a word."""

    def __init__(self, tmp_path, monkeypatch):
        import numpy as np

        import steno_dictation.pipeline.validate as validate_mod
        import steno_dictation.tts as tts_mod
        from steno_dictation.layout import Take
        from steno_dictation.tts.base import SynthesisResult

        pytest.importorskip("silero_vad")
        self.out, self.monkeypatch, self.validate = tmp_path, monkeypatch, validate_mod
        self.said, self.seeds, self.fail_on, self.warnings = [], [], None, []
        saving = self

        class FakeTTS:
            seed = 0

            def synthesize_many(self, reqs):
                saving.seeds.append(self.seed)
                if saving.fail_on and any(saving.fail_on in r[0] for r in reqs):
                    raise RuntimeError("engine fell over")
                saving.said += [r[0] for r in reqs]
                t = np.arange(int(0.8 * 24000)) / 24000
                tone = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
                return [SynthesisResult(tone, 24000) for _ in reqs]

        monkeypatch.setattr(tts_mod, "get_provider", lambda *a, **k: FakeTTS())
        self.job = parse_job(
            "name: w\nidea: x\nasr: true\nmp3: false\nvideo: false\n"
            "introductions: false\ndrafts: [{name: qa, category: qa, count: 2}]\n"
            "variants: [{draft: qa-1, wpm: 180}, {draft: qa-2, wpm: 180}]\n"
        )
        for k, words in ((1, "home all evening"), (2, "the office downtown")):
            self.write_script(k, f"Q. Where were you?\nA. At {words}.\n" * 6)
        self.first, self.second = (Take(tmp_path / "recordings" / f"qa-{k}-180wpm") for k in (1, 2))
        self.check_offline()

    def write_script(self, k, text):
        d = self.out / "scripts" / f"qa-{k}"
        d.mkdir(parents=True, exist_ok=True)
        (d / "script.txt").write_text(text, encoding="utf-8")

    def check_offline(self):
        def no_asr(take):
            raise OSError("We couldn't connect to 'https://huggingface.co' to load this model")

        self.monkeypatch.setattr(self.validate, "asr_validate", no_asr)

    def check_works(self):
        self.monkeypatch.setattr(self.validate, "asr_validate", _fake_asr)

    def run(self, **kw):
        from steno_dictation.jobs import run_job

        self.said, self.seeds, self.warnings = [], [], []
        run_job(
            self.job,
            self.out,
            log=lambda s: None,
            **kw,
            events=lambda kind, **d: kind == "warning" and self.warnings.append(d["text"]),
        )

    def render(self, take):
        import json

        return json.loads(take.render.read_text(encoding="utf-8"))


@pytest.fixture
def saving(tmp_path, monkeypatch):
    return _Saving(tmp_path, monkeypatch)


def test_a_failed_run_keeps_the_recordings_it_made(saving):
    """Requested 2026-11-01: a run that fails (or is stopped) keeps the recordings it made."""
    saving.fail_on = "office"  # the second recording fails
    with pytest.raises(RuntimeError, match="fell over"):
        saving.run()
    assert saving.first.wav.exists() and saving.first.answer_key.exists()
    assert not saving.render(saving.first)["checked"]
    assert not saving.second.render.exists()


def test_the_next_run_makes_only_the_missing_recording(saving):
    saving.fail_on = "office"
    with pytest.raises(RuntimeError):
        saving.run()
    saving.fail_on = None
    saving.run()
    assert saving.second.wav.exists()
    assert saving.said and not any("home" in line for line in saving.said)  # qa-1 was kept


def test_a_speech_check_that_cant_run_is_a_warning(saving):
    saving.run()
    assert len(saving.warnings) == 2 and "internet connection" in saving.warnings[0]
    assert saving.first.wav.exists() and not saving.render(saving.first)["checked"]


def test_saved_recordings_are_checked_later_without_being_made_again(saving):
    import json

    saving.run()  # recorded, but the check couldn't run
    saving.check_works()
    saving.run()
    assert saving.said == []  # nothing made again
    assert saving.render(saving.first)["checked"]
    assert json.loads(saving.first.result.read_text(encoding="utf-8"))["asr"]["wer"] == 0.05
    assert "| 95.0% |" in (saving.out / "summary.md").read_text(encoding="utf-8")  # heard right


def test_an_edited_script_is_recorded_again(saving):
    saving.check_works()
    saving.run()
    saving.write_script(1, "Q. Hi?\nA. Hello there.\n" * 6)
    saving.run()
    assert "Hello there." in saving.said
    assert not any("office" in line for line in saving.said)  # the unchanged one is kept


def test_making_recordings_again_gives_the_voices_a_new_seed_each_time(saving):
    """ "Make them again": a new voice seed per remake, or the engine would skip the same words.
    Ordinary runs use the job's seed, so they're repeatable."""
    from steno_dictation.jobs import REMAKE_SEED_STEP

    saving.check_works()
    saving.run()
    assert set(saving.seeds) == {0}
    saving.run(rerecord=True)
    assert saving.said and set(saving.seeds) == {REMAKE_SEED_STEP}
    assert saving.render(saving.first)["remakes"] == 1
    saving.run(rerecord=True)
    assert set(saving.seeds) == {2 * REMAKE_SEED_STEP}
    assert saving.render(saving.first)["remakes"] == 2


def test_a_job_error_reaches_the_user_as_written():
    from steno_dictation.errors import explain

    got = explain(JobError("Add an idea first."))
    assert got.message == "Add an idea first." and got.kind == "app"


def test_no_connection_is_found_under_a_wrapping_error():
    from steno_dictation.errors import explain

    try:
        raise ValueError("bad thing") from OSError("getaddrinfo failed")
    except ValueError as e:
        got = explain(e)
    assert got.kind == "offline" and "getaddrinfo" in got.details


def test_both_makes_an_ncra_and_an_actual_words_take_of_the_same_text():
    """Requested 2026-10-23: NCRA, actual words, or both (two takes, same text, paced
    differently)."""
    from steno_dictation.jobs import script_source

    job = parse_job("name: m\nidea: x\ndrafts: [{name: qa, category: qa, count: 2}]\n"
                    "variants:\n  - {draft: qa-1, wpm: 225, method: both}\n"
                    "  - {draft: qa-2, wpm: 200, method: actual}\n"
                    "  - {wpm: 180, method: both, minutes: 2}\n"
                    "  - {name: mine, wpm: 180, method: both, script: s.txt}\n")  # fmt: skip
    got = [(v.label(), v.method) for v in job.variants]
    assert got == [("qa-1-225wpm", "syllabic"), ("qa-1-225wpm-actual", "actual"),
                   ("qa-2-200wpm-actual", "actual"),
                   ("qa-2min-180wpm", "syllabic"), ("qa-2min-180wpm-actual", "actual"),
                   ("mine-ncra", "syllabic"), ("mine-actual", "actual")]  # fmt: skip
    out = Path("o")
    ncra, actual = job.variants[3], job.variants[4]  # a pair that writes its own script
    assert script_source(job, actual, out) == script_source(job, ncra, out)
    assert script_source(job, ncra, out).parent.name == "qa-2min-180wpm"


@pytest.mark.parametrize("bad, msg", [
    ("variants:\n  - {script: a.txt, name: t}\n  - {script: b.txt, name: t}\n", "same name"),
    ("variants: [{script: a.txt, method: words}]\n", "not one of"),
])  # fmt: skip
def test_a_take_name_or_count_method_that_wont_do_is_refused(bad, msg):
    with pytest.raises(JobError, match=msg):
        parse_job("name: m\n" + bad)


def test_a_both_pair_reads_one_text_at_two_paces(tmp_path, monkeypatch):
    import json

    import numpy as np

    import steno_dictation.tts as tts_mod
    from steno_dictation.jobs import run_job
    from steno_dictation.layout import Take
    from steno_dictation.tts.base import SynthesisResult

    pytest.importorskip("silero_vad")

    class FakeTTS:
        def synthesize_many(self, reqs):
            t = np.arange(int(0.8 * 24000)) / 24000
            tone = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
            return [SynthesisResult(tone, 24000) for _ in reqs]

    monkeypatch.setattr(tts_mod, "get_provider", lambda *a, **k: FakeTTS())
    script = tmp_path / "s.txt"
    script.write_text("Q. Did the investigator photograph the electrical panel?\n"
                      "A. Absolutely, immediately after extinguishment.\n" * 8,
                      encoding="utf-8")  # fmt: skip
    job = parse_job(
        f"name: w\nasr: false\nmp3: false\nvideo: false\n"
        f"variants: [{{script: '{script.as_posix()}', wpm: 200, method: both}}]\n"
    )
    run_job(job, tmp_path / "out", log=lambda s: None)
    rec = tmp_path / "out" / "recordings"
    results = {}
    first, second = (v.label() for v in job.variants)
    for name in (first, second):
        t = Take(rec / name)
        results[name] = json.loads(t.result.read_text(encoding="utf-8"))
        assert t.answer_key.read_text(encoding="utf-8") == Take(rec / first).answer_key \
            .read_text(encoding="utf-8")  # fmt: skip
    assert second == first + "-actual"
    ncra, actual = results[first], results[second]
    assert ncra["method"] == "syllabic" and actual["method"] == "actual"
    assert ncra["syllabic_words"] == actual["syllabic_words"] > actual["actual_words"]
    # long words: NCRA counts more "words", so the NCRA take runs longer (slower in real words)
    assert ncra["duration_s"] > actual["duration_s"]
    assert abs(actual["actual_words"] / actual["duration_s"] * 60 - 200) < 200 * 0.05
    summary = (tmp_path / "out" / "summary.md").read_text(encoding="utf-8")
    assert "Idea: (scripts supplied)" in summary
    assert "not checked" not in summary  # no AI-written script: no notice that it is one


GENDER_SCRIPT = ("THE COURT: Proceed.\nBY MR. HARRIS:\nQ. Your name?\nA. Marcus Bell.\n"
                 "MS. OKAFOR: Objection.\nTHE WITNESS: Sorry.\n")  # fmt: skip
GENDER_CAST = [{"designation": "A", "name": "Marcus Bell", "role": "driver", "gender": "male"},
               {"designation": "THE COURT", "name": "Judge Moreno", "role": "judge",
                "gender": "male"}]  # fmt: skip


def test_voices_match_the_gender_of_the_person_they_play():
    """Requested 2026-10-30: "We don't want a petite sounding woman saying her name is
    Marcus": the witness's gender (saved with the script) picks the voice."""
    from steno_dictation.pipeline.cast import gender_problems

    script = parse_script(GENDER_SCRIPT)
    v = cast_voices(script, "qwen3tts", {}, GENDER_CAST)
    assert v["A"] == v["THE WITNESS"] == "newyork_m"  # a man's voice, not the "witness" (F)
    assert v["MR. HARRIS"] == "prosecutor" and v["MS. OKAFOR"] == "defense"
    assert gender_problems(script, v, "qwen3tts", GENDER_CAST) == []
    assert cast_voices(script, "qwen3tts", {})["A"] == "witness"  # gender unknown: as before


def test_kokoro_voices_match_gender_too_one_voice_per_person():
    script = parse_script(GENDER_SCRIPT)
    k = cast_voices(script, "kokoro", {}, GENDER_CAST)
    assert k["A"].startswith("am_") and k["MS. OKAFOR"][1] == "f" and k["MR. HARRIS"][1] == "m"
    assert len(set(k.values())) == 4  # the witness has two labels


def test_a_hand_picked_voice_that_doesnt_fit_is_reported():
    """A run refuses to record it (test_a_run_refuses_voices_that_dont_match_the_people)."""
    from steno_dictation.pipeline.cast import gender_problems

    script = parse_script(GENDER_SCRIPT)
    bad = cast_voices(script, "qwen3tts", {"A": "irish_f"}, GENDER_CAST)
    assert gender_problems(script, bad, "qwen3tts", GENDER_CAST) == [
        "Marcus Bell (A) is a man, but voice irish_f is a woman's"]  # fmt: skip


def test_scripts_saved_before_genders_go_by_how_the_witness_is_addressed():
    from steno_dictation.pipeline.cast import speaker_genders

    old = parse_script("BY MR. HARRIS:\nQ. Thank you, Mr. Bell. Where were you?\nA. Home.\n")
    assert speaker_genders(old, [{"designation": "A", "name": "Marcus Bell"}]) == {
        "MR. HARRIS": "male", "A": "male"}  # fmt: skip


def test_a_run_refuses_voices_that_dont_match_the_people(tmp_path):
    import json

    from steno_dictation.jobs import run_job, voice_problems

    script = tmp_path / "s.txt"
    script.write_text("BY MR. HARRIS:\nQ. Mr. Bell, where were you?\nA. Home.\n", encoding="utf-8")
    (tmp_path / "script.json").write_text(json.dumps(
        {"cast": [{"designation": "A", "name": "Marcus Bell", "gender": "male"}]}))  # fmt: skip
    job = parse_job(f"name: g\nidea: x\nvoices: {{A: witness}}\n"
                    f"variants: [{{script: '{script.as_posix()}', wpm: 180}}]\n")  # fmt: skip
    problems = voice_problems(job, tmp_path)
    assert len(problems) == 1 and "Marcus Bell (A) is a man" in problems[0][1]
    with pytest.raises(JobError, match="doesn't match the person it plays"):
        run_job(job, tmp_path / "out", log=lambda s: None)


@pytest.mark.parametrize(
    "bad, msg",
    [
        ("idea: y\nvariants: [5]", r"job.variants\[0\]: expected a mapping"),
        ("idea: y\nsources: [{text: a, url: 'https://x.org'}]\nvariants: [{}]", "exactly one"),
        ("idea: y\ninclude: ['3 bullets']\nvariants: [{}]", "Numbers can't be keywords"),
        ("idea: y\nbriefs: {poem: x}\nvariants: [{}]", "unknown kind"),
        ("idea: y\ndrafts: [{name: a, count: 2}, {name: a-1}]", "two drafts have the same name"),
    ],
)
def test_parse_job_rejects_more_mistakes(bad, msg):
    with pytest.raises(JobError, match=msg):
        parse_job(bad)


def test_empty_entries_take_defaults_and_sources_have_a_shorthand():
    job = parse_job("idea: y\nvariants: [~, {noise_dbfs: ~, wpm: 200}]\nsources:\n"
                    "  - https://example.org/a\n  - notes.txt\n"
                    "  - a pasted paragraph\n")  # fmt: skip
    assert [v.label() for v in job.variants] == ["qa-5min-225wpm", "qa-5min-200wpm"]
    assert job.variants[1].noise_dbfs is None
    assert [(s.url, s.file, s.text) for s in job.sources] == [
        ("https://example.org/a", None, None), (None, "notes.txt", None),
        (None, None, "a pasted paragraph")]  # fmt: skip


def test_sources_are_saved_as_the_writer_sees_them(tmp_path):
    from steno_dictation.jobs import load_job_sources

    notes = tmp_path / "fire_marshal_notes.txt"
    notes.write_text("The panel was scorched.\nThe breaker had tripped.", encoding="utf-8")
    job = parse_job(f"idea: y\nvariants: [{{}}]\nsources:\n"
                    f"  - {{file: '{notes.as_posix()}'}}\n"
                    f"  - {{text: 'Witness saw smoke at nine.'}}\n")  # fmt: skip
    logged = []
    docs = load_job_sources(job, tmp_path / "out", logged.append)
    assert [d.title for d in docs] == ["fire marshal notes", "pasted text"]
    saved = sorted((tmp_path / "out" / "sources").iterdir())
    assert [p.name for p in saved] == ["01.txt", "02.txt"]
    assert "breaker had tripped" in saved[0].read_text(encoding="utf-8")
    assert saved[1].read_text(encoding="utf-8").startswith("# pasted text\n")
    assert len(logged) == 2 and "words" in logged[0]


def test_word_rules_check_only_the_part_that_is_recorded(tmp_path):
    from steno_dictation.jobs import recording_text, voice_problems, word_rule_problems

    job = parse_job("name: w\nidea: x\ninclude: [{term: cranium, min: 1}]\n"
                    "drafts: [{name: qa, category: qa, count: 2}]\n"
                    "variants: [{draft: qa-1, wpm: 200, minutes: 0.5}, {draft: qa-1, wpm: 200},"
                    " {draft: qa-2, wpm: 200}]\n")  # fmt: skip
    long = "Q. Where were you that night?\nA. At home with my sister.\n" * 40
    (tmp_path / "scripts" / "qa-1").mkdir(parents=True)
    (tmp_path / "scripts" / "qa-1" / "script.txt").write_text(
        long + "Q. Was it the cranium?\nA. Yes.\n", encoding="utf-8")  # fmt: skip
    short, whole = job.variants[0], job.variants[1]
    trimmed = recording_text(job, short, tmp_path)
    assert "cranium" not in trimmed and 100 < len(trimmed.split()) < 200  # 0.5 min, 200 WPM
    assert "cranium" in recording_text(job, whole, tmp_path)
    # qa-2 isn't written yet: skipped, not an error
    assert word_rule_problems(job, tmp_path) == [
        (short.label(), "missing 'cranium' (0/1) (in the first 0.5 minutes)")]  # fmt: skip
    assert voice_problems(job, tmp_path) == []
    assert word_rule_problems(parse_job("idea: x\nvariants: [{}]"), tmp_path) == []  # no rules


class _FakeLLM:
    name, model, local = "cloudy", "cloudy-1", False

    def __init__(self, log):
        self.log = log

    def chat(self, messages, *, schema=None, temperature=0.8, **kw):
        import json

        from steno_dictation.llm import ChatResult

        if schema is not None:
            return ChatResult(json.dumps({"title": "T", "topic": "lighthouses", "beats": ["a"]}),
                              "f")  # fmt: skip
        return ChatResult("The keeper climbed the stairs at dusk. " * 12, "f")

    def unload(self):
        self.log.append("llm unloaded")


def test_scripts_only_writes_one_script_per_ncra_actual_pair(tmp_path, monkeypatch):
    import steno_dictation.llm as llm_mod
    from steno_dictation.jobs import run_job

    logged, scripts = [], []
    monkeypatch.setattr(llm_mod, "get_llm", lambda *a, **k: _FakeLLM(logged))
    job = parse_job(
        "name: s\nidea: lighthouses\n"
        "variants: [{category: literary, minutes: 0.5, wpm: 180, method: both}]\n"
    )

    def events(kind, **d):
        if kind == "script":
            scripts.append(d["label"])

    run_job(job, tmp_path, scripts_only=True, log=logged.append, events=events)
    ncra, actual = (v.label() for v in job.variants)
    assert scripts == [ncra] and actual == ncra + "-actual"
    assert (tmp_path / "recordings" / ncra / "script.txt").is_file()
    assert not (tmp_path / "recordings" / actual).exists()  # it reads its twin's script
    assert any("are sent to that provider" in s for s in logged)  # a cloud writer: say so
    assert "llm unloaded" in logged and any("--scripts-only" in s for s in logged)


def test_a_writer_that_spills_out_of_graphics_memory_is_warned_about_once(tmp_path, monkeypatch):
    import steno_dictation.llm as llm_mod
    from steno_dictation.jobs import run_job

    asked = []

    class Spilling(_FakeLLM):
        local = True

        def memory_problem(self):
            asked.append(1)
            return "The writer (big) is 40% in the computer's memory."

    monkeypatch.setattr(llm_mod, "get_llm", lambda *a, **k: Spilling([]))
    job = parse_job("name: s\nidea: lighthouses\nvariants: [{category: literary, minutes: 0.5, "
                    "wpm: 180}, {category: literary, minutes: 0.5, wpm: 200}]\n")  # fmt: skip
    warnings = []
    run_job(job, tmp_path, scripts_only=True, log=lambda s: None,
            events=lambda kind, **d: kind == "warning" and warnings.append(d["text"]))  # fmt: skip
    assert asked == [1]  # asked after the first script only, while the model is loaded
    assert warnings[0] == "The writer (big) is 40% in the computer's memory."
    assert not any("40%" in w for w in warnings[1:])


def _tone_tts(log):
    import numpy as np

    from steno_dictation.tts.base import SynthesisResult

    class FakeTTS:
        def synthesize_many(self, reqs):
            log.append(len(reqs))
            out = []
            for text, _voice, _speed in reqs:
                sr = 16000 if text.startswith("I'm") or text == "Ready, begin." else 24000
                t = np.arange(int(0.8 * sr)) / sr
                tone = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
                out.append(SynthesisResult(tone, sr))
            return out

        def unload(self):
            log.append("unloaded")

    return FakeTTS()


@pytest.fixture
def intro_run(tmp_path, monkeypatch):
    """A two-voice script with introductions and videos, no writer: ``run(mp3)`` runs it and
    notes the engine's calls, the videos made, and the warnings."""
    from types import SimpleNamespace

    import steno_dictation.llm as llm_mod
    import steno_dictation.tts as tts_mod
    import steno_dictation.video as video_mod
    from steno_dictation.jobs import run_job
    from steno_dictation.layout import Take

    pytest.importorskip("silero_vad")

    def no_llm(*a, **k):
        raise AssertionError("no writer or picture model should load")

    s = SimpleNamespace(calls=[], videos=[], warnings=[], script=tmp_path / "s.txt",
                        out=tmp_path / "out")  # fmt: skip
    monkeypatch.setattr(llm_mod, "get_llm", no_llm)
    monkeypatch.setattr(tts_mod, "get_provider", lambda *a, **k: _tone_tts(s.calls))
    monkeypatch.setattr(video_mod, "make_video", lambda d, log: s.videos.append(Path(d).name))
    s.script.write_text("Q. Where were you?\nA. At home all evening.\n" * 6, encoding="utf-8")

    def run(mp3: bool):
        job = parse_job(f"name: w\nasr: false\nmp3: {str(mp3).lower()}\nvideo: true\n"
                        f"illustrate: false\nintroductions: true\n"
                        f"variants: [{{script: '{s.script.as_posix()}', wpm: 180}}]\n")  # fmt: skip
        run_job(
            job,
            s.out,
            log=lambda line: None,
            events=lambda kind, **d: kind == "warning" and s.warnings.append(d["text"]),
        )

    s.run, s.take = run, Take(s.out / "recordings" / "qa-5min-180wpm")
    return s


def test_introductions_come_before_the_take_at_its_rate(intro_run):
    import json

    import soundfile as sf

    intro_run.run(mp3=False)
    t = intro_run.take
    timeline = json.loads(t.timeline.read_text(encoding="utf-8"))
    intro = timeline["intro_s"]
    assert intro > 3.0  # two speakers and the cue, slowly
    info = sf.info(str(t.wav))
    assert info.samplerate == 24000  # the 16 kHz introductions were resampled to the take's
    take_s = timeline["utterances"][-1]["end_s"] + 0.5  # the last word, then the lead-out
    assert info.frames / 24000 == pytest.approx(intro + take_s, abs=0.01)
    assert "Speaker introductions" in t.report.read_text(encoding="utf-8")
    assert intro_run.calls[-1] == "unloaded"  # the engine is freed after its recordings
    assert intro_run.videos == [t.folder.name] and not t.mp3.exists()
    assert intro_run.warnings == []


def test_mp3s_turned_on_later_are_made_without_recording_again(intro_run):
    intro_run.run(mp3=False)
    n = len(intro_run.calls)
    intro_run.run(mp3=True)
    assert len(intro_run.calls) == n and intro_run.take.mp3.is_file()


def test_a_changed_script_drops_the_old_video_and_pictures(intro_run, monkeypatch):
    """No video of the old audio (2026-11-11); a video that fails is a warning, not a failed
    run, and so is an engine on the processor."""
    import steno_dictation.tts as tts_mod
    import steno_dictation.video as video_mod

    intro_run.run(mp3=True)
    t = intro_run.take
    t.pictures.mkdir(parents=True, exist_ok=True)  # pictures drawn for the old text
    t.video.write_bytes(b"a video of the old recording")
    intro_run.script.write_text("Q. Where did you go?\nA. To the office downtown.\n" * 6,
                                encoding="utf-8")  # fmt: skip

    def broken_video(d, log):
        raise OSError(28, "No space left on device")

    def on_the_processor(*a, **k):  # an engine worker reports it has no graphics card
        from steno_dictation.tts import worker

        for hook in worker.warning_hooks:
            hook("The fake engine is running on the processor.")
        return _tone_tts(intro_run.calls)

    monkeypatch.setattr(video_mod, "make_video", broken_video)
    monkeypatch.setattr(tts_mod, "get_provider", on_the_processor)
    n = len(intro_run.calls)
    intro_run.run(mp3=True)
    assert len(intro_run.calls) > n and not t.pictures.exists()
    assert not t.video.exists() and t.mp3.is_file()
    (processor, videos) = intro_run.warnings
    assert "running on the processor" in processor
    assert "videos couldn't be made" in videos and "MP3s and answer keys are saved" in videos


def test_a_failure_around_the_videos_is_a_warning_and_keeps_the_mp3s(intro_run, monkeypatch):
    import steno_dictation.jobs as jobs_mod

    def broken(*a, **k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(jobs_mod, "_make_videos", broken)
    intro_run.run(mp3=True)
    (warning,) = intro_run.warnings
    assert warning.startswith("The videos couldn't be made.") and "disk" in warning.lower()
    assert "MP3s and answer keys are saved" in warning and intro_run.take.mp3.is_file()


def test_one_voice_takes_get_no_introductions(tmp_path):
    from steno_dictation.jobs import _render_intro

    def no_tts(*a):
        raise AssertionError("nothing to say")

    script = parse_script("It was a dark night. The keeper waited.")
    assert _render_intro(script, tmp_path, {}, no_tts, None, None, print) is None


def _drawing_fakes(monkeypatch, order):
    """``_picture_fakes``, with an image model that says when it loads and scene steps that note
    themselves. Returns the settings each writer was asked for."""
    import steno_dictation.illustrate as illustrate
    import steno_dictation.imagegen as imagegen
    import steno_dictation.llm as llm_mod

    _picture_fakes(monkeypatch, order)

    class Images:
        def __init__(self):
            order.append("image model loaded")

        def unload(self):
            order.append("image model unloaded")

    writers = []
    monkeypatch.setattr(imagegen, "ImageGenerator", Images)
    monkeypatch.setattr(llm_mod, "get_llm", lambda *a, **k: writers.append(k) or _FakeLLM(order))
    monkeypatch.setattr(illustrate, "describe_scenes", lambda *a, **k: order.append("describe"))
    monkeypatch.setattr(illustrate, "draw_scenes", lambda *a, **k: order.append("draw"))
    return writers


def test_videos_draw_pictures_one_model_at_a_time(tmp_path, monkeypatch):
    from steno_dictation.jobs import _make_videos

    order, phases = [], []
    _drawing_fakes(monkeypatch, order)
    job = parse_job("idea: x\nillustrate: true\nvariants: [{}]\n")
    _make_videos(job, [tmp_path / "a", tmp_path / "b"], lambda s: None,
                 lambda kind, **d: kind == "phase" and phases.append(d["name"]))  # fmt: skip
    assert order == ["describe", "llm unloaded", "image model loaded", "draw",
                     "image model unloaded", "video a", "video b"]  # fmt: skip
    assert phases == ["images", "video"]


@pytest.mark.parametrize("provider, settings", [
    ("ollama", {"think": False, "allow_cloud": False}),  # no reasoning needed
    ("anthropic", {}), ("openai", {}),  # cloud writers take no Ollama settings
])  # fmt: skip
def test_the_scene_writer_gets_ollama_settings_only_from_ollama(tmp_path, monkeypatch, provider,
                                                                settings):  # fmt: skip
    from steno_dictation.jobs import _make_videos

    writers = _drawing_fakes(monkeypatch, [])
    job = parse_job(f"idea: x\nillustrate: true\nllm: {{provider: {provider}}}\nvariants: [{{}}]\n")
    _make_videos(job, [tmp_path / "a"], lambda s: None, lambda kind, **d: None)
    assert writers == [settings]


def test_without_a_picture_engine_the_videos_get_title_cards(tmp_path, monkeypatch):
    import steno_dictation.imagegen as imagegen
    from steno_dictation.jobs import _make_videos

    order, logged = [], []
    _drawing_fakes(monkeypatch, order)
    monkeypatch.setattr(imagegen, "availability", lambda: (False, "no picture engine"))
    job = parse_job("idea: x\nillustrate: true\nvariants: [{}]\n")
    _make_videos(job, [tmp_path / "a"], logged.append, lambda kind, **d: None)
    assert order == ["video a"] and "using title cards" in logged[0]


def test_a_video_that_fails_even_as_a_title_card_is_reported(tmp_path, monkeypatch):
    import steno_dictation.video as video_mod
    from steno_dictation.jobs import _make_videos

    _drawing_fakes(monkeypatch, [])
    tries = []

    def broken(take_dir, log=print, scenes=None):
        tries.append(scenes)
        raise RuntimeError("ffmpeg failed (1): Invalid data found")

    monkeypatch.setattr(video_mod, "make_video", broken)
    job = parse_job("idea: x\nillustrate: true\nvariants: [{}]\n")
    failed = _make_videos(job, [tmp_path / "a"], lambda s: None, lambda kind, **d: None)
    assert tries == [None, []]  # with its pictures, then with a title card
    assert len(failed) == 1 and failed[0][0] == "a" and "ffmpeg" not in failed[0][1]


def _picture_fakes(monkeypatch, order):
    """The picture steps faked, and a video that records its folder."""
    import steno_dictation.imagegen as imagegen
    import steno_dictation.llm as llm_mod
    import steno_dictation.video as video_mod

    class Images:
        def unload(self):
            order.append("image model unloaded")

    monkeypatch.setattr(imagegen, "availability", lambda: (True, ""))
    monkeypatch.setattr(imagegen, "memory_problem", lambda: None)
    monkeypatch.setattr(imagegen, "ImageGenerator", Images)
    monkeypatch.setattr(llm_mod, "get_llm", lambda *a, **k: _FakeLLM(order))
    monkeypatch.setattr(video_mod, "make_video", lambda d, log: order.append(f"video {d.name}"))


def _warnings(store):
    def events(kind, **d):
        if kind == "warning":
            store.append(d["text"])

    return events


@pytest.mark.parametrize("failing", ["describe_scenes", "draw_scenes"])
def test_a_picture_failure_never_costs_the_videos(tmp_path, monkeypatch, failing):
    import steno_dictation.illustrate as illustrate
    from steno_dictation.jobs import _make_videos
    from steno_dictation.tts.worker import WorkerError

    order, warned = [], []
    _picture_fakes(monkeypatch, order)
    monkeypatch.setattr(illustrate, "describe_scenes", lambda *a, **k: None)
    monkeypatch.setattr(illustrate, "draw_scenes", lambda *a, **k: None)

    def fail(*a, **k):
        raise WorkerError("imagegen worker: CUDA out of memory")

    monkeypatch.setattr(illustrate, failing, fail)
    job = parse_job("idea: x\nillustrate: true\nvariants: [{}]\n")
    logged = []
    _make_videos(job, [tmp_path / "a", tmp_path / "b"], logged.append, _warnings(warned))
    assert order[-2:] == ["video a", "video b"]
    assert "llm unloaded" in order  # nothing left on the graphics card
    assert ("image model unloaded" in order) == (failing == "draw_scenes")
    assert len(warned) == 1 and "ran out of memory" in warned[0]
    assert any("using title cards" in line for line in logged)


def test_too_little_graphics_memory_skips_the_pictures_up_front(tmp_path, monkeypatch):
    import steno_dictation.imagegen as imagegen
    import steno_dictation.llm as llm_mod
    from steno_dictation.jobs import _make_videos

    order, warned = [], []
    _picture_fakes(monkeypatch, order)
    monkeypatch.setattr(imagegen, "memory_problem", lambda: "no NVIDIA graphics card was found")

    def no_writer(*a, **k):
        raise AssertionError("no scene descriptions when there's nothing to draw them")

    monkeypatch.setattr(llm_mod, "get_llm", no_writer)
    job = parse_job("idea: x\nillustrate: true\nvariants: [{}]\n")
    _make_videos(job, [tmp_path / "a"], lambda s: None, _warnings(warned))
    assert order == ["video a"]
    assert warned == ["The videos use title cards this time: no NVIDIA graphics card was found."]


@pytest.mark.parametrize(
    "bad, msg",
    [
        ("idea: x\nvariants: [{wpm: fast}]", r"variants\[0\].wpm: 'fast' should be a number"),
        ("idea: x\nvariants: [{minutes: whole}]", "should be a number"),
        ("idea: x\nvariants: [{wpm: true}]", "should be a number"),
        ("idea: x\nvariants: [{speakers: 2.5}]", "should be a whole number"),
        ("idea: x\nasr: maybe\nvariants: [{}]", "'maybe' should be true or false"),
        ("idea: x\nvoices: [A, B]\nvariants: [{}]", "should be a mapping"),
        ("idea: [a, b]\nvariants: [{}]", "should be text"),
    ],
)
def test_a_setting_of_the_wrong_kind_is_a_plain_job_error(bad, msg):
    """A hand-edited job file: "wpm: fast" was a raw TypeError, and "asr: maybe" or
    "speakers: 2.5" were taken as given and went wrong later in the run."""
    with pytest.raises(JobError, match=msg):
        parse_job(bad)


def test_a_setting_left_empty_takes_its_default():
    """An "idea:" or "voices:" with nothing after it used to be None, which crashed the run
    later (None.strip(), {**None}) or turned a feature off ("asr:")."""
    job = parse_job(
        "name:\nidea:\nvoices:\nasr:\n"
        "variants: [{script: a.txt, wpm: , speakers: , method: , category: }]\n"
    )
    assert (job.name, job.idea, job.voices, job.asr) == ("job", "", {}, True)
    v = job.variants[0]
    assert (v.wpm, v.speakers, v.method, v.category) == (225.0, 2, "syllabic", "qa")
    job = parse_job("name: 2024\nidea: x\nvariants: [{speakers: 3.0}]\n")
    assert job.name == "2024" and job.variants[0].speakers == 3


@pytest.mark.parametrize(
    "bad, msg",
    [
        ("idea: y\nsources: [{}]\nvariants: [{}]", "exactly one of text, file, or url"),
        ("idea: y\nsources: [~]\nvariants: [{}]", "exactly one of text, file, or url"),
        ("idea: y\ndrafts: [{name: a, count: 2, temperatures: [0.5, 1, 1.5]}]", "one per draft"),
        ("idea: y\ndrafts: [{name: a, temperatures: 0.9}]", "give a list of numbers"),
        ("idea: y\ndrafts: [{name: a, temperatures: [hot]}]", "give a list of numbers"),
        ("idea: y\ndrafts: [{name: a, temperatures: [-0.5]}]", "0 to 2"),
        ("idea: y\ndrafts: [{name: a, temperatures: [2.5]}]", "0 to 2"),
        ("idea: y\ndrafts: [{name: a}, {name: a}]", "two drafts have the same name"),
        ("idea: y\ndrafts: [{name: a, count: 2}, {name: A-2, count: 2}]", "'A-2' has the same"),
        ("idea: y\nvariants: [{draft: b}]", r"no draft named 'b' \(drafts: none\)"),
        ("idea: y\nvariants: [{speakers: 1}]", "outside 2..4"),
        ("idea: y\nvariants: [{speakers: 5}]", "outside 2..4"),
        ("idea: y\nvariants: [{noise_dbfs: -20}]", "outside"),
        ("idea: y\nvariants: [{temperature: 2.5}]", "outside"),
        ("idea: y\nvariants: [{temperature: -0.5}]", "outside"),
        ("idea: y\nvariants: [{wpm: 200, token: abc}]", "'token' looks like a credential"),
        ("idea: y\ninclude: [{term: cranium, min: 0}]\nvariants: [{}]", "outside"),
        ("name: x\nvariants: [{wpm: 200}, {script: a.txt}]", r"variants\[0\]: needs a 'script'"),
    ],
)
def test_parse_job_rejects_these_mistakes_too(bad, msg):
    with pytest.raises(JobError, match=msg):
        parse_job(bad)


def test_values_inside_the_ranges_are_accepted():
    job = parse_job("idea: y\ndrafts: [{name: a, temperatures: [0, 2]}]\n"
                    "variants: [{speakers: 4, noise_dbfs: -50, temperature: 0.3},"
                    " {speakers: 2, wpm: 200, noise_dbfs: -80}, {draft: a}]\n")  # fmt: skip
    assert [t for _, t, _ in job.drafts[0].drafts()] == [0.0, 2.0]
    assert job.drafts[0].count == 2  # one draft per temperature
    assert (job.variants[0].speakers, job.variants[0].noise_dbfs) == (4, -50)
    assert job.variants[0].temperature == 0.3


def test_a_named_variant_over_a_draft_set_names_each_take():
    job = parse_job("idea: y\ndrafts: [{name: qa, count: 2}, {name: one}]\n"
                    "variants: [{draft: qa, name: fast}, {draft: qa-1, name: slow},"
                    " {draft: one, name: solo}]\n")  # fmt: skip
    assert [v.label() for v in job.variants] == ["fast-qa-1", "fast-qa-2", "slow", "solo"]


def test_an_actual_words_take_is_named_apart_from_its_ncra_twin():
    job = parse_job("idea: y\nvariants: [{wpm: 200, method: actual}, {wpm: 200}]\n")
    assert [v.label() for v in job.variants] == ["qa-5min-200wpm-actual", "qa-5min-200wpm"]


def test_a_named_both_pair_reads_one_script_even_after_saving_the_job():
    """2026-11-11 review: a named pair (demo-ncra, demo-actual) got two unrelated scripts: the
    actual-words half looked for a twin that kept its own name."""
    from steno_dictation.jobs import job_to_yaml, script_source

    out = Path("out")
    job = parse_job("idea: x\nvariants: [{name: demo, method: both, wpm: 200}]\n")
    ncra, actual = job.variants
    assert (ncra.label(), actual.label()) == ("demo-ncra", "demo-actual")
    assert script_source(job, actual, out) == script_source(job, ncra, out)
    assert script_source(job, ncra, out).parent.name == "demo-ncra"
    again = parse_job(job_to_yaml(job))  # the expanded pair, as job.yaml saves it
    assert script_source(again, again.variants[1], out) == script_source(job, ncra, out)
    alone = parse_job("idea: x\nvariants: [{name: mine-actual, method: actual, wpm: 200}]\n")
    assert script_source(alone, alone.variants[0], out).parent.name == "mine-actual"


@pytest.mark.parametrize(
    "name",
    ["Smith v. Jones: cross", "direct/redirect", "back\\slash", "Trial 1.", "trailing ",
     " leading", "CON", "nul.txt", "what?", 'say "hi"', "a*b", "pipe|d", "<x>"],
)  # fmt: skip
def test_a_take_name_must_work_as_a_folder_name(name):
    """2026-11-11 review: take names named folders unchecked: "x: y" failed to save
    (WinError 267), "a/b" made a nested folder and lost its media, "Trial 1." saved as
    "Trial 1" while the app looked for "Trial 1."."""
    import yaml as _yaml

    text = _yaml.safe_dump({"idea": "x", "variants": [{"name": name, "wpm": 200}]})
    with pytest.raises(JobError, match=r"variants\[0\]: .*can't name a folder"):
        parse_job(text)


def test_take_names_that_work_as_folders_are_kept():
    job = parse_job("idea: x\nvariants: [{name: Trial 1 cross, wpm: 200},"
                    " {name: v2.5_fast-take, wpm: 180}, {name: 2024, wpm: 160}]\n")  # fmt: skip
    assert [v.label() for v in job.variants] == ["Trial 1 cross", "v2.5_fast-take", "2024"]


def test_take_names_differing_only_in_case_would_share_a_folder():
    with pytest.raises(JobError, match="same name"):
        parse_job("idea: x\nvariants: [{name: Cross, wpm: 200}, {name: cross, wpm: 180}]\n")


class _Writer:
    """A ScriptGenerator stand-in: records each request and writes a short script with a
    caption, a person, and a date, as the real one does."""

    requests: list = []

    def __init__(self, llm, log=None, progress=None):
        self.calls, self.seconds = [], 0.0

    def generate(self, req):
        from types import SimpleNamespace

        _Writer.requests.append(req)
        n = len(_Writer.requests)
        return SimpleNamespace(
            text=f"BY MR. HARRIS:\n\nQ. Where were you on March {n}, 2024?\nA. At home.\n",
            caption=f"Case {n}",
            cast=[{"designation": "A", "name": "Ann Lee", "gender": "female"}], llm="fake",
            topic="t", words=req.target_words, notes=[], llm_seconds=1.0, verbatim=[],
            keywords=SimpleNamespace(ok=True, summary=lambda: "no keyword rules"), calls=[{"n": n}],
        )  # fmt: skip


def _writer_llm(monkeypatch, local=True):
    from types import SimpleNamespace

    import steno_dictation.generate as gen
    import steno_dictation.llm as llm_mod

    got = []
    llm = SimpleNamespace(name="fake", model="fake-1", local=local, unload=lambda: None)
    monkeypatch.setattr(llm_mod, "get_llm", lambda *a, **k: got.append(k) or llm)
    monkeypatch.setattr(gen, "ScriptGenerator", _Writer)
    _Writer.requests = []
    return got


def _sibling_job(tmp_path):
    script = tmp_path / "s.txt"
    script.write_text("Q. Hi?\nA. Hi.\n", encoding="utf-8")
    return parse_job(f"name: w\nidea: a fire\nseed: 7\n"
                     f"drafts: [{{name: qa, count: 3, minutes: 2, wpm: 200}},"
                     f" {{name: one, minutes: 1, wpm: 100}}]\n"
                     f"variants:\n  - {{script: '{script.as_posix()}'}}\n"
                     f"  - {{category: literary, minutes: 1, wpm: 180, method: both}}\n"
                     f"  - {{category: literary, minutes: 0.5, wpm: 160, seed: 3}}\n")  # fmt: skip


def test_the_writer_gets_each_scripts_length_seed_and_sibling_drafts(tmp_path, monkeypatch):
    from steno_dictation.jobs import run_job

    _writer_llm(monkeypatch)
    out = tmp_path / "out"
    run_job(_sibling_job(tmp_path), out, scripts_only=True, log=lambda s: None)
    reqs = list(_Writer.requests)
    one = reqs.pop(3)  # a set of one draft: the job's seed, and no sibling to differ from
    assert (one.target_words, one.seed, one.others) == (100, 7, ())
    # the three drafts, then one script for the NCRA/actual pair, then the last variant (the
    # script-file variant and the pair's actual-words half write nothing)
    assert [r.target_words for r in reqs] == [400, 400, 400, 180, 80]
    seeds = [r.seed for r in reqs]
    assert seeds[0] == 7 and len(set(seeds[:3])) == 3  # repeatable, and distinct per draft
    assert seeds[3:] == [7, 3]
    assert reqs[0].others == () and reqs[3].others == () and reqs[4].others == ()
    assert len(reqs[1].others) == 1 and len(reqs[2].others) == 2  # each sees the ones before
    assert reqs[1].others[0] == "Case 1; people: Ann Lee; dates/times: March 1, 2024"


def test_each_draft_says_how_it_opens_and_what_it_was_made_from(tmp_path, monkeypatch):
    from steno_dictation.jobs import run_job

    _writer_llm(monkeypatch)
    out = tmp_path / "out"
    run_job(_sibling_job(tmp_path), out, scripts_only=True, log=lambda s: None)
    index = (out / "scripts" / "index.md").read_text(encoding="utf-8")
    assert "- opening: Q. Where were you on March 1, 2024? / A. At home.…" in index
    made = yaml.safe_load((out / "scripts" / "qa-1" / "made-from.yaml").read_text(encoding="utf-8"))
    assert made["writer"] == {"provider": "ollama", "model": "(default)"} and made["seed"] == 7


def test_scripts_already_written_are_reused_unless_asked_to_write_them_again(tmp_path, monkeypatch):
    from steno_dictation.jobs import run_job

    _writer_llm(monkeypatch)
    job, out = _sibling_job(tmp_path), tmp_path / "out"
    run_job(job, out, scripts_only=True, log=lambda s: None)
    reqs = _Writer.requests
    assert len(reqs) == 6
    run_job(job, out, scripts_only=True, log=lambda s: None)
    assert len(reqs) == 6
    run_job(job, out, scripts_only=True, regenerate=True, log=lambda s: None)
    assert len(reqs) == 6 + 6
    assert sorted(o.split(";")[0] for o in reqs[6].others) == ["Case 2", "Case 3"]  # not itself


@pytest.mark.parametrize(
    "provider, local, sources, kwargs, note",
    [
        ("ollama", True, False, {"think": False, "allow_cloud": False}, None),
        ("anthropic", False, True, {}, "idea, guidance, keywords and source text are sent"),
        ("openai", False, False, {}, "idea, guidance, keywords are sent"),
    ],
)
def test_the_writer_settings_and_what_leaves_the_computer(
    tmp_path, monkeypatch, provider, local, sources, kwargs, note
):
    from steno_dictation.jobs import run_job

    got = _writer_llm(monkeypatch, local)
    src = "sources: [{text: The panel was scorched.}]\n" if sources else ""
    job = parse_job(f"name: w\nidea: a fire\nllm: {{provider: {provider}}}\n{src}"
                    "variants: [{category: literary, minutes: 0.5}]\n")  # fmt: skip
    logged = []
    run_job(job, tmp_path, scripts_only=True, log=logged.append)
    assert got == [kwargs]
    notes = [s for s in logged if s.startswith("note: scripts are written by")]
    want = note and f"note: scripts are written by fake (fake-1); the {note} to that provider"
    assert (notes[0] if notes else None) == want


def test_a_run_without_an_output_folder_uses_the_jobs_folder(tmp_path, monkeypatch):
    import steno_dictation.jobs as jobs
    from steno_dictation.jobs import run_job

    monkeypatch.setattr(jobs, "OUTPUT_DIR", tmp_path / "outputs")  # not made yet
    job = parse_job("name: mine\nvariants: [{script: a.txt}]\n")
    out = run_job(job, scripts_only=True, log=lambda s: None)
    assert out == tmp_path / "outputs" / "jobs" / "mine" and (out / "job.yaml").is_file()


def test_a_run_refuses_a_job_made_in_code_whose_takes_share_a_name(tmp_path):
    """parse_job refuses these; a Job built directly (the GUI, tests) is checked by the run."""
    from steno_dictation.jobs import Job, Variant, run_job

    twins = Job(name="t", variants=[Variant(script="a.txt"), Variant(script="b.txt")])
    with pytest.raises(JobError, match="same name"):
        run_job(twins, tmp_path / "t", log=lambda s: None)


def _fake_asr(take):
    import numpy as np

    from steno_dictation.pipeline.validate import AsrValidation, WindowStats

    return AsrValidation(WindowStats(np.array([0.0]), np.array([180.0]), 180, 0.12), 0.05, 0.95,
                         "x", "fake")  # fmt: skip


@pytest.fixture
def three_takes(tmp_path, monkeypatch):
    """Three recordings with their scripts already there (two from one file, one from a draft):
    ``run(**kw)`` runs the job and notes the engines loaded, the events, and the videos made."""
    from types import SimpleNamespace

    import steno_dictation.llm as llm_mod
    import steno_dictation.pipeline.validate as validate_mod
    import steno_dictation.tts as tts_mod
    import steno_dictation.video as video_mod
    from steno_dictation.jobs import run_job
    from steno_dictation.layout import Take

    pytest.importorskip("silero_vad")

    def no_llm(*a, **k):
        raise AssertionError("every script is already written")

    s = SimpleNamespace(loads=[], events=[], videos=[], out=tmp_path / "out",
                        script=tmp_path / "s.txt")  # fmt: skip
    monkeypatch.setattr(llm_mod, "get_llm", no_llm)
    monkeypatch.setattr(tts_mod, "get_provider",
                        lambda engine, **k: s.loads.append(engine) or _tone_tts([]))  # fmt: skip
    monkeypatch.setattr(validate_mod, "asr_validate", _fake_asr)
    monkeypatch.setattr(video_mod, "make_video", lambda d, log: s.videos.append(Path(d).name))
    s.script.write_text("Q. Where were you?\nA. At home all evening.\n" * 6, encoding="utf-8")
    draft = s.out / "scripts" / "qa"
    draft.mkdir(parents=True)
    (draft / "script.txt").write_text("Q. Who called?\nA. My sister did.\n" * 6, encoding="utf-8")
    job = parse_job(f"name: w\nidea: x\nseed: 5\nasr: true\nmp3: false\nvideo: true\n"
                    f"illustrate: false\ndrafts: [{{name: qa}}]\nvariants:\n"
                    f"  - {{script: '{s.script.as_posix()}', wpm: 180}}\n"
                    f"  - {{script: '{s.script.as_posix()}', wpm: 200, method: actual, seed: 9,"
                    f" name: fast}}\n"
                    f"  - {{draft: qa, wpm: 190}}\n")  # fmt: skip
    s.labels = [v.label() for v in job.variants]
    s.takes = [Take(s.out / "recordings" / name) for name in s.labels]

    def run(**kw):
        s.events.clear()
        s.videos.clear()
        run_job(job, s.out, log=lambda line: None,
                events=lambda kind, **d: s.events.append((kind, d)), **kw)  # fmt: skip

    s.run = run
    s.scripts = lambda: [d["label"] for kind, d in s.events if kind == "script"]
    return s


def test_a_run_loads_each_engine_once_and_says_what_it_made(three_takes):
    from steno_dictation.pipeline.export import read_render

    s = three_takes
    s.run()
    assert s.loads == ["qwen3tts"]  # one engine: loaded once for all three recordings
    assert ("phase", {"name": "check", "items": 3}) in s.events
    assert s.scripts() == [s.labels[2]]  # only the draft's copy is a new script in a take folder
    assert [read_render(t)["config"]["seed"] for t in s.takes] == [5, 9, 5]
    assert all(read_render(t)["intro_samples"] == 0 and read_render(t)["checked"]
               for t in s.takes)  # fmt: skip
    assert not any(t.mp3.exists() for t in s.takes)
    assert sorted(s.videos) == sorted(s.labels)


def test_the_summary_has_a_row_for_each_recording(three_takes):
    import json

    s = three_takes
    s.run()
    summary = (s.out / "summary.md").read_text(encoding="utf-8")
    assert "Idea: x\n" in summary and "not checked" in summary  # a draft was AI-written
    rows = {line.split(" | ")[0][2:]: line for line in summary.splitlines() if " | " in line}
    for t, name in zip(s.takes, s.labels, strict=True):
        result = json.loads(t.result.read_text(encoding="utf-8"))
        assert f"| {'on pace' if result['passed'] else 'off pace'} | 95.0% | OK |" in rows[name]
    assert f"| {s.script.as_posix()} |" in rows[s.labels[0]] and "NCRA" in rows[s.labels[0]]
    assert "actual words" in rows["fast"] and "| draft qa |" in rows[s.labels[2]]


def test_an_unchanged_job_makes_only_the_missing_videos(three_takes):
    s = three_takes
    s.run()
    s.run()  # the fake videos left no files: they're missing
    assert s.loads == ["qwen3tts"] and s.scripts() == [] and sorted(s.videos) == sorted(s.labels)
    assert not [e for e in s.events if e[0] == "phase" and e[1]["name"] == "check"]
    for t in s.takes:
        t.video.parent.mkdir(parents=True, exist_ok=True)
        t.video.write_bytes(b"")
    s.run()
    assert s.videos == []  # every video is there and its recording unchanged


@pytest.mark.parametrize("edited", ["A. edited by hand\n", "Z. edited by hand\n"])
def test_a_hand_edited_copy_of_a_draft_is_put_right(three_takes, edited):
    s = three_takes
    s.run()
    copy = s.takes[2].script
    copy.write_text(edited, encoding="utf-8")
    s.run()
    assert s.scripts() == [s.labels[2]] and copy.read_text(encoding="utf-8").startswith("Q. Who")


def test_making_recordings_again_keeps_pictures_of_the_same_text(three_takes):
    s = three_takes
    s.run()
    s.takes[0].pictures.mkdir(parents=True, exist_ok=True)
    s.run(rerecord=True)
    assert s.loads == ["qwen3tts"] * 2 and s.takes[0].pictures.is_dir()


def test_durations_show_minutes_and_seconds():
    from steno_dictation.jobs import _fmt_duration

    assert _fmt_duration(125.25) == "2:05.2"
    assert _fmt_duration(59.94) == "0:59.9"
    assert _fmt_duration(119.97) == "2:00.0"  # not 1:60.0
    assert [_fmt_duration(s) for s in (60.5, 119.5)] == ["1:00.5", "1:59.5"]


def test_introductions_are_resampled_to_the_takes_rate(tmp_path, monkeypatch):
    from types import SimpleNamespace

    import numpy as np

    import steno_dictation.pipeline.intro as intro
    from steno_dictation.jobs import _render_intro

    rate = {}
    monkeypatch.setattr(intro, "intro_lines", lambda script, cast: ["I'm the judge.", "Ready."])
    monkeypatch.setattr(intro, "render_intro", lambda lines, voices, tts, a, b: (
        np.zeros(rate["sr"], np.float32), rate["sr"]))  # fmt: skip
    cfg = SimpleNamespace(take_lufs=-20, voice_lufs=-20)
    take = SimpleNamespace(sample_rate=24000)
    for sr in (16000, 48000, 24000):  # one second at each rate
        rate["sr"] = sr
        audio = _render_intro(None, tmp_path, {}, None, cfg, take, lambda s: None)
        assert len(audio) == pytest.approx(24000, abs=2), sr


def test_word_and_voice_checks_go_on_past_a_script_not_written_yet(tmp_path):
    import json

    from steno_dictation.jobs import voice_problems, word_rule_problems

    script = tmp_path / "s.txt"
    script.write_text("BY MR. HARRIS:\nQ. Mr. Bell, where were you?\nA. Home.\n", encoding="utf-8")
    (tmp_path / "script.json").write_text(json.dumps(
        {"cast": [{"designation": "A", "name": "Marcus Bell", "gender": "male"}]}))  # fmt: skip
    missing = (tmp_path / "gone.txt").as_posix()
    job = parse_job(f"name: g\nidea: x\nvoices: {{A: witness}}\ninclude: [cranium]\n"
                    f"variants: [{{script: '{missing}', name: gone}},"
                    f" {{script: '{script.as_posix()}', name: here}}]\n")  # fmt: skip
    assert [label for label, _ in voice_problems(job, tmp_path)] == ["here"]
    assert [label for label, _ in word_rule_problems(job, tmp_path)] == ["here"]


def test_a_kokoro_voice_is_a_man_or_a_woman_by_its_name(tmp_path):
    import json

    from steno_dictation.jobs import voice_problems

    script = tmp_path / "s.txt"
    script.write_text("BY MR. HARRIS:\nQ. Mr. Bell, where were you?\nA. Home.\n", encoding="utf-8")
    (tmp_path / "script.json").write_text(json.dumps(
        {"cast": [{"designation": "A", "name": "Marcus Bell", "gender": "male"}]}))  # fmt: skip
    kokoro = parse_job(f"name: g\nidea: x\nengine: kokoro\nvoices: {{A: af_heart}}\n"
                       f"variants: [{{script: '{script.as_posix()}'}}]\n")  # fmt: skip
    assert "voice af_heart is a woman's" in voice_problems(kokoro, tmp_path)[0][1]


def test_lengths_under_a_minute_are_said_in_seconds():
    from steno_dictation.jobs import about_minutes

    assert about_minutes(0.66) == "40 seconds"
    assert about_minutes(1) == "1 minute" and about_minutes(4.4) == "4.5 minutes"
    assert about_minutes(23.4) == "23 minutes"  # whole minutes from 20 on


def test_cast_voices_examiner_first_and_the_witness_under_both_labels():
    script = parse_script("BY MR. ZANE:\nQ. Your name?\nA. Ann.\nMR. ADAMS: Objection.\n"
                          "THE WITNESS: Sorry.\n")  # fmt: skip
    v = cast_voices(script, "qwen3tts", {})
    assert v["MR. ZANE"] == "prosecutor" and v["MR. ADAMS"] != "prosecutor"  # examiner first
    assert cast_voices(script, "qwen3tts", {"THE WITNESS": "irish_f"})["THE WITNESS"] == "irish_f"
    colloquy = parse_script("THE COURT: Be seated.\nTHE WITNESS: Thank you.\n")  # no A. lines
    assert cast_voices(colloquy, "qwen3tts", {}) == {"THE COURT": "judge",
                                                     "THE WITNESS": "witness"}  # fmt: skip
    assert cast_voices(colloquy, "chatterbox", {})["THE COURT"] == "judge"  # a library voice


def test_kokoro_voices_keep_matching_voices_and_hand_picked_ones():
    script = parse_script("THE COURT: Proceed.\nBY MR. HARRIS:\nQ. Your name?\nA. Ann Bell.\n")
    cast = [
        {"designation": "A", "name": "Ann Bell", "gender": "female"},
        {"designation": "THE COURT", "name": "Judge Ruth Moreno", "gender": "female"},
    ]
    k = cast_voices(script, "kokoro", {}, cast)
    assert k["A"] == "af_heart"  # the default already fits: kept
    assert k["THE COURT"].startswith("bf_")  # a woman's voice, still British like the default
    male = [{"designation": "A", "name": "Al Bell", "gender": "male"}]
    assert cast_voices(script, "kokoro", {"A": "af_heart"}, male)["A"] == "af_heart"  # as given


def test_court_officers_get_voices_too():
    """THE CLERK:, THE INTERPRETER:, THE BAILIFF: are speakers too (the introductions name
    them by role), so every engine casts a voice for each."""
    script = parse_script("THE COURT: Swear the witness.\nTHE CLERK: Raise your right hand.\n"
                          "THE INTERPRETER: She says yes.\nTHE BAILIFF: All rise.\n"
                          "BY MR. HARRIS:\nQ. Your name?\nA. Ann.\n")  # fmt: skip
    for engine in ("qwen3tts", "kokoro"):
        voices = cast_voices(script, engine, {})
        assert set(voices) == set(script.speakers) and all(voices.values()), engine


def test_required_words_default_to_3_uses_and_cap_at_5():
    job = parse_job("idea: x\ninclude: [{term: ash, min: 9}, {term: soot, min: 5}, smoke]\n"
                    "variants: [{}]")  # fmt: skip
    assert [k.min for k in job.include] == [5, 5, 3]  # an older file's 9 opens as the most
    with pytest.raises(JobError, match="outside"):
        parse_job("idea: x\ninclude: [{term: ash, min: 0}]\nvariants: [{}]")


def test_script_targets_lists_every_script_the_job_writes():
    from steno_dictation.jobs import script_targets

    job = parse_job("""
idea: x
drafts: [{name: qa, minutes: 2, wpm: 200, count: 2}]
variants:
  - {draft: qa-1}
  - {minutes: 4, wpm: 250}
  - {wpm: 180}
""")
    assert script_targets(job) == [400, 400, 1000, 900]  # no minutes: 5


def test_a_word_to_include_and_avoid_both_is_refused():
    with pytest.raises(JobError, match="'Testify' is also a word to avoid"):
        parse_job("idea: x\ninclude: [Testify]\nexclude: ['testify ']\nvariants: [{}]")


def test_a_run_whose_word_lists_clash_writes_nothing(tmp_path, monkeypatch):
    import steno_dictation.jobs as jobs_mod

    monkeypatch.setattr(jobs_mod, "word_conflicts", lambda job: "These share a word family.")
    monkeypatch.setattr("steno_dictation.llm.get_llm",
                        lambda *a, **k: pytest.fail("no script should be written"))  # fmt: skip
    job = parse_job("name: w\nidea: x\ninclude: [testify]\nexclude: [testimony]\n"
                    "variants: [{wpm: 200, minutes: 1}]\n")  # fmt: skip
    with pytest.raises(JobError, match="These share a word family"):
        jobs_mod.run_job(job, tmp_path, log=lambda s: None)


def _tones():
    import numpy as np

    from steno_dictation.tts.base import SynthesisResult

    t = np.arange(int(0.8 * 24000)) / 24000
    tone = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    return lambda reqs: [SynthesisResult(tone, 24000) for _ in reqs]


def _fake_check(calls=None):
    import numpy as np

    from steno_dictation.pipeline.validate import AsrValidation, WindowStats

    def check(take):
        if calls is not None:
            calls.append("speech check")
        return AsrValidation(WindowStats(np.array([0.0]), np.array([180.0]), 180, 0.12), 0.0, 1.0,
                             "x", "fake")  # fmt: skip

    return check


def test_models_take_turns_on_the_graphics_card(tmp_path, monkeypatch):
    """The exact order of a whole run (design rule: GPU models run sequentially, never all resident
    at once). Each model is out before the next one's first use."""
    import json

    import steno_dictation.llm as llm_mod
    import steno_dictation.pipeline.validate as validate_mod
    import steno_dictation.tts as tts_mod
    from steno_dictation.jobs import run_job
    from steno_dictation.llm import ChatResult

    pytest.importorskip("silero_vad")
    order, tones = [], _tones()

    def note(what):
        if not order or order[-1] != what:
            order.append(what)

    class Writer:
        name, model, local = "fake", "fake-1", True

        def chat(self, messages, *, schema=None, **kw):
            note("writer")
            if schema is not None:
                return ChatResult(json.dumps({
                    "caption": "People v. Doe", "examiner_last_name": "Dan Harris",
                    "witness_name": "Ann Lee", "witness_role": "neighbor",
                    "witness_gender": "female", "topic": "x", "beats": ["a", "b"]}),
                    self.model)  # fmt: skip
            return ChatResult("".join(f"Q. Where were you at {i}?\nA. At home, number {i}.\n"
                                      for i in range(1, 9)), self.model)  # fmt: skip

        def unload(self):
            order.append("writer unloaded")

    class Voices:
        def synthesize_many(self, reqs):
            note("voices")
            return tones(reqs)

        def unload(self):
            order.append("voices unloaded")

    monkeypatch.setattr(llm_mod, "get_llm", lambda *a, **k: Writer())
    monkeypatch.setattr(tts_mod, "get_provider", lambda *a, **k: Voices())
    monkeypatch.setattr(validate_mod, "asr_validate", _fake_check(order))
    job = parse_job("name: w\nidea: x\nasr: true\nmp3: false\nvideo: false\nintroductions: false\n"
                    "drafts: [{name: qa, category: qa, minutes: 1, wpm: 180}]\n"
                    "variants: [{draft: qa, wpm: 180}]\n")  # fmt: skip
    run_job(job, tmp_path, log=lambda s: None)
    assert order == ["writer", "writer unloaded", "voices", "voices unloaded", "speech check"]


def test_what_is_recorded_is_the_answer_key_word_for_word(tmp_path, monkeypatch):
    """Design rule: the parsed text *is* the answer key. Trimming with `minutes` changes the text,
    and the recording, its key, and its saved script must all be the same words."""
    import re

    import steno_dictation.tts as tts_mod
    from steno_dictation.jobs import run_job
    from steno_dictation.layout import Take

    pytest.importorskip("silero_vad")
    spoken, tones = [], _tones()

    class Voices:
        def synthesize_many(self, reqs):
            spoken.extend(r[0] for r in reqs)
            return tones(reqs)

    monkeypatch.setattr(tts_mod, "get_provider", lambda *a, **k: Voices())
    long_script = "BY MR. HARRIS:\n" + "".join(
        f"Q. Where were you at {i} o'clock? Who saw you at {i}?\n"
        f"A. At home at {i}. My sister {i}.\n"
        for i in range(1, 80))  # fmt: skip
    d = tmp_path / "scripts" / "qa"
    d.mkdir(parents=True)
    (d / "script.txt").write_text(long_script, encoding="utf-8")
    job = parse_job("name: w\nidea: x\nasr: false\nmp3: false\nvideo: false\nintroductions: false\n"
                    "drafts: [{name: qa, category: qa, count: 1}]\n"
                    "variants: [{draft: qa, wpm: 180, minutes: 1}]\n")  # fmt: skip
    run_job(job, tmp_path, log=lambda s: None)
    take = Take(tmp_path / "recordings" / job.variants[0].label())

    def words(text):
        lines = [re.sub(r"^(Q\.|A\.)\s*", "", x) for x in text.splitlines()
                 if not x.startswith("BY ")]  # fmt: skip
        return re.findall(r"[a-z0-9']+", " ".join(lines).lower())

    # each sentence differs, so a line the pacer had made again counts once
    said = re.findall(r"[a-z0-9']+", " ".join(dict.fromkeys(spoken)).lower())
    key = words(take.answer_key.read_text(encoding="utf-8"))
    assert said == key == words(take.script.read_text(encoding="utf-8"))
    assert 100 < len(said) < len(words(long_script))  # really trimmed, and something's left


def test_a_stop_while_saving_the_speech_check_keeps_the_recording_whole(tmp_path, monkeypatch):
    """The check saves over a recording that later runs reuse. Stopped in the middle of that, the
    next run must find the old file, not half of a new one (2026-11-07 audit)."""
    import json

    import soundfile as sf

    import steno_dictation.pipeline.export as export_mod
    import steno_dictation.pipeline.validate as validate_mod
    import steno_dictation.tts as tts_mod
    from steno_dictation.jobs import run_job
    from steno_dictation.layout import Take

    pytest.importorskip("silero_vad")
    made, tones = [], _tones()

    class Voices:
        def synthesize_many(self, reqs):
            made.append(len(reqs))
            return tones(reqs)

    monkeypatch.setattr(tts_mod, "get_provider", lambda *a, **k: Voices())

    def offline(take):
        raise OSError("We couldn't connect to 'https://huggingface.co' to load this model")

    monkeypatch.setattr(validate_mod, "asr_validate", offline)
    d = tmp_path / "scripts" / "qa"
    d.mkdir(parents=True)
    (d / "script.txt").write_text("Q. Where were you that evening?\nA. At home all evening.\n" * 6,
                                  encoding="utf-8")  # fmt: skip
    job = parse_job("name: w\nidea: x\nasr: true\nmp3: false\nvideo: false\nintroductions: false\n"
                    "drafts: [{name: qa, category: qa, count: 1}]\n"
                    "variants: [{draft: qa, wpm: 180}]\n")  # fmt: skip
    run_job(job, tmp_path, log=lambda s: None)  # recorded; the check is still to do
    take = Take(tmp_path / "recordings" / "qa-180wpm")
    frames = sf.info(str(take.wav)).frames
    n = len(made)

    real_write = export_mod.sf.write

    def stopped_halfway(path, audio, rate):
        real_write(path, audio[: len(audio) // 3], rate)
        raise KeyboardInterrupt  # what a kill looks like from here: nothing after this line runs

    monkeypatch.setattr(validate_mod, "asr_validate", _fake_check())
    monkeypatch.setattr(export_mod.sf, "write", stopped_halfway)
    with pytest.raises(KeyboardInterrupt):
        run_job(job, tmp_path, log=lambda s: None)
    monkeypatch.setattr(export_mod.sf, "write", real_write)
    assert sf.info(str(take.wav)).frames == frames  # the whole old file
    json.loads(take.timeline.read_text(encoding="utf-8"))  # and readable

    run_job(job, tmp_path, log=lambda s: None)  # the next run finishes the check
    assert len(made) == n and sf.info(str(take.wav)).frames == frames
    assert json.loads(take.render.read_text(encoding="utf-8"))["checked"]


def test_words_the_speech_check_missed_are_a_warning_that_never_fails_the_recording(
    tmp_path, monkeypatch
):
    """The voice may have skipped words the answer key has: say where to listen (line, speaker
    label, time into the recording), never the words themselves (warnings are logged)."""
    import json

    import numpy as np

    import steno_dictation.pipeline.validate as validate_mod
    import steno_dictation.tts as tts_mod
    from steno_dictation.jobs import run_job
    from steno_dictation.layout import Take
    from steno_dictation.pipeline.validate import AsrValidation, Gap, WindowStats

    pytest.importorskip("silero_vad")
    tones = _tones()

    class Voices:
        def synthesize_many(self, reqs):
            return tones(reqs)

    def check_with_a_gap(take):
        return AsrValidation(WindowStats(np.array([0.0]), np.array([180.0]), 180, 0.12), 0.1,
                             0.9, "x", "fake",
                             [Gap(4, "A.", 4, 5.0, "secret words of the script")])  # fmt: skip

    monkeypatch.setattr(tts_mod, "get_provider", lambda *a, **k: Voices())
    monkeypatch.setattr(validate_mod, "asr_validate", check_with_a_gap)
    d = tmp_path / "scripts" / "qa"
    d.mkdir(parents=True)
    (d / "script.txt").write_text("Q. Where were you that evening?\nA. At home all evening.\n" * 6,
                                  encoding="utf-8")  # fmt: skip
    job = parse_job("name: w\nidea: x\nasr: true\nmp3: false\nvideo: false\nintroductions: false\n"
                    "drafts: [{name: qa, category: qa, count: 1}]\n"
                    "variants: [{draft: qa, wpm: 180}]\n")  # fmt: skip
    warnings, logged = [], []
    run_job(job, tmp_path, log=logged.append,
            events=lambda kind, **e: kind == "warning" and warnings.append(e["text"]))  # fmt: skip
    take = Take(tmp_path / "recordings" / "qa-180wpm")
    (msg,) = warnings
    assert msg.startswith(f"‘{take.media_name}’: the speech check didn't hear 4 words")
    assert "near line 4 (A.), about 0:05 into the recording" in msg
    assert "secret" not in "\n".join(logged)
    result = json.loads(take.result.read_text(encoding="utf-8"))
    assert result["asr"]["gap_count"] == 1 and result["passed"] is True  # pace only


def test_every_setting_survives_being_saved_and_read_back():
    """A run saves the job over the GUI's save target, so this round trip is the job file."""
    from steno_dictation.jobs import job_to_yaml

    job = parse_job("""
name: every-kind
idea: a dog bite
guidance: keep it short
method: actual
seed: 9
keep_names: true
include: [{term: cranium, min: 2}]
exclude: [smoke]
sources: [{text: "some notes"}, {url: "https://example.com/a"}]
voices: {Q: prosecutor}
llm: {provider: ollama, model: "gemma4:e4b", think: true}
briefs: {qa: "two witnesses"}
drafts: [{name: qa, category: qa, minutes: 3, wpm: 200, count: 2, speakers: 3}]
variants:
  - {draft: qa-1, wpm: 200, method: both, voices: {A: witness}}
  - {draft: qa-2, wpm: 180, noise_dbfs: -40.0, seed: 3, name: slower}
""")
    again = parse_job(job_to_yaml(job))
    assert again == job
    assert parse_job(job_to_yaml(again)) == again


@pytest.mark.parametrize("ok, said", [(True, "word rules met"), (False, "word rules not all met")])
def test_the_run_log_says_whether_a_script_met_its_word_rules(tmp_path, monkeypatch, ok, said):
    from types import SimpleNamespace

    from steno_dictation.jobs import run_job

    _writer_llm(monkeypatch)
    real = _Writer.generate

    def generate(self, req):
        res = real(self, req)
        res.keywords = SimpleNamespace(ok=ok, summary=lambda: "a summary")
        return res

    monkeypatch.setattr(_Writer, "generate", generate)
    job = parse_job("name: w\nidea: a fire\ndrafts: [{name: qa, count: 1}]\n")
    lines = []
    run_job(job, tmp_path, scripts_only=True, log=lines.append)
    assert any(line.endswith(f"words; {said}") for line in lines), lines


def test_a_setting_that_may_be_empty_still_has_to_be_the_right_kind():
    job = "idea: y\nvariants: [{wpm: 200, minutes: 1, seed: %s}]\n"
    assert parse_job(job % "7").variants[0].seed == 7
    assert parse_job(job % "").variants[0].seed is None
    with pytest.raises(JobError, match="'abc' should be a whole number"):
        parse_job(job % "abc")


def test_a_draft_set_holds_up_to_20_scripts():
    job = "idea: y\ndrafts: [{name: a, count: %d}]\n"
    assert parse_job(job % 20).drafts[0].count == 20
    with pytest.raises(JobError, match="21 is outside 1..20"):
        parse_job(job % 21)


# --- the speed lock (2026-12-16): a recording of a script set reads it at the set's WPM -------
def _locked_job(variants: str, wpm: float = 200, count: int = 1) -> str:
    return (f"name: lock\nidea: x\ndrafts: [{{name: qa, minutes: 5, wpm: {wpm:g}, "
            f"count: {count}}}]\nvariants:\n{variants}")  # fmt: skip


def test_older_job_files_record_at_the_speed_they_did():
    """No ``wpm_locked`` saved: a take at its set's WPM is locked (it follows the set from now
    on); one at another WPM, or at the default 225 by omission, keeps it, as it always did."""
    job = parse_job(_locked_job("  - {draft: qa, wpm: 200}\n  - {draft: qa, wpm: 180}\n"
                                "  - {draft: qa, name: plain}\n"))  # fmt: skip
    assert [(v.wpm, v.wpm_locked) for v in job.variants] == [
        (200, True), (180, False), (225, False)]  # fmt: skip


def test_a_locked_take_follows_its_set_and_an_unlocked_one_keeps_its_own():
    job = parse_job(_locked_job("  - {draft: qa, wpm_locked: true}\n"
                                "  - {draft: qa-2, wpm: 180, wpm_locked: true, name: stale}\n"
                                "  - {draft: qa, wpm: 200, wpm_locked: false, name: own}\n",
                                wpm=250, count=2))  # fmt: skip
    assert [(v.label(), v.wpm, v.wpm_locked) for v in job.variants] == [
        ("qa-1-250wpm", 250, True), ("qa-2-250wpm", 250, True),  # a whole set, each locked
        ("stale", 250, True),  # a WPM saved under a lock is the set's, not its own
        ("own-qa-1", 200, False), ("own-qa-2", 200, False),
    ]  # fmt: skip


def test_the_speed_lock_survives_saving_and_only_applies_to_script_sets():
    from steno_dictation.jobs import job_to_yaml

    job = parse_job(_locked_job("  - {draft: qa, wpm_locked: true}\n"
                                "  - {draft: qa, wpm: 260, wpm_locked: false}\n"
                                "  - {wpm: 190, minutes: 2, wpm_locked: true}\n"))  # fmt: skip
    again = parse_job(job_to_yaml(job))
    assert again == job
    assert [(v.wpm, v.wpm_locked) for v in again.variants] == [
        (200, True), (260, False), (190, True)]  # fmt: skip


def test_a_locked_take_is_recorded_and_trimmed_at_its_scripts_speed(tmp_path, monkeypatch):
    """``run_job`` paces every take at its effective WPM, so the CLI, batch, and GUI agree."""
    import steno_dictation.pipeline.pacing as pacing_mod
    import steno_dictation.tts as tts_mod
    from steno_dictation.jobs import recording_text, run_job

    class Paced(BaseException):  # past the run's error handling: the test has what it needs
        pass

    paced = []

    def pace(script, voices, cfg, **kw):
        paced.append(cfg.target_wpm)
        raise Paced

    monkeypatch.setattr(tts_mod, "get_provider", lambda engine, **k: _tone_tts([]))
    monkeypatch.setattr(pacing_mod, "pace_take", pace)
    out = tmp_path / "out"
    draft = out / "scripts" / "qa"
    draft.mkdir(parents=True)
    (draft / "script.txt").write_text("Q. Who called you that night?\nA. My sister did.\n" * 60,
                                      encoding="utf-8")  # fmt: skip
    job = parse_job(_locked_job("  - {draft: qa, wpm_locked: true, minutes: 1}\n", wpm=150))
    with pytest.raises(Paced):
        run_job(job, out, log=lambda s: None)
    assert paced == [150]
    from steno_dictation.generate.script_gen import script_words
    from steno_dictation.wordcount import CountMethod

    words = script_words(recording_text(job, job.variants[0], out), CountMethod.SYLLABIC)
    assert 135 <= words <= 165  # trimmed to 1 minute at the set's 150 WPM, not at 225


def test_a_speed_far_from_the_scripts_says_how_long_the_recording_runs():
    from steno_dictation.jobs import WPM_MISMATCH, speed_mismatch

    assert WPM_MISMATCH == 0.10
    assert speed_mismatch(5, 200, 200) == speed_mismatch(5, 200, 220) == ""  # 4.55 min: close
    assert speed_mismatch(5, 200, 250) == (
        "The script was written for 200 WPM (5 minutes, about 1,000 words). At 250 WPM the "
        "recording runs about 4 minutes instead of 5 minutes, and the results may not be "
        "what you expect.")  # fmt: skip
    assert "about 5.5 minutes instead of 5" in speed_mismatch(5, 200, 180)
    assert speed_mismatch(5, 200, 150, take_minutes=3) == ""  # trimmed to 3 minutes: still 3
    assert "about 2.5 minutes instead of 3" in speed_mismatch(3, 200, 240, take_minutes=3)


def test_the_write_step_says_what_minutes_and_wpm_ask_the_writer_for():
    from steno_dictation.generate.script_gen import writer_words
    from steno_dictation.jobs import length_text
    from steno_dictation.wordcount import CountMethod

    assert round(writer_words(1000, CountMethod.SYLLABIC)) == 909  # what the writer is told
    assert writer_words(1000, CountMethod.ACTUAL) == 1000
    assert length_text(5, 200) == (
        "5 minutes at 200 WPM → 1,000 words, counted the NCRA way (1.4 syllables = 1 word). "
        "The writer is asked for about 910 written words, then the script is trimmed to "
        "1,000.")  # fmt: skip
    assert length_text(5, 200, "actual", count=3) == (
        "5 minutes at 200 WPM → 1,000 words. The writer is asked for about 1,000 words each, "
        "then the script is trimmed to length.")  # fmt: skip


# --- 2026-12-23 bug sweep ----------------------------------------------------------------------
def _old_draft(tmp_path, monkeypatch):
    """A job whose one draft was written, then edited by hand: (job, out folder, script)."""
    from steno_dictation.jobs import run_job

    _writer_llm(monkeypatch)
    job = parse_job("name: w\nidea: a fire\ndrafts: [{name: qa, minutes: 1, wpm: 100}]\n")
    out = tmp_path / "out"
    run_job(job, out, scripts_only=True, log=lambda s: None)
    script = out / "scripts" / "qa" / "script.txt"
    script.write_text("Q. Mine?\nA. Edited by hand.\n", encoding="utf-8")
    return job, out, script


def test_a_failed_rewrite_leaves_the_old_script_as_it_was(tmp_path, monkeypatch):
    from steno_dictation.jobs import run_job
    from steno_dictation.llm import TruncatedOutput

    job, out, script = _old_draft(tmp_path, monkeypatch)
    before = {p.name: p.read_bytes() for p in script.parent.iterdir()}

    def cut_off(self, req):
        assert not script.exists()  # a run stopped now must not take the old one for the new
        raise TruncatedOutput("cut off")

    monkeypatch.setattr(_Writer, "generate", cut_off)
    with pytest.raises(TruncatedOutput):
        run_job(job, out, scripts_only=True, regenerate=True, log=lambda s: None)
    assert {p.name: p.read_bytes() for p in script.parent.iterdir()} == before
    assert not list((out / "earlier-scripts").glob("*"))


def test_a_rewrite_keeps_the_old_script_among_the_earlier_ones(tmp_path, monkeypatch):
    from steno_dictation.jobs import run_job

    job, out, script = _old_draft(tmp_path, monkeypatch)
    run_job(job, out, scripts_only=True, regenerate=True, log=lambda s: None)
    assert "Edited by hand" not in script.read_text(encoding="utf-8")
    kept = list((out / "earlier-scripts").glob("*/qa/script.txt"))
    assert [p.read_text(encoding="utf-8") for p in kept] == ["Q. Mine?\nA. Edited by hand.\n"]
    assert {"script.json", "made-from.yaml"} <= {p.name for p in kept[0].parent.iterdir()}


def test_a_script_that_came_out_short_is_a_warning(tmp_path, monkeypatch):
    from steno_dictation.jobs import run_job

    _writer_llm(monkeypatch)
    write = _Writer.generate

    def wrote(share):
        def generate(self, req):
            res = write(self, req)
            res.words = share * req.target_words
            return res

        monkeypatch.setattr(_Writer, "generate", generate)
        job = parse_job("name: w\nidea: a fire\ndrafts: [{name: qa, minutes: 1, wpm: 100}]\n")
        said = []
        run_job(job, tmp_path / str(share), scripts_only=True, log=lambda s: None,
                events=lambda kind, **d: kind == "warning" and said.append(d["text"]))  # fmt: skip
        return said

    said = wrote(0.8)
    assert len(said) == 1 and "‘qa’ came out short: 80 of 100 words" in said[0]
    assert wrote(1.0) == wrote(1.1) == []


@pytest.mark.parametrize(
    "picked",
    [{"A": "judge"}, {"THE COURT": "witness"}, {"MR. LEE": "judge"}, {"MR. LEE": "witness"}],
)
def test_a_voice_picked_for_one_person_is_not_given_to_another(picked):
    script = parse_script("THE COURT: Go on.\nBY MR. HARRIS:\nQ. Your name?\nA. Ann.\n"
                          "MR. LEE: Objection.\n")  # fmt: skip
    v = cast_voices(script, "qwen3tts", picked)
    assert picked.items() <= v.items() and len(set(v.values())) == len(v)


def test_a_voice_picked_for_the_witness_label_stays_the_witnesss():
    script = parse_script("Q. Your name?\nA. Ann.\nTHE WITNESS: Sorry.\n")
    v = cast_voices(script, "qwen3tts", {"THE WITNESS": "witness"})
    assert v["A"] == v["THE WITNESS"] == "witness"


@pytest.mark.parametrize(
    "bad, msg",
    [
        ("variants: 3", r"job.variants: '3' should be a list"),
        ("variants: [{}]\ninclude: 5", r"job.include: '5' should be a list"),
        ("drafts: [{name: QA}, {name: qa}]", "two drafts have the same name"),  # one folder
        ("variants: [{}]\nname: 'Smith v. Jones: cross'", "can't name the job's folder"),
        ("variants: [{}]\nname: ../x", "can't name the job's folder"),
        ("variants: [{}]\nname: ''", "can't name the job's folder"),
        ("variants: [{}]\nname: con", "can't name the job's folder"),
    ],
)
def test_parse_job_refuses_what_would_fail_later(bad, msg):
    with pytest.raises(JobError, match=msg):
        parse_job(f"idea: y\n{bad}\n")


def test_one_word_or_source_needs_no_list():
    text = "Testimony of Dr. Smith about the fire"
    job = parse_job(f"idea: y\nname: Müller v. Jones\ninclude: testify\nexclude: {{term: ash}}\n"
                    f"sources: ['{text}', 'C:\\my docs\\old.pages', brief.wpd, scan.PDF]\n"
                    "variants: [{}]\n")  # fmt: skip
    assert [k.term for k in job.include] == ["testify"] and job.exclude[0].term == "ash"
    assert [s.text for s in job.sources] == [text, None, None, None]
    assert [s.file for s in job.sources[1:]] == ["C:\\my docs\\old.pages", "brief.wpd", "scan.PDF"]


@pytest.mark.parametrize("encoding", ["cp1252", "utf-16", "utf-8-sig"])
def test_a_script_saved_by_an_older_windows_program_is_recorded_as_written(tmp_path, encoding):
    from steno_dictation.jobs import recording_text

    text = "Q. Where was Ann’s car?\nA. At the café.\n"
    script = tmp_path / "mine.txt"
    script.write_bytes(text.replace("\n", "\r\n").encode(encoding))
    job = parse_job(f"variants: [{{script: '{script.as_posix()}'}}]")
    assert recording_text(job, job.variants[0], tmp_path) == text


def _recorder(tmp_path, monkeypatch):
    """Runs a one-recording job (named "r") with a fake writer, voices, and speech check."""
    import steno_dictation.pipeline.validate as validate_mod
    import steno_dictation.tts as tts_mod
    from steno_dictation.jobs import run_job
    from steno_dictation.layout import Take

    pytest.importorskip("silero_vad")
    _writer_llm(monkeypatch)
    monkeypatch.setattr(tts_mod, "get_provider", lambda *a, **k: _tone_tts([]))
    monkeypatch.setattr(validate_mod, "asr_validate", _fake_asr)
    out = tmp_path / "out"

    def run(variant: str, drafts: str = "", idea: str = "a fire", name: str = "r") -> Take:
        job = parse_job(f"name: w\nidea: {idea}\nasr: false\nmp3: false\nvideo: false\n{drafts}"
                        f"variants: [{{name: {name}, wpm: 180{variant}}}]\n")  # fmt: skip
        run_job(job, out, log=lambda line: None)
        return Take(out / "recordings" / job.variants[-1].label())

    return out, run


@pytest.mark.parametrize("own_meta", [True, False])
def test_a_recording_switched_to_a_script_file_forgets_the_old_case(
        tmp_path, monkeypatch, own_meta):  # fmt: skip
    import json

    out, run = _recorder(tmp_path, monkeypatch)
    take = run("")
    written = take.script.read_text(encoding="utf-8")
    assert "Ann Lee" in take.meta.read_text(encoding="utf-8")
    mine = tmp_path / "Harbor Theft.txt"
    mine.write_text("Q. Who had the key?\nA. The harbor master.\n" * 3, encoding="utf-8")
    if own_meta:
        (tmp_path / "script.json").write_text(json.dumps({"topic": "Stolen Boat"}))
    take = run(f", script: '{mine.as_posix()}'")
    assert take.script.read_text(encoding="utf-8") == mine.read_text(encoding="utf-8")
    assert ("Stolen Boat" if own_meta else "Harbor Theft") in take.media_name
    if own_meta:
        assert json.loads(take.meta.read_text(encoding="utf-8")) == {"topic": "Stolen Boat"}
    else:
        assert not take.meta.exists()
    # the script it wrote for itself (perhaps edited by hand) is kept, not overwritten
    (kept,) = (out / "earlier-scripts").glob("*/r/script.txt")
    assert kept.read_text(encoding="utf-8") == written


def test_a_script_file_in_the_recordings_own_folder_stays_as_it_is(tmp_path, monkeypatch):
    out, run = _recorder(tmp_path, monkeypatch)
    take = run("")
    text, meta = take.script.read_bytes(), take.meta.read_bytes()
    run(f", script: '{take.script.as_posix()}'")
    assert (take.script.read_bytes(), take.meta.read_bytes()) == (text, meta)
    assert not take.copied.exists() and not (out / "earlier-scripts").exists()


@pytest.mark.parametrize("was", ["draft", "file"])
def test_a_copied_script_is_not_taken_for_the_recordings_own(tmp_path, monkeypatch, was):
    from steno_dictation.jobs import own_script_fits

    out, run = _recorder(tmp_path, monkeypatch)
    mine = tmp_path / "mine.txt"
    mine.write_text("Q. Who had the key?\nA. I did.\n" * 3, encoding="utf-8")
    take = (run(", draft: qa", "drafts: [{name: qa}]\n") if was == "draft"
            else run(f", script: '{mine.as_posix()}'"))  # fmt: skip
    copy, before = take.script.read_text(encoding="utf-8"), len(_Writer.requests)
    job = parse_job("name: w\nidea: a fire\nvariants: [{name: r, wpm: 180}]\n")
    assert not own_script_fits(job, job.variants[0], out)
    run("")
    assert len(_Writer.requests) == before + 1  # a new script is written
    assert take.script.read_text(encoding="utf-8") != copy
    assert own_script_fits(job, job.variants[0], out)
    run("")
    assert len(_Writer.requests) == before + 1  # and then kept: it's the recording's own


def test_a_copy_edited_by_hand_is_kept_as_the_recordings_script(tmp_path, monkeypatch):
    out, run = _recorder(tmp_path, monkeypatch)
    take = run(", draft: qa", "drafts: [{name: qa}]\n")
    take.script.write_text("Q. Edited by hand?\nA. Yes.\n", encoding="utf-8")
    before = len(_Writer.requests)
    run("")
    assert len(_Writer.requests) == before
    assert take.script.read_text(encoding="utf-8").startswith("Q. Edited by hand?")


def test_half_of_a_pair_keeps_the_pairs_script_only_while_the_job_fits(tmp_path, monkeypatch):
    from steno_dictation.jobs import own_script_fits

    out, run = _recorder(tmp_path, monkeypatch)
    take = run(", method: both")
    assert take.name == "r-actual"
    alone = "variants: [{name: r-actual, wpm: 180, method: actual}]\n"
    same = parse_job(f"name: w\nidea: a fire\n{alone}")
    other = parse_job(f"name: w\nidea: a flood\n{alone}")
    assert own_script_fits(same, same.variants[0], out)  # its script: not recorded again
    assert not own_script_fits(other, other.variants[0], out)


@pytest.mark.parametrize("first", ["https://example.com/story", "notes.txt"])
def test_pasted_source_text_is_never_opened_or_fetched(tmp_path, monkeypatch, first):
    import steno_dictation.generate.sources as sources
    from steno_dictation.jobs import Job, SourceSpec, load_job_sources

    def no_fetch(*a, **k):
        raise AssertionError("pasted text was fetched")

    monkeypatch.setattr(sources, "fetch_url", no_fetch)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "notes.txt").write_text("What the file says.", encoding="utf-8")
    text = first if first == "notes.txt" else f"{first}\nThe harbor burned."
    (doc,) = load_job_sources(Job(sources=[SourceSpec(text=text)]), tmp_path, lambda s: None)
    assert doc.text == text and doc.origin == "pasted text"


@pytest.mark.parametrize("attorney", ["MS. REED", "MR. HARRIS"])
def test_the_narrator_has_a_voice_of_their_own(attorney):
    script = parse_script(f"The hearing opened at nine.\nBY {attorney}:\nQ. Your name?\nA. Ann.\n"
                          "THE COURT: Go on.\nMS. OLSEN: Objection.\n")  # fmt: skip
    v = cast_voices(script, "qwen3tts", {})
    assert "NARRATOR" in v and len(set(v.values())) == len(v)
    alone = parse_script("Four score and seven years ago.\n")
    assert cast_voices(alone, "qwen3tts", {}) == {"NARRATOR": "defense"}  # readings: as before


def test_the_log_doesnt_name_the_people_in_a_script():
    """A run's log goes into problem reports."""
    from steno_dictation.jobs import _nameless

    assert [_nameless(s) for s in ("MR. ROE", "Q", "THE COURT")] == ["MR.", "Q", "THE COURT"]


# --- mutation sweep, 2026-12-31 ---------------------------------------------------------------
def test_lengths_near_20_minutes_and_under_one_are_rounded_once():
    from steno_dictation.jobs import about_minutes

    assert about_minutes(0.9) == "54 seconds"
    assert about_minutes(19.6) == "19.5 minutes" and about_minutes(20.4) == "20 minutes"


def test_a_set_of_two_scripts_says_each():
    from steno_dictation.jobs import length_text

    assert "words each, then" in length_text(5, 200, count=2)
    assert "each" not in length_text(5, 200)


@pytest.mark.parametrize("seed, ok", [
    (10**18 - 1, True), (-(10**18 - 1), True), (10**18, False), (-(10**18), False),
])  # fmt: skip
def test_a_repeat_number_has_at_most_18_digits(seed, ok):
    text = f"idea: y\nseed: {seed}\nvariants: [{{}}]\n"
    if ok:
        assert parse_job(text).seed == seed
    else:
        with pytest.raises(JobError, match="at most 18 digits"):
            parse_job(text)


def test_a_source_of_one_word_or_ending_in_a_file_name_is_text():
    text = "The report says it was all in server.cfg"
    job = parse_job(f"idea: y\nsources: [arson, '{text}']\nvariants: [{{}}]\n")
    assert [s.text for s in job.sources] == ["arson", text]


@pytest.mark.parametrize("name", [
    "COM1", "com9", "LPT1", "lpt9.old", "NUL.fire", "' fire'", "'fire '", "fire.", "'. .'",
])  # fmt: skip
def test_a_job_name_windows_cant_use_for_a_folder_is_refused(name):
    with pytest.raises(JobError, match="can't name the job's folder"):
        parse_job(f"name: {name}\nidea: y\nvariants: [{{}}]\n")


@pytest.mark.parametrize("name", ["COM10", "fire.nul", ".fire", "Smith v. Jones"])
def test_job_names_that_only_look_like_trouble_are_kept(name):
    assert parse_job(f"name: {name}\nidea: y\nvariants: [{{}}]\n").name == name


def test_how_long_a_recording_runs_follows_its_script_and_speed(tmp_path):
    """For the cost of a rented GPU and the disk space a run needs."""
    from steno_dictation.jobs import Job, Variant, recording_minutes

    script = tmp_path / "s.txt"  # 99 words
    script.write_text("Q. Where were you that night?\nA. I was at home.\n" * 11, encoding="utf-8")
    job = parse_job(f"idea: y\nmethod: actual\ndrafts: [{{name: qa, minutes: 5, wpm: 225}}]\n"
                    f"variants:\n  - {{draft: qa, wpm: 200, wpm_locked: false}}\n"
                    f"  - {{draft: qa, minutes: 2}}\n"
                    f"  - {{script: '{script.as_posix()}', wpm: 200}}\n")  # fmt: skip
    slower, trimmed, file = job.variants
    assert recording_minutes(job, slower) == pytest.approx(5.625)
    assert recording_minutes(job, trimmed) == 2
    assert recording_minutes(job, file) == pytest.approx(0.495)
    assert recording_minutes(job, file, quick=False) == pytest.approx(0.495)
    # a recording that doesn't say how words are counted goes by the job
    in_code = Variant(script=str(script), wpm=200)
    actual = recording_minutes(Job(method="actual"), in_code)
    assert actual == pytest.approx(0.495)
    for quick in (True, False):
        assert recording_minutes(Job(method="syllabic"), in_code, quick) != pytest.approx(actual)


def test_a_script_says_which_instructions_it_was_written_with(tmp_path, monkeypatch):
    from steno_dictation.jobs import own_script_fits, run_job

    _writer_llm(monkeypatch)
    take = "variants: [{name: r, category: qa}]\n"
    plain = parse_job(f"name: w\nidea: a fire\n{take}")
    own = parse_job(f"name: w\nidea: a fire\nbriefs: {{qa: Only hostile witnesses.}}\n{take}")
    run_job(own, tmp_path, scripts_only=True, log=lambda s: None)
    made = tmp_path / "recordings" / "r" / "made-from.yaml"
    assert yaml.safe_load(made.read_text(encoding="utf-8"))["instructions"] == (
        "Only hostile witnesses."
    )
    assert own_script_fits(own, own.variants[0], tmp_path)
    assert not own_script_fits(plain, plain.variants[0], tmp_path)


def test_a_first_script_that_fails_says_what_the_writer_said(tmp_path, monkeypatch):
    """There's no old script to put back, and looking for one mustn't hide the reason."""
    from steno_dictation.jobs import run_job
    from steno_dictation.llm import TruncatedOutput

    _writer_llm(monkeypatch)

    def cut_off(self, req):
        raise TruncatedOutput("cut off")

    monkeypatch.setattr(_Writer, "generate", cut_off)
    job = parse_job("name: w\nidea: a fire\ndrafts: [{name: qa, minutes: 1, wpm: 100}]\n")
    with pytest.raises(TruncatedOutput, match="cut off"):
        run_job(job, tmp_path, scripts_only=True, log=lambda s: None)
    assert not (tmp_path / "scripts" / "qa" / "script.txt").exists()


def test_a_missed_words_warning_counts_the_introductions(tmp_path, monkeypatch):
    """The time it gives is the recording's, which starts with the speakers' introductions."""
    import json
    import re

    import numpy as np

    import steno_dictation.pipeline.validate as validate_mod
    import steno_dictation.tts as tts_mod
    from steno_dictation.jobs import run_job
    from steno_dictation.layout import Take
    from steno_dictation.pipeline.validate import AsrValidation, Gap, WindowStats

    pytest.importorskip("silero_vad")
    monkeypatch.setattr(tts_mod, "get_provider", lambda *a, **k: _tone_tts([]))
    stats = WindowStats(np.array([0.0]), np.array([180.0]), 180, 0.12)
    monkeypatch.setattr(validate_mod, "asr_validate", lambda take: AsrValidation(
        stats, 0.1, 0.9, "x", "fake", [Gap(4, "A.", 4, 5.0, "x")]))  # fmt: skip
    script = tmp_path / "s.txt"
    script.write_text("Q. Where were you?\nA. At home all evening.\n" * 6, encoding="utf-8")
    job = parse_job(f"name: w\nmp3: false\nintroductions: true\n"
                    f"variants: [{{script: '{script.as_posix()}', name: r}}]\n")  # fmt: skip
    warned = []
    run_job(job, tmp_path, log=lambda s: None, events=_warnings(warned))
    timeline = Take(tmp_path / "recordings" / "r").timeline.read_text(encoding="utf-8")
    at = json.loads(timeline)["intro_s"] + 5.0
    ((minutes, seconds),) = re.findall(r"about (\d+):(\d\d) into", warned[0])
    assert int(minutes) * 60 + int(seconds) == pytest.approx(at, abs=1)


def test_every_video_failing_says_why_and_so_does_some_of_them(three_takes, monkeypatch):
    import steno_dictation.video as video_mod

    s = three_takes
    reasons = {s.labels[0]: OSError(28, "No space left on device"),
               s.labels[1]: RuntimeError("something else")}  # fmt: skip

    def warned():
        return [d["text"] for kind, d in s.events if kind == "warning"]

    def make_video(d, log):
        if (e := reasons.get(Path(d).name)) is not None:
            raise e

    monkeypatch.setattr(video_mod, "make_video", make_video)
    s.run()
    (text,) = warned()
    names = [t.media_name for t in s.takes]
    assert f"‘{names[0]}’, ‘{names[1]}’" in text and names[2] not in text
    assert "The disk is full." in text  # the first one's reason
    assert "The others were made" in text
    reasons[s.labels[2]] = RuntimeError("something else")
    s.run()
    (text,) = warned()
    assert text.startswith("The videos couldn't be made. ") and names[0] not in text
    assert "The disk is full." in text


def test_a_video_saved_by_a_title_card_isnt_the_last_one_made(tmp_path, monkeypatch):
    import steno_dictation.jobs as jobs
    import steno_dictation.video as video_mod

    made = []

    def make_video(take_dir, log=print, scenes=None):
        if scenes is None and Path(take_dir).name == "a":
            raise RuntimeError("ffmpeg failed (1): Invalid PNG")
        made.append(Path(take_dir).name)

    monkeypatch.setattr(video_mod, "make_video", make_video)
    monkeypatch.setattr(jobs, "_draw_pictures", lambda *a: None)
    job = parse_job("idea: x\nillustrate: true\nvariants: [{}]\n")
    dirs = [tmp_path / n for n in "abc"]
    assert jobs._make_videos(job, dirs, lambda s: None, lambda k, **d: None) == []
    assert made == ["a", "b", "c"]


def test_a_recording_off_its_pace_is_saved_with_a_warning_that_names_it(three_takes, monkeypatch):
    import numpy as np

    import steno_dictation.pipeline.validate as validate_mod
    from steno_dictation.pipeline.validate import WindowStats

    uneven = WindowStats(np.array([0.0, 30.0]), np.array([120.0, 180.0]), 180, 0.12)
    monkeypatch.setattr(validate_mod, "timeline_windows", lambda take: uneven)
    s = three_takes
    s.run()
    warned = [d["text"] for kind, d in s.events if kind == "warning" and "isn't at" in d["text"]]
    assert len(warned) == 3 and all(t.wav.is_file() for t in s.takes)
    for t, text, wpm in zip(s.takes, warned, (180, 200, 190), strict=True):
        assert text.startswith(f"‘{t.media_name}’ isn't at {wpm} WPM")
        assert "run from 120 to 180 WPM" in text


def test_a_pairs_second_half_keeps_its_script_run_after_run(tmp_path, monkeypatch):
    """Its text is its NCRA twin's: nothing of its own to set aside, or to lose."""
    out, run = _recorder(tmp_path, monkeypatch)
    actual = run(", method: both")
    ncra = out / "recordings" / "r-ncra" / "script.txt"
    for text in (ncra.read_text(encoding="utf-8"), "Q. Edited by hand?\nA. Yes, it was.\n"):
        ncra.write_text(text, encoding="utf-8")
        run(", method: both")
        assert actual.script.read_text(encoding="utf-8") == text
        assert not (out / "earlier-scripts").exists()


def test_temperatures_left_empty_are_the_usual_ones():
    text = "idea: y\ndrafts: [{{name: qa, count: 2{}}}]\n"
    assert parse_job(text.format(", temperatures: ")).drafts == parse_job(text.format("")).drafts
