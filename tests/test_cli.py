"""The ``steno`` command line, run in-process: commands that need no GPU, network, or models."""

import json
import os

import httpx
import pytest

from steno_dictation import cli
from steno_dictation.cli import main

FAKE_ANT = "sk-ant-api03-" + "x" * 40 + "WXYZ"
KEY = "Q. Where were you?\nA. At home.\nQ. Who was there?\nA. My brother.\n"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """No real keys file, environment keys, outputs folder, or run lock."""
    import steno_dictation.service.jobservice as js
    from steno_dictation import layout

    real_locks = js.RunLocks
    monkeypatch.setattr(js, "RunLocks", lambda out: real_locks(out, tmp_path / "run.lock"))
    monkeypatch.setenv("STENO_KEYS_FILE", str(tmp_path / "keys.env"))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(layout, "OUTPUT_DIR", tmp_path / "outputs")
    monkeypatch.setattr(cli, "OUTPUT_DIR", tmp_path / "outputs")
    return tmp_path


@pytest.mark.parametrize(
    "argv, said",
    [([], "required: command"),
     (["count"], "one of the arguments"),
     (["take", "qa_testimony"], "--wpm"),
     (["grade", "--preset", "lenient", "k.txt", "t.txt"], "invalid choice")],
)  # fmt: skip
def test_unknown_or_missing_arguments_are_usage_errors(capsys, argv, said):
    with pytest.raises(SystemExit) as e:
        main(argv)
    assert e.value.code == 2 and said in capsys.readouterr().err


def test_output_sent_to_a_file_survives_letters_windows_lacks(tmp_path):
    """Piped or redirected, Python writes Windows' old character set (cp1252 here)."""
    import os
    import subprocess
    import sys

    source = tmp_path / "s.txt"
    source.write_text("A fire in Łódź → the witness saw it.", encoding="utf-8")
    env = {**os.environ, "PYTHONIOENCODING": "cp1252", "STENO_OUTPUT_DIR": str(tmp_path / "out")}
    code = "import sys; from steno_dictation.cli import entry; sys.exit(entry(sys.argv[1:]))"
    r = subprocess.run([sys.executable, "-c", code, "source", str(source)], env=env,
                       capture_output=True, timeout=120)  # fmt: skip
    assert r.returncode == 0, r.stderr.decode("cp1252")
    assert "A fire in ?ód? ? the witness saw it." in r.stdout.decode("cp1252")


def test_csv_accepts_powershell_style_lists():
    assert cli._csv("a, b") == ["a", "b"]
    assert cli._csv(["a,b", "c"]) == ["a", "b", "c"]
    assert cli._csv(["", " , "]) == []


def test_count_inline_text_and_file(tmp_path, capsys):
    assert main(["count", "--text", "The witness testified yesterday."]) == 0
    out = capsys.readouterr().out
    assert "actual words:   4" in out
    syllables = int(out.split("syllables:")[1].split()[0])
    assert f"syllabic words: {syllables / 1.4:.1f}" in out
    f = tmp_path / "t.txt"
    f.write_text("﻿The witness testified yesterday.", encoding="utf-8")
    assert main(["count", str(f)]) == 0
    assert capsys.readouterr().out == out


def _key(tmp_path):
    key = tmp_path / "200wpm Q&A Burglary answer key.txt"
    key.write_text(KEY, encoding="utf-8")
    return key


def test_grade_perfect_transcript_passes(tmp_path, capsys):
    t = tmp_path / "mine.txt"
    t.write_text(KEY, encoding="utf-8")
    assert main(["grade", str(_key(tmp_path)), str(t)]) == 0
    out = capsys.readouterr().out
    assert "200wpm Q&A Burglary" in out and "100" in out
    assert not (tmp_path / "outputs").exists()  # nothing saved without --save


def test_grade_options_change_the_rules(tmp_path, capsys):
    key = _key(tmp_path)
    t = tmp_path / "mine.txt"
    t.write_text(
        "Q. where were you\nA. at home\nQ. who was there\nA. my brother\n", encoding="utf-8"
    )
    assert main(["grade", str(key), str(t)]) == 2  # exam: capitals and punctuation count
    assert "not passed yet" in capsys.readouterr().out
    assert main(["grade", str(key), str(t), "--preset", "words"]) == 0
    capsys.readouterr()
    args = [str(key), str(t), "--no-capitals", "--punctuation", "none", "--no-speakers"]
    assert main(["grade", *args]) == 0
    t.write_text(KEY.replace("brother", "sister"), encoding="utf-8")
    assert main(["grade", str(key), str(t)]) == 2  # 1 error in 10 words is below 95%
    assert main(["grade", str(key), str(t), "--pass-percent", "80"]) == 0


def test_grade_save_then_progress_lists_it(tmp_path, capsys):
    from steno_dictation.grading import history

    assert main(["progress"]) == 0
    assert "no graded attempts yet" in capsys.readouterr().out
    t = tmp_path / "mine.txt"
    t.write_text(KEY.replace("brother", "sister"), encoding="utf-8")
    assert main(["grade", str(_key(tmp_path)), str(t), "--save"]) == 2
    saved = capsys.readouterr().out.split("saved: ")[1].strip()
    assert saved.startswith(str(tmp_path / "outputs" / "practice"))
    rows = history.attempts()
    assert len(rows) == 1 and rows[0].errors == 1
    assert main(["progress"]) == 0
    line = capsys.readouterr().out.strip()
    assert "fail" in line and "1 errors" in line and "200wpm Q&A Burglary" in line


@pytest.mark.parametrize(
    "key, transcript, said",
    [("gone answer key.txt", "mine.txt", "no answer key at"),
     ("recording", "mine.txt", "no answer key at"),  # a folder with no recording in it
     ("200wpm Q&A Burglary answer key.txt", "absent.txt", "no transcript at"),
     ("200wpm Q&A Burglary answer key.txt", "mine.odt", "can't read mine.odt")],
)  # fmt: skip
def test_grade_missing_or_unreadable_files_say_so_plainly(tmp_path, capsys, key, transcript,
                                                          said):  # fmt: skip
    _key(tmp_path)
    (tmp_path / "recording").mkdir()
    for name in ("mine.txt", "mine.odt"):
        (tmp_path / name).write_text(KEY, encoding="utf-8")
    assert main(["grade", str(tmp_path / key), str(tmp_path / transcript)]) == 1
    err = capsys.readouterr().err
    assert said in err and "Traceback" not in err


