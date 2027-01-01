"""Checks before a run say what would stop it (2026-11-01)."""

import json

import pytest

import steno_dictation.service.preflight as pf
import steno_dictation.service.recommend as rec
from steno_dictation.jobs import parse_job
from steno_dictation.llm.ollama import OllamaModel
from steno_dictation.service.recommend import OllamaStatus
from steno_dictation.service.system import GpuInfo, Hardware

CPU_ONLY = Hardware("Windows", "cpu", 8, 16, 32.0, ())
RTX = Hardware("Windows", "cpu", 8, 16, 32.0, (GpuInfo(0, "RTX", 32.0, "580"),))
JOB = "name: p\nidea: x\nengine: qwen3tts\nvariants: [{wpm: 180, minutes: 5}]\n"


def ollama_with(*names) -> OllamaStatus:
    models = tuple(OllamaModel(n, 9e9, "?", "?", "?") for n in names)
    return OllamaStatus(True, "http://127.0.0.1:11434", models=models)


@pytest.fixture
def ready(monkeypatch):
    """Everything in place: engines installed, models cached, plenty of disk, no other GPU use."""
    monkeypatch.setattr(rec, "engine_installed", lambda spec: True)
    monkeypatch.setattr(pf, "_hf_cached", lambda repo: True)
    monkeypatch.setattr(pf, "_free_gb", lambda path: 500.0)
    monkeypatch.setattr(pf, "_vram_used_by_others", lambda: 1.0)
    monkeypatch.setattr(pf, "online", lambda: pytest.fail("no download needed: don't go online"))
    monkeypatch.setattr(rec, "ollama_status",
                        lambda host=None: pytest.fail("Ollama shouldn't be asked"))  # fmt: skip
    return monkeypatch


def test_preflight_lists_everything_that_would_stop_a_run(tmp_path, monkeypatch):
    job = parse_job(JOB)
    down = OllamaStatus(False, "http://127.0.0.1:11434")
    monkeypatch.setattr(rec, "engine_installed", lambda spec: False)
    monkeypatch.setattr(pf, "_free_gb", lambda path: 0.5)
    got = pf.check(job, tmp_path / "out", hardware=CPU_ONLY, ollama=down)
    text = " ".join(got.problems)
    assert "isn't running" in text and "isn't installed" in text and "disk space" in text
    assert "graphics card" not in text  # a warning, not a stop (2026-12-23)
    assert any("on the processor" in w for w in got.warnings)


def test_a_writer_must_be_downloaded(ready, tmp_path):
    up = OllamaStatus(True, "http://127.0.0.1:11434", models=())
    got = pf.check(parse_job(JOB), tmp_path / "out", hardware=RTX, ollama=up)
    assert got.problems == ["No script writer is downloaded yet. Download one in Set up "
                            "(Gemma 4 is the default)."]  # fmt: skip


def test_a_cloud_writer_needs_its_key_if_it_has_to_write(ready, tmp_path):
    job = parse_job(JOB + "llm: {provider: anthropic}\n")
    for name in ("ANTHROPIC_API_KEY", "RUNPOD_API_KEY"):
        ready.delenv(name, raising=False)
    got = pf.check(job, tmp_path / "out", hardware=RTX)
    assert len(got.problems) == 1 and "no key for Claude" in got.problems[0]
    ready.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-" + "x" * 40)
    assert pf.check(job, tmp_path / "out", hardware=RTX).ok


def test_a_runpod_key_isnt_a_script_writer():
    from steno_dictation.service import missing

    assert "No script writer" in missing.writer(None, {"runpod": True}, True).text
    assert missing.writer(None, {"runpod": True, "openai": True}, True) is None


def test_a_ready_job_passes(ready, tmp_path):
    got = pf.check(parse_job(JOB), tmp_path, hardware=RTX, ollama=ollama_with("gemma4:26b"))
    assert got.ok and got.problems == [] and got.warnings == []


