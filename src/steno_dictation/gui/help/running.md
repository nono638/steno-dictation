# Runs and stopping

A run is the app at work: writing scripts, making recordings, or both. You start one with
**Write scripts** (step 2), the **Make** button (step 5, Generate audio/video), or **Write and record it** (Quick
start). Only one run happens at a time.

## What you see while it runs

A panel opens at the bottom of the window:

- **The title** says which step the run is on and what it's doing, for example *Step 2 of 3 ·
  Recording the voices*.
- **The step names** at the top right (**Scripts › Voices › Pace check › Pictures ›
  Videos**) show the whole run. The one in progress is highlighted. A run only has the steps
  it needs.
- **The bar and the percentage** show how far along this step is, not the whole run. Under
  the title, the app says how much time is left in this step once it can tell.
- **The clock** counts the time since the run started.
- **Stop** ends the run.

You can leave the app alone while it works. If sounds are on (Settings → **Sounds**), a soft
chime plays when the scripts, the recordings, or the videos are done.

## The steps, in order

1. **Writing the scripts.** The writer writes every script that doesn't exist yet. A few
   minutes per script.
2. **Recording the voices.** The voice engine reads each script line by line. The app
   measures every line and adjusts the timing until the recording is at its speed. Each
   recording is saved as soon as it's made. A few minutes per recording.
3. **Checking the pace.** The app listens to each finished recording and checks its speed
   over every 30 seconds.
4. **Drawing the pictures** (only if you asked for videos and pictures are on). One picture
   per scene, about 20 seconds each.
5. **Making the videos** (only if you asked for videos).

Quick start says to expect about 5 to 15 minutes for one recording on a good graphics card.
With less graphics memory, recordings take longer to make. They play at the same speed.

## While a run is active

- The job's settings and the scripts can't be edited. The run works from a copy of the job
  taken when it started, so nothing you do in the window changes the work in progress.
- You can still read scripts, grade a transcript, and read Help.
- Closing the window during a run asks whether to stop it first.

## Stopping, and picking up again

**Stop** (bottom right) ends the run within a few seconds and frees the computer.

- Scripts already written are kept.
- Recordings already finished are kept.
- The recording that was being made is not kept. It's made again next time.

To carry on, press the same button again (**Write scripts** or **Make**). The app writes
only the scripts that are missing and makes only the recordings that are missing. A finished
recording is reused only if its script and settings haven't changed.

## Make them again

Normally the app doesn't redo what's already made. In **Generate audio/video**, tick **Make them again even
if nothing changed** to make every recording afresh, for example when a voice skipped some
words. The app asks first, and the box unticks itself once the run starts. In **Write script**,
**Rewrite existing scripts** does the same for scripts (the old ones are kept in the job's *earlier-scripts* folder).

## When it finishes

The bar at the bottom says **Finished** and where the files were saved.

- **Finished, with N things to check (see Details)**: the recordings were saved, but
  something is worth a look. Press **Details**.
- **Didn't finish**: the run stopped on a problem. **Details** opens by itself and says what
  happened and what to do. **Common fixes** in that window opens *Troubleshooting*.

By the time you see a problem, the app has usually tried that step again by itself. See
*Troubleshooting*.

## Where the files go

Every job has a folder in the jobs folder: *Steno Dictation Generator* in your Windows user
folder (for example C:\Users\Ann\Steno Dictation Generator). **Settings → Where jobs are
saved** shows it and can move it.

In a job's folder, *media* holds what you'll use: each recording's MP3, video, and answer
key, side by side with the same name. **Saved in** on the Generate audio/video and Play recordings pages opens it.
*Getting started* lists the other folders.

## For the curious

- **Computer** (bottom bar) opens a panel with graphs of how hard the processor, memory, and
  graphics card have been working over the last two minutes. During a run, the same readings
  show as numbers in the bar. You never need them to make recordings. A busy, warm graphics
  card during a run is normal.
- **Run log** (bottom bar) shows every message the run writes. It's technical. Each run also
  keeps its full log in the job's *logs* folder.
- **One thing at a time.** The writer, the voice engine, the speech check, and the picture
  maker each need the graphics card's memory, so the app runs them one after another and
  closes each before the next starts. That's why a run goes in steps.
- **Sharing the graphics card.** Games, video editors, and other AI programs use the same
  memory. A run is slower next to them, and may run out of memory. Close them first.
- **Stop** also ends every program the run started, and closes the script writer inside
  Ollama.

*How the app works* has the whole story.
