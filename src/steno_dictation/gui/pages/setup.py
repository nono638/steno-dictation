"""Set up (2026-11-01): what this computer has and what's still needed, each with a button that
gets it (downloads only start when clicked). Shown at the top of the sidebar; its icon warns
while something needed is missing.

Rows: the graphics card; Ollama and a script writer (or a cloud writer, see Settings); the
Qwen3-TTS voice engine and its model; optionally the picture engine; free disk space. Engine
installs run ``service.installer`` commands in a QProcess (output in the row, Cancel works);
writer downloads stream Ollama's /api/pull on a thread. Every install's full output goes to
``<logs>/setup.log``, and its start and result to the app log (2026-11-03).
"""

import logging
import threading
import time

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFrame, QGridLayout, QProgressBar

from steno_dictation import awake
from steno_dictation._paths import LOG_DIR
from steno_dictation.gui.background import run_in_background
from steno_dictation.gui.forms import rich_tip
from steno_dictation.gui.inputs import ComboBox
from steno_dictation.gui.learn import HelpDot, LearnMore
from steno_dictation.gui.pages.base import Page, register
from steno_dictation.gui.theme import SPACE, THEME
from steno_dictation.gui.widgets import Card, button, hbox, label
from steno_dictation.service import installer
from steno_dictation.service.recommend import DRIVER_URL

OLLAMA_URL = "https://ollama.com/download"
CANCELLED = ("Cancelled before it finished. Press the button again: it continues where it "
             "left off.")  # fmt: skip
STOP_WAIT_S = 2.0  # closing waits at most this long for what's stopped to end
SETUP_LOG_MAX = 2_000_000  # bytes; then the old one becomes setup.log.1

log = logging.getLogger("steno.setup")


def setup_log(text: str, new: bool = False) -> None:
    """Add ``text`` to ``<logs>/setup.log``; ``new`` starts an install's section (with the time,
    keeping one older file once it's big). Never fails: a log must not break an install."""
    path = LOG_DIR / "setup.log"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if new and path.exists() and path.stat().st_size > SETUP_LOG_MAX:
            path.replace(path.with_name("setup.log.1"))
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"\n{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n" if new else text)
    except OSError:
        pass


class _Pull(QObject):
    """One download of a writer. Its thread reports through here (queued signals), and only until
    ``silence``: a signal sent while the window is being taken down crashes the app
    (2026-12-31). Each signal says which download it's about."""

    progress = Signal(object, str, object)
    finished = Signal(object, object)  # None or the exception

    def __init__(self, parent=None):
        super().__init__(parent)
        self.thread: threading.Thread | None = None
        self._lock, self._over = threading.Lock(), False

    def say(self, status: str, frac) -> None:
        with self._lock:
            if not self._over:
                self.progress.emit(self, status, frac)

    def end(self, error=None) -> None:
        with self._lock:
            if not self._over:
                self.finished.emit(self, error)

    def silence(self) -> None:
        with self._lock:
            self._over = True

    def silenced(self) -> bool:
        return self._over


