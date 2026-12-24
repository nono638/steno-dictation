# Getting started

This app makes dictation practice recordings at an exact speed (words per minute). A writer
(an AI) writes the script from your topic, synthetic voices read it, and the app adjusts the
timing until every 30 seconds is on pace. You get an MP3 (and a video, if you like) plus an
answer key. Then you can grade your transcript against it.

## The first time: Set up

Open **Set up** at the top of the sidebar. It checks this computer and gets what's missing,
one click each. Nothing downloads until you click. Work down the **Needed** list; the app is
ready once each row has a check mark.

## What Set up downloads

| Row in Set up | What it is for | Size |
|---|---|---|
| **Graphics card** | Nothing to download. It shows your card and whether it's suitable. Without an NVIDIA graphics card, recordings are very slow to make. | |
| **Disk space** | Nothing to download. It shows the free room where recordings are saved. | |
| **Ollama (runs the script writer)** | A free program from ollama.com. The script writer runs inside it, on this computer, so your topics stay private. | about 2 GB |
| **Script writer** | The AI that writes your scripts. Set up picks the one that suits your graphics card. | 4 to 18 GB |
| **Voice engine** | The program that reads scripts aloud. | about 5 GB |
| **Voice data** | What the voice engine needs to speak. Install the voice engine first. | about 4.5 GB |
| **Pictures for videos (optional)** | Lets videos show a drawn picture for each scene. Without it, videos show a title card and everything else works the same. | about 38 GB |

**In all**: keep about 40 GB free for everything needed, or about 80 GB with pictures. Each download
happens once and is kept. If the connection drops, a download carries on by itself.

**The order**: Ollama first, then the script writer (it downloads through Ollama). The voice
engine, then the voice data. Pictures whenever you like, or never.

**Using Claude or ChatGPT instead**: a cloud writer replaces both Ollama and the script
writer, so you can skip those two rows. It needs your own API key, costs a few cents per
script, and your topic is sent to that company. Press **Use a cloud writer…** on the Script
writer row, or see *Cloud script writers*. You still need the voice engine and voice data,
unless you make your recordings on a rented GPU.

The Set up icon shows a warning while something needed is missing, and a check when you're
ready.

## The quick way: Quick start

**Quick start** makes one recording in one step. Fill in **What it's about**, pick the
**Type** (Q&A, jury charge, literary), the **Speed**, the **Length**, and the number of
**Voices**, then press **Write and record it**.
No topic in mind? **Surprise me** fills in a ready-made one, and **Browse ideas** lists
about 200 (mostly funny, unusual cases, a few classic exam topics) with search.

## Step by step

The numbered steps in the sidebar do the same with more choices. A check mark appears when a
step is done.

1. **Pick a topic**: under **What it's about**, say what the scripts are about in a sentence or two
   (for example *cross-examination of a fire investigator about a warehouse fire*). Or press
   **Surprise me** for a ready-made topic (again for another), or **Browse ideas** to pick one;
   **Edit → Undo** brings back what you had. Under
   **Words**, add words that must, or must never, appear. Under **Source material**, add an
   article, a file, or pasted text if you have some.
2. **Write script**: how many scripts to write, what type, and how long: minutes at a WPM (5
   minutes at 225 WPM is 1,125 words). Then press **Write scripts**.
3. **Review script**: read each script. They're written by an AI and not fact-checked. Fix anything
   and press **Save**. **Compare** shows two side by side.
4. **Pick voices & speed**: under **Recordings**, each row is a script read at a speed: the
   WPM it was written for, locked. Press **Unlock** on a row to read it at another speed
   (it then runs longer or shorter). Add a row for each speed you want. **Counted as** picks what a word is: NCRA (1.4 syllables, the
   court-reporting standard), actual words, or both. The app chooses the voices.
5. **Generate audio/video**: whether speakers introduce themselves first, MP3, video. Then press the **Make**
   button. Missing scripts are written first. Recordings already made from the same script
   and settings are reused, so a run that stopped picks up where it left off.
6. **Play recordings**: listen to your recordings, open the answer key, and see how well each kept
   its pace. **All jobs** lists everything you've made, with a search box.
7. **Grade transcript**: paste or open your transcript and see every error.
8. **Track progress**: your saved scores over time.

**While the app works**, the bar at the bottom shows which step it's on, the time so far,
and **Stop**. If something goes wrong, **Details** explains it in plain words. See *Runs and
stopping*.

**More options**: expert settings stay hidden until you want them. In Write script, **More
options** on **Scripts to write** shows the writer's **Options…** and **Instructions…** and
each set's name and variety. In Pick voices & speed, **More options** on **Voices** shows the
voice engine, and on **Recordings** it lets a recording use its own. Each one remembers
whether you left it on.

**Tips for this page** is the panel on the right (View menu). Many screens also have a small
**?** or a link that opens the part of Help that explains them.

## Saving

**File → Save** saves the job (its settings and inputs, never API keys) in its folder. After
that it saves itself every half minute. **File → Open recent** brings back a job. **Edit →
Undo** undoes changes to the settings. **New job** starts every step over (the last job's
files are kept).

## Where your files are

Each job has a folder. The sidebar shows it under the job's name (click to open it). Every
job's folder is in the jobs folder, *Steno Dictation Generator* in your Windows user folder
(for example C:\Users\Ann\Steno Dictation Generator). It's kept out of OneDrive because
recordings take gigabytes. **Settings → Where jobs are saved** shows it and can move your
jobs somewhere else. Jobs from versions before 0.5 stay in Documents until you move them
there. Inside a job's folder:

| Folder or file | What's in it |
|---|---|
| *media* | every recording's MP3, video, and answer key, named by speed, type, voices, and topic (*225wpm Q&A 4-voice Blood Spatter Expert.mp3*) |
| *scripts* | a folder per script: the text, what it was written from, and everything the writer was sent and replied |
| *recordings* | each recording's working files: the full-quality sound file (WAV), its report, the script that was read |
| *job.yaml* | the job's settings and inputs |
| *summary.md* | every recording with its speed and its checks |
| *sources*, *earlier-scripts*, *logs* | source material, scripts from earlier sessions, run logs |

## For the curious

*How the app works* explains what happens underneath: how a script becomes a recording, why
the speed is exact, and what runs on this computer.
