"""Step 4, Pick voices & speed: the voices, and which recordings to make (any draft or whole set, at
any WPM and length). Making them is step 5 (``make.py``; split 2026-11-01). On screen a take
is called a recording: one script read at one speed. The page id stays "audio"."""

import re
import time
from dataclasses import fields
from pathlib import Path

from PySide6.QtCore import Qt

from steno_dictation.gui.forms import number
from steno_dictation.gui.learn import HelpDot, LearnMore
from steno_dictation.gui.pages.base import Page, register
from steno_dictation.gui.pickers import VoicePicker
from steno_dictation.gui.widgets import (
    Card,
    Missing,
    MoreOptions,
    RecordList,
    button,
    hbox,
    label,
)
from steno_dictation.jobs import DraftSpec, Variant, follows_script, speed_mismatch

SHORT_TYPES = {"qa": "Q&A", "jury_charge": "Jury charge", "literary": "Literary"}
MOST_SCRIPTS = next(f.metadata["hi"] for f in fields(DraftSpec) if f.name == "count")
COUNTED_AS = {"actual": "Actual words", "both": "Both (2 recordings)"}  # empty = NCRA


def _file_label(script: str) -> str:
    """An earlier script, by folder and date: "qa-2 (Oct 21)"."""
    p = Path(script)
    try:
        day = time.strftime("%b %d", time.localtime(p.stat().st_mtime))
    except OSError:
        day = "missing"
    return f"{p.parent.name} ({day})"


def describe_take(v, job=None) -> str:
    """One recording, in words: "qa-2 at 225 WPM" (a script file: "qa-2 (Oct 21) at ...").
    With the (parsed) job, a recording of one of its scripts says whether that's the script's
    speed: "qa-2 at 225 WPM (the script's speed)", "qa-2 at 260 WPM (written for 225)"."""
    what = v.draft or (_file_label(v.script) if v.script else "a new script")
    mins = f", {v.minutes:g} min" if v.minutes else ""
    unit = " in actual words" if v.method == "actual" else ""
    spec = job.draft_index().get(v.draft, (None,))[0] if job and v.draft else None
    speed = ""
    if spec is not None:
        speed = " (the script's speed)" if v.wpm == spec.wpm else f" (written for {spec.wpm:g})"
    return f"{what} at {v.wpm:g} WPM{unit}{speed}{mins}"


def script_set(drafts, ref) -> dict | None:
    """The script set (a ``drafts`` record) a take's ``draft`` names: the set itself (qa) or
    one script in it (qa-2)."""
    if not isinstance(ref, str) or not ref:
        return None
    sets = [d for d in drafts or [] if isinstance(d, dict) and d.get("name")]
    exact = [d for d in sets if d["name"] == ref]  # a set called "qa-2" wins over qa's 2nd
    return next(iter(exact), None) or next(
        (d for d in sets if re.fullmatch(rf"{re.escape(d['name'])}-\d+", ref)), None
    )


