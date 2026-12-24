"""The bottom of the window: a run panel while something is being made (which step of how
many, in plain words; a large progress bar; the steps; a clock counting up each second; time
left), over a slim bar that is always there (status, Details, Computer, Run log, and Stop: the
only control during a run). The live computer readings show while a run is active; which
script writer or voice engine is at work is in the tooltips, not in the user's face."""

import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from steno_dictation import layout
from steno_dictation.gui.forms import rich_tip
from steno_dictation.gui.theme import SPACE, THEME, polish
from steno_dictation.gui.widgets import StatusDot, button, label, short_path
from steno_dictation.service import RunState

PHASES = {
    "llm": "Writing the scripts",
    "tts": "Recording the voices",
    "check": "Checking the pace",
    "images": "Drawing the pictures",
    "video": "Making the videos",
}
STEP_NAMES = {"llm": "Scripts", "tts": "Voices", "check": "Pace check", "images": "Pictures",
              "video": "Videos"}  # fmt: skip
DETAILS = {
    "llm": "plans each script, writes it in parts, then checks the length and your words",
    "tts": "reads each line aloud, then adjusts the speed until every 30 seconds is on pace",
    "check": "listens to each recording to check the pace and the words, then saves the files",
    "images": "describes each scene of the script, then draws a picture of it",
    "video": "puts the pictures, title, progress bar, and timer together with the sound",
}
IDLE_TEXT = {
    RunState.IDLE: "Ready",
    RunState.DONE: "Finished",
    RunState.FAILED: "Didn't finish",
    RunState.STOPPED: "Stopped. Finished scripts and recordings are kept.",
}


