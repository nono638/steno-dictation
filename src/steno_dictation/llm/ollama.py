"""Ollama provider (local; default model Gemma 4 26B-A4B), over Ollama's native REST API.

Practices (docs.ollama.com API/FAQ, 2026):
- Discover, don't assume: /api/version (server up), /api/tags (installed), /api/show
  (capabilities, context length, thinking), /api/ps (loaded, GPU vs CPU split).
- Never pull models automatically (many GB); tell the user the exact `ollama pull` command.
- Always set ``num_ctx``: Ollama's default context is 4096 tokens and longer prompts are
  silently truncated. Size it to the request, not the model's maximum (memory grows with it).
- Structured output: pass the JSON Schema as ``format`` *and* describe it in the prompt;
  validate the reply anyway.
- Stream responses, with a per-chunk read timeout: the first chunk can take a while when an
  18 GB model is loading, and a whole-request timeout would kill long scripts.
- ``keep_alive``: 1 minute keeps the model warm between a batch's calls (seconds apart)
  and frees the shared GPU soon if the app dies mid-run (it was 10 minutes); unload
  (keep_alive 0) before TTS, since models run on the GPU one at a time (CLAUDE.md design rules).
- Set ``think`` explicitly on thinking-capable models (Gemma 4 is one); off by default here.
  Thinking tokens count against ``num_predict`` (measured: the same plan took 392 tokens
  without thinking, 756 with), so with thinking on the budget gets ``THINK_TOKENS`` extra.
- ``done_reason == "length"`` means truncated output: raise, don't use half a script.
- Ollama can proxy *cloud* models; those send text off the machine, so they are refused
  unless the user opts in (privacy default: local).
- Honor ``OLLAMA_HOST``; one request at a time (OLLAMA_NUM_PARALLEL defaults to 1). A server
  on another machine isn't ``local``: the run says the text is sent there.
- A server on this computer is asked directly, never through a proxy (``trust_env``): httpx
  takes Windows' proxy but not its "bypass for local addresses", so on a company network the
  proxy was asked for 127.0.0.1 and Ollama looked like it wasn't running (2026-12-24).
- Transient failures (the model runner crashing, a dropped connection, a 5xx) are retried a
  couple of times with a pause; anything else becomes an ``LLMError``/``LLMUnavailable`` with
  a message written for the user (never a raw httpx exception).
- After ``unload`` wait until /api/ps no longer lists the model: Ollama frees VRAM
  asynchronously, and the TTS model loads next.
"""

import json
import logging
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx

from steno_dictation.llm.base import (
    ChatResult,
    LLMError,
    LLMUnavailable,
    Message,
    TruncatedOutput,
    is_loopback,
)

log = logging.getLogger("steno.llm")

DEFAULT_HOST = "http://127.0.0.1:11434"
PREFERRED_MODELS = ("gemma4:26b", "gemma4:31b")  # spec §12: MoE (fast) first, then dense
MIN_CTX, CTX_STEP = 8192, 4096
RETRIES = 2  # extra attempts for transient failures
RETRY_PAUSE_S = 3.0
UNLOAD_WAIT_S = 20.0
NOT_RUNNING = (
    "Ollama, the program that writes the scripts, isn't running (looked at {host}). Start "
    "Ollama from the Start menu, then try again. Don't have it? It's free at https://ollama.com."
)
THINK_TOKENS = 8192  # extra output budget for the reasoning when ``think`` is on
CHARS_PER_TOKEN = 3.5  # conservative estimate for English prompts
# share of the writer that must be in graphics memory before a run says nothing. Measured
# 2026-11-21 (docs/installer-plan.md): gemma4:26b QAT 97% on a 16 GB card was still fast
SPILL_OK = 0.9


class _Transient(Exception):
    """A failure worth retrying (the model runner crashed, the connection dropped)."""


@dataclass(frozen=True)
class OllamaModel:
    name: str
    size_bytes: int
    parameters: str
    quantization: str
    family: str

    @property
    def cloud(self) -> bool:
        return self.name.endswith((":cloud", "-cloud")) or self.size_bytes == 0


def ollama_host() -> str:
    """The server's address from ``OLLAMA_HOST``, else this computer's."""
    return full_address(os.environ.get("OLLAMA_HOST", "").strip().strip("\"'"))


