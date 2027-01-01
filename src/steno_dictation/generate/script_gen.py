"""Script generation (spec §12): idea -> plan (cast + beats) -> chunked script -> trim to length
-> keyword validation -> targeted revision. Output is the same text format ``parse_script``
reads, so generated scripts flow into ``pace_take`` like hand-written ones, and the text
is the answer key.
"""

import difflib
import json
import math
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from steno_dictation.generate import names as people
from steno_dictation.generate import prompts
from steno_dictation.generate.sources import SourceDoc, contains_run, verbatim_runs
from steno_dictation.llm import ChatResult, LLMError, LLMProvider, LLMUnavailable, TruncatedOutput
from steno_dictation.naming import short_topic
from steno_dictation.pipeline.script import (
    NAME,
    OFFICER,
    Script,
    parse_script,
    split_sentences,
    starts_turn,
)
from steno_dictation.vocab import KeywordReport, KeywordRule, check_keywords
from steno_dictation.wordcount import CountMethod, count_words

CATEGORIES = ("qa", "jury_charge", "literary")
CHUNK_WORDS = 450  # actual words per LLM call: long enough for flow, short enough to stay on task
MAX_REVISION_ROUNDS = 2
KNOWN_FROM_WORDS = 300  # a Q&A script this long mentions somebody from history (names.txt)
INSERT_TRIES = 3  # per missing occurrence, when rewriting lines didn't add a required word
# Automatic second tries (2026-11-11), all off when ``ScriptGenerator.auto_retry`` is False.
JSON_TRIES = 2  # a structured reply (a revision, picture descriptions) that does not parse
PLAN_TRIES = 3  # ...and the plan, which a script cannot do without: one more
# A script that came out empty or under MIN_SCRIPT_FRACTION of its length (the writer stalled or
# kept repeating itself) is written again from the plan up, with another seed; the longer one
# is kept. A script with no lines at all after that is an error, never a saved empty script.
SCRIPT_TRIES = 2
MIN_SCRIPT_FRACTION = 0.5
SHORT_SCRIPT_FRACTION = 0.9  # under this, the script is kept but the user is told
# Parts past the planned ones, when the writer writes short or repeats itself: always up to
# EXTRA_PARTS, then more only while each still adds new lines.
EXTRA_PARTS, MOST_EXTRA_PARTS = 2, 5
CUT_OFF_SEED_STEP = 5003  # a cut-off reply is asked for again with another seed
SCRIPT_RETRY_SEED_STEP = 7907
BAD_REPLY = (
    "The script writer's replies didn't come back in the form the app needs, {n} times in a "
    "row. Try again. If it keeps happening, pick another writer in step 2, Write script."
)
NO_SCRIPT = (
    "The script writer didn't write any usable lines. Try again. If it keeps happening, make "
    "the topic a little more specific, or pick another writer in step 2, Write script."
)


class WriterReplyError(LLMError):
    """The writer answered, but not with something usable, even after asking again. The
    message is for the user; ``reason`` is the technical why (for notes and logs)."""

    def __init__(self, message: str, reason: str = ""):
        super().__init__(message)
        self.reason = reason or message


SOURCE_DIRECT_WORDS = 4000  # sources up to this size go into prompts whole
DIGEST_CHUNK_WORDS = 2500  # larger sources are digested in chunks of this size
DIGEST_NOTE_WORDS = 300  # notes per chunk
SAME_NAME = 0.8  # how alike a misspelled last name must be to a cast member's (difflib)
_QA_LINE = re.compile(rf"^(?:Q\.|A\.|BY {NAME}:|THE COURT:|THE WITNESS:|{NAME}:)")
_DOUBLE_LABEL = re.compile(  # a Q./A. stuck before another speaker's label
    rf"^(?:Q\.|A\.)\s+(?=(?:THE COURT|THE WITNESS|{NAME}):)"
)
_DESIGNATION = re.compile(rf"^((?:Q\.|A\.)|(?:BY )?{NAME}:|{OFFICER}:|[A-Z][A-Z.'\- ]+:)\s*")
_QA_COLON = re.compile(r"^([QA]):\s+")  # "Q: Where?" for "Q. Where?"

PLAN_QA_SCHEMA = {
    "type": "object",
    "properties": {
        "caption": {"type": "string"},
        "examiner_last_name": {"type": "string"},
        "opposing_last_name": {"type": "string"},
        "judge_last_name": {"type": "string"},
        "witness_name": {"type": "string"},
        "witness_gender": {"type": "string", "enum": ["female", "male"]},
        "witness_role": {"type": "string"},
        "topic": {"type": "string"},
        "beats": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["caption", "examiner_last_name", "witness_name", "witness_gender",
                 "witness_role", "topic", "beats"],
}  # fmt: skip
PLAN_PROSE_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "topic": {"type": "string"},
        "beats": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["title", "topic", "beats"],
}
REVISE_SCHEMA = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {"index": {"type": "integer"}, "text": {"type": "string"}},
        "required": ["index", "text"],
    },
}


@dataclass(frozen=True)
class ScriptRequest:
    idea: str
    category: str = "qa"  # one of CATEGORIES
    target_words: float = 1000.0  # in ``method`` units (NCRA syllabic by default)
    method: CountMethod = CountMethod.SYLLABIC
    speakers: int = 2  # qa only: 2 (Q/A), 3 (+judge), 4 (+judge, opposing counsel)
    keywords: tuple[KeywordRule, ...] = ()
    guidance: str = ""
    seed: int = 0
    sources: tuple[SourceDoc, ...] = ()  # "inspired by / reimagine" material (spec §12)
    source_mode: str = "inspired"  # or "reimagine"
    keep_names: bool = False  # keep people's names from the sources (else fictionalize)
    max_verbatim: int = 12  # longest allowed word run copied from a source
    temperature: float = 0.9  # writing temperature; the plan uses 0.8x of it (0.4..1.0)
    others: tuple[str, ...] = ()  # sibling drafts' captions/casts, so this one differs
    brief: str = ""  # custom instructions for this kind of script; "" = prompts.CATEGORY_BRIEF

    @property
    def effective_brief(self) -> str:
        return self.brief.strip() or prompts.CATEGORY_BRIEF[self.category]


@dataclass
class GeneratedScript:
    text: str
    script: Script
    words: float
    caption: str
    cast: list[dict]
    keywords: KeywordReport
    llm: str
    notes: list[str] = field(default_factory=list)
    llm_seconds: float = 0.0
    calls: list[dict] = field(default_factory=list)  # every prompt and reply, for writer-log.json
    verbatim: list[str] = field(default_factory=list)  # runs still copied from a source
    topic: str = ""  # 2-4 words naming the recording (from the plan), e.g. "Blood Spatter Expert"


def spoken_text(script: Script) -> str:
    return " ".join(t.text for t in script.turns)


def script_words(text: str, method: CountMethod) -> float:
    return sum(count_words(t.text).words(method) for t in parse_script(text).turns)


# Syllabic words run ~10% above actual words in testimony, so the writer is asked for the
# target in written words; the script is then trimmed to the target as counted.
SYLLABIC_PER_ACTUAL = 1.1


def writer_words(target: float, method: CountMethod) -> float:
    """The written words the writer is asked for, to reach ``target`` words as ``method``
    counts them (shown on the Write script step, so it says what the writer is really told)."""
    return target / (SYLLABIC_PER_ACTUAL if method is CountMethod.SYLLABIC else 1.0)


# "*never*" and "_never_", but not "5 * 3" or "file_name_2"
_EMPHASIS = re.compile(r"(?<![\w*])\*([^\s*](?:[^*\n]*[^\s*])?)\*(?![\w*])"
                       r"|(?<!\w)_([^\s_](?:[^_\n]*[^\s_])?)_(?!\w)")  # fmt: skip


def _strip_fences(text: str) -> str:
    text = re.sub(r"^```[a-z]*\s*|```\s*$", "", text.strip(), flags=re.M)
    text = text.replace("**", "").replace("__", "")
    return _EMPHASIS.sub(lambda m: m[1] or m[2], text)


def _plain(name: str) -> str:
    """A name in the plain letters labels use: "García" -> "Garcia", "O’Brien" -> "O'Brien"."""
    letters = unicodedata.normalize("NFKD", name or "").replace("’", "'")
    return "".join(c for c in letters if not unicodedata.combining(c))


_SUFFIX = re.compile(r"(?:,?\s+(?:Jr|JR|Sr|SR|II|III|IV|Esq|ESQ|Ph\.?D|M\.?D|R\.?N|D\.?D\.?S|D\.?O)"
                     r"\.?)+$")  # fmt: skip


