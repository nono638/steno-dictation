"""Engine and script-writer recommendations from the hardware probe (faked: no GPU or Ollama
needed)."""

import re
from pathlib import Path

import pytest

import steno_dictation.service.recommend as rec
from steno_dictation.llm.ollama import OllamaModel
from steno_dictation.service.recommend import OllamaStatus
from steno_dictation.service.system import GpuInfo, Hardware

GPU = "NVIDIA GeForce RTX 5090"


def hw(vram: float = 0.0) -> Hardware:
    gpus = (GpuInfo(0, GPU, vram, "590.12"),) if vram else ()
    return Hardware("Windows 11", "Test CPU", 8, 16, 64.0, gpus,
                    None if vram else "no NVIDIA GPU found")  # fmt: skip


def installed(monkeypatch, *ids):
    monkeypatch.setattr(rec, "engine_installed", lambda spec: spec.id in ids)


ALL = ("qwen3tts", "chatterbox", "chatterbox-turbo", "omnivoice", "kokoro")


def by_id(choices):
    return {c.spec.id: c for c in choices}


def test_a_big_gpu_gets_qwen3tts_first(monkeypatch):
    installed(monkeypatch, *ALL)
    choices = rec.engine_choices(hw(32))
    assert choices[0].spec.id == "qwen3tts" and choices[0].recommended
    assert choices[0].note == f"recommended for your {GPU} (32 GB)"
    assert sum(c.recommended for c in choices) == 1
    assert all(c.usable for c in choices)
    assert by_id(choices)["kokoro"].note == ""  # fits easily: nothing to warn about


def test_commercial_mode_turns_off_personal_only_engines(monkeypatch):
    installed(monkeypatch, *ALL)
    omni = by_id(rec.engine_choices(hw(32), commercial=True))["omnivoice"]
    assert not omni.usable and not omni.recommended
    assert omni.note == "personal use only; turned off for commercial use"
    choices = by_id(rec.engine_choices(hw(32), commercial=True))
    assert choices["qwen3tts"].recommended  # the open-licensed engines stay on
    assert choices["chatterbox"].usable and choices["kokoro"].usable


def test_without_a_gpu_kokoro_is_recommended_when_present(monkeypatch):
    installed(monkeypatch, *ALL)
    choices = rec.engine_choices(hw(0))
    assert choices[0].spec.id == "kokoro" and choices[0].recommended
    assert choices[0].note == "recommended without a suitable NVIDIA graphics card"
    qwen = by_id(choices)["qwen3tts"]
    assert not qwen.recommended and qwen.note == qwen.spec.cpu  # the CPU warning


def test_without_a_gpu_or_kokoro_qwen3tts_is_still_the_one(monkeypatch):
    installed(monkeypatch, "qwen3tts")  # a release: no Kokoro (GPL espeak-ng)
    choices = by_id(rec.engine_choices(hw(0)))
    assert choices["qwen3tts"].recommended
    assert choices["qwen3tts"].note.startswith("the one to use. Very slow without an NVIDIA")
    assert choices["kokoro"].note == "not included in this version"
    assert choices["chatterbox"].note == "not included in this version"


def test_a_small_gpu_says_what_does_not_fit(monkeypatch):
    installed(monkeypatch, *ALL)
    choices = by_id(rec.engine_choices(hw(6)))
    assert choices["kokoro"].recommended  # 6 GB is below Qwen3-TTS's comfortable size
    assert choices["qwen3tts"].note == "needs about 8 GB of graphics memory; this card has 6 GB"
    assert choices["omnivoice"].note == ""  # 6 GB is enough for it


def test_a_missing_default_engine_points_to_set_up(monkeypatch):
    installed(monkeypatch, "kokoro")
    qwen = by_id(rec.engine_choices(hw(32)))["qwen3tts"]
    assert not qwen.installed and not qwen.recommended
    assert qwen.note == "not installed: open Set up to install it"


