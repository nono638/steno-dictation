# Script writing: LLM providers, Ollama practices, and API keys

## Choosing the script writer
The default is local **Ollama** with **Gemma 4**. It auto-picks `gemma4:26b` (the faster MoE
model), then `gemma4:31b` (dense), then any other `gemma4*` model. You can change it:
- per job: `llm: {provider: ollama, model: gemma4:31b}` in the job file
- per run: `--llm-provider anthropic --llm-model claude-haiku-5-5`
- any OpenAI-compatible server (llama.cpp, LM Studio):
  `--llm-provider openai --llm-url http://127.0.0.1:8080/v1`, which needs no key on localhost.
  The stored OpenAI key is sent to `api.openai.com` only, never to another server address (a
  job file can name one, and job files get shared), so a remote server must need no key.

`steno llm` checks the setup: whether the server is up, the installed models, which model
would be used, its context length, whether it is loaded on the GPU, and whether it fits in
free VRAM.

## How the app calls Ollama (researched 2026-10-21)
Sources: [API: /api/chat](https://docs.ollama.com/api/chat), [FAQ](https://docs.ollama.com/faq),
[thinking](https://docs.ollama.com/capabilities/thinking),
[structured outputs](https://docs.ollama.com/capabilities/structured-outputs).

| Practice | Why | Where |
|---|---|---|
| Discover with `/api/version`, `/api/tags`, `/api/show`, `/api/ps` | Never assume a model or feature exists | `llm/ollama.py` |
| Never auto-pull. Set up pulls only when the user clicks; messages point to Set up (the `ollama pull …` command is only in Help → Using Ollama) | Models are many GB, so pulling is the user's call | `_resolve_model`, `service/installer.pull_model` |
| Always set `num_ctx`, sized to the request (prompt estimate + output + margin, at least 8K) | The default context is **4096 tokens**, and longer prompts are silently truncated. A larger context costs VRAM | `_ctx_for` |
| JSON Schema in `format` **and** in the prompt, then validate, with one retry carrying the error | The docs recommend both. Validation catches the remaining failures | `ScriptGenerator._json` |
| Low temperature (0.4) for structured calls, about 0.9 for prose | Stable JSON, varied scripts | `script_gen.py` |
| Stream, with a per-chunk read timeout (connect 5 s, read 600 s) | Loading 18 GB can delay the first token, and a whole-request timeout would kill long scripts | `chat` |
| `keep_alive: 1m` during a batch, then `keep_alive: 0` to unload | Keeps the model warm across variants, then frees the GPU before TTS runs (models run one at a time); 1 minute so an app that dies mid-run frees the shared GPU soon | `unload` |
| Set `think` explicitly (off by default) | Gemma 4 is a thinking model; reasoning tokens cost time and context | `chat` |
| `done_reason == "length"` raises an error | Never use half a script | `TruncatedOutput` |
| Refuse Ollama **cloud** models unless `allow_cloud` | They send text off the machine | `_resolve_model` |
| Honor `OLLAMA_HOST`; map `0.0.0.0` to `127.0.0.1` | A bind address isn't a destination | `ollama_host` |
| One request at a time | `OLLAMA_NUM_PARALLEL` defaults to 1, and parallel requests multiply context memory | the generator is sequential |
| Check free VRAM before loading | Gemma 4 26B Q4 is about 18 GB; next to other GPU work it spills to the CPU and slows down | `steno llm` |

## API keys (Claude, OpenAI)
Run `steno keys help` for the full user guidance; the GUI shows it at the end of Help → Cloud
script writers.
- **Where keys live:** first the environment variables `ANTHROPIC_API_KEY` /
  `OPENAI_API_KEY` / `RUNPOD_API_KEY`, then Windows Credential Manager (where the app and
  `steno keys set` save them), then the keys file in the per-user config folder
  (`%APPDATA%\steno-dictation\keys.env` on Windows), never a project folder. A
  key found in the file moves to Credential Manager and leaves the file.
  `STENO_KEYS_FILE` overrides the location.
- **`steno keys set anthropic`:** prompts for the key without echoing it, so it stays out of
  shell history. Where there's no credential store, it writes the file (owner-only
  permissions on POSIX). There is
  deliberately no `--key` flag.
- **In memory:** keys are held in a `Secret`, whose repr is masked (`sk-ant-…WXYZ`). They go
  straight to the SDK client and are never copied into `os.environ`. Engine worker processes
  also get an environment with `*API_KEY*` / `*TOKEN*` / `*SECRET*` variables stripped.
- **Warnings:**
  - the keys file is inside a git repo and not ignored
  - the file is group- or world-readable (POSIX)
  - a key doesn't match its provider's prefix
  - a key contains whitespace
  - an environment variable is shadowing the file's value
- **Job files:** they refuse anything that looks like a key, or a setting named
  `api_key` / `token` / `secret` / `password`, because job files get shared.
- **`.gitignore`:** ignores `keys.env`, `*.env` and `.env*` in case a copy lands in the repo.
- **Privacy notice:** when a cloud provider writes scripts, the run says so. The idea,
  guidance and keywords go to that provider. Student transcripts never do.