def _surname(name: str) -> str:
    """The last word of a name that isn't "Jr.", "III", "M.D.", ... ("" if there is none)."""
    whole = _SUFFIX.sub("", (name or "").strip())
    words = re.findall(r"[^\W\d_](?:[^\W\d_]|['’\-])*", whole)
    if not words:
        return ""
    saint = re.search(rf"\b(St|Ste)\.?\s+{re.escape(words[-1])}$", whole, re.I)  # "St. Clair"
    return f"{saint[1]}. {words[-1]}" if saint else words[-1]


def _last_name(name: str, fallback: str) -> str:
    return (_surname(_plain(name)) or fallback).upper()


def _written(name: str, plain: bool = True) -> str:
    """The last name as it's written, for prose: "McGrath", but "Harris" for "HARRIS".
    ``plain``: in the letters labels use ("Garcia" for "García")."""
    last = _surname(_plain(name) if plain else name)
    return last.title() if last.isupper() or last.islower() else last


def build_cast(plan: dict, speakers: int) -> list[dict]:
    """Designations are built here, never taken from the model (it may ignore the format).
    Each person's gender is kept so voices can match it: the attorneys' and judge's come with
    their titles and the prompt, the witness's from the plan (with the name)."""
    ex = _last_name(plan.get("examiner_last_name", ""), "HARRIS")
    ex_shown = _written(plan.get("examiner_last_name", "")) or ex.title()
    witness_gender = str(plan.get("witness_gender", "")).lower()
    cast = [
        {"designation": f"MR. {ex}", "name": f"Mr. {ex_shown}", "role": "examining attorney",
         "gender": "male"},
        {"designation": "A", "name": plan.get("witness_name", "the witness"),
         "role": plan.get("witness_role", "witness"),
         **({"gender": witness_gender} if witness_gender in ("female", "male") else {})},
    ]  # fmt: skip
    if speakers >= 3:
        judge = _written(plan.get("judge_last_name", "")) or "Moreno"
        cast.insert(0, {"designation": "THE COURT", "name": f"Judge {judge}", "role": "judge",
                        "gender": "male"})  # fmt: skip
    if speakers >= 4:
        opp = _last_name(plan.get("opposing_last_name", ""), "OKAFOR")
        shown = _written(plan.get("opposing_last_name", ""))
        if opp == ex:
            shown, opp = "", "OKAFOR" if ex != "OKAFOR" else "LINDQVIST"
        cast.append({"designation": f"MS. {opp}", "name": f"Ms. {shown or opp.title()}",
                     "role": "opposing counsel", "gender": "female"})  # fmt: skip
    return cast


def _cast_header(caption: str, cast: list[dict]) -> str:
    rows = []
    for c in cast:
        d = c["designation"]
        if c["role"] == "examining attorney":
            rows.append(f"  Q. = every question {c['name']} asks the witness (never \"{d}:\")")
            if len(cast) > 2:  # somebody besides the witness to speak to
                rows.append(f"  {d}: = {c['name']} (examining attorney), only when he speaks to"
                            " the judge or the other attorney")  # fmt: skip
        elif c["role"] == "opposing counsel":
            rows.append(f"  {d}: = {c['name']} (opposing counsel), when she speaks to the judge or"
                        f" the other attorney; if she questions the witness, a line \"BY {d}:\""
                        " and then Q. lines")  # fmt: skip
        elif d == "A":
            who = {"female": ", a woman", "male": ", a man"}.get(c.get("gender", ""), "")
            rows.append(f"  A. = answers by {c['name']} ({c['role']}{who})")
        else:
            rows.append(f"  {d}: = {c['name']} ({c['role']})")
    return f"Case: {caption}\nCast (use exactly these labels):\n" + "\n".join(rows)


# Two turns on one line ("Q. Did you see him? A. Yes."): a sentence's end, then "Q. ", "A. ",
# or a speaker's label ("Objection. THE COURT: Sustained.").
_NEXT_TURN = re.compile(
    rf"[.?!][\"')\]]*\s+(?=[QA]\.\s+\S|(?P<label>THE COURT|THE WITNESS|(?:BY )?{NAME}):\s+\S)")
# Words that end in a period without ending the sentence before a "Q."/"A." (initials are
# checked apart): "Mr. Q. Lee". "p.m." and the like do end sentences ("at 6 p.m. Q. Why?").
_NOT_AN_END = {"mr", "mrs", "ms", "dr", "st", "no", "vs", "mt", "fig", "e.g", "i.e", "approx"}
_BY_THEN_TURN = re.compile(rf"^(BY {NAME}:)\s+(?=\S)")
_NAME_THEN_Q = re.compile(rf"^({NAME}):\s+(?=Q[.:]\s)")  # "MR. HARRIS: Q. Where?"
# "BY MS. OKAFOR" with no colon, or under a heading: "CROSS-EXAMINATION BY MS. OKAFOR:"
_BY_ALONE = re.compile(rf"^(?:[A-Z][A-Z\- ]*EXAMINATION\s+)?(BY {NAME})\s*:?$")
_TIGHT_QA = re.compile(r"^([QA])\.(?=[^\s.])(?![A-Za-z]\.)")  # "Q.Where?", not "A.M."


def _exhibit_no(words: list[str]) -> bool:
    """Whether the last word, "No.", is short for "number" ("Exhibit No."), not the answer no."""
    return len(words) > 1 and words[-1].startswith("No") and words[-2][-1] not in ".,;:?!-—"


def _split_turns(line: str) -> list[str]:
    """One turn per line, as ``parse_script`` needs: "BY MR. X: Q. ..." and "Q. ...? A. ..."
    become separate lines, and "Q.Where?" gets its space. The saved script is the answer key,
    so this happens here rather than in the parser (2026-11-11). Only clear cases split: a
    "Q."/"A." after an initial or a title ("J. A. Smith", "Mr. Q. Lee"), or in a turn of the
    same kind ("A. ... A. Jones agreed": an answer never follows an answer), stays put."""
    m = _BY_THEN_TURN.match(line)
    if m:
        rest = line[m.end() :]  # "BY MS. OKAFOR: Good morning." is her question
        return [m.group(1), *_split_turns(rest if starts_turn(rest) else f"Q. {rest}")]
    if m := _NAME_THEN_Q.match(line):  # one label: the "Q." would be read aloud
        return [f"BY {m.group(1)}:", *_split_turns(line[m.end() :])]
    out, start = [], 0
    for m in _NEXT_TURN.finditer(line):
        before = line[start : m.start() + 1].split()
        last = before[-1].rstrip(".?!\"')]").lower() if before else ""
        if last == "no" and not _exhibit_no(before):
            last = ""  # "A. No. Q. Why not?": an answer, not "Exhibit No."
        if m["label"] is None and line[m.start()] == "." and (
                len(last) == 1 or last in _NOT_AN_END):  # fmt: skip
            continue
        if line[start : start + 2] == line[m.end() : m.end() + 2] in ("Q.", "A."):  # "A." ... "A."
            continue
        out.append(line[start : m.end()].strip())
        start = m.end()
    out.append(line[start:].strip())
    return [_TIGHT_QA.sub(r"\1. ", part) for part in out if part]


def _cast_label(label: str, designations: set[str]) -> str:
    """The cast's label a writer's label stands for: "MS. GARCÍA" or "MS. DE LA GARCIA" for
    MS. GARCIA (the cast's labels are a title and one plain word), a misspelling like
    "MR. STRELING" for MR. STERLING (2026-12-24: the question was dropped, and the answers
    around it ran together), or ``label`` unchanged."""
    words = _SUFFIX.sub("", _plain(label).upper()).split()
    if label in designations or len(words) < 2:
        return label
    short = f"{words[0]} {words[-1]}"
    if short in designations:
        return short
    close = [d for d in designations if d.startswith(f"{words[0]} ") and difflib.SequenceMatcher(
        None, d.split()[-1], words[-1]).ratio() >= SAME_NAME]  # fmt: skip
    return close[0] if len(close) == 1 else label


# An attorney done with the witness, and what isn't a question though the witness speaks next.
_DONE = re.compile(
    # the whole remark: "nothing further on this exhibit" or "you saw nothing else" isn't one
    r"(?:\bno (?:(?:further|more|other|additional) )?questions"
    r"|(?:^|[.!?,;:]\s*|\b(?:have|has|had|got|with|is|'s) |'ve )nothing (?:further|more|else))"
    r"(?:,? (?:at this (?:time|point)|at present|right now|for now|from me|judge|your honor"
    r"|(?:for|of) (?:(?:this|the|that) witness|you|(?:mr|mrs|ms|dr)\. [\w'\-]+)))*"
    r"\s*(?:[.,;!?—-]|$)"
    r"|\b(?:(?:pass|tender) the witness|no (?:redirect|recross|cross))\b"
    # "Your witness.", not "stop signaling to your witness"
    r"|(?:^|[.!?,;:]\s*)your witness\s*(?:[.,;!?—-]|$)",
    re.I)  # fmt: skip