def test_engine_installed_looks_for_kokoro_or_the_engine_env(monkeypatch, tmp_path):
    import importlib.util

    import steno_dictation.tts.worker as worker

    kokoro = next(s for s in rec.ENGINE_SPECS if s.id == "kokoro")
    qwen = next(s for s in rec.ENGINE_SPECS if s.id == "qwen3tts")
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    assert rec.engine_installed(kokoro) is False
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object())
    assert rec.engine_installed(kokoro) is True
    monkeypatch.setattr(worker, "engine_python", lambda env: tmp_path / env / "python.exe")
    assert rec.engine_installed(qwen) is False
    (tmp_path / "qwen3tts").mkdir()
    (tmp_path / "qwen3tts" / "python.exe").write_bytes(b"")
    assert rec.engine_installed(qwen) is True


@pytest.mark.parametrize("vram, model", [
    (32, "gemma4:26b"), (23.99, "gemma4:26b"), (20, "gemma4:26b-a4b-it-qat"),
    (15.99, "gemma4:26b-a4b-it-qat"), (12, "gemma4:e4b-it-qat"), (7.99, "gemma4:e4b-it-qat"),
    (6, "gemma4:e2b-it-qat"), (0, "gemma4:e2b-it-qat"),
])  # fmt: skip
def test_the_suggested_gemma_tier_fits_the_gpu(vram, model):
    # the table tested on RunPod 2026-11-21 (docs/installer-plan.md); vram as NVML counts it
    name, size, _ = rec.suggested_ollama_model(hw(vram))
    assert name == model and name != "gemma4:31b"  # the dense model is never auto-suggested


@pytest.mark.parametrize("page", ["docs/install.md", "src/steno_dictation/gui/help/ollama.md"])
def test_the_writer_tables_people_read_match_what_the_app_picks(page):
    """People type a name from these into ``ollama pull``: a table left behind sent owners of
    16 GB cards to a much weaker writer (2026-12-23)."""
    text = (Path(__file__).resolve().parents[1] / page).read_text(encoding="utf-8")
    sizes = {name: gb for name, gb, _ in rec.GEMMA_TIERS}
    rows = re.findall(r"^\| ([^|]+) \| (gemma4:[^ |]+) \| about (\d+) GB", text, re.M)
    assert {name for _, name, _ in rows} >= set(sizes) - {"gemma4:31b"}
    for memory, name, gb in rows:
        assert int(gb) == round(sizes[name]), name
        for vram in re.findall(r"\d+(?= GB| to)", memory):
            if name == "gemma4:31b":  # never suggested, but it must fit
                assert rec.writer_fits(name, sizes[name], int(vram) - 0.01)
            else:
                assert rec.suggested_ollama_model(hw(int(vram) - 0.01))[0] == name, memory
    assert "7 to 18 GB" not in text and "4 to 18 GB" in text


def model(name, gb, params="26B", quant="Q4_K_M"):
    return OllamaModel(name, int(gb * 1e9), params, quant, "gemma")


def status(*models, running=True):
    return OllamaStatus(running, "http://127.0.0.1:11434", "0.12" if running else None, models)


NO_KEYS = {"anthropic": False, "openai": False}


def test_the_best_installed_gemma_that_fits_is_recommended():
    st = status(model("gemma4:e4b", 9.6), model("gemma4:26b", 18), model("llama3:70b", 40),
                model("gpt-oss:120b-cloud", 0))  # fmt: skip
    choices = rec.llm_choices(hw(32), st, NO_KEYS)
    assert choices[0].model == "gemma4:26b" and choices[0].recommended
    assert sum(c.recommended for c in choices) == 1
    notes = {c.model: c for c in choices}
    assert notes["gemma4:e4b"].note == "9.6 GB, fits your graphics card"
    assert "bigger than your 32 GB graphics card" in notes["llama3:70b"].note
    cloud = notes["gpt-oss:120b-cloud"]
    assert "leaves this computer" in cloud.note and not cloud.local
    assert [c.provider for c in choices[-2:]] == ["anthropic", "openai"]
    assert all(not c.installed and "needs an API key" in c.note for c in choices[-2:])
    assert sum(c.model == "gemma4:26b" for c in choices) == 1  # no duplicate suggestion


