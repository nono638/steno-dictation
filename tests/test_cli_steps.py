"""``steno take``, ``check``, ``pictures``, ``video``, ``mp3``, ``youtube``: one step at a time, on
real recording folders (made once by a real run with a fake engine). Fakes stand in only for the
models: the voices, Whisper, the writer, and the picture engine."""

import json
import re
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
import soundfile as sf

from steno_dictation import cli, layout
from steno_dictation.cli import main
from steno_dictation.commands import steps
from steno_dictation.commands.steps import recordings
from steno_dictation.errors import UserError
from steno_dictation.layout import Take

QA = "BY MR. ROE:\n" + "Q. Where were you on the night of the fire?\nA. At home all evening.\n" * 12
ROE = {"designation": "MR. ROE", "name": "Mr. Roe", "role": "examining attorney"}
MARY = {"designation": "A", "name": "Mary Jones", "role": "witness", "gender": "female"}
META = {"caption": "State v. Doe", "topic": "Warehouse Fire", "category": "qa",
        "cast": [ROE, MARY], "llm": "fake"}  # fmt: skip


class ToneTTS:
    """Says every line as a tone as long as the line's words take at an easy pace."""

    name, loaded = "fake", 0

    def __init__(self, notes=None):
        self.notes = notes if notes is not None else []

    def synthesize_many(self, reqs):
        import numpy as np

        from steno_dictation.tts.base import SynthesisResult

        self.notes += [r[0] for r in reqs]
        out = []
        for text, _voice, speed in reqs:
            t = np.arange(int(0.4 * len(text.split()) / speed * 24000)) / 24000
            out.append(SynthesisResult((0.3 * np.sin(1382 * t)).astype(np.float32), 24000))
        return out

    def unload(self):
        self.notes.append("voices unloaded")


class Whisper:
    """Hears exactly what was recorded, or as ``ear`` changes it: words -> words."""

    backend = "fake"
    take: Take | None = None
    models: list = []

    @staticmethod
    def ear(words):
        return words

    def __init__(self, model="base.en"):
        Whisper.models.append(model)

    def transcribe_words(self, audio, sr):
        # which recording this is: the one as long as this audio
        for f in Whisper.folders:
            tl = json.loads(Take(f).timeline.read_text(encoding="utf-8"))
            info = sf.info(str(Take(f).wav))
            if abs(info.frames - round(tl["intro_s"] * info.samplerate) - len(audio)) <= 24:
                break
        else:
            raise AssertionError("the speech check got audio that no recording has")
        out = []
        for u in tl["utterances"]:
            words = u["text"].split()
            step = (u["end_s"] - u["start_s"]) / len(words)
            out += [(u["start_s"] + i * step, u["start_s"] + (i + 1) * step, w)
                    for i, w in enumerate(words)]  # fmt: skip
        return Whisper.ear(out)

    def unload(self):
        pass


def _no_whisper(model="base.en"):
    raise OSError("We couldn't connect to 'https://huggingface.co' to load this model")


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    """A job's folder after a real run: two recordings with introductions and MP3s, one of the
    job's own script and one of a script file, whose speech check couldn't run."""
    import steno_dictation.asr.whisper as whisper
    import steno_dictation.tts as tts
    from steno_dictation.jobs import parse_job, run_job

    pytest.importorskip("silero_vad")
    root = tmp_path_factory.mktemp("made")
    out = root / "demo"
    draft = layout.draft_dir(out, "qa")
    draft.mkdir(parents=True)
    (draft / "script.txt").write_text(QA, encoding="utf-8")
    (draft / "script.json").write_text(json.dumps(META), encoding="utf-8")
    own = root / "burglary.txt"
    own.write_text(QA.replace("fire", "burglary").replace("evening", "evening long"),
                   encoding="utf-8")  # fmt: skip
    job = parse_job("name: demo\nidea: x\nintroductions: true\n"
                    "drafts: [{name: qa, wpm: 150}]\n"
                    "variants: [{draft: qa, name: a, wpm: 150},\n"
                    f"           {{script: '{own.as_posix()}', name: b, wpm: 150}}]\n")  # fmt: skip
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(tts, "get_provider", lambda *a, **k: ToneTTS())
        mp.setattr(whisper, "WhisperASR", _no_whisper)
        mp.setattr("steno_dictation.jobs.CHECK_RETRY_PAUSE_S", 0.0)
        run_job(job, out, log=lambda s: None)
    return SimpleNamespace(folder=out, job=job)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """No real outputs folder, and run locks of this test's own."""
    import steno_dictation.asr.whisper as whisper
    import steno_dictation.service.jobservice as js

    real = js.RunLocks
    monkeypatch.setattr(layout, "OUTPUT_DIR", tmp_path / "outputs")
    monkeypatch.setattr(cli, "OUTPUT_DIR", tmp_path / "outputs")
    monkeypatch.setattr(js, "RunLocks", lambda out: real(out, tmp_path / "run.lock"))
    monkeypatch.setattr(whisper, "WhisperASR", Whisper)
    monkeypatch.setattr(Whisper, "models", [])
    monkeypatch.setattr(Whisper, "folders", [], raising=False)


@pytest.fixture
def demo(made, tmp_path):
    """The job in this test's outputs folder: ``a`` and ``b`` are its recordings."""
    folder = tmp_path / "outputs" / "jobs" / "demo"
    shutil.copytree(made.folder, folder)
    a, b = (Take(folder / "recordings" / n) for n in "ab")
    Whisper.folders = [a.folder, b.folder]
    return SimpleNamespace(folder=folder, a=a, b=b)


