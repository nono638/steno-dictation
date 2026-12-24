"""Cloud and OpenAI-compatible providers. Keys come from ``credentials`` (never from job files
or the command line) and go straight to the SDK client, never into the environment."""

import json
import re
import time
from collections.abc import Callable
from urllib.parse import urlsplit

from steno_dictation.credentials import get_key
from steno_dictation.llm.base import (
    ChatResult,
    LLMError,
    LLMUnavailable,
    Message,
    TruncatedOutput,
    is_loopback,
    url_host,
)

ANTHROPIC_DEFAULT = "claude-sonnet-5-5"  # spec §12 cloud baseline; claude-haiku-5-5 is cheaper
# gpt-5-mini (the default until 0.10) shuts down 2026-12-11; OpenAI names this its replacement
# (developers.openai.com/api/docs/deprecations, checked 2026-11-22)
OPENAI_DEFAULT = "gpt-6.1-terra"
TIMEOUT_S = 600.0
SDK_RETRIES = 2  # the SDKs' own: a dropped connection, a 429, or a 5xx is asked again, with backoff
BAD_KEY = (
    "{who} didn't accept the API key. Check the key in Settings (Cloud script writers), then "
    "try again."
)
NO_ANSWER = (
    "The app couldn't reach {who}. Check the internet connection, then try again. Scripts "
    "already written are kept."
)
# The only addresses a key is ever sent to. Passed to the SDKs explicitly: left out, they read
# ANTHROPIC_BASE_URL / OPENAI_BASE_URL from the environment, which could point anywhere.
ANTHROPIC_URL = "https://api.anthropic.com"
OPENAI_URL = "https://api.openai.com/v1"
OPENAI_HOST = "api.openai.com"
# OpenAI reasoning models (o1, o3-mini, o4-mini, gpt-5, gpt-5-mini, gpt-6.1-terra, ...): no
# temperature, and their hidden reasoning counts against max_completion_tokens. Matched
# exactly, so an OpenAI-compatible model that merely starts with "o" (olmo, orca) keeps its
# temperature.
_REASONING = re.compile(r"(o\d+|gpt-[5-9])([-.].*)?", re.IGNORECASE)
# Claude (checked 2026-11-22 against Anthropic's docs): the current models think by default
# and the thinking counts against max_tokens, so each call gets this much more room, at low
# effort (scripts need writing, not deep reasoning). They reject a non-default temperature
# and a forced tool call, so structured replies use output_config's JSON schema instead.
CLAUDE_EFFORT = "low"
CLAUDE_THINK_TOKENS = 8192
REFUSED = "{who} declined to write this. Try rewording the topic, or use another script writer."


def _wrap(schema: dict) -> tuple[dict, bool]:
    """Structured outputs need an object at the top: anything else goes in a "result" field
    (unwrapped from the reply). Claude also needs ``additionalProperties: false`` on every
    object; OpenAI ignores it outside strict mode."""

    def closed(node):
        if isinstance(node, dict):
            node = {k: closed(v) for k, v in node.items()}
            if node.get("type") == "object":
                node.setdefault("additionalProperties", False)
            return node
        if isinstance(node, list):
            return [closed(v) for v in node]
        return node

    if schema.get("type") == "object":
        return closed(schema), False
    wrapped = {"type": "object", "properties": {"result": schema}, "required": ["result"]}
    return closed(wrapped), True


def _unwrap(text: str, wrapped: bool) -> str:
    if not wrapped or not text:
        return text
    try:
        return json.dumps(json.loads(text)["result"])
    except (ValueError, KeyError, TypeError):
        return text  # the caller validates and asks again


REASONING_EFFORT = "low"  # scripts need writing, not deep reasoning; every reasoning model has it
REASONING_TOKENS = 8192  # extra budget for the reasoning (like ollama.THINK_TOKENS)


class AnthropicProvider:
    name = "anthropic"
    local = False

    def __init__(self, model: str | None = None):
        self.model = model or ANTHROPIC_DEFAULT
        self._client = None

    def _sdk(self):
        if self._client is None:
            import anthropic

            try:
                key = get_key("anthropic")
            except LookupError as e:
                raise LLMUnavailable(str(e)) from e
            self._client = anthropic.Anthropic(
                api_key=key.reveal(),
                base_url=ANTHROPIC_URL,
                timeout=TIMEOUT_S,
                max_retries=SDK_RETRIES,
            )
        return self._client

    def chat(
        self,
        messages: list[Message],
        *,
        schema: dict | None = None,
        temperature: float = 0.8,
        max_tokens: int = 4096,
        seed: int | None = None,  # not supported by the API
        on_text: Callable[[str], None] | None = None,
    ) -> ChatResult:
        import anthropic

        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        convo = [m for m in messages if m["role"] != "system"]
        # no temperature: current Claude models reject one (variety comes from the prompts)
        kwargs: dict = {
            "model": self.model,
            "max_tokens": max_tokens + CLAUDE_THINK_TOKENS,
            "output_config": {"effort": CLAUDE_EFFORT},
            "messages": convo,
        }
        if system:
            kwargs["system"] = system
        wrapped = False
        if schema is not None:  # structured outputs: the reply is JSON matching the schema
            fmt, wrapped = _wrap(schema)
            kwargs["output_config"]["format"] = {"type": "json_schema", "schema": fmt}
        t0 = time.perf_counter()
        try:
            resp = self._sdk().messages.create(**kwargs)
        except anthropic.AuthenticationError as e:
            raise LLMUnavailable(BAD_KEY.format(who="Anthropic")) from e
        except anthropic.APIConnectionError as e:  # after the SDK's own retries
            raise LLMUnavailable(NO_ANSWER.format(who="Anthropic")) from e
        except anthropic.APIError as e:
            raise LLMError(f"Anthropic API error: {e}") from e
        if resp.stop_reason == "refusal":
            raise LLMError(REFUSED.format(who="Claude"))
        text = _unwrap("".join(b.text for b in resp.content if b.type == "text"), wrapped)
        if on_text:
            on_text(text)
        if resp.stop_reason == "max_tokens":
            raise TruncatedOutput(
                f"{self.model} hit the {max_tokens}-token output limit", partial=text
            )
        return ChatResult(text, self.model, resp.usage.input_tokens, resp.usage.output_tokens,
                          time.perf_counter() - t0, resp.stop_reason)  # fmt: skip

    def unload(self) -> None:
        pass


