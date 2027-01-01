"""What the GUI knows about this computer: hardware, Ollama, API keys (probed in the
background), plus one live sampler (1 s) shared by the run bar and the System panel. Only this
sampler reads psutil's CPU counter, so readings stay consistent."""

from PySide6.QtCore import QObject, QTimer, Signal

from steno_dictation.gui.background import run_in_background


def _probe():
    from steno_dictation.service import recommend
    from steno_dictation.service.system import probe_hardware

    return probe_hardware(), recommend.ollama_status(), recommend.keys_configured()


class SystemInfo(QObject):
    updated = Signal()  # hardware / Ollama / keys refreshed
    sampled = Signal(object)  # a service.system.Sample, once a second

    def __init__(self, parent=None):
        super().__init__(parent)
        self.hw = None
        self.ollama = None
        self.keys: dict[str, bool] = {}
        self.sample = None
        self.error: str | None = None
        self.busy = False
        self._again = False  # asked again while busy
        self._monitor = None
        self._timer = QTimer(self, interval=1000)
        self._timer.timeout.connect(self.tick)

    def refresh(self) -> None:
        """Look at this computer again. Asked while a look is going (a key was just saved, a
        download just ended): that one started too early to see it, so another follows."""
        if self.busy:
            self._again = True
            return
        self.busy = True
        run_in_background(_probe, self._probed)

    def _probed(self, result, error) -> None:
        self.busy = False
        if self._again:
            self._again = False
            self.refresh()
            if self.hw is not None:
                return  # out of date already: it mustn't replace what's known by now
        if error is not None:
            import logging

            logging.getLogger("steno.gui").warning("checking this computer failed: %r", error)
            self.error = (  # plain words; the details are in the app log
                "This computer couldn't be checked. Help → Report a problem collects the details."
            )
        else:
            self.error = None
            self.hw, self.ollama, self.keys = result
        self.updated.emit()

    def start_sampling(self) -> None:
        if self._monitor is None:
            from steno_dictation.service.system import SystemMonitor

            self._monitor = SystemMonitor()
        self._timer.start()
        self.tick()

    def tick(self) -> None:
        if self._monitor is None:
            return
        try:
            self.sample = self._monitor.sample()
        except Exception:  # a sensor hiccup must never break the window
            return
        self.sampled.emit(self.sample)