def _files(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*"))
            if p.is_file() and p.name != ".run.lock"}  # fmt: skip


def _hold(folder: Path):
    """A run (another program's, say) working in ``folder``."""
    from steno_dictation.service.locks import FileLock

    lock = FileLock(folder / ".run.lock")
    lock.acquire("another run")
    return lock


# --- which recordings ------------------------------------------------------------------------
def test_a_recording_can_be_named_by_its_folder_its_files_or_its_job(demo, monkeypatch):
    a, b = demo.a.folder, demo.b.folder
    both = [["demo"], [str(demo.folder)], [str(demo.folder / "media")],
            [str(demo.folder / "recordings")], [str(a), str(b)]]  # fmt: skip
    for args in both:
        assert recordings(args) == [a, b], args
    demo.a.video.write_bytes(b"mp4")
    for file in (demo.a.mp3, demo.a.video, demo.a.answer_key, demo.a.youtube, demo.a.wav):
        assert recordings([str(file)]) == [a], file
    assert recordings([str(b), "demo", str(demo.b.mp3)]) == [b, a]  # each once, in order
    monkeypatch.chdir(a)
    assert recordings(["."]) == [a]


def test_a_name_that_is_no_recording_says_what_to_give(demo, tmp_path):
    (demo.folder / "media" / "stray.mp3").write_bytes(b"")
    empty = tmp_path / "outputs" / "jobs" / "new"
    empty.mkdir()
    for arg, said in [("nope", "There's no recording or job called ‘nope’"),
                      (str(tmp_path), "is not a recording folder"),
                      (str(demo.folder / "media" / "stray.mp3"), "isn't one of a recording's"),
                      ("new", "The job ‘new’ has no finished recordings yet")]:  # fmt: skip
        with pytest.raises(UserError, match=said):
            recordings([arg])


def test_the_folders_inside_a_recording_are_left_alone(demo):
    """details/ holds a timeline.json, as a whole recording's folder did in the first versions."""
    before = _files(demo.folder)
    for arg in (demo.a.details, demo.a.result):
        with pytest.raises(UserError):
            recordings([str(arg)])
    assert _files(demo.folder) == before


def _old_job(tmp_path) -> Path:
    """A job folder as the first versions made them: recordings at its top."""
    job = tmp_path / "outputs" / "jobs" / "old"
    take = job / "qa-1"
    take.mkdir(parents=True)
    (take / "take.wav").write_bytes(b"wav")
    (take / "take.mp3").write_bytes(b"mp3")
    (take / "script.txt").write_text("Q. Hi.\n", encoding="utf-8")
    utts = [{"speaker": "Q", "voice": "v", "text": "Hi.", "start_s": 0, "end_s": 1}]
    (take / "timeline.json").write_text(json.dumps({"target_wpm": 180, "utterances": utts}),
                                        encoding="utf-8")  # fmt: skip
    return job


@pytest.mark.parametrize("arg", ["old", "{job}", "{job}/qa-1"])
def test_a_job_from_an_earlier_version_gets_todays_layout_first(tmp_path, arg):
    job = _old_job(tmp_path)
    assert recordings([arg.format(job=job)]) == [job / "recordings" / "qa-1"]
    assert Take(job / "recordings" / "qa-1").mp3.parent == job / "media"


def test_a_folder_a_run_is_using_is_not_rearranged(tmp_path):
    job = _old_job(tmp_path)
    before = _files(job)
    lock = _hold(job)
    try:
        with pytest.raises(UserError, match="no finished recordings yet"):
            recordings(["old"])
    finally:
        lock.release()
    assert _files(job) == before


def test_a_folder_that_isnt_a_job_is_never_rearranged(tmp_path):
    """migrate_job would move any subfolder with a script.txt."""
    mine = tmp_path / "Desktop"
    (mine / "homework").mkdir(parents=True)
    (mine / "homework" / "script.txt").write_text("Q. Hi.\n", encoding="utf-8")
    with pytest.raises(UserError, match="not a recording folder"):
        recordings([str(mine)])
    assert [p.name for p in mine.iterdir()] == ["homework"]


# --- check -----------------------------------------------------------------------------------
CHECK_CHANGES = {"details/result.json", "details/windows.csv", "details/render.json", "report.md"}


def test_a_check_saves_what_a_runs_own_check_saves(demo, made, tmp_path, capsys):
    from steno_dictation.jobs import run_job

    again = tmp_path / "again"
    shutil.copytree(made.folder, again)
    Whisper.folders = [Take(again / "recordings" / n).folder for n in "ab"]
    run_job(made.job, again, log=lambda s: None)  # checks them: the last run couldn't
    Whisper.folders = [demo.a.folder, demo.b.folder]
    assert main(["check", "demo", "--asr-model", "small.en"]) == 0
    assert Whisper.models == ["base.en", "base.en", "small.en", "small.en"]
    for part in ("recordings", "media"):
        assert _files(demo.folder / part) == _files(again / part)
    said = capsys.readouterr().out
    assert said.count("on pace") == 4 and said.count("words heard right: 100.0%") == 2


