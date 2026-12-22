"""Side panels (dockable): contextual tips for the open page, the run log, and detailed system
readings. Hidden or shown from the View menu and the run bar; they can be moved or floated."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QPlainTextEdit, QTextBrowser, QVBoxLayout, QWidget

from steno_dictation.gui.forms import rich_tip
from steno_dictation.gui.theme import SPACE
from steno_dictation.gui.widgets import Sparkline, button, hbox, label


class TipsPanel(QWidget):
    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.view = QTextBrowser(openExternalLinks=True)
        self.view.document().setDocumentMargin(3 * SPACE)
        more = button("Open Help", "link", tip="The full guide, with search.")
        more.clicked.connect(lambda: state.navigate.emit("help"))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(SPACE, SPACE, SPACE, 3 * SPACE)
        lay.addWidget(self.view, 1)
        lay.addLayout(hbox(more, None, spacing=0))
        lay.itemAt(1).layout().setContentsMargins(3 * SPACE, 0, 0, 0)

    def show_tips(self, markdown: str) -> None:
        self.view.setMarkdown(markdown or "No tips for this page.")


class LogPanel(QWidget):
    """The current run's log (the full log file is in the job's logs folder)."""

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.text = QPlainTextEdit(readOnly=True)
        self.text.setObjectName("script")
        self.text.setMaximumBlockCount(5000)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(SPACE, SPACE, SPACE, SPACE)
        lay.addWidget(label("Every message from the run, as it happens. It's technical and you "
                            "never need to read it: if something goes wrong, the Details button "
                            "says what happened in plain words.", "caption"))  # fmt: skip
        lay.addWidget(self.text)
        state.run_event.connect(self._event)
        state.job_reset.connect(self.text.clear)

    def _event(self, ev) -> None:
        if ev.run_id != self.state.run.run_id:
            return  # a late event from an earlier run
        if ev.type == "state" and ev.data.get("state") == "starting":
            self.text.clear()
        elif ev.type == "log":
            self.text.appendPlainText(ev.data.get("text", ""))
        elif ev.type == "error":
            self.text.appendPlainText(f"Problem: {ev.data.get('message')}")


class SystemPanel(QWidget):
    """Readings for the whole computer, once a second, with two minutes of history."""

    ROWS = (  # key, label, color role, scale max (None = auto)
        ("cpu", "Processor", "accent", 100.0),
        ("ram", "Memory", "accent", None),
        ("gpu", "Graphics card", "success", 100.0),
        ("vram", "Graphics card memory", "success", None),
        ("gtemp", "Graphics card temperature", "warn_text", 100.0),
        ("power", "Graphics card power", "danger", None),
    )
    TIPS = {
        "cpu": "How busy the processor is.",
        "ram": "The computer's memory in use, out of all it has.",
        "gpu": "How busy the graphics card is. It does the heavy work: writing scripts on this "
               "computer, recording the voices, and drawing pictures. Near 100% during a run "
               "is normal.",
        "vram": "The graphics card's own memory (often called VRAM) in use. The app does one "
                "heavy job at a time and gives the memory back when a run ends or you press "
                "Stop. Games and other programs use it too.",
        "gtemp": "The graphics card warms up while it works. 60 to 85 °C during a run is "
                 "normal.",
        "power": "The electricity the graphics card is drawing, in watts.",
    }  # fmt: skip

    def __init__(self, state, parent=None):
        super().__init__(parent)
        from steno_dictation.service.system import CPU_TEMP_NOTE

        grid = QGridLayout()
        grid.setHorizontalSpacing(3 * SPACE)
        grid.setVerticalSpacing(2 * SPACE)
        self.values, self.lines = {}, {}
        for r, (key, text, role, top) in enumerate(self.ROWS):
            name = label(text, "label", wrap=False)
            name.setToolTip(rich_tip(self.TIPS[key]))
            grid.addWidget(name, 2 * r, 0)
            self.values[key] = label("–", wrap=False)
            self.values[key].setToolTip(name.toolTip())
            grid.addWidget(self.values[key], 2 * r, 1, Qt.AlignmentFlag.AlignRight)
            self.lines[key] = Sparkline(role, top)
            grid.addWidget(self.lines[key], 2 * r + 1, 0, 1, 2)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(3 * SPACE, 3 * SPACE, 3 * SPACE, 3 * SPACE)
        lay.addLayout(grid)
        lay.addWidget(label(f"The last two minutes, for the whole computer; other programs "
                            f"count too. Point at a name to see what it means. "
                            f"{CPU_TEMP_NOTE}.", "caption"))  # fmt: skip
        lay.addStretch(1)
        state.system.sampled.connect(self._sample)

    def _set(self, key, text, value) -> None:
        self.values[key].setText(text)
        self.lines[key].add(value)

    def _sample(self, s) -> None:
        self._set("cpu", f"{s.cpu_pct:.0f}%", s.cpu_pct)
        self._set("ram", f"{s.ram_used_gb:.1f} / {s.ram_total_gb:.0f} GB", s.ram_used_gb)
        self.lines["ram"].maximum = s.ram_total_gb
        g = s.gpus[0] if s.gpus else None
        if g is None:
            for key in ("gpu", "vram", "gtemp", "power"):
                self._set(key, "no NVIDIA graphics card", None)
            return
        fmt = lambda v, p: "n/a" if v is None else p.format(v)  # noqa: E731
        self._set("gpu", fmt(g.util_pct, "{:.0f}%"), g.util_pct)
        self._set("vram", fmt(g.vram_used_gb, "{:.1f}") + f" / {g.vram_total_gb or 0:.0f} GB",
                  g.vram_used_gb)  # fmt: skip
        if g.vram_total_gb:
            self.lines["vram"].maximum = g.vram_total_gb
        self._set("gtemp", fmt(g.temp_c, "{:.0f} °C"), g.temp_c)
        self._set("power", fmt(g.power_w, "{:.0f} W"), g.power_w)
