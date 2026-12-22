# Security

## Reporting a vulnerability

Please don't open a public issue for a security problem. Use GitHub's private vulnerability
reporting (the repository's **Security** tab → *Report a vulnerability*), with steps to
reproduce. You'll get an answer within a week.

## What the app does to stay safe

- **API keys** are read only from the environment or a per-user keys file outside any project
  (`%APPDATA%\steno-dictation\keys.env`), never stored in job files, never logged unmasked,
  and never passed to the voice engines. Problem reports mask them.
- **Source material from the web** is fetched by the app with guards against private network
  addresses and oversized downloads, and is treated as untrusted text (fenced off from the
  writer's instructions).
- **Local by default**: with Ollama nothing leaves the computer. Cloud writers are used only
  when the person sets them up, and Ollama's cloud models are refused unless allowed.
- **Downloads** (models, engine environments) start only when the person clicks, from Hugging
  Face, PyPI, and Ollama.