def test_a_check_changes_nothing_else_of_a_recording(demo, monkeypatch):
    """Its audio, media files and their name, pictures, script, and what it was made from."""
    # the name a new export wouldn't pick any more, a video, pictures, a third remake
    for old in (demo.a.mp3, demo.a.answer_key, demo.a.youtube):
        old.rename(old.with_name(old.name.replace("Fire", "Fire (2)")))
    name = demo.a.media_name.replace("Fire", "Fire (2)")
    demo.a.media_file.write_text(json.dumps({"name": name}), encoding="utf-8")
    demo.a.video.write_bytes(b"the video")
    demo.a.pictures.mkdir()
    (demo.a.pictures / "scene_01.png").write_bytes(b"png")
    state = {**json.loads(demo.a.render.read_text(encoding="utf-8")), "remakes": 3}
    demo.a.render.write_text(json.dumps(state), encoding="utf-8")
    before = _files(demo.folder)
    # heard a little slow at the end, so the YouTube text's "within N%" changes too
    monkeypatch.setattr(Whisper, "ear", staticmethod(
        lambda words: [(s * 1.05, e * 1.05, w) for s, e, w in words]))  # fmt: skip

    assert main(["check", str(demo.a.folder)]) == 0

    after = _files(demo.folder)
    changed = {k for k in before | after if before.get(k) != after.get(k)}
    youtube = demo.a.youtube.relative_to(demo.folder).as_posix()
    assert changed == {f"recordings/a/{f}" for f in CHECK_CHANGES} | {youtube}
    assert demo.a.media_name == name and demo.a.video.read_bytes() == b"the video"
    assert json.loads(demo.a.render.read_text(encoding="utf-8")) == {**state, "checked": True}
    result = json.loads(demo.a.result.read_text(encoding="utf-8"))
    assert result["asr"]["wer"] == 0 and result["intro_s"] > 3  # introductions still there
    assert "Case: State v. Doe" in demo.a.youtube.read_text(encoding="utf-8")


def test_a_check_leaves_a_youtube_text_edited_by_hand_alone(demo):
    mine = "Title:\nJosé’s own title\n".encode("cp1252")  # as an older editor saves it
    demo.b.youtube.write_bytes(mine)
    assert "burglary" in demo.b.media_name.lower()  # named for its script file, still
    assert main(["check", "demo"]) == 0
    assert demo.b.youtube.read_bytes() == mine
    assert "burglary" in demo.b.media_name.lower() and demo.b.mp3.is_file()


def test_a_script_changed_since_is_checked_against_the_answer_key(demo):
    demo.a.script.write_text("Q. Something else entirely?\nA. Yes.\n", encoding="utf-8")
    demo.b.script.unlink()  # moved to earlier-scripts, say
    assert main(["check", "demo"]) == 0
    result = json.loads(demo.a.result.read_text(encoding="utf-8"))
    assert result["asr"]["wer"] == 0 and result["actual_words"] > 100
    assert "Something else" in demo.a.script.read_text(encoding="utf-8")


def test_words_the_voice_skipped_and_an_uneven_pace(demo, monkeypatch, capsys):
    monkeypatch.setattr(Whisper, "ear", staticmethod(lambda words: words[:20] + words[30:]))
    assert main(["check", str(demo.a.folder)]) == 0  # a skip is a warning, never a failure
    said = capsys.readouterr().out
    assert "warning: ‘150wpm" in said and "didn't hear" in said and "into the recording" in said
    assert "words heard right: 100.0%" not in said

    # everything heard in the first half of its time: twice as fast, then nothing
    monkeypatch.setattr(Whisper, "ear", staticmethod(
        lambda words: [(s / 2, e / 2, w) for s, e, w in words]))  # fmt: skip
    assert main(["check", str(demo.a.folder)]) == 2
    assert "by the speech check, off pace" in capsys.readouterr().out
    assert json.loads(demo.a.result.read_text(encoding="utf-8"))["passed"] is False


def test_timing_only_listens_to_nothing_and_saves_nothing(demo, capsys):
    before = _files(demo.folder)
    assert main(["check", "demo", "--timing-only"]) == 0
    assert Whisper.models == [] and _files(demo.folder) == before
    assert capsys.readouterr().out.count("by its own timing, on pace") == 2


@pytest.mark.parametrize("breaks", ["no state", "another version's settings"])
def test_a_recording_that_cant_be_checked_says_so_and_the_rest_are(demo, capsys, breaks):
    if breaks == "no state":
        demo.a.render.unlink()
    else:
        demo.a.render.write_text('{"config": {"gone": 1, "method": "syllabic", "pauses": {}}}',
                                 encoding="utf-8")  # fmt: skip
    before = _files(demo.a.folder)
    assert main(["check", "missing", "demo"]) == 1
    out, err = capsys.readouterr()
    assert "There's no recording or job called ‘missing’" in out
    assert "can't be checked: what a check needs wasn't saved with it" in out
    assert "Traceback" not in out + err and _files(demo.a.folder) == before
    assert json.loads(demo.b.render.read_text(encoding="utf-8"))["checked"] is True


def test_a_speech_check_that_cant_run_leaves_the_recording_as_it_was(demo, monkeypatch, capsys):
    monkeypatch.setattr("steno_dictation.asr.whisper.WhisperASR", _no_whisper)
    before = _files(demo.folder)
    assert main(["check", "demo"]) == 1
    assert capsys.readouterr().out.count("Check the internet connection") == 2
    assert _files(demo.folder) == before


def test_nothing_listens_while_another_run_has_the_graphics_card(demo, tmp_path, capsys):
    from steno_dictation.service.locks import FileLock

    run = FileLock(tmp_path / "run.lock")
    run.acquire("steno batch other")
    try:
        assert main(["check", "demo"]) == 1
    finally:
        run.release()
    assert "another run is active on this computer" in capsys.readouterr().out
    assert Whisper.models == []
    assert main(["check", "demo"]) == 0 and main(["check", "demo"]) == 0  # each lets go again