_COURTESY = r"(?:thank you|thanks|all right|okay|your honor|judge)"
_THATS_ALL = re.compile(  # said on its own, nothing else with it
    rf"^(?:{_COURTESY}[.,;]? )*(?:"
    r"that(?:'s| is|'ll be| will be) all(?: (?:i have|i've got|the questions i have|my questions))?"
    r"|(?:i'm|i am) (?:done|finished|through)(?: with (?:this|the) witness)?"
    r"|(?:that|this) concludes my (?:(?:direct|cross|redirect|recross)[ -]?)?"
    r"(?:examination|questions|questioning)?(?: of (?:this|the) witness)?)"
    rf"(?:[.,;]? (?:for now|at this time|for (?:this|the) witness|{_COURTESY}))*[.!]?$",
    re.I)  # fmt: skip
# The judge giving one attorney the floor, a sentence of its own: "Ms. Okafor, you may
# cross-examine.", "Any redirect, Mr. Hale?" ({name} is filled in).
_CROSS = r"(?:(?:cross|re-?direct|re-?cross)(?:[ -]?examin(?:e|ation))?)"
_FLOOR = (
    r"(?:^|[.?!]\s+)(?:{name}, (?:(?:and )?(?:you may|please|go ahead and|any|your) )?{what}"
    r"(?: (?:the|this|your) (?:witness|examination))?(?: with your [\w\- ]+)?"
    r"|(?:(?:you may|please|any|your) )?{what}(?: (?:the|this) witness)?, {name})\s*(?:[.?!]|$)"
)


def _is_done(line: str) -> bool:
    """Whether an attorney's line says they have no more questions."""
    said = _DESIGNATION.sub("", line).replace("’", "'")
    return bool(_DONE.search(line) or _THATS_ALL.match(said))


def _given_the_floor(line: str, attorneys: list[str], what: str) -> str:
    """The attorney a judge's line lets ask next, if it names only one ("" = nobody)."""
    names = {a: re.escape(a).replace(r"\.", r"\.?") for a in attorneys}
    line = line.replace("’", "'")
    named = [a for a, name in names.items() if re.search(rf"\b{name}\b", line, re.I)]
    if not line.startswith("THE COURT:") or len(named) != 1:
        return ""
    said = line.removeprefix("THE COURT:").strip()
    pattern = _FLOOR.format(name=names[named[0]], what=what)
    return named[0] if re.search(pattern, said, re.I) else ""


_TO_THE_JUDGE = re.compile(
    r"your honor|^(?:\w+ )?objection|^i(?:'ll| will|'d| must)? object\b|^move to strike"
    r"|^withdrawn"
    r"|^(?:leading|relevance|hearsay|foundation|lacks foundation|speculation|calls for"
    r"|asked and answered|argumentative|compound|vague|beyond the scope|assumes facts"
    r"|non-?responsive|badgering|cumulative)\b[^?]*$", re.I)  # fmt: skip


def question_lines(lines: list[str], attorneys: list[str]) -> list[list[str]]:
    """Who asks what, the way a transcript shows it: for each line of ``lines``, what stands in
    its place. ``attorneys``: the examining attorney's label, then opposing counsel's if there is
    one.

    - Their questions are Q. lines. Writers sometimes label every one "MR. STERLING:"
      (2026-12-24), which is only for speaking to the judge or the other side. What the witness
      answers is a question: the attorney's line right before an A., or, when an objection and
      its ruling come between, the last question in that exchange.
    - "BY MS. OKAFOR:" goes before the first Q. each time the questioning passes to the other
      attorney, whether the writer put that line, named her on the question, or only had the
      one before say "No further questions." or the judge give her the floor. Any other BY
      line goes.
    """
    attorneys = [a for a in attorneys if a]
    out = [[ln] for ln in lines]
    if not attorneys:
        return out
    now = attorneys[0]  # who is asking
    shown = ""  # whose BY line was last
    done = False  # ``now`` has no more questions: the next one is the other attorney's
    start = 0  # the first line after the last answer

    def next_up() -> str:
        """Whose question it is if nothing says so: the other attorney's if ``now`` is done."""
        return next((a for a in attorneys if a != now), now) if done else now

    def said(i: int, who: str) -> str:
        """What ``who`` says to the witness on line i ("" = the line isn't that)."""
        text = lines[i].removeprefix(f"{who}:").strip()
        return "" if text == lines[i] or _TO_THE_JUDGE.search(text) else text

    def asked_by(i: int) -> tuple[int, str] | None:
        """The line that the answer on line i answers, if it's labeled with a name."""
        between = range(start, i)
        others = [a for a in attorneys if a != now]
        if i and said(i - 1, now):
            return i - 1, now
        if any(lines[k].startswith("Q.") for k in between):
            return None
        for who in others:
            if i and said(i - 1, who).endswith("?"):
                return i - 1, who
        for k in reversed(between):
            if said(k, now).endswith("?"):
                return k, now
        for who in others:
            if i and said(i - 1, who):
                return i - 1, who
            for k in reversed(between):
                if said(k, who).endswith("?"):
                    return k, who
        return None

    def finished(i: int) -> bool:
        """Whether the Q. on line i is really its attorney saying there are no more."""
        after = lines[i + 1] if i + 1 < len(lines) else "Q."
        return _is_done(lines[i]) and not lines[i].endswith("?") and not (
            after.startswith(("Q.", "A.")) or "objection" in after.lower())  # fmt: skip

    def hands_over(i: int) -> bool | None:
        """What an attorney's own line does to ``done`` (None: nothing)."""
        if lines[i].startswith(f"{now}:"):
            answer = lines[i][len(now) + 1 :].strip()  # "Any cross, Ms. Okafor?" "No, Your Honor."
            declined = i and called(i - 1) == now and re.match(
                r"(?:no|none|not at this time)\b", answer, re.I)  # fmt: skip
            return True if declined or _is_done(lines[i]) else None
        by_other = any(lines[i].startswith(f"{a}:") for a in attorneys)
        return False if by_other and _is_done(lines[i]) else None  # they have none

    def called(i: int) -> str:
        """The attorney the judge turns to on line i ("" = nobody). Not while a question waits
        for its answer; and "continue" or "proceed" to the other attorney, who just spoke, may
        be about that (an objection), so it doesn't count."""
        if who := _given_the_floor(lines[i], attorneys, _CROSS):
            spoke = False
        elif who := _given_the_floor(lines[i], attorneys, "(?:continue|proceed)"):
            spoke = who != now
        for k in range(i - 1, -1, -1) if who else ():
            if lines[k].startswith(("A.", "BY ")):
                break
            if (lines[k].startswith("Q.") and not finished(k)) or (
                    spoke and lines[k].startswith(f"{who}:")):  # fmt: skip
                return ""
        return who

    # the named questions first, so the second pass sees every Q.
    named: dict[int, str] = {}
    for i, line in enumerate(lines):
        if line.startswith("BY ") and line[3:].rstrip(":") in attorneys:
            now, done = line[3:].rstrip(":"), False
        elif line.startswith("Q."):
            now = next_up()
            done = finished(i)
        elif line.startswith("A."):
            if found := asked_by(i):
                named[found[0]] = now = found[1]
            start, done = i + 1, False
        elif who := called(i):
            now, done = who, False
        elif (then := hands_over(i)) is not None:
            done = then

    now, done = attorneys[0], False
    without = ""  # who'd be asking without the writer's BY lines and names since the last question
    for i, line in enumerate(lines):
        if line.startswith("BY "):
            who = line[3:].rstrip(":")
            if who in attorneys:
                without = without or (next_up() if i else "")
                now, done = who, False
            if i == 0 and who == attorneys[0]:
                shown = who  # the script's first line, even when the judge speaks first
            else:
                out[i] = []
            continue
        if i in named or line.startswith("Q."):
            if i in named:
                without, now = without or next_up(), named[i]
                line = f"Q. {line[len(now) + 1 :].strip()}"
            else:
                now = next_up()
            done = i not in named and finished(i)
            if done:
                out[i] = [f"{now}: {line[2:].strip()}"]  # to the judge, not a question
            elif now != shown or (without and without != now):  # it said something new: kept
                out[i] = [f"BY {now}:", line]
                shown = now
            else:
                out[i] = [line]
            without = ""
        elif line.startswith("A."):
            done = False
        elif who := called(i):
            now, done, without = who, False, ""
        elif (then := hands_over(i)) is not None:
            done = then
    return out


def questions_as_q(lines: list[str], examiner: str, opposing: str = "") -> list[str]:
    """``question_lines``, as one list."""
    return [ln for group in question_lines(lines, [examiner, opposing]) for ln in group]


def who_asks(lines: list[str]) -> str:
    """The attorney asking the questions at the end of ``lines``: the last BY line's."""
    return next((ln[3:].rstrip(":") for ln in reversed(lines) if ln.startswith("BY ")), "")