def test_keys_help_path_and_init(isolated, capsys):
    assert main(["keys", "help"]) == 0
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().out
    assert main(["keys", "path"]) == 0
    assert capsys.readouterr().out.strip() == str(isolated / "keys.env")
    assert main(["keys", "init"]) == 0
    assert "created" in capsys.readouterr().out and (isolated / "keys.env").exists()
    assert main(["keys", "init"]) == 0
    assert "already exists" in capsys.readouterr().out


def test_keys_set_saves_and_shows_only_a_masked_key(isolated, monkeypatch, capsys):
    import getpass

    monkeypatch.setattr(getpass, "getpass", lambda prompt="": FAKE_ANT)
    assert main(["keys", "set", "anthropic"]) == 0
    out = capsys.readouterr().out
    assert FAKE_ANT not in out and "sk-ant-…WXYZ" in out
    assert FAKE_ANT in (isolated / "keys.env").read_text(encoding="utf-8")
    assert main(["keys"]) == 0
    out = capsys.readouterr().out
    assert FAKE_ANT not in out and "sk-ant-…WXYZ" in out and "not set" in out  # openai


def test_keys_set_refuses_empty_input_and_unknown_provider(isolated, monkeypatch, capsys):
    import getpass

    monkeypatch.setattr(getpass, "getpass", lambda prompt="": "   ")
    assert main(["keys", "set", "anthropic"]) == 1
    assert "nothing entered" in capsys.readouterr().out
    assert not (isolated / "keys.env").exists()
    assert main(["keys", "set", "gemini"]) == 1
    assert "usage: steno keys set {anthropic,openai,runpod}" in capsys.readouterr().out


def test_keys_status_warns_about_a_suspicious_key(isolated, monkeypatch, capsys):
    monkeypatch.setenv("OPENAI_API_KEY", "not-a-real-looking-key-1234")
    assert main(["keys"]) == 0
    out = capsys.readouterr().out
    assert "environment" in out and "warning:" in out and "not-a-real-looking" not in out


def test_source_previews_a_local_file(tmp_path, capsys):
    f = tmp_path / "notes.txt"
    f.write_text("The defendant left the store at nine. " * 30, encoding="utf-8")
    assert main(["source", str(f), "--chars", "40"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("== ") and "210 words" in out
    assert out.rstrip().endswith(" ...")
    preview = out.splitlines()[1]
    assert len(preview) == 40 + len(" ...")


def test_source_problem_is_reported_and_others_still_shown(tmp_path, capsys):
    assert main(["source", "   ", "pasted words here"]) == 1
    out = capsys.readouterr().out
    assert "source is empty" in out and "== pasted text (3 words)" in out
    assert main(["source", "http://127.0.0.1/secret"]) == 1  # refused before any request
    assert "127.0.0.1" in capsys.readouterr().out


def test_voices_lists_the_library_and_kokoro(capsys):
    from steno_dictation.voicelib import library

    assert main(["voices"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == len(library())
    assert {line.split()[0] for line in lines} == set(library())
    assert main(["voices", "--engine", "kokoro"]) == 0
    out = capsys.readouterr().out
    assert "af_heart" in out and "en-GB  male" in out


def _fake_ollama(monkeypatch, handler):
    import steno_dictation.llm.ollama as ol

    class Fake(ol.OllamaProvider):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self._client = httpx.Client(base_url=self.host, transport=httpx.MockTransport(handler))

    monkeypatch.setattr(ol, "OllamaProvider", Fake)


def _ollama(request):
    path = request.url.path
    if path == "/api/version":
        return httpx.Response(200, json={"version": "0.12.6"})
    if path == "/api/tags":
        return httpx.Response(200, json={"models": [
            {"name": "gemma4:26b", "size": 18_000_000_000,
             "details": {"parameter_size": "26B", "quantization_level": "Q4_K_M"}},
            {"name": "gpt-oss:120b-cloud", "size": 0, "details": {}},
        ]})  # fmt: skip
    if path == "/api/show":
        info = {"capabilities": ["completion"], "model_info": {"gemma4.context_length": 131072}}
        if "cloud" in json.loads(request.content)["model"]:
            info["remote_host"] = "https://ollama.com"
        return httpx.Response(200, json=info)
    if path == "/api/ps":
        return httpx.Response(200, json={"models": [
            {"name": "gemma4:26b", "size": 100, "size_vram": 75}]})  # fmt: skip
    return httpx.Response(404)


def test_llm_reports_models_and_gpu_fit(monkeypatch, capsys):
    _fake_ollama(monkeypatch, _ollama)
    monkeypatch.setattr(cli, "_gpu_free_mb", lambda: 8_000.0)
    assert main(["llm", "--host", "http://127.0.0.1:1"]) == 0
    out = capsys.readouterr().out
    assert "Ollama 0.12.6 at http://127.0.0.1:1" in out
    assert "gemma4:26b" in out and "26B" in out and "18.0 GB" in out
    assert "gpt-oss:120b-cloud" in out and "cloud: text leaves this computer" in out
    assert "would use: gemma4:26b (context up to 131072 tokens)" in out
    assert "loaded now: gemma4:26b (75% on GPU)" in out
    assert "may spill to CPU" in out  # 8 GB free, the model needs 18


def test_llm_not_running_is_a_plain_message(monkeypatch, capsys):
    def refuse(request):
        raise httpx.ConnectError("refused", request=request)

    _fake_ollama(monkeypatch, refuse)
    assert main(["llm", "--host", "http://127.0.0.1:1"]) == 1
    assert "isn't running" in capsys.readouterr().out


def test_gpu_free_reads_nvidia_smi_or_gives_up(monkeypatch):
    import shutil
    import subprocess
    from types import SimpleNamespace

    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert cli._gpu_free_mb() is None
    monkeypatch.setattr(shutil, "which", lambda name: "nvidia-smi.exe")
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout="24109\n"))
    assert cli._gpu_free_mb() == 24109.0
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=""))
    assert cli._gpu_free_mb() is None


