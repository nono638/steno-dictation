"""Names for a recording's files in the job's media folder (requested 2026-10-30): the pace, the
kind of take, how many voices, and a few words on what it's about, so a folder of recordings
reads like a catalog: "225wpm Q&A 4-voice Blood Spatter Expert.mp4",
"225wpm actual Q&A 4-voice Blood Spatter Expert.mp3" (the same text paced by actual words),
"180wpm Literary 1-voice Gettysburg Address answer key.txt".
"""

import os
import re
import unicodedata

KINDS = {"qa": "Q&A", "jury_charge": "Jury Charge", "literary": "Literary"}
TOPIC_WORDS = 4  # topics are written as 2-3 words; a few more are tolerated, never a sentence
MAX_NAME = 100  # characters, at most; less when the folder's path is long (fit_name)
PATH_LIMIT = 259  # Windows' MAX_PATH (260) less the terminating null
TEMP_EXTRA = len(".") + len(".12345678.tmp")  # fileio.atomic_path's temporary name adds these
UNIQUE_EXTRA = len(" (99)")  # unique_name may add this
MIN_NAME = 24  # never shorter than this, however long the folder: "225wpm Q&A 4-voice Blood"
_SMALL = {"a", "an", "and", "at", "for", "in", "of", "on", "or", "the", "to", "vs"}
# letters of any alphabet ("Café"), an abbreviation's periods ("U.S."), a decimal point ("3.5")
_TOPIC_WORD = re.compile(r"(?:[^\W\d_]\.){2,}|[^\W_](?:[^\W_]|['\-]|(?<=\d)\.(?=\d))*")
_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')  # not allowed in Windows file names


def short_topic(text: str) -> str:
    """A topic cut to a few title-cased words: "blood spatter expert" -> "Blood Spatter
    Expert"."""
    text = unicodedata.normalize("NFC", text or "").replace("’", "'")
    words = _TOPIC_WORD.findall(text)[:TOPIC_WORDS]
    while len(words) > 1 and words[-1].lower() in _SMALL:
        words.pop()  # "The Silent Sentinels of" -> "The Silent Sentinels"
    return " ".join(w if w[:1].isupper() or (i and w in _SMALL) else w.capitalize()
                    for i, w in enumerate(words))  # fmt: skip


def safe_filename(name: str) -> str:
    """``name`` with characters Windows forbids removed, spaces collapsed, and no trailing dot."""
    name = re.sub(r"\s+", " ", _UNSAFE.sub(" ", name)).strip()
    return name[:MAX_NAME].rstrip(" .") or "recording"


def fit_name(name: str, folder, longest_suffix: str) -> str:
    """``name`` shortened (at a word if it can) so that ``folder``/name+``longest_suffix``
    stays under Windows' 260 characters, counting what ``unique_name`` and ``fileio``'s
    temporary file add. Unchanged when there's room (2026-11-11: a OneDrive Documents path,
    "OneDrive - <organization>", left less than 100 characters for the name)."""
    used = len(os.path.abspath(folder)) + 1 + len(longest_suffix) + TEMP_EXTRA + UNIQUE_EXTRA
    room = max(PATH_LIMIT - used, MIN_NAME)
    if len(name) <= room:
        return name
    cut = name[:room]
    space = cut.rfind(" ")
    if name[room] != " " and space >= MIN_NAME // 2:
        cut = cut[:space]  # not halfway through a word
    return cut.rstrip(" .") or "recording"


def media_name(wpm: float, method: str, category: str, voices: int, topic: str = "") -> str:
    """A name like "225wpm Q&A 4-voice Blood Spatter Expert". NCRA (syllabic) pace is the
    default and goes unmarked; pace counted by actual words says "actual"."""
    bits = [f"{wpm:g}wpm"] + (["actual"] if method == "actual" else [])
    bits += [KINDS.get(category, category.replace("_", " ").title())]
    bits += [f"{voices}-voice"] if voices > 0 else []  # 0: not known (some older recordings)
    return safe_filename(" ".join(bits + ([short_topic(topic)] if topic.strip() else [])))


def unique_name(name: str, taken: set[str]) -> str:
    """``name``, or "name (2)", "name (3)", ... when another recording already has it
    (compared ignoring case, as Windows does)."""
    lower = {t.lower() for t in taken}
    out, n = name, 1
    while out.lower() in lower:
        n += 1
        out = f"{name} ({n})"
    return out