# --- pictures --------------------------------------------------------------------------------
@pytest.fixture
def studio(monkeypatch):
    """The writer and the picture engine: ``order`` says what ran when; ``fail_on`` makes the
    engine stop at a prompt with that word in it."""
    import steno_dictation.imagegen as imagegen
    import steno_dictation.llm as llm

    s = SimpleNamespace(order=[], drawn=[], asked=[], fail_on=None, scenes=["a pier", "a barn"],
                        ready=(True, ""), memory=None, local=True)  # fmt: skip

    class Writer:
        name, model = "fake", "fake-1"
        local = property(lambda self: s.local)

        def chat(self, messages, *, schema=None, **kw):
            s.order.append("described")
            if s.scenes is None:
                raise llm.LLMUnavailable("Ollama isn't running.")
            return llm.ChatResult(json.dumps({"scenes": s.scenes}), "fake")

        def unload(self):
            s.order.append("writer unloaded")

    class Images:
        def __init__(self):
            s.order.append("picture engine loaded")

        def prepare(self, prompts):
            pass

        def generate(self, items):
            for it in items:
                if s.fail_on and s.fail_on in it["prompt"]:
                    raise RuntimeError("imagegen worker: out of memory")
                s.drawn.append((it["prompt"].split(" Editorial")[0], it["seed"]))
                Path(it["out"]).write_bytes(f"picture {len(s.drawn)}".encode())

        def unload(self):
            s.order.append("picture engine unloaded")

    monkeypatch.setattr(llm, "get_llm", lambda *a, **k: s.asked.append((a, k)) or Writer())
    monkeypatch.setattr(imagegen, "ImageGenerator", Images)
    monkeypatch.setattr(imagegen, "availability", lambda: s.ready)
    monkeypatch.setattr(imagegen, "memory_problem", lambda: s.memory)
    return s


def _plan(take: Take) -> dict:
    return json.loads(take.illustrations.read_text(encoding="utf-8"))


def _prompt(take: Take, new: str) -> None:
    plan = _plan(take)
    plan["scenes"][0]["prompt"] = new
    take.illustrations.write_text(json.dumps(plan), encoding="utf-8")


def test_pictures_are_described_then_drawn_with_one_model_at_a_time(demo, studio, capsys):
    from steno_dictation.illustrate import scenes_for_video

    assert main(["pictures", "demo", "--seed", "7", "--llm-model", "big"]) == 0
    assert studio.order == ["described", "described", "writer unloaded", "picture engine loaded",
                            "picture engine unloaded"]  # fmt: skip
    assert studio.asked == [(("ollama", "big", None), {"think": False})]
    assert {seed for _, seed in studio.drawn} <= {7, 8}
    assert scenes_for_video(demo.a.folder) and scenes_for_video(demo.b.folder)
    assert "Next: steno video" in capsys.readouterr().out
    n = len(studio.order)
    assert main(["pictures", "demo"]) == 0  # all there: no model loads
    assert len(studio.order) == n and "already has its pictures" in capsys.readouterr().out


def test_descriptions_can_be_changed_before_they_are_drawn(demo, studio, capsys):
    a = str(demo.a.folder)
    assert main(["pictures", a, "--describe-only"]) == 0
    out = capsys.readouterr().out
    assert (
        studio.drawn == [] and str(demo.a.illustrations) in out and "without --describe-only" in out
    )
    _prompt(demo.a, "a lighthouse")
    assert main(["pictures", a, "--describe-only"]) == 0  # has them: keeps the change
    assert main(["pictures", a]) == 0
    assert studio.drawn[0][0] == "a lighthouse" and studio.order.count("described") == 1


def test_a_typo_in_the_descriptions_never_costs_the_changes(demo, studio, capsys):
    assert main(["pictures", "demo", "--describe-only"]) == 0
    broken = demo.a.illustrations.read_text(encoding="utf-8").replace('"a pier"', '"a lighthouse')
    demo.a.illustrations.write_text(broken, encoding="utf-8")
    assert main(["pictures", "demo"]) == 1
    said = capsys.readouterr().out
    assert "can't be read (line" in said and str(demo.a.illustrations) in said
    assert demo.a.illustrations.read_text(encoding="utf-8") == broken
    assert (demo.b.pictures / "scene_01.png").is_file()  # the other one's were drawn


def test_redo_draws_the_same_descriptions_anew(demo, studio):
    a = str(demo.a.folder)
    assert main(["pictures", a]) == 0
    _prompt(demo.a, "a lighthouse")
    old, studio.drawn[:] = list(studio.drawn), []
    assert main(["pictures", a, "--redo"]) == 0
    assert studio.order.count("described") == 1 and studio.drawn[0][0] == "a lighthouse"
    assert studio.drawn[0][1] != old[0][1]  # or the same picture would come out again
    studio.scenes = ["a river"]
    assert main(["pictures", a, "--redo", "--describe-only"]) == 0
    assert {s["prompt"] for s in _plan(demo.a)["scenes"]} == {"a river"}
    assert sorted(p.name for p in demo.a.pictures.iterdir()) == ["illustrations.json"]
    assert {p.name for p in demo.a.folder.iterdir()} >= {"pictures"}
    assert not (demo.a.folder / "pictures-old").exists()


