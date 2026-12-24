"""Help → Report a problem (2026-11-01): what the zip holds, and what it hides."""

import os
import time
import zipfile

import pytest
import yaml

from steno_dictation.service.recommend import OllamaStatus


@pytest.fixture(autouse=True)
def _not_the_real_jobs_or_hardware(tmp_path, monkeypatch):
    """A report looks through every job's logs and describes the computer: here, neither the
    real jobs nor the real graphics card, and Ollama isn't running (a refused connection
    takes Windows 2 s)."""
    import steno_dictation.service.recommend as rec
    import steno_dictation.service.report as report

    monkeypatch.setattr(report, "OUTPUT_DIR", tmp_path / "no-jobs")
    monkeypatch.setattr(rec, "ollama_status", lambda host=None: OllamaStatus(False, "h"))
    _fake_hardware(monkeypatch)


def test_a_problem_report_masks_keys(tmp_path, monkeypatch):
    import steno_dictation.service.report as report

    key = "sk-proj-abcdefghijklmnopqrstuvwxyz1234"
    _no_keys_in_env(monkeypatch, tmp_path, f"OPENAI_API_KEY={key}\n")
    logs = tmp_path / "logs"
    logs.mkdir()
    line = f"calling with {key} and sk-ant-ZZZZZZZZZZZZZZZZZZZZ\n"
    (logs / "app.log").write_text(line, encoding="utf-8")
    job = tmp_path / "job"
    (job / "logs").mkdir(parents=True)
    (job / "logs" / "run-20261101-120000-run1.log").write_text("ERROR boom\n", encoding="utf-8")
    monkeypatch.setattr(report, "LOG_DIR", logs)
    out = report.make_report(tmp_path / "r.zip", job, extra="the error text")
    with zipfile.ZipFile(out) as z:
        names = set(z.namelist())
        everything = " ".join(z.read(n).decode("utf-8") for n in names)
    assert {"README.txt", "computer.txt", "problem.txt", "logs/app.log"} <= names
    assert "job/run-20261101-120000-run1.log" in names
    assert "abcdefghijklmnop" not in everything and "ZZZZZZZZZZZZ" not in everything
    assert "boom" in everything and "the error text" in everything


def _zip_texts(path):
    with zipfile.ZipFile(path) as z:
        return {n: z.read(n).decode("utf-8") for n in z.namelist()}


def _no_keys_in_env(monkeypatch, tmp_path, keys_text=""):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("STENO_KEYS_FILE", str(tmp_path / "keys.env"))
    (tmp_path / "keys.env").write_text(keys_text, encoding="utf-8")


def _fake_hardware(monkeypatch, gpus=True, fail=None):
    import steno_dictation.service.system as system
    from steno_dictation.service.system import GpuInfo, Hardware

    def probe():
        if fail:
            raise fail
        cards = (GpuInfo(0, "NVIDIA GeForce RTX 5090", 31.8, "590.12"),) if gpus else ()
        return Hardware("Windows 11", "Test CPU", 8, 16, 63.7, cards,
                        None if gpus else "no NVIDIA GPU found")  # fmt: skip

    monkeypatch.setattr(system, "probe_hardware", probe)
    monkeypatch.setattr(system, "free_vram_gb", lambda index=0: 20.0)


def test_a_stored_key_is_hidden_even_when_it_does_not_look_like_a_key(tmp_path, monkeypatch):
    import steno_dictation.service.report as report

    secret = "plainsecretvalue987"  # no sk- prefix: only the stored key itself can catch it
    _no_keys_in_env(monkeypatch, tmp_path, f"ANTHROPIC_API_KEY={secret}\n")
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "app.log").write_text(f"request failed for key {secret}\n", encoding="utf-8")
    job = tmp_path / "job"
    (job / "logs").mkdir(parents=True)
    (job / "logs" / "run-20261101-120000-run1.log").write_text(f"auth {secret}\n",
                                                               encoding="utf-8")  # fmt: skip
    (job / "logs" / "job-20261101-120000-run1.yaml").write_text(f"note: {secret}\n",
                                                                encoding="utf-8")  # fmt: skip
    monkeypatch.setattr(report, "LOG_DIR", logs)
    texts = _zip_texts(report.make_report(tmp_path / "r.zip", job, extra=f"401 for {secret}"))
    assert {"logs/app.log", "job/run-20261101-120000-run1.log",
            "job/job-20261101-120000-run1.yaml", "problem.txt"} <= set(texts)  # fmt: skip
    assert not any(secret in t for t in texts.values())
    assert "pl…e987" in texts["logs/app.log"]  # masked, so the reader still sees a key was there


