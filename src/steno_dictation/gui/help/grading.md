# Grading your transcript

Step 7, **Grade transcript**, checks what you wrote against the recording's answer key and marks every
error. Step 8, **Track progress**, charts your saved scores over time.

In short: every wrong, dropped, added, or misplaced word is one error. Accuracy is the words
dictated minus your errors, as a percentage of the words dictated. 95% passes unless you
change the pass mark. The details follow.

## How to grade a dictation

1. Take the dictation with your writer and translate it in your CAT software.
2. Save the transcript (text, RTF, Word, or PDF) or copy it.
3. In **Grade transcript**, pick the recording (or press **Grade my transcript** in Play
   recordings), paste
   the transcript or press **Open a file…**, choose how to grade, and press **Grade**.
4. Press **Save to my progress** to keep the result for the chart in Track progress.

Your transcript is graded exactly as you wrote it. Nothing corrects it, and it never leaves
your computer.

## What counts as an error

Under **3. How to grade** there are two ready-made ways.

**Like a certification exam** (the usual one) follows the grading guidelines that states
adapted from NCRA's and NVRA's:

| One error each | Not an error |
|---|---|
| A wrong word (a substituted word is one error, not two) | Spaces, tabs, and line breaks |
| A dropped word | Your CAT line numbers |
| An added word (writing a word twice is one) | A missing hyphen (*cross examination*) |
| A misspelled word, each time it's misspelled | Quotation marks, colons, and semicolons |
| A plural for a singular, or the wrong tense | *May 1st* for *May 1* in a date |
| A word in the wrong place (each moved word) | *Miss*, *Ms.*, and *Mrs.* for each other |
| A contraction written as two words, or the reverse | Numbers as digits or words (*25* or *twenty-five*) |
| A missing period, or a missing or added question mark | |
| A missing capital letter | |
| A missing Q, A, or speaker name (THE COURT:) | |
| A word joined or split (*everyday* for *every day*) | |

**Words only** checks just the words: capitals, punctuation, Q and A, and contractions
don't count.

Under **Choose what counts** you can change each rule:
- **Capital letters must match.** Turn it off to ignore capitalization. A transcript in all
  capitals is never graded on capitals.
- **Punctuation**: ignore it, grade periods and question marks, or also grade missing commas.
  The answer key's commas were written by the script writer, so grading commas is strict.
- **Contractions must match.** Turn it off and *can't*, *cannot*, and *can not* (or *don't*
  and *do not*) are all right.
- **Numbers must match.** Turn it on and *5* for *five* is an error.
- **Grade Q, A, and speaker names.**
- **The pass mark**, 95% unless you change it.

## How the score is worked out

Accuracy = (words dictated − your errors) ÷ words dictated, as a percentage.

*Words dictated* is the recording's own count, the way exams count them: NCRA words (1.4
syllables each) for a recording counted the NCRA way, actual words otherwise.

**The pass mark** is 95% unless you change it, as in certification exams. A 5-minute
recording at 200 WPM is 1,000 words, so it allows 50 errors.

## The marked-up copy

In the marked-up transcript, what you wrote that's wrong is underlined in red with the answer
key's words in green [brackets]. An added word is struck through, and a missing word appears
in green brackets where it belongs. Gray dotted text is a difference that isn't counted with
your rules. The numbers count the errors, and the list underneath explains each one.

## What the grader can't judge

- **Names that sound alike** (*Schmitt* for *Schmidt*). Exams often accept these; the grader
  counts them, so check them yourself.
- **Whether a comma is required.** It can only compare your commas with the key's.
- **Long rewrites.** The grader lines your words up with the key's and counts the
  differences. A passage you reworded counts as wrong, added, and dropped words, the way a
  human grader would mark it, but the exact count can differ by one or two from a person's.

## Tags

Tag a result to sort it later. Two tags are there to start: **Serious** (you really tried)
and **Not serious** (a quick check). Click a tag under the result in **Grade transcript** before or after
saving it. In **Track progress**, select one or more results and use **Tag**.

**Manage tags** (in either place) adds, renames (double-click), reorders, and deletes tags.
Renaming or deleting a tag changes every result that has it; deleting asks first.

## How you felt (optional)

Turn on **Settings → Grading → Ask how I'm feeling** and the app asks for a number from 1
(rough) to 10 (great) when you save a result. It's shown next to the score in Track progress, so you
can see whether a bad day and a low score go together. It's off unless you turn it on, and
**Skip** saves without an answer.

## Track progress

Every result you save is in **Track progress**: a chart of accuracy over time with the pass mark,
and a table of results. Pick a **Speed** (for example *200 WPM*), a **Type** (Q&A, jury
charge, literary), and a **Tag** (or *No tag*) to compare like with like. Hover a point for
its details.

Each result keeps:

| | |
|---|---|
| When | the date and time you saved it |
| Accuracy, errors, result | the score, as graded (to change these, grade again) |
| Recording | the recording's name, its speed (and whether NCRA or actual words), its type |
| Tags, feeling, note | yours to add and change |
| Your transcript | exactly what you pasted or opened, and a printable marked-up copy |

What you can do with them:
- **Edit** (or double-click a row): tags, how you felt, a note, and the speed or type (an
  answer key you opened from elsewhere doesn't know them).
- **Discard**: keep the result but leave it out of the chart and the numbers. Tick **Show
  discarded** to see discarded results again, and **Restore** one to count it again.
- **Delete**: remove results for good, with their transcripts. It asks "Are you sure you want
  to delete?" first, and can't be undone.
- **Export**: save the results in the table as a spreadsheet (CSV) to open in Excel or send to
  a teacher.
- **Open marked-up copy**: your transcript with every error marked, to print or share. In
  Grade transcript, **Printable copy** opens the same thing once a result is saved.

Results are saved in the *practice* folder next to your jobs (Steno Dictation Generator\practice
in your user folder, in the installed app; Settings → *Where jobs are saved* shows where): one
folder per result with your transcript, the score and your tags
(*grade.json*), and the marked-up copy. The tag list is *tags.json* in the same folder.

## For the curious

- **Where the rules come from.** There is no single national rulebook. The exam preset
  follows what state guides say, which they adapted from NCRA's and NVRA's guidelines: what
  is one error, and what isn't an error at all. Where guides differ, **Choose what counts**
  lets you set the rule your school or state uses.
- **How the grader compares.** It first finds the long stretches where your words and the
  key's match, in order. Between those, it works out the smallest set of wrong, dropped,
  added, and moved words that explains the difference. A human grader does the same by eye.
- **What is read.** Line numbers from your CAT software are ignored. Speaker labels (Q, A,
  THE COURT:) are recognized. Numbers are understood as numbers, so *25* and *twenty-five*
  match unless you turn on **Numbers must match**.
- **Nothing is corrected.** Your transcript is graded exactly as written, and it stays on
  this computer.