@pytest.mark.parametrize("what", ["writer", "engine"])
def test_redo_that_fails_puts_the_old_pictures_back(demo, studio, capsys, what):
    assert main(["pictures", "demo"]) == 0
    before = _files(demo.folder)
    if what == "writer":
        studio.scenes = None
        argv, said = ["--describe-only"], "Ollama isn't running"
    else:
        studio.fail_on, argv, said = "pier", [], "ran out of memory while drawing"
    assert main(["pictures", "demo", "--redo", *argv]) == 1
    assert said in capsys.readouterr().out and _files(demo.folder) == before


def test_one_recordings_pictures_failing_doesnt_stop_the_others(demo, studio, capsys):
    assert main(["pictures", "demo", "--describe-only"]) == 0
    _prompt(demo.a, "a volcano")
    studio.fail_on = "volcano"
    assert main(["pictures", "demo"]) == 1
    assert not (demo.a.pictures / "scene_01.png").exists()
    assert (demo.b.pictures / "scene_01.png").is_file()
    assert studio.order[-1] == "picture engine unloaded"
    out = capsys.readouterr().out
    assert f"picture(s) in {demo.b.pictures}" in out
    assert (
        f"Not done: ‘{demo.a.media_name}’" in out and "Not done: ‘150wpm Q&A 2-voice B" not in out
    )


@pytest.mark.parametrize("ready, memory", [
    ((False, "the picture engine isn't installed"), None),
    ((True, ""), "the graphics card has 1.0 GB of memory free"),
])  # fmt: skip
def test_pictures_that_cant_be_drawn_say_why_before_any_model_loads(demo, studio, capsys, ready,
                                                                    memory):  # fmt: skip
    studio.ready, studio.memory = ready, memory
    assert main(["pictures", "demo"]) == 1
    assert f"The pictures can't be drawn: {ready[1] or memory}." in capsys.readouterr().out
    assert studio.order == [] and studio.asked == []
    assert main(["pictures", "demo", "--describe-only"]) == 0  # the writer needs neither


def test_a_cloud_writer_is_said_to_get_the_script(demo, studio, capsys):
    studio.local = False
    argv = ["pictures", str(demo.a.folder), "--describe-only", "--llm-provider", "anthropic"]
    assert main(argv) == 0
    assert "the script's text is sent to fake (fake-1)" in capsys.readouterr().out
    assert studio.asked == [(("anthropic", None, None), {})]


# --- video, mp3, youtube ---------------------------------------------------------------------
def test_no_pictures_makes_a_title_card_although_there_are_some(demo, studio, monkeypatch):
    from steno_dictation.pipeline import export

    runs = []
    monkeypatch.setattr(export, "run_ffmpeg", lambda cmd, *a: runs.append(cmd) or
                        Path(cmd[-1]).write_bytes(b"mp4"))  # fmt: skip
    assert main(["pictures", str(demo.a.folder)]) == 0
    assert main(["video", str(demo.a.mp3)]) == 0
    assert main(["video", str(demo.a.mp3), "--no-pictures"]) == 0
    with_pictures, card = (" ".join(c) for c in runs)
    assert "scene_01.png" in with_pictures and "scene_01.png" not in card and "card.png" in card
    assert demo.a.video.read_bytes() == b"mp4"


def test_one_video_that_fails_doesnt_stop_the_others(demo, monkeypatch, capsys):
    import steno_dictation.video as video

    made = []

    def make_video(folder, *a, **kw):
        if folder.name == "a":
            raise OSError(28, "No space left on device")
        made.append(folder)

    monkeypatch.setattr(video, "make_video", make_video)
    assert main(["video", "demo"]) == 1
    out = capsys.readouterr().out
    assert "The disk is full" in out and f"Not done: ‘{demo.a.media_name}’" in out
    assert made == [demo.b.folder]


def test_mp3s_are_made_again_from_the_wav(demo, tmp_path, capsys):
    usual = demo.a.mp3.stat().st_size
    demo.b.mp3.unlink()
    assert main(["mp3", "demo", "--bitrate", "64"]) == 0
    assert demo.b.mp3.is_file() and demo.a.mp3.stat().st_size < 0.6 * usual
    assert sf.info(str(demo.b.mp3)).duration == pytest.approx(
        sf.info(str(demo.b.wav)).duration, abs=0.1)  # fmt: skip
    # one recording's can go elsewhere: a folder, or a name with or without .mp3
    for out, file in ((tmp_path, tmp_path / demo.a.mp3.name), (tmp_path / "x", tmp_path / "x.mp3")):
        assert main(["mp3", str(demo.a.folder), "--out", str(out)]) == 0
        assert file.is_file() and str(file) in capsys.readouterr().out


def test_mp3_options_that_wont_do_and_a_missing_wav(demo, tmp_path, capsys):
    assert main(["mp3", "demo", "--out", str(tmp_path / "x.mp3")]) == 2
    assert "--out is for one recording" in capsys.readouterr().err
    for bitrate in ("fast", "8k", "999k"):
        with pytest.raises(SystemExit) as e:
            main(["mp3", "demo", "--bitrate", bitrate])
        assert e.value.code == 2 and "32k to 320k" in capsys.readouterr().err
    demo.a.wav.unlink()
    demo.b.mp3.unlink()
    assert main(["mp3", "demo"]) == 1
    assert "has no WAV file (a.wav)" in capsys.readouterr().out and demo.b.mp3.is_file()