def test_a_chosen_writer_that_isnt_downloaded_blocks(ready, tmp_path):
    job = parse_job(JOB + "llm: {model: qwen3:8b}\n")
    got = pf.check(job, tmp_path, hardware=RTX, ollama=ollama_with("gemma4:26b"))
    assert not got.ok and "qwen3:8b isn't downloaded" in got.problems[0]
    got = pf.check(job, tmp_path, hardware=RTX, ollama=ollama_with("qwen3:8b:latest"))
    assert got.ok


def test_ollama_is_asked_when_the_caller_has_no_status(ready, tmp_path):
    hosts = []
    ready.setattr(rec, "ollama_status",
                  lambda host=None: hosts.append(host) or ollama_with("gemma4:26b"))  # fmt: skip
    job = parse_job(JOB + "llm: {base_url: 'http://gpu-box:11434'}\n")
    assert pf.check(job, tmp_path, hardware=RTX).ok
    assert hosts == ["http://gpu-box:11434"]


def test_scripts_already_written_dont_need_the_writer(ready, tmp_path):
    script = tmp_path / "mine.txt"
    script.write_text("Q. Hi?\nA. Hi.\n", encoding="utf-8")
    job = parse_job(
        f"name: p\nengine: qwen3tts\nvariants: [{{wpm: 180, script: '{script.as_posix()}'}}]\n"
    )
    down = OllamaStatus(False, "http://127.0.0.1:11434")
    assert pf.check(job, tmp_path, hardware=RTX, ollama=down).ok


def test_scripts_only_skips_voices_and_the_graphics_card_once_drafts_exist(ready, tmp_path):
    ready.setattr(rec, "engine_installed", lambda spec: False)
    job = parse_job("name: p\nidea: x\ndrafts: [{name: qa, count: 2}]\n")
    got = pf.check(job, tmp_path, scripts_only=True, hardware=CPU_ONLY,
                   ollama=ollama_with("gemma4:26b"))  # fmt: skip
    assert got.ok and any("processor" in w for w in got.warnings)  # writing on the CPU is slow
    for name in job.draft_index():
        (tmp_path / "scripts" / name).mkdir(parents=True)
        (tmp_path / "scripts" / name / "script.txt").write_text("Q. Hi?\n", encoding="utf-8")
    got = pf.check(job, tmp_path, scripts_only=True, hardware=CPU_ONLY, ollama=None)
    assert got.ok and got.warnings == []  # nothing to write, nothing to record


def test_first_time_downloads_need_internet(ready, tmp_path):
    ready.setattr(pf, "_hf_cached", lambda repo: False)
    ready.setattr(pf, "online", lambda: False)
    job = parse_job(JOB)
    got = pf.check(job, tmp_path, hardware=RTX, ollama=ollama_with("gemma4:26b"))
    assert len(got.problems) == 1 and "offline" in got.problems[0]
    assert "about 5 GB" in got.problems[0]  # Qwen3-TTS plus Whisper, as Set up says
    ready.setattr(pf, "online", lambda: True)
    assert pf.check(job, tmp_path, hardware=RTX, ollama=ollama_with("gemma4:26b")).ok


def test_first_time_downloads_say_how_much_space_the_cache_has(ready, tmp_path):
    ready.setattr(pf, "_hf_cached", lambda repo: False)
    ready.setattr(pf, "online", lambda: True)
    ready.setattr(pf, "_free_gb", lambda path: 5.0 if path == pf.CACHE_DIR else 500.0)
    got = pf.check(parse_job(JOB), tmp_path, hardware=RTX, ollama=ollama_with("gemma4:26b"))
    assert len(got.problems) == 1 and "GB of free space, and 5.0 GB is free" in got.problems[0]


def test_only_whisper_missing_is_a_small_download(ready, tmp_path):
    ready.setattr(pf, "_hf_cached", lambda repo: "whisper" not in repo)
    ready.setattr(pf, "online", lambda: False)
    got = pf.check(parse_job(JOB), tmp_path, hardware=RTX, ollama=ollama_with("gemma4:26b"))
    assert "about 0.2 GB" in got.problems[0]
    no_asr = parse_job(JOB + "asr: false\n")
    assert pf.check(no_asr, tmp_path, hardware=RTX, ollama=ollama_with("gemma4:26b")).ok


