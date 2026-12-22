# Installing Steno Dictation Generator

## Hardware

| | Minimum | Recommended |
|---|---|---|
| Windows | 10 (64-bit) | 11 |
| Graphics card | NVIDIA GeForce RTX 20 or GTX 16 series or newer, with 6 GB | NVIDIA RTX with 12 GB or more |
| Memory | 16 GB | 32 GB |
| Disk space | 30 GB free | 80 GB free (with pictures for videos) |

The app is **English only**: the scripts, voices, word counts, and grading are all for English.

**Why a graphics card?** The voices and the script writer are large AI programs, and a
graphics card runs them many times faster than a processor. On a good NVIDIA graphics card a
5-minute recording takes a few minutes to make. With less graphics memory, recordings take
longer to make; they play at the same speed. **Making recordings on your own computer needs an
NVIDIA card**: the app's window won't start one without it. You can rent a card over the internet
from RunPod instead, or try the processor alone, which is untested
([how](#without-an-nvidia-card-untested)). Grading, Track progress, and writing scripts with Claude or
ChatGPT (your own API key) work on any computer; writing with Ollama works without a graphics
card too, but slowly.

**Graphics memory and the script writer** (Ollama's Gemma 4 models):

| Graphics memory | Writer | Download |
|---|---|---|
| 20 GB or more | gemma4:26b (the default) | about 18 GB |
| 12 to 16 GB | gemma4:e4b | about 10 GB |
| 8 GB or less | gemma4:e2b | about 7 GB |

Set up picks the writer that suits your card. The voices need about 5 GB of graphics memory
free. The app runs one of these programs at a time, so the writer and the voices never need
to fit together.

**Graphics driver**: keep NVIDIA's driver up to date (version 550 or newer; Set up has a
**Get the NVIDIA driver** button). Cards older than the GeForce RTX 20 and GTX 16 series
can't make recordings.

## Installing

1. Run the installer (`Steno-Dictation-Generator-Setup-<version>.exe`). It installs the app for
   your user, with no administrator rights needed. Windows may warn you first: see below.
2. It asks **How will you use the app?** Choose **On this computer** if you have an NVIDIA card
   that can make recordings. Without one, choose the rented-GPU (RunPod) option: it's a much
   smaller install. Recordings are made on a GPU you rent from RunPod by the second, scripts are
   written with Claude or ChatGPT, and grading works as usual.
3. It lists **What to download**, with sizes, and recommends a script writer for your card. Keep
   what's ticked if you're not sure. The app's own libraries are about 3.5 GB (10 to 20 minutes,
   about 6 GB on disk). **Stop download** ends it; run the installer again to finish, and what was
   already downloaded is kept.
4. Open Steno Dictation Generator and go to **Set up**. It lists anything still missing: work
   down the **Needed** list and press each button it shows. Each downloads once, and a download
   that drops carries on by itself.

### If Windows says "Windows protected your PC"

The installer isn't code-signed (that usually costs money every year, and the app is free), so
Windows doesn't recognize it. Click **More info**, then **Run anyway**. Your browser may also say the file
isn't commonly downloaded; choose to keep it.

### Checking the download (optional)

The download page lists the installer's SHA-256 checksum. To check that your copy is the same
file, open PowerShell (Start menu, type *powershell*) and run this, with your version's number:

```powershell
Get-FileHash "$HOME\Downloads\Steno-Dictation-Generator-Setup-<version>.exe"
```

The long code under **Hash** should match the one on the download page. Capital or small letters
don't matter. If it doesn't match, delete the file and download it again.

## What Set up downloads

The installer gets the parts you ticked. **Set up** shows each one and downloads the rest:

| Row in Set up | What it is | Size |
|---|---|---|
| **Script writer** | The AI that writes your scripts (through Ollama) | 7 to 18 GB, by graphics card |
| **Voice engine** | The program that reads scripts aloud | about 5 GB |
| **Voice data** | What the voice engine needs to speak | about 4.5 GB |
| **Pictures for videos (optional)** | A drawn picture for each scene of a video; without it, videos show a title card | about 38 GB |

With Claude or ChatGPT as the writer (your own API key), you can skip Ollama and the script
writer. The voice engine and voice data are always needed to make recordings.

Where things go:

- **Your jobs and recordings**: `%USERPROFILE%\Steno Dictation Generator` (for example
  `C:\Users\ann\Steno Dictation Generator`). It's outside Documents on purpose: OneDrive often
  syncs Documents, and recordings take gigabytes of cloud storage. Settings → *Where jobs are
  saved* shows the folder and can move your jobs to another one. (If your whole user folder is
  in OneDrive, which is rare, they go in `%LOCALAPPDATA%\Steno Dictation Generator\jobs`.)
- **Downloads, settings, and logs**: `%LOCALAPPDATA%\Steno Dictation Generator`
- **API keys** (if you add one): `%APPDATA%\steno-dictation\keys.env`, readable only by you

## Updating

Close the app, then run the new installer over the old one (it waits for the app to close).
Your jobs, recordings, and downloads are kept. Versions before 0.5 saved jobs in
`Documents\Steno Dictation Generator`; the app keeps using that folder until you move your jobs
(Settings → *Where jobs are saved* → **Move my jobs**): it copies everything, checks the copy,
then deletes the old folder, and the app starts again to use the new one.

## Command line

The installed app also has a command-line tool, `steno`, in
`%LOCALAPPDATA%\Steno Dictation Generator\venv\Scripts\steno.exe` (e.g. `steno count --text "..."`).
It isn't on the PATH; run it by its full path.

## Uninstalling

Use *Settings → Apps* in Windows. It asks whether to delete the downloaded models and settings
too (`%LOCALAPPDATA%\Steno Dictation Generator`, tens of GB). Your jobs and recordings are
always kept, wherever they are (it names the folder).

## Installing from source (developers)

```powershell
git clone <repository>
cd steno-dictation
.\scripts\bootstrap.ps1        # portable uv + Python 3.12 in .tools/, .venv, engine envs
.\scripts\uv.ps1 run steno gui
```

A source checkout keeps everything inside its folder (`.cache/`, `outputs/`).

### Without an NVIDIA card (untested)

The voice engine can run on the processor, but the app is made for a graphics card, and **nobody
has tested it this way**. One recording might take hours and then still fail. The app's window
refuses to start a recording without an NVIDIA card, so this works only with typed commands.

After the steps above, start with the short script that comes with the app:

```powershell
.\scripts\uv.ps1 run steno take qa_testimony --wpm 180
```

The first time, it downloads the voice data (about 4.5 GB). The recording goes in
`outputs\takes\qa_testimony_180`. Ctrl+C stops it. The app gives up if the voice engine shows no
sign of life for an hour, twice in a row, which a slow processor can cause.

If that works, `steno batch` makes the recordings in a job file, such as the ones in
`examples/jobs`. Most of those also need a script writer, and Ollama is slow on a processor too.