def test_youtube_text_is_shown_and_saved_only_when_asked(demo, capsys):
    as_made = demo.b.youtube.read_text(encoding="utf-8")
    demo.b.youtube.unlink()
    assert main(["youtube", str(demo.b.folder)]) == 0
    assert capsys.readouterr().out.strip() == as_made.strip()  # as the run wrote it
    assert "Burglary" in as_made and not demo.b.youtube.exists()
    assert main(["youtube", str(demo.b.folder), "--save"]) == 0
    assert demo.b.youtube.read_text(encoding="utf-8") == as_made
    assert f"saved: {demo.b.youtube}" in capsys.readouterr().out


def test_youtube_json_is_one_document_even_when_a_name_is_wrong(demo, capsys):
    assert main(["youtube", "demo", "nope", "--json"]) == 1
    out, err = capsys.readouterr()
    a, b = json.loads(out)
    assert (a["recording"], a["folder"]) == (demo.a.media_name, str(demo.a.folder))
    assert "Warehouse Fire" in a["title"] and "court reporting" in a["tags"]
    assert "State v. Doe" in a["description"] and b["saved"] is None
    assert "no recording or job called ‘nope’" in err


# --- take ------------------------------------------------------------------------------------
@pytest.fixture
def script(tmp_path, monkeypatch):
    """A generated script (its cast is saved with it) and the fake voices; ``said``: what the
    engine was asked to say."""
    import steno_dictation.tts as tts

    pytest.importorskip("silero_vad")
    said = []
    monkeypatch.setattr(tts, "get_provider", lambda *a, **k: ToneTTS(said))
    folder = tmp_path / "scripts" / "fire"
    folder.mkdir(parents=True)
    (folder / "script.txt").write_text(QA, encoding="utf-8")
    (folder / "script.json").write_text(json.dumps(META), encoding="utf-8")
    out = Take(tmp_path / "outputs" / "takes" / "fire_150")
    Whisper.folders = [out.folder]
    return SimpleNamespace(path=folder / "script.txt", out=out, said=said)


def test_a_take_can_be_checked_later(script, capsys):
    argv = ["take", str(script.path), "--wpm", "150", "--no-asr", "--no-mp3"]
    assert main(argv) == 0
    assert "I'm" not in " ".join(script.said) and script.said[-1] == "voices unloaded"
    assert json.loads(script.out.result.read_text(encoding="utf-8"))["asr"] is None
    assert main(["check", str(script.out.folder)]) == 0
    assert "words heard right: 100.0%" in capsys.readouterr().out
    result = json.loads(script.out.result.read_text(encoding="utf-8"))
    assert result["asr"]["wer"] == 0 and result["passed"] is True


def test_a_speech_check_that_cant_run_doesnt_cost_the_take(script, monkeypatch, capsys):
    """Offline, say. The recording was made first: it's kept, and can be checked later."""
    import steno_dictation.pipeline.validate as validate

    def offline(take, model):
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as m:
        m.setattr(validate, "asr_validate", offline)
        assert main(["take", str(script.path), "--wpm", "150", "--no-mp3"]) == 1
    said = capsys.readouterr().out
    assert "The speech check couldn't run. The disk is full" in said and "is saved" in said
    assert script.out.wav.is_file() and script.out.report.is_file()
    assert main(["check", str(script.out.folder)]) == 0


def test_a_take_with_introductions_and_a_video(script, studio, monkeypatch):
    from steno_dictation.pipeline import export

    runs = []
    monkeypatch.setattr(export, "run_ffmpeg", lambda cmd, *a: runs.append(cmd) or
                        Path(cmd[-1]).write_bytes(b"mp4"))  # fmt: skip
    argv = ["take", str(script.path), "--wpm", "150", "--no-mp3", "--no-asr", "--introductions",
            "--video"]  # fmt: skip
    assert main(argv) == 0
    assert "I'm the witness, Mary Jones." in script.said  # from the script's cast
    assert script.said[-1] == "voices unloaded"  # before the pictures and the video
    timeline = json.loads(script.out.timeline.read_text(encoding="utf-8"))
    assert timeline["intro_s"] > 3 and script.out.video.read_bytes() == b"mp4"
    assert "card.png" in " ".join(runs[0]) and studio.order == []  # no pictures asked for

    assert main([*argv, "--pictures", "--seed", "4", "--llm-provider", "openai"]) == 0
    assert studio.order == ["described", "writer unloaded", "picture engine loaded",
                            "picture engine unloaded"]  # fmt: skip
    assert "scene_01.png" in " ".join(runs[1]) and studio.asked[0][0][0] == "openai"


def test_a_take_whose_video_fails_is_still_saved(script, monkeypatch, capsys):
    import steno_dictation.video as video

    def fails(*a, **kw):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(video, "make_video", fails)
    argv = ["take", str(script.path), "--wpm", "150", "--no-asr", "--no-mp3", "--video"]
    assert main(argv) == 1
    said = capsys.readouterr().out
    assert "The video couldn't be made. The disk is full" in said and "is saved" in said
    assert script.out.wav.is_file() and script.out.report.is_file()


def test_pictures_without_a_video_are_a_usage_error(script, capsys):
    assert main(["take", str(script.path), "--wpm", "150", "--pictures"]) == 2
    assert "add --video" in capsys.readouterr().err and script.said == []


def test_a_take_never_costs_a_script_already_in_its_folder(script, tmp_path):
    mine = tmp_path / "mine"
    mine.mkdir()
    (mine / "script.txt").write_text("Q. My own draft?\n", encoding="utf-8")
    argv = ["take", str(script.path), "--wpm", "150", "--no-asr", "--no-mp3", "--out", str(mine)]
    assert main(argv) == 0
    assert (mine / "script.txt").read_text(encoding="utf-8") == QA
    (kept,) = (mine / "earlier-scripts").rglob("script.txt")
    assert kept.read_text(encoding="utf-8") == "Q. My own draft?\n"


