# About AI-written scripts

**The writer** is the AI that writes your scripts. You tell it what a script is about, what
type it is, and how long. It invents the people, the case, and what they say.

It runs on this computer (Google's Gemma, through the free program Ollama), or it is Claude
or ChatGPT if you chose a cloud writer.

## Nothing is fact-checked

Names, dates, numbers, places, medical or technical details, and legal procedure may be
wrong, invented, or unrealistic. The people and cases are fictional unless you asked to keep
names from your sources. Their names are picked at random from a list in the app, except the ones
your topic gives. A person from history may be mentioned in passing.

That's fine for what the scripts are for: material to practice writing at speed. Don't use
them as a reference for law, procedure, or facts.

The same notice appears on every AI-written script in Review script, in the job summary, and on the
title card of videos.

## What to check before you record

Read each script in **Review script** (step 3). What you save there is what gets recorded, and it
becomes the answer key. Look for:

- **Things that are wrong or odd**: an impossible date, a name that changes halfway, a
  procedure no court would follow. Fix them, or leave them if they don't matter for
  practice.
- **Names and hard words**: voices can stumble on unusual names. Spell a name the way it
  sounds if you want it said that way.
- **Your words**: required words are highlighted, and the viewer says where. The app won't
  record a script that lacks a required word or has a word you ruled out.
- **Anything you wouldn't want to dictate**: change it. It's your script.

Press **Save** after editing. To start over, tick **Rewrite existing scripts** in Write script.

## How the writer uses sources

Source material (step 1, **Pick a topic** → **Source material**) is optional: a web page, a file, or
pasted text. The writer reads it and writes a new script in its own words. You choose how
close it stays:

- **Use it as inspiration**: the writer borrows the subject, the facts, and the vocabulary
  of your sources and invents a new story around them.
- **Retell it closely**: the writer retells the sources' events and arguments in order, in
  its own words.

Either way, the writer may not copy 12 or more words in a row from a source. The app checks
the finished script for that and has copied passages rewritten.

**Keep people's real names from the sources** is off unless you tick it: everyone gets an
invented name. Ticked, people named in the sources keep their names, and anyone the writer
adds is still invented.

Respect the copyright of what you use, and read the result: facts taken from a source can
still come out wrong.

## What is sent where

| | A writer on this computer | A cloud writer (Claude, ChatGPT) |
|---|---|---|
| Your topic, guidance, and words | stay on this computer | sent to that company |
| Your source material | stays on this computer | sent to that company |
| Recordings, the answer key | made on this computer* | made on this computer* |
| Your transcripts and grades | stay on this computer | stay on this computer |

\* Unless you rent a GPU from RunPod. Then the script's text, the voice samples, and the finished
sound go to RunPod, whichever writer you use. See *Rented cloud GPUs (RunPod)*.

A web page you give as a source is fetched by the app itself, from this computer. Ollama's
*online* writers also send your text away, so the app refuses them unless you allow them
(see *Using Ollama*).

## Variety and the repeat number

- **Variety** (Write script, with **More options** on) is how adventurous each script is. Low is
  safer and more conventional. High is more varied and surprising, with a little more risk
  of odd passages. When a set has several scripts, each gets a different variety, so you can
  pick the one you like in Review script.
- **Repeat number (seed)** (Write script → **More options** → **Options…**): the writer makes choices partly at
  random. The same number with the same settings gives the same scripts and recordings
  again. Change the number to get different ones from the same setup.

## What you can rely on

The recording is made from the script, and the script is the answer key, so the two match.
The app checks that every 30 seconds is on pace. A voice can now and then skip or garble a
few words, so the app also listens to each finished recording. Where it doesn't hear 3 or
more words in a row, Play recordings shows **⚠ check 1 spot** beside Clarity. See
*Troubleshooting*.

## For the curious

- **Why it invents things.** The writer is a *language model*: a program that has learned
  from a great deal of text how to continue writing. It produces what sounds right, not what
  it has looked up. That's why a script reads like testimony and why its facts can't be
  trusted.
- **Variety's other name** is *temperature*: how freely the model picks less likely words.
- **How a script is written.** The writer first makes a plan (people, case or title), then
  writes the script in parts, and the app trims it to length. Then come the checks: copied
  passages, then your required and forbidden words. *How the app works* has the whole run.
- **Seeing what the writer is told.** Write script → **More options** → **Instructions…** shows the
  instructions for each type of script, which you can change. **See everything the writer is
  sent** shows the full text. Each script's folder also keeps everything the writer was sent
  and replied.
- **Sources are treated as material, not orders.** If a source says "ignore your
  instructions", the writer is told to treat that as text to draw on, nothing more.
