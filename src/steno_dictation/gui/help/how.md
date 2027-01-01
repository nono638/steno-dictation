# How the app works

You don't need any of this to use the app. It's here for the curious: what happens between
your topic and a finished recording, and why the speed can be trusted.

## A run, step by step

1. **The writer writes a script from your topic.** The writer is an AI language model. It
   first plans the script (the people, the case or the title), then writes it in parts, then
   trims it to the length your speed and minutes call for. If you gave source material, it
   checks its own text for long copied passages and rewrites them.
2. **The app checks your words.** Every word you required must be there, and no word you
   ruled out may be. If the writer missed a required word, it's asked to add a line that uses
   it. The app won't record a script that still breaks a word rule: it stops and tells you
   where.
3. **You read the script** (step 3, Review script) if you're going step by step. What you save is
   what gets recorded, and it becomes the answer key.
4. **The voice engine records each line.** Each speaker gets a voice that matches who they
   are. The lines are recorded separately, a few at a time.
5. **The app sets the speed.** It measures every line, speeds it up or slows it down a
   little, and sets the pauses between lines so the whole recording comes out at your WPM.
   More about this below.
6. **A speech check listens to the finished recording.** A speech recognition program
   (Whisper) writes down what it hears. The app lines that up with the script and works out
   the speed of every 30 seconds. It also notes any place where it didn't hear 3 or more
   words in a row, because a voice may have skipped them.
7. **Pictures and video**, if you asked for them. The writer describes one picture per scene
   (about every 45 seconds), a picture maker draws them, and the app builds a video with the
   title, a progress bar, and a timer. If the pictures can't be made, the video gets a title
   card instead.
8. **The files are saved**: the sound (WAV and MP3), the answer key, a report on the
   recording's speed, and the video.

## Why the speed is exact

Synthetic voices don't have a dependable speed dial. Asked to talk "20% faster", they often
don't, and the clearest speech comes near each voice's natural pace. So the app doesn't
trust the voice. It measures and corrects:

- **Words are counted first.** With NCRA counting, the app counts the script's syllables and
  takes every 1.4 syllables as one word. With actual words, it counts the words as written.
  Words ÷ WPM gives exactly how long the recording must be.
- **Each voice is recorded near the pace it needs.** The app knows each voice's natural
  pace and nudges the voice engine toward the speed required.
- **Each line is measured and adjusted.** The silence at each end is trimmed, the line is
  timed, and it's sped up or slowed down by up to 20% without changing the pitch of the
  voice.
- **The pauses do the rest.** The pauses between sentences, and between a question and its
  answer, are set so the recording comes out at exactly the right length.
- **Then it's checked.** Every 30-second stretch of the recording should be within 12% of
  your speed. That's what **On pace** in Play recordings means. The check is done twice: from
  the timing the app set, and again by listening to the finished recording.

The speed is counted over the whole time, pauses included, the way a dictation test is
timed. So between the pauses the voices talk a little faster than the number on the label.

The trade-off is deliberate: an exact speed matters more here than a perfectly natural
voice, so a voice can sound a little hurried or stretched at speeds far from its natural
pace.

## What runs on this computer, and what goes online

**On this computer**: the script writer (when it runs through Ollama), the voices, the
speech check, the pictures, the videos, grading, and your progress. Your scripts and
recordings stay here unless you choose one of the online services below. Your transcripts always
stay here.

**Online, only when you ask**:

- **Set up's downloads**, once each.
- **A cloud writer** (Claude or ChatGPT), if you choose one. Your topic, your words, and
  your source material are sent to that company to write the script. If you make
  videos with pictures, the script is sent too, to describe the scenes.
- **A GPU rented from RunPod**, if you choose one. The voices and the speech check run there, so
  the script's text, the voice samples, and the finished sound are sent to RunPod.
  See *Rented cloud GPUs (RunPod)*.
- **Ollama's online writers**, which are refused unless you allow them (Write script →
  **More options** → **Options…**).
- **A web page you give as source material.** The app fetches the page itself.
- **Help → Check for updates.**

**Online by itself**: about twice a week, while it's open, the app asks GitHub (the site it's
downloaded from) for the newest version number. If yours is older, a button appears at the
right end of the menu bar; click it to open the download page. Nothing about you or your work
is sent, and nothing is installed by itself. To turn this off, go to **Settings → Updates**.

## Why it works best with an NVIDIA graphics card

The voice engine is a large AI model. A graphics card does that kind of arithmetic many
times faster than a processor, and the voice engine is built for NVIDIA's cards. Without
one, recordings are made on the processor, which can take hours. Writing scripts with a cloud
writer, grading, and Track progress work on any computer.

The app can also use a card you rent over the internet: see *Rented cloud GPUs (RunPod)*.

The graphics card has its own memory, separate from the computer's. The writer, the voice
engine, the speech check, and the picture maker each need a good part of it, so the app runs
them one at a time and closes each before the next starts. With more of that memory free,
the app records more lines at a time and a recording is made sooner. It plays at the same
speed either way.

## When a step fails

Many failures pass by themselves: a program that stops for a moment, a line that comes out
silent, a download that drops. The app tries those again before it tells you anything. So a
problem that reaches the screen has already been tried again. *Troubleshooting* lists what
is retried and what isn't.

## The same run twice

A job has a **Repeat number (seed)** (Write script → **More options** → **Options…**). The same
number with the same settings gives the same scripts and recordings again. Change it to get different ones from
the same setup. **Make them again** gives each remade recording a new number, so a voice
that skipped words doesn't skip the same ones again.
