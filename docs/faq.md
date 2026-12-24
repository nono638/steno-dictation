# Frequently asked questions

## Is it free?

Yes. Scripts written on your computer with Ollama cost nothing. Claude or ChatGPT cost a few
cents per script, paid to that company with your own key.

## Does anything I type leave my computer?

Not with Ollama and your own computer: scripts, voices, and checks all run locally. With a cloud
writer (Claude, ChatGPT), your topic, words, and source material are sent to that company to
write the script.

Recordings are made on your computer, unless you rent a GPU from RunPod. Then the script's text,
the voice samples, and the finished sound go to RunPod. The transcripts you grade are never sent.

## How accurate is the speed?

Every 30 seconds of a recording is measured twice: from the timing, and by listening to the
finished recording. Play recordings says **On pace** when every 30 seconds is within 12% of the
speed you asked for. Most recordings land within a few percent.

## Why does a 225 WPM recording sound faster than 225?

Speed is counted over the whole time, pauses included, the way a dictation test is timed. So
between the pauses the voices talk a little faster than the number on the label.

## What does "NCRA" mean here?

The court-reporting way of counting words: every 1.4 syllables count as one word, so long
words count as more than one. *Actual words* counts words as written. You can make both from
the same script.

## Are the voices real people?

No. Every voice was designed from a text description (e.g. "a woman in her fifties, calm, a
judge's measured delivery") by an AI voice designer. None imitates a real person.

## Why does the witness's voice match their name?

The script writer picks the witness's name and gender together, and the app gives each person
a voice of the matching gender, so students don't hear a woman's voice saying "my name is
Marcus."

## Can I use my own scripts?

Yes. Open an earlier script in Review script, or edit any script there before recording. Scripts are
plain text with Q., A., and THE COURT: labels.

## Can I use real transcripts as source material?

You can give the writer a web page, a PDF, or text. It writes new text in its own words
("Use it as inspiration", or "Retell it closely"), and the app checks that it never copies
12 or more words in a row.
Respect the source's copyright.

## Why is it slow?

Probably another program is using the graphics card, or the card has little memory of its
own: recordings then take longer to make (they play at the same speed). Set up shows what
the app found. Troubleshooting in Help has more.

## Do I need an NVIDIA graphics card?

No, but recordings are much faster with one. Without it, they're made on the processor, which might
take hours and then still not work. In our one test, on a fast computer, a 4-minute recording took
18 minutes. You can also rent a card over the internet from RunPod, with your own account. Grading,
Track progress, and writing scripts with Claude or ChatGPT need no graphics card.

## What if something fails halfway?

The app tries a failed step again by itself (a voice that goes quiet, a download that
drops). If it still can't go on, it says what happened in plain words. Scripts and recordings
already finished are kept, so the next run picks up where it left off.

## What does "⚠ check 1 spot" in Play recordings mean?

When the app listened to that recording, it didn't hear 3 or more words in a row at one
place. Point at it to see where, and listen there. If words are missing, make that recording
again.

## Can I use it commercially?

The app is under the Apache License 2.0, which allows commercial use. The models it downloads
have their own licenses (see THIRD_PARTY_NOTICES.md): check Gemma's terms before commercial
use. If you sell recordings or use them in paid teaching, tick the box under Settings →
**Commercial use**: the app then turns off voice engines licensed for personal use only.