def test_a_configured_cloud_key_wins_when_nothing_local_fits():
    st = status(model("llama3:70b", 40))
    choices = rec.llm_choices(hw(12), st, {"anthropic": True, "openai": False})
    assert choices[0].provider == "anthropic" and choices[0].recommended
    assert not choices[0].local and "sent to that company" in choices[0].note
    assert sum(c.recommended for c in choices) == 1


def test_without_ollama_the_suggestion_explains_what_is_needed():
    choices = rec.llm_choices(hw(12), status(running=False), NO_KEYS)
    top = choices[0]
    assert (top.provider, top.model, top.installed, top.recommended) == (
        "ollama", "gemma4:e4b-it-qat", False, True)  # fmt: skip
    assert top.note == "needs Ollama: get it in Set up"


def test_a_missing_suggestion_says_how_to_pull_it():
    st = status(model("llama3:8b", 5))  # fits, but only Gemma tiers are recommended
    choices = {c.model: c for c in rec.llm_choices(hw(12), st, NO_KEYS)}
    note = choices["gemma4:e4b-it-qat"].note
    assert "not downloaded yet (about 6.1 GB): get it in Set up" in note
    assert choices["gemma4:e4b-it-qat"].recommended and not choices["llama3:8b"].recommended


def test_an_installed_smaller_gemma_wins_over_the_bigger_one_to_pull():
    choices = rec.llm_choices(hw(32), status(model("gemma4:e4b", 9.6)), NO_KEYS)
    by = {c.model: c for c in choices}
    assert by["gemma4:e4b"].recommended and by["gemma4:e4b"].installed
    big = by["gemma4:26b"]  # this GPU's suggestion, offered to pull, not recommended
    assert not big.installed and not big.recommended and "not downloaded yet" in big.note
    assert sum(c.recommended for c in choices) == 1


def test_without_a_gpu_installed_models_run_on_the_cpu():
    choices = rec.llm_choices(hw(0), status(model("gemma4:e2b", 7.2, "5B")), NO_KEYS)
    e2b = next(c for c in choices if c.model == "gemma4:e2b")
    assert e2b.note == "7.2 GB; no NVIDIA graphics card, so it writes slowly"
    assert e2b.recommended  # the installed suggestion, though nothing fits a GPU


def _fake_ollama(monkeypatch, failure=None):
    """Ollama answering (or raising ``failure``); returns the read timeouts it was made with."""
    import steno_dictation.llm.ollama as ollama

    timeouts = []

    class FakeOllama:
        def __init__(self, host=None, read_timeout_s=None):
            self.host = host or "http://127.0.0.1:11434"
            timeouts.append(read_timeout_s)

        def version(self):
            if failure is not None:
                raise failure
            return "0.12.3"

        def list_models(self):
            return [model("gemma4:26b", 18)]

        def loaded(self):
            return [{"name": "gemma4:26b"}]

        def pull(self, *a, **k):  # pragma: no cover - must never be called
            raise AssertionError("ollama_status pulled a model")

    monkeypatch.setattr(ollama, "OllamaProvider", FakeOllama)
    return timeouts


def test_ollama_status_lists_models_without_pulling(monkeypatch):
    timeouts = _fake_ollama(monkeypatch)
    up = rec.ollama_status()
    assert up.running and up.version == "0.12.3" and up.loaded == ("gemma4:26b",)
    assert [m.name for m in up.models] == ["gemma4:26b"] and up.error is None
    assert timeouts == [5.0]  # a quick probe, never a long wait


def test_ollama_status_when_it_isnt_running_keeps_the_host_asked(monkeypatch):
    from steno_dictation.llm import LLMUnavailable

    _fake_ollama(monkeypatch, LLMUnavailable("Ollama isn't running"))
    down = rec.ollama_status("http://10.0.0.5:11434")
    assert not down.running and down.host == "http://10.0.0.5:11434"
    assert down.error == "Ollama isn't running"