def test_missing_ffmpeg_blocks_mp3s_and_videos(ready, tmp_path):
    import imageio_ffmpeg

    def gone():
        raise RuntimeError("no ffmpeg binary")

    ready.setattr(imageio_ffmpeg, "get_ffmpeg_exe", gone)
    got = pf.check(parse_job(JOB), tmp_path, hardware=RTX, ollama=ollama_with("gemma4:26b"))
    assert len(got.problems) == 1 and "ffmpeg" in got.problems[0]
    plain = parse_job(JOB + "mp3: false\nvideo: false\n")
    assert pf.check(plain, tmp_path, hardware=RTX, ollama=ollama_with("gemma4:26b")).ok


def _on(gpu: GpuInfo) -> Hardware:
    return Hardware("Windows", "cpu", 8, 16, 32.0, (gpu,))


OLD_CARD = GpuInfo(0, "GTX 1080", 8.0, "581", 6.1)


@pytest.mark.parametrize("gpu, why", [
    (OLD_CARD, "GTX 1080 is too old"),
    (GpuInfo(0, "RTX 3050 Laptop GPU", 4.0, "581", 8.6), "needs about 5 GB"),
])  # fmt: skip
def test_a_card_the_voices_cant_use_stops_the_run_before_it_starts(ready, tmp_path, gpu, why):
    got = pf.check(parse_job(JOB), tmp_path, hardware=_on(gpu), ollama=ollama_with("gemma4:26b"))
    assert len(got.problems) == 1 and why in got.problems[0]


@pytest.mark.parametrize("job, scripts_only", [
    (JOB + "drafts: [{name: qa, count: 2}]\n", True),  # writing scripts doesn't use the voices
    (JOB.replace("qwen3tts", "kokoro"), False),  # an engine that doesn't need a newer card
])  # fmt: skip
def test_an_old_card_doesnt_stop_what_doesnt_use_it(ready, tmp_path, job, scripts_only):
    got = pf.check(parse_job(job), tmp_path, scripts_only=scripts_only, hardware=_on(OLD_CARD),
                   ollama=ollama_with("gemma4:26b"))  # fmt: skip
    assert got.ok


def test_too_little_free_memory_for_the_voices_is_a_warning(ready, tmp_path):
    ready.setattr(pf, "_vram_used_by_others", lambda: 4.0)
    eight = _on(GpuInfo(0, "RTX 3070", 8.0, "617", 8.6))
    got = pf.check(parse_job(JOB), tmp_path, hardware=eight, ollama=ollama_with("gemma4:26b"))
    assert got.ok and len(got.warnings) == 1
    assert "4.0 GB is free now" in got.warnings[0] and "about 5 GB" in got.warnings[0]
    ready.setattr(pf, "_vram_used_by_others", lambda: 3.0)  # 5 GB free: enough for one at a time
    got = pf.check(parse_job(JOB), tmp_path, hardware=eight, ollama=ollama_with("gemma4:26b"))
    assert got.ok and got.warnings == []
    twelve = _on(GpuInfo(0, "RTX 3060", 12.0, "617", 8.6))  # plenty for the voices, but busy
    ready.setattr(pf, "_vram_used_by_others", lambda: 6.0)
    got = pf.check(parse_job(JOB), tmp_path, hardware=twelve, ollama=ollama_with("gemma4:26b"))
    assert got.ok and len(got.warnings) == 1 and "Other programs" in got.warnings[0]


def test_a_busy_graphics_card_is_a_warning(ready, tmp_path):
    ready.setattr(pf, "_vram_used_by_others", lambda: 20.0)
    got = pf.check(parse_job(JOB), tmp_path, hardware=RTX, ollama=ollama_with("gemma4:26b"))
    assert got.ok and len(got.warnings) == 1 and "20 GB" in got.warnings[0]
    ready.setattr(pf, "_vram_used_by_others", lambda: None)  # no NVML: no warning
    assert pf.check(parse_job(JOB), tmp_path, hardware=RTX,
                    ollama=ollama_with("gemma4:26b")).warnings == []  # fmt: skip