_HEADING = re.compile(r"#{1,6}\s")
_LONE_LABEL = re.compile(rf"^(?:[QA][.:]|(?:THE COURT|THE WITNESS|{NAME}):)$")


def _unlisted(line: str, category: str) -> str:
    """``line`` without the mark of a list: "- Q. Where?", "12. Q. Where?"."""
    line = re.sub(r"^(?:[-*•]\s+)+", "", line)
    m = re.match(r"\d+[.):]?\s+", line) if category == "qa" else None
    return line[m.end() :] if m and starts_turn(line[m.end() :]) else line


def _with_their_labels(lines: list[str]) -> list[str]:
    """A label the writer put on a line of its own gets the words of the lines after it, up to
    the next label (or a heading, or a note in brackets)."""
    out: list[str] = []
    lone = False  # the last turn's label stood alone
    for line in filter(None, lines):
        if _LONE_LABEL.match(line):
            lone = True
            out.append(line)
        elif lone and not (starts_turn(line) or _HEADING.match(line) or _BY_ALONE.match(line) or
                           line[0] in "([" or line.isupper() and " " in line):  # fmt: skip
            out[-1] += f" {line}"
        else:
            lone = False
            out.append(line)
    return [ln for ln in out if not _LONE_LABEL.match(ln)]


def clean_chunk(text: str, category: str, designations: set[str]) -> tuple[list[str], int]:
    """Keep well-formed lines; returns (lines, dropped count)."""
    out, dropped = [], 0
    lines = [_unlisted(re.sub(r"\s+", " ", ln).strip(), category)
             for ln in _strip_fences(text).splitlines()]  # fmt: skip
    for line in _with_their_labels(lines) if category == "qa" else lines:
        if not line:
            continue
        if _HEADING.match(line):  # "# The Harbor at Dawn": not to be read aloud
            dropped += 1
            continue
        if category == "qa":
            line = _BY_ALONE.sub(r"\1:", line)
            parts = _split_turns(_QA_COLON.sub(r"\1. ", line))
            if len(parts) > 1:
                more, lost = clean_chunk("\n".join(parts), category, designations)
                out += more
                dropped += lost
                continue
            line = _DOUBLE_LABEL.sub("", parts[0])  # "Q. THE COURT: ..." -> "THE COURT: ..."
            if not _QA_LINE.match(line):
                dropped += 1
                continue
            label = line.split(":", 1)[0].removeprefix("BY ") if ":" in line[:40] else ""
            if label and not line.startswith(("Q.", "A.")):
                known = _cast_label(label, designations)
                line, label = line.replace(label, known, 1), known
            if label and label not in designations and label not in ("THE COURT", "THE WITNESS"):
                if not line.startswith(("Q.", "A.")):
                    dropped += 1
                    continue
        else:
            if ":" not in line and _DESIGNATION.match(line) and line.isupper():
                dropped += 1  # a heading: "A. PRESUMPTION OF INNOCENCE"
                continue
            if _DESIGNATION.match(line) and line.split(":", 1)[0].isupper():
                line = line.split(":", 1)[1].strip()  # labels aren't wanted here
            if len(line.split()) < 3:
                dropped += 1
                continue
        out.append(line)
    return out, dropped


def merge_same_turns(lines: list[str]) -> tuple[list[str], int]:
    """Join a Q. line that follows a Q. line (and an A. after an A.) into one turn: a real
    transcript never has two in a row ("Q. Thank you." + "Q. Can you..." is one question).
    Returns (lines, how many were joined)."""
    out: list[str] = []
    joined = 0
    for line in lines:
        prev = out[-1] if out else ""
        for tag in ("Q. ", "A. "):
            if line.startswith(tag) and prev.startswith(tag):
                out[-1] = f"{prev} {line[len(tag) :].strip()}"
                joined += 1
                break
        else:
            out.append(line)
    return out, joined


def _units(lines: list[str], category: str) -> list[str]:
    """Trimming units: transcript lines for Q&A; sentences for prose (kept per paragraph)."""
    if category == "qa":
        return lines
    return [s for line in lines for s in split_sentences(line)]


def _spoken(unit: str, category: str) -> str:
    if category != "qa":
        return unit
    return "" if unit.startswith("BY ") else _DESIGNATION.sub("", unit)


def _uses(text: str, rules) -> list[int]:
    return [len(r.family().find(text)) for r in rules]


def trim_to_target(lines: list[str], category: str, target: float, method: CountMethod,
                   rules=()):  # fmt: skip
    """Shortest prefix of units reaching ``target`` words, cut at a turn/sentence boundary
    and never ending on a question left unanswered. With ``rules``, it runs up to 10% past
    ``target`` to keep required words the cut would drop (2026-11-02: the writer overshoots,
    and uses cut from the tail came back as inserted lines, which made scripts run long)."""
    units = _units(lines, category)
    words = [count_words(b).words(method) if (b := _spoken(u, category)) else 0.0 for u in units]

    def answered(keep: int) -> int:
        end = -1
        while category == "qa" and end != keep:  # again: what's last now may be an objection too
            end = last = keep
            # an objection and its ruling don't answer the question
            while last and _is_talk(units[last - 1]) and not units[last - 1].startswith(
                    "THE WITNESS:"):  # fmt: skip
                last -= 1
            if last and units[last - 1].startswith("Q."):
                keep = last
            while keep and (units[keep - 1].startswith(("Q.", "BY ")) or
                            units[keep - 1].endswith("?")):  # fmt: skip
                keep -= 1
        return keep

    total, keep = 0.0, len(units)
    for i, n in enumerate(words):
        total += n
        if total >= target:
            keep = i + 1
            break
    keep = answered(keep)
    need = [r for r in rules if not r.exclude]
    if need and keep < len(units):
        per_unit = [_uses(_spoken(u, category), need) for u in units]
        have = [sum(c[k] for c in per_unit[:keep]) for k in range(len(need))]
        short = [r.min_count - h for r, h in zip(need, have, strict=True)]
        total, end = sum(words[:keep]), keep
        for j in range(keep, len(units)):
            if all(s <= 0 for s in short):
                break
            total += words[j]
            if total > 1.1 * target:
                break
            if any(c and s > 0 for c, s in zip(per_unit[j], short, strict=True)):
                end = j + 1  # keep up to the last unit that adds a use still missing
            short = [s - c for s, c in zip(short, per_unit[j], strict=True)]
        if end > keep:  # a use in a question keeps its answer
            end += category == "qa" and end < len(units) and units[end].startswith("A.")
            keep = answered(end)
    return units[:keep]  # prose stays as sentences, so keyword revision edits single sentences


def _as_prose(lines: list[str]) -> list[str]:
    """Prose lines without speakers' labels ("THE COURT: ..." -> "...", as ``clean_chunk``
    does); a lettered element ("A. That the defendant ...") is kept as written."""
    out = []
    for line in (ln.strip() for ln in lines):
        if starts_turn(line) and not re.match(r"[QA][.:]\s", line):
            line = line.split(":", 1)[1].strip()
        if line:
            out.append(line)
    return out


def render_text(lines: list[str], category: str) -> str:
    """The script text. A jury charge or prose never has a line ``parse_script`` would read as
    another speaker (2026-11-11: a paragraph "A. Presumption of innocence." on a line of its
    own was read by the witness's voice, and the key got an "A." designation)."""
    if category == "jury_charge" and lines:
        out: list[str] = []
        for line in _as_prose(lines):
            if out and starts_turn(line):
                out[-1] += f" {line}"  # the judge's words: on the line before, unchanged
            else:
                out.append(line)
        return "THE COURT: " + "\n".join(out) + "\n"
    if category == "literary":
        text = " ".join(_as_prose(lines))  # one narrator turn
        return re.sub(r"^([QA])[.:](?=\s)", r"(\1)", text) + "\n"  # "A. ..." would be a witness
    return "\n".join(lines) + "\n"


_SENTENCE_END = re.compile(r"[.?!:;…][\"'”’)\]]*$")


def trim_script_text(text: str, category: str, target: float, method: CountMethod) -> str:
    """Shorten a finished script (e.g. a 10-minute draft rendered as a 5-minute take) at a
    turn or sentence boundary; scripts already within 5% of ``target`` come back unchanged."""
    if script_words(text, method) <= 1.05 * target:
        return text
    if category == "qa":  # one line per turn: a hand-edited script's turns can run over several
        lines = parse_script(text).answer_key().splitlines()
    else:
        lines = []
        for ln in (ln.strip() for ln in text.splitlines() if ln.strip()):
            # a sentence over several lines (verse without full stops still breaks somewhere)
            if lines and not _SENTENCE_END.search(lines[-1]) and len(lines[-1].split()) < 60:
                lines[-1] += f" {ln}"
            else:
                lines.append(ln)
    if category == "jury_charge" and lines and lines[0].startswith("THE COURT:"):
        lines[0] = lines[0].removeprefix("THE COURT:").strip()
    return render_text(trim_to_target(lines, category, target, method), category)


