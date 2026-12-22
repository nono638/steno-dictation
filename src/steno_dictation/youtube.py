"""A title, description, and tags for posting a recording's video on YouTube (2026-11-03).

Offline on purpose: built from the recording's own data (its pace, kind, topic, cast,
length), with no YouTube API. Uploading through the API needs Google's app verification and
a YouTube compliance audit (until then every upload is locked to private), and its daily
quota is shared by everyone using the app; people upload in YouTube Studio and paste these
in instead. Saved as "<recording> youtube.txt" next to its video in the job's media folder
when it's made (``pipeline/export.py``); Play recordings shows it with Copy buttons.

YouTube's limits: titles 100 characters, descriptions 5,000, tags 500 in all; no "<" or ">".
"""

import re
from dataclasses import dataclass, field

from steno_dictation import naming
from steno_dictation.fileio import atomic_write_text
from steno_dictation.layout import Take, kind_and_topic, read_json

MAX_TITLE = 100
MAX_DESCRIPTION = 5000
MAX_TAGS = 500
STUDIO_UPLOAD_URL = "https://www.youtube.com/upload"  # opens YouTube Studio's upload dialog
HASHTAGS = "#courtreporting #steno #dictation"  # YouTube shows the first three above the title
_KIND_WORDS = {"qa": "Q&A", "jury_charge": "jury charge", "literary": "literary"}
_NO_ANGLES = re.compile(r"[<>]")


@dataclass(frozen=True)
class VideoText:
    title: str
    description: str
    tags: list[str] = field(default_factory=list)

    @property
    def tags_text(self) -> str:
        """The tags as YouTube Studio's Tags box takes them: separated by commas."""
        return ", ".join(self.tags)

    def file_text(self) -> str:
        return (f"Title:\n{self.title}\n\nDescription:\n{self.description}\n\n"
                f"Tags:\n{self.tags_text}\n")  # fmt: skip


def _clean(text: str) -> str:
    return re.sub(r"[ \t]+", " ", _NO_ANGLES.sub("", text)).strip()


def _clock(seconds: float) -> str:
    s = int(round(seconds))
    return f"{s // 60}:{s % 60:02d}"


def _minutes(seconds: float | None) -> str:
    return f"{max(1, round((seconds or 0) / 60))} min"


def _fit_tags(tags: list[str]) -> list[str]:
    """Unique tags within YouTube's 500 characters (it counts the separators, and quotes
    around a tag with spaces; ", " is counted whole, to be safe)."""
    out, used, seen = [], 0, set()
    for tag in tags:
        tag = _clean(tag).replace(",", "")
        cost = len(tag) + (2 if " " in tag else 0) + (2 if out else 0)
        if tag and tag.lower() not in seen and used + cost <= MAX_TAGS:
            out.append(tag)
            seen.add(tag.lower())
            used += cost
    return out


def video_text(take: Take, fallback_topic: str = "") -> VideoText:
    """The title, description, and tags for ``take``'s video, from its saved data
    (``details/result.json``, ``timeline.json``, ``script.json``)."""
    result = read_json(take.result)
    timeline = read_json(take.timeline)
    meta = read_json(take.meta)
    utterances = timeline.get("utterances") or []
    speakers = [u.get("speaker", "") for u in utterances]
    voices = len({u.get("voice") for u in utterances if u.get("voice")})
    category, topic = kind_and_topic(take, speakers, fallback_topic)
    kind = naming.KINDS.get(category, category.replace("_", " ").title())
    kind_words = _KIND_WORDS.get(category, kind.lower())
    target = result.get("target_wpm") or timeline.get("target_wpm")
    wpm = f"{target:g}" if target else ""
    actual = (result.get("method") or timeline.get("method")) == "actual"
    duration = result.get("duration_s")
    short = naming.short_topic(topic)

    head = " ".join(b for b in (f"{wpm} WPM" if wpm else "", "(actual words)" if actual else "",
                                kind, "Dictation") if b)  # fmt: skip
    tail = f" ({_minutes(duration)})" if duration else ""
    title = f"{head}: {short}{tail}" if short else f"{head}{tail}"
    if len(title) > MAX_TITLE:
        title = f"{head}{tail}"
    title = _clean(title)[:MAX_TITLE]

    lines = []
    pace = f" at {wpm} WPM" if wpm else ""
    length = f"{_clock(duration)} of dictation" if duration else ""
    who = {0: "", 1: "one voice"}.get(voices, f"{voices} voices")
    details = ", ".join(x for x in (length, who) if x)
    lines.append(f"{kind_words[:1].upper()}{kind_words[1:]} dictation{pace} for court reporting "
                 "and steno practice" + (f": {details}." if details else "."))  # fmt: skip
    caption = (meta.get("caption") or "").strip()
    if caption:
        lines.append(("Case: " if category != "literary" else "Title: ") + caption)
    cast = [c for c in meta.get("cast") or [] if c.get("designation")]
    if cast:
        lines.append("")
        lines.append("Speakers:")
        for c in cast[:10]:
            name, role = (c.get("name") or "").strip(), (c.get("role") or "").strip()
            if role and role.lower() in name.lower():
                role = ""  # "Judge Moreno", not "Judge Moreno, judge"
            detail = ", ".join(x for x in (name, role) if x and x.upper() != c["designation"])
            lines.append(f"- {c['designation']}" + (f": {detail}" if detail else ""))
    if wpm:
        lines.append("")
        if actual:
            count = (f"Speed: {wpm} words per minute in actual words (as written), pauses "
                     "included, the way dictation tests are timed.")  # fmt: skip
        else:
            count = (f"Speed: {wpm} WPM counted the NCRA way (1.4 syllables is one word), "
                     "pauses included, the way dictation tests are timed.")  # fmt: skip
        devs = [w.get("max_abs_dev_pct") for w in (result.get("timeline"), result.get("asr"))
                if isinstance(w, dict) and w.get("max_abs_dev_pct") is not None]  # fmt: skip
        if result.get("passed") and devs:
            count += f" Every 30 seconds stays within {max(devs):.0f}% of that speed."
        lines.append(count)
    intro = timeline.get("intro_s") or result.get("intro_s") or 0
    if intro >= 1:
        lines.append("")
        lines.append("0:00 The speakers introduce themselves")
        lines.append(f"{_clock(intro)} The dictation starts")
    lines.append("")
    voiced = "The voice is AI-generated." if voices == 1 else "The voices are AI-generated."
    lines.append(voiced + (" The script was written with AI." if meta.get("llm") else ""))
    lines.append("Made with Steno Dictation Generator.")
    lines.append("")
    lines.append(HASHTAGS)
    description = "\n".join(_clean(line) for line in lines)[:MAX_DESCRIPTION]

    tags = ["court reporting", "court reporter", "steno", "stenography", "steno practice",
            "dictation", f"{kind_words} dictation"]  # fmt: skip
    if wpm:
        tags += [f"{wpm} wpm", f"{wpm} wpm dictation"]
    if short:
        tags.append(short.lower())
    return VideoText(title, description, _fit_tags(tags))


def write_video_text(take: Take, fallback_topic: str = "") -> VideoText:
    """Save ``take``'s YouTube text next to its video (``Take.youtube``) and return it."""
    text = video_text(take, fallback_topic)
    atomic_write_text(take.youtube, text.file_text())
    return text