def test_family_lists_word_forms(capsys, monkeypatch):
    import wn

    monkeypatch.setattr(wn, "download", lambda *a, **k: pytest.fail(
        "WordNet isn't in .cache/wn: steno family testify downloads it once"))  # fmt: skip
    assert main(["family", "confabulated", "zxqvword"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("confabulated: ") and "confabulation" in out[0]
    assert "not in dictionary" in out[1]


@pytest.mark.parametrize(
    "argv, stream, said",
    [(["take", "no_such_passage_xyz", "--wpm", "200"], "err",
      "no script file or built-in passage named no_such_passage_xyz"),
     (["generate"], "out", "give --idea, --source, or both"),
     (["generate", "--source", "  "], "out", "source problem: A source is empty"),
     (["batch", "{tmp}/missing.yaml"], "out", "job file problem"),
     (["batch", "{tmp}/bad.yaml"], "out", "job file problem"),  # not YAML
     (["video", "{tmp}"], "out", "not a recording folder")],
)  # fmt: skip
def test_heavy_commands_stop_early_on_bad_input(tmp_path, capsys, argv, stream, said):
    (tmp_path / "bad.yaml").write_text("name: [unclosed\n", encoding="utf-8")
    assert main([a.format(tmp=tmp_path) for a in argv]) == 1
    assert said in getattr(capsys.readouterr(), stream)


def test_llm_without_a_gpu_or_loaded_model(monkeypatch, capsys):
    def handler(request):
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        return _ollama(request)

    _fake_ollama(monkeypatch, handler)
    monkeypatch.setattr(cli, "_gpu_free_mb", lambda: None)
    assert main(["llm", "--host", "http://127.0.0.1:1", "--model", "gemma4:26b"]) == 0
    out = capsys.readouterr().out
    assert "loaded now" not in out and "GPU free" not in out
    assert "Cloud providers (anthropic, openai) need a key" in out


class FakeGenerator:
    requests: list = []

    def __init__(self, llm):
        self.llm = llm

    def generate(self, req):
        from types import SimpleNamespace

        FakeGenerator.requests.append(req)
        return SimpleNamespace(text="Q. Hi?\nA. Hello.\n", calls=[{"step": "plan"}], words=1125.0,
                               keywords=SimpleNamespace(ok=True, summary=lambda: "keywords ok"),
                               notes=["trimmed 2 lines"], caption="State v. Doe", topic="Burglary",
                               llm="fake", cast=[{"designation": "A", "name": "Ann Doe",
                                                  "gender": "female"}])  # fmt: skip


def test_generate_writes_the_script_and_unloads_the_writer(tmp_path, monkeypatch, capsys):
    from types import SimpleNamespace

    import steno_dictation.generate as gen
    import steno_dictation.llm as llm_mod

    unloaded = []
    llm = SimpleNamespace(local=False, name="anthropic", model="claude-x",
                          unload=lambda: unloaded.append(True))  # fmt: skip
    got = []
    monkeypatch.setattr(llm_mod, "get_llm", lambda *a, **kw: got.append((a, kw)) or llm)
    monkeypatch.setattr(gen, "ScriptGenerator", FakeGenerator)
    FakeGenerator.requests = []
    argv = ["generate", "--idea", "a burglary", "--source", "The store was robbed at nine.",
            "--minutes", "5", "--wpm", "225", "--include", "burglary", "--exclude", "murder",
            "--llm-provider", "anthropic"]  # fmt: skip
    assert main(argv) == 0
    out = capsys.readouterr().out
    script = tmp_path / "outputs" / "scripts" / "qa_0.txt"
    assert script.read_text(encoding="utf-8") == "Q. Hi?\nA. Hello.\n"
    assert json.loads(script.with_suffix(".llm.json").read_text(encoding="utf-8")) == [
        {"step": "plan"}
    ]
    assert "the source text is sent to anthropic (claude-x)" in out
    assert "1125 words (syllabic); keywords ok" in out and "note: trimmed 2 lines" in out
    assert unloaded == [True] and got[0] == (("anthropic", None, None), {})
    req = FakeGenerator.requests[0]
    assert req.target_words == 5 * 225 and req.idea == "a burglary"
    assert [(k.term, k.exclude) for k in req.keywords] == [("burglary", False), ("murder", True)]
    assert req.sources[0].text == "The store was robbed at nine."


def test_generate_passes_think_only_to_ollama(tmp_path, monkeypatch, capsys):
    from types import SimpleNamespace

    import steno_dictation.generate as gen
    import steno_dictation.llm as llm_mod

    got = []
    llm = SimpleNamespace(local=True, name="ollama", model="gemma4:26b", unload=lambda: None)
    monkeypatch.setattr(llm_mod, "get_llm", lambda *a, **kw: got.append((a, kw)) or llm)
    monkeypatch.setattr(gen, "ScriptGenerator", FakeGenerator)
    out = tmp_path / "mine.txt"
    assert main(["generate", "--idea", "x", "--think", "--out", str(out)]) == 0
    assert got[0] == (("ollama", None, None), {"think": True})
    assert out.exists() and "sent to" not in capsys.readouterr().out


class FakeLocks:
    events: list = []
    busy = False

    def __init__(self, out):
        self.out = out

    def acquire(self, what):
        from steno_dictation.service import RunBusy

        if FakeLocks.busy:
            raise RunBusy("another run is active on this computer")
        FakeLocks.events.append(("acquire", self.out, what))

    def release(self):
        FakeLocks.events.append(("release", self.out))


def test_batch_applies_overrides_and_holds_the_run_locks(tmp_path, monkeypatch, capsys):
    import steno_dictation.jobs as jobs
    import steno_dictation.service.jobservice as js
    from steno_dictation import _paths

    runs = []
    monkeypatch.setattr(jobs, "run_job", lambda *a, **kw: runs.append((a, kw)))
    monkeypatch.setattr(js, "RunLocks", FakeLocks)
    monkeypatch.setattr(_paths, "OUTPUT_DIR", tmp_path / "outputs")
    FakeLocks.events, FakeLocks.busy = [], False
    job_file = cli.Path(_paths.APP_ROOT) / "examples" / "jobs" / "blood_spatter.yaml"
    argv = ["batch", str(job_file), "--scripts-only", "--rerecord", "--engine", "kokoro",
            "--llm-provider", "anthropic", "--llm-model", "claude-x", "--no-asr"]  # fmt: skip
    assert main(argv) == 0
    (job, out, scripts_only, regenerate), kw = runs[0]
    assert out == tmp_path / "outputs" / "jobs" / "blood-spatter"
    assert (job.engine, job.llm.provider, job.llm.model, job.asr) == (
        "kokoro", "anthropic", "claude-x", False)  # fmt: skip
    assert scripts_only and not regenerate
    assert kw == {"rent": False, "rerecord": True, "log": cli._say}
    assert FakeLocks.events == [("acquire", out, "steno batch blood-spatter"), ("release", out)]


def test_batch_refuses_while_another_run_is_active(tmp_path, monkeypatch, capsys):
    import steno_dictation.jobs as jobs
    import steno_dictation.service.jobservice as js
    from steno_dictation import _paths

    runs = []
    monkeypatch.setattr(jobs, "run_job", lambda *a, **kw: runs.append(a))
    monkeypatch.setattr(js, "RunLocks", FakeLocks)
    FakeLocks.events, FakeLocks.busy = [], True
    job_file = cli.Path(_paths.APP_ROOT) / "examples" / "jobs" / "blood_spatter.yaml"
    assert main(["batch", str(job_file), "--out", str(tmp_path / "o")]) == 1
    assert "another run is active" in capsys.readouterr().out and runs == []


def test_video_migrates_old_takes_and_names_one_output(tmp_path, monkeypatch, capsys):
    import steno_dictation.layout as layout
    import steno_dictation.video as video

    made, migrated = [], []
    monkeypatch.setattr(video, "make_video", lambda *a: made.append(a))
    monkeypatch.setattr(layout, "migrate_take", lambda d: migrated.append(d))
    takes = []
    for name in ("a", "b"):
        d = tmp_path / name
        layout.Take(d).timeline.parent.mkdir(parents=True)
        layout.Take(d).timeline.write_text("{}", encoding="utf-8")
        takes.append(d)
    (takes[1] / "take.wav").write_bytes(b"")  # an earlier version's layout
    out = tmp_path / "x.mp4"
    assert main(["video", str(takes[0]), "--out", str(out), "--ai-note", "no"]) == 0
    assert made[-1] == (takes[0], out, None, False)
    assert main(["video", *map(str, takes), "--out", str(out), "--title", "T"]) == 0
    assert made[-2:] == [(takes[0], None, "T", None), (takes[1], None, "T", None)]
    assert migrated == [takes[1]]


def test_gui_opens_the_given_job(tmp_path, monkeypatch):
    import steno_dictation.gui.app as app

    calls = []
    monkeypatch.setattr(app, "main", lambda argv: calls.append(argv) or 0)
    assert main(["gui"]) == 0
    assert main(["gui", str(tmp_path / "job.yaml")]) == 0
    assert calls == [["steno-gui"], ["steno-gui", str(tmp_path / "job.yaml")]]


def test_take_refuses_a_voice_of_the_wrong_gender_before_any_tts(tmp_path, monkeypatch, capsys):
    import steno_dictation.tts as tts

    def no_tts(*a, **kw):
        raise AssertionError("TTS must not start")

    monkeypatch.setattr(tts, "get_provider", no_tts)
    script = tmp_path / "script.txt"
    script.write_text("Q. What is your name?\nA. Mary Jones.\n", encoding="utf-8")
    cast = [{"designation": "A", "name": "Mary Jones", "gender": "female"}]
    (tmp_path / "script.json").write_text(json.dumps({"cast": cast}), encoding="utf-8")
    assert main(["take", str(script), "--wpm", "200", "--voice", "A=judge"]) == 2
    err = capsys.readouterr().err
    assert "Mary Jones (A) is a woman, but voice judge is a man's" in err


def test_keys_set_warns_about_or_refuses_a_badly_pasted_key(isolated, monkeypatch, capsys):
    import getpass

    odd = "abcdefghijklmnopqrstuvwxyz0123456789"
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": odd)
    assert main(["keys", "set", "anthropic"]) == 0
    out = capsys.readouterr().out
    assert "warning: ANTHROPIC_API_KEY doesn't start with 'sk-ant-'" in out and odd not in out
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": "sk-ant-api03-abc def-ghij")
    assert main(["keys", "set", "anthropic"]) == 1
    out = capsys.readouterr().out
    assert "not saved" in out and "abc def" not in out
    assert odd in (isolated / "keys.env").read_text(encoding="utf-8")  # the earlier key stays


def test_grade_flags_set_the_rules_the_report_shows(tmp_path, capsys):
    key, t = _key(tmp_path), tmp_path / "mine.txt"
    t.write_text(KEY, encoding="utf-8")
    assert main(["grade", str(key), str(t)]) == 0
    out = capsys.readouterr().out
    assert "contractions must match, numbers either way, Q/A and speakers" in out
    flags = ["--contractions-either-way", "--numbers-must-match", "--no-speakers"]
    assert main(["grade", str(key), str(t), *flags]) == 0
    out = capsys.readouterr().out
    assert "contractions either way, numbers must match, no Q/A or speakers" in out
    assert "joined or split words count" in out
    assert main(["grade", str(key), str(t), "--splits-either-way"]) == 0
    assert "joined or split words either way" in capsys.readouterr().out


def test_grade_shows_the_score_by_all_three_presets(tmp_path, capsys):
    key, t = _key(tmp_path), tmp_path / "mine.txt"
    t.write_text(KEY.lower().replace("q.", "Q.").replace("a.", "A."), encoding="utf-8")
    assert main(["grade", str(key), str(t), "--preset", "balanced"]) == 0
    out = capsys.readouterr().out
    assert "\nBalanced: " in out
    lines = {ln.split(":")[0].strip(): ln for ln in out.splitlines() if ln.startswith("  ")}
    assert "not passed yet" in lines["Certification exam"]
    assert "100.0%  0 errors, passed" in lines["Balanced"]
    assert "100.0%  0 errors, passed" in lines["Most lenient"]


def test_voices_shows_each_engines_pace_and_unreviewed_voices(capsys):
    from steno_dictation.voicelib import library

    for engine in ("chatterbox", "qwen3tts"):
        assert main(["voices", "--engine", engine]) == 0
        lines = {line.split()[0]: line for line in capsys.readouterr().out.splitlines()}
        assert set(lines) == set(library())  # library voices, not Kokoro's
        for vid, v in library().items():
            assert ("WPM" in lines[vid]) == bool(v.natural_wpm.get(engine))
            assert ("uncal." in lines[vid]) == (not v.natural_wpm.get(engine))
            assert ("(not yet reviewed)" in lines[vid]) == (not v.reviewed)


def test_keys_status_says_whether_the_keys_file_exists(isolated, capsys):
    assert main(["keys"]) == 0
    assert "(not created)" in capsys.readouterr().out
    assert main(["keys", "init"]) == 0
    capsys.readouterr()
    assert main(["keys"]) == 0
    assert "(exists)" in capsys.readouterr().out


def _models(request):
    if request.url.path == "/api/tags":
        return httpx.Response(200, json={"models": [
            {"name": "codellama:7b", "size": 4_000_000_000, "details": {}},
            {"name": "gpt-oss:120b-cloud", "size": 0, "details": {}},
            {"name": "gemma4:26b", "size": 18_500_000_000,
             "details": {"parameter_size": "26B", "quantization_level": "Q4_K_M"}},
        ]})  # fmt: skip
    return _ollama(request)


@pytest.mark.parametrize(
    "free, fits",
    # the model needs 18.5 GB, plus 10% headroom: 20.35 GB = 19,408 MiB (nvidia-smi's unit)
    [(19_500.0, True), (19_300.0, False)],
)
def test_llm_says_whether_the_model_fits_on_the_gpu(monkeypatch, capsys, free, fits):
    _fake_ollama(monkeypatch, _models)
    monkeypatch.setattr(cli, "_gpu_free_mb", lambda: free)
    assert main(["llm", "--host", "http://127.0.0.1:1", "--model", "gemma4:26b"]) == 0
    lines = capsys.readouterr().out.splitlines()
    gemma = next(line for line in lines if "gemma4:26b" in line and "GB" in line)
    assert "18.5 GB" in gemma and "cloud" not in gemma
    gpu = next(line for line in lines if line.startswith("GPU free"))
    assert gpu.startswith(f"GPU free: {free * 2**20 / 1e9:.1f} GB, model needs ~18.5 GB")
    assert ("may spill to CPU" in gpu) is not fits


def test_gpu_free_reads_the_first_gpu(monkeypatch):
    import shutil
    import subprocess
    from types import SimpleNamespace

    monkeypatch.setattr(shutil, "which", lambda name: "nvidia-smi.exe")
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout="24109\n8000\n"))
    assert cli._gpu_free_mb() == 24109.0