def _forbidden_text(rules: list[KeywordRule]) -> str:
    forms = sorted({f for r in rules if r.exclude for f in r.family().forms})
    if not forms:
        return ""
    return ("Never use any of these words or forms, alone or as part of a hyphenated word: "
            f"{', '.join(forms)}.\n")  # fmt: skip


def _required_now(rules: list[KeywordRule], text: str, parts_left: int) -> list[tuple[str, int]]:
    """What the next part should use: each required word's uses still missing from ``text``,
    split over the parts expected to be left, rounded up. 2026-11-02: an even split by the
    planned part count lost uses, since the writer runs long; the last parts were never
    written, or were trimmed away."""
    need = [r for r in rules if not r.exclude]
    out = []
    for r, have in zip(need, _uses(text, need), strict=True):
        if r.min_count > have:
            out.append((r.term, math.ceil((r.min_count - have) / max(1, parts_left))))
    return out


FORMATS = {"qa": prompts.FORMAT_QA, "jury_charge": prompts.FORMAT_JURY,
           "literary": prompts.FORMAT_LITERARY}  # fmt: skip


def _format_rules(req: "ScriptRequest") -> str:
    both = req.category == "qa" and req.speakers >= 4  # opposing counsel can ask questions too
    return prompts.FORMAT_QA_CROSS if both else FORMATS[req.category]


def system_prompt(req: "ScriptRequest") -> str:
    """The system prompt for a request: the role, what to write (the brief, editable), the
    fixed format rules (the parser depends on them), and source rules."""
    sources = bool(req.sources)
    return prompts.SYSTEM.format(
        brief=f"What to write: {req.effective_brief}\n\n",
        format=_format_rules(req),
        people=prompts.PEOPLE_KEEP if sources and req.keep_names else prompts.PEOPLE_FICTIONAL,
        source_rules=prompts.SOURCE_RULES.format(n=req.max_verbatim) if sources else "",
    )


def script_names(req: "ScriptRequest") -> "people.Names | None":
    """The people in this script, from names.txt. The same settings pick the same people, so a
    job can be repeated; another topic, seed, or draft gets others."""
    seed = f"{req.seed}|{req.category}|{req.idea.strip()}|{req.guidance.strip()}"
    never = [r.family() for r in req.keywords if r.exclude]
    return people.pick(seed, avoid=" ".join((req.idea, req.guidance, *req.others)),
                       banned=lambda name: any(f.find(name) for f in never))  # fmt: skip


def _name_list(names: "people.Names") -> str:
    return f"{', '.join(names.men)} (men); {', '.join(names.women)} (women)"


def _plan_names(names: "people.Names | None", category: str, speakers: int) -> str:
    """The planning request's names."""
    if names is None:
        return ""
    if category != "qa":
        return prompts.PROSE_NAMES.format(others=_name_list(names))
    bench = ""
    if speakers >= 3:
        bench += f"- judge: Judge {people.last_name(names.judge)}\n"
    if speakers >= 4:
        bench += f"- opposing counsel: Ms. {people.last_name(names.opposing)}\n"
    woman, man = f"{names.woman} (a woman)", f"{names.man} (a man)"
    if names.witness_is == "male":
        witness = f"{man}. If the scenario calls for a woman: {names.woman}"
    else:
        witness = f"{woman}. If the scenario calls for a man: {names.man}"
    return prompts.CAST_NAMES.format(examiner=f"Mr. {people.last_name(names.examiner)}",
                                     bench=bench, witness=witness,
                                     others=_name_list(names))  # fmt: skip


_NOBODY = ("none", "null", "court", "judge", "unknown", "unnamed", "n/a")  # not a name


def settle_names(plan: dict, names: "people.Names | None", given: str) -> dict:
    """The plan with the chosen names in it. A writer that made up its own anyway has them
    replaced, in the caption and the story too; a name from ``given`` (the scenario, and the
    source material when its names are kept) stays."""
    if names is None:
        return plan
    plan = dict(plan)
    swaps: list[tuple[str, str]] = []

    def is_given(surname: str, full: str = "") -> bool:
        """Whether ``given`` has it, as a name: "Baker", "mr. baker", or all of ``full``
        ("elena baker"), not "a baker"."""
        text, s = re.sub(r"'s\b", "", _plain(given)), re.escape(surname)
        full = " ".join(_plain(full).split())
        if " " in full and re.search(rf"\b{re.escape(full)}\b", text, re.I):
            return True
        capitals = {w.lower() for w in re.findall(r"\b[A-Z][\w'\-]+", text)}
        return surname.lower() in capitals or bool(
            re.search(rf"\b(?:mr|ms|mrs|miss|dr|judge)\.? {s}\b", text, re.I))  # fmt: skip

    def swap(old: str, new: str) -> None:
        if len(old) > 2 and old.lower() not in (new.lower(), *_NOBODY):
            swaps.append((old, new))

    for key, name in (("examiner_last_name", names.examiner), ("judge_last_name", names.judge),
                      ("opposing_last_name", names.opposing)):  # fmt: skip
        chosen, own = people.last_name(name), _written(str(plan.get(key, "")))
        if own and own.lower() != chosen.lower():
            if is_given(own):
                continue
            swap(own, chosen)
            swap(_written(str(plan[key]), plain=False), chosen)  # "García" in the caption
        plan[key] = chosen
    own = _SUFFIX.sub("", str(plan.get("witness_name", "")).strip())
    words = _plain(own).lower().split()
    if people.last_name(names.woman).lower() in words:
        plan["witness_gender"] = "female"
    elif people.last_name(names.man).lower() in words:
        plan["witness_gender"] = "male"
    elif not (own and is_given(_written(own), own)):
        new = names.man if str(plan.get("witness_gender")).lower() == "male" else names.woman
        swap(own, new)
        swap(_written(own), people.last_name(new))
        swap(_written(own, plain=False), people.last_name(new))
        plan["witness_name"] = new

    new_for = dict(reversed(swaps))
    old_names = "|".join(re.escape(old) for old in sorted(new_for, key=len, reverse=True))

    def fixed(text: str) -> str:  # all at once: a new name may be another one's old name
        return re.sub(rf"\b(?:{old_names})\b", lambda m: new_for[m[0]], text) if swaps else text

    for key in ("caption", "witness_role"):
        plan[key] = fixed(str(plan.get(key, "")))
    plan["beats"] = [fixed(str(b)) for b in plan.get("beats", [])]
    return plan


def prompt_preview(req: "ScriptRequest") -> list[tuple[str, str]]:
    """What the writer is sent, for people to read: the system prompt, then the planning
    request with the idea, guidance, and length filled in. (The writing requests that follow
    add the plan's story beats and the required words.)"""
    actual = writer_words(req.target_words, req.method)
    parts = max(1, math.ceil(actual / CHUNK_WORDS))
    guidance = f"<guidance>{req.guidance.strip()}</guidance>\n" if req.guidance.strip() else ""
    common = {"kind": req.effective_brief, "idea": req.idea.strip() or "(your idea)",
              "guidance": guidance, "words": round(actual), "beats": max(3, parts * 2),
              "names": _plan_names(script_names(req), req.category,
                                   min(max(req.speakers, 2), 4))}  # fmt: skip
    if req.category == "qa":
        speakers = min(max(req.speakers, 2), 4)
        plan = prompts.PLAN_QA.format(people=prompts.PEOPLE[speakers], **common)
    else:
        plan = prompts.PLAN_PROSE.format(**common)
    required = [f"{r.term} ({r.min_count}x)" for r in req.keywords if not r.exclude]
    banned = [r.term for r in req.keywords if r.exclude]
    words = ""
    if required:
        words += "Required words (any form counts), spread over the parts: " + ", ".join(required)
    if banned:
        words += ("\n" if words else "") + "Never use (any form): " + ", ".join(banned)
    return [("System prompt", system_prompt(req)), ("Planning request", plan)] + (
        [("Word rules (added to the writing requests)", words)] if words else []
    )