def test_ollama_status_names_an_unexpected_answer(monkeypatch):
    import steno_dictation.llm.ollama as ollama

    _fake_ollama(monkeypatch, ValueError("bad JSON"))
    odd = rec.ollama_status()
    assert odd.error == "ValueError: bad JSON" and not odd.running
    assert odd.host == ollama.ollama_host()  # the default host, when none was given


def test_keys_configured_says_which_providers_have_a_key(monkeypatch, tmp_path):
    import steno_dictation.credentials as credentials

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("RUNPOD_API_KEY", raising=False)
    keys = tmp_path / "keys.env"
    keys.write_text("OPENAI_API_KEY=sk-test-abcdefghijklmnop\n", encoding="utf-8")
    monkeypatch.setenv("STENO_KEYS_FILE", str(keys))
    assert rec.keys_configured() == {"anthropic": False, "openai": True, "runpod": False}

    def broken(provider):
        raise OSError("keys file unreadable")

    monkeypatch.setattr(credentials, "key_status", broken)
    assert rec.keys_configured() == {"anthropic": False, "openai": False, "runpod": False}


def test_an_8_gb_gpu_is_enough_for_qwen3tts(monkeypatch):
    installed(monkeypatch, *ALL)
    assert by_id(rec.engine_choices(hw(8)))["qwen3tts"].recommended
    assert by_id(rec.engine_choices(hw(7.5)))["kokoro"].recommended


def test_without_a_gpu_only_an_installed_kokoro_is_recommended(monkeypatch):
    installed(monkeypatch, "qwen3tts", "chatterbox")  # Chatterbox, but no Kokoro
    choices = by_id(rec.engine_choices(hw(0)))
    assert choices["qwen3tts"].recommended and not choices["kokoro"].recommended


def test_the_suggested_tier_leaves_some_graphics_memory_free():
    # 18 GB fits a 19.5 GB card only on paper: the 26B's smaller (QAT) build is suggested
    assert rec.suggested_ollama_model(hw(19.5))[0] == "gemma4:26b-a4b-it-qat"


def test_an_unknown_writer_fits_by_its_size():
    assert rec.writer_fits("other:7b", 9.5, 10.0) and not rec.writer_fits("other:7b", 9.6, 10.0)


def test_a_model_slightly_bigger_than_the_gpu_does_not_fit():
    st = status(model("gemma4:e4b", 10.5))
    e4b = next(c for c in rec.llm_choices(hw(10), st, NO_KEYS) if c.model == "gemma4:e4b")
    assert "bigger than your 10 GB graphics card" in e4b.note and not e4b.recommended


def test_installed_models_and_the_suggestion_are_local_and_keys_default_to_missing():
    st = status(model("gemma4:e4b", 9.6))
    choices = {c.model: c for c in rec.llm_choices(hw(32), st, {})}  # no key information
    assert choices["gemma4:e4b"].installed and choices["gemma4:e4b"].local
    assert not choices["gemma4:26b"].installed and choices["gemma4:26b"].local
    assert not any(choices[m].installed for m in rec.CLOUD_DEFAULTS.values())


def card(name="RTX 4060", vram=8.0, driver="617.42", capability=8.9):
    return GpuInfo(0, name, vram, driver, capability)


@pytest.mark.parametrize("capability", [7.5, 8.6, 8.9, 12.0, None])
def test_cards_our_builds_cover_or_cant_be_judged_have_no_problem(capability):
    assert rec.card_problem(card(capability=capability)) is None


@pytest.mark.parametrize("capability", [5.0, 6.1, 7.0])
def test_cards_older_than_the_builds_are_named(capability):
    got = rec.card_problem(card("GTX 1080", capability=capability))
    assert "GTX 1080 is too old" in got and "RTX 20 or GTX 16" in got


def test_a_card_too_small_for_the_voice_model_is_named():
    assert "4 GB" in rec.card_problem(card("RTX 3050 Laptop GPU", vram=4.0))
    assert rec.card_problem(card(vram=rec.SMALLEST_VOICE_CARD_GB)) is None