def clock(seconds: float) -> str:
    """Elapsed time as m:ss, or h:mm:ss from an hour on."""
    s = max(0, int(seconds))
    h, m = divmod(s // 60, 60)
    return f"{h}:{m:02d}:{s % 60:02d}" if h else f"{m}:{s % 60:02d}"


def phase_text(info) -> str:
    what = PHASES.get(info.phase or "", "Starting")
    it = info.item or {}
    if it.get("label"):
        what += f": {it['label']} ({it.get('index', 0) + 1} of {it.get('total', '?')})"
    return what


def overall_fraction(info) -> float | None:
    """Progress through the current step (0..1): finished items plus the current one's part."""
    it = info.item or {}
    total = it.get("total")
    if not total:
        return None
    return min(1.0, (it.get("index", 0) + (info.fraction or 0.0)) / total)


class RunPanel(QFrame):
    """Shown while a run is active."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("runpanel")
        self.title = label("", "h2")  # a second line in a narrow window
        self.detail = label("", "caption")
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.percent = label("", "h2", wrap=False)
        self.clock = label("", "h2", wrap=False)
        self.clock.setToolTip(rich_tip("Time since the run started. It counts up every second."))
        self.percent.setToolTip(rich_tip(
            "How far along this step is (not the whole run). The steps are listed at the "
            "top right; the one in progress is highlighted."))  # fmt: skip
        self.progress.setToolTip(self.percent.toolTip())
        self.steps_box = QHBoxLayout()
        self.steps_box.setSpacing(SPACE)
        self.step_labels: dict[str, QWidget] = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6 * SPACE, 3 * SPACE, 6 * SPACE, 3 * SPACE)
        lay.setSpacing(2 * SPACE)
        top = QHBoxLayout()
        top.addWidget(self.title, 1)
        top.addLayout(self.steps_box)
        lay.addLayout(top)
        bar = QHBoxLayout()
        bar.addWidget(self.progress, 1)
        bar.addWidget(self.percent)
        bar.addSpacing(3 * SPACE)
        bar.addWidget(self.clock)
        lay.addLayout(bar)
        lay.addWidget(self.detail)

    def set_steps(self, keys: list[str]) -> None:
        while self.steps_box.count():
            w = self.steps_box.takeAt(0).widget()
            if w:
                w.hide()
                w.deleteLater()
        self.step_labels = {}
        for i, key in enumerate(keys):
            if i:
                self.steps_box.addWidget(label("›", "muted", wrap=False))
            lab = label(STEP_NAMES[key], "step", wrap=False)
            lab.setToolTip(rich_tip(f"{PHASES[key]}: {DETAILS[key]}."))
            self.steps_box.addWidget(lab, 0, Qt.AlignmentFlag.AlignVCenter)  # the title may wrap
            self.step_labels[key] = lab

    def mark(self, current: str | None) -> None:
        keys = list(self.step_labels)
        idx = keys.index(current) if current in keys else -1
        for i, key in enumerate(keys):
            state = "done" if i < idx else "current" if i == idx else ""
            lab = self.step_labels[key]
            text = ("✓ " if state == "done" else "") + STEP_NAMES[key]
            lab.setText(text)
            polish(lab, state=state)


class RunBar(QWidget):
    toggle_log = Signal()
    toggle_system = Signal(bool)

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.panel = RunPanel()
        self.panel.hide()
        self.bar = QFrame()
        self.bar.setObjectName("runbar")
        self.dot = StatusDot()
        self.text = label("Ready", wrap=False)
        self.text.setMinimumWidth(120)
        self.elapsed = label("", "caption", wrap=False)
        self.elapsed.setToolTip(rich_tip("How long the run has taken so far (or took)."))
        self.readings = QPushButton()
        self.readings.setProperty("variant", "ghost")
        self.readings.setToolTip(rich_tip(
            "How hard the computer is working right now (other programs count too): "
            "processor, memory, the graphics card, its own memory, and its temperature. A busy "
            "graphics card during a run is normal. Click for graphs."))  # fmt: skip
        self.readings.setAccessibleName("Computer readings")
        self.readings.setMinimumWidth(1)  # its text must not widen the window
        self.readings.hide()  # shown while a run is active
        self.readings.setCursor(Qt.CursorShape.PointingHandCursor)
        self.graphs = button(
            "Computer",
            "ghost",
            "ph.chart-line",
            "Show or hide the Computer panel: how hard the processor, memory, and graphics card "
            "have been working over the last two minutes. You never need it to make recordings.",
        )
        self.graphs.setCheckable(True)
        self.readings.clicked.connect(self.graphs.toggle)
        self.graphs.toggled.connect(self.toggle_system)
        self.log_btn = button(
            "Run log",
            "ghost",
            "ph.terminal-window",
            "Show or hide every message the run writes. It's technical and you never need to "
            "read it: if something goes wrong, Details says what happened in plain words.",
        )
        self.log_btn.clicked.connect(self.toggle_log)
        self.stop_btn = button("Stop", "danger", "ph.stop",
                               "Stop the run now. Finished scripts and recordings are kept; the "
                               "recording being made is not. The computer is free again within "
                               "a few seconds.")  # fmt: skip
        self.stop_btn.clicked.connect(self._stop)
        self.details_btn = button("Details", "ghost", "ph.info",
                                  "What went wrong, or what to check, in plain words. The "
                                  "technical details are one click further.")  # fmt: skip
        self.details_btn.clicked.connect(self.show_details)
        self.details_btn.setVisible(False)
        row = QHBoxLayout(self.bar)
        row.setContentsMargins(4 * SPACE, 2 * SPACE, 3 * SPACE, 2 * SPACE)
        row.setSpacing(3 * SPACE)
        for w in (self.dot, self.text):
            row.addWidget(w)
        row.setStretch(1, 1)
        for w in (self.details_btn, self.elapsed, self.readings, self.graphs, self.log_btn,
                  self.stop_btn):  # fmt: skip
            row.addWidget(w)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.panel)
        lay.addWidget(self.bar)

        self._phase_started: dict[str, float] = {}
        self._engine: str | None = None
        self._rental: dict | None = None  # the rented GPU's last report: state, dollars
        self._was_active = False
        self._readings: list[str] = []  # the latest, in order of what matters most
        self._cleared_run = None  # the last job's run, not shown after a new or opened job
        self._timer = QTimer(self, interval=1000)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        state.run_changed.connect(self.show_run)
        state.run_event.connect(self._event)
        state.job_reset.connect(self._job_reset)
        state.system.sampled.connect(self._sample)
        THEME.changed.connect(self._restyle)
        self.show_run(state.run)

    def _job_reset(self) -> None:
        self._cleared_run = self.state.run.run_id
        self.show_run(self.state.run)

    def show_details(self) -> None:
        from steno_dictation.gui.problems import ProblemDialog, open_problem

        info = self.state.run
        failed = info.state is RunState.FAILED
        title = "The run didn't finish" if failed else "The run finished, with things to check"
        open_problem(ProblemDialog(self.window(), title, info.error or "", info.error_details or "",
                                   info.warnings, info.log_path, info.out_dir))  # fmt: skip

    def _restyle(self) -> None:
        self.dot.update()

    def _stop(self) -> None:
        self.stop_btn.setEnabled(False)  # one click is enough; stop() is idempotent anyway
        self.state.stop_run()

    def _steps_for_run(self, info) -> list[str]:
        if info.scripts_only:
            return ["llm"]
        keys = ["llm", "tts", "check"]
        job = self.state.job
        if job.get("video"):
            if self.state.app_choices()["illustrate"]:
                keys.append("images")
            keys.append("video")
        return keys

    def _event(self, ev) -> None:
        if ev.run_id != self.state.run.run_id:
            return
        if ev.type == "phase":
            self._phase_started[ev.data.get("name", "")] = time.time()
        elif ev.type == "engine":
            self._engine = ev.data.get("name")
        elif ev.type == "rental":
            self._rental = ev.data
        if ev.type in ("phase", "item", "llm", "engine", "progress", "rental"):
            self.show_run(self.state.run)

    def show_run(self, info) -> None:
        active = info.active
        if active and not self._was_active:
            self._phase_started = {}
            self._engine = self._rental = None
            self.panel.set_steps(self._steps_for_run(info))
        self._was_active = active
        self.stop_btn.setVisible(active)
        self.stop_btn.setEnabled(info.state in (RunState.STARTING, RunState.RUNNING))
        self.panel.setVisible(active)
        if active:
            self.details_btn.hide()  # it was about the last run
        if info.state is RunState.STOPPING:
            self.dot.set_kind("stopping")
            self.text.setText("Stopping…")
            self.text.setToolTip("Ending the run and freeing the computer. This takes a few "
                                 "seconds.")  # fmt: skip
        elif active:
            self.dot.set_kind("working")
            self.text.setText(PHASES.get(info.phase or "", "Starting") + "…")  # panel has more
            self.text.setToolTip("")
        else:
            shown = info.state if info.run_id != self._cleared_run else RunState.IDLE
            kind = {RunState.DONE: "done", RunState.FAILED: "failed"}.get(shown, "idle")
            self.dot.set_kind(kind)
            text = IDLE_TEXT.get(shown, "Ready")
            if shown is RunState.FAILED and info.error:
                text = f"Didn't finish: {info.error}"
            elif shown is RunState.DONE and info.out_dir:
                where = (layout.scripts_dir if info.scripts_only else layout.media_dir)(
                    info.out_dir)  # fmt: skip
                text = f"Finished. Saved in {short_path(where)}"
                if info.warnings:
                    n = len(info.warnings)
                    text = (f"Finished, with {n} thing{'s' * (n != 1)} to check (see Details). "
                            f"Saved in {short_path(where)}")  # fmt: skip
                    kind = "stopping"  # amber: done, but look
            self.dot.set_kind(kind)
            self.text.setText(text)
            self.text.setToolTip((info.error or "") if shown is RunState.FAILED else "")
            self.details_btn.setVisible(shown is RunState.FAILED or (
                shown is RunState.DONE and bool(info.warnings)))  # fmt: skip
        self._fit_readings()
        self._tick()  # also fills in the run panel

    def _show_panel(self, info) -> None:
        p = self.panel
        keys = list(p.step_labels)
        step = (f"Step {keys.index(info.phase) + 1} of {len(keys)} · "
                if info.phase in keys and len(keys) > 1 else "")  # fmt: skip
        p.title.setText(step + phase_text(info) if info.phase else "Starting…")
        p.mark(info.phase)
        f = overall_fraction(info)
        if f is None:
            p.progress.setRange(0, 0)  # busy indicator
            p.percent.setText("")
        else:
            p.progress.setRange(0, 1000)
            p.progress.setValue(int(f * 1000))
            p.percent.setText(f"{f:.0%}")
        bits, who = [], ""  # who: which writer or voice engine, for the curious (tooltip)
        if info.phase in ("llm", "images") and info.llm:
            if info.llm.get("local"):
                who = f"Script writer: {info.llm.get('model')}, on this computer."
            else:  # worth seeing: the topic leaves this computer
                who = (f"Script writer: {info.llm.get('model')}, in the cloud "
                       f"({info.llm.get('provider')}). Your topic is sent there.")  # fmt: skip
                bits.append(f"written in the cloud ({info.llm.get('provider')})")
        elif info.phase == "tts" and self._engine:
            where = "a rented GPU (RunPod)" if self._rental else "this computer"
            who = f"Voice engine: {self._engine}, on {where}."
        if self._rental and info.phase in ("tts", "check"):
            if self._rental.get("state") == "starting" and not self._rental.get("dollars"):
                bits.append("starting the rented GPU (this can take several minutes)")
            else:
                bits.append(f"on a rented GPU, about ${self._rental.get('dollars', 0):.2f} so far")
        if info.phase in DETAILS:
            bits.append(DETAILS[info.phase])
        p.detail.setToolTip(who)
        p.title.setToolTip(who)
        started = self._phase_started.get(info.phase or "")
        if started:
            bits.append(f"this step {clock(time.time() - started)}")
        left = self._time_left(info.phase, f)
        if left:
            bits.append(left)
        p.detail.setText(" · ".join(bits))

    def _time_left(self, phase: str | None, f: float | None) -> str:
        started = self._phase_started.get(phase or "")
        if not started or not f or f < 0.04:
            return ""
        spent = time.time() - started
        if spent < 15:
            return ""
        left = spent * (1 - f) / f
        if left < 60:
            return "less than a minute left in this step"
        return f"about {round(left / 60)} min left in this step"

    def _tick(self) -> None:
        """Every second: the run's clock, this step's time, and the time left."""
        info = self.state.run
        if info.started is None or (not info.active and (
                info.state is RunState.IDLE or info.run_id == self._cleared_run)):  # fmt: skip
            self.elapsed.setText("")
            self.panel.clock.setText("")
            return
        spent = clock((info.finished or time.time()) - info.started)
        self.elapsed.setText(f"{spent} elapsed" if info.active else f"took {spent}")
        self.panel.clock.setText(spent)
        if info.active:
            self._show_panel(info)

    def _sample(self, s) -> None:
        bits = [f"Processor {s.cpu_pct:.0f}%",
                f"Memory {s.ram_used_gb:.0f}/{s.ram_total_gb:.0f} GB"]  # fmt: skip
        if s.gpus:
            g = s.gpus[0]
            if g.util_pct is not None:
                bits.append(f"Graphics card {g.util_pct:.0f}%")
            if g.vram_used_gb is not None:
                bits.append(f"its memory {g.vram_used_gb:.1f}/{g.vram_total_gb:.0f} GB")
            if g.temp_c is not None:
                bits.append(f"{g.temp_c:.0f} °C")
        self._readings = bits
        self._fit_readings()

    def _fit_readings(self) -> None:
        """During a run, as many of the readings as the window has room for (the Computer
        panel, one button to the right, has them all)."""
        lay = self.bar.layout()
        m = lay.contentsMargins()
        room = self.width() - m.left() - m.right() - self.dot.sizeHint().width()
        room -= self.text.minimumWidth() + 2 * lay.spacing()
        for w in (self.details_btn, self.elapsed, self.graphs, self.log_btn, self.stop_btn):
            if not w.isHidden():
                room -= w.sizeHint().width() + lay.spacing()
        n = len(self._readings)
        self.readings.setText("   ".join(self._readings))
        while n and self.isVisible() and self.readings.sizeHint().width() > room:
            n -= 1
            self.readings.setText("   ".join(self._readings[:n]))
        self.readings.setVisible(self._was_active and (n > 0 or not self._readings))

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().resizeEvent(event)
        self._fit_readings()

    def set_graphs_shown(self, shown: bool) -> None:
        self.graphs.blockSignals(True)
        self.graphs.setChecked(shown)
        self.graphs.blockSignals(False)