def test_video_ai_note_yes(tmp_path, monkeypatch):
    import steno_dictation.layout as layout
    import steno_dictation.video as video

    made = []
    monkeypatch.setattr(video, "make_video", lambda *a: made.append(a))
    layout.Take(tmp_path).timeline.parent.mkdir(parents=True)
    layout.Take(tmp_path).timeline.write_text("{}", encoding="utf-8")
    assert main(["video", str(tmp_path), "--ai-note", "yes"]) == 0
    assert made == [(tmp_path, None, None, True)]


def test_source_preview_marks_only_cut_text(tmp_path, capsys):
    f = tmp_path / "notes.txt"
    f.write_text("The defendant left.", encoding="utf-8")
    for chars in ("19", "600"):  # exactly as long, and longer: nothing cut
        assert main(["source", str(f), "--chars", chars]) == 0
        assert capsys.readouterr().out.splitlines()[1] == "The defendant left."


@pytest.fixture
def writer(monkeypatch):
    """``generate`` with a stand-in writer (an OpenAI one); returns the kwargs get_llm got."""
    from types import SimpleNamespace

    import steno_dictation.generate as gen
    import steno_dictation.llm as llm_mod

    got = []
    llm = SimpleNamespace(local=False, name="openai", model="gpt-x", unload=lambda: None)
    monkeypatch.setattr(llm_mod, "get_llm", lambda *a, **kw: got.append(kw) or llm)
    monkeypatch.setattr(gen, "ScriptGenerator", FakeGenerator)
    monkeypatch.setattr(FakeGenerator, "requests", [])
    return got