def test_take_waits_its_turn_for_the_graphics_card(script, tmp_path, capsys):
    from steno_dictation.service.locks import FileLock

    argv = ["take", str(script.path), "--wpm", "150", "--no-asr", "--no-mp3"]
    lock = FileLock(tmp_path / "run.lock")
    lock.acquire("steno make")
    try:
        assert main(argv) == 1
    finally:
        lock.release()
    assert "another run is active" in capsys.readouterr().out and script.said == []
    assert main(argv) == 0


@pytest.mark.parametrize("typed", ["irish_f", "A=", "=irish_f"])
def test_a_mistyped_voice_is_said_plainly(script, capsys, typed):
    assert main(["take", str(script.path), "--wpm", "150", "--voice", typed]) == 1
    assert "SPEAKER=VOICE" in capsys.readouterr().out and script.said == []


def test_an_out_file_that_several_videos_cant_share_is_said(demo, tmp_path, monkeypatch, capsys):
    import steno_dictation.video as video

    made = []
    monkeypatch.setattr(video, "make_video", lambda folder, out, *a, **k: made.append(out))
    assert main(["video", str(demo.folder), "--out", str(tmp_path / "x.mp4")]) == 0
    assert made == [None, None] and "--out is for one recording" in capsys.readouterr().out


def test_a_rented_gpus_only_copy_says_what_to_use_instead(demo, script, monkeypatch, capsys):
    """Not "Something unexpected went wrong": it has no PyTorch and no Whisper."""
    monkeypatch.setattr(steps, "runpod_only", lambda: True)
    assert main(["take", str(script.path), "--wpm", "150"]) == 1
    err = capsys.readouterr().err
    assert "steno make --script" in err and "--wpm 150" in err
    assert main(["check", str(demo.folder)]) == 1
    assert "steno setup install graphics-card" in capsys.readouterr().err
    assert main(["check", str(demo.folder), "--timing-only"]) in (0, 2)


def test_a_file_name_for_out_can_leave_out_its_ending_or_be_a_folder(tmp_path):
    usual = "225wpm Q&A.mp4"
    assert steps._file_named(tmp_path, usual) == tmp_path / usual
    assert steps._file_named(tmp_path / "Dr. Bell", usual) == tmp_path / "Dr. Bell.mp4"
    assert steps._file_named(tmp_path / "x.MP4", usual) == tmp_path / "x.MP4"


# --- from the 2026-12-31 mutation sweep ------------------------------------------------------
def test_a_job_another_run_is_writing_in_is_left_alone(demo, tmp_path, capsys):
    """Each folder's lock, whichever of the recordings is in it."""
    other, third = (tmp_path / "outputs" / "jobs" / n for n in ("other", "third"))
    for folder in (other, third):
        shutil.copytree(demo.folder, folder)
    before = _files(tmp_path / "outputs")
    for busy in (demo.folder, other, third):
        lock = _hold(busy)
        try:
            assert main(["check", "demo", "other", "third"]) == 1, busy
        finally:
            lock.release()
        assert "another run" in capsys.readouterr().out
    assert Whisper.models == [] and _files(tmp_path / "outputs") == before
    assert main(["check", "demo", "other", "third"]) == 0  # and every lock was let go


@pytest.mark.parametrize("ear, said", [
    (lambda words: [], "0.0%"),
    (lambda words: [(s, e, f"{w} uh huh okay") for s, e, w in words], "0.0%"),
])  # fmt: skip
def test_words_heard_right_when_hardly_any_were(demo, monkeypatch, capsys, ear, said):
    monkeypatch.setattr(Whisper, "ear", staticmethod(ear))
    main(["check", str(demo.a.folder)])
    assert f"words heard right: {said}\n" in capsys.readouterr().out


def test_where_words_are_missing_is_said_as_the_recordings_own_time(demo, monkeypatch, capsys):
    """Introductions and all: it's where to listen in the MP3."""
    at = []

    def ear(words):
        at.append(words[20][0])
        return words[:20] + words[30:]

    monkeypatch.setattr(Whisper, "ear", staticmethod(ear))
    assert main(["check", str(demo.a.folder)]) == 0
    intro = json.loads(demo.a.timeline.read_text(encoding="utf-8"))["intro_s"]
    (line,) = [ln for ln in capsys.readouterr().out.splitlines() if "into the recording" in ln]
    m, s = re.search(r"(\d+):(\d\d)", line).groups()
    assert int(m) * 60 + int(s) == pytest.approx(at[0] + intro, abs=1.5)


def test_an_off_pace_recording_was_still_checked(demo, tmp_path, capsys):
    """Exit code 2, and never listed as not done."""
    timeline = json.loads(demo.b.timeline.read_text(encoding="utf-8"))
    demo.b.timeline.write_text(json.dumps({**timeline, "target_wpm": 300}), encoding="utf-8")
    state = json.loads(demo.b.render.read_text(encoding="utf-8"))
    state["config"]["target_wpm"] = 300
    demo.b.render.write_text(json.dumps(state), encoding="utf-8")
    assert main(["check", "demo", "--timing-only"]) == 2
    out = capsys.readouterr().out
    assert "off pace" in out and "(300 asked for)" in out and "Not done" not in out
    assert main(["check", "demo", "nope", "--timing-only"]) == 1  # one couldn't be: that first


