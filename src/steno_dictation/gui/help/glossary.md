# Glossary

What the numbers and words in the app mean. The first two sections explain speed and the
checks in Play recordings. The word list follows.

## How speed is counted

**WPM** is words per minute over the whole recording: the words, divided by the time from
the first word to the last, **pauses included**. That's how a dictation test is timed.
Speaker introductions at the start aren't counted or timed.

What counts as a word is your choice (**Counted as**, in Pick voices & speed):

| Counted as | What a word is | Use it for |
|---|---|---|
| **NCRA** | Every 1.4 syllables is one word. A long word counts as more than one, a short word as less. | Practice that compares with tests. It's the court-reporting standard, and the app's usual setting. |
| **Actual words** | Each word as written is one word. | The speed most people picture. |
| **Both (2 recordings)** | Two recordings of the same script, one paced each way. | Hearing the difference. |

Testimony is full of long words, so the same script has more NCRA words than actual words.
A recording at 225 WPM counted the NCRA way is slower, in actual words, than one at 225
actual words per minute.

**Why 1.4.** State rules for NCRA-prepared exams and NCRA-approved schools use 1.4 syllables
per word. Some older tools use 1.5, which makes a "225 WPM" recording about 7% faster.

**Why a 225 recording sounds faster than 225.** The pauses count in the time. So between
the pauses, the voices have to talk faster than 225 to average 225 over the whole
recording. In Play recordings, pick a recording to see both speeds: the overall WPM, and the
speed "between those pauses", the one your ear notices.

## The checks on each recording

Each recording in Play recordings has two checks.

**Pace check: does it hold its speed all the way through?** A recording could average 225
WPM and still rush one minute and drag the next. So the app measures the speed over every
30 seconds of the recording.

- **On pace, within 3.2%**: every 30 seconds is within 12% of the speed you asked for. The
  number is how far the worst 30 seconds is off. Most recordings are within a few percent.
- **Off pace, up to 14.1% off**: some 30 seconds is further off than 12%. Make the recording
  again if it matters to you.

**Clarity: are the voices clear, and did they say every word?** The app listens to its own
finished recording, writes down what it hears, and compares that with the script. The
percentage is how many of the script's words it heard exactly.

- **A little under 100% is normal.** The listening program mishears some names, numbers, and
  unusual words, even when the voice said them well.
- **⚠ check 1 spot** (or 2 spots, and so on): at that place it didn't hear 3 or more words in
  a row, so a voice may have skipped them. Point at the cell to see where, and listen there.
  If words are missing, make that recording again. See *Troubleshooting*.

**Pace report** (under the player) opens the recording's full report: the speed asked for,
the speed reached, the pace check for every 30 seconds, and the pauses.

## Words used in the app

**Answer key**: the exact text of a recording, with speaker labels (Q., A., THE COURT:), to
check a transcript against. The recording is made from it.

**API key**: a long password from Anthropic or OpenAI that lets the app use Claude or
ChatGPT on your account. See *Cloud script writers*.

**Cloud script writer**: Claude or ChatGPT writing the scripts instead of a writer on this
computer. It needs an API key, and your topic and words are sent to that company.

**Graphics card**: the part of the computer that does the heavy work of writing and
speaking. Recordings are very slow without an NVIDIA one. It has its own memory, and more of it means
recordings are made sooner.

**Job**: one project: a topic, its scripts, and its recordings, saved together in one
folder.

**Jury charge**: the judge's instructions to the jury. One voice.

**Literary**: a speech, article, or other passage read by one voice.

**Marked-up copy**: your transcript with every error marked, to print or share.

**NCRA**: the National Court Reporters Association. "Counted the NCRA way" means 1.4
syllables = 1 word.

**Ollama**: a free program that runs the script writer on this computer.

**Pass mark**: the accuracy needed to pass when you grade a transcript. 95% unless you
change it.

**Q&A**: testimony: an attorney's questions (Q.) and a witness's answers (A.), with the
judge and another attorney when there are 3 or 4 voices.

**Recording**: one script read at one speed, saved as an MP3 (and a video, if you asked)
with its answer key.

**Repeat number (seed)**: a number that fixes the writer's and the voices' random choices.
The same number with the same settings gives the same scripts and recordings again.

**Run**: the app at work, writing scripts or making recordings. See *Runs and stopping*.

**Script**: the text that is read aloud. It's also the answer key.

**Script writer** (or *writer*): the AI that writes the scripts.

**Set of scripts**: one row in Write script: several scripts of the same type and length on your
topic, each with different names and events.

**Speech check**: the app listening to a finished recording to confirm its pace and
clarity.

**Type**: the kind of dictation: Q&A, jury charge, or literary.

**Variety**: how adventurous a script is. Low is safer and more conventional. High is more
varied. In a set of several scripts, each gets a different variety.

**Voice data**: what the voice engine needs to speak. A separate download in Set up.

**Voice engine**: the program that reads scripts aloud.

**WPM**: words per minute, timed from the first word to the last, pauses included.

## For the curious

- The speech check uses Whisper, a speech recognition program that runs on this computer.
- The pace check slides its 30-second window along the recording one second at a time, so
  every stretch is covered.
- Syllables are counted from how each word is pronounced, not how it's spelled.
- The names you may meet in technical details: the writer is an *LLM* (large language
  model), the voice engine is *TTS* (text to speech), the speech check is *ASR* (automatic
  speech recognition), the graphics card is a *GPU*, and its memory is *VRAM*.

*How the app works* explains how the pieces fit together.
