# Troubleshooting

When something goes wrong, the bar at the bottom says so and **Details** explains it in
plain words: what happened and what to do. This page has the usual causes and fixes.

The app has usually tried again already. See *What the app retries by itself* below.

## When a run doesn't finish

The bar says **Didn't finish** and a window opens with the reason. The usual reasons:

| What it says | What to do |
|---|---|
| Ollama isn't running, or isn't answering | Start Ollama from the Start menu (it shows an icon near the clock), then try again. If it isn't installed, open **Set up** and press **Get Ollama**. |
| The writer isn't downloaded yet | Open **Set up** and download the script writer, or pick another writer in **Write script**. |
| The voice engine isn't installed yet | Open **Set up** and press **Install** on **Voice engine**, then **Download** on **Voice data**. |
| No NVIDIA graphics card was found | See *The graphics card* below. |
| The graphics card ran out of memory | Close other programs that use the graphics card (games, video editors, other AI programs), then try again. If it happened while writing, you can also pick a smaller writer in **Write script**. |
| The disk is full | Free some space, then try again. Recordings already made are kept. |
| A download didn't work | Check the internet connection, then try again. It carries on from where it stopped. |
| A website's certificate wasn't accepted | Antivirus or the network (a school's or company's, say) probably inspects connections. Check the computer's date and time, try another network, or ask whoever manages the antivirus or the network. |
| The Microsoft Visual C++ Runtime is probably missing | Install it from https://aka.ms/vc14/vc_redist.x64.exe (it comes from Microsoft), restart Windows, then try again. If it's already installed, antivirus may be blocking the app's files: run the app's Setup again. |
| A script lacks a required word, or has a word to avoid | Open the script in **Review script**: the words are highlighted. Fix the script and save it, or change the words in **Pick a topic**. |
| A voice doesn't match the person it plays | A voice named in the job file doesn't suit that person. Remove it to let the app choose, or name another. |
| A cloud writer refused the key, or says too many requests | Check the key in **Settings → Cloud script writers**, and your account with that company. |
| Windows wouldn't let the app change a file | Close any program that has the file open (a player, Excel, a folder being synced), then try again. |

After fixing it, press the same button again. Scripts and recordings already finished are
kept and reused, so the run picks up where it left off.

If the message doesn't help, press **Report a problem…** (see the end of this page).

## Finished, with things to check

**Finished, with N things to check (see Details)** means the recordings were saved, but
something is worth a look. **Details** lists each one. The common ones:

- **The speech check didn't hear some words in a row.** See the next section.
- **The speech check couldn't run.** The recording is fine to use. Its pace was still set
  and measured by the app. Make the recordings again later to run just the check: finished
  recordings are reused.
- **A video has a title card instead of pictures.** The pictures couldn't be drawn (often
  too little graphics memory free). The video is otherwise complete.
- **The MP3 couldn't be made.** The recording is kept. The next run makes the MP3.
- **A recording is off pace.** Some 30 seconds is more than 12% from your speed. Make it
  again, or pick a speed nearer the voices' natural pace.

## "⚠ check N spots" in Play recordings

Beside **Clarity**, **⚠ check 1 spot** means the speech check didn't hear 3 or more words in
a row at one place. A voice sometimes skips or garbles a few words, and then the answer key
has words the recording doesn't.

1. Point at the cell. It says the line and the time to listen at.
2. Play the recording there.
3. If the words are missing, make that recording again: in **Generate audio/video**, tick **Make them again
   even if nothing changed**. The voice reads it afresh.
4. If the words are there, the speech check just misheard them. Nothing to do.

The recording's pace is fine either way. **Pace report** lists the words.

## The graphics card

**Which cards work.** Making recordings works best with an NVIDIA graphics card: a GeForce RTX 20
series or GTX 16 series or newer, with about 5 GB of its own memory free for the voices.
12 GB or more is best. **Set up** shows the card the app found and what to expect from it.

**What less graphics memory means.** Recordings take longer to make, because the app records
fewer lines at a time. They still play at exactly the speed you chose. With a smaller card,
Set up also suggests a smaller script writer, whose scripts need more fixing. Pictures for
videos need about 3.5 GB free. Without that, videos get a title card.

