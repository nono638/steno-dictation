"""Ollama failures reach the user as plain messages, and brief ones are retried (2026-11-01)."""

import json
from types import SimpleNamespace

import httpx
import pytest

import steno_dictation.llm.ollama as ol
from steno_dictation.llm.base import LLMError, LLMUnavailable, TruncatedOutput


def provider(handler) -> ol.OllamaProvider:
    p = ol.OllamaProvider(model="gemma4:26b")
    p._client = httpx.Client(base_url=p.host, transport=httpx.MockTransport(handler))
    p._model = "gemma4:26b"
    p._show = {"_name": "gemma4:26b", "capabilities": ["completion"], "model_info": {}}
    return p


def reply(text: str) -> httpx.Response:
    lines = [{"message": {"content": text}}, {"done": True, "done_reason": "stop"}]
    return httpx.Response(200, text="\n".join(json.dumps(x) for x in lines))


def _refuse(request):
    raise httpx.ConnectError("refused", request=request)


@pytest.mark.parametrize(
    "ask", [lambda p: p.list_models(), lambda p: p.chat([{"role": "user", "content": "hi"}])]
)
def test_ollama_not_running_says_how_to_start_it(ask):
    with pytest.raises(LLMUnavailable, match="isn't running"):
        ask(provider(_refuse))


def test_brief_failures_are_retried(monkeypatch):
    monkeypatch.setattr(ol, "RETRY_PAUSE_S", 0.0)
    answers = iter([
        httpx.Response(500, text="model runner crashed"),
        httpx.Response(200, text=json.dumps({"error": "llama runner process has terminated"})),
        reply("hello"),
    ])  # fmt: skip
    p = provider(lambda request: next(answers))
    assert p.chat([{"role": "user", "content": "hi"}]).text == "hello"


def test_retries_give_up_with_a_plain_message(monkeypatch):
    monkeypatch.setattr(ol, "RETRY_PAUSE_S", 0.0)
    p = provider(lambda request: httpx.Response(503, text="busy"))
    with pytest.raises(LLMError, match="3 times in a row"):
        p.chat([{"role": "user", "content": "hi"}])


def test_a_dropped_connection_mid_reply_is_retried(monkeypatch):
    monkeypatch.setattr(ol, "RETRY_PAUSE_S", 0.0)
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.RemoteProtocolError("peer closed connection", request=request)
        return reply("ok")

    assert provider(handler).chat([{"role": "user", "content": "hi"}]).text == "ok"


def test_a_missing_model_points_to_set_up():
    p = provider(lambda request: httpx.Response(404, text="not found"))
    p._show = None
    with pytest.raises(LLMUnavailable, match="Set up"):
        p.show("gemma4:31b")


def server(models=(), shows=None, ps=(), chat=None, seen=None):
    """A fake Ollama: /api/tags lists ``models`` (name, size), /api/show answers from
    ``shows``, /api/ps lists ``ps``, /api/chat calls ``chat``; ``seen`` records every path."""
    shows = shows or {}

    def handler(request):
        path = request.url.path
        if seen is not None:
            seen.append(path)
        if path == "/api/tags":
            return httpx.Response(200, json={"models": [
                {"name": n, "size": s, "details": {"parameter_size": "26B",
                 "quantization_level": "Q4_K_M", "family": "gemma4"}} for n, s in models
            ]})  # fmt: skip
        if path == "/api/show":
            name = json.loads(request.content)["model"]
            if name not in shows:
                return httpx.Response(404, text="model not found")
            return httpx.Response(200, json=shows[name])
        if path == "/api/ps":
            return httpx.Response(200, json={"models": list(ps)})
        if path == "/api/chat" and chat is not None:
            return chat(request)
        return httpx.Response(404, text="no such endpoint")

    return handler


def fresh(handler, **kw) -> ol.OllamaProvider:
    p = ol.OllamaProvider(**kw)
    p._client = httpx.Client(base_url=p.host, transport=httpx.MockTransport(handler))
    return p