class SetupRow(QFrame):
    """One thing this computer needs: status icon, what it is, what's going on, an action."""

    def __init__(self, title: str, tip: str = "", help_dot=None, parent=None):
        """``tip``: what this is, in plain words (hover text on the title). ``help_dot``: a
        ``HelpDot`` shown after the title, for the rows that have a Help topic."""
        super().__init__(parent)
        self.setObjectName("row")
        self.title = label(title, "h3", wrap=False)
        self.title.setToolTip(rich_tip(tip))
        self.status = label("", "caption", selectable=True)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setMaximumHeight(8)
        self.bar.hide()
        self.action = button("", "primary")
        self.action.hide()
        self.extra = button("", "ghost")
        self.extra.hide()
        self.badge = label("", wrap=False)
        grid = QGridLayout(self)
        grid.setContentsMargins(3 * SPACE, 2 * SPACE, 3 * SPACE, 2 * SPACE)
        grid.setHorizontalSpacing(3 * SPACE)
        grid.addWidget(self.badge, 0, 0, 2, 1)
        grid.addLayout(hbox(self.title, help_dot, None) if help_dot else hbox(self.title, None),
                       0, 1)  # fmt: skip
        grid.addWidget(self.status, 1, 1)
        grid.addWidget(self.bar, 2, 1)
        grid.addWidget(self.extra, 0, 2, 2, 1)
        grid.addWidget(self.action, 0, 3, 2, 1)
        grid.setColumnStretch(1, 1)
        self.ok = False
        self.busy = False  # installing or downloading: checks leave the row alone
        self.problem = ""  # why the last try stopped: shown until the next one, or it's there

    def set(self, ok: bool | None, status: str, action: str = "", extra: str = "") -> None:
        """``ok``: True (ready), False (needed and missing), None (optional or just info)."""
        if self.busy:
            return
        if ok:
            self.problem = ""
        elif self.problem:
            status = f"{status} {self.problem}"
            action = action and "Try again"
        self.ok = bool(ok)
        mark = {True: "ph.check-circle-fill", False: "ph.warning-circle", None: "ph.info"}[ok]
        tone = {True: "success", False: "warn_text", None: "text2"}[ok]
        self.badge.setPixmap(THEME.icon(mark, tone).pixmap(22, 22))
        self.status.setText(status)
        self.action.setText(action)
        self.action.setVisible(bool(action))
        self.extra.setText(extra)
        self.extra.setVisible(bool(extra))


def _plain(what: str, error: Exception) -> str:
    """``what`` happened, and why, in plain words."""
    from steno_dictation.errors import explain

    return f"{what} {explain(error).message}"


INSTALLS = ("gpu_libs", "voices", "voice_model", "pictures")  # rows that install one at a time
WAIT = "Wait for the other download on this page to finish (or press its Cancel)."


