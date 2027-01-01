"""Step 5, Generate audio/video: what each recording comes with (introductions, MP3, video),
exactly what will happen, and the button that makes them (split from the Audio page 2026-11-01)."""

from PySide6.QtWidgets import QCheckBox

from steno_dictation.gui.forms import FieldForm, rich_tip
from steno_dictation.gui.inputs import ComboBox
from steno_dictation.gui.learn import LearnMore
from steno_dictation.gui.pages.audio import describe_take
from steno_dictation.gui.pages.base import Page, register
from steno_dictation.gui.widgets import Card, FolderLink, button, hbox, label
from steno_dictation.jobs import Job
from steno_dictation.layout import media_dir


def make_text(n: int, video: bool) -> str:
    """The Make button: how many of what. Each recording is a WAV (plus MP3, answer key, and
    report); with video on, each also gets an MP4."""
    if not n:
        return "Make recordings"
    files = f"{n} audio recording{'s' * (n != 1)}"
    return f"Make {files} + video{'s' * (n != 1)}" if video else f"Make {files}"


@register
class MakePage(Page):
    page_id = "make"
    title = "Generate audio/video"
    subtitle = "Choose what comes with each recording, then make them."
    icon = "ph.play-circle"
    step, order, editing = 5, 35, True
    tips = """**Making recordings** writes any missing scripts first, then records each line,
adjusts the pacing until every 30 seconds is at your speed, checks the result by listening
to it (speech recognition), and saves the files.

**You get**, for each recording: the audio (WAV, and MP3 if ticked), the answer key, a
report on its speed, and a video if ticked. They show up in step 6, Play recordings.

**Already made?** Recordings made from the same script and settings are reused, so a run that
stopped picks up where it left off. Tick *Make them again* for fresh ones.

**Videos** get AI pictures, one per scene, unless they're turned off in Settings.

It takes a few minutes per recording. Stop is always at the bottom right.
The files go to the job's *media* folder, named like *225wpm Q&A 4-voice Blood Spatter
Expert*."""

    def __init__(self, state, parent=None):
        super().__init__(state, parent)
        src = "page:make"
        self.src = src
        self._minutes = 0.0  # of recordings in the job, for the cost of renting
        self.output = FieldForm(
            state,
            Job,
            (),
            ["introductions", "mp3", "video"],
            source=src,
            labels={
                "introductions": "Speakers introduce themselves first",
                "mp3": "Also save an MP3",
                "video": "Also make a video (pictures, title, progress bar, timer)",
            },
            captions={
                "introductions": "Before a recording with several voices, each speaker slowly "
                "says who they are, then “Ready, begin.” Not timed and not in the answer key.",
                "video": "",
            },
        )
        self.video_note = self.output.captions["video"]
        output = Card("With each recording", "Every recording comes with its answer key.")
        output.body.addWidget(self.output)

        self.summary = label("", "caption")
        self.make_btn = button("Make recordings", "hero", "ph.play")
        self.make_btn.clicked.connect(self._make)
        self.again = QCheckBox("Make them again even if nothing changed")
        self.again.setToolTip(
            rich_tip(
                "Recordings already made from the same script and settings are kept and reused, so "
                "a run that stopped picks up where it left off. Tick this to make every recording "
                "again (the old files are replaced)."
            )
        )
        self.again.setProperty("role", "caption")
        self.note = label("", "caption")
        self.where = FolderLink("Saved in")
        self.compute = ComboBox()
        self.compute.addItem("On this computer", "local")
        self.compute.addItem("On a rented GPU (RunPod)", "runpod")
        self.compute.setToolTip(
            rich_tip(
                "Where the voices are recorded and checked. This computer is very slow at it "
                "without an NVIDIA graphics card. A rented GPU is paid from your own RunPod "
                "credit; Rent a GPU (at the top of the sidebar) explains it and connects your "
                "account. Scripts, pictures, videos, and grading aren't rented."
            )
        )
        self.compute.setAccessibleName("Where recordings are made")
        self.compute.setMaximumWidth(260)
        self.compute.currentIndexChanged.connect(self._compute_chosen)
        self.compute_note = label("", "caption")
        make = Card("Make them")
        make.body.addWidget(self.summary)
        make.body.addLayout(hbox(label("Where", wrap=False), self.compute, None))
        make.body.addWidget(self.compute_note)
        make.body.addLayout(hbox(self.make_btn, self.again, None))
        make.body.addWidget(self.note)
        make.body.addWidget(self.where)
        self.done_btn = button(
            "Next: play them",
            "ghost",
            "ph.arrow-right",
            "Step 6, Play recordings: play your recordings and open their answer keys.",
        )
        self.done_btn.clicked.connect(lambda: self.state.navigate.emit("results"))
        make.body.addLayout(
            hbox(
                self.done_btn,
                LearnMore(
                    state,
                    "running",
                    "What happens while it runs",
                    "The steps of a run, how long they take, and stopping. Opens Help.",
                ),
                None,
            )
        )
        for w in (output, make):
            self.content.addWidget(w)

        state.job_changed.connect(self._on_job_changed)
        state.validation_changed.connect(self._update)
        state.run_changed.connect(self._update)
        state.settings_changed.connect(self._settings_changed)
        state.system.updated.connect(self._show_compute)  # a RunPod key was added or removed
        self._show_where()
        self._update()
        self._image_status()
        self._show_compute()

    def shown(self) -> None:
        self._show_compute()  # the monthly limit or the account may have changed

    def _compute_chosen(self, *_) -> None:
        self.state.settings["compute"] = self.compute.currentData()
        self.state.settings_changed.emit()

    def _show_compute(self) -> None:
        """Where recordings are made, and what that means: not possible yet, not connected, or
        roughly what it costs."""
        from steno_dictation.gui.runpod_card import rental_note
        from steno_dictation.service import runpod
        from steno_dictation.service.compute import runpod_only

        rent = self.state.compute() == "runpod"
        self.compute.blockSignals(True)
        self.compute.setCurrentIndex(self.compute.findData("runpod" if rent else "local"))
        self.compute.blockSignals(False)
        self.compute.setEnabled(runpod.available() and not runpod_only() and not self.state.locked)
        if not runpod.available():
            self.compute_note.setText(
                "Recording on a rented GPU (RunPod) isn't available in this version of the app yet."
            )
        else:
            self.compute_note.setText(rental_note(self.state, self._minutes) if rent else "")
        self.compute_note.setVisible(bool(self.compute_note.text()))

    def _settings_changed(self) -> None:
        self._image_status()
        self._update()

    def _image_status(self) -> None:
        """Under the video box: what the pictures will be (set once, in Settings)."""
        from steno_dictation.imagegen import availability

        ready, why = availability()
        if not self.state.app_choices()["illustrate"]:
            text = "With a plain title card: AI pictures are off (Settings → Video pictures)."
        elif ready:
            text = (
                "With AI pictures drawn on this computer, one per scene (about 20 s each). "
                "Turn them off in Settings → Video pictures."
            )
        else:
            text = f"With a title card for now: AI pictures aren't available yet ({why})."
        self.video_note.setText(text)

    def _on_job_changed(self, source: str) -> None:
        if source != self.src:
            self.output.refresh()
        self._show_where()
        self._update()

    def _show_where(self) -> None:
        self.where.set_path(
            media_dir(self.state.output_dir()),
            "Every recording's video, MP3, and answer key, side by side, named "
            "like '225wpm Q&A 4-voice Blood Spatter Expert'.",
        )

    def _update(self, *_) -> None:
        from steno_dictation.jobs import JobError, recording_minutes

        try:  # validation is debounced, so state.error may lag the latest edit
            job = None if self.state.error else self.state.parsed()
        except JobError:
            job = None
        self._minutes = sum(recording_minutes(job, v) for v in job.variants) if job else 0.0
        self._show_compute()
        self.make_btn.setToolTip("")  # what it will make, if there's anything to make
        if job is None:
            self.summary.setText("")
            self.make_btn.setText("Make recordings")
            self.note.setText(f"⚠ {self.state.error or 'Checking the setup…'}")
            n = 0
        else:
            n = len(job.variants)
            names = ", ".join(describe_take(v) for v in job.variants[:6])
            more = f", and {n - 6} more" if n > 6 else ""
            self.summary.setText(f"{n} recording{'s' * (n != 1)}: {names}{more}." if n else "")
            self.make_btn.setText(make_text(n, job.video))
            self.note.setText(
                "Writes any missing scripts first, then records, checks, and saves each "
                "recording. A few minutes each. Progress shows at the bottom of the window."
                if n
                else "Add a recording in step 4, Pick voices & speed."
            )
            if n:
                self.make_btn.setToolTip(rich_tip(self._plan_text(job)))
        self.make_btn.setEnabled(n > 0 and not self.state.run.active)

    def _plan_text(self, job) -> str:
        """Hover text for the Make button: exactly what will happen, step by step."""
        import html

        from steno_dictation.gui.pages.scripts import planned_scripts

        missing = [
            n for n, p in planned_scripts(self.state) if self.state.script_status(p) != "session"
        ]
        from steno_dictation.service.recommend import ENGINE_SPECS

        names = {s.id: s.label for s in ENGINE_SPECS}
        engines = sorted({names.get(e, e) for e in (v.engine or job.engine for v in job.variants)})
        steps = []
        if missing:
            steps.append(f"Write {len(missing)} missing script(s).")
        if job.introductions:
            steps.append("Record the speaker introductions (slow, not timed).")
        which = "".join(f"<li>{html.escape(describe_take(v, job))}</li>" for v in job.variants[:12])
        if len(job.variants) > 12:
            which += f"<li>and {len(job.variants) - 12} more</li>"
        steps.append(
            f"Record {len(job.variants)} recording(s) with the {', '.join(engines)} voices, "
            "adjusting the pace until every 30 seconds is at the chosen speed."
        )
        if job.asr:
            steps.append(
                "Listen to each recording with speech recognition to confirm the speed and "
                "that the words are clear."
            )
        steps.append(
            "Save WAV" + (" and MP3" if job.mp3 else "") + ", the answer key, and a "
            "report for each recording."
        )
        if job.video:
            if job.illustrate:
                steps.append("Draw a picture for each scene, on this computer.")
            steps.append("Make a video of each recording.")
        where = (
            "The recording and checking run on a rented GPU (RunPod); the rest on this computer. "
            if job.compute == "runpod"
            else "The recording, checking, and pictures run on this computer, one step at a time. "
        )
        items = "".join(f"<li>{html.escape(x)}</li>" for x in steps)
        return (
            f"<qt><b>Recordings:</b><ul>{which}</ul><b>What happens:</b><ol>{items}</ol>"
            f"{where}The bar at the bottom shows progress, and Stop is there. "
            f"Files go to {html.escape(str(media_dir(self.state.output_dir())))}.</qt>"
        )

    def _make(self) -> None:
        win = self.window()
        if hasattr(win, "start_run") and win.start_run(
            scripts_only=False, rerecord=self.again.isChecked()
        ):
            self.again.setChecked(False)  # one time only: a later Make reuses what's done

    def editors(self):
        return [self.output, self.again]

    def done(self) -> bool:
        from steno_dictation.service.results import list_takes

        return bool(list_takes(self.state.output_dir()))

    def set_locked(self, locked: bool) -> None:
        super().set_locked(locked)
        self._show_compute()
        self._update()