def test_the_hardware_is_probed_when_not_given(ready, tmp_path):
    import steno_dictation.service.system as system

    ready.setattr(system, "probe_hardware", lambda: CPU_ONLY)
    got = pf.check(parse_job(JOB), tmp_path, ollama=ollama_with("gemma4:26b"))
    assert got.ok and "recordings are made on the processor" in got.warnings[0]

    def broken():
        raise RuntimeError("probe failed")

    ready.setattr(system, "probe_hardware", broken)
    got = pf.check(parse_job(JOB), tmp_path, ollama=ollama_with("gemma4:26b"))
    assert got.ok and got.warnings == []


def test_online_tries_a_connection(monkeypatch):
    import urllib.request

    monkeypatch.setattr(urllib.request, "getproxies", lambda: {})

    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    asked, tried = [], []

    def lookup(host, port, **kw):
        asked.append((host, port))
        return [(0, 0, 0, "", ("10.0.0.1", 443))]

    monkeypatch.setattr(pf.socket, "getaddrinfo", lookup)
    monkeypatch.setattr(pf.socket, "create_connection",
                        lambda addr, timeout: tried.append(addr) or Conn())  # fmt: skip
    assert pf.online()
    assert asked == [("huggingface.co", 443)]  # where the models come from, over HTTPS
    assert tried == [("10.0.0.1", 443)]

    def no_network(addr, timeout):
        raise OSError("getaddrinfo failed")

    monkeypatch.setattr(pf.socket, "create_connection", no_network)
    assert not pf.online()


def test_online_gives_up_in_time_however_many_addresses_there_are(monkeypatch):
    """A firewall that drops connections: each address takes as long as it's given."""
    import urllib.request

    clock = [0.0]

    def drops(addr, timeout):
        clock[0] += timeout
        raise TimeoutError("timed out")

    monkeypatch.setattr(urllib.request, "getproxies", lambda: {})
    monkeypatch.setattr(pf.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(
        pf.socket,
        "getaddrinfo",
        lambda *a, **k: [(0, 0, 0, "", (f"10.0.0.{i}", 443)) for i in range(8)],
    )
    monkeypatch.setattr(pf.socket, "create_connection", drops)
    assert not pf.online(timeout=3.0) and clock[0] <= 3.0


def test_behind_a_proxy_it_counts_as_online(monkeypatch):
    """A school or office network allows only the proxy: a direct connection fails, but the
    model downloads go through the proxy, so the run must not be stopped as offline."""
    import urllib.request

    def direct(addr, timeout):
        raise OSError("blocked")

    monkeypatch.setattr(pf.socket, "create_connection", direct)
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {"https": "http://proxy:8080"})
    assert pf.online()


def test_an_unreadable_proxy_setting_falls_back_to_a_direct_check(monkeypatch):
    import urllib.request

    def broken():
        raise ValueError("bad proxy entry in the registry")

    def no_network(*a, **k):
        raise OSError("getaddrinfo failed")

    monkeypatch.setattr(urllib.request, "getproxies", broken)
    monkeypatch.setattr(pf.socket, "getaddrinfo", no_network)
    assert pf.online() is False


def test_rewriting_or_replacing_earlier_drafts_needs_the_writer(ready, tmp_path):
    job = parse_job("name: p\nidea: x\nengine: qwen3tts\ndrafts: [{name: qa}]\n"
                    "variants: [{draft: qa, wpm: 180}]\n")  # fmt: skip
    (tmp_path / "scripts" / "qa").mkdir(parents=True)
    (tmp_path / "scripts" / "qa" / "script.txt").write_text("Q. Hi?\nA. Hi.\n", encoding="utf-8")
    down = OllamaStatus(False, "http://127.0.0.1:11434")
    assert pf.check(job, tmp_path, hardware=RTX, ollama=down).ok  # the script is there
    got = pf.check(job, tmp_path, hardware=RTX, ollama=down, will_write=True)
    assert not got.ok and "isn't running" in got.problems[0]