def test_generate_defaults_match_a_jobs_and_options_reach_the_writer(writer, capsys):
    from steno_dictation.jobs import DraftSpec, Variant

    argv = ["generate", "--idea", "a fire", "--guidance", "Keep it tense.", "--llm-provider",
            "openai", "--think"]  # fmt: skip
    assert main(argv) == 0
    out = capsys.readouterr().out
    assert writer == [{}] and "sent to" not in out  # no Ollama settings; no source text to send
    req, d = FakeGenerator.requests[0], DraftSpec()
    assert req.guidance == "Keep it tense." and req.target_words == d.minutes * d.wpm
    assert req.speakers == d.speakers and req.temperature == Variant().temperature


def test_generate_from_a_source_alone_says_what_it_read(writer, capsys):
    assert main(["generate", "--source", "The store was robbed at nine."]) == 0
    assert "source: 'pasted text' (6 words)" in capsys.readouterr().out
    assert FakeGenerator.requests[0].idea == ""


@pytest.mark.parametrize("n", [2, 3, 4])
def test_generate_writes_for_two_to_four_speakers(writer, n):
    assert main(["generate", "--idea", "x", "--speakers", str(n)]) == 0
    assert FakeGenerator.requests[-1].speakers == n


def test_take_knows_who_is_who_in_a_generated_script(writer, tmp_path, monkeypatch, capsys):
    """Scripts share a folder, so each one's people are saved under its own name."""
    import steno_dictation.tts as tts

    def no_tts(*a, **kw):
        raise AssertionError("TTS must not start")

    monkeypatch.setattr(tts, "get_provider", no_tts)
    script, other = tmp_path / "ann.txt", tmp_path / "other.txt"
    assert main(["generate", "--idea", "x", "--out", str(script)]) == 0
    other.write_text(script.read_text(encoding="utf-8"), encoding="utf-8")
    assert main(["take", str(script), "--wpm", "200", "--voice", "A=judge"]) == 2
    assert "Ann Doe (A) is a woman, but voice judge is a man's" in capsys.readouterr().err
    assert main(["take", str(other), "--wpm", "200", "--voice", "A=judge"]) == 1  # got to TTS
    assert "is a woman" not in capsys.readouterr().err