def full_address(value: str) -> str:
    """A server address as Ollama reads one: without a port it's 11434 (unless it starts with
    http:// or https://), and without a host it's this computer."""
    value = value.strip() or DEFAULT_HOST
    scheme, sep, rest = value.rpartition("://")
    m = re.fullmatch(r"(\[[^\]]*\]|[^:/]*)(?::(\d*))?(/.*)?", rest)
    host, port, path = m.groups() if m else (f"[{rest}]", None, None)  # a bare IPv6 address
    if host in ("", "0.0.0.0", "[::]"):  # a bind address, not a destination
        host = "127.0.0.1"
    port = port or ("" if sep else DEFAULT_HOST.rpartition(":")[2])
    return f"{scheme or 'http'}://{host}{':' if port else ''}{port}{path or ''}"


class OllamaProvider:
    name = "ollama"

    def __init__(
        self,
        model: str | None = None,
        host: str | None = None,
        num_ctx: int | None = None,
        think: bool | str | None = False,
        keep_alive: str | int = "1m",
        allow_cloud: bool = False,
        read_timeout_s: float = 600.0,
    ):
        host = (host or "").strip() or ollama_host()
        # typed without http:// ("192.168.1.5:11434"): complete it; a full address stays as given
        self.host = (host if "://" in host else full_address(host)).rstrip("/")
        self.requested_model = model
        self.num_ctx = num_ctx
        self.think = think
        self.keep_alive = keep_alive
        self.allow_cloud = allow_cloud
        self._client = httpx.Client(
            base_url=self.host,
            timeout=httpx.Timeout(connect=5.0, read=read_timeout_s, write=30.0, pool=5.0),
            trust_env=not is_loopback(self.host),
        )
        self._model: str | None = None
        self._show: dict | None = None
        self._used = False
        self.retries = RETRIES  # 0: a dropped connection or a crashed model isn't tried again

    # --- discovery -------------------------------------------------------------------------
    def _request(self, method: str, path: str, **kw) -> httpx.Response:
        """One request, with transport failures as ``LLMUnavailable`` (Ollama not running)."""
        try:
            return self._client.request(method, path, **kw)
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            raise LLMUnavailable(NOT_RUNNING.format(host=self.host)) from e
        except httpx.TransportError as e:
            raise LLMError(f"Ollama didn't answer properly ({type(e).__name__}). Try again; if "
                           "it keeps happening, restart Ollama.") from e  # fmt: skip

    def _get(self, path: str) -> dict:
        r = self._request("GET", path)
        if r.status_code >= 400:
            raise LLMError(f"Ollama answered {path} with error {r.status_code}: {r.text[:300]}")
        try:
            return r.json()
        except ValueError as e:
            raise LLMError(f"Ollama sent something that isn't JSON for {path}") from e

    def version(self) -> str:
        return self._get("/api/version").get("version", "?")

    def list_models(self) -> list[OllamaModel]:
        out = []
        for m in self._get("/api/tags").get("models", []):
            d = m.get("details") or {}
            out.append(
                OllamaModel(
                    m["name"],
                    int(m.get("size") or 0),
                    d.get("parameter_size", "?"),
                    d.get("quantization_level", "?"),
                    d.get("family", "?"),
                )
            )
        return out

    def loaded(self) -> list[dict]:
        return self._get("/api/ps").get("models", [])

    def show(self, model: str) -> dict:
        r = self._request("POST", "/api/show", json={"model": model})
        if r.status_code == 404:
            raise LLMUnavailable(
                f"The writer '{model}' isn't downloaded yet. Download it in Set up."
            )
        if r.status_code >= 400:
            raise LLMError(f"Ollama couldn't describe '{model}' (error {r.status_code})")
        return r.json()

    @property
    def model(self) -> str:
        if self._model is None:
            self._model = self._resolve_model()
        return self._model

    @property
    def local(self) -> bool:
        """Text stays on this computer: the server is on loopback (not another machine named by
        a job's ``llm.base_url`` or ``OLLAMA_HOST``) and the model isn't an Ollama cloud one."""
        return is_loopback(self.host) and not self._is_cloud(self.model)

    def _is_cloud(self, model: str) -> bool:
        info = self._info(model)
        return bool(info.get("remote_host") or info.get("remote_model")) or model.endswith(
            (":cloud", "-cloud")
        )

    def _info(self, model: str) -> dict:
        if self._show is None or self._show.get("_name") != model:
            self._show = {**self.show(model), "_name": model}
        return self._show

    def _resolve_model(self) -> str:
        installed = {m.name: m for m in self.list_models()}
        if self.requested_model:
            name = self.requested_model
            if name not in installed and f"{name}:latest" not in installed:
                have = ", ".join(sorted(installed)) or "none"
                raise LLMUnavailable(
                    f"The writer '{name}' isn't downloaded yet (downloaded: {have}). Download "
                    f"it in Set up, or pick another writer in step 2, Write script."
                )
            name = name if name in installed else f"{name}:latest"
        else:
            local = [n for n, m in installed.items() if not m.cloud]
            name = next((m for m in PREFERRED_MODELS if m in installed), None) or next(
                (n for n in local if n.startswith("gemma4")), None
            )
            if name is None:
                raise LLMUnavailable(
                    "No script writer is downloaded yet. Download one in Set up (Gemma 4 26B is "
                    "about 18 GB), or pick another in step 2, Write script."
                )
        if self._is_cloud(name) and not self.allow_cloud:
            raise LLMUnavailable(
                f"'{name}' is an Ollama cloud model: your text would leave this computer. "
                "Pick a local model, or allow cloud models explicitly."
            )
        caps = self._info(name).get("capabilities") or ["completion"]
        if "completion" not in caps:
            raise LLMUnavailable(f"'{name}' can't generate text (capabilities: {caps})")
        return name

    def context_length(self) -> int | None:
        info = self._info(self.model).get("model_info") or {}
        return next((int(v) for k, v in info.items() if k.endswith(".context_length")), None)

    def _ctx_for(self, messages: list[Message], max_tokens: int) -> int:
        if self.num_ctx:
            return self.num_ctx
        prompt = sum(len(m["content"]) for m in messages) / CHARS_PER_TOKEN + 16 * len(messages)
        need = int(prompt + max_tokens + 512)
        ctx = max(MIN_CTX, -(-need // CTX_STEP) * CTX_STEP)
        limit = self.context_length()
        return min(ctx, limit) if limit else ctx

    # --- generation ------------------------------------------------------------------------
    def chat(
        self,
        messages: list[Message],
        *,
        schema: dict | None = None,
        temperature: float = 0.8,
        max_tokens: int = 4096,
        seed: int | None = None,
        on_text: Callable[[str], None] | None = None,
    ) -> ChatResult:
        model = self.model
        thinking = "thinking" in (self._info(model).get("capabilities") or [])
        budget = max_tokens + (THINK_TOKENS if thinking and self.think else 0)
        options: dict = {
            "num_ctx": self._ctx_for(messages, budget),
            "num_predict": budget,
            "temperature": temperature,
        }
        if seed is not None:
            options["seed"] = seed
        payload: dict = {
            "model": model,
            "messages": messages,
            "stream": True,
            "keep_alive": self.keep_alive,
            "options": options,
        }
        if schema is not None:
            payload["format"] = schema
        if thinking:
            payload["think"] = self.think
        t0 = time.perf_counter()
        self._used = True
        for attempt in range(self.retries + 1):
            try:
                parts, thought, final = self._stream(payload, model, on_text)
                break
            except _Transient as e:
                if attempt == self.retries:
                    raise LLMError(f"Ollama failed {self.retries + 1} times in a row ({e}). Try "
                                   "again; if it keeps happening, restart Ollama or pick a "
                                   "smaller writer.") from e  # fmt: skip
                log.warning("Ollama: %s; asking again (try %d)", e, attempt + 2)
                time.sleep(RETRY_PAUSE_S * (attempt + 1))
        result = ChatResult(
            text="".join(parts),
            model=model,
            prompt_tokens=final.get("prompt_eval_count"),
            output_tokens=final.get("eval_count"),
            seconds=time.perf_counter() - t0,
            done_reason=final.get("done_reason"),
        )
        if result.done_reason == "length":
            if thought and not result.text.strip():
                raise TruncatedOutput(
                    f"{model} used its whole {budget}-token budget thinking before it started "
                    "answering. Turn off the writer's thinking option, or try again."
                )
            raise TruncatedOutput(
                f"{model} hit the {budget}-token output limit", partial=result.text
            )
        return result

    def _stream(self, payload: dict, model: str, on_text) -> tuple[list[str], int, dict]:
        """One streamed chat request: (answer parts, reasoning characters, final chunk)."""
        parts: list[str] = []
        thought = 0  # characters of reasoning (not part of the answer)
        final: dict = {}
        try:
            with self._client.stream("POST", "/api/chat", json=payload) as r:
                if r.status_code >= 500:
                    r.read()
                    raise _Transient(f"error {r.status_code}: {r.text[:200]}")
                if r.status_code >= 400:
                    r.read()
                    raise LLMError(f"Ollama error {r.status_code}: {r.text[:500]}")
                for line in r.iter_lines():
                    if not line:
                        continue
                    try:
                        chunk = json.loads(line)
                    except ValueError as e:
                        raise _Transient("a garbled reply") from e
                    if "error" in chunk:
                        err = str(chunk["error"])
                        if any(w in err.lower() for w in ("runner", "terminated", "eof")):
                            raise _Transient(err)  # the model process crashed: retry
                        raise LLMError(f"Ollama: {err}")
                    msg = chunk.get("message") or {}
                    thought += len(msg.get("thinking") or "")
                    piece = msg.get("content", "")
                    if piece:
                        parts.append(piece)
                        if on_text:
                            on_text(piece)
                    if chunk.get("done"):
                        final = chunk
        except httpx.ReadTimeout as e:
            raise LLMError(
                f"Ollama sent nothing for {self._client.timeout.read:.0f} s (model {model}). "
                "It may be loading or out of memory; check `ollama ps`."
            ) from e
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            raise LLMUnavailable(NOT_RUNNING.format(host=self.host)) from e
        except httpx.TransportError as e:  # a read or write failed, a proxy refused, ...
            raise _Transient(f"the connection dropped: {type(e).__name__}") from e
        if not final:
            raise _Transient("the reply ended early")
        return parts, thought, final

    def gpu_split(self) -> float | None:
        """Fraction of the loaded model in VRAM (1.0 = all on GPU), if loaded."""
        for m in self.loaded():
            if m.get("name") == self._model and m.get("size"):
                return m.get("size_vram", 0) / m["size"]
        return None

    def memory_problem(self) -> str | None:
        """A warning for the run when much of the loaded writer is in the computer's memory
        instead of the graphics card's (Ollama spills what doesn't fit, and that's slower).
        Ask right after a reply: the model is still loaded then. None if it fits well, isn't
        loaded, or Ollama can't say."""
        try:
            share = self.gpu_split()
        except LLMError:
            return None
        if share is None or share >= SPILL_OK:
            return None
        where = f"is {1 - share:.0%} in the computer's memory instead of the graphics card's"
        if share == 0:
            where = "is running on the processor"
        return (f"The writer ({self._model}) {where}, so scripts are written more slowly. If "
                "that's too slow, pick a smaller writer in Write script → Writer (Set up suggests "
                "one for this graphics card), or close other programs using the graphics "
                "card.")  # fmt: skip

    def unload(self) -> None:
        if not (self._used and self._model):
            return
        try:  # keep_alive 0 with no prompt unloads immediately (FAQ)
            self._client.post("/api/generate", json={"model": self._model, "keep_alive": 0})
        except httpx.HTTPError as e:
            log.warning("couldn't ask Ollama to unload %s: %s", self._model, e)
            self._used = False
            return
        self._used = False
        deadline = time.monotonic() + UNLOAD_WAIT_S  # VRAM is freed asynchronously
        while time.monotonic() < deadline:
            try:
                if not any(m.get("name") == self._model for m in self.loaded()):
                    return
            except LLMError as e:
                log.warning("couldn't check that Ollama unloaded %s: %s", self._model, e)
                return
            time.sleep(0.5)
        # the next engine may run out of graphics memory because of this
        log.warning("Ollama still has %s loaded after %g s", self._model, UNLOAD_WAIT_S)