TEXT = {"capabilities": ["completion"]}
HI = [{"role": "user", "content": "hi"}]


@pytest.mark.parametrize(
    ("setting", "host"),
    [(None, ol.DEFAULT_HOST), ("gpu-box:11500", "http://gpu-box:11500"),
     ("0.0.0.0:11434", "http://127.0.0.1:11434"),  # "every address" means this computer
     ("https://ollama.lan", "https://ollama.lan"),
     ("0.0.0.0", "http://127.0.0.1:11434"), ("localhost", "http://localhost:11434"),
     (":11500", "http://127.0.0.1:11500"), ("192.168.1.5", "http://192.168.1.5:11434"),
     ("::1", "http://[::1]:11434"), ("[::]:11434", "http://127.0.0.1:11434"),
     ("http://0.0.0.0", "http://127.0.0.1")],
)  # fmt: skip
def test_ollama_host_honors_the_environment(monkeypatch, setting, host):
    if setting is None:
        monkeypatch.delenv("OLLAMA_HOST", raising=False)
    else:
        monkeypatch.setenv("OLLAMA_HOST", setting)
    assert ol.ollama_host() == host


def test_cloud_models_are_recognized_by_name_or_missing_size():
    assert ol.OllamaModel("gpt-oss:120b-cloud", 5, "?", "?", "?").cloud
    assert ol.OllamaModel("deepseek:cloud", 5, "?", "?", "?").cloud
    assert ol.OllamaModel("remote", 0, "?", "?", "?").cloud
    assert not ol.OllamaModel("gemma4:26b", 18_000_000_000, "26B", "Q4", "gemma4").cloud


def test_discovery_reads_version_models_and_loaded():
    fake = server(models=[("gemma4:26b", 18_000_000_000), ("tiny", 0)], ps=[{"name": "gemma4:26b"}])

    def handler(request):
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.13.1"})
        return fake(request)

    p = fresh(handler)
    assert p.version() == "0.13.1"
    models = p.list_models()
    assert [m.name for m in models] == ["gemma4:26b", "tiny"]
    assert models[0].parameters == "26B" and models[0].quantization == "Q4_K_M"
    assert models[1].cloud and not models[0].cloud
    assert p.loaded() == [{"name": "gemma4:26b"}]


def _read_error(request):
    raise httpx.ReadError("connection reset", request=request)


@pytest.mark.parametrize(
    ("handler", "ask", "said"),
    [(_read_error, lambda p: p.version(), "didn't answer properly"),
     (lambda r: httpx.Response(500, text="boom"), lambda p: p.list_models(), "error 500"),
     (lambda r: httpx.Response(200, text="<html>"), lambda p: p.loaded(), "isn't JSON"),
     (lambda r: httpx.Response(500, text="boom"), lambda p: p.show("gemma4:26b"),
      "couldn't describe")],
)  # fmt: skip
def test_bad_answers_during_discovery_become_plain_errors(handler, ask, said):
    with pytest.raises(LLMError, match=said) as e:
        ask(fresh(handler))
    assert not isinstance(e.value, LLMUnavailable)  # Ollama is there: it answered badly


def test_a_missing_writer_is_never_pulled_and_says_how_to_get_it():
    seen = []
    p = fresh(server(models=[("gemma4:26b", 18_000_000_000)], seen=seen), model="qwen3:8b")
    with pytest.raises(LLMUnavailable) as e:
        _ = p.model
    assert "qwen3:8b" in str(e.value) and "Set up" in str(e.value) and "gemma4:26b" in str(e.value)
    assert "/api/pull" not in seen


def test_no_writer_at_all_says_to_download_one_in_set_up():
    seen = []
    with pytest.raises(LLMUnavailable, match="Download one in Set up"):
        _ = fresh(server(models=[], seen=seen)).model
    assert seen == ["/api/tags"]