def test_generate_refuses_five_speakers(writer, capsys):
    with pytest.raises(SystemExit):
        main(["generate", "--idea", "x", "--speakers", "5"])
    assert "invalid choice" in capsys.readouterr().err and FakeGenerator.requests == []


def test_calibrate_takes_any_engine_but_kokoro(tmp_path, monkeypatch, capsys):
    from types import SimpleNamespace

    import steno_dictation.bench.calibrate as calibrate
    import steno_dictation.tts as tts
    from steno_dictation.tts import ENGINES

    loaded = []
    monkeypatch.setattr(
        tts, "get_provider", lambda e: loaded.append(e) or SimpleNamespace(unload=lambda: None)
    )
    monkeypatch.setattr(calibrate, "calibrate", lambda *a, **kw: SimpleNamespace(curve={}))
    monkeypatch.setattr(calibrate, "write_calibration", lambda cal, out: out / "x.json")
    others = [e for e in ENGINES if e != "kokoro"]
    for engine in others:
        assert main(["calibrate", "--engine", engine, "--out", str(tmp_path)]) == 0
    assert loaded == others
    with pytest.raises(SystemExit):
        main(["calibrate", "--engine", "kokoro"])


def test_calibrate_shows_the_speed_curve_and_frees_the_engine_when_it_fails(
    tmp_path, monkeypatch, capsys
):
    from types import SimpleNamespace

    import steno_dictation.bench.calibrate as calibrate
    import steno_dictation.tts as tts

    unloaded = []
    engine = SimpleNamespace(unload=lambda: unloaded.append(True))
    monkeypatch.setattr(tts, "get_provider", lambda e: engine)
    monkeypatch.setattr(calibrate, "write_calibration", lambda cal, out: out / "x.json")
    curve = {1.0: 1.0, 1.25: 1.18}
    monkeypatch.setattr(calibrate, "calibrate", lambda *a, **kw: SimpleNamespace(curve=curve))
    assert main(["calibrate", "--curve-voices", "judge", "--out", str(tmp_path)]) == 0
    assert "speed curve: 1->1.000, 1.25->1.180" in capsys.readouterr().out

    def fails(*a, **kw):
        raise RuntimeError("the engine stopped")

    monkeypatch.setattr(calibrate, "calibrate", fails)
    with pytest.raises(RuntimeError):
        main(["calibrate", "--out", str(tmp_path)])
    assert unloaded == [True, True]  # the graphics card is freed either way


# --- steno take, with the pacer and the engine stood in for -------------------------------------


def _paced_take(target_wpm: float, words_per_line: float = 4.0):
    """30 one-line questions 2.5 s apart: 96 WPM at 4 words a line."""
    import numpy as np

    from steno_dictation.pipeline.pacing import PacingConfig, PlacedUtterance, Take
    from steno_dictation.pipeline.script import parse_script

    script = parse_script("\n".join("Q. alpha bravo charlie delta" for _ in range(30)))
    utts = [PlacedUtterance(i, i, "Q", "v", "alpha bravo charlie delta", words_per_line, 1.0,
                            1.0, 2.5 * i, 2.5 * (i + 1)) for i in range(30)]  # fmt: skip
    return Take(audio=np.zeros(75 * 8000, np.float32), sample_rate=8000, script=script,
                config=PacingConfig(target_wpm), utterances=utts, words=30 * words_per_line,
                pause_kinds=[], pauses_s=[], budget_text="budget", pauses_feasible=True,
                stretch_clamped=0, high_speed_voices=[])  # fmt: skip


@pytest.fixture
def take_cmd(tmp_path, monkeypatch):
    """``steno take`` on a two-line script with the engine and the pacer stood in for: the
    pacer records the config it got and returns a recording at 96 WPM."""
    from types import SimpleNamespace

    import steno_dictation.pipeline.pacing as pacing
    import steno_dictation.pipeline.validate as validate
    import steno_dictation.tts as tts
    from steno_dictation.audio.vad import SpeechSegments

    seen = SimpleNamespace(cfg=None, unloaded=0, engine=None)

    class Engine:
        name = "fake"

        def unload(self):
            seen.unloaded += 1

    def get_provider(engine, seed=0):
        seen.engine = (engine, seed)
        return Engine()

    def whole_clip_is_speech(audio, sr):
        return SpeechSegments([(0.0, len(audio) / sr)], len(audio) / sr)

    def pace_take(script, voices, cfg, tts, log):
        seen.cfg = cfg
        if seen.fail:
            raise RuntimeError("the engine stopped")
        return _paced_take(cfg.target_wpm)

    seen.fail = False
    monkeypatch.setattr(tts, "get_provider", get_provider)
    monkeypatch.setattr(pacing, "pace_take", pace_take)
    monkeypatch.setattr(validate, "detect_speech", whole_clip_is_speech)  # no speech model
    script = tmp_path / "burglary.txt"
    script.write_text("Q. Where were you?\nA. At home.\n", encoding="utf-8")
    seen.script = script
    return seen


def test_take_saves_the_recording_and_passes_when_on_pace(take_cmd, tmp_path, capsys):
    from steno_dictation.layout import Take as TakeFiles

    argv = ["take", str(take_cmd.script), "--wpm", "96", "--no-asr", "--no-mp3", "--seed", "3",
            "--method", "actual", "--noise-dbfs", "-50", "--count-designations"]  # fmt: skip
    assert main(argv) == 0
    out = tmp_path / "outputs" / "takes" / "burglary_96"  # named for the script and the speed
    assert TakeFiles(out).report.is_file() and not TakeFiles(out).mp3.exists()
    cfg = take_cmd.cfg
    assert (cfg.target_wpm, cfg.method.value, cfg.seed, cfg.noise_dbfs) == (96, "actual", 3, -50)
    assert cfg.count_designations and take_cmd.engine == ("qwen3tts", 3)
    assert take_cmd.unloaded == 1  # the engine leaves the card before anything else
    said = capsys.readouterr().out
    assert "engine: fake | voices: Q=" in said and f"report: {TakeFiles(out).report}" in said