def test_a_recording_with_no_sound_file_cant_be_checked(demo, capsys):
    demo.a.wav.unlink()
    Whisper.folders = [demo.b.folder]
    assert main(["check", "demo"]) == 1
    out = capsys.readouterr().out
    assert f"‘{demo.a.media_name}’ can't be checked" in out
    assert out.count("Not done: ") == 1 and f"Not done: ‘{demo.a.media_name}’" in out


def test_a_description_without_its_picture_name_is_not_written_over(demo, studio, capsys):
    a = str(demo.a.folder)
    assert main(["pictures", a, "--describe-only"]) == 0
    plan = _plan(demo.a)
    plan["scenes"][0]["image"] = ""
    demo.a.illustrations.write_text(json.dumps(plan), encoding="utf-8")
    assert main(["pictures", a]) == 1
    assert "can't be read" in capsys.readouterr().out and studio.drawn == []
    # new pictures of descriptions that can't be read: refused too; new descriptions: fine
    assert main(["pictures", a, "--redo"]) == 1 and _plan(demo.a) == plan
    assert main(["pictures", a, "--describe-only"]) == 1 and _plan(demo.a) == plan
    assert main(["pictures", a, "--redo", "--describe-only"]) == 0 and _plan(demo.a) != plan


def test_pictures_come_out_the_same_unless_new_ones_are_asked_for(demo, studio, capsys):
    a = str(demo.a.folder)
    assert main(["pictures", a]) == 0
    assert studio.drawn[0][1] == 0 and "seed" not in capsys.readouterr().out
    studio.drawn.clear()
    assert main(["pictures", a, "--redo"]) == 0
    assert f"seed: {studio.drawn[0][1]}\n" in capsys.readouterr().out  # to get them again
    assert studio.drawn[0][1] > 0
    seed = studio.drawn[0][1]
    studio.drawn.clear()
    assert main(["pictures", a, "--redo", "--seed", str(seed)]) == 0
    assert studio.drawn[0][1] == seed


def test_the_lowest_and_highest_mp3_bitrates(demo, monkeypatch, capsys):
    from steno_dictation.pipeline import export

    asked = []
    monkeypatch.setattr(export, "write_mp3", lambda wav, out, rate: asked.append(rate))
    for rate in ("32", "320K"):
        assert main(["mp3", str(demo.a.folder), "--bitrate", rate]) == 0
    assert asked == ["32k", "320k"]
    for rate in ("31", "321k"):
        with pytest.raises(SystemExit):
            main(["mp3", str(demo.a.folder), "--bitrate", rate])
    assert asked == ["32k", "320k"]


def test_youtube_texts_of_several_recordings_say_whose_they_are(demo, capsys):
    """Each named after its own script: only ``b`` is of a script file."""
    assert main(["youtube", "demo"]) == 0
    out = capsys.readouterr().out
    for files in (demo.a, demo.b):
        assert f"== {files.media_name}\n{files.youtube.read_text(encoding='utf-8')}" in out
    assert main(["youtube", str(demo.a.folder)]) == 0
    assert "== " not in capsys.readouterr().out


def test_a_take_is_checked_once_and_says_so(script, demo):
    """What a later run or ``steno check`` goes by."""
    Whisper.folders = [script.out.folder]
    argv = ["take", str(script.path), "--wpm", "150", "--no-mp3"]
    for more, checked in ((["--no-asr"], False), ([], True)):
        assert main([*argv, *more]) == 0
        state = json.loads(script.out.render.read_text(encoding="utf-8"))
        assert state["checked"] is checked and state["intro_samples"] == 0


@pytest.mark.parametrize("names", [["{a}", "nope"], ["{a}", "{a}"], ["{a}", "{mp3}"]])
def test_out_is_used_for_the_one_recording_that_was_meant(demo, tmp_path, monkeypatch, names):
    """A wrong name, or the same recording twice, doesn't send the video elsewhere."""
    import steno_dictation.video as video

    made = []
    monkeypatch.setattr(video, "make_video", lambda folder, out, *a, **k: made.append(out))
    names = [n.format(a=demo.a.folder, mp3=demo.a.mp3) for n in names]
    main(["video", *names, "--out", str(tmp_path / "x")])
    assert made == [tmp_path / "x.mp4"]


def test_every_voice_option_of_a_take_counts(script, monkeypatch):
    import steno_dictation.jobs as jobs

    given = []
    monkeypatch.setattr(jobs, "cast_voices", lambda s, e, picked, c: given.append(picked) or
                        {"MR. ROE": "a", "A": "b"})  # fmt: skip
    monkeypatch.setattr("steno_dictation.pipeline.cast.gender_problems", lambda *a: [])
    argv = ["take", str(script.path), "--wpm", "150", "--no-asr", "--no-mp3"]
    assert main([*argv, "--voice", "A=b", "--voice", "MR. ROE=a"]) == 0
    assert given == [{"A": "b", "MR. ROE": "a"}]


@pytest.mark.parametrize("option, value, said", [
    ("--wpm", "0", "0 isn't between 60 and 350"),
    ("--wpm", "nan", "nan isn't between 60 and 350"),
    ("--noise-dbfs", "45", "45 isn't between -80 and -30"),
])  # fmt: skip
def test_a_take_has_the_limits_a_job_has(script, capsys, option, value, said):
    argv = ["take", str(script.path), "--wpm", "150", "--no-asr", "--no-mp3", option, value]
    assert main(argv) == 1
    out, err = capsys.readouterr()
    assert f"{option}: {said}" in out + err and script.said == []
