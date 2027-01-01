# The command line

Everything the app does can also be done with `steno`, its command-line tool: the whole thing in
one command, or any step by itself. It uses the same settings, folders, and checks as the app's
window, so the app shows and plays what you made here, and `steno` can go on with a job from the app.
The other way round there's one catch: the app counts scripts from before it was started as earlier
ones, and writes new ones when you press Make. To record yours there, bring them back first: step 3,
Review script, **Open an earlier script**.

**From the installed app**, in PowerShell, name it once per window, then use it:

```powershell
Set-Alias steno "$env:LOCALAPPDATA\Steno Dictation Generator\venv\Scripts\steno.exe"
steno --help
```

**From a source checkout**, put `.\scripts\uv.ps1 run` in front: `.\scripts\uv.ps1 run steno --help`.

`steno <command> --help` lists all of a command's options. This page shows the ones used most.

## The whole thing in one command

```powershell
steno make --idea "a deposition of a fire investigator about a warehouse fire"
```

writes one script, records it, checks the speed, and saves an MP3 and an answer key: 5 minutes of
Q&A at 225 WPM. Options change any of it:

| To choose | Use |
|---|---|
| the topic | `--idea "..."`, or `--surprise` for a ready-made one (`steno ideas` lists them) |
| your own material | `--source` with a web address, a file, or text |
| your own script | `--script exam.txt` (several are fine); nothing is written then |
| the kind | `--category qa`, `jury_charge`, or `literary` |
| length and speed | `--minutes 5 --wpm 180 200 225` (one recording at each speed) |
| how words are counted | `--method syllabic` (NCRA), `actual`, or `both` |
| voices | `--speakers 4`, `--voice A=irish_f` (`steno voices` lists them), `--introductions` |
| words to use or avoid | `--include testify "blood spatter:2" --exclude murder` |
| several scripts | `--scripts 5` |
| the script writer | `--llm-provider anthropic --llm-model ...` (default: Ollama on this computer) |
| a video too | `--video`, or `--video --no-pictures` for a plain title card |
| the job's name | `--name "Week 3"` |
| any other setting | `--set NAME=VALUE`; `steno settings` lists them all |

A voice you pick has to fit the person: for `A=irish_f`, say in the topic that the witness is a
woman, or nothing is recorded. Leave `--voice` out and the app picks voices that fit.

Three ways to check first:

- `--dry-run` shows what would be made, and whether anything is missing. It makes nothing.
- `--scripts-only` writes the scripts and stops, so you can read and edit them. The same command
  without it records them.
- `--save-job week3.yaml` writes a job file instead of running. Edit it, then
  `steno batch week3.yaml`. The app's window opens job files too.

The same command again continues where it stopped and makes only what's missing: use it after
Ctrl+C, or to add a video or a slower speed. (A script is written long enough for the fastest speed
you ask for, so a faster one needs a new script: give all the speeds the first time.) Repeat the other options (the voices, say): if a finished
recording would come out different, it stops, and `--rerecord` replaces it. A new topic gets a new
folder.

## One step at a time

| Step | Command |
|---|---|
| Write a script | `steno generate --idea "..." --minutes 5 --wpm 200 --out fire.txt` |
| Record a script | `steno take fire.txt --wpm 200` |
| Check the pace, and that no words were skipped | `steno check RECORDING` |
| Draw the video's pictures | `steno pictures RECORDING` |
| Make the video | `steno video RECORDING` |
| Make the MP3 | `steno mp3 RECORDING` |
| Title, description, and tags for YouTube | `steno youtube RECORDING` |
| Grade a transcript | `steno grade RECORDING mine.rtf --save` |
| Your graded transcripts | `steno progress` |

`RECORDING` is a recording's folder or its MP3. The steps after *Record* also take a job's name,
for all of its recordings (*Grade* takes one recording, or an answer key). `steno list` shows the
folders:

```powershell
steno list                       # recordings; also: steno list scripts, steno list jobs
steno check "Week 3"             # every recording of the job "Week 3"
steno grade auto mine.rtf        # finds which recording you wrote from (if two have the same
                                 #  words, it says so and --save needs the folder)
```

Other pieces: `steno count` (words, both ways), `steno family` (a word's other forms),
`steno source` (what the app reads from a web page or file).

Without `--out`, `steno generate` saves every script under a new name in `outputs/scripts`. A file
named with `--out` is replaced; a folder gets a new file.

## Setting up

```powershell
steno setup                      # what's installed, what's missing, and how to get it
steno setup install voices       # the voice engine and its voices
steno setup install pictures     # optional: AI pictures for videos
steno setup writer               # a script writer that suits this computer (needs Ollama)
steno keys set anthropic         # or a key for Claude or ChatGPT
```

Downloads say how big they are and ask first; `--yes` skips the question.

## For scripts of your own

- **Exit codes**: 0, it worked. 1, it couldn't be done; the message says why. 2, it was done, but
  something didn't pass (a recording is off pace, a transcript is below the passing score), or the
  command was mistyped. `steno batch` gives 0 even when a recording is off pace; its summary says so.
- **`--json`** on `list`, `ideas`, `settings`, `setup`, `grade`, `progress`, and `youtube` gives the
  same information as data.
- **One run at a time**: if the app or another command is making recordings, `steno make` and
  `steno take` say so and stop. They don't wait their turn.
- **In PowerShell**, separate list items with spaces: `--wpm 180 200`. Put a job file or transcript
  before options that take several values.
- A rented GPU (`--compute runpod`) costs money, so it asks first. In a script, `--yes` agrees.
- If you told Setup to use rented GPUs only, `steno make` and `steno batch` rent one without
  `--compute` (they still ask), and `steno take` and `steno check` can't be used. Scripts are
  written by a cloud writer there: add `--llm-provider anthropic` (or `openai`).
- API keys never go in a command or a job file: use `steno keys set`.
