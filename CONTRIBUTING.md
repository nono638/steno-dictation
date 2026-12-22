# Contributing

Thanks for helping. Bug reports, fixes, and ideas are all welcome.

## Reporting a problem

In the app: **Help → Report a problem** saves a zip of the logs (API keys hidden; no scripts,
sources, or recordings). Attach it to a new issue with what you did and what you expected.

## Setting up

Windows, PowerShell. Everything stays inside the project folder: its own uv, Python 3.12,
virtual environment, and model caches. Never use a system Python or pip for this project.

```powershell
.\scripts\bootstrap.ps1                    # .tools/ (uv, Python), .venv, engine environments
.\scripts\uv.ps1 run steno gui             # run the app
.\scripts\uv.ps1 run pytest                # tests (GPU tests: -m gpu)
.\scripts\uv.ps1 run ruff check .          # lint
.\scripts\uv.ps1 run ruff format .         # format
```

Add dependencies with `.\scripts\uv.ps1 add <package>`. Voice engines with clashing
dependencies live in their own environments under `engines/<name>/`
(`.\scripts\engine-uv.ps1 <name> sync`).

## Guidelines

- **Speed accuracy beats voice quality.** Pacing changes need measurements (the `steno bench`
  and `steno take` commands report WPM per 30-second window).
- **Words for people who aren't technical**: anything shown in the app says what happened and
  what to do, in plain words. Errors go through `errors.explain`.
- **Licenses**: every engine and model declares a license class. No GPL code may run inside the
  app's process (that's why espeak-ng is excluded), and model weights are downloaded at first
  use, never committed. List new dependencies in `THIRD_PARTY_NOTICES.md`.
- **Privacy**: nothing leaves the computer unless the person chose a cloud service. API keys
  only go through `credentials.py`: never in job files, logs, or environment variables passed
  to engines.
- **Files a later run reuses** (scripts, recordings, caches) are written atomically
  (`fileio.py`): a run can be stopped at any moment.
- **Where files go**: never build job paths by hand; use `layout.py`. Anything the app writes
  goes under `_paths.CACHE_DIR`, `LOG_DIR`, or `OUTPUT_DIR` (never the program folder).
- Tests for every change; GUI tests run offscreen and must never leave a dialog open.

## The website

`website/build.py` builds it from `docs/` and the app's Help (`src/steno_dictation/gui/help/`), so
fix the text there. Preview: `.\scripts\uv.ps1 run python website/build.py --serve`. Pushing to
`main` publishes it.

## Pull requests

Keep them focused, with tests, `ruff check` and `ruff format` clean, and a description of what
changed and why.