def test_a_report_holds_the_newest_run_logs_and_never_scripts(tmp_path, monkeypatch):
    import steno_dictation.service.report as report

    _no_keys_in_env(monkeypatch, tmp_path)
    job = tmp_path / "job"
    (job / "logs").mkdir(parents=True)
    for i in range(1, 6):
        log = job / "logs" / f"run-2026110{i}-120000-run{i}.log"
        log.write_text(f"run {i}\n", encoding="utf-8")
        snap = job / "logs" / f"job-2026110{i}-120000-run{i}.yaml"
        snap.write_text("name: t\n", encoding="utf-8")
        os.utime(log, (time.time() - 3600 * (6 - i),) * 2)
    (job / "scripts" / "qa-1").mkdir(parents=True)
    (job / "scripts" / "qa-1" / "script.txt").write_text("Q. Private?\n", encoding="utf-8")
    (job / "recordings" / "qa-1").mkdir(parents=True)
    (job / "recordings" / "qa-1" / "qa-1.wav").write_bytes(b"RIFF")
    monkeypatch.setattr(report, "LOG_DIR", tmp_path / "no-logs-yet")
    texts = _zip_texts(report.make_report(tmp_path / "out" / "r.zip", job))
    runs = sorted(n for n in texts if n.startswith("job/run-"))
    assert runs == [f"job/run-2026110{i}-120000-run{i}.log" for i in (3, 4, 5)]
    assert {f"job/job-2026110{i}-120000-run{i}.yaml" for i in (3, 4, 5)} <= set(texts)
    assert not any("script" in n or "recording" in n or n.startswith("logs/") for n in texts)
    assert "problem.txt" not in texts  # nothing to report beyond the logs
    assert "Private?" not in " ".join(texts.values())


def test_a_long_log_keeps_its_end_and_an_unreadable_one_is_skipped(tmp_path, monkeypatch):
    import steno_dictation.service.report as report

    _no_keys_in_env(monkeypatch, tmp_path)
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "app.log").write_text("START " + "x" * 200 + " the failure at the end\n",
                                  encoding="utf-8")  # fmt: skip
    (logs / "a-worker.log").write_text("locked by another program\n", encoding="utf-8")
    (logs / "short.log").write_bytes(b"all of it\n")
    real_tail = report._tail

    def tail(path):
        if path.name == "a-worker.log":  # sorts first: the logs after it still go in
            raise PermissionError("in use")
        return real_tail(path)

    monkeypatch.setattr(report, "LOG_DIR", logs)
    monkeypatch.setattr(report, "MAX_FILE", 60)
    monkeypatch.setattr(report, "_tail", tail)
    texts = _zip_texts(report.make_report(tmp_path / "new" / "folder" / "r.zip"))
    app = texts["logs/app.log"]
    assert app.startswith("[... start cut ...]") and app.rstrip().endswith("failure at the end")
    assert "START" not in app and len(app) == len("[... start cut ...]\n") + 60  # the last 60
    assert texts["logs/short.log"] == "all of it\n"  # a short log goes in whole
    assert "logs/a-worker.log" not in texts and "computer.txt" in texts


@pytest.mark.parametrize("installed, says", [(False, "(source checkout)"), (True, "(installed)")])
def test_the_report_says_which_kind_of_copy_it_came_from(monkeypatch, installed, says):
    import platform

    import steno_dictation
    import steno_dictation.service.report as report

    monkeypatch.setattr(report, "INSTALLED", installed)
    first, _, rest = report.computer().partition("\n")
    assert first == f"Steno Dictation Generator {steno_dictation.__version__} {says}"
    assert f"Python: {platform.python_version()}\n" in rest


def test_the_report_describes_the_graphics_card_processor_and_memory():
    import steno_dictation.service.report as report

    text = report.computer()
    assert "Graphics card 0: NVIDIA GeForce RTX 5090, 32 GB (20.0 GB free), driver 590.12" in text
    assert "Processor: Test CPU (8 cores, 16 threads)" in text and "Memory: 64 GB" in text


def test_the_report_says_why_no_graphics_card_was_found(monkeypatch):
    import steno_dictation.service.report as report

    _fake_hardware(monkeypatch, gpus=False)
    text = report.computer()
    assert "No graphics card found: no NVIDIA GPU found" in text and "Graphics card 0" not in text