def test_an_old_card_is_not_recommended_whatever_its_memory(monkeypatch):
    installed(monkeypatch, "qwen3tts", "kokoro")
    old = Hardware("Windows 11", "cpu", 8, 16, 64.0, (card("GTX 1080 Ti", 11.0, capability=6.1),))
    choices = rec.engine_choices(old)
    assert choices[0].spec.id == "kokoro" and "GTX 1080" not in choices[0].note


@pytest.mark.parametrize(
    "free, says",
    [
        (11.0, "recordings are made as fast as this card allows (8 lines at a time); pictures"),
        (
            9.0,
            "recordings take a little longer to make (6 lines at a time), and still play at "
            "the speed you choose; pictures work",
        ),
        (
            7.7,
            "recordings take somewhat longer to make (4 lines at a time), and still play at "
            "the speed you choose; pictures work",
        ),
        (6.0, "recordings take noticeably longer to make (2 lines at a time)"),
        (5.0, "recordings take a few times longer to make (1 line at a time)"),
        (4.0, "the voices need about 5 GB free"),
        (3.0, "videos use title cards instead of pictures"),
    ],
)
def test_set_up_says_what_this_card_can_do_right_now(free, says):
    ok, text = rec.gpu_advice(card(), free)
    assert ok and says in text
    assert "RTX 4060, driver 617.42." in text
    assert f"Graphics memory: 8 GB ({free:.1f} GB free now). Suggested: 12 GB or more." in text
    assert "NVIDIA Studio driver is recommended" in text


def test_during_a_run_set_up_doesnt_judge_the_busy_card():
    ok, text = rec.gpu_advice(card(), None)
    assert ok and "free now" not in text and "Right now" not in text and "Suggested" in text


def test_a_driver_is_too_old_only_below_the_minimum_with_no_upper_limit():
    assert rec.driver_too_old("549.99") and not rec.driver_too_old("550.00")
    assert not rec.driver_too_old("617.42") and not rec.driver_too_old("999.1")
    assert not rec.driver_too_old("unknown")  # not a reason to worry anyone


def test_set_up_asks_for_a_newer_driver_and_not_to_keep_the_old_one():
    ok, text = rec.gpu_advice(card(driver="531.61"), 8.0)
    assert not ok and "update to version 550" in text and "Keep the driver" not in text


def test_advice_for_cards_outside_what_the_app_was_built_for():
    ok, text = rec.gpu_advice(card("GTX 1080", capability=6.1), 8.0)
    assert not ok and "too old" in text and "Right now" not in text
    ok, text = rec.gpu_advice(card("RTX 6090", 32.0, capability=13.0), 30.0)
    assert ok and "newer than this version" in text  # it may work: say so, don't refuse


def test_a_big_installed_model_is_not_recommended_over_the_suggestion():
    st = status(model("gemma4:31b", 20))  # too big for this card
    choices = rec.llm_choices(hw(8), st, NO_KEYS)
    assert choices[0].model == "gemma4:e4b-it-qat" and choices[0].recommended
    assert not next(c for c in choices if c.model == "gemma4:31b").recommended


@pytest.mark.parametrize("capability", [None, 8.9, 12.0, 12.9])
def test_a_card_the_builds_cover_is_not_called_newer(capability):
    assert "newer than this version" not in rec.gpu_advice(card(capability=capability), 8.0)[1]


def test_a_five_gb_card_can_make_voices():
    assert rec.card_problem(card("RTX 2060 Max-Q", vram=5.0)) is None


def test_the_free_memory_advice_changes_exactly_at_the_measured_limits():
    from steno_dictation.imagegen import MIN_FREE_GB
    from steno_dictation.tts.clone import QWEN_MIN_FREE_GB

    assert "voices need" not in rec.gpu_advice(card(), QWEN_MIN_FREE_GB)[1]
    assert "voices need" in rec.gpu_advice(card(), QWEN_MIN_FREE_GB - 0.1)[1]
    assert "title cards" not in rec.gpu_advice(card(), MIN_FREE_GB)[1]
    assert "title cards" in rec.gpu_advice(card(), MIN_FREE_GB - 0.1)[1]
