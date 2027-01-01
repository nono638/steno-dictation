"""Quick start (2026-11-01): one screen for the common case. Say what it's about, how fast, how
long, and press Make: the app writes one script, picks the voices, and records it. Everything
it sets can be changed later in the numbered steps."""

import re

import yaml
from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QMessageBox,
    QPlainTextEdit,
)

from steno_dictation import layout
from steno_dictation.gui.forms import rich_tip
from steno_dictation.gui.inputs import ComboBox, SpinBox
from steno_dictation.gui.inspire import IdeasDialog, browse_button, surprise_button
from steno_dictation.gui.learn import HelpDot
from steno_dictation.gui.pages.base import Page, register
from steno_dictation.gui.widgets import Card, button, hbox, label

KINDS = (
    ("qa", "Q&A testimony (attorney and witness)"),
    ("jury_charge", "Jury charge (the judge instructs the jury)"),
    ("literary", "Literary (one reader)"),
)


@register
class QuickStartPage(Page):
    page_id = "quick"
    title = "Quick start"
    subtitle = "One recording in one step: what it's about, how fast, how long."
    icon = "ph.lightning"
    placement, order, editing = "top", 2, True
    tips = """**Quick start** writes one script about your topic and records it at your speed.
It fills in the numbered steps for you, so you can change anything afterwards (more scripts,
other speeds) and make more.

**Speed** is words per minute the NCRA way (1.4 syllables count as a word). 180 to 225 is
typical for practice; certification tests run 180 (literary), 200 (jury charge), and 225 (Q&A).
Picking a type sets its test speed for you.

**No topic in mind?** *Surprise me* fills in a ready-made one of the chosen type; *Browse
ideas* lists about 200 to pick from.

**Length**: 5 minutes is the usual test length.

**You get** the recording (MP3 and WAV) and its answer key, in Play recordings (step 6).
Grade your transcript in step 7."""

    def __init__(self, state, parent=None):
        super().__init__(state, parent)
        self.topic = QPlainTextEdit()
        self.topic.setPlaceholderText(
            "e.g. a deposition of a fire investigator about a warehouse fire"
        )
        self.topic.setFixedHeight(80)
        self.topic.setTabChangesFocus(True)
        self.topic.setToolTip(
            rich_tip(
                "A sentence or two is enough. The writer invents the people, the case, and "
                "the story from it."
            )
        )
        self.kind = ComboBox()
        for key, text in KINDS:
            self.kind.addItem(text, key)
        self.kind.setToolTip(
            rich_tip("The type of dictation. Choosing one sets its usual test speed below.")
        )
        self.wpm = SpinBox(minimum=60, maximum=350, singleStep=5, value=225, suffix=" WPM")
        speed_tip = (
            "Words per minute, counted the NCRA way (1.4 syllables = 1 word) over the whole "
            "recording, pauses included. Every 30 seconds is held to it."
        )
        self.wpm.setToolTip(rich_tip(speed_tip))
        self.minutes = SpinBox(minimum=1, maximum=30, value=5, suffix=" minutes")
        self.minutes.setToolTip(
            rich_tip("How long the recording runs. 5 minutes is the usual test length.")
        )
        self.voices = SpinBox(minimum=2, maximum=4, value=3, suffix=" voices")
        self.voices.setToolTip(
            rich_tip(
                "Q&A only. 2 = attorney and witness, 3 = plus the judge, 4 = plus the other "
                "attorney (who objects). The app picks a voice for each."
            )
        )
        self.video = QCheckBox("Also make a video")
        self.video.setToolTip(
            rich_tip(
                "An MP4 with the title, a progress bar, and a timer, for sharing or video "
                "sites. The audio and the answer key are made either way."
            )
        )
        self.kind.currentIndexChanged.connect(self._kind_changed)
        self.surprise, self.browse = surprise_button(), browse_button()
        self.surprise.clicked.connect(self.surprise_me)
        self.browse.clicked.connect(self.browse_ideas)
        form = QFormLayout()
        form.addRow("What it's about", self.topic)
        form.addRow("", hbox(self.surprise, self.browse, None))
        form.addRow("Type", self.kind)
        form.addRow("Speed", hbox(self.wpm, HelpDot(state, "glossary", speed_tip), None))
        form.addRow("Length", self.minutes)
        form.addRow("Voices", self.voices)
        form.addRow("", self.video)
        self.go = button(
            "Write and record it",
            "hero",
            "ph.play",
            rich_tip(
                "Writes one script about your topic, records it at your speed, checks the "
                "speed, and saves the recording with its answer key."
            ),
        )
        self.go.clicked.connect(self._go)
        self.note = label(
            "Takes about 5 to 15 minutes on a good graphics card. Progress shows at the "
            "bottom of the window, and Stop is always there.",
            "caption",
        )
        card = Card("Your recording")
        card.body.addLayout(form)
        card.body.addLayout(hbox(self.go, None))
        card.body.addWidget(self.note)
        self.content.addWidget(card)
        self.content.addWidget(
            label(
                "Want several scripts, several speeds, words it must use, or your own source "
                "material? Use the numbered steps instead, starting with 1, Pick a topic.",
                "caption",
            )
        )
        state.run_changed.connect(self._run_changed)
        state.job_reset.connect(self._job_reset)
        state.job_changed.connect(self._job_changed)
        self._job_reset()

    def _kind_changed(self) -> None:
        qa = self.kind.currentData() == "qa"
        self.voices.setEnabled(qa)
        self.wpm.setValue({"qa": 225, "jury_charge": 200, "literary": 180}[self.kind.currentData()])

    # --- ready-made ideas ----------------------------------------------------------------
    def surprise_me(self) -> None:
        """A random ready-made idea of the chosen type."""
        from steno_dictation.generate.inspirations import random_pick

        pick = random_pick(categories=self.kind.currentData(), avoid=self.topic.toPlainText())
        self._put_topic(pick.idea)

    def browse_ideas(self) -> None:
        dlg = IdeasDialog([self.kind.currentData()], self, switches_type=True)
        picked = dlg.exec() == IdeasDialog.DialogCode.Accepted
        dlg.deleteLater()  # it would stay with the page: one more at every click
        if picked and dlg.chosen is not None:
            if dlg.chosen.category != self.kind.currentData():  # sets its test speed too
                self.kind.setCurrentIndex(self.kind.findData(dlg.chosen.category))
            self._put_topic(dlg.chosen.idea)

    def _put_topic(self, text: str) -> None:
        """Replace the topic as one edit, so Ctrl+Z in the box brings the old one back."""
        cursor = self.topic.textCursor()
        cursor.select(cursor.SelectionType.Document)
        cursor.insertText(text)
        self.topic.moveCursor(cursor.MoveOperation.Start)

    def _job_reset(self) -> None:
        self._idea = str(self.state.get("idea") or "")
        self.topic.setPlainText(self._idea)

    def _job_changed(self, source: str) -> None:
        """The topic edited in step 1 (or undone) shows here too, so Go doesn't put it back.
        Other changes leave what's typed here alone."""
        idea = str(self.state.get("idea") or "")
        if idea != self._idea:
            self._idea = idea
            if source != "page:quick":
                self.topic.setPlainText(idea)

    def _run_changed(self, info) -> None:
        self.go.setEnabled(not info.active)

    def _draft_name(self, kind: str, words: int, speakers: int | None) -> str:
        """``quick``, then ``quick-2``... : a new topic or setup gets a new script instead of
        reusing the last one (the run skips any draft whose script exists). The same setup
        again, e.g. after a stopped run, continues the last one."""
        scripts = layout.scripts_dir(self.state.output_dir())
        names = ["quick"] + [f"quick-{i}" for i in range(2, 1000)]
        last = None
        for name in names:
            if not (scripts / name / layout.SCRIPT).exists():
                break
            last = name
        else:
            return names[-1]
        if last is None:
            return "quick"
        try:
            made_from = scripts / last / layout.MADE_FROM
            made = yaml.safe_load(made_from.read_text(encoding="utf-8-sig"))
        except (OSError, yaml.YAMLError):
            made = None
        same = isinstance(made, dict) and (
            str(made.get("idea") or "").strip() == self.topic.toPlainText().strip()
            and made.get("kind") == kind
            and made.get("words") == words
            and (speakers is None or made.get("speakers") == speakers)
        )
        return last if same else name

    def plan(self) -> dict:
        """The job settings Quick start writes: one draft, one recording of it."""
        kind = self.kind.currentData()
        speakers = self.voices.value() if kind == "qa" else None
        name = self._draft_name(kind, self.minutes.value() * self.wpm.value(), speakers)
        draft = {
            "name": name,
            "category": kind,
            "minutes": self.minutes.value(),
            "wpm": self.wpm.value(),
            "count": 1,
        }
        if speakers is not None:
            draft["speakers"] = speakers
        return {
            "idea": self.topic.toPlainText().strip(),
            "drafts": [draft],
            "variants": [{"draft": name, "wpm_locked": True}],  # the same speed, locked
            "video": self.video.isChecked(),
        }

    def _go(self) -> None:
        plan = self.plan()
        if not plan["idea"]:
            self.note.setText("⚠ Say what it's about first, in the box at the top.")
            self.topic.setFocus()
            return
        if (
            self._replaces_plans()
            and QMessageBox.question(
                self,
                "Replace this job's plans?",
                "Quick start replaces the scripts and recordings planned in steps 2 and 4 with "
                "one script and one recording. Files already made stay where they are, and "
                "Edit → Undo brings the plans back. Continue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,  # a second Enter mustn't replace them
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        if self.plan() != plan:
            return  # another job was opened while the question was up: Yes wasn't about it
        self.state.set_many(plan, "page:quick")  # one Undo brings all of it back
        win = self.window()
        if hasattr(win, "start_run"):
            win.start_run(scripts_only=False)

    def _replaces_plans(self) -> bool:
        """The job has drafts or recordings planned that aren't Quick start's own."""
        drafts = self.state.get("drafts") or []
        variants = self.state.get("variants") or []
        ours = {d.get("name") for d in drafts if isinstance(d, dict)
                and re.fullmatch(r"quick(-\d+)?", str(d.get("name", "")))}  # fmt: skip
        return any(not (isinstance(d, dict) and d.get("name") in ours) for d in drafts) or any(
            not (isinstance(v, dict) and v.get("draft") in ours) for v in variants
        )

    def set_locked(self, locked: bool) -> None:
        super().set_locked(locked)
        self.voices.setEnabled(not locked and self.kind.currentData() == "qa")

    def editors(self):
        return [self.topic, self.surprise, self.browse, self.kind, self.wpm, self.minutes,
                self.voices, self.video]  # fmt: skip