@pytest.mark.parametrize(
    ("models", "picked"),
    [([("gemma4:e4b", 9e9), ("gemma4:31b", 20e9), ("gemma4:26b", 18e9)], "gemma4:26b"),
     ([("gemma4:31b-cloud", 0), ("gemma4:e4b", 9e9)], "gemma4:e4b")],  # never a cloud one
)  # fmt: skip
def test_the_preferred_local_writer_is_picked(models, picked):
    shows = {n: TEXT for n, _ in models}
    assert fresh(server(models=models, shows=shows)).model == picked


def test_a_requested_writer_matches_its_latest_tag():
    p = fresh(server(models=[("mistral:latest", 4e9)], shows={"mistral:latest": TEXT}),
              model="mistral")  # fmt: skip
    assert p.model == "mistral:latest" and p.local


REMOTE = server(
    models=[("gpt-oss:120b", 0)],
    shows={
        "gpt-oss:120b": {"capabilities": ["completion"], "remote_host": "https://ollama.com:443"}
    },
)


def test_cloud_writers_are_refused_unless_allowed():
    with pytest.raises(LLMUnavailable, match="leave this computer"):
        _ = fresh(REMOTE, model="gpt-oss:120b").model


def test_an_allowed_cloud_writer_is_used_and_is_not_local():
    p = fresh(REMOTE, model="gpt-oss:120b", allow_cloud=True)
    assert p.model == "gpt-oss:120b" and not p.local


def test_a_writer_named_as_a_cloud_model_is_refused():
    named = server(models=[("kimi:cloud", 5)], shows={"kimi:cloud": TEXT})
    with pytest.raises(LLMUnavailable, match="cloud model"):
        _ = fresh(named, model="kimi:cloud").model


def test_a_model_that_cant_write_text_is_refused():
    handler = server(models=[("nomic-embed", 3e8)],
                     shows={"nomic-embed": {"capabilities": ["embedding"]}})  # fmt: skip
    with pytest.raises(LLMUnavailable, match="can't generate text"):
        _ = fresh(handler, model="nomic-embed").model


def chat_capture(sent, text="ok", **final):
    def chat(request):
        sent.append(json.loads(request.content))
        lines = [{"message": {"content": text}}, {"done": True, "done_reason": "stop", **final}]
        return httpx.Response(200, text="\n".join(json.dumps(x) for x in lines))

    return chat


def test_num_ctx_is_always_set_and_sized_to_the_request():
    sent = []
    show = {"capabilities": ["completion"], "model_info": {"gemma4.context_length": 32768}}
    p = fresh(server(models=[("gemma4:26b", 18e9)], shows={"gemma4:26b": show},
                     chat=chat_capture(sent)))  # fmt: skip
    p.chat(HI, max_tokens=100)
    assert sent[-1]["options"]["num_ctx"] == ol.MIN_CTX
    p.chat([{"role": "user", "content": "x" * 70_000}], max_tokens=4096)
    ctx = sent[-1]["options"]["num_ctx"]
    assert ctx > 20_000 + 4096 and ctx % ol.CTX_STEP == 0
    p.chat([{"role": "user", "content": "x" * 400_000}], max_tokens=4096)
    assert sent[-1]["options"]["num_ctx"] == 32768  # never past the model's maximum
    p.num_ctx = 16384
    p.chat([{"role": "user", "content": "x" * 400_000}], max_tokens=4096)
    assert sent[-1]["options"]["num_ctx"] == 16384


def test_chat_sends_the_schema_seed_and_keep_alive_and_streams_text():
    sent, pieces = [], []
    chat = chat_capture(sent, text='{"a": 1}', prompt_eval_count=12, eval_count=5)
    p = fresh(server(models=[("gemma4:26b", 18e9)], shows={"gemma4:26b": TEXT}, chat=chat))
    schema = {"type": "object"}
    got = p.chat(HI, schema=schema, seed=7, on_text=pieces.append)
    body = sent[0]
    assert body["format"] == schema and body["options"]["seed"] == 7
    assert body["keep_alive"] == "1m" and body["stream"] is True
    assert "think" not in body  # not a thinking model
    assert pieces == ['{"a": 1}'] and got.text == '{"a": 1}'
    assert (got.prompt_tokens, got.output_tokens, got.done_reason) == (12, 5, "stop")


