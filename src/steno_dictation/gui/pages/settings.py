"""Settings, in the order people care about them: how the app looks and sounds, grading,
videos, where files go and what's cleaned up, updates, commercial use, a pointer to Rent a GPU
(RunPod, ``gui/pages/rent_gpu.py``); then, under an "Advanced"
heading, cloud script writers (API keys), what the app found on this computer, and the job
file. App-level choices live in ``state.settings`` and are saved with the window layout."""

import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QRadioButton,
    QVBoxLayout,
)

from steno_dictation.gui.forms import rich_tip
from steno_dictation.gui.inputs import SpinBox
from steno_dictation.gui.learn import LearnMore
from steno_dictation.gui.pages.base import Page, register
from steno_dictation.gui.theme import THEME
from steno_dictation.gui.widgets import Banner, Card, button, hbox, label, tool_button

CHIME_LOADS_MS = 1500  # the chime loads in the background; then ask if it could play


class _MoveSignals(QObject):
    """Hands the background move's progress and result to the GUI thread (queued)."""

    progress = Signal(object, object)  # bytes done, total (may pass 2 GB: not int)
    finished = Signal(object, object)  # Moved or the exception; (source, dest)


class _MoveDialog(QDialog):
    """The move's progress, in front of the app until it's done: a grade, script, or job saved
    meanwhile would go to the folder that's about to be deleted (2026-12-23). Esc and X ask for
    Cancel; the window stays until the move has really stopped."""

    def __init__(self, parent, dest: Path, bar: QProgressBar, cancel_button, cancel):
        super().__init__(parent)
        self.setWindowTitle("Moving your jobs")
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.setMinimumWidth(440)
        self._cancel, self._done = cancel, False
        self.text = label(f"Moving your jobs to {dest}. The app can be used again when it's done.")
        lay = QVBoxLayout(self)
        lay.addWidget(self.text)
        lay.addWidget(bar)
        lay.addLayout(hbox(None, cancel_button))

    def finish(self) -> None:
        self._done = True
        self.accept()

    def reject(self) -> None:
        self._cancel()

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        if self._done:
            event.accept()
        else:
            event.ignore()
            self._cancel()


THEMES = (("system", "Same as Windows"), ("light", "Light"), ("dark", "Dark"))


def _left_behind(moved, source: Path, dest: Path) -> str:
    """What to do about the old files that are still there after a move. Some may be the only
    copy: saved during the move, and not copied (2027-01-01)."""
    if only := [str(f.relative_to(source)) for f in moved.not_copied]:
        names = ", ".join(only[:5]) + (f", and {len(only) - 5} more" if only[5:] else "")
        return (f" But {len(only)} file(s) saved during the move couldn't be copied: {names}. "
                f"Copy them from {source} to the same place in {dest} before you delete the "
                "old folder.")  # fmt: skip
    if moved.left_behind:
        return (
            f" {len(moved.left_behind)} old file(s) couldn't be deleted; delete {source} yourself."
        )
    return ""