**No NVIDIA card.** The app warns you before a run, then makes the recordings on the processor.
That can take hours, and may still fail. In our one test, on a fast computer (24 cores and 95 GB
of memory), a 4-minute recording took 18 minutes. Try a one-minute recording first. Videos get a
title card instead of pictures. Ollama's small writer runs on the processor too, but its scripts
are weak, so Claude or ChatGPT is a better choice. Grading, Track progress, and editing scripts
work as usual.

For faster recordings, you can rent a card over the internet: see *Rented cloud GPUs (RunPod)*.

**Updating the driver.** The driver is NVIDIA's software for the card. An old one can make
recordings slow, or stop the card being used at all. In **Set up**, press **Get the NVIDIA
driver** on the **Graphics card** row, install it, then press **Check again**. NVIDIA's Studio
driver is recommended, and Game Ready works too. If Set up says no NVIDIA card was found but
the computer has one, the driver is the first thing to install.

**Other programs.** Games, video editors, and other AI programs use the same memory. Close
them before a run. Set up shows how much is free right now.

**Laptops** can be slower on battery. Plug in.

## Other common problems

**It's very slow.** Close other programs that use the graphics card, and update the driver
(above). Writing scripts on a computer without a suitable graphics card works but is slow. A
cloud writer is faster (Settings → **Cloud script writers**).

**A script mentions something wrong or strange.** Scripts are written by an AI and not
fact-checked. Fix it in **Review script** and press **Save** before making the recordings.

**The voices read a word oddly.** Synthetic voices sometimes mispronounce names and rare
words. Spelling the name the way it sounds, in Review script, usually helps. The answer key keeps
whatever you type.

**The panels are in a mess.** **View → Reset the panels** puts them back.

**Windows 11 blocks the app or its Setup.** The app isn't code-signed. If the message has **More
info**, click it, then **Run anyway**. If there's no way to go on, it's probably Smart App Control,
which can't allow just one app. To check, open **Windows Security**, then **App & browser
control**, then **Smart App Control settings**. Turning it off is up to you: Windows is then less
strict about every app. Install Windows' updates first: without recent ones, turning it on
again takes resetting Windows.

**Set up shows a warning but everything is installed.** Press **Check again**.

## What the app retries by itself

When a step fails for a passing reason, the app tries it again before telling you. So a
problem that reaches the screen has already been tried again.

| What goes wrong | What the app does |
|---|---|
| The voice engine stops or goes quiet | Starts it again, up to 2 times |
| A line comes out silent | Records it again, up to 2 more times |
| A line comes out cut short | Records it once more and keeps the better one |
| The writer's reply is garbled or far too short | Asks again. A script under half its length is written once more |
| A web page used as source material doesn't load | Tries 3 times |
| Making the MP3 or the video fails | Tries once more. A video whose pictures fail gets a title card. If the MP3 still fails, the recording is kept and the next run makes the MP3 |
| The speech check fails | Tries once more, then finishes with a note. The recording is kept |
| A download in Set up drops | Carries on by itself, up to 4 tries |

**Not retried**, because trying again wouldn't help: a voice engine
that isn't installed, a full disk, a wrong API key, and Ollama not running. These need you.

You can turn this off under **Settings → Advanced** (**Try again automatically when a step
fails (recommended)**). Leave it on unless someone helping you asks to see the first failure.

## Stopping

**Stop** (bottom right) ends a run within a few seconds and frees the computer. Scripts and
recordings already finished are kept and reused next time. See *Runs and stopping*.

## Getting help: Report a problem

The window that explains a problem has these buttons:

- **Common fixes** opens this page.
- **Technical details** shows the technical description. **Copy details** copies it, to
  paste into an email to whoever is helping you.
- **Open the run log** shows every message the run wrote.
- **Report a problem…** (also in the Help menu) saves one zip file with the app's logs, to
  attach to an email. Nothing is sent until you send it.

The zip leaves out your scripts, recordings, and transcripts. It hides your API keys, your
Windows user name, and the text in each job's settings (topic, notes, words, sources). A
job's or a file's name, or a required word, can still appear in a log or an error message,
so look through the zip before sending it.

## For the curious: where the logs are

Each run's log is in the job's *logs* folder, with the time on every line. The app's own log
(when runs started and ended, and every problem the app showed you), the voice engines'
logs, and the installing logs (*install.log* from the installer, *setup.log* from the Set up
page) are in the *logs* folder of the app's data folder. **Report a problem…** collects them
for you.

Logs clear themselves: anything older than 120 days is removed when the app starts. Your
scripts, recordings, and grades are never touched.