def test_thinking_is_set_explicitly_and_gets_its_own_budget():
    sent = []
    show = {"capabilities": ["completion", "thinking"]}
    handler = server(models=[("gemma4:26b", 18e9)], shows={"gemma4:26b": show},
                     chat=chat_capture(sent))  # fmt: skip
    fresh(handler).chat(HI, max_tokens=1000)
    assert sent[-1]["think"] is False and sent[-1]["options"]["num_predict"] == 1000
    fresh(handler, think=True).chat(HI, max_tokens=1000)
    assert sent[-1]["think"] is True
    assert sent[-1]["options"]["num_predict"] == 1000 + ol.THINK_TOKENS


@pytest.mark.parametrize(
    ("thinking", "content", "said"),
    [("", "half a", "output limit"),
     ("let me think...", "", "thinking before it started"),
     ("let me think...", "half an ans", "output limit"),  # an answer had begun
     ("", "", "output limit")],
)  # fmt: skip
def test_truncated_output_is_never_used_and_blames_thinking_only_when_no_answer_came(
    thinking, content, said
):
    lines = [{"message": {"thinking": thinking, "content": content}},
             {"done": True, "done_reason": "length"}]  # fmt: skip
    cut = provider(lambda request: httpx.Response(200, text="\n".join(map(json.dumps, lines))))
    with pytest.raises(TruncatedOutput, match=said):
        cut.chat(HI)


@pytest.mark.parametrize(
    ("answer", "said"),
    [(httpx.Response(400, text="invalid format"), "error 400"),
     (httpx.Response(404, text="model 'gemma4:26b' not found"), "error 404"),
     (httpx.Response(200, text=json.dumps({"error": "model requires more memory"})),
      "requires more memory")],
)  # fmt: skip
def test_request_errors_are_not_retried(monkeypatch, answer, said):
    monkeypatch.setattr(ol, "RETRY_PAUSE_S", 0.0)
    calls = []

    def handler(request):
        calls.append(1)
        return answer

    with pytest.raises(LLMError, match=said):
        provider(handler).chat(HI)
    assert len(calls) == 1  # not a brief failure: asking again would only repeat it


def test_garbled_or_unfinished_replies_are_retried(monkeypatch):
    monkeypatch.setattr(ol, "RETRY_PAUSE_S", 0.0)
    answers = iter([
        httpx.Response(200, text="{not json"),
        httpx.Response(200, text=json.dumps({"message": {"content": "cut off"}})),
        httpx.Response(200, text="\n\n" + reply("done").text),
    ])  # fmt: skip
    assert provider(lambda request: next(answers)).chat(HI).text == "done"


def test_a_silent_ollama_times_out_with_a_plain_message():
    def silent(request):
        raise httpx.ReadTimeout("timed out", request=request)

    with pytest.raises(LLMError, match="sent nothing for") as e:
        provider(silent).chat(HI)
    assert "ollama ps" in str(e.value)


def test_gpu_split_reports_the_share_in_graphics_memory():
    p = provider(server(ps=[{"name": "other", "size": 10, "size_vram": 10},
                            {"name": "gemma4:26b", "size": 20, "size_vram": 15}]))  # fmt: skip
    assert p.gpu_split() == 0.75
    assert provider(server(ps=[])).gpu_split() is None


def test_unload_sets_keep_alive_zero_and_waits_until_the_model_is_gone(monkeypatch):
    monkeypatch.setattr(ol.time, "sleep", lambda s: None)
    posted, polls = [], iter([[{"name": "gemma4:26b"}], [{"name": "gemma4:26b"}], []])

    def handler(request):
        if request.url.path == "/api/generate":
            posted.append(json.loads(request.content))
            return httpx.Response(200, json={"done": True})
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": next(polls)})
        return httpx.Response(404)

    p = provider(handler)
    p.unload()
    assert posted == []  # never used: nothing to unload
    p._used = True
    p.unload()
    assert posted == [{"model": "gemma4:26b", "keep_alive": 0}]
    assert next(polls, "drained") == "drained"  # it polled until /api/ps was empty
    assert p._used is False