def test_take_off_pace_is_exit_code_2_and_still_saved(take_cmd, tmp_path):
    from steno_dictation.layout import Take as TakeFiles

    out = tmp_path / "mine"
    assert main(["take", str(take_cmd.script), "--wpm", "200", "--no-asr", "--no-mp3",
                 "--out", str(out)]) == 2  # fmt: skip
    assert TakeFiles(out).report.is_file()  # where it went wrong is in the report


def test_take_failed_by_the_speech_check_is_exit_code_2(take_cmd, monkeypatch, capsys):
    import numpy as np

    import steno_dictation.pipeline.validate as validate

    asked = []

    def asr_validate(take, model):
        asked.append(model)
        windows = validate.timeline_windows(take)
        heard = validate.WindowStats(windows.starts, np.full(len(windows.starts), 150.0),
                                     windows.target, windows.tolerance)  # fmt: skip
        return validate.AsrValidation(heard, wer=0.1, matched_frac=0.9, transcript="",
                                      backend="cpu")  # fmt: skip

    monkeypatch.setattr(validate, "asr_validate", asr_validate)
    assert main(["take", str(take_cmd.script), "--wpm", "96", "--no-mp3",
                 "--asr-model", "tiny.en"]) == 2  # fmt: skip
    assert asked == ["tiny.en"] and "WER 10.0%" in capsys.readouterr().out


def test_take_frees_the_engine_when_pacing_fails_and_says_so_plainly(take_cmd, capsys, caplog):
    take_cmd.fail = True
    assert main(["take", str(take_cmd.script), "--wpm", "96", "--no-asr", "--no-mp3"]) == 1
    assert take_cmd.unloaded == 1
    out, err = capsys.readouterr()
    assert "Something unexpected went wrong" in out and "Traceback" not in out + err
    assert "the engine stopped" in caplog.text  # the why is in the log


def test_bench_runs_every_passage_and_writes_its_report(tmp_path, monkeypatch, capsys):
    import steno_dictation.bench.runner as runner
    from steno_dictation.bench.passages import available_passages

    got = []

    def run_bench(cfg):
        got.append(cfg)
        cfg.out_dir.mkdir(parents=True, exist_ok=True)
        return runner.BenchResult(cfg)

    monkeypatch.setattr(runner, "run_bench", run_bench)
    argv = ["bench", "--voices", "af_heart,am_michael", "--speeds", "1.0", "1.2", "--no-asr",
            "--out", str(tmp_path / "bench")]  # fmt: skip
    assert main(argv) == 0
    (cfg,) = got
    assert cfg.passages == available_passages() and cfg.voices == ["af_heart", "am_michael"]
    assert cfg.speeds == [1.0, 1.2] and cfg.asr_model is None and cfg.min_silence_ms == 100
    assert capsys.readouterr().out.strip() == f"report: {tmp_path / 'bench' / 'report.md'}"
    assert main([*argv, "--passages", "jury_charge", "--asr-model", "tiny.en"]) == 0
    assert got[-1].passages == ["jury_charge"] and got[-1].asr_model is None  # --no-asr wins


def test_generate_refuses_words_to_include_and_avoid_that_clash(monkeypatch, capsys):
    import steno_dictation.vocab.check as check

    monkeypatch.setattr(check, "conflicts", lambda inc, exc: [("testify", "testimony")])
    monkeypatch.setattr(cli, "_llm_from_args", lambda a: pytest.fail("nothing to write"))
    assert main(["generate", "--idea", "x", "--include", "testify",
                 "--exclude", "testimony"]) == 1  # fmt: skip
    assert "“testify” (must include) and “testimony” (must avoid)" in capsys.readouterr().out


def test_batch_shows_a_message_written_for_the_user_without_a_traceback(
    tmp_path, monkeypatch, capsys
):
    from steno_dictation import jobs
    from steno_dictation.errors import UserError

    def stops(*args, **kwargs):
        raise UserError("Add credit on RunPod's website.")

    monkeypatch.setattr(jobs, "run_job", stops)
    job_file = tmp_path / "job.yaml"
    job_file.write_text(
        "name: t\nidea: a bakery fire\nvariants:\n  - {category: qa}\n", encoding="utf-8"
    )
    argv = ["batch", str(job_file), "--out", str(tmp_path / "o")]
    assert main(argv) == 1
    assert "Add credit" in capsys.readouterr().out
    monkeypatch.setattr(jobs, "run_job", lambda *a, **k: None)
    assert main(argv) == 0  # the locks were let go


@pytest.mark.parametrize("what", ["ollama", "engine", "other"])
def test_a_failed_batch_says_so_plainly(tmp_path, monkeypatch, capsys, caplog, what):
    import steno_dictation.jobs as jobs
    import steno_dictation.service.jobservice as js
    from steno_dictation import _paths
    from steno_dictation.errors import explain
    from steno_dictation.llm import LLMUnavailable
    from steno_dictation.tts.worker import WorkerError

    error = {"ollama": LLMUnavailable("Ollama isn't running. Start it, then try again."),
             "engine": WorkerError("qwen3tts worker exited with code 1"),
             "other": KeyError("surprise")}[what]  # fmt: skip

    def fail(*a, **kw):
        raise error

    monkeypatch.setattr(jobs, "run_job", fail)
    monkeypatch.setattr(js, "RunLocks", FakeLocks)
    FakeLocks.events, FakeLocks.busy = [], False
    job_file = cli.Path(_paths.APP_ROOT) / "examples" / "jobs" / "blood_spatter.yaml"
    assert main(["batch", str(job_file), "--out", str(tmp_path / "o")]) == 1
    out, err = capsys.readouterr()
    assert explain(error).message in out and "cli.log" in out
    assert "Traceback" not in out + err
    assert any(r.exc_info for r in caplog.records)  # the traceback is in the log
    assert FakeLocks.events[-1][0] == "release"


def test_grade_reads_a_key_saved_by_an_older_windows_program(tmp_path, capsys):
    text = "Q. Where was Ann’s car?\nA. At home.\n"
    key, mine = tmp_path / "key.txt", tmp_path / "mine.txt"
    key.write_bytes(text.encode("cp1252"))
    mine.write_text(text, encoding="utf-8")
    assert main(["grade", str(key), str(mine)]) == 0
    key.write_bytes(text.encode("utf-16"))
    assert main(["grade", str(key), str(mine)]) == 0