def test_a_cancelled_model_download_still_counts_as_to_download(ready, tmp_path):
    import steno_dictation.service.installer as inst

    ready.setattr(inst, "model_finished", lambda engine: False)  # Set up's download stopped
    ready.setattr(pf, "online", lambda: False)
    got = pf.check(parse_job(JOB), tmp_path, hardware=RTX, ollama=ollama_with("gemma4:26b"))
    assert not got.ok and "offline" in got.problems[0]


def test_an_engine_set_up_cant_install_says_so(ready, tmp_path):
    ready.setattr(rec, "engine_installed", lambda spec: False)
    job = parse_job("name: p\nidea: x\nengine: chatterbox\nvariants: [{wpm: 180, minutes: 5}]\n")
    got = pf.check(job, tmp_path, hardware=RTX, ollama=ollama_with("gemma4:26b"))
    assert any("isn't part of this version" in p for p in got.problems)


def test_hf_cache_counts_only_downloaded_snapshots(tmp_path, monkeypatch):
    monkeypatch.setenv("HF_HOME", str(tmp_path))
    snaps = tmp_path / "hub" / "models--Qwen--Qwen3-TTS-12Hz-1.7B-Base" / "snapshots"
    assert not pf._hf_cached("Qwen/Qwen3-TTS-12Hz-1.7B-Base")
    snaps.mkdir(parents=True)
    assert not pf._hf_cached("Qwen/Qwen3-TTS-12Hz-1.7B-Base")  # an interrupted download
    (snaps / "abc123").mkdir()
    assert pf._hf_cached("Qwen/Qwen3-TTS-12Hz-1.7B-Base")


def test_vram_in_use_comes_from_nvml(monkeypatch):
    import steno_dictation.service.system as system

    class Memory:
        used = 12.5e9

    class Nvml:
        def nvmlDeviceGetHandleByIndex(self, i):
            return i

        def nvmlDeviceGetMemoryInfo(self, handle):
            if handle != 0:
                raise RuntimeError("only one GPU here")
            return Memory()

    monkeypatch.setattr(system, "_nvml", lambda: Nvml())
    assert pf._vram_used_by_others() == 12.5  # the first GPU, the one recommendations use
    monkeypatch.setattr(system, "_nvml", lambda: None)
    assert pf._vram_used_by_others() is None

    class Broken(Nvml):
        def nvmlDeviceGetMemoryInfo(self, handle):
            raise RuntimeError("GPU is lost")

    monkeypatch.setattr(system, "_nvml", lambda: Broken())
    assert pf._vram_used_by_others() is None


@pytest.mark.parametrize("provider", ["anthropic", "openai"])
def test_cloud_writers_dont_need_ollama(ready, tmp_path, provider):
    job = parse_job(JOB + f"llm: {{provider: {provider}}}\n")
    ready.setenv(f"{provider.upper()}_API_KEY", "sk-" + "x" * 40)
    down = OllamaStatus(False, "http://127.0.0.1:11434")
    assert pf.check(job, tmp_path, hardware=RTX, ollama=down).ok


def test_recording_drafts_already_written_doesnt_need_the_writer(ready, tmp_path):
    job = parse_job("name: p\nidea: x\nengine: qwen3tts\ndrafts: [{name: qa, count: 2}]\n"
                    "variants: [{wpm: 180, draft: qa}]\n")  # fmt: skip
    for name in job.draft_index():
        (tmp_path / "scripts" / name).mkdir(parents=True)
        (tmp_path / "scripts" / name / "script.txt").write_text("Q. Hi?\n", encoding="utf-8")
    down = OllamaStatus(False, "http://127.0.0.1:11434")
    assert pf.check(job, tmp_path, hardware=RTX, ollama=down).ok


def test_scripts_only_doesnt_need_the_voice_engine_or_disk_for_recordings(ready, tmp_path):
    ready.setattr(rec, "engine_installed", lambda spec: False)
    ready.setattr(pf, "_free_gb", lambda path: 0.1)
    got = pf.check(parse_job(JOB), tmp_path, scripts_only=True, hardware=RTX,
                   ollama=ollama_with("gemma4:26b"))  # fmt: skip
    assert got.ok