def test_a_report_is_still_made_when_the_hardware_cant_be_read(monkeypatch):
    import steno_dictation.service.report as report

    _fake_hardware(monkeypatch, fail=RuntimeError("NVML exploded"))
    text = report.computer()
    assert "couldn't describe the hardware: RuntimeError: NVML exploded" in text
    assert text.startswith("Steno Dictation Generator ")


def test_settings_only_keeps_numbers_and_choices_and_hides_the_persons_words():
    from steno_dictation.service.report import settings_only

    job = """name: my private job
idea: the deposition of Jane Roe, a real patient
guidance: use her actual diagnosis
wpm: 225
engine: qwen3tts
mp3: true
include: [cranium, "blood spatter"]
sources:
  - {text: "Pasted from a real transcript: Q. Did you see him?"}
  - {url: "https://example.com/case/123"}
  - {file: 'C:\\Users\\someone\\Desktop\\real depo.docx'}
llm: {provider: anthropic, model: claude-x, base_url: "https://internal.example.com"}
drafts: [{name: a, category: qa, minutes: 5}]
a_setting_added_later: some new private text
"""
    out = settings_only(job)
    for private in ("Jane Roe", "diagnosis", "cranium", "blood spatter", "Pasted from",
                    "my private", "example.com", "real depo", "new private text",
                    "internal"):  # fmt: skip
        assert private not in out, private
    assert "wpm: 225" in out and "engine: qwen3tts" in out and "mp3: true" in out
    assert "provider: anthropic" in out and "model: claude-x" in out and "category: qa" in out
    assert "(hidden: 14 characters)" in out  # how much was there can matter; what it said can't
    assert "couldn't be read" in settings_only("a: [unclosed")


def test_settings_only_numbers_the_speakers_instead_of_naming_them():
    from steno_dictation.service.report import settings_only

    out = settings_only("""voices: {MS. ROE: irish_f, THE COURT: judge}
variants:
  - {wpm: 225, voices: {DR. DOE: bm_x}}
  - {wpm: 200, voices: {}}
""")
    data = yaml.safe_load(out)
    assert "ROE" not in out and "DOE" not in out and "COURT" not in out
    assert list(data["voices"]) == ["speaker 1", "speaker 2"]  # how many still shows
    assert list(data["variants"][0]["voices"]) == ["speaker 1"]
    assert data["variants"][0]["wpm"] == 225 and data["variants"][1]["voices"] == {}


def test_a_report_scrubs_the_user_and_hides_the_persons_words(tmp_path, monkeypatch):
    import steno_dictation.service.report as report

    _no_keys_in_env(monkeypatch, tmp_path)
    home = tmp_path / "Users" / "Jane.Roe"
    monkeypatch.setattr(report.Path, "home", lambda: home)
    monkeypatch.setenv("USERNAME", "Jane.Roe")
    monkeypatch.setattr(report, "OUTPUT_DIR", tmp_path / "none")
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "app.log").write_text(f"couldn't open {home}\\Desktop\\x.docx, user jane.roe\n",
                                  encoding="utf-8")  # fmt: skip
    job = tmp_path / "job"
    (job / "logs").mkdir(parents=True)
    (job / "logs" / "run-1.log").write_text("done\n", encoding="utf-8")
    (job / "logs" / "job-1.yaml").write_text("idea: the Roe matter\nwpm: 200\n", encoding="utf-8")
    monkeypatch.setattr(report, "LOG_DIR", logs)
    texts = _zip_texts(report.make_report(tmp_path / "r.zip", job))
    assert "Jane.Roe" not in " ".join(texts.values()) and "jane.roe" not in texts["logs/app.log"]
    assert "<home>\\Desktop\\x.docx" in texts["logs/app.log"]
    assert "Roe matter" not in texts["job/job-1.yaml"] and "wpm: 200" in texts["job/job-1.yaml"]
    assert "Please look through it" in texts["README.txt"]


def test_a_report_finds_the_failed_run_after_the_job_was_changed(tmp_path, monkeypatch):
    """Failed in one job, then New job: Help → Report still has to hold that run's log."""
    import steno_dictation.service.report as report

    _no_keys_in_env(monkeypatch, tmp_path)
    outputs = tmp_path / "outputs"
    failed = outputs / "jobs" / "earlier" / "logs"
    failed.mkdir(parents=True)
    (failed / "run-20261101-120000-run1.log").write_text("the failure\n", encoding="utf-8")
    current = outputs / "jobs" / "new-job"
    current.mkdir()
    monkeypatch.setattr(report, "OUTPUT_DIR", outputs)
    monkeypatch.setattr(report, "LOG_DIR", tmp_path / "none")
    texts = _zip_texts(report.make_report(tmp_path / "r.zip", current))
    assert "the failure" in texts["job/run-20261101-120000-run1.log"]