class OpenAIProvider:
    """OpenAI, or any OpenAI-compatible server via ``base_url`` (llama.cpp, LM Studio).
    A localhost ``base_url`` counts as local and needs no key. The stored key is an OpenAI key,
    so it goes to OpenAI only, and only over https: a ``base_url`` can come from a shared job
    file, and any other server named there gets no key."""

    name = "openai"

    def __init__(self, model: str | None = None, base_url: str | None = None):
        self.model = model or OPENAI_DEFAULT
        self.base_url = base_url
        self.local = bool(base_url) and is_loopback(base_url)
        self.openai = not base_url or url_host(base_url) == OPENAI_HOST
        self._client = None

    def _sdk(self):
        if self._client is None:
            import openai

            base_url = self.base_url
            if not self.openai:
                key = "not-needed"
            else:
                base_url = base_url or OPENAI_URL
                if urlsplit(base_url).scheme.lower() != "https":
                    raise LLMUnavailable(
                        f"The OpenAI address {base_url} isn't encrypted (it doesn't start with "
                        f"https://), so your API key would travel in plain text. Use {OPENAI_URL} "
                        "instead."
                    )
                try:
                    key = get_key("openai").reveal()
                except LookupError as e:
                    raise LLMUnavailable(str(e)) from e
            direct = {}
            if self.local:  # a server on this computer is never asked by proxy (see ollama.py)
                direct["http_client"] = openai.DefaultHttpxClient(trust_env=False)
            self._client = openai.OpenAI(
                api_key=key, base_url=base_url, timeout=TIMEOUT_S, max_retries=SDK_RETRIES, **direct
            )
        return self._client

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
        import openai

        kwargs: dict = {"model": self.model, "messages": messages,
                        "max_completion_tokens": max_tokens}  # fmt: skip
        if _REASONING.fullmatch(self.model):  # temperature is fixed; reasoning needs room
            kwargs["reasoning_effort"] = REASONING_EFFORT
            kwargs["max_completion_tokens"] = max_tokens + REASONING_TOKENS
        else:
            kwargs["temperature"] = temperature
        if seed is not None:
            kwargs["seed"] = seed
        wrapped = False
        if schema is not None:
            fmt, wrapped = _wrap(schema)  # OpenAI also wants an object at the top
            kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "result", "schema": fmt},
            }
        t0 = time.perf_counter()
        try:
            resp = self._sdk().chat.completions.create(**kwargs)
        except openai.AuthenticationError as e:
            if not self.openai:
                raise LLMUnavailable(
                    f"The server at {self.base_url} wants an API key. Your OpenAI key is only "
                    "ever sent to OpenAI, so use a server that needs no key."
                ) from e
            raise LLMUnavailable(BAD_KEY.format(who="OpenAI")) from e
        except openai.APIConnectionError as e:  # after the SDK's own retries
            if self.openai:
                raise LLMUnavailable(NO_ANSWER.format(who="OpenAI")) from e
            raise LLMUnavailable(
                f"The app couldn't reach the script writer's server at {self.base_url}. Check "
                "that it's running, then try again."
            ) from e
        except openai.APIError as e:
            raise LLMError(f"OpenAI API error: {e}") from e
        choice = resp.choices[0]
        if getattr(choice.message, "refusal", None):
            raise LLMError(REFUSED.format(who="ChatGPT"))
        text = _unwrap(choice.message.content or "", wrapped)
        if on_text:
            on_text(text)
        if choice.finish_reason == "length":
            raise TruncatedOutput(
                f"{self.model} hit the {max_tokens}-token output limit", partial=text
            )
        usage = resp.usage
        return ChatResult(text, self.model, usage and usage.prompt_tokens,
                          usage and usage.completion_tokens, time.perf_counter() - t0,
                          choice.finish_reason)  # fmt: skip

    def unload(self) -> None:
        pass
