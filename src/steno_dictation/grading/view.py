"""Showing a grade: the student's transcript with each error marked and numbered (what they
wrote in red, what the key has in green brackets), the list of errors, and the score. One
HTML page serves the app's viewer and the printable copy saved with each attempt; ``text``
is the CLI's version."""

from datetime import datetime
from html import escape

from steno_dictation.grading.grade import KINDS, Grade, Mark, percent
from steno_dictation.grading.rules import PRESET_NAMES

LIGHT = {"text": "#1f2328", "bg": "#ffffff", "error": "#c62828", "fix": "#1b7f3b",
         "muted": "#6e7781", "border": "#d0d7de", "pass": "#1b7f3b", "fail": "#c62828"}  # fmt: skip


def score_line(g: Grade) -> str:
    """ "96.4%, passed: 32 errors (45 allowed) in 900 words" """
    verdict = "passed" if g.passed else "not passed yet"
    words = f"{g.words:,.0f} {'words' if g.words_basis == 'key' else 'words dictated'}"
    return (f"{percent(g.accuracy)}%, {verdict}: {g.errors} error{'s' * (g.errors != 1)} "
            f"({g.allowed} allowed at {g.rules.pass_percent:g}%) in {words}")  # fmt: skip


def scores_text(scores: dict) -> str:
    """The three named grades (``history.Attempt.scores``), one line each."""
    lines = ["The same transcript by each set of rules:"]
    for name, s in scores.items():
        lines.append(f"  {PRESET_NAMES[name] + ':':20} {percent(s['accuracy']):>5}%  "
                     f"{s['errors']} error{'s' * (s['errors'] != 1)}, "
                     f"{'passed' if s['passed'] else 'not passed yet'}")  # fmt: skip
    return "\n".join(lines)


def _describe(m: Mark) -> str:
    if m.kind == "dropped":
        return f"Dropped “{m.expected}”"
    if m.kind == "added":
        return f"Added “{m.written}”"
    if m.kind == "transposed":
        return f"“{m.written}” is out of order"
    if m.kind == "punctuation" and not m.expected.strip(".?!,") and m.note:
        return m.note
    head = m.note or KINDS.get(m.kind, m.kind)
    if m.kind == "speaker" and not m.written:
        return f"Missing speaker “{m.expected}”"
    if m.kind == "speaker" and not m.expected:
        return f"Added speaker “{m.written}”"
    return f"{head}: “{m.written}” for “{m.expected}”"


def text(g: Grade, title: str = "") -> str:
    lines = [f"Graded: {title}" if title else "Graded transcript", score_line(g),
             g.rules.describe(), ""]  # fmt: skip
    lines += [f"Note: {n}" for n in g.notes]
    by_kind = g.by_kind()
    if by_kind:
        lines.append("Errors by kind: " + ", ".join(f"{KINDS[k].lower()} {n}"
                                                  for k, n in by_kind.items()))  # fmt: skip
    lines.append("")
    for m in g.marks:
        if m.counted:
            line = g.attempt.count("\n", 0, m.attempt_span[0]) + 1
            lines.append(f"{m.n:4}. line {line:<4} {_describe(m)}")
    return "\n".join(lines) + "\n"


def _marked(g: Grade, c: dict, marks: list[Mark]) -> str:
    """The transcript as HTML with every one of ``marks`` in place."""
    out, pos = [], 0
    for m in sorted(marks, key=lambda m: (m.attempt_span[0], m.attempt_span[1])):
        s, e = m.attempt_span
        if s < pos:  # overlaps the last mark (rare): show it as a note at the end of it
            s = e = max(pos, e)
        out.append(escape(g.attempt[pos:s]))
        num = f"<sup style='color:{c['error']}'>{m.n}</sup>" if m.counted else ""
        fix = escape(m.expected) if m.expected else escape(m.note)
        if not m.counted:
            out.append(f"<span style='color:{c['muted']}; text-decoration: underline dotted'>"
                       f"{escape(g.attempt[s:e])}</span>")  # fmt: skip
        elif s == e:  # something missing here
            out.append(f"<span style='color:{c['fix']}'>[{fix}]</span>{num}")
        elif m.kind == "added":
            out.append(f"<span style='color:{c['error']}; text-decoration: line-through'>"
                       f"{escape(g.attempt[s:e])}</span>{num}")  # fmt: skip
        else:
            shown = f"<span style='color:{c['fix']}'>[{fix}]</span>" if fix and \
                m.kind != "transposed" else ""  # fmt: skip
            out.append(f"<span style='color:{c['error']}; text-decoration: underline'>"
                       f"{escape(g.attempt[s:e])}</span>{shown}{num}")  # fmt: skip
        pos = max(pos, e)
    out.append(escape(g.attempt[pos:]))
    return "".join(out).replace("\n", "<br>")


def html_page(g: Grade, title: str = "", when: datetime | None = None,
              colors: dict | None = None, header: bool = True,
              most: int | None = None) -> str:  # fmt: skip
    """``header``: the title, rules, score, and notes on top (the app shows those itself).
    ``most``: mark only that many differences (and say so); the transcript is always whole."""
    c = {**LIGHT, **(colors or {})}
    verdict_color = c["pass"] if g.passed else c["fail"]
    marks = g.marks[:most]
    left_out = (
        f"<p><b>There are too many errors to show them all here: only the first {len(marks):,} "
        "differences are marked. The score counts every one, and so does the printable copy you "
        "can open once this result is saved.</b></p>"
        if len(marks) < len(g.marks)
        else ""
    )
    rows = "".join(
        f"<tr><td style='color:{c['error']}'>{m.n}</td><td>{escape(_describe(m))}</td></tr>"
        for m in marks
        if m.counted
    )
    by_kind = ", ".join(f"{KINDS[k].lower()} {n}" for k, n in g.by_kind().items())
    notes = "".join(f"<p style='color:{c['muted']}'>{escape(n)}</p>" for n in g.notes)
    stamp = f" · {when:%B %d, %Y %I:%M %p}" if when else ""
    name = escape(title or "Graded transcript")
    top = (
        f"""<h2 style="margin-bottom:2px">{name}</h2>
<p style="color:{c["muted"]}; margin-top:0">{escape(g.rules.describe())}{escape(stamp)}</p>
<p style="font-size:15pt; color:{verdict_color}"><b>{escape(score_line(g))}</b></p>
{f"<p>Errors by kind: {escape(by_kind)}</p>" if by_kind else ""}{notes}"""
        if header
        else ""
    )
    return f"""<html><head><meta charset="utf-8"><title>{name}</title></head>
<body style="color:{c["text"]}; background:{c["bg"]}; font-family: 'Segoe UI', sans-serif;">
{top}
<p style="color:{c["muted"]}">Red underline: what you wrote that's wrong; green [brackets]: what
the answer key has; red strike-through: an added word; dotted gray: a difference that isn't
counted with these rules. Numbers count the errors.</p>
{left_out}
<div style="font-family: Consolas, 'Courier New', monospace; font-size: 11pt; line-height: 160%;
border: 1px solid {c["border"]}; padding: 10px">{_marked(g, c, marks)}</div>
{f"<h3>Errors</h3><table cellpadding='3'>{rows}</table>" if rows else "<h3>No errors.</h3>"}
</body></html>"""