def _ps_breaks(request):
    if request.url.path == "/api/generate":
        return httpx.Response(200, json={})
    return httpx.Response(500, text="boom")


@pytest.mark.parametrize("handler", [_refuse, _ps_breaks])
def test_unload_gives_up_quietly_when_ollama_is_gone_or_cant_say(monkeypatch, handler):
    monkeypatch.setattr(ol.time, "sleep", lambda s: None)
    p = provider(handler)
    p._used = True
    p.unload()
    assert p._used is False


def test_unload_stops_waiting_after_a_while(monkeypatch, caplog):
    import logging

    monkeypatch.setattr(ol.time, "sleep", lambda s: None)
    monkeypatch.setattr(ol, "UNLOAD_WAIT_S", 0.05)
    polls = []

    def stuck(request):
        if request.url.path == "/api/ps":
            polls.append(1)
            return httpx.Response(200, json={"models": [{"name": "gemma4:26b"}]})
        return httpx.Response(200, json={})

    p = provider(stuck)
    p._used = True
    with caplog.at_level(logging.WARNING, logger="steno.llm"):
        p.unload()  # returns even though Ollama still lists the model
    assert polls and p._used is False
    assert "still has gemma4:26b loaded" in caplog.text  # why the next engine might run short


def test_a_chat_marks_the_model_for_unloading(monkeypatch):
    monkeypatch.setattr(ol.time, "sleep", lambda s: None)
    posted = []

    def handler(request):
        if request.url.path == "/api/generate":
            posted.append(json.loads(request.content))
            return httpx.Response(200, json={"done": True})
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        return reply("ok")

    p = provider(handler)
    p.chat(HI)
    p.unload()
    assert posted == [{"model": "gemma4:26b", "keep_alive": 0}]


def test_unload_waits_only_for_its_own_model(monkeypatch):
    monkeypatch.setattr(ol.time, "sleep", lambda s: None)
    polls = []

    def handler(request):
        if request.url.path == "/api/ps":
            polls.append(1)
            return httpx.Response(200, json={"models": [{"name": "aaa:7b"}, {"name": "zzz:7b"}]})
        return httpx.Response(200, json={})

    p = provider(handler)
    p._used = True
    p.unload()
    assert len(polls) == 1  # another app's models may stay loaded


@pytest.mark.parametrize(
    ("ask", "said"),
    [(lambda p: p.list_models(), "error 400"),
     (lambda p: p.show("gemma4:26b"), r"couldn't describe 'gemma4:26b' \(error 400\)")],
)  # fmt: skip
def test_error_400_answers_during_discovery_are_errors(ask, said):
    with pytest.raises(LLMError, match=said):
        ask(fresh(lambda r: httpx.Response(400, json={"error": "bad"})))


def test_num_ctx_fits_the_prompt_and_the_answer_without_waste():
    sent = []
    show = {"capabilities": ["completion"], "model_info": {"gemma4.context_length": 262144}}
    p = fresh(server(models=[("gemma4:26b", 18e9)], shows={"gemma4:26b": show},
                     chat=chat_capture(sent)))  # fmt: skip
    p.chat([{"role": "user", "content": "x" * 70_000}], max_tokens=4096)
    prompt = 70_000 / ol.CHARS_PER_TOKEN
    ctx = sent[-1]["options"]["num_ctx"]
    assert prompt + 4096 < ctx <= prompt + 4096 + 512 + 16 + ol.CTX_STEP


def test_chat_reports_how_long_it_took(monkeypatch):
    clock = iter([100.0, 102.5])
    p = provider(lambda request: reply("ok"))
    monkeypatch.setattr(ol, "time", SimpleNamespace(perf_counter=lambda: next(clock)))
    assert p.chat(HI).seconds == 2.5