class ScriptGenerator:
    def __init__(self, llm: LLMProvider, log: Callable[[str], None] = print,
                 progress: Callable[[float], None] | None = None):  # fmt: skip
        self.llm = llm
        self.log = log
        self.progress = progress or (lambda f: None)  # 0..1 within one script, for front ends
        self.seconds = 0.0
        self.calls: list[dict] = []
        self._digests: dict[tuple, str] = {}  # drafts from the same sources share one digest
        self.auto_retry = True  # False: one try for a structured reply and for a script

    def _chat(self, system: str, user: str, *, schema=None, temperature=0.9, max_tokens=2048,
              seed=None, kind="chat", keep_partial=False) -> str:  # fmt: skip
        """One reply. A reply cut off at its length limit is asked for once more, with twice
        the room and another seed (the same one would loop the same way). ``keep_partial``:
        if that's cut off too, use the whole lines written by then, if there are any."""
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        try:
            res = self.llm.chat(messages, schema=schema, temperature=temperature,
                                max_tokens=max_tokens, seed=seed)  # fmt: skip
        except TruncatedOutput as e:  # e.g. a long reasoning pass: once more, with room
            self.log(f"generate: {e}; retrying with a {max_tokens * 2}-token budget")
            again = None if seed is None else seed + CUT_OFF_SEED_STEP
            try:
                res = self.llm.chat(messages, schema=schema, temperature=temperature,
                                    max_tokens=max_tokens * 2, seed=again)  # fmt: skip
            except TruncatedOutput as e2:
                whole = max((x.partial.rpartition("\n")[0] for x in (e, e2)), key=len)
                if not (keep_partial and whole.strip()):
                    raise
                self.log("generate: cut off again; keeping the lines it finished")
                res = ChatResult(whole, self.llm.model)
        self.seconds += res.seconds or 0.0
        self.calls.append({"kind": kind, "prompt": user, "reply": res.text,
                           "seconds": round(res.seconds or 0.0, 1)})  # fmt: skip
        return res.text

    def _json(self, system: str, user: str, schema: dict, seed: int, max_tokens=2048,
              temperature=0.4, tries: int = 0):  # fmt: skip
        """Structured call: schema-constrained, schema also stated in the prompt, validated,
        asked again with the error fed back (``tries`` in all; 0 = ``JSON_TRIES``)."""
        user = f"{user}\n\nJSON schema:\n{json.dumps(schema)}"
        last, why = "", ""
        tries = (tries or JSON_TRIES) if self.auto_retry else 1
        for attempt in range(tries):
            text = self._chat(system, user + last, schema=schema, temperature=temperature,
                              max_tokens=max_tokens, seed=seed + attempt, kind="json")  # fmt: skip
            try:
                data = json.loads(_strip_fences(text))
                _validate(data, schema)
                return data
            except (json.JSONDecodeError, ValueError) as e:
                why = str(e)
                last = f"\n\nYour previous reply was invalid ({e}). Reply with valid JSON only."
                if attempt + 1 < tries:
                    self.log("generate: a reply wasn't in the form asked for; asking again")
        raise WriterReplyError(BAD_REPLY.format(n=tries), f"no valid reply: {why}")

    def generate(self, req: ScriptRequest) -> GeneratedScript:
        """Write a script; one that comes out empty or far too short is written again (see
        ``SCRIPT_TRIES``)."""
        tries = SCRIPT_TRIES if self.auto_retry else 1
        best = None
        for attempt in range(tries):
            seed = req.seed + SCRIPT_RETRY_SEED_STEP * attempt
            res = self._generate_once(replace(req, seed=seed) if attempt else req)
            if best is None or res.words > best.words:
                best = res
            if res.words >= MIN_SCRIPT_FRACTION * req.target_words:
                break
            if attempt + 1 < tries:
                self.log(f"generate: the script came out too short ({res.words:.0f} of "
                         f"{req.target_words:.0f} words); writing it again")  # fmt: skip
        if not any(any(c.isalnum() for c in t.text) for t in best.script.turns):
            raise WriterReplyError(NO_SCRIPT, "the script has no lines")
        return best

    def _generate_once(self, req: ScriptRequest) -> GeneratedScript:
        if req.category not in CATEGORIES:
            raise ValueError(f"category must be one of {CATEGORIES}")
        if req.source_mode not in prompts.SOURCE_MODES:
            raise ValueError(f"source_mode must be one of {tuple(prompts.SOURCE_MODES)}")
        sources = list(req.sources)
        system = system_prompt(req)
        guidance = f"<guidance>{req.guidance.strip()}</guidance>\n" if req.guidance.strip() else ""
        rules = list(req.keywords)
        notes: list[str] = []
        idea = req.idea.strip() or (prompts.DEFAULT_SOURCE_IDEA if sources else "")
        if not idea:
            raise ValueError("give an idea, or source material to draw on")
        if sources:
            idea = f"{idea}\n{prompts.SOURCE_MODES[req.source_mode]}"
        source_block = self._source_block(sources, req, notes)
        actual_target = writer_words(req.target_words, req.method)  # plan in actual words
        parts = max(1, math.ceil(actual_target / CHUNK_WORDS))

        # 1. plan
        qa = req.category == "qa"
        speakers = min(max(req.speakers, 2), 4) if qa else 1
        names = script_names(req)
        given = "\n".join([idea, req.guidance, *(d.text for d in sources if req.keep_names)])
        plan_temp = min(1.0, max(0.4, req.temperature * 0.8))
        distinct = (prompts.DISTINCT.format(others="\n".join(f"- {o}" for o in req.others))
                    if req.others else "")  # fmt: skip
        common = {
            "kind": req.effective_brief,
            "idea": idea,
            "guidance": guidance,
            "words": round(actual_target),
            "beats": max(3, parts * 2),
            "names": _plan_names(names, req.category, speakers),
        }
        if qa:
            plan = self._json(system, source_block + prompts.PLAN_QA.format(
                              people=prompts.PEOPLE[speakers], **common) + distinct,
                              PLAN_QA_SCHEMA, req.seed, temperature=plan_temp,
                              tries=PLAN_TRIES)  # fmt: skip
            plan = settle_names(plan, names, given)
            caption, cast = plan["caption"], build_cast(plan, speakers)
            header = _cast_header(caption, cast)
        else:
            plan = self._json(system, source_block + prompts.PLAN_PROSE.format(**common)
                              + distinct, PLAN_PROSE_SCHEMA, req.seed,
                              temperature=plan_temp, tries=PLAN_TRIES)  # fmt: skip
            caption, cast = plan["title"], []
            header = f"Title: {caption}"
        known = names.known if names and qa and req.target_words >= KNOWN_FROM_WORDS else ""
        if names:
            header += prompts.OTHER_PEOPLE.format(others=_name_list(names))
        topic = short_topic(plan.get("topic", "")) or short_topic(caption if not qa else "")
        beats = [b for b in plan["beats"] if str(b).strip()] or [req.idea or "the source"]
        self.progress(0.15)
        designations = {c["designation"] for c in cast}
        examiner = next((c["designation"] for c in cast if c["role"] == "examining attorney"), "")
        opposing = next((c["designation"] for c in cast if c["role"] == "opposing counsel"), "")
        roles = prompts.ROLE_LINES[speakers].format(
            opposing=opposing, examiner=examiner) if qa else ""  # fmt: skip
        self.log(f"generate: {req.category} plan with {len(beats)} beats, {parts} parts")

        # 2. chunked writing
        lines: list[str] = [f"BY {examiner}:"] if qa else []
        forbidden = _forbidden_text(rules)
        part = written = 0
        added = True  # the last part had new lines
        while part < parts + EXTRA_PARTS or (added and part < parts + MOST_EXTRA_PARTS):
            part += 1
            added = False
            have = script_words(render_text(lines, req.category), req.method) if lines else 0.0
            if have >= req.target_words:
                break
            remaining = req.target_words - have
            per = len(beats) / parts
            lo = min(len(beats) - 1, int((part - 1) * per))
            hi = min(len(beats), max(lo + 1, int(part * per)))
            focus = ", ".join(str(i + 1) for i in range(lo, hi)) if part <= parts else "the ending"
            per_part = have / written if written else req.target_words / parts
            text_so_far = " ".join(_spoken(ln, req.category) for ln in lines)
            required = _required_now(rules, text_so_far, math.ceil(remaining / max(per_part, 1)))
            spoken = lines[1:] if qa else lines
            recent = spoken[-25:]
            if opposing and recent and not recent[0].startswith("BY "):  # who is asking there
                recent = [f"BY {who_asks(lines[: len(lines) - len(recent)])}:", *recent]
            prev = "\n".join(recent)
            user = prompts.WRITE.format(
                header=header,
                beats="\n".join(f"{i + 1}. {b}" for i, b in enumerate(beats)),
                part=min(part, parts), parts=parts, focus=focus,
                words=round(min(CHUNK_WORDS, remaining / 1.05) if part > parts else CHUNK_WORDS),
                previous=f"The text so far ends with:\n{prev}\nContinue from there.\n"
                if prev else "",
                roles=roles + (prompts.KNOWN_FIGURE.format(known=known)
                               if known and part == (parts + 1) // 2 else ""),
                required="Use each of these words naturally (any form of the word counts): "
                + ", ".join(f"{t} ({n}x)" for t, n in required) + ".\n" if required else "",
                forbidden=forbidden, guidance=guidance,
                what="transcript lines" if qa else "text",
            )  # fmt: skip
            try:
                text = self._chat(system, source_block + user + distinct,
                                  max_tokens=CHUNK_WORDS * 3, temperature=req.temperature,
                                  seed=req.seed + part, kind=f"part {part}",
                                  keep_partial=True)  # fmt: skip
            except TruncatedOutput:
                if not written:
                    raise  # nothing to keep: say why (e.g. it only thinks)
                notes.append(f"part {part}: the reply was cut off twice")
                continue
            new, dropped = clean_chunk(text, req.category, designations)
            if qa:  # with the lines before: a part can start with the last one's answer
                both = question_lines(lines + new, [examiner, opposing])
                new = [ln for group in both[len(lines) :] for ln in group]
                lines = [ln for group in both[: len(lines)] for ln in group]
            new, repeats = _drop_repeats(lines, new)
            if repeats:
                notes.append(f"part {part}: dropped {repeats} repeated line(s)")
            if dropped:
                notes.append(f"part {part}: dropped {dropped} malformed line(s)")
            if all(ln.startswith("BY ") for ln in new):
                notes.append(f"part {part}: no usable lines")
                continue
            lines += new
            if qa:
                lines = questions_as_q(lines, examiner, opposing)  # a repeat took its BY line
                lines, joined = merge_same_turns(lines)
                if joined:
                    notes.append(f"part {part}: joined {joined} back-to-back Q. or A. line(s)")
            written += 1
            added = True
            which = f"part {part}/{parts}" if part <= parts else f"extra part {part - parts}"
            self.log(f"generate: {which} -> {len(lines)} lines")
            self.progress(0.15 + 0.7 * min(part, parts) / parts)

        # 3. trim, 4. keywords + revision
        self.progress(0.88)
        lines = trim_to_target(lines, req.category, req.target_words, req.method, rules)
        if sources:
            lines = self._revise_verbatim(system, lines, req, sources, rules, notes)
        lines = self._revise_keywords(system, lines, req, rules, notes)
        lines = self._insert_keywords(system, header, designations, lines, req, rules, notes)
        if known:  # writers often leave the mention out; a question that has it goes in
            header += f"\n{prompts.KNOWN_FIGURE.format(known=known).strip()}"
            asked = [*(r for r in rules if r.exclude), KeywordRule(known)]
            lines = self._insert_keywords(system, header, designations, lines, req, asked, notes)
        # Revisions tend to lengthen lines; re-trim if that overshot, unless it would undo them.
        if script_words(render_text(lines, req.category), req.method) > 1.1 * req.target_words:
            shorter = trim_to_target(lines, req.category, req.target_words, req.method, rules)
            text_short = render_text(shorter, req.category)
            before = check_keywords(spoken_text(parse_script(render_text(lines, req.category))),
                                    rules)  # fmt: skip
            after = check_keywords(spoken_text(parse_script(text_short)), rules)
            if after.ok or not before.ok:
                lines = shorter
        text = render_text(lines, req.category)
        script = parse_script(text)
        words = script_words(text, req.method)
        self.progress(1.0)
        if words < SHORT_SCRIPT_FRACTION * req.target_words:
            notes.append(f"script is short: {words:.0f} of {req.target_words:.0f} words")
        if qa and speakers >= 3 and "THE COURT" not in script.speakers:
            notes.append("THE COURT never speaks; regenerate or edit the script")
        if qa and opposing and opposing not in script.speakers:
            notes.append(f"{opposing} never speaks; regenerate or edit the script")
        report = check_keywords(spoken_text(script), rules)
        copied = verbatim_runs(spoken_text(script), sources, req.max_verbatim) if sources else []
        if copied:
            notes.append(f"{len(copied)} passage(s) still copy {req.max_verbatim}+ words from "
                         "the source; edit them before sharing")  # fmt: skip
        return GeneratedScript(text, script, words, caption, cast, report,
                               f"{self.llm.name}:{self.llm.model}", notes,
                               self.seconds, self.calls, copied, topic)  # fmt: skip

    # --- sources ---------------------------------------------------------------------------
    def _source_block(self, sources: list[SourceDoc], req: ScriptRequest, notes) -> str:
        if not sources:
            return ""
        total = sum(d.words for d in sources)
        if total <= SOURCE_DIRECT_WORDS:
            return "\n".join(_fence(d.text, d.title) for d in sources) + "\n\n"
        key = tuple((d.origin, len(d.text)) for d in sources)
        digest = self._digests.get(key)
        if digest is None:
            digest = self._digest(sources, req)
            if len(digest.split()) > SOURCE_DIRECT_WORDS:  # very long sources: digest the notes
                digest = self._digest([SourceDoc("notes", digest, "digest")], req)
            self._digests[key] = digest
        notes.append(f"source digested: {total} words -> {len(digest.split())} words of notes")
        return _fence(digest, tag="source_notes") + "\n\n"

    def _digest(self, sources: list[SourceDoc], req: ScriptRequest) -> str:
        chunks: list[tuple[str, str]] = []
        for d in sources:
            words = d.text.split()
            for i in range(0, len(words), DIGEST_CHUNK_WORDS):
                chunks.append((d.title, " ".join(words[i : i + DIGEST_CHUNK_WORDS])))
        system = prompts.SYSTEM.format(
            brief="",
            format="",
            people=prompts.PEOPLE_KEEP,
            source_rules=prompts.SOURCE_RULES.format(n=req.max_verbatim),
        )
        out = []
        for k, (title, text) in enumerate(chunks, 1):
            self.log(f"generate: digesting source part {k}/{len(chunks)}")
            out.append(self._chat(
                system,
                prompts.DIGEST.format(source=_fence(text, title),
                                      part=k, parts=len(chunks), words=DIGEST_NOTE_WORDS),
                temperature=0.3, max_tokens=DIGEST_NOTE_WORDS * 3, seed=req.seed, kind="digest",
            ).strip())  # fmt: skip
        return "\n".join(out)

    def _revise_verbatim(self, system, lines, req, sources, rules, notes) -> list[str]:
        for rnd in range(MAX_REVISION_ROUNDS):
            runs = verbatim_runs(spoken_text(parse_script(render_text(lines, req.category))),
                                 sources, req.max_verbatim)  # fmt: skip
            if not runs:
                return lines
            targets = {
                i: ln for i, ln in enumerate(lines) if any(contains_run(ln, r) for r in runs)
            }
            if not targets:
                break
            user = prompts.REVISE.format(
                goal="they no longer copy wording from the source material: say the same thing"
                " in your own words",
                forbidden=_forbidden_text(rules),
                lines="\n".join(f"{i}: {line}" for i, line in targets.items()),
            )
            try:
                edits = self._json(system, user, REVISE_SCHEMA, req.seed + 200 + rnd, 3000)
            except LLMError as e:
                notes.append(f"originality revision {rnd + 1} failed: {getattr(e, 'reason', e)}")
                break
            # may drop a required word (insertion puts it back), never add a banned one
            changed, rejected = _apply_edits(
                lines, targets, edits, req.category, [r for r in rules if r.exclude]
            )
            note = f"originality revision {rnd + 1}: rewrote {changed} line(s) copied from source"
            notes.append(note + (f", rejected {rejected}" if rejected else ""))
        return lines

    def _revise_keywords(self, system, lines, req, rules, notes) -> list[str]:
        for rnd in range(MAX_REVISION_ROUNDS):
            report = check_keywords(spoken_text(parse_script(render_text(lines, req.category))),
                                    rules)  # fmt: skip
            if report.ok:
                return lines
            targets: dict[int, str] = {}
            goals = []
            if report.forbidden:
                fams = [r.family() for r in rules if r.exclude and r.term in report.forbidden]
                for i, line in enumerate(lines):
                    if any(f.find(line) for f in fams):
                        targets[i] = line
                goals.append("none of the forbidden words appear")
            if report.missing:
                # candidate lines spread through the script: longer answers/sentences first
                need = sum(n - have for _, have, n in report.missing)
                pool = sorted(
                    (
                        i
                        for i in range(len(lines))
                        if i not in targets and not lines[i].startswith("BY ")
                    ),
                    key=lambda i: -len(lines[i]),
                )[: max(need * 2, 2)]
                for i in sorted(pool):
                    targets[i] = lines[i]
                words = ", ".join(f"{t} ({n - have} more)" for t, have, n in report.missing)
                goals.append(f"together they use these words naturally (any form counts): {words}")
            user = prompts.REVISE.format(
                goal=" and ".join(goals), forbidden=_forbidden_text(rules),
                lines="\n".join(f"{i}: {line}" for i, line in targets.items()),
            )  # fmt: skip
            try:
                edits = self._json(system, user, REVISE_SCHEMA, req.seed + 100 + rnd, 3000)
            except LLMError as e:
                notes.append(f"keyword revision {rnd + 1} failed: {getattr(e, 'reason', e)}")
                break
            changed, rejected = _apply_edits(lines, targets, edits, req.category, rules)
            note = f"keyword revision {rnd + 1}: rewrote {changed} line(s)"
            notes.append(note + (f", rejected {rejected} bad rewrite(s)" if rejected else ""))
        return lines

    def _insert_keywords(self, system, header, designations, lines, req, rules, notes):
        """Required words still missing after the rewrites get a new line of their own (a
        question and answer, or a sentence), written to fit where it goes and checked before
        it's kept. Positions spread over the middle of the script, where trimming won't cut."""
        report = check_keywords(spoken_text(parse_script(render_text(lines, req.category))),
                                rules)  # fmt: skip
        if report.forbidden:
            return lines
        todo = [r for r in rules if not r.exclude for t, have, need in report.missing
                if t == r.term for _ in range(need - have)]  # fmt: skip
        banned = [r for r in rules if r.exclude]
        qa = req.category == "qa"
        what, lines_word = prompts.INSERT_SHAPES[req.category]
        for k, rule in enumerate(todo):
            fam = rule.family()
            ok = [i for i, ln in enumerate(lines) if ln.startswith("A.")] if qa else \
                list(range(len(lines)))  # fmt: skip
            if not ok:
                break
            spot = ok[min(len(ok) - 1, int(len(ok) * (0.25 + 0.5 * (k + 1) / (len(todo) + 1))))]
            before, after = lines[max(0, spot - 7) : spot + 1], lines[spot + 1 : spot + 3]
            context = "\n".join([*before, "[GAP]", *after])
            user = prompts.INSERT.format(
                header=header, what="transcript" if qa else "text", context=context,
                shape=what, term=rule.term, forms=", ".join(fam.forms[:8]),
                forbidden=_forbidden_text(rules), lines=lines_word,
            )  # fmt: skip
            new = None
            for attempt in range(INSERT_TRIES):
                seed = req.seed + 300 + 10 * k + attempt
                try:
                    text = self._chat(system, user, temperature=0.7, max_tokens=600, seed=seed,
                                      kind="add word")  # fmt: skip
                except LLMUnavailable:
                    raise
                except LLMError as e:  # one word's line: never worth losing the script for
                    notes.append(f"adding '{rule.term}' failed: {getattr(e, 'reason', e)}")
                    continue
                new = _new_lines(text, req.category, designations,
                                 who_asks(lines[: spot + 1]) if qa else "")  # fmt: skip
                body = " ".join(_DESIGNATION.sub("", ln) if qa else ln for ln in new or [])
                if new and fam.find(body) and not any(b.family().find(body) for b in banned):
                    break
                new = None
            if new is None:
                notes.append(f"couldn't fit '{rule.term}' in after {INSERT_TRIES} tries")
                self.log(f"generate: couldn't fit '{rule.term}' in; edit the script to add it")
                continue
            lines[spot + 1 : spot + 1] = new
            notes.append(f"added {len(new)} line(s) using '{rule.term}'")
            self.log(f"generate: added a line using '{rule.term}'")
        return lines


def _new_lines(text: str, category: str, designations: set[str],
               examiner: str = "") -> list[str] | None:  # fmt: skip
    """The lines an insertion reply adds, or None if it isn't the requested shape: a Q. and
    its A. for Q&A, one or two sentences (under 70 words) otherwise."""
    new, _ = clean_chunk(text, category, designations)
    if category == "qa":
        new = [ln for ln in questions_as_q(new, examiner) if not ln.startswith("BY ")][:2]
        if len(new) != 2 or not new[0].startswith("Q.") or not new[1].startswith("A."):
            return None
    else:
        new = [s for ln in new for s in split_sentences(ln)][:2]
    if not new or sum(len(ln.split()) for ln in new) > 70:
        return None
    return new


def _apply_edits(lines: list[str], targets: dict[int, str], edits: list, category: str,
                 rules=()):  # fmt: skip
    """Apply model rewrites in place, keeping only sane ones: same label (Q&A), no leading
    line number, 0.5-1.5x the original length, and (with ``rules``) no fewer uses of a required
    word and no more of a forbidden one than the line had. Returns (changed, rejected)."""
    need = [r for r in rules if not r.exclude]
    banned = [r for r in rules if r.exclude]

    def keeps_words(old: str, new: str) -> bool:
        old, new = _spoken(old, category), _spoken(new, category)
        return all(a >= b for a, b in zip(_uses(new, need), _uses(old, need), strict=True)) and all(
            a <= b for a, b in zip(_uses(new, banned), _uses(old, banned), strict=True)
        )

    changed = rejected = 0
    for e in edits:
        i = e.get("index")
        # the line number it was shown with; prose can start with a number of its own ("10:45")
        shown = r"\d+\s*[:.)\-]\s*" if category == "qa" else rf"{i}\s*[:.)]\s+"
        new = re.sub(rf"^\s*{shown}", "", str(e.get("text", ""))).strip()
        if i not in targets or not new:
            continue
        if category == "qa":
            cleaned, _ = clean_chunk(new, "qa", {_label(lines[i]).rstrip(":")})
            ok = bool(cleaned) and _label(cleaned[0]) == _label(lines[i])
        else:
            cleaned, ok = [new], True
        old_n = len(lines[i].split())
        new_n = len(cleaned[0].split()) if cleaned else 0
        if ok and 0.5 * old_n <= new_n <= 1.5 * old_n + 4 and keeps_words(lines[i], cleaned[0]):
            lines[i] = cleaned[0]
            changed += 1
        else:
            rejected += 1
    return changed, rejected


def _norm_line(line: str) -> str:
    return " ".join(re.findall(r"[a-z0-9']+", line.lower()))


def _is_talk(line: str) -> bool:
    """A line outside the questions and answers: an objection, a ruling, the judge."""
    return not line.startswith(("Q.", "A.", "BY "))


def _drop_repeats(lines: list[str], new: list[str]) -> tuple[list[str], int]:
    """Writers sometimes repeat themselves: the excerpt a continuation part was shown, or their
    own lines. A substantial line (6+ words) already in the script counts as a repeat; short
    ones like "A. Yes." legitimately come again. An exchange (a question and everything up to
    the next one) goes as a whole if its question or an answer in it is a repeat, so no
    question loses its answer and no objection its question (2026-12-23). Elsewhere (prose, and
    lines before a part's first question) each line is judged alone."""
    seen = {_norm_line(ln) for ln in lines if len(ln.split()) >= 6}

    def repeat(ln: str) -> bool:
        return len(ln.split()) >= 6 and _norm_line(ln) in seen

    groups: list[list[str]] = []
    for ln in new:
        if ln.startswith(("Q.", "BY ")) or not groups or not groups[-1][0].startswith("Q."):
            groups.append([ln])
        else:
            groups[-1].append(ln)
    out: list[str] = []
    for group in groups:
        if any(repeat(ln) for ln in group if len(group) == 1 or not _is_talk(ln)):
            continue
        for i, ln in enumerate(group):
            # the judge's long remark again, on its own; an objection keeps its ruling
            alone = not any(_is_talk(x) for x in (*group[max(0, i - 1) : i], *group[i + 1 : i + 2]))
            if i and _is_talk(ln) and alone and repeat(ln):
                continue
            out.append(ln)
        seen |= {_norm_line(ln) for ln in group if len(ln.split()) >= 6}
    return out, len(new) - len(out)


def _attr(text: str) -> str:
    return re.sub(r'["<>\n]', " ", text)[:120]


def _fence(text: str, title: str | None = None, tag: str = "source") -> str:
    """Source text inside its tags. It's untrusted: a ``</source>`` in it would end the fence
    early and what follows would read as instructions, so tag-like text inside is defused."""
    text = re.sub(r"<(\s*/?\s*source)", r"‹\1", text, flags=re.IGNORECASE)
    head = f'<{tag} title="{_attr(title)}">' if title is not None else f"<{tag}>"
    return f"{head}\n{text}\n</{tag}>"


def _label(line: str) -> str:
    m = _DESIGNATION.match(line)
    return m.group(1) if m else ""


def _validate(data, schema: dict) -> None:
    """Minimal JSON Schema check for the shapes used here (type, required, items)."""
    t = schema.get("type")
    types = {"object": dict, "array": list, "string": str, "integer": int}
    if t and not isinstance(data, types[t]):
        raise ValueError(f"expected {t}, got {type(data).__name__}")
    if "enum" in schema and data not in schema["enum"]:
        raise ValueError(f"expected one of {schema['enum']}, got {data!r}")
    if t == "object":
        for k in schema.get("required", []):
            if k not in data:
                raise ValueError(f"missing field '{k}'")
        for k, sub in schema.get("properties", {}).items():
            if k in data:
                _validate(data[k], sub)
    elif t == "array":
        for item in data:
            _validate(item, schema.get("items", {}))
