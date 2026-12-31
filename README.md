# Steno Dictation Generator

Dictation practice recordings for court reporting students, at an exact speed.

Tell it what the practice should be about (*cross-examination of a fire investigator about a
warehouse fire*), how fast (225 WPM), and how long (5 minutes). An AI writes the script,
synthetic voices read it (attorney, witness, judge), and the app adjusts the timing until
every 30 seconds is on pace. You get an MP3 (and a video, if you like) plus an answer key.

- **Q&A testimony** with 2 to 4 voices, **jury charges**, and **literary** passages
- Speed counted the **NCRA** way (syllables) or in **actual words**, or both
- Every recording's pace is **checked** over every 30 seconds, and the app listens to the
  finished recording to confirm the voices said every word
- **Your vocabulary**: words every script must use (any form) or must avoid
- **Your material**: write from a web page, a PDF, or pasted text
- **Grade your transcript** the way certification exams count errors, and chart your
  progress over time
- Runs **on your own computer**: free, private, and offline once set up (or use Claude or
  ChatGPT to write the scripts, with your own key)

> Scripts are written by an AI and are **not fact-checked**. Read them before you record
> (the app shows them to you first), and treat them as practice material, not a reference.

## What you need

- **Windows 10 or 11** (64-bit)
- **An NVIDIA graphics card** (for making recordings on your own computer): a GeForce RTX 20 or GTX 16
  series or newer. **12 GB** of graphics memory or more is recommended. Smaller cards work
  with a smaller script writer, and recordings take longer to make. Without an NVIDIA card,
  recordings can be made on a GPU rented from RunPod by the second (your own account), and
  grading and writing scripts with Claude or ChatGPT still work. You can also try the processor
  alone: it might take hours and then still not work
  ([more](docs/install.md#without-an-nvidia-card)).
- **About 40 GB** of free disk space (the app, the voice engine and its voice data, and the
  script writer), or about 80 GB with pictures for videos
- An internet connection for the first setup
- **English only**: the scripts, voices, word counts, and grading are all for English.

The installer isn't code-signed (the app is free), so Windows may say "Windows protected your
PC" the first time. Click **More info**, then **Run anyway**. The download page lists each
installer's SHA-256 checksum if you want to check the file. If Windows 11's Smart App Control is
on, it blocks unsigned apps with no way to allow one:
[what you can do](docs/install.md#if-windows-11-blocks-it-with-no-way-to-go-on).

Details: [docs/install.md](docs/install.md).

## Getting started

1. Install the app (see [docs/install.md](docs/install.md)).
2. Open it and go to **Set up**: it installs what's missing, one click each.
3. Use **Quick start** for one recording, or the numbered steps for more control: **Pick a topic**,
   **Write script**, **Review script**, **Pick voices & speed**, **Generate audio/video**,
   **Play recordings**, then **Grade transcript** and **Track progress**.

The app tries a step again by itself when it fails for a passing reason, and explains in
plain words when something needs you. Most screens have a link or a **?** that opens the
part of Help that explains them.

The built-in Help (and [docs/user-guide.md](docs/user-guide.md)) covers everything else,
including *How the app works* for the curious.

Prefer a terminal? `steno make --idea "..." --wpm 200` does it all in one command, and each step
has a command of its own: [docs/cli.md](docs/cli.md).

## For developers

The app is Python 3.12 with a PySide6 desktop interface. Everything stays inside the project
folder (its own uv, Python, and model caches):

```powershell
.\scripts\bootstrap.ps1          # set up .tools/, .venv, and the voice engine environments
.\scripts\uv.ps1 run steno gui   # the desktop app
.\scripts\uv.ps1 run pytest      # tests
```

See [CONTRIBUTING.md](CONTRIBUTING.md). Third-party licenses: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## License

[Apache License 2.0](LICENSE). The models and libraries it uses have their own
licenses: see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