@register
class AudioPage(Page):
    page_id = "audio"
    title = "Pick voices & speed"
    subtitle = "Choose which scripts to record, and how fast."
    icon = "ph.speaker-high"
    step, order, editing = 4, 30, True
    tips = """**A recording** (a *take*, in court-reporting terms) is one audio file: a script
read at a set speed. Pick one script (*qa-2*) or a whole set (*qa · all 3 scripts*) to make
one recording of each script in it. Add a row for each speed you want, e.g. the same scripts
at 180, 200, and 225.

**Speed (WPM)** of a recording of your scripts is the WPM they were written for (step 2,
Write script), and it's locked: a script written for 5 minutes at 225 WPM is read at 225 and runs 5
minutes. To read it at another speed, press *Unlock* and set your own. More than 10% off the
script's speed, the recording runs noticeably longer or shorter than planned, and a warning
says by how much. *Lock* goes back to the script's speed.

Speed is timed the way a test is: words ÷ the whole time, pauses included. The voices talk
faster than that between pauses (about 245 WPM in a 225 recording), so a recording can sound
faster than its number. Play recordings (step 6) shows both.

**Counted as**: what a word is. *NCRA* counts 1.4 syllables as a word (the court-reporting
standard). *Actual words* counts words as written: the speed most people picture. *Both*
makes two recordings of the same text, one paced each way, so you can hear the difference.

**Minutes** trims a longer script to that length. Leave it on *whole* to use all of it.

**Voices**: the app gives each speaker a voice that matches who they are. *More options*
on the *Voices* card chooses the voice engine, the program that does the speaking.
*More options* on *Recordings* lets one recording use another engine, have its own *Name*,
or use a *Script file* you opened in Review script.

Then **Generate audio/video** (step 5) records them."""

    def __init__(self, state, parent=None):
        super().__init__(state, parent)
        src = "page:audio"
        self.src = src
        from steno_dictation.tts import ENGINES

        self.voice = VoicePicker(state, self)
        self.voice.combo.setMinimumWidth(320)
        # the voices: chosen by the app; the engine is an expert choice (its own More options)
        self.voice_more = MoreOptions(state, "voices", "Choose the <b>voice engine</b>: the "
                                      "program that reads the scripts aloud. Most people "
                                      "never need to change it.")  # fmt: skip
        voices = Card("Voices", "The app gives each speaker (attorney, witness, judge) a "
                      "natural voice that matches who they are.",
                      action=self.voice_more)  # fmt: skip
        self.engine_label = label("Voice engine", "label", wrap=False)
        self.engine_label.setToolTip(self.voice.combo.toolTip())
        self.engine_help = HelpDot(
            state, "engines",
            "The voice engine is the program that reads scripts aloud. ★ marks the one "
            "that suits this computer.")  # fmt: skip
        voices.body.addLayout(hbox(self.engine_label, self.voice.combo, self.engine_help, None))
        voices.body.addWidget(self.voice.note)
        self.voice_more.toggled.connect(self._show_engine)
        self._show_engine(self.voice_more.isChecked())

        self.takes = RecordList(
            state, Variant, ("variants",),
            [("draft", "Script", 150), ("script", "Script file", 150),
             ("wpm", "Speed (WPM)", 84), ("method", "Counted as", 130),
             ("minutes", "Minutes", 72), ("category", "Type", 110), ("speakers", "Voices", 60),
             ("engine", "Voice engine", 104), ("name", "Name", 76)],
            new_record=self._new_take, source=src, add_text="Add a recording",
            choices={"draft": self._script_choices, "script": self._file_choices,
                     "engine": lambda: list(ENGINES), "method": lambda: list(COUNTED_AS)},
            choice_labels={"category": SHORT_TYPES, "draft": self._draft_labels,
                           "script": self._file_labels, "method": COUNTED_AS,
                           "engine": self._engine_labels},
            none_labels={"draft": "(a new script)", "engine": "(the usual one)",
                         "minutes": "whole", "script": "(none)", "method": "NCRA"},
            row_rules=self._hidden_fields,
            align_rows=False,  # most takes use a draft: let their rows stay compact
            advanced={"engine", "name", "script"}, on_change=self._take_changed,
            row_locked=self._locked_fields, row_note=self._speed_note,
            row_action=self._lock_action, on_row_action=self._toggle_lock,
        )  # fmt: skip
        self.summary = label("", "caption")
        self.more = MoreOptions(state, "recordings", "Show each recording's own <b>Voice "
                                "engine</b> (instead of the one under Voices), its "
                                "<b>Name</b>, and <b>Script file</b> (an earlier script you "
                                "opened in Review script).")  # fmt: skip
        self.more.toggled.connect(self.takes.set_advanced)
        self.takes.set_advanced(self.more.isChecked())
        takes = Card("Recordings", "Each row is a script read at a speed. Add a row for "
                     "each speed you want.", action=self.more)  # fmt: skip
        takes.body.addWidget(self.takes)
        takes.body.addWidget(self.summary)
        takes.body.addLayout(hbox(LearnMore(
            state, "glossary", "How speed is counted",
            "WPM, NCRA syllabic counting, and actual words. Opens Help.",
        ), None))  # fmt: skip

        self.next_btn = button("Next: make them", "primary", "ph.arrow-right")
        self.next_btn.clicked.connect(lambda: self.state.navigate.emit("make"))
        self.missing = Missing(state)  # no voice engine or voice data (2026-11-21)
        self.content.addWidget(self.missing)
        for w in (takes, voices):
            self.content.addWidget(w)
        self.content.addWidget(self.next_btn, 0, Qt.AlignmentFlag.AlignLeft)

        state.system.updated.connect(self._show_missing)
        state.settings_changed.connect(self._show_missing)  # step 5: where they're made
        self._show_missing()
        state.job_changed.connect(self._on_job_changed)
        state.validation_changed.connect(self._update)
        self._update()

    def _show_missing(self) -> None:
        from steno_dictation.service import missing
        from steno_dictation.service.compute import runpod_only

        self.missing.show_need(missing.voices(
            runpod_only(), self.state.compute() == "runpod",
            bool(self.state.system.keys.get("runpod"))))  # fmt: skip

    def _new_take(self) -> dict:
        """A recording of the first script set, at its speed (locked), or one that writes its
        own script at 225 WPM."""
        sets = [d.get("name") for d in self.state.get("drafts") or [] if d.get("name")]
        return {"draft": sets[0], "wpm_locked": True} if sets else {"wpm": 225}

    # --- the speed lock: a recording of a script set reads it at the set's WPM ----------------
    def _script_speed(self, rec: dict) -> tuple[float, float] | None:
        """(minutes, WPM) of the script set a take reads, or None (a script file, or a script
        written just for it: its own WPM is the only one)."""
        d = None if rec.get("script") else script_set(self.state.get("drafts"), rec.get("draft"))
        if d is None:
            return None
        return number(d.get("minutes"), DraftSpec.minutes), number(d.get("wpm"), DraftSpec.wpm)

    def _is_locked(self, rec: dict) -> bool:
        speed = self._script_speed(rec)
        return speed is not None and follows_script(rec.get("wpm_locked"), rec.get("wpm"),
                                                    speed[1])  # fmt: skip

    def _locked_fields(self, rec: dict) -> dict:
        speed = self._script_speed(rec)
        return {"wpm": speed[1]} if speed and self._is_locked(rec) else {}

    def _speed_note(self, rec: dict) -> tuple[str, str | None]:
        speed = self._script_speed(rec)
        if speed is None:
            return "", None
        minutes, wpm = speed
        if self._is_locked(rec):
            return (f"{wpm:g} WPM, the same as the script (written for {minutes:g} minutes at "
                    f"{wpm:g} WPM in step 2, Write script).", None)  # fmt: skip
        own = number(rec.get("wpm"), Variant.wpm)
        take_minutes = rec.get("minutes")
        warning = speed_mismatch(minutes, wpm, own, number(take_minutes, None))
        if warning:
            return f"⚠ {warning} Press Lock to read it at the script's speed.", "warn"
        return f"Your own speed. The script was written for {wpm:g} WPM.", None

    def _lock_action(self, rec: dict) -> tuple[str, str, str] | None:
        speed = self._script_speed(rec)
        if speed is None:
            return None
        if self._is_locked(rec):
            return ("Unlock", "ph.lock-simple",
                    "Locked to the script's speed. Unlock to read this script at another "
                    "speed; the recording then runs longer or shorter than the script was "
                    "written for.")  # fmt: skip
        return ("Lock", "ph.lock-simple-open",
                f"Read the script at the speed it was written for ({speed[1]:g} WPM), and "
                "follow it if that changes in step 2, Write script.")  # fmt: skip

    def _toggle_lock(self, row: int) -> None:
        recs = self.takes.records()
        if row >= len(recs) or (speed := self._script_speed(recs[row])) is None:
            return
        if self._is_locked(recs[row]):  # unlock: its own speed starts at the script's
            self.takes.set_fields(row, {"wpm_locked": False, "wpm": speed[1]})
        else:
            self.takes.set_fields(row, {"wpm_locked": True, "wpm": None})

    def _take_changed(self, row: int, field: str, old, new) -> None:
        """A take switched to a script set is locked to its speed; one switched away from a
        set keeps the speed it had (it no longer has a script's to follow)."""
        if field != "draft":
            return
        rec = self.takes.records()[row]
        before = script_set(self.state.get("drafts"), old)
        if self._script_speed(rec) is not None and "wpm_locked" not in rec:
            self.takes.set_fields(row, {"wpm_locked": True, "wpm": None})
        elif self._script_speed(rec) is None and before is not None:
            was = number(before.get("wpm"), DraftSpec.wpm)
            locked = follows_script(rec.get("wpm_locked"), rec.get("wpm"), was)
            keep = was if locked else number(rec.get("wpm"), Variant.wpm)  # the speed it had
            self.takes.set_fields(row, {"wpm": keep, "wpm_locked": None})

    @staticmethod
    def _hidden_fields(r: dict) -> set[str]:
        """A take of a draft gets its type and voices from the draft, and one of an earlier
        script from that script's details (set when it was added)."""
        if r.get("script"):
            return {"draft", "category", "speakers"}
        return {"script", "category", "speakers"} if r.get("draft") else {"script"}

    def _show_engine(self, on: bool) -> None:
        """The engine choice shows with the Voices card's More options. The note under it
        always shows: it says when the engine isn't installed or is slow here."""
        for w in (self.engine_label, self.voice.combo, self.engine_help):
            w.setVisible(on)

    @staticmethod
    def _engine_labels() -> dict[str, str]:
        from steno_dictation.service.recommend import ENGINE_SPECS

        return {s.id: s.label for s in ENGINE_SPECS}

    def _draft_labels(self) -> dict[str, str]:
        out = {}
        for d in self.state.get("drafts") or []:
            count = d.get("count") or len(d.get("temperatures") or []) or 1
            if d.get("name") and count > 1:
                out[d["name"]] = f"{d['name']} · all {count} scripts"
        return out

    def _file_choices(self) -> list[str]:
        """Scripts opened from earlier sessions, and any already in the takes."""
        out = [str(p) for p in self.state.opened_scripts]
        for v in self.state.get("variants") or []:
            if v.get("script") and v["script"] not in out:
                out.append(v["script"])
        return out

    def _file_labels(self) -> dict[str, str]:
        return {s: _file_label(s) for s in self._file_choices()}

    def _script_choices(self) -> list[str]:
        out = []
        for d in self.state.get("drafts") or []:
            name = d.get("name")
            count = d.get("count") or len(d.get("temperatures") or []) or 1
            count = min(number(count, 1, int), MOST_SCRIPTS)  # a job file can ask for billions
            if name:
                out.append(name)
                if count > 1:
                    out += [f"{name}-{i}" for i in range(1, count + 1)]
        return out

    def _on_job_changed(self, source: str) -> None:
        if source != self.src:  # never rebuild the rows being typed in
            self.takes.refresh()  # draft names feed the Script column
        self._update()

    def _update(self, *_) -> None:
        from steno_dictation.jobs import JobError

        try:  # validation is debounced, so state.error may lag the latest edit
            job = None if self.state.error else self.state.parsed()
        except JobError:
            job = None
        n = len(job.variants) if job else 0
        if job is None:
            self.summary.setText(f"⚠ {self.state.error}" if self.state.error else "")
        else:
            names = ", ".join(describe_take(v) for v in job.variants[:6])
            more = f", and {n - 6} more" if n > 6 else ""
            self.summary.setText(f"{n} recording{'s' * (n != 1)}: {names}{more}." if n
                                 else "Press “Add a recording” above.")  # fmt: skip
        self.next_btn.setEnabled(n > 0)

    def editors(self):
        return [self.voice.combo, self.takes]

    def done(self) -> bool:
        return bool(self.state.get("variants"))