# --- from the 2026-12-31 mutation sweep ----------------------------------------------------------
def _scripts(tmp_path):
    return sorted(p.name for p in (tmp_path / "outputs" / "scripts").glob("*")
                  if not p.name.endswith(".json"))  # fmt: skip


def test_generate_never_replaces_the_script_before_it(writer, tmp_path, capsys):
    """Without --out, a second idea's script was written over the first, edits and all."""
    assert main(["generate", "--idea", "a fire"]) == 0
    first = tmp_path / "outputs" / "scripts" / "qa_0.txt"
    first.write_text("Q. My own changes?\n", encoding="utf-8")
    for _ in range(2):
        assert main(["generate", "--idea", "a theft"]) == 0
    assert first.read_text(encoding="utf-8") == "Q. My own changes?\n"
    assert _scripts(tmp_path) == ["qa_0-2.txt", "qa_0-3.txt", "qa_0.txt"]
    assert first.with_name("qa_0-3.json").is_file() and "qa_0-3.txt" in capsys.readouterr().out


def test_generate_out_can_be_a_folder_and_a_file_is_replaced(writer, tmp_path, capsys):
    """A folder there was "another program may have it open", after the writer had finished."""
    folder = tmp_path / "my scripts"
    folder.mkdir()
    assert main(["generate", "--idea", "a fire", "--out", str(folder)]) == 0
    script = folder / "qa_0.txt"
    assert script.is_file() and [p.name for p in tmp_path.glob("*.json")] == []
    assert f'steno take "{script}" --wpm 225' in capsys.readouterr().out  # ready to paste
    script.write_text("old", encoding="utf-8")
    assert main(["generate", "--idea", "a fire", "--out", str(script)]) == 0
    assert script.read_text(encoding="utf-8") == "Q. Hi?\nA. Hello.\n"


@pytest.mark.parametrize("option, value, said", [
    ("--minutes", "0", "0 isn't between 0.5 and 60"),
    ("--minutes", "nan", "nan isn't between 0.5 and 60"),
    ("--wpm", "1000", "1000 isn't between 60 and 350"),
    ("--temperature", "9", "9 isn't between 0 and 2"),
    ("--include", "room 12", "'room 12': Numbers can't be keywords"),
])  # fmt: skip
def test_generate_has_the_limits_a_job_has(writer, capsys, option, value, said):
    assert main(["generate", "--idea", "a fire", option, value]) == 1
    out, err = capsys.readouterr()
    assert f"{option}: {said}" in out + err and FakeGenerator.requests == []


def test_every_word_and_source_given_to_generate_counts(writer, tmp_path):
    argv = ["generate", "--idea", "a fire", "--include", "smoke", "--include", "ash,ember",
            "--exclude", "murder", "--exclude", "arson", "--source", "The store closed at nine.",
            "--source", "The alarm rang at ten."]  # fmt: skip
    assert main(argv) == 0
    (req,) = FakeGenerator.requests
    assert [k.term for k in req.keywords if k.exclude] == ["murder", "arson"]
    assert "smoke" in [k.term for k in req.keywords] and len(req.sources) == 2


def test_a_script_says_who_wrote_it_and_what_about(writer, tmp_path):
    assert main(["generate", "--idea", "a fire", "--seed", "7"]) == 0
    meta = json.loads((tmp_path / "outputs" / "scripts" / "qa_7.json").read_text("utf-8"))
    assert (meta["topic"], meta["caption"], meta["category"]) == ("Burglary", "State v. Doe", "qa")
    assert meta["seed"] == 7 and meta["words"] == 1125


@pytest.mark.parametrize("argv, said", [
    (["count", "{tmp}/gone.txt"], "There's no file"),
    (["count", "{tmp}"], "There's no file"),
    (["family", ""], "Type a word"),
    (["family", "fire", "  "], "Type a word"),
    (["batch", "{tmp}/gone.yaml"], "There's no file"),
])  # fmt: skip
def test_what_isnt_there_is_said_plainly(tmp_path, capsys, argv, said):
    """Not a Python error."""
    assert main([a.format(tmp=tmp_path) for a in argv]) == 1
    out, err = capsys.readouterr()
    assert said in out + err and "Errno" not in out + err and "Traceback" not in out + err


def test_generate_finds_out_first_that_its_file_cant_be_written(writer, tmp_path, capsys):
    """A script that took minutes, or money, was thrown away at the end."""
    held, a_file = tmp_path / "held.txt", tmp_path / "file"
    for f in (held, a_file):
        f.write_text("old", encoding="utf-8")
    with held.open("rb"):  # another program has it open
        outs = [a_file / "x.txt"] + ([held, tmp_path / "bad?.txt"] if os.name == "nt" else [])
        for out in outs:
            assert main(["generate", "--idea", "a fire", "--out", str(out)]) == 1
            assert "can't be written" in capsys.readouterr().out
    theirs = tmp_path / "week3.json"
    theirs.write_text('{"mine": 1}', encoding="utf-8")
    assert main(["generate", "--idea", "a fire", "--out", str(tmp_path / "week3.txt")]) == 1
    assert "is another file" in capsys.readouterr().out
    assert FakeGenerator.requests == [] and theirs.read_text(encoding="utf-8") == '{"mine": 1}'
    assert held.read_text(encoding="utf-8") == "old" and not (tmp_path / "held.json").exists()
    assert not list(tmp_path.glob(".*"))  # nothing left from trying


def test_a_script_whose_file_is_taken_meanwhile_is_saved_elsewhere(
    writer, tmp_path, capsys, monkeypatch
):
    import steno_dictation.fileio as fileio

    real, out = fileio.atomic_write_text, tmp_path / "mine.txt"

    def taken(dest, text):
        if dest == out:
            raise PermissionError(13, "in use")
        real(dest, text)

    monkeypatch.setattr(fileio, "atomic_write_text", taken)
    assert main(["generate", "--idea", "a fire", "--out", str(out)]) == 0
    saved = tmp_path / "outputs" / "scripts" / "qa_0.txt"
    assert saved.read_text(encoding="utf-8") == "Q. Hi?\nA. Hello.\n"
    assert saved.with_suffix(".json").is_file() and not out.exists()
    assert str(saved) in capsys.readouterr().out
