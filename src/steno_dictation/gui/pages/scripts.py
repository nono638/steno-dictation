"""Step 2, Write script: choose the writer (language model, options, instructions) and how many
scripts to write and how long, then write them. Reading and editing them is step 3, Review script
(``review.py``; split 2026-11-01). The page id stays "scripts"."""

import json
import re
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QLayout,
    QVBoxLayout,
)

from steno_dictation import layout
from steno_dictation.gui.forms import FieldForm, number, rich_tip
from steno_dictation.gui.learn import HelpDot, LearnMore
from steno_dictation.gui.pages.base import Page, register
from steno_dictation.gui.pickers import LLM_LABELS, WriterInstructions, WriterPicker
from steno_dictation.gui.theme import SPACE
from steno_dictation.gui.widgets import Card, Missing, MoreOptions, RecordList, button, hbox, label
from steno_dictation.jobs import DraftSpec, Job, LLMSettings, follows_script, length_text

CATEGORY_LABELS = {"qa": "Q&A testimony", "jury_charge": "Jury charge", "literary": "Literary"}


def planned_scripts(state) -> list[tuple[str, Path]]:
    """Every script the job asks for (see ``AppState.planned_scripts``)."""
    return state.planned_scripts()


def written(state, path: Path) -> bool:
    """Written (or opened) in this session. Scripts from earlier sessions don't count: a run
    moves them aside and writes new ones."""
    return state.script_status(path) == "session"