def test_the_open_jobs_runs_go_in_once(tmp_path, monkeypatch):
    """The open job is one of all the jobs too: its newest runs are found both ways."""
    import steno_dictation.service.report as report

    _no_keys_in_env(monkeypatch, tmp_path)
    outputs = tmp_path / "outputs"
    job = outputs / "jobs" / "open-job"
    (job / "logs").mkdir(parents=True)
    (job / "logs" / "run-20261101-120000-run1.log").write_text("ran\n", encoding="utf-8")
    (job / "logs" / "job-20261101-120000-run1.yaml").write_text("wpm: 200\n", encoding="utf-8")
    monkeypatch.setattr(report, "OUTPUT_DIR", outputs)
    monkeypatch.setattr(report, "LOG_DIR", tmp_path / "none")
    with zipfile.ZipFile(report.make_report(tmp_path / "r.zip", job)) as z:
        names = z.namelist()
    assert names.count("job/run-20261101-120000-run1.log") == 1
    assert names.count("job/job-20261101-120000-run1.yaml") == 1


def test_a_run_whose_settings_cant_be_read_still_goes_in(tmp_path, monkeypatch):
    import steno_dictation.service.report as report

    _no_keys_in_env(monkeypatch, tmp_path)
    job = tmp_path / "job"
    (job / "logs").mkdir(parents=True)
    (job / "logs" / "run-20261101-120000-run1.log").write_text("ran\n", encoding="utf-8")
    (job / "logs" / "job-20261101-120000-run1.yaml").write_bytes(b"idea: \xff\xfe broken\n")
    monkeypatch.setattr(report, "LOG_DIR", tmp_path / "none")
    texts = _zip_texts(report.make_report(tmp_path / "r.zip", job))
    assert "ran" in texts["job/run-20261101-120000-run1.log"]
    assert "job/job-20261101-120000-run1.yaml" not in texts and "computer.txt" in texts


def test_the_report_says_the_time_zone_and_the_disk_with_the_jobs():
    import steno_dictation.service.report as report

    text = report.computer()
    assert f"Time zone: {time.strftime('%z')}, for reading" in text
    assert "Disk with the jobs: " in text


def _broken_ollama(host=None):
    raise RuntimeError("boom")


@pytest.mark.parametrize("ollama, says", [
    (lambda host=None: OllamaStatus(True, "h", "0.12.3"), "Ollama: 0.12.3\n"),
    (lambda host=None: OllamaStatus(False, "h"), "Ollama: not running\n"),
    (_broken_ollama, "(couldn't ask Ollama: RuntimeError)\n"),
])  # fmt: skip
def test_the_report_says_which_ollama_is_running(monkeypatch, ollama, says):
    import steno_dictation.service.recommend as rec
    import steno_dictation.service.report as report

    monkeypatch.setattr(rec, "ollama_status", ollama)
    assert report.computer().endswith(says)


@pytest.mark.parametrize("name, hidden", [("Abe", True), ("Abel", True), ("Al", False)])
def test_a_name_is_hidden_unless_its_too_short_to_tell_from_a_word(monkeypatch, name, hidden):
    import steno_dictation.service.report as report

    monkeypatch.setenv("USERNAME", name)
    out = report._scrub(f"signed in as {name} today, Alpha and Abel-like")
    assert (name not in out.replace("Abel-like", "").replace("Alpha", "")) is hidden
    assert ("<user>" in out) is hidden


# from the 2026-11-11 sweep (was in test_gui_sweep.py)
def test_the_report_hides_the_short_form_of_the_home_folder(monkeypatch):
    from steno_dictation.service import report

    monkeypatch.setattr(report, "_short_path", lambda p: r"C:\Users\CHRIST~1")
    monkeypatch.setenv("USERNAME", "Christopher Smith")
    text = report._scrub(r"File C:\Users\CHRIST~1\AppData\Local\Temp\x.py, CHRIST~1 again")
    assert "CHRIST" not in text.upper().replace("<USER>", "").replace("<HOME>", "")
