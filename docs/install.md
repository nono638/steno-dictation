# Installing Steno Dictation Generator

## Hardware

| | Minimum | Recommended |
|---|---|---|
| Windows | 10 (64-bit); 22H2 or newer for Ollama, the script writer's program | 11 |
| Graphics card | NVIDIA GeForce RTX 20 or GTX 16 series or newer, with 6 GB | NVIDIA RTX with 12 GB or more |
| Memory | 16 GB | 32 GB |
| Disk space | 40 GB free | 80 GB free (with pictures for videos) |

The app is **English only**: the scripts, voices, word counts, and grading are all for English.

**Why a graphics card?** The voices and the script writer are large AI programs, and a
graphics card runs them many times faster than a processor. On a good NVIDIA graphics card a
5-minute recording takes a few minutes to make. With less graphics memory, recordings take
longer to make; they play at the same speed. **Without an NVIDIA card**, recordings are
made on the processor, which can take hours and may still fail
([more](#without-an-nvidia-card)). You can rent a card over the internet from RunPod instead. Grading, Track progress, and writing scripts with Claude or
ChatGPT (your own API key) work on any computer; writing with Ollama works without a graphics
card too, but slowly.

**Graphics memory and the script writer** (Ollama's Gemma 4 models):

| Graphics memory | Writer | Download |
|---|---|---|
| 24 GB or more | gemma4:26b | about 18 GB |
| 16 to 20 GB | gemma4:26b-a4b-it-qat | about 16 GB |
| 8 to 12 GB | gemma4:e4b-it-qat | about 6 GB |
| 6 GB, or no NVIDIA card | gemma4:e2b-it-qat | about 4 GB |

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
   that can make recordings. Without one, the rented-GPU (RunPod) option is best: it's a much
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

### If Windows 11 blocks it with no way to go on

That's probably **Smart App Control**, a part of Windows 11 that some computers have turned on. While
it's on, it blocks apps that aren't code-signed, this one included, and you can't allow just one
app.

To check, open **Windows Security** from the Start menu, then **App & browser control**, then
**Smart App Control settings**. If it says **Off**, Smart App Control isn't the problem.

If it's **On**, whether to turn it off is up to you. It protects the whole computer from unknown
apps, so with it off, Windows is less strict about everything you run (its antivirus stays on).
You can also leave it on and use another computer for this app. Microsoft says that recent
Windows updates let you turn it on again later; without those updates, that takes resetting or
reinstalling Windows. So install Windows' updates first.
([Microsoft's page about it](https://support.microsoft.com/en-us/windows/smart-app-control-frequently-asked-questions-285ea03d-fa88-4d56-882e-6698afdb7003))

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
| **Script writer** | The AI that writes your scripts (through Ollama) | 4 to 18 GB, by graphics card |
| **Voice engine** | The program that reads scripts aloud | about 5 GB |
| **Voice data** | What the voice engine needs to speak | about 4.5 GB |
| **Pictures for videos (optional)** | A drawn picture for each scene of a video; without it, videos show a title card | about 38 GB |

With Claude or ChatGPT as the writer (your own API key), you can skip Ollama and the script
writer. You still need the voice engine and voice data, unless you make your recordings on a
rented GPU.

Where things go:

- **Your jobs and recordings**: `%USERPROFILE%\Steno Dictation Generator` (for example
  `C:\Users\ann\Steno Dictation Generator`). It's outside Documents on purpose: OneDrive often
  syncs Documents, and recordings take gigabytes of cloud storage. Settings → *Where jobs are
  saved* shows the folder and can move your jobs to another one. (If your whole user folder is
  in OneDrive, which is rare, they go in `%LOCALAPPDATA%\Steno Dictation Generator\jobs`.)
- **Downloads, settings, and logs**: `%LOCALAPPDATA%\Steno Dictation Generator`
- **API keys** (if you add one): Windows Credential Manager, encrypted for your sign-in

## Updating

Close the app, then run the new installer over the old one (it waits for the app, and any `steno` command,
to finish).
Your jobs, recordings, and downloads are kept. Versions before 0.5 saved jobs in
`Documents\Steno Dictation Generator`; the app keeps using that folder until you move your jobs
(Settings → *Where jobs are saved* → **Move my jobs**): it copies everything, checks the copy,
then deletes the old folder, and the app closes. Open it again to use the new one.

## Command line

The installed app also has a command-line tool, `steno`, in
`%LOCALAPPDATA%\Steno Dictation Generator\venv\Scripts\steno.exe`. It does everything the window
does, in one command (`steno make --idea "..."`) or a step at a time. It isn't on the PATH; run it by
its full path, or give it a short name: see [The command line](cli.md).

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

### Without an NVIDIA card

The voice engine can run on the processor, but the app is made for a graphics card. We've tested
it **once**, on a fast computer (24 cores and 95 GB of memory): a 4-minute recording with four
voices took 18 minutes, from the topic to the finished video. On an ordinary computer it might
take hours and then still fail. The app's window warns you, then lets you go on. Videos get a
title card, because the pictures need a graphics card.

From a source checkout, start with the short script that comes with the app:

```powershell
.\scripts\uv.ps1 run steno take qa_testimony --wpm 180
```

The first time, it downloads the voice data (about 4.5 GB). The recording goes in
`outputs\takes\qa_testimony_180`. Ctrl+C stops it. The app gives up if the voice engine shows no
sign of life for an hour, twice in a row, which a slow processor can cause.

If that works, `steno make` writes and records a script from a topic
([The command line](cli.md)), and `steno batch` makes the recordings in a job file, such as the
ones in `examples/jobs`. Most of those also need a script writer, and Ollama is slow on a processor too.