@register
class SettingsPage(Page):
    page_id = "settings"
    title = "Settings"
    subtitle = "How the app looks and sounds, where your files go, and a few advanced options."
    icon = "ph.gear"
    order = 90
    tips = """You can leave everything here as it is: the app works well untouched.

**Sounds**: a soft chime when a long run is done, so you can do something else meanwhile.

**Video pictures**: videos show one AI picture per scene, drawn on this computer. On for
every job unless you turn it off here; off, videos show a plain title card and are made
faster.

**Where jobs are saved**: every job's scripts, recordings, and videos, and your grades, in a
folder OneDrive doesn't sync (recordings take gigabytes). Jobs from earlier versions in
Documents stay there until you move them; *Move my jobs* copies everything, checks it, and
only then deletes the old folder. The app then closes: open it again to use the new folder.

**Earlier scripts** are the scripts of past sessions. They stay on disk until this setting
deletes them (checked each time the app starts). Recordings are never deleted.

**Updates**: about twice a week the app looks on GitHub for a newer version, and shows a
button at the right end of the menu bar if there is one. Nothing is installed by itself.

**Commercial use**: tick it if you sell the recordings or use them in paid teaching. The app
then offers only voice engines that may be used that way.

**Rented cloud GPUs (RunPod)**: no graphics card, or a slow one? RunPod rents powerful
ones over the internet by the second, paid from credit you add on RunPod. It has its own
page, **Rent a GPU**, at the top of the sidebar: what it costs, and five steps to connect.

**Advanced** is for the curious; most people never open it.

- **Cloud script writers**: paste an API key to let Claude or ChatGPT write the scripts
  instead of this computer. The key is saved in Windows Credential Manager (never in a job or
  this app's folder), and your topic is sent to that company when it writes.
- **This computer** shows what the app found: the graphics card and its memory, and the
  script writer installed on this computer (Ollama). Press refresh after installing
  something. Set up, at the top of the sidebar, checks the same things and fixes them.
- **Job file**: the choices you made in the steps, as a small text file.

**More options** on the Write script and Pick voices & speed pages holds the expert settings
for those steps."""

    def __init__(self, state, parent=None):
        super().__init__(state, parent)
        refresh = tool_button("ph.arrow-clockwise", "Check this computer again, e.g. after "
                              "installing something.")  # fmt: skip
        refresh.clicked.connect(state.system.refresh)
        self.computer = label("Checking…", selectable=True)
        self.computer.setTextFormat(self.computer.textFormat().RichText)
        computer = Card("This computer", "What the app found. Set up, at the top of the "
                        "sidebar, checks the same things and helps fix them.",
                        action=refresh)  # fmt: skip
        computer.body.addWidget(self.computer)

        self.theme_group = QButtonGroup(self)
        theme = Card("Appearance", "Light or dark colors.")
        row = []
        for i, (_key, text) in enumerate(THEMES):
            rb = QRadioButton(text)
            self.theme_group.addButton(rb, i)
            row.append(rb)
        self.theme_group.idClicked.connect(self._theme)
        theme.body.addLayout(hbox(*row, None))

        self.commercial = QCheckBox("I sell these recordings or use them in paid teaching")
        self.commercial.toggled.connect(self._commercial)
        lic = Card("Commercial use", "Leave this off for your own practice.")
        lic.body.addLayout(hbox(self.commercial, None, LearnMore(
            state, "engines#Commercial use", "Which voices can I use?",
            "Opens Help: the voice engines and what each one's license allows.")))  # fmt: skip
        self.commercial.setToolTip(
            rich_tip(
                "Tick this if the practice material is sold or used in a paid course. The app "
                "then offers only voice engines whose licenses allow commercial use: it hides "
                "OmniVoice, which is for personal use only. Recordings you already made "
                "don't change."
            )
        )

        self.sounds = QCheckBox("Play a soft chime when scripts, recordings, or videos are done")
        self.sounds.setToolTip(
            rich_tip(
                "A quiet chime after the scripts are written, another after the recordings are "
                "saved, and a two-note one when the whole run is done. Handy when a run takes "
                "several minutes and you're doing something else. Windows also shows a "
                "notification when a long run ends, with or without the chime."
            )
        )
        self.sounds.toggled.connect(self._sounds)
        test = button("Play it", "ghost", "ph.speaker-high", "Hear the chime once.")
        test.clicked.connect(self._test_chime)
        sound = Card("Sounds")
        sound.body.addLayout(hbox(self.sounds, None, test))
        self.sound_problem = Banner("", "warn")  # why Play it was silent
        self.sound_problem.hide()
        sound.body.addWidget(self.sound_problem)

        from steno_dictation.service.scripts import DEFAULT_KEEP_DAYS

        self.prune = QCheckBox("Delete scripts from earlier sessions after")
        self.prune.toggled.connect(self._prune_changed)
        self.keep_days = SpinBox(minimum=1, maximum=3650, value=DEFAULT_KEEP_DAYS)
        self.keep_days.setSuffix(" days")
        self.keep_days.setFixedWidth(110)
        self.keep_days.valueChanged.connect(self._prune_changed)
        tip = rich_tip(
            "Scripts the app wrote (drafts, and earlier scripts a new run moved aside) are "
            "deleted once they haven't changed for this many days. Checked each time the app "
            "starts. Recordings, answer keys, and videos are never deleted. Untick to keep "
            "every script."
        )
        for w in (self.prune, self.keep_days):
            w.setToolTip(tip)
        open_jobs = button("Open the folder", "ghost", "ph.folder-open",
                           "Every job's scripts and recordings, by job name.")  # fmt: skip
        open_jobs.clicked.connect(self._open_jobs)
        self.prune_note = label("", "caption")
        self.prune_note.hide()
        earlier = Card("Earlier scripts", "Step 3, Review script, lists the scripts written since "
                       "you opened the app. Older ones are kept in each job's folder until "
                       "they're cleaned up here. Recordings are never deleted.")  # fmt: skip
        earlier.body.addLayout(hbox(self.prune, self.keep_days, None, open_jobs))
        earlier.body.addWidget(self.prune_note)

        where = self._jobs_folder_card()

        self.illustrate = QCheckBox("Illustrate videos with AI pictures made on this computer")
        self.illustrate.setToolTip(
            rich_tip(
                "On: each video shows a picture for every scene of the script (about every 45 "
                "seconds), drawn on this computer in about 20 seconds each. Off: videos show a "
                "plain title card and are made much faster. Turn it off if you only want the "
                "sound, or if runs take too long. If a picture can't be drawn, the video gets "
                "the title card; the recording is never held up. (The pictures are drawn by "
                "Z-Image-Turbo, which is free to use, also commercially.)"
            )
        )
        self.illustrate.toggled.connect(self._illustrate)
        self.pictures = label("", "caption")
        pictures = Card("Video pictures", "Applies to every job that makes videos (step 5, "
                        "Generate audio/video, turns videos on or off).")  # fmt: skip
        pictures.body.addWidget(self.illustrate)
        pictures.body.addWidget(self.pictures)

        keys_help = LearnMore(state, "keys", "How to get a key and add it safely",
                              "Opens Help: where to get an API key, what it costs, and how "
                              "the app keeps it.")  # fmt: skip
        self.keys = label("")
        keys = Card(
            "Cloud script writers (optional)",
            "Claude or ChatGPT can write the scripts instead of this computer. You need your "
            "own account with that company and its API key (a long password for apps). Your "
            "topic and source material are sent to that company; recordings and transcripts "
            "never are.",
        )
        keys.body.addWidget(self.keys)
        self.key_btns = {}
        for provider, name in (("anthropic", "Claude"), ("openai", "OpenAI")):
            b = button(f"Set the {name} key…", "ghost", "ph.key",
                       f"Paste your {name} API key. It's saved in Windows Credential Manager, "
                       "never in a job file, and never shown again in full.")  # fmt: skip
            b.clicked.connect(lambda _=False, p=provider, n=name: self.ask_key(p, n))
            self.key_btns[provider] = b
        keys.body.addLayout(hbox(*self.key_btns.values(), None))
        from steno_dictation.credentials import keys_file

        self.keys_file_note = label(
            f"Or put the key in a file: {keys_file()}. Open it in Notepad, paste the key on a "
            "line of its own, and save. The app moves it into Windows Credential Manager the "
            "first time it's used.", "caption", selectable=True)  # fmt: skip
        keys.body.addWidget(self.keys_file_note)
        self.keys_folder_btn = button(
            "Open the keys folder", "ghost", "ph.folder-open",
            "Opens the folder with keys.env in File Explorer (made here, with instructions "
            "inside, if it's missing).")  # fmt: skip
        self.keys_folder_btn.clicked.connect(self.open_keys_folder)
        keys.body.addLayout(hbox(self.keys_folder_btn, keys_help, None))

        self.ask_feeling = QCheckBox("Ask how I'm feeling (1 to 10) when I save a grade")
        self.ask_feeling.setToolTip(
            rich_tip(
                "A quick question when you save a result in Grade transcript. Your answer shows "
                "in Track progress next to the score, so you can see whether how you felt made "
                "a difference."
            )
        )
        self.ask_feeling.toggled.connect(self._ask_feeling)
        grading = Card("Grading", "The grading rules themselves are in step 7, Grade transcript.")
        grading.body.addWidget(self.ask_feeling)

        self.check_updates = QCheckBox("Tell me when there's a new version")
        self.check_updates.setToolTip(
            rich_tip(
                "About twice a week, while the app is open, it asks GitHub (the site the app is "
                "downloaded from) for the newest version number. If yours is older, a button "
                "appears at the right end of the menu bar. Nothing about you or your work is "
                "sent, and nothing is downloaded or installed by itself."
            )
        )
        self.check_updates.toggled.connect(self._check_updates)
        updates = Card("Updates", "To check right now: Help → Check for updates.")
        updates.body.addWidget(self.check_updates)

        view_job = button("View the job file", "ghost", "ph.file-text",
                          "Show this job's choices as text, and whether anything is missing. "
                          "You can't change them here.")  # fmt: skip
        view_job.clicked.connect(self._show_job_file)
        job = Card("Job file", "The choices you make in the steps are saved as a small text "
                   "file, job.yaml, in the job's folder (File → Save). It never contains API "
                   "keys. Copy it to make the same recordings on another computer.")  # fmt: skip
        job.body.addWidget(view_job, 0, Qt.AlignmentFlag.AlignLeft)
        self.job_card = job

        self.advanced = label("Advanced", "h1")
        advanced_note = label("Most people never need these. Nothing here has to be set to "
                              "make recordings.", "subtitle")  # fmt: skip
        # everyday choices first; what's technical last, under its own heading
        self.auto_retry = QCheckBox("Try again automatically when a step fails (recommended)")
        self.auto_retry.setToolTip(
            "When a step fails for a passing reason (the voice engine stops, a line comes out "
            "silent or cut short, the writer's reply is garbled, a file is busy), the app "
            "tries it again before telling you.\nTurn this off only if someone helping you "
            "asks to see the first failure as it happens."
        )
        self.auto_retry.toggled.connect(self._auto_retry)
        retry = Card("When something goes wrong", "The app tries a failed step again by "
                     "itself, so a brief hiccup doesn't stop your recordings.")  # fmt: skip
        retry.body.addWidget(self.auto_retry)
        retry.body.addWidget(
            LearnMore(state, "troubleshooting#What the app retries by itself",
                      "What the app retries", "Which failures are tried again. Opens Help."),
            0, Qt.AlignmentFlag.AlignLeft,
        )  # fmt: skip
        # RunPod has its own page (Rent a GPU); here only a pointer to it
        self.rented_status = label("", "caption")
        self.open_rented = button("Open Rent a GPU", "ghost", "ph.cloud",
                                  "Connect your RunPod account, see your credit, and choose "
                                  "how renting works. Opens the Rent a GPU page.")  # fmt: skip
        self.open_rented.clicked.connect(self._open_rented)
        rented = Card("Rented cloud GPUs (RunPod)", "Renting a GPU from RunPod has its own "
                      "page: Rent a GPU, at the top of the sidebar.")  # fmt: skip
        rented.body.addLayout(hbox(self.open_rented, self.rented_status, None))
        for w in (theme, sound, grading, pictures, where, earlier, updates, lic, rented,
                  self.advanced, advanced_note, retry, keys, computer, job):  # fmt: skip
            self.content.addWidget(w)
        state.system.updated.connect(self._show_system)
        self._show_system()
        self.restore_settings({})

    def _open_rented(self) -> None:
        self.state.navigate.emit("runpod")

    def _show_system(self) -> None:
        sysinfo = self.state.system
        self.rented_status.setText("Your RunPod account is connected." if sysinfo.keys.get(
            "runpod") else "Not connected.")  # fmt: skip
        if sysinfo.hw is None:
            self.computer.setText("Checking this computer…" if not sysinfo.error else sysinfo.error)
            return
        hw = sysinfo.hw
        lines = [f"<b>Processor</b>: {hw.cpu}",
                 f"<b>Memory</b>: {hw.ram_gb:.0f} GB"]  # fmt: skip
        if hw.gpus:
            g = hw.gpus[0]
            lines.append(f"<b>Graphics card</b>: {g.name}, with {g.vram_total_gb:.0f} GB of its "
                         f"own memory (driver {g.driver})")  # fmt: skip
        else:
            lines.append(f"<b>Graphics card</b>: none usable ({hw.gpu_note}). Recordings are "
                         "very slow without an NVIDIA card; Set up says more.")  # fmt: skip
        o = sysinfo.ollama
        writer = "<b>Script writer on this computer</b>: Ollama"
        if o is not None and o.running:
            models = ", ".join(m.name for m in o.models)
            lines.append(f"{writer} {o.version}, with {models}" if models else
                         f"{writer} {o.version}, with nothing downloaded yet (Set up downloads "
                         "a writer)")  # fmt: skip
        elif o is not None:
            lines.append(f"{writer} is not running or not installed (Set up installs it)")
        self.computer.setText("<br>".join(lines))
        from steno_dictation.credentials import WRITER_PROVIDERS

        names = {"anthropic": "Claude (Anthropic)", "openai": "OpenAI"}
        self.keys.setText(" · ".join(
            f"{names.get(p, p)}: {'key set up' if sysinfo.keys.get(p) else 'no key'}"
            for p in WRITER_PROVIDERS))  # fmt: skip

    def ask_key(self, provider: str, name: str) -> bool:
        """Ask for an API key and store it (``credentials.store_key``: Windows Credential Manager,
        outside any project). Returns True if one was saved."""
        dlg = QDialog(self)
        dlg.setWindowTitle(f"{name} API key")
        from PySide6.QtWidgets import QVBoxLayout

        from steno_dictation.credentials import KEY_SPECS, key_location

        spec = KEY_SPECS[provider]
        lay = QVBoxLayout(dlg)
        lay.addWidget(label(f"Paste your {name} API key (it starts with {spec.prefix}). Get one at "
                            f"{spec.console}. It's saved in {key_location()}, encrypted by "
                            "Windows for your sign-in; it's never put in a job file or sent "
                            f"anywhere but {name}.", selectable=True))  # fmt: skip
        entry = QLineEdit()
        entry.setEchoMode(QLineEdit.EchoMode.Password)
        entry.setPlaceholderText(f"{spec.prefix}…")
        lay.addWidget(entry)
        note = label("", "caption", tone="danger")
        lay.addWidget(note)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                               | QDialogButtonBox.StandardButton.Cancel)  # fmt: skip
        lay.addWidget(box)
        saved = {"ok": False}

        def save():
            value = entry.text().strip()
            if not value.startswith(spec.prefix):
                note.setText(f"That doesn't look like a {name} key (it should start with "
                             f"{spec.prefix}). Check it was pasted whole.")  # fmt: skip
                return
            try:
                self.store_key(provider, value)
            except ValueError:
                note.setText("That key has a space or line break in it. Copy it again, whole.")
                return
            except OSError as e:
                from steno_dictation.errors import explain

                note.setText(f"Couldn't save it. {explain(e).message}")
                return
            saved["ok"] = True
            dlg.accept()

        box.accepted.connect(save)
        box.rejected.connect(dlg.reject)
        dlg.exec()
        entry.clear()
        if saved["ok"]:
            self.state.system.refresh()
        return saved["ok"]

    def open_keys_folder(self) -> None:
        """Show keys.env in File Explorer, making the folder and the starter file (with its
        instructions, no keys) if Setup didn't or they were deleted. Never overwrites it."""
        from steno_dictation.credentials import init_keys_file
        from steno_dictation.gui.widgets import reveal

        try:
            path, _ = init_keys_file()
        except OSError as e:
            from steno_dictation.gui.problems import show_problem

            show_problem(self, "Couldn't make the keys folder", e)
            return
        reveal(path.parent)

    def store_key(self, provider: str, value: str) -> None:
        from steno_dictation.credentials import store_key

        store_key(provider, value)

    def _theme(self, i: int) -> None:
        mode = THEMES[i][0]
        self.state.settings["theme"] = mode
        THEME.apply_soon(mode)

    def _commercial(self, on: bool) -> None:
        self.state.settings["commercial"] = on
        self.state.settings_changed.emit()

    def _show_job_file(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("Job file")
        dlg.resize(640, 640)
        text = QPlainTextEdit(readOnly=True)
        text.setObjectName("script")
        text.setPlainText(self.state.job_yaml())
        status = label(f"⚠ {self.state.error}" if self.state.error else
                       "✓ Nothing is missing. This is read-only; change things in the steps.",
                       tone="danger" if self.state.error else "success")  # fmt: skip
        from PySide6.QtWidgets import QVBoxLayout

        lay = QVBoxLayout(dlg)
        lay.addWidget(status)
        lay.addWidget(text, 1)
        dlg.exec()

    def _prune_changed(self, *_) -> None:
        self.state.settings["prune_scripts"] = self.prune.isChecked()
        self.state.settings["keep_days"] = self.keep_days.value()
        self.keep_days.setEnabled(self.prune.isChecked())

    def _open_jobs(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        from steno_dictation.gui import state as state_mod

        folder = state_mod.OUTPUT_DIR / "jobs"
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as e:  # its drive isn't connected, say
            from steno_dictation.gui.problems import show_problem

            show_problem(self, "Can't open the jobs folder", e)
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    # --- where jobs are saved (2026-11-11: out of OneDrive) ----------------------------------
    def _jobs_folder_card(self) -> Card:
        self.jobs_where = label("", selectable=True)
        self.jobs_note = label("", "caption")
        self.move_usual = button("Move my jobs to the usual folder", "primary", "ph.folder-simple",
                                 "Copies every job and grade there, checks them, then deletes "
                                 "the old folder.")  # fmt: skip
        self.move_usual.clicked.connect(self._move_to_usual)
        self.move_other = button("Choose another folder…", "ghost", "ph.folder",
                                 "Move your jobs to a folder you choose (a new or empty one; "
                                 "a folder with files gets a Steno Dictation Generator folder "
                                 "inside it).")  # fmt: skip
        self.move_other.clicked.connect(self._move_to_chosen)
        open_jobs = button("Open the folder", "ghost", "ph.folder-open",
                           "Every job's scripts and recordings, by job name.")  # fmt: skip
        open_jobs.clicked.connect(self._open_jobs)
        self.move_bar = QProgressBar(maximum=1000, textVisible=False)
        self.move_status = label("", "caption")
        self.move_cancel = button("Cancel", "ghost")
        self.move_cancel.clicked.connect(self._cancel_move)
        for w in (self.move_bar, self.move_status, self.move_cancel):
            w.hide()
        self._moving: threading.Event | None = None  # set: cancel the move
        self._move_dialog: _MoveDialog | None = None
        self._mover = _MoveSignals(self)
        self._mover.progress.connect(self._move_progress)
        self._mover.finished.connect(self._move_finished)
        card = Card("Where jobs are saved", "Every job's scripts, recordings, and videos, and "
                    "your grades.")  # fmt: skip
        card.body.addWidget(self.jobs_where)
        card.body.addWidget(self.jobs_note)
        card.body.addLayout(hbox(self.move_usual, self.move_other, None, open_jobs))
        card.body.addWidget(self.move_status)
        self._show_jobs_folder()
        return card

    def _jobs_folder(self) -> Path:
        from steno_dictation.gui import state as state_mod

        return Path(state_mod.OUTPUT_DIR)

    def _show_jobs_folder(self) -> None:
        from steno_dictation import _paths, jobsfolder

        now, usual = self._jobs_folder(), jobsfolder.usual_folder()
        pending = jobsfolder.pending_folder(now)
        fixed = _paths.OUTPUT_DIR_REASON == "env"
        self.jobs_where.setText(str(now))
        notes, tone = [], None
        if fixed:
            notes.append("Set by STENO_OUTPUT_DIR. To save somewhere else, change or remove it.")
        elif pending is not None:
            notes.append(f"From the next start: {pending}. Close the app and open it again.")
        elif _paths.in_onedrive(now):
            tone = "warn"
            notes.append(f"This folder is in OneDrive, which uploads every recording to your "
                         f"cloud storage, and long names in it can be too long for Windows. "
                         f"Move your jobs to {usual}: OneDrive doesn't sync it.")  # fmt: skip
        elif _paths.OUTPUT_DIR_REASON == "earlier":
            notes.append(f"Earlier versions saved jobs in Documents. New installs use {usual}; "
                         "you can move your jobs there.")  # fmt: skip
        old = _paths.earlier_jobs_folder()
        if (_paths.INSTALLED and not fixed and not jobsfolder.same_folder(old, now)
                and _paths.holds_jobs(old)):  # fmt: skip
            notes.append(f"Jobs from an earlier version are still in {old}.")
        self.jobs_note.setText(" ".join(notes))
        self.jobs_note.setProperty("tone", tone)
        self.jobs_note.style().unpolish(self.jobs_note)
        self.jobs_note.style().polish(self.jobs_note)
        self.jobs_note.setVisible(bool(notes))
        if _paths.in_onedrive(now):
            self.move_usual.setText("Move my jobs out of OneDrive")
        self.move_usual.setToolTip(f"Copies every job and grade to {usual}, checks them, then "
                                   "deletes the old folder.")  # fmt: skip
        busy = self._moving is not None
        self.move_usual.setVisible(not fixed and pending is None
                                   and not jobsfolder.same_folder(now, usual))  # fmt: skip
        self.move_other.setVisible(not fixed)
        for b in (self.move_usual, self.move_other):
            b.setEnabled(not busy and not self.state.locked and pending is None)

    def set_locked(self, locked: bool) -> None:
        super().set_locked(locked)
        self._show_jobs_folder()  # no moving during a run

    def _move_to_usual(self) -> None:
        from steno_dictation import jobsfolder

        self.start_move(jobsfolder.usual_folder())

    def _move_to_chosen(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        picked = QFileDialog.getExistingDirectory(self, "Move your jobs to", str(Path.home()))
        if picked:
            from steno_dictation import jobsfolder

            self.start_move(jobsfolder.target_for(Path(picked)))

    def start_move(self, dest: Path) -> bool:
        """Move the jobs to ``dest`` in the background (``jobsfolder.move_jobs``). Returns
        False, with the reason shown, if it can't start."""
        from steno_dictation import jobsfolder

        source = self._jobs_folder()
        setup = getattr(self.window(), "pages", {}).get("setup")
        if self.state.locked:
            why = "Recordings are being made. Move the jobs folder when the run has finished."
        elif setup is not None and setup.downloading():  # the app closes after the move
            why = ("Set up is still installing or downloading. Move the jobs folder when that's "
                   "done, because the app closes afterwards.")  # fmt: skip
        else:
            why = jobsfolder.problem(source, dest)
        if why or self._moving is not None:
            self.move_status.setText(why or "")
            self.move_status.setProperty("tone", "danger")
            self.move_status.setVisible(bool(why))
            return False
        if not self._keep_script_edits() or self.state.locked or self._moving is not None:
            return False
        self._moving = threading.Event()
        self.state.hold_saves(True)
        self.move_status.setProperty("tone", None)
        self.move_status.setText(f"Moving your jobs to {dest}…")
        for w in (self.move_bar, self.move_status, self.move_cancel):
            w.show()
        self.move_bar.setValue(0)
        self.move_cancel.setEnabled(True)
        self._move_dialog = _MoveDialog(self, dest, self.move_bar, self.move_cancel,
                                        self._cancel_move)  # fmt: skip
        self._move_dialog.open()
        self._show_jobs_folder()
        cancel, signals = self._moving, self._mover

        def work():
            try:
                result = jobsfolder.move_jobs(source, dest, progress=signals.progress.emit,
                                              cancelled=cancel.is_set)  # fmt: skip
            except Exception as e:  # shown by _move_finished, in plain words
                result = e
            signals.finished.emit(result, (source, dest))

        threading.Thread(target=work, name="move-jobs", daemon=True).start()
        return True

    def _keep_script_edits(self) -> bool:
        """Scripts being edited are saved before the move: afterwards their folder is gone."""
        from PySide6.QtWidgets import QMessageBox

        from steno_dictation.gui.app import commit_typing

        commit_typing()

        def edited():
            return [v for v in getattr(self.window(), "viewers", list)() if v.modified]

        if not edited():
            return True
        sb = QMessageBox.StandardButton
        r = QMessageBox.question(
            self, "Unsaved script edits",
            "A script has edits that aren't saved. Save them before your jobs are moved?",
            sb.Save | sb.Discard | sb.Cancel)  # fmt: skip
        if r == sb.Save:  # as they are now: one may have been closed while the question was open
            return all([v.save() for v in edited()])
        if r == sb.Discard:
            for v in edited():
                v.reload()
            return True
        return False

    def _cancel_move(self) -> None:
        if self._moving is not None:
            self._moving.set()
            self._say_move("Cancelling…")

    def _say_move(self, text: str) -> None:
        self.move_status.setText(text)
        if self._move_dialog is not None:
            self._move_dialog.text.setText(text)

    def _move_progress(self, done, total) -> None:
        gb = 1024**3
        self.move_bar.setValue(int(1000 * done / total) if total else 1000)
        if self._moving is not None and self._moving.is_set():
            return  # keep saying "Cancelling…"
        self._say_move(f"Copying {done / gb:.1f} of {total / gb:.1f} GB…")

    def _move_finished(self, result, where) -> None:
        from steno_dictation import jobsfolder

        source, dest = where
        self._moving = None
        if self._move_dialog is not None:
            for w in (self.move_bar, self.move_cancel):  # they live here between moves
                w.setParent(self)
            self._move_dialog.finish()
            self._move_dialog.deleteLater()
            self._move_dialog = None
        self.move_bar.hide()
        self.move_cancel.hide()
        failed = isinstance(result, BaseException)
        self.state.hold_saves(False, moved=None if failed else (source, dest))
        if failed:
            from steno_dictation.errors import UserError, explain

            message = explain(result).message
            if not isinstance(result, UserError):
                message = f"Your jobs weren't moved; they're still where they were. {message}"
            self.move_status.setProperty("tone", "danger")
            self.move_status.setText(message)
            self._show_jobs_folder()
            return
        # the job open now and the recent jobs, at their new place
        if self.state.path is not None:
            self.state.path = jobsfolder.rebase(self.state.path, source, dest)
        recent = self.state.settings.get("recent_jobs", [])
        self.state.settings["recent_jobs"] = [str(jobsfolder.rebase(Path(p), source, dest))
                                              for p in recent]  # fmt: skip
        aside = (f" Files left by an earlier move that was cut short are in {result.set_aside}; "
                 "delete it if you don't need them." if result.set_aside else "")  # fmt: skip
        left = _left_behind(result, source, dest) + aside
        self.move_status.setProperty("tone", "success")
        self.move_status.setText(f"Your jobs are now in {dest}.{left} Close the app and open "
                                 "it again to use the new folder.")  # fmt: skip
        self._show_jobs_folder()
        from PySide6.QtWidgets import QMessageBox

        # no "later": until it starts again, the app would save into the old folder
        QMessageBox.information(
            self, "Your jobs were moved",
            f"Your jobs are now in {dest}.{left}\n\nThe app closes now. Open it again from the "
            "Start menu to use the new folder.")  # fmt: skip
        self.window().close()

    def show_prune_result(self, removed: int) -> None:
        self.prune_note.setVisible(bool(removed))
        self.prune_note.setText(
            f"At startup, {removed} script{'s' * (removed != 1)} older than "
            f"{self.keep_days.value()} days {'were' if removed != 1 else 'was'} deleted."
            if removed
            else ""
        )

    def _illustrate(self, on: bool) -> None:
        self.state.settings["illustrate"] = on
        self.state.settings_changed.emit()

    def _sounds(self, on: bool) -> None:
        self.state.settings["sounds"] = on

    def _auto_retry(self, on: bool) -> None:
        self.state.settings["auto_retry"] = on
        self.state.settings_changed.emit()

    def _ask_feeling(self, on: bool) -> None:
        self.state.settings["ask_feeling"] = on

    def _check_updates(self, on: bool) -> None:
        self.state.settings["check_updates"] = on
        self.state.settings_changed.emit()  # the menu bar's notice

    def _test_chime(self) -> None:
        win = self.window()
        if hasattr(win, "chimes"):
            was = self.state.settings.get("sounds", False)
            self.state.settings["sounds"] = True
            win.chimes.play("done")
            self.state.settings["sounds"] = was
            QTimer.singleShot(CHIME_LOADS_MS, self._chime_heard)

    def _chime_heard(self) -> None:
        self.sound_problem.set_text(self.window().chimes.trouble("done"))

    def shown_pictures(self) -> None:
        from steno_dictation.imagegen import availability, model_dir

        ready, why = availability()
        self.pictures.setText("Ready to draw pictures." if ready else
                              f"Pictures can't be drawn yet: {why}. Until then, videos show a "
                              "plain title card.")  # fmt: skip
        self.pictures.setToolTip(f"The picture maker's files: {model_dir()}" if ready else "")

    def restore_settings(self, data: dict) -> None:
        mode = self.state.settings.get("theme", "system")
        keys = [k for k, _ in THEMES]
        self.theme_group.button(keys.index(mode) if mode in keys else 0).setChecked(True)
        self.commercial.blockSignals(True)
        self.commercial.setChecked(bool(self.state.settings.get("commercial")))
        self.commercial.blockSignals(False)
        self.sounds.blockSignals(True)
        self.sounds.setChecked(bool(self.state.settings.get("sounds", False)))
        self.sounds.blockSignals(False)
        self.illustrate.blockSignals(True)
        self.illustrate.setChecked(bool(self.state.settings.get("illustrate", True)))
        self.illustrate.blockSignals(False)
        self.auto_retry.blockSignals(True)
        self.auto_retry.setChecked(bool(self.state.settings.get("auto_retry", True)))
        self.auto_retry.blockSignals(False)
        self.ask_feeling.blockSignals(True)
        self.ask_feeling.setChecked(bool(self.state.settings.get("ask_feeling", False)))
        self.ask_feeling.blockSignals(False)
        self.check_updates.blockSignals(True)
        self.check_updates.setChecked(bool(self.state.settings.get("check_updates", True)))
        self.check_updates.blockSignals(False)
        from steno_dictation.service.scripts import DEFAULT_KEEP_DAYS

        for w in (self.prune, self.keep_days):
            w.blockSignals(True)
        self.prune.setChecked(bool(self.state.settings.get("prune_scripts", True)))
        try:
            days = int(self.state.settings.get("keep_days", DEFAULT_KEEP_DAYS))
        except (TypeError, ValueError):
            days = DEFAULT_KEEP_DAYS
        self.keep_days.setValue(days)
        self.keep_days.setEnabled(self.prune.isChecked())
        for w in (self.prune, self.keep_days):
            w.blockSignals(False)
        self.shown_pictures()

    def shown(self) -> None:
        if self.state.system.hw is None and not self.state.system.busy:
            self.state.system.refresh()