@register
class SetupPage(Page):
    page_id = "setup"
    title = "Set up"
    subtitle = "What this computer needs to make recordings. Downloads start only when you click."
    icon = "ph.wrench"
    placement, order = "top", 1
    tips = """**Set up** checks what the app needs and gets what's missing, one click each.
Work down the list:

- **Graphics card**: your card, its driver, and its memory. With less memory, recordings
  take longer to make, but they still play at the speed you choose. Keep the driver up to date.
- **Disk space**: the downloads below need room, about 40 GB in all (80 GB with pictures).
- **Ollama** is a free program that runs the script writer on this computer. Install it
  from ollama.com, then press **Check again**.
- **The script writer** is the AI that writes your scripts (Gemma 4, a 4 to 18 GB download,
  depending on your graphics card). Or use Claude or ChatGPT instead (Settings → Cloud
  writers; needs an API key, and your topic is sent to that company).
- **The voice engine** is the program that reads scripts aloud (Qwen3-TTS, about 5 GB). Its
  **voice data** is a second download (about 4.5 GB).
- **Pictures for videos** are optional and large (about 38 GB).

Everything is downloaded once and reused. Nothing downloads unless you click."""

    def __init__(self, state, parent=None):
        super().__init__(state, parent)
        self.rows = {
            k: SetupRow(t, tip, HelpDot(state, topic, tip) if topic else None)
            for k, t, topic, tip in (
                ("gpu_libs", "Graphics card support", "start",
                 "The libraries that let this computer's graphics card write scripts and make "
                 "recordings (PyTorch and NVIDIA's). Setup left them out because you chose "
                 "RunPod only. Add them to use this computer too."),
                ("gpu", "Graphics card", "troubleshooting",
                 "The part of the computer that does the heavy work of writing and speaking. "
                 "An NVIDIA card with 12 GB of memory or more is best. Smaller cards work, and "
                 "recordings just take longer to make."),
                ("disk", "Disk space", "",
                 "Free room on the drive where recordings are saved. The downloads on this page "
                 "need about 40 GB (about 80 GB with pictures)."),
                ("ollama", "Ollama (runs the script writer)", "ollama",
                 "A free program from ollama.com. The script writer runs inside it, on this "
                 "computer, so your topics stay private. Not needed if you use a cloud writer."),
                ("writer", "Script writer", "ai",
                 "The AI that writes your scripts (Gemma 4, from Google). Downloaded once and "
                 "run on this computer by Ollama. Or use Claude or ChatGPT with your own key."),
                ("voices", "Voice engine", "engines",
                 "The program that reads scripts aloud (Qwen3-TTS). It runs on this computer."),
                ("voice_model", "Voice data", "engines",
                 "What the voice engine needs to speak. A second download, kept on this "
                 "computer."),
                ("pictures", "Pictures for videos (optional)", "",
                 "Lets videos show an AI-drawn picture for each scene. A large download. "
                 "Without it, videos show a title card, and everything else works the same."),
            )
        }  # fmt: skip
        need = Card("Needed", "Work down the list. The app is ready once each has a check mark.")
        for k in ("gpu_libs", "gpu", "disk", "ollama", "writer", "voices", "voice_model"):
            need.body.addWidget(self.rows[k])
        # the writer's size: the one that suits this card first (2026-11-21)
        self.writer_pick = ComboBox()
        self.writer_pick.setToolTip(rich_tip(
            "Which Gemma 4 to download. Bigger writes better scripts but needs more graphics "
            "memory; the recommended one runs fast on this computer."))  # fmt: skip
        self.rows["writer"].layout().addWidget(self.writer_pick, 3, 1)
        self._writer_chosen: str | None = None
        self.writer_pick.activated.connect(self._writer_picked)
        self.writer_pick.hide()
        extra = Card("Optional")
        extra.body.addWidget(self.rows["pictures"])
        self.refresh_btn = button(
            "Check again",
            "ghost",
            "ph.arrows-clockwise",
            "Look at this computer again, for example after you install Ollama.",
        )
        self.refresh_btn.clicked.connect(self._check_again)
        self.header_row.addWidget(
            LearnMore(
                state,
                "start#What Set up downloads",
                "What do I need?",
                "What each download is for. Opens Help.",
            )  # fmt: skip
        )
        self.header_row.addWidget(self.refresh_btn)
        self.content.addWidget(need)
        self.content.addWidget(extra)

        r = self.rows
        r["gpu"].extra.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(DRIVER_URL)))
        r["ollama"].action.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(OLLAMA_URL)))
        r["writer"].action.clicked.connect(self._pull_writer)
        r["writer"].extra.clicked.connect(lambda: self.state.navigate.emit("settings"))
        r["voices"].action.clicked.connect(
            lambda: self._run("voices", installer.engine_sync("qwen3tts"))
        )
        r["voice_model"].action.clicked.connect(
            lambda: self._run("voice_model", installer.model_download("qwen3tts"))
        )
        r["pictures"].action.clicked.connect(self._pictures)
        r["gpu_libs"].action.clicked.connect(self._add_gpu_libs)
        r["gpu_libs"].extra.clicked.connect(self._open_rent_gpu)
        r["gpu"].action.clicked.connect(self._open_rent_gpu)
        self._proc: QProcess | None = None
        self._busy_row: str | None = None  # the row whose installer (_proc) runs
        self._busy_what = ""  # its installer's description, for the logs
        self._busy_cmd: installer.Command | None = None
        self._cancelled = False  # Cancel was pressed for the running installer
        self._pull: _Pull | None = None
        self._cancel_pull = False
        self._pull_name = ""  # the writer being downloaded
        self._stopping = False  # the app is closing: nothing new starts
        self._gpu_libs_added = False  # added this session: the app needs a restart
        state.system.updated.connect(self.refresh)
        state.run_changed.connect(self._run_changed)
        self.refresh()

    # --- status ----------------------------------------------------------------------------
    def _open_rent_gpu(self) -> None:
        self.state.navigate.emit("runpod")

    def refresh(self, *_) -> None:
        from steno_dictation.service.compute import local_gpu_installed
        from steno_dictation.service.recommend import ENGINE_SPECS, engine_installed, gpu_advice
        from steno_dictation.service.system import free_vram_gb

        r, hw, st = self.rows, self.state.system.hw, self.state.system.ollama
        runpod_only = installer.installed_mode() and not local_gpu_installed()
        if runpod_only and not self._gpu_libs_added:
            r["gpu_libs"].show()
            r["gpu_libs"].set(
                False,
                "Not installed: Setup was told to use RunPod only. To write scripts and make "
                f"recordings on this computer too, add it (about {installer.LOCAL_GPU_GB:g} GB, "
                "once), then restart the app.",
                "Add" if installer.uv_available() else "",
                "Rent a GPU…",
            )
            for k in ("gpu", "ollama", "writer", "voices", "voice_model", "pictures"):
                r[k].set(None, "Not needed for RunPod only. Add Graphics card support above "
                               "to use this computer too.")  # fmt: skip
            self.writer_pick.hide()
            self.refresh_btn.setEnabled(True)
            self._show_disk()
            return
        if self._gpu_libs_added:  # stays until the restart that loads them
            r["gpu_libs"].set(
                True,
                "Added. Restart the app to use this computer's graphics card; then the rows "
                "below say what else it needs.",
            )
        else:
            r["gpu_libs"].set(True, "Installed.")
            r["gpu_libs"].hide()
        if hw is None:
            r["gpu"].set(None, "Checking…")
        elif hw.gpus:
            free = None if self.state.run.active else free_vram_gb()
            ok, advice = gpu_advice(hw.gpus[0], free)
            r["gpu"].set(ok, advice, "", "Get the NVIDIA driver")
        else:
            r["gpu"].set(
                None,
                "No NVIDIA graphics card found, so recordings are made on the processor: that can "
                "take hours, and may still fail. Grading, Track progress, and writing scripts "
                "with Claude or ChatGPT work as usual. "
                "If it has an NVIDIA card, install its driver. Or rent one from RunPod: see "
                "Rent a GPU.",
                "Rent a GPU…",
                "Get the NVIDIA driver",
            )
        if st is None:
            r["ollama"].set(None, "Checking…")
        elif st.running:
            r["ollama"].set(True, f"Running (version {st.version}).")
        else:
            r["ollama"].set(
                False,
                "Not running or not installed. Install it (free), start "
                "it, then press Check again.",
                "Get Ollama",
            )
        name, size = installer.recommended_writer(hw.vram_gb if hw else 0)
        have = {m.name for m in st.models} if st and st.running else set()
        gemmas = sorted(n for n in have if n.startswith("gemma4"))
        if gemmas:
            r["writer"].set(True, f"Downloaded: {', '.join(gemmas)}.")
        elif st and st.running:
            r["writer"].set(
                False,
                f"Not downloaded yet. {name} suits this computer (about {size:.0f} GB, once). "
                "Or pick another size below.",
                "Download",
                "Use a cloud writer…",
            )
        else:
            r["writer"].set(
                False,
                "Get Ollama first. Or use a cloud writer.",
                "Try again" if r["writer"].problem else "",  # Ollama stopped mid-download, say
                "Use a cloud writer…",
            )
        self._fill_writer_pick(name, show=bool(st and st.running and not gemmas))
        specs = {s.id: s for s in ENGINE_SPECS}
        engine_ok = engine_installed(specs["qwen3tts"])
        can_install = installer.uv_available()
        if engine_ok:
            r["voices"].set(True, "Installed.")
        elif installer.engine_state("qwen3tts") == "repair":  # unfinished, or out of date
            r["voices"].set(
                False,
                "Needs installing again: its last install didn't finish, or this version "
                "of the app needs an updated one. Usually quicker than the first time."
                + ("" if can_install else " The installer tool is missing: reinstall the app."),
                "Repair" if can_install else "",
            )
        else:
            r["voices"].set(
                False,
                f"Not installed yet (about {installer.ENGINE_SIZES_GB['qwen3tts']:.0f}"
                " GB, once)."
                + ("" if can_install else " The installer tool is missing: reinstall the app."),
                "Install" if can_install else "",
            )
        if installer.model_downloaded("qwen3tts"):
            r["voice_model"].set(True, "Downloaded.")
        else:
            r["voice_model"].set(
                False,
                f"Not downloaded yet (about {installer.MODEL_SIZES_GB['qwen3tts']:.1f} GB, "
                "once)." + ("" if engine_ok else " Install the voice engine first."),
                "Download" if engine_ok else "",
            )
        from steno_dictation.imagegen import MIN_FREE_GB, availability

        if availability()[0]:
            r["pictures"].set(True, "Installed. Videos get an AI picture for each scene.")
        else:
            gb, said, action = installer.MODEL_SIZES_GB["imagegen"], "Not installed.", "Install"
            if installer.engine_ready("imagegen"):  # the first of its two downloads is done
                said, action = "Half installed: its picture data is still missing.", "Download"
            else:
                gb += installer.ENGINE_SIZES_GB["imagegen"]
            r["pictures"].set(
                None,
                f"{said} About {gb:.0f} GB to download, and it needs about "
                f"{MIN_FREE_GB:g} GB of free graphics memory. Without it, videos use a title card.",
                action if can_install else "",
            )
        self.refresh_btn.setEnabled(True)
        self._show_disk()

    def _show_disk(self) -> None:
        from steno_dictation.service.preflight import _free_gb

        free = _free_gb(self.state.output_dir())
        if free is not None:
            self.rows["disk"].set(
                False if free < 20 else None,
                f"{free:.0f} GB free where the "
                "recordings are saved."
                + (" Free some space: downloads and recordings need room." if free < 20 else ""),
            )

    def _check_again(self) -> None:
        """Look at this computer again (``refresh`` only shows what was found last)."""
        self.refresh_btn.setEnabled(False)  # until ``refresh``, when the answer is here
        self.state.system.refresh()

    def _writer_picked(self, _index: int) -> None:
        self._writer_chosen = self.writer_pick.currentData()

    def _fill_writer_pick(self, suggested: str, show: bool) -> None:
        from steno_dictation.service.recommend import GEMMA_TIERS

        pick = self.writer_pick
        current = self._writer_chosen  # the person's own pick wins; else this card's
        pick.blockSignals(True)
        pick.clear()
        for name, size, desc in GEMMA_TIERS:
            mark = "Recommended: " if name == suggested else ""
            pick.addItem(f"{mark}{name} ({size:g} GB): {desc}", name)
        pick.setCurrentIndex(max(0, pick.findData(current or suggested)))
        pick.blockSignals(False)
        pick.setVisible(show and not self.rows["writer"].busy)

    def ready(self) -> bool:
        if installer.installed_mode():
            from steno_dictation.service.compute import local_gpu_installed

            if not local_gpu_installed():
                return True  # RunPod only: nothing on this page is needed
        return all(self.rows[k].ok for k in ("ollama", "writer", "voices", "voice_model"))

    def done(self) -> bool:
        return self.ready()

    def shown(self) -> None:
        self.state.system.refresh()

    def _run_changed(self, info) -> None:
        for key, row in self.rows.items():
            cancel = ((self._proc is not None and key == self._busy_row)
                      or (self._pull is not None and key == "writer"))  # fmt: skip
            wait = self._proc is not None and key in INSTALLS and not cancel
            row.action.setEnabled((not info.active and not wait) or cancel)
            row.action.setToolTip(WAIT if wait else "")

    # --- installing ------------------------------------------------------------------------
    def downloading(self) -> bool:
        """Something on this page is being installed or downloaded."""
        return self._proc is not None or self._pull is not None

    def stop_downloads(self) -> None:
        """Cancel both kinds, for closing the app: once this returns, nothing reports to this
        page any more. Waits for them to end, ``STOP_WAIT_S`` at most."""
        self._stopping = True
        give_up = time.monotonic() + STOP_WAIT_S
        pull, proc = self._pull, self._proc
        if pull is not None:
            self._cancel_pull = True
            pull.silence()
        try:
            if proc is not None:
                self._cancel()
                if proc.state() != QProcess.ProcessState.NotRunning:
                    proc.waitForFinished(int(STOP_WAIT_S * 1000))  # its end is reported in here
                if self._proc is not None:  # not started yet, or Windows is slow to end it
                    proc.finished.disconnect(self._finished)
                    self._ended(False, "cancelled")
            if pull is not None:
                pull.thread.join(max(0.0, give_up - time.monotonic()))
                self._pull_done(pull, None)
        finally:
            self._stopping = False

    def _run(self, key: str, cmd: installer.Command) -> None:
        """Run an installer command in the row, with Cancel."""
        if self._proc is not None:
            return
        row = self.rows[key]
        self._busy_row, self._busy_what = key, cmd.what
        self._busy_cmd, self._cancelled = cmd, False
        log.info("%s: started", cmd.what)
        setup_log(f"{cmd.what}: {cmd.program} {' '.join(cmd.args)}", new=True)
        proc = QProcess(self)
        env = QProcessEnvironment()
        for k, v in cmd.env.items():
            env.insert(k, v)
        proc.setProcessEnvironment(env)
        proc.setWorkingDirectory(str(cmd.cwd))
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        proc.readyReadStandardOutput.connect(self._output)
        proc.finished.connect(self._finished)
        proc.errorOccurred.connect(self._process_error)
        self._proc = proc
        row.problem = ""
        row.set(None, f"{cmd.what}… this can take a while.", "Cancel")
        row.busy = True
        row.action.clicked.disconnect()
        row.action.clicked.connect(self._cancel)
        row.bar.setRange(0, 0)
        row.bar.show()
        self._run_changed(self.state.run)  # the other installs wait for this one
        awake.start()  # until _ended: many GB, and nobody at the computer
        # until it finishes, what it installs doesn't count
        if cmd.fresh is None:
            self._begin(proc, self._mark_started(cmd))
        else:  # an old environment goes first: thousands of files, maybe deleted one by one
            row.status.setText("Clearing out the old one first…")
            run_in_background(
                lambda: self._mark_started(cmd), lambda why, other: self._begin(proc, why or other)
            )

    @staticmethod
    def _mark_started(cmd: installer.Command) -> OSError | None:
        try:
            installer.started(cmd)
        except OSError as e:  # the disk is full, or antivirus holds the file
            return e
        return None

    def _begin(self, proc: QProcess, error: Exception | None) -> None:
        if proc is not self._proc:
            return  # stopped meanwhile (``stop_downloads``)
        if self._cancelled:
            self._ended(False, "cancelled")
        elif error is not None:
            self._ended(False, f"couldn't start ({error})", _plain("It couldn't start.", error))
        else:
            proc.start(self._busy_cmd.program, self._busy_cmd.args)

    def _output(self) -> None:
        if self._proc is None or self._busy_row is None:
            return
        text = bytes(self._proc.readAllStandardOutput()).decode("utf-8", "replace")
        text = text.replace("\r\n", "\n")
        setup_log(text)
        text = text.strip()
        if text:
            self.rows[self._busy_row].status.setText(text.splitlines()[-1][:160])

    def _cancel(self) -> None:
        if self._proc is not None:
            self._cancelled = True
            if self._proc.state() == QProcess.ProcessState.NotRunning:  # ``_begin`` sees it
                self.rows[self._busy_row].status.setText("Cancelling…")
            self._proc.kill()

    def _process_error(self, error) -> None:
        """A program that can't start (antivirus blocked it, say) never reports ``finished``:
        without this, its row stays busy for good and there's nothing in the log to say why."""
        if error == QProcess.ProcessError.FailedToStart and self._proc is not None:
            setup_log(f"{self._busy_what}: couldn't start: {self._proc.errorString()}", new=True)
            self._finished(-1, QProcess.ExitStatus.CrashExit)

    def _finished(self, code: int, status) -> None:
        # a killed process can still report code 0: only a normal exit with 0 counts
        if code == 0 and status == QProcess.ExitStatus.NormalExit and not self._cancelled:
            self._ended(True, "finished")
        elif self._cancelled:
            self._ended(False, "cancelled")
        else:
            self._ended(False, f"stopped (exit code {code}; see setup.log)",
                        installer.why_stopped(code) or f"The last try stopped, code {code}. "
                        "Try again: it continues where it left off.")  # fmt: skip

    def _ended(self, ok: bool, result: str, problem: str = "") -> None:
        """The installer is over (or never started): the row goes back to normal, whatever
        happened. ``result``: for the logs; ``problem``: why it isn't there, for the row."""
        key, self._busy_row = self._busy_row, None
        self._proc = None
        awake.stop()
        row = self.rows[key]
        try:
            installer.finished(self._busy_cmd, ok)
        except OSError as e:  # without its mark it doesn't count as installed: say why
            ok, result = False, f"finished, but its marker couldn't be saved ({e})"
            problem = _plain("It was installed, but the app couldn't make a note of that. Try "
                             "again: it goes quickly this time.", e)  # fmt: skip
        if key == "gpu_libs" and ok:
            self._gpu_libs_added = True
        (log.info if ok else log.warning)("%s: %s", self._busy_what, result)
        setup_log(f"{self._busy_what}: {result}", new=True)
        row.busy = False
        row.bar.hide()
        self._reconnect(key)
        if not ok:
            row.problem = CANCELLED if self._cancelled else problem
        self.refresh()
        if not self._stopping:
            self.state.system.refresh()

    def _reconnect(self, key: str) -> None:
        row = self.rows[key]
        row.action.clicked.disconnect()
        if key == "voices":
            row.action.clicked.connect(
                lambda: self._run("voices", installer.engine_sync("qwen3tts"))
            )
        elif key == "voice_model":
            row.action.clicked.connect(
                lambda: self._run("voice_model", installer.model_download("qwen3tts"))
            )
        elif key == "pictures":
            row.action.clicked.connect(self._pictures)
        elif key == "writer":
            row.action.clicked.connect(self._pull_writer)
        elif key == "gpu_libs":
            row.action.clicked.connect(self._add_gpu_libs)
        self._run_changed(self.state.run)  # no longer Cancel: off again during a run

    def _add_gpu_libs(self) -> None:
        from steno_dictation.service.compute import save_compute

        try:
            save_compute("both")
        except OSError as e:
            row = self.rows["gpu_libs"]
            row.problem = _plain("It couldn't start.", e)
            self.refresh()
            return
        self._run("gpu_libs", installer.local_gpu_sync())

    def _pictures(self) -> None:
        if not installer.engine_ready("imagegen"):  # a cancelled engine install: finish it first
            self._run("pictures", installer.engine_sync("imagegen"))
        else:
            self._run("pictures", installer.model_download("imagegen"))

    def _pull_writer(self) -> None:
        if self._pull is not None:
            return
        hw = self.state.system.hw
        name = (
            self.writer_pick.currentData()
            or installer.recommended_writer(hw.vram_gb if hw else 0)[0]
        )
        row = self.rows["writer"]
        self.writer_pick.hide()
        self._cancel_pull = False
        pull = _Pull(self)
        pull.progress.connect(self._pull_progress)
        pull.finished.connect(self._pull_done)
        self._pull, self._pull_name = pull, name
        row.problem = ""
        row.set(None, f"Downloading {name}…", "Cancel")
        log.info("downloading the script writer %s: started", name)
        row.busy = True
        row.action.clicked.disconnect()
        row.action.clicked.connect(self._stop_pull)
        row.bar.setRange(0, 1000)
        row.bar.setValue(0)
        row.bar.show()

        def work():
            try:
                installer.pull_model(
                    name, pull.say, cancelled=lambda: self._cancel_pull or pull.silenced()
                )
                pull.end()
            except Exception as e:  # noqa: BLE001 - shown in the row
                pull.end(e)

        awake.start()  # until _pull_done
        pull.thread = threading.Thread(target=work, daemon=True, name="ollama-pull")
        pull.thread.start()

    def _stop_pull(self) -> None:
        self._cancel_pull = True
        self.rows["writer"].status.setText("Cancelling…")

    def _pull_progress(self, pull: _Pull, status: str, frac) -> None:
        if pull is not self._pull or self._cancel_pull:
            return
        row = self.rows["writer"]
        if frac is not None:
            row.bar.setValue(int(frac * 1000))
            row.status.setText(f"{status}: {frac:.0%}")
        else:
            row.status.setText(status)

    def _pull_done(self, pull: _Pull, error) -> None:
        if pull is not self._pull:
            return  # ``stop_downloads`` has ended it already
        self._pull = None
        pull.deleteLater()
        awake.stop()
        row = self.rows["writer"]
        row.busy = False
        row.bar.hide()
        self._reconnect("writer")
        if error is not None:
            from steno_dictation.applog import log_problem
            from steno_dictation.errors import explain

            why = installer.pull_problem(error, self._pull_name)
            log_problem("Downloading the script writer", why, explain(error).details)
            row.problem = f"The last try didn't finish. {why}"
        else:
            log.info("downloading the script writer: %s",
                     "cancelled" if self._cancel_pull else "finished")  # fmt: skip
            if self._cancel_pull:
                row.problem = CANCELLED
        if row.problem:
            self.refresh()
        else:
            row.set(None, "Checking…")  # and no button: "Cancel" would download it again
        if not self._stopping:
            self.state.system.refresh()