def test_the_disk_check_counts_the_recordings_length(ready, tmp_path):
    job = parse_job("name: p\nidea: x\nengine: qwen3tts\n"
                    "variants: [{wpm: 180, minutes: 40}, {wpm: 200, minutes: 20}]\n")  # fmt: skip
    # an hour of recordings at 40 MB a minute is 2.4 GB, plus 2 GB to spare: 4.4 GB
    ready.setattr(pf, "_free_gb", lambda path: 4.2)
    got = pf.check(job, tmp_path, hardware=RTX, ollama=ollama_with("gemma4:26b"))
    assert len(got.problems) == 1 and "about 4.4 GB is needed and 4.2 GB is free" in got.problems[0]
    assert f"with {tmp_path.anchor}. Free some space" in got.problems[0]  # names the disk
    ready.setattr(pf, "_free_gb", lambda path: 4.6)
    assert pf.check(job, tmp_path, hardware=RTX, ollama=ollama_with("gemma4:26b")).ok


def test_downloads_need_their_size_plus_room_to_spare(ready, tmp_path):
    ready.setattr(pf, "_hf_cached", lambda repo: False)  # Qwen3-TTS and Whisper: 4.7 GB
    ready.setattr(pf, "online", lambda: True)
    job = parse_job(JOB)
    for cache_free, ok in ((7.0, True), (6.4, False)):  # 4.7 GB + 2 GB to spare
        ready.setattr(pf, "_free_gb", lambda p, f=cache_free: f if p == pf.CACHE_DIR else 500.0)
        got = pf.check(job, tmp_path, hardware=RTX, ollama=ollama_with("gemma4:26b"))
        assert got.ok is ok, cache_free


def test_words_to_include_and_avoid_that_clash_block(ready, tmp_path):
    import steno_dictation.vocab.check as check

    seen = []
    ready.setattr(check, "conflicts", lambda inc, exc: seen.append(
        ([r.term for r in inc], [r.term for r in exc])) or [("testify", "testimony")])  # fmt: skip
    job = parse_job(JOB + "include: [testify]\nexclude: [testimony]\n")
    got = pf.check(job, tmp_path, hardware=RTX, ollama=ollama_with("gemma4:26b"))
    assert got.problems == ["These share a word family, so no script can do both: “testify” "
                            "(must include) and “testimony” (must avoid). Remove one of each "
                            "pair. (Step 1, Pick a topic.)"]  # fmt: skip
    assert seen == [(["testify"], ["testimony"])]
    seen.clear()
    pf.check(parse_job(JOB + "include: [testify]\n"), tmp_path, hardware=RTX,
             ollama=ollama_with("gemma4:26b"))  # fmt: skip
    assert seen == []  # one list empty: no clash possible, and no dictionary load


def test_free_space_is_in_gigabytes_and_found_through_folders_not_made_yet(tmp_path, monkeypatch):
    import shutil
    from types import SimpleNamespace

    from steno_dictation.service import preflight as pf

    asked = []

    def usage(path):
        asked.append(path)
        return SimpleNamespace(free=2_500_000_000)

    monkeypatch.setattr(shutil, "disk_usage", usage)
    assert pf._free_gb(tmp_path / "not" / "yet") == 2.5
    assert asked == [tmp_path]


def test_a_drive_that_isnt_there_gives_no_answer_and_doesnt_hang(monkeypatch):
    import shutil
    from pathlib import Path

    from steno_dictation.service import preflight as pf

    def unplugged(path):
        raise OSError("no such drive")

    monkeypatch.setattr(Path, "exists", lambda self: False)
    monkeypatch.setattr(shutil, "disk_usage", unplugged)
    assert pf._free_gb(Path("Q:/jobs/fire")) is None