def take_for_script(path: Path) -> dict:
    """A take (a Pick voices & speed row) that records a script file at 225 WPM."""
    try:
        meta = json.loads(layout.script_meta(Path(path)).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = {}
    category = meta.get("category") if meta.get("category") in CATEGORY_LABELS else "qa"
    take = {"script": str(path), "wpm": 225, "category": category}
    if category == "qa":
        take["speakers"] = min(4, max(2, len(meta.get("cast") or []) or 2))
    return take


@register
class ScriptsPage(Page):
    page_id = "scripts"
    title = "Write script"
    subtitle = "Choose how many scripts to write and how long, then press Write."
    icon = "ph.note-pencil"
    step, order, editing, scroll = 2, 20, True, False
    tips = """**The writer** is the AI that writes the scripts. *Automatic* uses the best one
on this computer, where it runs for free and your topic stays private.

**Scripts to write**: each row is a set of scripts written from your topic. With *How many*
set to 3, the writer makes 3 different scripts (new names, events, and dates in each), called
*qa-1*, *qa-2*, *qa-3*.

**Length**: minutes × WPM is the script's word count, e.g. 5 minutes at 225 WPM is
1,125 words. The line under each set says what the writer is asked for. Words are counted the
NCRA way (1.4 syllables = 1 word), so the script has fewer words as written (about 1 in 10
fewer); the writer is asked for that many, and the script is trimmed to length.

**The WPM here is also the recordings' speed.** In step 4, Pick voices & speed, each recording
of these scripts reads at this WPM, locked, so a 5-minute script makes a 5-minute recording. Set
the speed here, before writing: scripts already written keep their length. (A recording can
be unlocked there to read at another speed.)

**More options** (top right of *Scripts to write*) shows the writer's *Options…* and
*Instructions…* (what it's told), and each set's *Name* and *Variety*: how adventurous each
script is. Low is safer and more conventional, high is more varied.

Then read them in **Review script**: they're AI-written and not fact-checked."""

    def __init__(self, state, parent=None):
        super().__init__(state, parent)
        self.missing = Missing(state)  # no script writer at all (2026-11-21)
        src = "page:scripts"
        self.src = src
        self.sets = RecordList(
            state, DraftSpec, ("drafts",),
            [("name", "Name", 110), ("category", "Type", 140), ("minutes", "Minutes", 76),
             ("wpm", "At WPM", 76), ("count", "How many", 72), ("speakers", "Voices", 64),
             ("temperatures", "Variety", 110)],
            new_record=self._new_set, source=src, add_text="Add more scripts",
            choice_labels={"category": CATEGORY_LABELS},
            row_rules=lambda r: set() if r.get("category", "qa") == "qa" else {"speakers"},
            commit_on_finish={"name"}, on_change=self._set_changed,
            advanced={"temperatures", "name"}, row_note=self._length_note,
        )  # fmt: skip
        self.write_btn = button("Write scripts", "hero", "ph.sparkle")
        self.write_btn.clicked.connect(self._write)
        self.rewrite = QCheckBox("Rewrite existing scripts")
        self.rewrite.setToolTip(
            rich_tip(
                "Normally scripts already written are kept and only missing ones are written. Tick "
                "this to replace them all with new ones (you'll be asked to confirm)."
            )
        )
        self.rewrite.setProperty("role", "caption")
        self.rewrite.toggled.connect(self._update_action)
        self.action_note = label("", "caption")

        # the writer: model, options (dialog), instructions (dialog)
        self.writer = WriterPicker(state, self)
        self.writer.combo.setMinimumWidth(320)
        self.writer_opts = FieldForm(state, LLMSettings, ("llm",), list(LLM_LABELS), source=src,
                                     labels=LLM_LABELS)  # fmt: skip
        self.seed = FieldForm(state, Job, (), ["seed"], source=src,
                              labels={"seed": "Repeat number (seed)"},
                              captions={"seed": "The same number and the same settings give the "
                                        "same scripts and recordings again. Change it to get "
                                        "different ones from the same setup."})  # fmt: skip
        links = hbox(
            LearnMore(state, "ollama", "Using Ollama",
                      "How writers run on this computer, and how to get more. Opens Help."),
            LearnMore(state, "keys", "Using Claude or ChatGPT",
                      "How to add an API key, what it costs, and what is sent. Opens Help."),
            None, spacing=6 * SPACE)  # fmt: skip
        self.options_dialog = self._dialog("Writer options", self.writer_opts, self.seed, links)
        self.instructions = WriterInstructions(state)
        self.instructions_dialog = self._dialog("Writer instructions", self.instructions)
        self.instructions_dialog.resize(760, 520)
        self.options_btn = button(
            "Options…", "ghost", "ph.sliders-horizontal",
            rich_tip("Settings for the writer that rarely need changing, and the number that "
                     "makes a job repeatable."))  # fmt: skip
        self.options_btn.clicked.connect(lambda: self._open(self.options_dialog))
        self.instructions_btn = button(
            "Instructions…", "ghost", "ph.note",
            rich_tip("What the writer is told for each type of script. You can read and "
                     "change it."))  # fmt: skip
        self.instructions_btn.clicked.connect(lambda: self._open(self.instructions_dialog))

        self.more = MoreOptions(state, "writer", "Show the writer's <b>Options…</b> and "
                                "<b>Instructions…</b>, and each set's <b>Name</b> and "
                                "<b>Variety</b>. Most people never need these.")  # fmt: skip
        self.more.toggled.connect(self._show_more)
        sets = Card("Scripts to write", "Each row is a set of scripts: what type, how long, "
                    "and how many.", action=self.more)  # fmt: skip
        writer_label = label("Writer", "label", wrap=False)
        writer_label.setToolTip(rich_tip(WriterPicker.TIP))
        about_writer = HelpDot(
            state, "ai",
            "The writer is the AI that writes your scripts. Its scripts are practice "
            "material: names, facts, and procedure are invented and not checked.")  # fmt: skip
        sets.body.addLayout(hbox(writer_label, self.writer.combo, about_writer,
                                 self.options_btn, self.instructions_btn, None))  # fmt: skip
        sets.body.addWidget(self.writer.note)
        sets.body.addWidget(self.writer.vram)
        sets.body.addWidget(self.sets)
        sets.body.addLayout(hbox(self.write_btn, self.rewrite, None))
        sets.body.addWidget(self.action_note)
        self.next_btn = button(
            "Next: read them",
            "ghost",
            "ph.arrow-right",
            "Step 3, Review script: read the scripts and fix anything before recording.",
        )
        self.next_btn.clicked.connect(lambda: self.state.navigate.emit("review"))
        sets.body.addWidget(self.next_btn, 0, Qt.AlignmentFlag.AlignLeft)

        self.content.insertWidget(0, self.missing)
        self.content.addWidget(sets)
        self.content.addStretch(1)

        state.system.updated.connect(self._show_missing)
        self._show_missing()
        state.job_changed.connect(self._on_job_changed)
        state.scripts_changed.connect(self.rescan)
        state.path_changed.connect(self.rescan)
        state.run_changed.connect(self._update_action)
        state.validation_changed.connect(self._update_action)
        self._show_more(self.more.isChecked())
        self.rescan()

    def _show_missing(self) -> None:
        from steno_dictation.service import missing
        from steno_dictation.service.compute import runpod_only

        sysinfo = self.state.system
        self.missing.show_need(missing.writer(sysinfo.ollama, sysinfo.keys, runpod_only()))

    def _dialog(self, title: str, *parts) -> QDialog:
        """A small non-modal window for settings that are rarely changed."""
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        lay = QVBoxLayout(dlg)
        lay.setSpacing(3 * SPACE)
        for part in parts:
            if isinstance(part, QLayout):
                lay.addLayout(part)
            else:
                lay.addWidget(part)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(dlg.close)
        lay.addWidget(close)
        return dlg

    def _open(self, dlg: QDialog) -> None:
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _new_set(self) -> dict:
        names = {d.get("name") for d in self.state.get("drafts") or []}
        name = next(f"set{i}" for i in range(1, 1000) if f"set{i}" not in names)
        return {"name": name, "category": "qa", "minutes": 5, "wpm": 225, "speakers": 3,
                "count": 3}  # fmt: skip

    def _length_note(self, rec: dict) -> tuple[str, None]:
        """Under each set: what its minutes and WPM ask the writer for (``jobs.length_text``)."""
        spec = DraftSpec()
        minutes, wpm = number(rec.get("minutes"), spec.minutes), number(rec.get("wpm"), spec.wpm)
        count = rec.get("count") or len(rec.get("temperatures") or []) or 1
        method = self.state.get("method") or "syllabic"
        return length_text(minutes, wpm, method, count if isinstance(count, int) else 1), None

    def _set_changed(self, row: int, field: str, old, new) -> None:
        """Renaming a draft set renames the takes' references to it (``qa`` -> ``lit``,
        ``qa-2`` -> ``lit-2``), so the job stays valid. A new WPM: recordings of the set
        whose speed is locked follow it; one from an older job (no lock saved) that read the
        set at its speed is locked now, so it follows too."""
        if field == "wpm":
            old = number(old, DraftSpec.wpm)  # no WPM saved: the default
        if field not in ("name", "wpm") or not old or not new:
            return
        sets = self.state.get("drafts") or []
        name = old if field == "name" else (sets[row].get("name") if row < len(sets) else None)
        if not isinstance(name, str) or not name:
            return
        others = {s.get("name") for i, s in enumerate(sets) if i != row}
        takes = [dict(v) for v in self.state.get("variants") or []]
        changed = False
        for v in takes:
            ref = v.get("draft")
            if not isinstance(ref, str) or ref in others:  # a set called "qa-2" isn't qa's 2nd
                continue
            m = re.fullmatch(rf"{re.escape(name)}(-\d+)?", ref)
            if not m:
                continue
            if field == "name":
                v["draft"] = new + (m.group(1) or "")
                changed = True
            elif "wpm_locked" not in v and follows_script(None, v.get("wpm"), old):
                v["wpm_locked"] = True
                v.pop("wpm", None)
                changed = True
        if changed:
            self.state.set(("variants",), takes, self.src, with_last=True)

    def _on_job_changed(self, source: str) -> None:
        if source != self.src:
            self.sets.refresh()
            self.writer_opts.refresh()
            self.seed.refresh()
        custom = self.instructions.customized()
        self.instructions_btn.setText("Instructions… (customized)" if custom else "Instructions…")
        if planned_scripts(self.state) != getattr(self, "_planned", None):
            self.rescan()  # only when the list itself changes (not on every keystroke)
        else:
            self._update_action()

    def rescan(self, *_) -> None:
        self._planned = planned_scripts(self.state)
        self._update_action()

    # --- the action ----------------------------------------------------------------------------
    def _update_action(self, *_) -> None:
        planned = getattr(self, "_planned", [])
        missing = [n for n, p in planned if not written(self.state, p)]
        rewrite = self.rewrite.isChecked()
        n = len(planned) if rewrite else len(missing)
        active = self.state.run.active
        self.write_btn.setToolTip("")  # what it will write, if there's anything to write
        if self.state.error:
            self.write_btn.setText("Write scripts")
            self.action_note.setText(f"⚠ {self.state.error}")
        elif not planned:
            self.write_btn.setText("Write scripts")
            self.action_note.setText("Press “Add more scripts” above to say what to write.")
        elif n == 0:
            self.write_btn.setText("All scripts written")
            self.action_note.setText(
                "Read them in step 3, Review script. Tick “Rewrite existing scripts” to write "
                "new ones."
            )
        else:
            llm = self.state.get("llm") or {}
            who = llm.get("model") or ("the best writer on this computer"
                                       if llm.get("provider", "ollama") == "ollama"
                                       else llm.get("provider"))  # fmt: skip
            self.write_btn.setText(
                f"Write {n} script{'s' * (n != 1)} with {who}"
                if len(who) < 22
                else f"Write {n} script{'s' * (n != 1)}"
            )
            self.action_note.setText("A few minutes per script. Progress shows at the bottom "
                                     "of the window, and Stop is always there.")  # fmt: skip
            todo = planned if rewrite else [x for x in planned if not written(self.state, x[1])]
            self.write_btn.setToolTip(rich_tip(self._plan_text(todo, who, rewrite)))
        self.write_btn.setEnabled(not active and not self.state.error and n > 0)
        self.rewrite.setEnabled(not active)

    def _plan_text(self, todo, who: str, rewrite: bool) -> str:
        """Hover text for the Write button: exactly what will happen."""
        import html

        names = ", ".join(n for n, _ in todo[:8]) + (" …" if len(todo) > 8 else "")
        words = self.state.get("include") or []
        steps = [
            f"Start the writer ({who}).",
            f"Write {len(todo)} script(s): {names}. Each one is planned (people, case or title, "
            "story), then written in parts, trimmed to length"
            + (", and revised until it uses your words" if words else "")
            + ".",
            "Scripts in the same set are told to differ: new names, events, dates.",
            "Save each script, then close the writer so the voices can use the graphics card.",
        ]
        if rewrite:
            steps.insert(1, "Replace the existing scripts (the old ones are kept under "
                            "Earlier scripts).")  # fmt: skip
        items = "".join(f"<li>{html.escape(x)}</li>" for x in steps)
        return (
            f"<qt><b>What happens:</b><ol>{items}</ol>Then read them in step 3, Review script, "
            "before you record. AI-written: names, facts, and procedure are not checked.</qt>"
        )

    def _write(self) -> None:
        win = self.window()
        if hasattr(win, "start_run") and win.start_run(
            scripts_only=True, regenerate=self.rewrite.isChecked()
        ):
            self.rewrite.setChecked(False)  # kept ticked if the run didn't start

    def editors(self):
        return [self.sets, self.writer.combo, self.writer_opts, self.seed, self.instructions]

    def _show_more(self, on: bool) -> None:
        self.sets.set_advanced(on)
        self.options_btn.setVisible(on)
        self.instructions_btn.setVisible(on)

    def done(self) -> bool:
        planned = getattr(self, "_planned", [])
        return bool(planned) and all(written(self.state, p) for _, p in planned)

    def set_locked(self, locked: bool) -> None:
        super().set_locked(locked)
        self._update_action()