def test_a_reply_without_a_done_reason_is_used():
    lines = [{"message": {"content": "hello"}}, {"done": True}]
    p = provider(lambda r: httpx.Response(200, text="\n".join(json.dumps(x) for x in lines)))
    res = p.chat(HI)
    assert res.text == "hello" and res.done_reason is None


def test_memory_problem_warns_only_when_much_of_the_writer_spills():
    def split(vram):
        return provider(server(ps=[{"name": "gemma4:26b", "size": 100, "size_vram": vram}]))

    assert split(100).memory_problem() is None
    assert split(97).memory_problem() is None  # measured fine on a 16 GB card (2026-11-21)
    warning = split(60).memory_problem()
    assert "is 40% in the computer's memory" in warning and "gemma4:26b" in warning
    assert "smaller writer" in warning
    assert "processor" in split(0).memory_problem()
    assert provider(server(ps=[])).memory_problem() is None  # not loaded: nothing to say


def test_memory_problem_is_quiet_when_ollama_cant_say():
    p = provider(lambda request: httpx.Response(500, text="boom"))
    assert p.memory_problem() is None


def test_gpu_split_reads_only_this_model_and_treats_no_vram_as_cpu():
    p = provider(server(ps=[{"name": "aaa:7b", "size": 10, "size_vram": 10},
                            {"name": "gemma4:26b", "size": 20, "size_vram": 5}]))  # fmt: skip
    assert p.gpu_split() == 0.25
    assert provider(server(ps=[{"name": "gemma4:26b", "size": 20}])).gpu_split() == 0.0


@pytest.mark.parametrize(
    ("host", "local"),
    [("http://127.0.0.1:11434", True), ("http://localhost:11434", True),
     ("http://[::1]:11434", True), ("http://127.0.0.2:11434", True),
     ("http://gpu-box:11434", False), ("http://192.168.1.20:11434", False),
     ("https://ollama.example", False), ("http://localhost.evil.example:11434", False)],
)  # fmt: skip
def test_only_a_server_on_this_computer_counts_as_local(host, local):
    """2026-11-11: a job's llm.base_url (or OLLAMA_HOST) can name another machine. Text sent
    there leaves this computer, so the run must say so: only loopback hosts are local."""
    p = fresh(server(models=[("gemma4:26b", 18e9)], shows={"gemma4:26b": TEXT}), host=host)
    assert p.local is local


def test_a_remote_ollama_from_the_environment_is_not_local(monkeypatch):
    monkeypatch.setenv("OLLAMA_HOST", "gpu-box:11434")
    p = fresh(server(models=[("gemma4:26b", 18e9)], shows={"gemma4:26b": TEXT}))
    assert p.local is False


@pytest.mark.parametrize(
    ("typed", "host"),
    [("192.168.1.5:11434", "http://192.168.1.5:11434"), (" gpu-box ", "http://gpu-box:11434"),
     ("http://gpu-box:8080/", "http://gpu-box:8080"),
     ("https://me:pw@ollama.example", "https://me:pw@ollama.example")],  # full: as given
)  # fmt: skip
def test_a_server_address_works_without_http(typed, host):
    asked = []
    p = ol.OllamaProvider(host=typed)
    assert p.host == host

    def answer(request):
        asked.append(str(request.url))
        return httpx.Response(200, json={"version": "1"})

    p._client = httpx.Client(base_url=p.host, transport=httpx.MockTransport(answer))
    assert p.version() == "1" and asked == [f"{host}/api/version"]


def test_a_connection_that_fails_any_way_while_writing_is_a_plain_error(monkeypatch):
    """2027-01-01: a write timeout or a proxy's refusal came out as a raw httpx error."""
    monkeypatch.setattr(ol, "RETRY_PAUSE_S", 0.0)
    for kind in (httpx.WriteTimeout, httpx.PoolTimeout, httpx.ProxyError, httpx.CloseError):

        def fails(request, kind=kind):
            raise kind("no luck", request=request)

        with pytest.raises(LLMError, match="(?i)ollama"):
            provider(fails).chat(HI)