def test_a_recording_unlocked_far_from_its_scripts_speed_is_a_warning(ready, tmp_path):
    """Its length changes (2026-12-16); a locked one, or one close to the script's speed, is
    fine. The scripts are written already, so the writer isn't needed."""
    for name in ("qa", "lit"):
        (tmp_path / "scripts" / name).mkdir(parents=True)
        (tmp_path / "scripts" / name / "script.txt").write_text("Q. Hi?\nA. Hi.\n")
    job = parse_job("name: p\nidea: x\ndrafts: [{name: qa, minutes: 5, wpm: 200}, "
                    "{name: lit, category: literary, wpm: 180}]\nvariants:\n"
                    "  - {draft: qa, wpm_locked: true}\n"
                    "  - {draft: qa, wpm: 210, wpm_locked: false}\n"
                    "  - {draft: qa, wpm: 250, wpm_locked: false, name: fast}\n")  # fmt: skip
    got = pf.check(job, tmp_path, hardware=RTX, ollama=ollama_with("gemma4:26b"))
    assert got.ok and got.warnings == [
        "‘fast’ isn't read at its script's speed. The script was written for 200 WPM (5 "
        "minutes, about 1,000 words). At 250 WPM the recording runs about 4 minutes instead "
        "of 5 minutes, and the results may not be what you expect. To read it at the "
        "script's speed, lock it in step 4, Pick voices & speed."
    ]


def test_no_card_is_only_mentioned_for_what_will_happen(ready, tmp_path):
    """2026-12-23: a job with nothing to record was warned about slow recordings, and one that
    also writes its script never heard that the writer is slow too."""
    up = ollama_with("gemma4:26b")
    nothing_to_record = parse_job("name: p\nidea: x\ndrafts: [{name: qa}]\n")
    got = pf.check(nothing_to_record, tmp_path, hardware=CPU_ONLY, ollama=up).warnings
    assert len(got) == 1 and "script writer runs on the processor" in got[0]
    both = pf.check(parse_job(JOB), tmp_path, hardware=CPU_ONLY, ollama=up).warnings
    assert len(both) == 2 and "recordings are made on the processor" in both[0]
    assert "script writer runs on the processor" in both[1]


def test_little_memory_and_no_card_is_a_warning(ready, tmp_path):
    up = ollama_with("gemma4:26b")
    small = Hardware("Windows", "cpu", 4, 8, 7.8, ())
    got = " ".join(pf.check(parse_job(JOB), tmp_path, hardware=small, ollama=up).warnings)
    assert "8 GB of memory, which may be too little" in got
    with_card = Hardware("Windows", "cpu", 4, 8, 7.8, RTX.gpus)
    assert pf.check(parse_job(JOB), tmp_path, hardware=with_card, ollama=up).warnings == []


def test_a_recordings_own_script_thats_written_again_needs_the_writer(ready, tmp_path):
    job = parse_job(JOB)
    script = tmp_path / "recordings" / job.variants[0].label() / "script.txt"
    script.parent.mkdir(parents=True)
    script.write_text("Q. Hi?\nA. Hi.\n", encoding="utf-8")
    down = OllamaStatus(False, "http://127.0.0.1:11434")
    assert pf.check(job, tmp_path, hardware=RTX, ollama=down).ok
    got = pf.check(job, tmp_path, hardware=RTX, ollama=down, will_write=True)
    assert any("isn't running" in p for p in got.problems)


def test_a_copied_script_doesnt_count_as_the_recordings_own(ready, tmp_path):
    """The run writes a new one, so the writer must be there (``jobs.is_copy``)."""
    from steno_dictation import layout
    from steno_dictation.jobs import _script_hash, read_script

    job = parse_job(JOB)
    take = layout.Take(layout.recording_dir(tmp_path, job.variants[0].label()))
    take.details.mkdir(parents=True)
    take.script.write_text("Q. Yes?\nA. No.\n", encoding="utf-8")
    down = OllamaStatus(False, "http://127.0.0.1:11434")
    assert not pf.check(job, tmp_path, hardware=RTX, ollama=down).problems
    mark = json.dumps({"text": _script_hash(read_script(take.script))})
    take.copied.write_text(mark, encoding="utf-8")
    assert "isn't running" in " ".join(pf.check(job, tmp_path, hardware=RTX, ollama=down).problems)
