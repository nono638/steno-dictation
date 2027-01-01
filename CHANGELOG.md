# Changelog

All notable changes, newest first. The format follows [Keep a Changelog](https://keepachangelog.com/).

## Unreleased

## 0.19.0 (2027-01-01)

### Changed
- A word to avoid now also rules out hyphenated words that contain it: avoiding "knife" also
  rules out "knife-wielding". A required word still has to appear by itself.
- Questions about replacing or deleting files, or renting a GPU, answer No (or Cancel) when Enter or Space
  is pressed, so a second press of the key that opened them can't agree by accident.
- Closing the app during an install or a download asks first.

### Fixed
**A safety check of the whole window** (fast clicks and key presses, and using the app while it's busy):
- Opening a job file from Explorer while the app was asking something put the new job under the question:
  the answer then renamed, overwrote, or recorded the wrong job, and in one case the app closed without a
  word. The new job now waits until nothing is open.
- A double-click no longer presses two buttons: on a trash button it deleted the next row too, on Install
  it started and cancelled the install, and on Next it could press the next page's button.
- Pressing Make on a slow or blocked network froze the window for up to 24 seconds. It now says what it's
  checking, and can be cancelled.
- Closing the app during a run left a frozen window for up to 16 seconds. The window goes
  away at once now. Started again meanwhile, the app opens as soon as the old copy has finished (before,
  nothing opened at all).
- Typing was slow with a long pasted source (a second or more for each letter) or dozens of recordings.
- Track progress and Play recordings took seconds, or minutes, to open with a hundred or more rows.
- Long transcripts and PDFs froze the window while they were read and graded. Files that can't be a
  transcript are refused, with the reason.
- One damaged or locked file of a recording kept the app from starting.
- A script whose file another program had locked could be saved over with a different script.
- Review's list stopped answering if the job was saved by itself during "Discard your changes?".
- "Don't save" didn't count if the job was saved by itself while the question was open.
- A grade could be saved with the wrong score if its recording was made again during "How are you feeling?".
- Changing the theme several times quickly froze the window for seconds.
- An error that kept repeating opened a new window every time.
- After the disk was full once, no run could start until the app was restarted.
- Job files with absurdly large numbers froze the app.
- A repeat number (seed) too long for the writer now gets a clear message (at most 18 digits).
- A word-conflict warning could appear for words already removed, or for the last job.
- Set up: "Check again" didn't check again, and Cancel couldn't stop a writer's download that had stalled.
- Set up: an install whose result couldn't be saved left its row stuck. It says why now, and can be tried
  again.
- Rent a GPU: Enter in the key box opened a web page instead of checking the key.
- Settings: moving the jobs folder after a move that was cut short was refused. It carries on now, and
  keeps any file it doesn't recognise.
- Closing the app during a writer's download could end in a Windows error.

**A check of every part of the program** (about 29,000 small deliberate mistakes put into the code, to
see which ones the tests miss; looking into those turned up these):

*Grading*
- Right answers that counted as errors: ordinals and fractions ("3rd" for "third"), "a hundred" for 100,
  decimals ("three point five"), "two and a half", decades ("the eighties"), numbers said one digit at a
  time (911, phone numbers), long numbers in words, and an "and" inside a number ("two hundred and five").
- A name said aloud next to the same speaker's label ("Ready, Mr. Harris?" before "MR. HARRIS:") could be taken for
  the label: even a perfect copy could get errors. A label with its colon missing, or left out,
  costs what it should now.
- A space inside "$ 5", "10 %", or "p. m." could cost an error under some rules of your own choice.
- A decimal point could count as a period, and words in single quotes as different words.
- Time stamps in the margin past 1:00 or with AM and PM, and the page number on a short last page, were
  read as words. A line said three times could be taken for a page heading and dropped.
- Word files: text that was hidden, moved away, or in a table inside a table could be read twice or
  when it shouldn't be. RTF: accented letters and curly quotes came out wrong from some programs, and a
  plain text file named .rtf lost its line breaks.
- A damaged or password-locked Word or PDF file gets a plain message.

*Writing scripts*
- A script shortened to length could end on a question with no answer.
- Questions and answers the writer had numbered or put in a bulleted list were lost, and `*stars*`
  around a word stayed in the script.
- "BY MR. ..." before "No questions", and a witness with no name, were handled wrongly.
- Web pages that don't use the usual character set came out with "�" in them. Damaged files, empty pages, and
  mistyped addresses get a plain message.
- More of the brief failures of the writer (Ollama) are tried again.
- RTF files as source material: an emoji or a Mac's letters stopped the run, and plain text named .rtf
  lost its line breaks.

*Recordings and videos*
- `steno take`: an MP3 or video that was open in another program when its recording was made again stayed
  the old one. It's replaced the next time.
- Two recording folders sharing one MP3 and video (a copy made by hand): when the recording in one was
  made again under a new name, the files the other still used were deleted.
- A disk that filled up could leave a good file cut short.
- "1:60.0" is now "2:00.0" in lengths.
- "Try again by itself" switched off didn't count for recordings with a video.
- The speech check counted many numbers that were read perfectly ("50%", "3.5", "$1,250", "8:30 a.m.") as
  wrong words, so reports said the voice was heard less well than it was.
- A repeat number (seed) below zero made every recording fail, after the scripts were written.
- Checks before a run: they counted the voices' download at twice its size, and warned that the graphics
  card was busy when it wasn't going to be used. The downloads and the recordings now have to fit on the
  disk together, and a slow connection is no longer called offline.

*Rented GPUs*
- The cost shown was sometimes too low: recordings that failed or finished between two looks, that
  were forgotten while the computer was asleep, or that were cancelled at the end weren't all counted.
- Cancelling is tried again after a dropped connection, and one leftover that can't be put right no
  longer keeps the others from being switched off.
- A speech check that failed partway was paid for twice.
- An antivirus or another program holding the app's own files for a moment no longer stops a run, or loses
  a result that was just paid for.
- Work that RunPod doesn't end at its time limit is cancelled after two minutes, not an hour, and counted whole.

*The window*
- Quick start could replace a set of recordings whose name started with "quick" without asking.
- More questions that delete, replace, or close something now answer No when Enter is pressed: making
  recordings again from Quick start, closing the app during a run, a changed script, resetting the panels, and removing what's on RunPod.
- Settings: after moving the jobs folder, files that couldn't be copied were called leftovers
  that are safe to delete. They're named now, and it says to copy them first.
- Cancelling a move of the jobs folder could fail on a read-only or open file.
- Opening a recording's file or summary that's gone gives a message.
- Starting the app twice while the old copy was still closing opened two windows after 30 seconds.
- A job double-clicked in Explorer while the app asked about unsaved changes on closing was forgotten. It opens now.
- Two tags that swap names, saved again after a failed save, were swapped back on some results.
- A required word's count left blank showed nothing while the job kept the old number.
- View → Theme shows the theme chosen in Settings.
- Set up says the right thing about the pictures' size, and shows only what's needed with a rented GPU.
- A job with an API key pasted into its text isn't saved until the key is taken out. It was saved, in a file
  people share, and the app then refused to open it.
- A move of the jobs folder that was cut short goes on from there, whatever the folder's name.
- Uninstalling keeps files that a cut-short move of the jobs folder had set aside.
- A report of a problem could contain the name of your Windows user folder.

*The command line*
- `steno generate` without `--out` replaced the last script, and with a folder for `--out` lost the script.
- `steno generate` finds out that its file can't be written before the writing, not after, and then
  the script isn't lost.
- `steno batch` saves whole paths with its recordings, so that job opens from anywhere. Job files saved as
  UTF-16 or in older Windows text open too.
- "Https://" with a capital is a web address, not text to write about.
- An option given twice (`--set`, `--voices`) kept only the last one.
- `steno video --out` was ignored, and `steno generate --include` didn't split words at commas.
- Speeds and percentages that make no sense, missing files, and an `--out` that can't be used are refused
  with the reason, before anything is made.

## 0.18.0 (2026-12-31)

### Added
**The command line does everything the window does** ([how](docs/cli.md)):
- `steno make`: from a topic, a source, or your own script to finished recordings, in one command.
  Several speeds or scripts at once, any job setting by name (`--set`), `--dry-run`, and
  `--save-job`. The same command again makes only what's missing.
- Each step by itself: `steno check` (the speech check), `pictures`, `mp3`, and `youtube`, besides
  `generate`, `take`, and `video`. They take a recording's folder, its MP3, or a job's name.
- `steno list` (what's been made), `steno ideas` (ready-made topics), and `steno settings` (every
  job setting).
- `steno setup` says what's installed and what's missing, and installs it.
- `steno grade auto` finds the recording a transcript was written from; `--html` and `--json`.
- `steno progress`: filters, and show, edit, export, and delete.
- `steno take`: `--introductions`, `--video`, and `--pictures`. `steno batch`: `--set` and `--dry-run`.

### Changed
- `steno batch` stops if the job's folder already has scripts about another topic, instead of recording
  those. If they were written with other settings, it says so. `--regenerate` writes them again.
- `steno batch` and `make` don't start in a folder that has your own files in it.
- `steno take` doesn't start while another run is using the graphics card.

### Fixed
- A Word, RTF, or PDF file given as a script was read aloud with its codes. It's refused now, and the
  message says to save it as plain text.
- `steno batch` put the price of a rented GPU too low for recordings over five minutes.
- `steno take` lost the whole recording if the speech check couldn't run (offline, for example). It's
  saved first now.
- `steno take` gave a person in a script from `steno generate` a voice of the wrong gender when the
  script's text didn't say which it was.
- `steno` commands failed when their output went to a file or another program and had letters like
  ł in it.
- A recording saved with `steno take --out` straight into the jobs folder came apart the next time
  the app started.
- Grade transcript, with one script recorded at several speeds: the recording it finds is the one that
  ends where your transcript does, not the newest.
- With only a RunPod key, the app didn't say that there's no script writer yet.
- A cloud writer without a key stopped the run after it had started. The check before a run says so now.
- The cost of a rented GPU was guessed too low for recordings of a whole script longer than five minutes.
- Set up blamed the script writer when its download was interrupted. It says what happened now.
- Scripts: when the writer put several speakers on one line ("A. No. Q. Why not?", or an objection inside a
  question), one voice read them all, labels included. Labels on lines of their own lost their words.
- Scripts: a heading the writer added was read aloud, or stopped a literary script from being made.
- A person named St. Clair or St. John was read by the wrong voice.
- Words to use or avoid weren't found before a dash typed "--", in 'single quotes', or in "the drivers' cars".
- A shortened script could stop in the middle of a sentence if its lines were broken by hand.
- "García" counted as two words when counting actual words.
- Saved web pages in older character sets reached the writer with broken letters.
- MP3s and videos could come out cut short, with no error, when a `steno` command was run by another
  program or had something typed at it.
- Rented GPU: a speech check that hung was tried, and paid for, again on every recording. One failure now
  skips the rest. A check that failed partway goes on where it stopped instead of starting over.
- Pictures: after a Stop, or an edit of their descriptions, the next run wrote the descriptions again but
  kept the pictures already drawn, so people and places could change partway through a video.
- Pictures: after the picture engine had to restart, each picture took much longer.
- Grade transcript: some RTF files with hidden steno notes lost the text after them, which counted as errors.
- Grade transcript: opening an empty file wiped the transcript you had there. It says so now, and Undo
  brings back what a file replaced.
- Renaming a script set took two Undos, and after the first the job didn't work.
- Record this script did nothing during a run. The button is off then.
- A tag like "Q&A" was shown as "QA".
- An older recording made from a Word or RTF file kept its job from working.
- Setup waits for a running `steno` command too, and `steno` doesn't start while Setup isn't finished.
- `steno make` and `batch` rent a GPU by themselves (after asking) in a copy set up for rented GPUs only,
  and `take` and `check` say why they can't work there. Once everything is made, nothing is asked.
- `steno make` says so when it couldn't stop the rented GPU's work.
- `steno video --out` works with a folder, or a name without `.mp4`.

## 0.17.0 (2026-12-24)

### Changed
- Help → Rented GPUs: times and costs from two real recordings.
- Setup compares what you picked with your free disk space, and tells you before it downloads.
- On Windows 10 before version 22H2, Setup says that Ollama can't run there instead of failing to
  install it.
- The installation page explains Windows 11's Smart App Control.
- Setup and Help give Ollama's real download size (about 2 GB). Setup's disk check counts it, and
  Setup deletes Ollama's installer once it has run.
- Help and the website's questions page say what a rented GPU gets: the script's text, the voice
  samples, and the finished sound. Some pages said recordings never leave your computer.

### Fixed
**On a new or locked-down Windows PC:**
- Renting a GPU failed on a new computer, because Windows didn't have RunPod's certificate yet.
- Downloads, the update check, and web sources work where antivirus or a company network inspects
  secure connections, and a certificate problem is called that, not "check your internet".
- Recordings no longer fail when your Windows user name has letters outside English (José, 山田).
- The app no longer loses its look (plain gray buttons, no icons in boxes) when your Windows user name
  has an accent, an apostrophe, or "&" (José, O'Brien).
- With rented GPUs, the app works without the Microsoft Visual C++ Runtime, so without
  administrator rights.
- The app no longer says Ollama isn't running on networks with a proxy.
- Setup tries a failed download once more by itself, copes better with slow networks, and tells a
  missing Windows component from files that antivirus blocked.
- Set up counts a voice engine as installed only after checking that it starts.
- When a computer without a graphics card runs out of memory while loading the voices, the app says so,
  instead of talking about the graphics card.

**Rented GPUs:**
- If your recordings are already made, you can make their videos and MP3s when the monthly limit is
  reached, your RunPod credit is used up, or you're offline. The app warns instead of refusing.
- The app checks your credit and monthly limit before it sets anything up on RunPod, and after every
  run makes sure no work is left there.
- When you stop a run, what you spent now includes the time the GPU waits before it turns off.
- A RunPod key that was copied incompletely now says so, instead of "RunPod is busy".

**Scripts:**
- In four-voice Q&A, cross-examination is read by the right attorney more often: the app understands
  "That's all I have, Your Honor", the judge's "Ms. Okafor, you may cross-examine", and headings like
  "CROSS-EXAMINATION BY MS. OKAFOR".
- Words to include or avoid are found whichever way the apostrophe is written (driver's, driver’s), and
  can be written like "Dr. Bell", "St. Louis", or "U.S. attorney".
- An attorney called "Harris Jr." in your topic is Mr. Harris, not "Mr. Jr", and a stray "Q." is no
  longer read aloud when the writer puts an attorney's name before the question.
- Recording names and YouTube titles keep accents and abbreviations: "Café Fire", not "Caf Fire".
- Duplicating a set of scripts gives the copy a name of its own ("qa-copy"), so recordings no longer
  get mixed up when you open the job again. If an older job has two sets whose names clash, the app
  asks you to rename one.

**In the app:**
- The computer no longer goes to sleep by itself while the app writes, records, or downloads. The
  screen can still turn off. If it does sleep, the run goes on when it wakes.
- The window fits small screens and large text sizes: the bar at the bottom is no longer behind the
  taskbar, the steps on the left scroll, and a window last used on another screen comes back where
  you can see it. On a narrow screen the Tips panel starts closed (View → Tips for this page).
- If a recording can't be played, the app says why: no speakers, a missing file, or an "N" edition of
  Windows without its media features. Plugging in headphones switches the sound to them.
- During a run, the current step's name is readable and the computer readings aren't cut off.
- Report a problem offers your real Desktop when OneDrive has moved it.
- Play recordings: click anywhere on the timeline to jump there; the arrow keys move 5 seconds, Page Up
  and Page Down 15. A recording stops when a search leaves nothing selected (it played on with no way
  to stop it).
- Set up: while one download runs, the other Install buttons wait and say why. They did nothing.
- The Details button no longer shows the last run's problems during a new run.
- One Undo takes back everything Quick start changed.
- Tags renamed or added in Track progress show up right away in Grade transcript.
- Clicking in and out of a box without changing it no longer marks the job as unsaved.
- In a script you typed or pasted, a label on a line of its own ("A." or "THE COURT:", with the words
  on the next line) is no longer read aloud. The same goes for "BY MR. HARRIS" without its colon.
- Videos can be made when a folder's name has a percent sign in it, such as "50%done".
- The report of a one-sentence recording no longer says its pauses didn't fit when they did.

## 0.16.0 (2026-12-24)

### Added
- **Names come from a list in the app**, picked at random before the script is written: about 315
  made-up names, so the witness isn't called Vance every time. Q&A scripts longer than a minute or two also
  mention somebody from history (Karl Marx, Abraham Lincoln) in passing, for your dictionary.
  Names in your own topic are kept.
- **Opposing counsel can question the witness** in four-voice Q&A, with their own *BY MS. OKAFOR:*
  line and then Q. and A.
- Grading: a box for **Bylines and attorney names**. Not ticked, *BY PLAINTIFF'S COUNSEL:* for *BY
  MR. JONES:* isn't an error. (`steno grade --any-attorney-name`)

### Changed
- *BY PLAINTIFF'S COUNSEL:* and the like are read as a speaker line, so a different byline is one
  error at most, not one for each word.
- The exported spreadsheet has a column for each of the 288 combinations of rules (it was 192).

### Fixed
- Some Q&A scripts showed the attorney's name (*MR. STERLING:*) on every question instead of *Q.*
- When the script writer misspelled a speaker's name, that line was left out, and two answers could
  run together.
- A recording switched to your own script file no longer keeps the old case's name, title, and
  introductions. One switched from a draft to "a new script" gets a new one, not the old text.
- Source material: pasted text that starts with a web address is used as text; files saved by
  Notepad or older Windows programs are read correctly; tables in Word files are included; an empty
  file is refused with an explanation; copied wording is noticed with curly apostrophes too.
- Script writing: a lettered heading in a jury charge no longer stops the run, a rewritten sentence
  keeps a number it starts with (*10:45*), and a script never ends on an objection with no answer.
- Required and forbidden words with an initial or a title (*Susan B. Anthony*, *Dr. Bell*) are found.
- The narrator has their own voice and introduces themselves as the narrator. Videos no longer
  count the witness as two voices.
- Ollama on another computer works without typing http:// in its address.
- Rented GPU: a run that goes past the end of a month counts towards the new month's limit too.
  Cancel while a RunPod key is being checked no longer saves it.
- A new key pasted into keys.env replaces the one saved before. It used to be ignored.
- Problem reports no longer include the speaker names you picked voices for.
- Track progress and the exported spreadsheet agree about results saved by an earlier version.
- Set up: when an install or download stops, its row keeps saying why, with a Try again button. A
  script writer's download can be cancelled during a run.
- Renaming a script set no longer changes recordings of another set with a similar name (*qa* and
  *qa-2*), and a script with a no-break space no longer counts as edited.
- Editing a saved result's tags or note no longer rounds its speed (187.5 WPM stays 187.5).
- Help said rewritten scripts can't be recovered. They're kept in the job's *earlier-scripts* folder.

## 0.15.0 (2026-12-24)

### Added
- **The app tells you when there's a new version.** About twice a week, while it's open, it asks
  GitHub for the newest version number, and shows an "Update available" button at the right end
  of the menu bar if yours is older. Clicking it offers the download page. Nothing is installed by
  itself, and Settings → Updates turns the check off.
- **Grade transcript finds the recording.** Paste a transcript and it's matched to the recording
  it was written from, even with half its words wrong. If that isn't the one that was picked, a
  message says so, with a button to go back. The result always says what it was checked against.
- **Three grades at once**: Certification exam, Balanced, and Most lenient. Click one to see its
  errors marked. Ticking or unticking a rule changes the score and the marks at once, as a fourth
  grade, My rules.
- A new rule: whether words joined or split (*everyday* for *every day*) count.
- Save this grade instead: change which grade a saved result keeps.
- Track progress: **Score** shows every result graded the same way, and a Graded as column says
  which grade you saved.
- `steno grade`: `--preset balanced` and `--splits-either-way`; it prints all three grades.
- Drop a transcript's file on the box to open it. Play recordings has **Copy answer key**.

### Changed
- "Like a certification exam" is now Certification exam, and "Words only" is Most lenient (it no
  longer counts joined or split words).
- How a transcript is laid out never counts: line breaks, spacing, and how speaker names are
  written.
- The exported spreadsheet has readable headings, the three grades, and the accuracy under every
  combination of rules (192). It no longer shows your Windows user name.

### Fixed
- **A transcript could be graded against another job's recording** (a new recording's transcript
  got 3%): the list kept a recording the app had picked before the new one was made. Only this
  job's recordings are picked for you now, the newest first.
- The mouse wheel no longer changes a drop-down list or a number when you scroll a page.
- Changing the transcript, the recording, or a rule after grading left the old score on screen.
- Dropping a file on the transcript box put its address in as text.
- A blank transcript could score above 0%.
- A looser rule could give a lower score than a stricter one. All rules now come from one
  comparison, so unticking a rule never adds errors.
- Some mistakes cost too much: a line left out or written twice, a wrong number written another
  way, and stopping in mid-sentence.
- Page numbers, page headings, and automatic list numbers from a CAT or word processor file no
  longer count as added words.
- Spaces inside initials (*J. P.* for *J.P.*) counted as wrong words, and so did the examiner's
  name written on the question's line (*Q. (BY MR. HARRIS) Where…*).
- Going back to your own answer key file after the app switched recordings did nothing.
- Picking a tag on Grade transcript could undo tags set in Track progress.
- Help → About, the update check, and problem reports could show an older version number than the
  app's own when it runs from its source folder.
- A pass mark other than 95% saved the result as "Custom".
- Track progress says when a result couldn't be deleted or changed, and a large export no longer
  freezes the window.

## 0.14.0 (2026-12-23)

### Added
- **Recordings on a rented GPU (RunPod) are switched on.** The program that runs there is
  published, and a first real recording was made with it: a minute and a half at 200 WPM took
  7 minutes and about 4 cents. The estimates before a run, the help, and the website use that
  measurement now.
- The website, with the three ways to make recordings.

### Changed
- **A computer without an NVIDIA graphics card can make recordings.** The app used to refuse; now
  it warns that it can take hours and may fail, and lets you go on. In our one test, on a fast
  computer, a 4-minute recording took 18 minutes on the processor.
- Without an NVIDIA card, the check before a run also says when the script writer will be slow or
  the computer has little memory, and running low on memory makes the app record fewer lines at a
  time.
- When you write a script again, the old one is kept under Earlier scripts.
- Renaming a job says that files already made stay in the folder with the old name.
- Set up and the guide agree on disk space (40 GB, or 80 GB with pictures), and the guide names the
  script writer the app really picks for your graphics card.

### Fixed
- Rented GPUs, found on the first real runs: the program on the GPU crashed as it started; a run
  right after a failed one stopped with a message about account limits; a key that may not send
  work, or can't read the account's credit one way, was called a bad key; `steno batch` showed
  a programmer's error instead of the message.
- Rent a GPU: small print under step 5 was cut off in some window sizes.
- A plain Q. and A. script (no "BY MR. ...:" line) introduced its lawyer as "I'm Q, the
  examining attorney." It says "I'm the examining attorney." now.
- When the dictionary couldn't be read, the required and forbidden word boxes looked their
  words up again and again in the background, logging a warning each time. They try again
  when the words change now.
- Check for updates read a test version such as 0.13.0-beta2 as 0.13.2. A test version now
  comes before its release.
- Rented GPUs: a job RunPod kept running past its time limit was taken off the list of open
  jobs even when cancelling it didn't get through. It stays listed now, and closing the app or
  the next start tries again (for up to a day).
- Pillow, which videos need, is now a declared dependency (it used to come in through another
  package).
- **Your work:** moving your jobs to another folder could delete a grade, script, or job saved while
  the files were being copied. Nothing else can be used during the move now, and the app closes
  when it's done.
- **Installing a new version** keeps how you set the app up. On a computer without an NVIDIA card it
  could remove the parts that make recordings.
- **Uninstalling** with "also delete" really removes your saved API keys now.
- Setup no longer says that recording on RunPod is still to come, and no longer waits forever if one
  of its optional downloads crashes.
- **Scripts**, above all from smaller writers, had questions without answers and piled-up
  objections, because repeated lines were taken out one by one. Whole exchanges go now, the writer
  gets more chances to reach the length you asked for, and the app says when a script is short.
- A writer whose reply is cut off no longer ends the whole run when there's something to keep.
- A recording set to "(a new script)" reused its script from an earlier session even after the topic
  or settings changed.
- Speaker labels like MS. VAN DYKE:, MR. McCARTHY:, or THE COURT REPORTER: get their own voice. They
  were read aloud by whoever spoke before.
- Picking a voice for one person could give a second person the same voice.
- A line the voice engine returned as silence is recorded again, and a recording the speech check
  can't hear at all gets a warning.
- A short first or last word next to a pause (the "No" in "No, I did not.") could be cut off.
- Making a recording again while its old video is open in a player, or opening Play recordings during
  a run, could stop the run and lose the new recording.
- The timer in videos longer than an hour started over at 00:00.
- Rented GPUs: a run failed if the computer slept for a few minutes. It goes on now, and Windows
  doesn't go to sleep by itself while the rented GPU works.
- Rented GPUs: the estimated cost and the monthly limit now include starting a GPU again between
  recordings, the price of faster GPUs when the app switches to them, and work sent twice because
  the connection dropped. `steno batch` uses the limit as soon as you change it in the app.
- Rent a GPU said "Nothing is rented right now" when your key can't show that.
- Closing a Compare panel with unsaved script edits asks first; it used to drop them.
- Grading accepts "7:00 a.m." for "seven a.m." when numbers may be written either way.
- Swapping two tags' names in Manage tags merged them on every saved result.
- Answer keys and scripts saved by older Windows programs open normally.
- One damaged saved grade can't stop the app from starting, and a job file with mistakes from editing
  it by hand opens, saying what was left out.
- Words to include or avoid can have accents or be abbreviations (fiancé, a.m.).
- The app finds Ollama when OLLAMA_HOST is set without a port.
- Check for updates no longer blames your internet connection when nothing newer is published.
- `steno` commands say what went wrong in plain words; the details go to `cli.log`.

## 0.13.0 (2026-12-17)

### Added
- **Recordings on a rented GPU (RunPod)**, built but **not switched on yet**: the program it runs
  on RunPod has to be published first, and until then the app says so in step 5 and before a run.
  Step 5, Generate audio/video, gets **Where: On this computer / On a rented GPU**, with a
  rough cost. The voices and the pace check run there; scripts are still written by Claude,
  ChatGPT, or Gemma on this computer. What keeps it from costing more than it should: the app
  asks before it rents, checks the monthly limit before every piece of work and gives the work no
  more time than the money left pays for, keeps a record of what it spent (Rent a GPU, the run
  bar, and the job's summary show it), keeps no GPU ready, and cancels its work when a run is
  stopped or fails, or at the next start after a crash. A stopped run picks up where it was
  without paying twice. `steno batch --compute runpod` does the same from the command line, and
  needs a yes (`--yes`).
- **Ready-made topics**: about 200 ideas, mostly funny, unusual cases (a llama at a wedding,
  a slip in a cheese museum, a yo-yo patent) and a few classic exam topics, for Q&A, jury
  charges, and literary readings. Topic and Quick start have **Surprise me** (a random one of
  the job's type; Edit → Undo brings back what you had) and **Browse ideas…** (search, Fun or
  Classic, type).

### Changed
- **A recording's speed follows its script**: on Pick voices & speed, a recording reads at the
  speed its script was written for. **Unlock** sets another speed, with a warning when that
  changes the length by more than 10%. Write script shows how many words the minutes and speed
  you picked ask for.
- **The steps say what you do there**: 1 Pick a topic, 2 Write script, 3 Review script,
  4 Pick voices & speed, 5 Generate audio/video, 6 Play recordings, 7 Grade transcript,
  8 Track progress (were Topic, Write, Review, Voices & speed, Make, Library, Grade,
  Progress). Help, tips, and messages use the new names, and the sidebar is a little wider
  so they fit.
- **Rent a GPU has its own page**, at the top of the sidebar (was a card in Settings). It
  says in plain words what renting from RunPod is, how long a dictation usually takes, that
  it's paid from your own RunPod credit (with a button to RunPod's pricing page), what turns
  itself off and what doesn't, then five numbered steps and the status at a glance. Settings,
  Set up, and the RunPod-only notes point to it.

## 0.12.0 (2026-11-22)

### Added
- **A place for API keys, made by Setup**: `%APPDATA%\steno-dictation\keys.env`, a starter
  file with the steps written inside (never replaced, and left alone on uninstall).
  Settings → Cloud script writers shows its full path and has **Open the keys folder**; Help
  explains it. A key can go there with its name (`ANTHROPIC_API_KEY=...`) or on its own.

## 0.11.0 (2026-11-22)

### Fixed
- **Claude script writing works again.** Requests sent a temperature (current Claude models
  refuse it) and forced a tool reply (refused too). Claude now gets structured replies through
  its JSON output format, extra room for its thinking, and a plain message when it declines a
  topic.
- **ChatGPT's default is GPT-6.1 Terra.** GPT-5 mini shuts down on 2026-12-11.
- **Grading: a perfect transcript no longer loses points for how it was saved.**
  - All capitals: "12TH" and "2ND" were read as two words, and a wrapped line starting with
    "A" (the word) was taken for an answer.
  - Numbers written either way: "five hundred thousand", "$2 million" / "two million
    dollars", "twelve dollars and fifty cents", "three point five", "9 o'clock" / "9:00".
  - CAT exports: line numbers on lines of their own, page numbers, realtime timecodes,
    "No." at the end of a line before its number.
  - Unicode written differently: "…", soft and non-breaking hyphens, accents typed as two
    characters, ligatures, zero-width spaces.
  - Word files: tables, tracked insertions (deletions left out), content controls, and
    fields were left out; an empty Word file now says so.
  - RTF files: hidden text and tracked deletions were read as words; table cells broke line
    numbers.
  - A text file with one stray Windows character no longer garbles every other one.
- **Grading: scoring fixes.**
  - Takes longer than about 6,000 words were matched a different way, which could pair a
    repeated passage with the wrong copy and report thousands of false errors. Long takes now
    use the same matching as short ones (about a second for an hour's take).
  - A word dropped in one sentence or turn and added in another (dropped in the question,
    added in the answer) is two errors, not one word out of order.
  - "Alright" for "all right" is one error (joined), not two.
  - Ordinal or cardinal in a date is excused on either side of the month ("the 14th of
    October", "October the 14th").
  - The score never shows 95.0% for an attempt that didn't pass: percentages round down.
  - A dropped first word of a sentence is marked where that sentence starts, not before the
    previous sentence's period.
  - A student who stopped early is no longer told they may have picked the wrong answer key.

## 0.10.0 (2026-11-22)

### Fixed
- **Setup now finds the graphics card.** 0.9.0 looked in the wrong Windows folder, said there
  was no NVIDIA card, and locked the choice to RunPod. The choices are never locked now: if
  Setup misses a card, you can still pick this computer.
- The note about RunPod on Setup's first page was hidden; it shows now.
- A silent install (/VERYSILENT) downloads only the app's libraries, not the optional parts.

## 0.9.0 (2026-11-21)

### Added
- **Setup asks how you'll use the app**: on this computer (it shows your graphics card and
  its memory), on rented cloud GPUs (RunPod) only, or both. RunPod only skips the graphics
  card libraries, a much smaller download.
- **Setup lists each download with its size, and you pick**: Ollama, the script writer
  (Gemma 4 in four sizes, with the one that suits your graphics card marked), the voices, and
  pictures. What you need is ticked; pictures aren't. Anything already on the computer is
  skipped, and anything left out can be downloaded later from Set up.
- **"Missing" notices** on Write and Voices & speed say what's not there yet, with a button
  to get it and Learn more.
- **Set up lets you pick the writer's size**, and a RunPod-only copy can add graphics card
  support later.

### Changed
- **Writer suggestions follow our tests on real graphics cards**: Gemma 4 26B (compressed)
  for 16 GB cards, E4B for 8 to 12 GB, the full 26B for 24 GB and up.

## 0.8.0 (2026-11-21)

### Added
- **A warning when the writer doesn't fit in the graphics card.** If much of the writing
  model has spilled into the computer's memory (so scripts are written slowly), the run says
  so and suggests a smaller writer.

## 0.7.0 (2026-11-17)

### Added
- **Rented cloud GPUs (RunPod)** in Settings: connect a RunPod account with a short
  walkthrough, see your credit, and pick the GPU and a monthly limit, or press **Use sensible
  defaults**. **Remove everything this app made on RunPod** cleans up. New Help topic. Writing
  scripts and making recordings on the rented GPU come next.

### Changed
- **API keys are now kept in Windows Credential Manager**, encrypted by Windows for your
  sign-in, instead of a plain text file. Keys saved by earlier versions move there by
  themselves the first time they're used, and are erased from the old file.

## 0.6.0 (2026-11-17)

### Changed
- **Q&A scripts keep question and answer in turn.** Two questions (or two answers) in a row
  are joined into one, as in a real transcript, and a stray "Q." before the judge's or an
  attorney's name is removed. The writer is also told the rule.
- **Plainer words on every screen.** The app no longer expects you to know its technical
  terms. A few examples: the Library says **On pace, within 3%** or **Off pace** instead of
  Pass and Fail, and **⚠ check 1 spot** where a voice may have skipped words; a run that
  fails says **Didn't finish**; drafts are called scripts; the readings at the bottom say
  Processor, Memory, and Graphics card.
- **"Learn more" links and "?" buttons.** The screens are shorter, and the explanation is one
  click away: each link opens the part of Help that answers it (what Set up downloads, how
  speed is counted, what the Library's checks mean, how the writer uses sources, how grading
  works, and more). Hover text says the short version.
- **The run bar says where it is**: *Step 2 of 3 · Recording the voices*, with the steps of
  the run listed (Scripts › Voices › Pace check › Pictures › Videos) and the time left in
  the step. Its buttons are now **Computer** and **Run log**, and the computer's readings
  show only during a run.
- **Pages put the common things first.** Voices & speed starts with **Recordings**, and the
  voice engine is behind **More options**. Settings starts with Appearance, Sounds, and
  Grading, and keeps cloud writers, this computer, and the job file under **Advanced**.
  Set up has everything needed in one list, with only pictures under Optional.
- **Friendlier names**: Topic's first card is **What it's about**; the writer list offers
  **Automatic (the best writer on this computer)**; Random seed is **Repeat number (seed)**;
  Licensing is **Commercial use**; Set up's rows are **Voice engine** and **Voice data**;
  Kind is **Type**; the Library's buttons are **Pace report** and **Files**; Progress has
  **Open marked-up copy**.
- **Problems are easier to act on.** The problem window has a **Common fixes** button that
  opens Troubleshooting, and **Technical details** for whoever is helping you. Messages
  point you to Set up instead of asking you to type a command.
- **The recording report and job summary are in plain words**: speed asked for, speed
  reached, the pace check for every 30 seconds, how many of the words the app heard, and
  the pauses.
- **Help is rewritten to match.** Each topic answers its question in plain words first, with
  a "For the curious" section underneath. Troubleshooting covers the graphics card and the
  usual reasons a run doesn't finish; the Glossary explains how speed is counted and what
  the Library's checks mean.

### Added
- **The app tries again by itself** when a step fails for a passing reason, so a brief
  hiccup doesn't stop your recordings:
  - a voice engine that stops or goes quiet is started again (up to 2 times);
  - a line that comes out silent is recorded again, and a line cut short is recorded once
    more and the better one kept;
  - a garbled or far-too-short reply from the writer is asked for again;
  - a web page used as source material is fetched up to 3 times;
  - the MP3 and video steps and the speech check are tried once more;
  - Set up's downloads carry on after a dropped connection (up to 4 tries).
- **Fallbacks instead of failures**: a video whose pictures can't be made gets a title card;
  if the MP3 can't be made the recording is kept and the next run makes it; if the speech
  check can't run, the recording is kept and the run finishes with a note.
- **Settings → Advanced → Try again automatically when a step fails (recommended)**, for
  the rare case where someone helping you needs to see the first failure.
- **Help → How the app works**, for the curious: the steps of a run, why the speed is exact,
  what runs on this computer and what goes online, and why recordings need an NVIDIA
  graphics card.

## 0.5.0 (2026-11-11)

### Fixed
- **Report a problem no longer includes your words.** The zip said it left out your sources, but
  it held each run's job settings, with your topic, notes, required words, and pasted source text.
  Those are now hidden and only numbers and choices remain. Run logs no longer name your sources
  or the case, and your Windows user name is replaced. A job's or a file's name, or a required
  word, can still appear in a log or an error message, so the zip now says so and asks you to look
  through it before sending.
- **Report a problem finds the run that failed**, even after you've opened another job.
- **Stopping a run during the speech check** can no longer leave a cut-off recording that later
  runs reuse.
- **Stopping a run while it describes the pictures' scenes** now frees the script writer's memory.
- **A full disk or an unwritable log folder** no longer hides the real error or stops a recording.
- **Set up** no longer stays stuck when antivirus or a missing file stops an install from starting.
- **A cloud writer's "too many requests"** now gets a plain message.
- **Run → Write scripts and Make recordings (F5, F6)** no longer stay grey after you fill in the
  topic of a new job.
- **Grade** saves a result under the recording you graded against, even if you pick another one
  before pressing Save, and starts on this job's newest recording.
- **Quick start** with a new topic writes a new script instead of reusing the last one, shows a
  topic changed in step 1, and asks before replacing a job's own plans.
- **A copied job folder, an example opened twice, or a rename to a taken name** can no longer
  save over another job's settings.
- **A value still being typed** (seed, Variety, a set's name, a word's count) is kept when you
  save, close, or remove a row, and goes to the right row.
- **Opening another job** asks about script edits that aren't saved, in Compare panels too;
  a script that can't be saved says so, and the run doesn't start without it.
- **Renaming a tag** keeps it on the result you're looking at.
- **Step 1's warnings** no longer carry over to a new job.
- **The Library** keeps playing through a refresh, and lets go of the audio when a run starts
  (Windows wouldn't let the run replace a recording that was playing).
- **"Make them again"** asks first and is unticked after the run starts; **Rewrite** stays
  ticked if the run didn't start.
- **Set up**: an install's Cancel works during a run.
- **Progress**: export, tags, and Discard say what went wrong (a CSV open in Excel, say)
  instead of the crash message.
- **Saving files** waits out OneDrive, antivirus, or the search indexer holding a file for a
  moment.
- **Before a run**: a proxy network no longer counts as offline; Rewrite checks the script
  writer is ready; a half-finished model download is still downloaded; an engine this version
  doesn't include says so.
- **Plain messages** instead of raw error text when a run can't start, when the computer
  can't be checked, and when a key can't be saved.
- **Report a problem** also hides the short form of your user folder (C:\Users\CHRIST~1).
- **Two copies of the app** no longer open when the shortcut is clicked twice while it starts;
  a job file handed to the open app opens even from another folder.
- **"Make them again"** gives each remade recording a new voice seed, so a voice that skipped
  words doesn't skip the same ones again. Ordinary runs still repeat exactly.
- **One run per computer** now holds across Windows accounts too (a shared lab PC), so two
  people can't run out of the graphics card's memory together.
- **Script and source files named with a relative path** in a job file are found by the run.
- **Web pages as source material work behind a school or office proxy**, still refusing
  addresses on this computer or its network.
- **Long recordings get their speech check quickly.** Matching what was heard to the answer key
  took minutes and up to 2 GB of memory on an hour-long recording (and could skip the check);
  now it takes seconds. The numbers for normal recordings are the same.
- **A voice working on the processor** gets an hour, not 15 minutes, before a quiet stretch counts
  as stuck: one batch of lines can take that long there.

### Added
- **If the app can't start**, it now says so and saves the details, instead of doing nothing.
- **A frozen window leaves a record**, and the log says when the last session didn't close normally.
- **Words a voice skipped are flagged.** When the speech check doesn't hear 3 or more answer-key
  words in a row, the run warns you with the line and the time to listen at, the Library shows
  "⚠ gap" beside Clarity, and the recording's report lists the words. It's only a warning: the
  pace check alone decides Pass or Fail.

### Changed
- **Your jobs and recordings are no longer saved in Documents**, which OneDrive often syncs:
  recordings filled people's cloud storage, and long OneDrive folder names could make file
  paths too long for Windows. New installs save them in *Steno Dictation Generator* in your
  user folder (for example C:\Users\Ann\Steno Dictation Generator). If you already have jobs in
  Documents, the app keeps using them there until you move them: Settings → *Where jobs are
  saved* → **Move my jobs** copies everything, checks the copy, and only then deletes the old
  folder (not during a run, and you can cancel). You can also choose another folder there.
  Uninstalling keeps your jobs wherever they are.
- **Recording file names get shorter when the folder's path is long**, so they always fit
  Windows' 260-character limit. Names in an ordinary folder don't change.
- **Logs**: an MP3 failure keeps ffmpeg's message; the log no longer loses lines when another
  program has it open; a retried install no longer erases the failed attempt's details; problem
  reports give free disk space, the Ollama version, and the time zone.
- **Recordings need an NVIDIA graphics card.** Without one, the app now says so before a run
  instead of starting a very slow one. Grading, Progress, and writing scripts still work.
- **English only**, now said in the README and the install guide.

## 0.4.0 (2026-11-04)

### Added
- **Logs clear themselves**: anything in the logs older than 120 days is removed when the app
  starts. Scripts, recordings, and grades are never touched.
- **`steno` commands keep a log** (`cli.log`): what ran, on what hardware, and any error, even if
  the terminal is gone.

### Changed
- **Better logs for troubleshooting**: each run's log now starts with the graphics card, its
  driver, and the free memory, and shows each step, how many lines were recorded at a time, and
  any retry. The voice engines' logs have the date and time on every line.

### Fixed
- **A hard crash now leaves a record**: a crash inside a library or the graphics driver used to
  leave nothing in the logs. It now records where it happened, and exit codes are written in words.
- **Some errors never reached any log** in the installed app: failed autosaves, unreadable grades,
  a model Ollama wouldn't unload, and Qt's own warnings.
- **API keys are masked in every log line**, including in the text of an unexpected error.

## 0.3.0 (2026-11-03)

### Added
- **Set up** shows your graphics card, its driver, its memory (free now and suggested), and what
  that means right now for the voices and pictures, with a link to the NVIDIA driver page.

### Changed
- **Video pictures work on far smaller graphics cards**: about 3 GB of graphics memory instead
  of 13, taking about the same time and at the same size. They look slightly different from
  before.
- **Voices fit more graphics cards**: the number of lines recorded at a time now depends on how
  much graphics memory is free. On cards with less memory, recordings take longer to make, but
  they still play at the speed you choose.
- **Plainer graphics card messages**: running out of memory now gives advice for the step that
  ran out, and a card the app can't use says so.

### Fixed
- **Running out of graphics memory while recording** no longer ends the run: the voice engine
  retries the same lines with fewer at a time.
- **Pictures can't stop a run or lose the videos**: if pictures can't be drawn, those videos use
  a title card. Pictures are no longer drawn on the processor.
- **Cards the voice engine can't use** (older than GeForce RTX 20 / GTX 16, or under about 5 GB
  of memory) are no longer recommended; the run stops at the start and says why.

## 0.2.1 (2026-11-03)

### Added
- **YouTube text**: every recording gets a title, description, and tags for posting its video
  (speed, kind, topic, case, speakers, length, how the pace was checked, and that the voices
  are AI). Library → **YouTube…** shows them with Copy buttons and opens YouTube Studio's
  upload page; they're also saved next to the video as "… youtube.txt". Nothing signs in to
  YouTube.

### Changed
- **More options** replaces Advanced mode. Instead of one switch in the View menu that
  changed three pages, each section has its own *More options*, right where its expert
  settings appear: on Write's *Scripts to write* (the writer's Options… and Instructions…, a
  set's name and variety) and on Voices & speed's *Recordings* (a recording's own voice
  engine, name, and script file). Each remembers whether it's open; if Advanced mode was on,
  they start open. The job file card in Settings always shows.
- **Installer**: the download page shows how far it has got ("1.4 of 3.5 GB (40%), about
  8 min left"), and "Almost done" while it sets up what it downloaded. A download continued
  after a Stop starts where it left off.
- **Installer**: the desktop shortcut is ticked by default.

### Fixed
- **Set up**: cancelling the voice engine, voice model, or pictures install no longer shows
  it as installed. Only an install that finished counts; the button stays so you can finish
  it, and runs won't start with a half-installed engine.

## 0.2.0 (2026-11-03)

### Added
- **Set up** page: checks the computer and installs what's missing (script writer, voice
  engine, voices, video pictures), one click each.
- **Quick start**: one recording in one step.
- Eight steps: Topic, Write, Review, Voices & speed, Make, Library, Grade, Progress.
- **Grade**: paste or open the transcript from your CAT software (text, RTF, Word, PDF) and
  see every error marked, counted the way certification exams count them, with options
  (words only, ignore capitals or punctuation, contractions and numbers either way, Q/A).
  `steno grade` does the same from the command line.
- **Progress**: saved grades on an accuracy-over-time chart, by speed, kind, and tag. Tag
  results (Serious, Not serious, or your own tags), edit them, discard them (kept, not
  counted), delete them (asks first), and export them to a spreadsheet. Optionally, the app
  asks how you're feeling (1 to 10) when you save one.
- **Simple and Advanced modes**: expert settings are hidden until you want them.
- **Library**: every recording from every job, with search.
- Recordings are saved as soon as they're made; a stopped or failed run picks up where it left
  off. *Make them again* forces fresh ones.
- Plain-English error messages with *Copy details* and **Report a problem** (a zip of the logs,
  keys hidden).
- Checks before a run: Ollama, engines, disk space, and downloads while offline.
- Undo and redo, recent jobs, automatic saving, a notification when a long run finishes.
- Paste API keys in Settings. Drop files on Topic to use them as sources.
- Help: getting started, a guide for teachers and students, troubleshooting, a glossary, and
  search.
- Media files named by speed, kind, voices, and topic, in one folder per job.
- Voices match each speaker's gender.
- A timer while the app works.
- Better logs for troubleshooting: the app log records when runs start, stop, and end, every
  problem the app shows (so closing the window doesn't lose it), and Set up's installs, whose
  full output goes to `setup.log`. Run logs give the time on every line and open with the
  app's version and the computer's.
- Setup says before installing how much it downloads (about 3 GB during setup; voices, the
  script writer, and pictures later, only when you click), counts the space in its disk
  check, and its download has a **Stop download** button. Run Setup again to finish.
- Setup installs the Microsoft Visual C++ Runtime when a computer lacks it (fresh Windows
  installs do, and the voice and speech libraries need it): downloaded from Microsoft, checked
  to be signed by Microsoft, with one Windows permission prompt. It then checks that the
  libraries load, and says what to do if they don't, instead of the app failing to start.
- Setup offers to turn on Windows' long paths when the user folder's path is long, writes a log
  (`Setup Log … .txt` in `%TEMP%`), supports unattended installs (`/VERYSILENT
  /SUPPRESSMSGBOXES`), and its files show the version in their properties. Each installer
  comes with a `.sha256` checksum file.
- Installing ignores your own uv and Python settings (`UV_…`, `PYTHONPATH`), trusts Windows'
  certificates (so antivirus or a company proxy that inspects HTTPS doesn't break downloads),
  and precompiles the app so its first start is faster.
- Versions: `scripts\bump-version.ps1` (minor by default) updates the version and this file.

### Fixed
- Your OpenAI key is only ever sent to OpenAI, never to another server address in a job file.
- A web page that redirects to a computer on your own network is refused before it's visited.
- Text in a source can't break out of the source section of the writer's instructions.
- A keys file saved as "Unicode" in Notepad works.
- Grading: "nineteen oh five" matches 1905, and an added question mark is described correctly.
- Grading: "A. No." ends the answer (it isn't the abbreviation "No."); "twenty-one" is no longer
  taken for 2001; "never the less" for "nevertheless" and numbers said in five or more words
  ("one thousand five hundred dollars") count as one error, not several; a word moved up to 15
  words in either direction is a transposition.
- A job file with a setting left empty uses its default, and a setting of the wrong kind
  ("wpm: fast") gets a plain message instead of a crash.
- Requiring "blood spatter" while avoiding "spatter" is flagged as a conflict, and a word to
  include that shares a family with a word to avoid ("testify", "testimony") stops a run
  before anything is written (it used to write the scripts, then refuse to record them).
- A clerk, interpreter, or bailiff in a script introduces themselves by their role, not as
  counsel.
- A speed too fast for a script's pauses, or a script with no lines, gets a plain message.
- Set up: installing the voices while the script writer downloads no longer mixes up the two
  rows.
- Earlier scripts that can't be deleted (a file open elsewhere) are no longer reported as
  deleted.
- The app starts faster: its clean-up of leftover temporary files no longer searches the
  downloaded models.
- Hover text on "Saved in" links no longer shows `<br><br>`; Progress says "1 error"; the script
  viewer says "Pick a script on the left." when none is open.
- `steno llm` compares the model's size with free graphics memory in the same units.

### Changed
- The app is called **Steno Dictation Generator**.
- The script writer leaves graphics memory 1 minute after its last use (it was 10), so if the
  app closes unexpectedly mid-run, the memory comes back soon.
- A required word appears 3 times by default (it was once), up to 5; the Topic page warns when
  a script is too short for all the required words to sound natural. Scripts with required
  words stay closer to the length you asked for.
- Licensed under the Apache License 2.0.
- The installed app keeps its data in `%LOCALAPPDATA%\Steno Dictation Generator` and jobs in
  `Documents\Steno Dictation Generator`.
- The word counter no longer uses espeak-ng; clock times ("3:15") are counted as spoken.
- Kokoro and OmniVoice are development-only engines.
