"""Main window: a guided workflow. Sidebar (steps + Settings/Help) | one page at a time |
optional side panels (tips, log, system; dockable), with the run bar along the bottom.

    steno gui [job.yaml]        (or: steno-gui)

Layout, theme, and app settings are saved to ``.cache/gui/settings.ini`` in the project folder
(``STENO_GUI_SETTINGS`` overrides), not the Windows registry.
"""

import json
import logging
import os
import sys
import time
from pathlib import Path

from PySide6.QtCore import (
    QMargins,
    QRect,
    QSettings,
    QSize,
    Qt,
    QTimer,
    QtMsgType,
    qInstallMessageHandler,
)
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QCloseEvent,
    QGuiApplication,
    QKeySequence,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QDockWidget,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from steno_dictation._paths import CACHE_DIR, PROJECT_ROOT
from steno_dictation.gui.background import CANCELLED, wait_for
from steno_dictation.gui.guard import DoubleClickGuard
from steno_dictation.gui.pages import ordered
from steno_dictation.gui.panels import LogPanel, SystemPanel, TipsPanel
from steno_dictation.gui.runbar import RunBar
from steno_dictation.gui.state import AppState
from steno_dictation.gui.theme import SPACE, THEME
from steno_dictation.gui.widgets import FolderLink, button, divider, label, tool_button

LAYOUT_VERSION = 2
JOB_FILTER = "Job files (*.yaml *.yml);;All files (*)"
APP_TITLE = "Steno Dictation Generator"
UPDATE_CHECK_DELAY_MS = 5_000  # let the window finish starting first
AUTOSAVE_WAIT_S = 300.0  # after one that failed
FIRST_SIZE = QSize(1440, 900)
MIN_SIZE = QSize(980, 640)  # smaller only on a screen this doesn't fit
FRAME = QMargins(8, 31, 8, 8)  # Windows' title bar and borders, before the window has its own
TIPS_WIDTH = 1300  # on a narrower screen (1280: 1080p at 150%), the Tips panel starts closed


def available_area(widget: QWidget) -> QRect:
    """The part of the widget's screen that the taskbar leaves free (the main screen, if the
    widget isn't on any)."""
    screen = QGuiApplication.screenAt(widget.geometry().center()) if (
        widget.testAttribute(Qt.WidgetAttribute.WA_Moved)) else widget.screen()  # fmt: skip
    return (screen or QGuiApplication.primaryScreen()).availableGeometry()


def settings_path() -> Path:
    return Path(os.environ.get("STENO_GUI_SETTINGS") or CACHE_DIR / "gui" / "settings.ini")


def load_settings() -> QSettings:
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    return QSettings(str(path), QSettings.Format.IniFormat)


def commit_typing() -> None:
    """Some fields (seed, Variety, set names, word counts) reach the job when focus leaves
    them: take focus away, so a value still being typed counts before a save, close, or run."""
    focused = QApplication.focusWidget()
    if focused is not None:
        focused.clearFocus()  # emits editingFinished -> the value reaches the job


class SideScroll(QScrollArea):
    """The sidebar's job and steps: they scroll when the window is too short for all of them.
    The scroll bar takes its room from the right margin, so the titles keep theirs."""

    def __init__(self, body: QWidget, margin: int):
        super().__init__(widgetResizable=True)
        self.setObjectName("sidescroll")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._margin = margin
        body.setMinimumWidth(1)  # the sidebar is as wide as it is: nothing scrolls sideways
        self.setWidget(body)
        self.verticalScrollBar().rangeChanged.connect(self._make_room)

    def _make_room(self, _low: int, high: int) -> None:
        lay = self.widget().layout()
        m = lay.contentsMargins()
        bar = self.verticalScrollBar().sizeHint().width() if high else 0
        m.setRight(max(0, self._margin - bar))
        lay.setContentsMargins(m)


class CompareDock(QDockWidget):
    """A Compare panel: its X asks before unsaved script edits are lost."""

    def close_now(self) -> None:
        """Close without asking (the caller already did)."""
        self._asked = True
        self.close()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 (Qt naming)
        viewer = self.widget()
        if viewer.modified and not getattr(self, "_asked", False):
            sb = QMessageBox.StandardButton
            # the main window's question, not this panel's: a panel deleted meanwhile would take
            # the open question with it, and the program down
            r = QMessageBox.question(self.parentWidget(), "Unsaved script edits", "Save the "
                                     "changes to this script first?",
                                     sb.Save | sb.Discard | sb.Cancel)  # fmt: skip
            if not isValid(self):
                return
            if r != sb.Discard and (r != sb.Save or not viewer.save()):
                event.ignore()
                return
        super().closeEvent(event)


class MainWindow(QMainWindow):
    def __init__(self, state: AppState | None = None, restore: bool = True):
        super().__init__()
        from steno_dictation.gui.background import install_gc_guard

        install_gc_guard(QApplication.instance())  # before any background thread runs
        self.state = state or AppState(parent=self)
        self.setDockOptions(QMainWindow.DockOption.AnimatedDocks
                            | QMainWindow.DockOption.AllowNestedDocks)  # fmt: skip
        self.resize(FIRST_SIZE)
        self.fit_to_screen()
        self._compare_n = 0
        self._jobs_opened = 0  # goes up whenever another job takes this one's place
        self._crash_dialog = None  # the one that's open
        self._autosave_waits_until = 0.0
        self._handed_over: list[str] = []  # by another launch, for when nothing is open
        self._hand_over_timer = QTimer(self, singleShot=True, interval=300)
        self._hand_over_timer.timeout.connect(self._open_handed_over)
        if restore:
            self._load_app_settings()

        # pages
        self.stack = QStackedWidget()
        self.pages = {}
        for cls in ordered():
            page = cls(self.state)
            self.pages[cls.page_id] = page
            self.stack.addWidget(page)

        # sidebar
        self.nav: dict[str, QPushButton] = {}
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(248)  # fits "5  Generate audio/video" in bold (2026-12-16)
        side_body = QWidget()
        side_body.setObjectName("sideBody")
        side = QVBoxLayout(side_body)
        side.setContentsMargins(3 * SPACE, 5 * SPACE, 3 * SPACE, 0)
        side.setSpacing(SPACE)
        side.addWidget(label(APP_TITLE, "brand"))
        self.job_label = label("", "caption")
        self.rename_btn = tool_button("ph.pencil-simple", "Rename this job. A job is one "
                                      "practice project: its topic, scripts, and recordings. "
                                      "What it makes from then on goes in a "
                                      "folder with the new name.")  # fmt: skip
        self.rename_btn.clicked.connect(self.rename_job)
        name_row = QHBoxLayout()
        name_row.setContentsMargins(0, 0, 0, 0)
        name_row.addWidget(self.job_label, 1)
        name_row.addWidget(self.rename_btn, 0, Qt.AlignmentFlag.AlignTop)
        side.addLayout(name_row)
        self.where = FolderLink("Files are saved in", stacked=True)  # opens the job's folder
        side.addWidget(self.where)
        side.addSpacing(2 * SPACE)
        self.new_btn = button("New job", icon="ph.file-plus", tip=(
            "<qt>Start a new practice project with every step empty. You'll be asked first. "
            "The scripts and recordings this job made stay in its folder (they're still in "
            "Play recordings under All jobs), and File → Open recent brings the job "
            "back.</qt>"))  # fmt: skip
        self.new_btn.clicked.connect(self.new_job)
        side.addWidget(self.new_btn)
        side.addSpacing(4 * SPACE)
        for cls in (c for c in ordered() if c.where() == "top"):
            side.addWidget(self._nav_button(cls))
        side.addSpacing(2 * SPACE)
        steps_label = label("Step by step", "caption")
        steps_label.setToolTip("<qt>Go down the steps in order, or jump to any of them. A "
                               "green check means the step is done. Quick start above does "
                               "steps 1 to 5 for you.</qt>")  # fmt: skip
        side.addWidget(steps_label)
        steps = [c for c in ordered() if c.where() == "steps"]
        utility = [c for c in ordered() if c.where() == "bottom"]
        for cls in steps:
            side.addWidget(self._nav_button(cls))
        side.addStretch(1)
        self.side_scroll = SideScroll(side_body, 3 * SPACE)
        foot = QVBoxLayout()  # Settings and Help: always in reach
        foot.setContentsMargins(3 * SPACE, 0, 3 * SPACE, 4 * SPACE)
        foot.setSpacing(SPACE)
        foot.addWidget(divider())
        foot.addSpacing(2 * SPACE)
        for cls in utility:
            foot.addWidget(self._nav_button(cls))
        sl = QVBoxLayout(sidebar)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(0)
        sl.addWidget(self.side_scroll, 1)
        sl.addLayout(foot)

        # center: pages over the run bar
        self.runbar = RunBar(self.state)
        center = QWidget()
        cl = QVBoxLayout(center)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        cl.addWidget(self.stack, 1)
        cl.addWidget(self.runbar)
        root = QWidget()
        rl = QHBoxLayout(root)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        rl.addWidget(sidebar)
        rl.addWidget(center, 1)
        self.setCentralWidget(root)

        # side panels
        self.tips = TipsPanel(self.state)
        self.log = LogPanel(self.state)
        self.system = SystemPanel(self.state)
        self.docks = {
            "tips": self._dock("Tips for this page", "tips", self.tips,
                               Qt.DockWidgetArea.RightDockWidgetArea),
            "system": self._dock("Computer", "system", self.system,
                                 Qt.DockWidgetArea.RightDockWidgetArea),
            "log": self._dock("Run log", "log", self.log, Qt.DockWidgetArea.BottomDockWidgetArea),
        }  # fmt: skip
        self.tips.setMinimumWidth(260)
        self.docks["system"].hide()
        self.docks["log"].hide()
        if available_area(self).width() < TIPS_WIDTH:  # the page needs the room; a later choice
            self.docks["tips"].hide()  # comes back with the saved layout
        self.resizeDocks([self.docks["tips"]], [300], Qt.Orientation.Horizontal)
        self._default_state = self.saveState(LAYOUT_VERSION)
        self.runbar.toggle_log.connect(lambda: self._toggle("log"))
        self.runbar.toggle_system.connect(self.docks["system"].setVisible)
        self.docks["system"].visibilityChanged.connect(self.runbar.set_graphs_shown)
        from steno_dictation.gui.sounds import Chimes

        self.chimes = Chimes(self.state, self)
        self._build_menus()

        # wiring
        self.state.navigate.connect(self.navigate)
        self.state.help_requested.connect(self._help)
        self.state.dirty_changed.connect(self._title)
        self.state.path_changed.connect(self._title)
        self.state.job_changed.connect(self._job_changed)
        self.state.job_reset.connect(self._job_reset)
        self.state.scripts_changed.connect(self._steps_later)
        self.state.run_changed.connect(self._run_changed)
        self.state.validation_changed.connect(self._update_run_menu)
        self.state.locked_changed.connect(self._locked)
        self._steps_timer = QTimer(self, singleShot=True, interval=300)
        self._steps_timer.timeout.connect(self._update_steps)
        app = QApplication.instance()
        app.styleHints().colorSchemeChanged.connect(self._system_theme_changed)
        THEME.changed.connect(self._update_steps)
        self.state.system.updated.connect(self._steps_later)  # Set up's status

        self.navigate("idea")
        self._title()
        self._update_steps()
        self._run_changed(self.state.run)
        if restore:
            self.restore_layout()
        self.state.system.refresh()
        self.state.system.start_sampling()
        self._autosave_timer = QTimer(self, interval=30_000)
        self._autosave_timer.timeout.connect(self._autosave)
        self._autosave_timer.start()
        QTimer.singleShot(0, self.tidy_job_folders)  # after the window shows
        QTimer.singleShot(0, self.prune_scripts)
        QTimer.singleShot(0, self.check_rented)
        self._show_update()  # found on an earlier day
        self.state.settings_changed.connect(self._show_update)
        self._update_timer = QTimer(self, interval=3_600_000)  # the app may stay open for days
        self._update_timer.timeout.connect(self.auto_check_updates)
        if restore:  # without the saved settings, when it last checked isn't known
            self._update_timer.start()
            QTimer.singleShot(UPDATE_CHECK_DELAY_MS, self.auto_check_updates)

    # --- the screen --------------------------------------------------------------------------
    def fit_to_screen(self) -> None:
        """Keep the whole window, run bar included, on the free part of its screen: small
        laptops, and large text (at 150%, a 1080p screen has room for 1280x672)."""
        area = self._fit_minimum()
        if self.windowState() & (Qt.WindowState.WindowMaximized | Qt.WindowState.WindowFullScreen):
            return  # Windows sizes it
        geo = self.geometry()
        size = geo.size().boundedTo(area.size())
        moved = self.testAttribute(Qt.WidgetAttribute.WA_Moved)
        if size == geo.size() and (not moved or area.contains(geo)):
            return  # an ordinary screen: Windows places the window
        geo.setSize(size)
        if moved:
            geo.moveLeft(max(area.left(), min(geo.left(), area.right() + 1 - size.width())))
            geo.moveTop(max(area.top(), min(geo.top(), area.bottom() + 1 - size.height())))
        else:
            geo.moveCenter(area.center())
        self.setGeometry(geo)

    def _fit_minimum(self, *_) -> QRect:
        """Returns where the window's inside can be: its screen without the taskbar and frame."""
        handle = self.windowHandle()
        frame = handle.frameMargins() if handle is not None else QMargins()
        area = available_area(self).marginsRemoved(FRAME if frame.isNull() else frame)
        self.setMinimumSize(MIN_SIZE.boundedTo(area.size()))
        return area

    def showEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().showEvent(event)
        if not getattr(self, "_watches_screen", False) and self.windowHandle() is not None:
            self._watches_screen = True  # moved to a smaller screen: it must be able to shrink
            DoubleClickGuard(self)
            self.windowHandle().screenChanged.connect(self._fit_minimum)

    # --- building --------------------------------------------------------------------------
    def _nav_button(self, cls) -> QPushButton:
        b = QPushButton(f"  {cls.title.replace('&', '&&')}")
        b.setObjectName("nav")
        b.setCheckable(True)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setIconSize(QSize(18, 18))
        b.setToolTip(cls.subtitle)
        b.clicked.connect(lambda _=False, pid=cls.page_id: self.navigate(pid))
        self.nav[cls.page_id] = b
        return b

    def _dock(self, title: str, key: str, widget: QWidget, area) -> QDockWidget:
        dock = QDockWidget(title, self)
        dock.setObjectName(f"dock:{key}")  # saveState identifies docks by object name
        dock.setWidget(widget)
        dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetClosable
                         | QDockWidget.DockWidgetFeature.DockWidgetMovable
                         | QDockWidget.DockWidgetFeature.DockWidgetFloatable)  # fmt: skip
        self.addDockWidget(area, dock)
        return dock

    def _action(self, menu, text, fn, shortcut=None) -> QAction:
        a = QAction(text, self)
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
        a.triggered.connect(fn)
        menu.addAction(a)
        return a

    def _build_menus(self) -> None:
        bar = self.menuBar()
        f = bar.addMenu("&File")
        self.act_new = self._action(f, "&New job", self.new_job, QKeySequence.StandardKey.New)
        self.act_open = self._action(f, "&Open job…", self.open_job, QKeySequence.StandardKey.Open)
        self.act_rename = self._action(f, "&Rename job…", self.rename_job)
        self.examples = f.addMenu("Open an &example")
        for p in sorted((PROJECT_ROOT / "examples" / "jobs").glob("*.yaml")):
            self._action(self.examples, p.stem.replace("_", " "),
                         lambda _=False, p=p: self.open_job(p, template=True))  # fmt: skip
        self.recent_menu = f.addMenu("Open &recent")
        self.recent_menu.aboutToShow.connect(self._fill_recent)
        f.addSeparator()
        self._action(f, "&Save", self.save_job, QKeySequence.StandardKey.Save)
        self._action(f, "Save &as…", self.save_job_as, QKeySequence.StandardKey.SaveAs)
        f.addSeparator()
        self._action(f, "&Quit", self.close, QKeySequence.StandardKey.Quit)

        e = bar.addMenu("&Edit")
        self.act_undo = self._action(e, "&Undo", self.state.undo, QKeySequence.StandardKey.Undo)
        self.act_redo = self._action(e, "&Redo", self.state.redo, QKeySequence.StandardKey.Redo)
        for a in (self.act_undo, self.act_redo):  # typing fields keep their own undo
            a.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        self.state.undo_changed.connect(self._undo_state)
        self.state.locked_changed.connect(self._undo_state)
        self._undo_state()

        v = bar.addMenu("&View")
        for i, (pid, page) in enumerate(p for p in self.pages.items()):
            key = f"Ctrl+{i + 1}" if i < 9 else None
            title = page.title.replace("&", "&&")  # "Pick voices & speed": no mnemonic
            self._action(v, title, lambda _=False, pid=pid: self.navigate(pid), key)
        v.addSeparator()
        for key in ("tips", "system", "log"):
            v.addAction(self.docks[key].toggleViewAction())
        theme = v.addMenu("&Theme")
        group = QActionGroup(self)
        self.theme_actions = {}
        for mode, text in (("system", "Same as Windows"), ("light", "Light"), ("dark", "Dark")):
            a = QAction(text, self, checkable=True)
            a.triggered.connect(lambda _=False, m=mode: self.set_theme(m))
            group.addAction(a)
            theme.addAction(a)
            self.theme_actions[mode] = a
        self._check_theme()
        theme.aboutToShow.connect(self._check_theme)  # Settings changes it too
        v.addSeparator()
        reset = self._action(v, "&Reset the panels", self.reset_layout)
        reset.setToolTip("Put the Tips, Computer, and Run log panels back where they started.")
        v.setToolTipsVisible(True)

        r = bar.addMenu("&Run")
        self.act_scripts = self._action(
            r, "Write &scripts", lambda: self.start_run(scripts_only=True), "F5"
        )
        self.act_takes = self._action(r, "Make &recordings", lambda: self.start_run(False), "F6")
        self.act_stop = self._action(r, "S&top", self.state.stop_run, "Shift+F5")

        h = bar.addMenu("&Help")
        from steno_dictation.gui.pages.help import TOPICS

        for tid, title, _ in TOPICS:
            self._action(h, title, lambda _=False, t=tid: self._help(t))
        h.addSeparator()
        report = self._action(h, "Report a &problem…", self.report_problem)
        report.setToolTip("Save one file with the app's logs to send to whoever is helping you. "
                          "It leaves out scripts, recordings, and transcripts.")  # fmt: skip
        h.setToolTipsVisible(True)
        from steno_dictation.service import updates

        if updates.REPO:  # once the public repository exists
            self.act_updates = self._action(h, "Check for &updates…", self.check_updates)
        self._action(h, "&About", self.about)

        # At the menu bar's right end, only while a newer version is known
        self.update_btn = button("", "update", "ph.arrow-circle-up")
        self.update_btn.clicked.connect(self._offer_update)
        self.update_btn.hide()
        bar.setCornerWidget(self.update_btn, Qt.Corner.TopRightCorner)

    def _undo_state(self, *_) -> None:
        self.act_undo.setEnabled(self.state.can_undo())
        self.act_redo.setEnabled(self.state.can_redo())

    def _fill_recent(self) -> None:
        self.recent_menu.clear()
        recent = self.state.recent_jobs()
        for p in recent:
            label_text = p.parent.name if p.name == "job.yaml" else p.stem
            a = self.recent_menu.addAction(f"{label_text}   ({p.parent})")
            a.triggered.connect(lambda _=False, p=p: self.open_job(p))
        if not recent:
            self.recent_menu.addAction("(none yet)").setEnabled(False)

    def _autosave(self) -> None:
        """Save a job that has a file, every half minute while it has unsaved changes."""
        if (self.state.settings.get("autosave", True) and self.state.dirty
                and self.state.path is not None and not self.state.run.active
                and QApplication.activeModalWidget() is None  # it may be asking "Save first?"
                and time.monotonic() >= self._autosave_waits_until):  # fmt: skip
            try:
                self.state.save()
            except OSError as e:  # Save (Ctrl+S) shows the problem
                logging.getLogger("steno.gui").warning("autosave failed: %s", e)
                # finding that out takes 3 s if another program holds the file: not every 30 s
                self._autosave_waits_until = time.monotonic() + AUTOSAVE_WAIT_S

    def _notify_done(self, info) -> None:
        """A long run ended while the window was in the background: a Windows notification."""
        from PySide6.QtWidgets import QSystemTrayIcon

        if self.isActiveWindow() or not QSystemTrayIcon.isSystemTrayAvailable():
            return
        if not info.started or (info.finished or 0) - info.started < 60:
            return
        if getattr(self, "_tray", None) is None:
            self._tray = QSystemTrayIcon(self.windowIcon(), self)
            self._tray.messageClicked.connect(self.activateWindow)
        self._tray.show()
        done = info.state.value == "done"
        self._tray.showMessage(
            APP_TITLE, "Your recordings are ready." if done and not info.scripts_only else
            "Your scripts are ready." if done else "The run didn't finish. " + (info.error or ""),
            QSystemTrayIcon.MessageIcon.Information if done else
            QSystemTrayIcon.MessageIcon.Warning, 8000)  # fmt: skip

    # --- navigation ------------------------------------------------------------------------
    def navigate(self, page_id: str) -> None:
        page = self.pages.get(page_id)
        if page is None:
            return
        self.stack.setCurrentWidget(page)
        for pid, b in self.nav.items():
            b.setChecked(pid == page_id)
        if self.side_scroll.widget().isAncestorOf(self.nav[page_id]):
            self.side_scroll.ensureWidgetVisible(self.nav[page_id], 0, 4 * SPACE)
        self.tips.show_tips(page.tips)
        page.shown()

    @property
    def current_page(self):
        return self.stack.currentWidget()

    def _help(self, topic: str) -> None:
        self.navigate("help")
        self.pages["help"].show_topic(topic)

    def _toggle(self, key: str) -> None:
        dock = self.docks[key]
        dock.setVisible(not dock.isVisible())
        if dock.isVisible():
            dock.raise_()

    def _steps_later(self, *_) -> None:
        self._steps_timer.start()

    def _update_steps(self) -> None:
        for pid, b in self.nav.items():
            page = self.pages[pid]
            done = page.step is not None and page.done()
            name = "ph.check-circle-fill" if done else page.icon
            tone = "success" if done else "text2"
            if pid == "setup" and self.state.system.hw is not None:
                ready = page.done()  # something needed is missing: say so in the sidebar
                name, tone = ("ph.check-circle-fill", "success") if ready else (
                    "ph.warning-circle", "warn_text")  # fmt: skip
                b.setToolTip("Everything needed is ready." if ready else
                             "Something this computer needs is missing: open Set up.")  # fmt: skip
            b.setIcon(THEME.icon(name, tone, active="accent"))
            title = page.title.replace("&", "&&")  # a lone & would be a keyboard mnemonic
            label_text = f"  {page.step}  {title}" if page.step else f"  {title}"
            b.setText(label_text)

    def _job_changed(self, *_) -> None:
        self._title()
        self._steps_later()

    # --- runs --------------------------------------------------------------------------------
    def start_run(self, scripts_only: bool, regenerate: bool = False,
                  rerecord: bool = False) -> bool:  # fmt: skip
        sb, job = QMessageBox.StandardButton, self._jobs_opened
        if self.state.run.active or not self.confirm_start():
            return False
        # No is what Enter or Space picks where something is replaced: a second press of the key
        # that started this must not answer a question nobody has read
        if regenerate and QMessageBox.question(
                self, "Rewrite scripts?", "This job's scripts will be replaced by "
                "new ones. Continue?", sb.Yes | sb.No, sb.No) != sb.Yes:  # fmt: skip
            return False
        if rerecord and not scripts_only and QMessageBox.question(
                self, "Make the recordings again?", "Every recording in this job will be made "
                "again, and its old files replaced. That can take a long time. Continue?",
                sb.Yes | sb.No, sb.No) != sb.Yes:  # fmt: skip
            return False
        from steno_dictation.gui.problems import ProblemDialog, open_problem, show_problem

        try:
            if not self.state.validate():  # an invalid job is reported by start_run below
                # it asks Ollama, and may ask RunPod or look for the internet: seconds, if one
                # doesn't answer
                check = self.state.preflight(scripts_only, regenerate, rerecord,
                                             run=self._checking)  # fmt: skip
                if check is CANCELLED:
                    return False
                if check.problems:
                    open_problem(ProblemDialog(self, "Not ready to start yet",
                                               "\n\n".join(check.problems)))  # fmt: skip
                    return False
                if check.warnings and QMessageBox.question(
                        self, "Before you start", "\n\n".join(check.warnings)
                        + "\n\nStart anyway?") != QMessageBox.StandardButton.Yes:  # fmt: skip
                    return False
            from steno_dictation.gui.runpod_card import confirm_rental
            from steno_dictation.service import runpod

            if runpod.will_rent(scripts_only, self.state.compute()) and not confirm_rental(
                    self, self.state):  # fmt: skip
                return False
            if job != self._jobs_opened:
                return False  # the answers above were about another job
            self.state.start_run(scripts_only, regenerate, rerecord)
        except Exception as e:  # JobError, RunBusy, OSError: show it, don't crash
            show_problem(self, "Can't start", e)
            return False
        return True

    def _checking(self, check):
        return wait_for(self, check, "Checking that everything is ready…")

    def confirm_start(self) -> bool:
        """Commit the field being typed in (some save when focus leaves them, and the run
        snapshots the job now). Scripts edited but not saved would not be used, so ask."""
        commit_typing()
        edited = [v for v in self.viewers() if v.modified]
        if not edited:
            return True
        r = QMessageBox.question(
            self, "Unsaved script edits", "A script has edits that aren't saved, so the run "
            "wouldn't use them. Save them first?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
        )  # fmt: skip
        if r == QMessageBox.StandardButton.Save:
            return all([v.save() for v in edited])  # kept on disk or failed: don't start
        if r == QMessageBox.StandardButton.Discard:
            for v in self.viewers():  # as they are now, after the question
                if v.modified:
                    v.reload()
            return True
        return False

    def viewers(self):
        from steno_dictation.gui.script_viewer import ScriptViewer

        return self.findChildren(ScriptViewer)

    def open_compare(self, path: Path) -> QDockWidget:
        from steno_dictation.gui.script_viewer import ScriptViewer

        for dock in self.findChildren(CompareDock):  # already open: bring it forward
            if dock.widget().path == Path(path) and not dock.isHidden():
                dock.raise_()
                return dock
        self._compare_n += 1
        viewer = ScriptViewer(self.state)
        viewer.set_path(Path(path))
        dock = CompareDock(f"Compare: {Path(path).parent.name}", self)
        dock.setObjectName(f"compare:{self._compare_n}")
        dock.setWidget(viewer)
        dock.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
        self.resizeDocks([dock], [520], Qt.Orientation.Horizontal)
        return dock

    def _update_run_menu(self, *_) -> None:
        ready = not self.state.run.active and not self.state.error
        self.act_scripts.setEnabled(ready)
        self.act_takes.setEnabled(ready)

    def _run_changed(self, info) -> None:
        self._update_run_menu()
        self.act_stop.setEnabled(info.state.value in ("starting", "running"))
        was, self._was_active = getattr(self, "_was_active", False), info.active
        if was and not info.active and info.state.value in ("done", "failed"):
            self._notify_done(info)
            if info.state.value == "failed" and info.run_id != self.runbar._cleared_run:
                self.runbar.show_details()  # what went wrong, in plain words
        self._steps_later()

    def _locked(self, locked: bool) -> None:
        for a in (self.act_new, self.act_open, self.act_rename, self.examples.menuAction(),
                  self.new_btn, self.rename_btn):  # fmt: skip
            a.setEnabled(not locked)

    # --- files ----------------------------------------------------------------------------
    def rename_job(self) -> None:
        """Ask for a new job name. Anything can be typed; it's made safe for a folder name
        (``state.safe_job_name``)."""
        from PySide6.QtWidgets import QInputDialog

        from steno_dictation.gui.state import OUTPUT_DIR, safe_job_name

        if self.state.locked:
            return
        dlg = QInputDialog(self)
        dlg.setWindowTitle("Rename the job")
        text = (f"Name this job. Its scripts and recordings go in a folder of this name in "
                f"{OUTPUT_DIR / 'jobs'}.")  # fmt: skip
        if self.state.output_dir().exists():
            text += ("\n\nFiles already made aren't moved: they stay in the folder "
                     f"“{self.state.output_dir().name}”, and this job won't use them under its "
                     "new name.")  # fmt: skip
        dlg.setLabelText(text)
        dlg.setTextValue(str(self.state.get("name") or ""))
        if not dlg.exec():
            return
        name = safe_job_name(dlg.textValue())
        if name and name != self.state.get("name"):
            target, own = OUTPUT_DIR / "jobs" / name, self.state.output_dir()
            try:  # the same folder in other capitals (Windows) is this job's own
                same = own.exists() and os.path.samefile(target, own)
            except OSError:
                same = False
            if target.exists() and not same:  # its job.yaml and files are another job's
                QMessageBox.information(
                    self, "Rename the job",
                    f"There's already a job called “{name}”. Pick another name.",
                )  # fmt: skip
                return
            self.state.set(("name",), name, "sidebar")

    def _title(self, *_) -> None:
        name = self.state.get("name") or "job"
        self.job_label.setText(f"Job: {name}" + ("\nnot saved" if self.state.dirty else ""))
        self.where.set_path(self.state.output_dir(), "Everything this job makes is saved here: "
                            "its scripts, its recordings with their videos and answer keys, and "
                            "the choices you made (job.yaml).")  # fmt: skip
        where = f" ({self.state.path.name})" if self.state.path else ""
        self.setWindowTitle(f"{APP_TITLE}: {name}{where}[*]")
        self.setWindowModified(self.state.dirty)

    def _ok_to_discard(self) -> bool:
        """Before the job is replaced or the app closes: unsaved job settings and unsaved
        script edits (Review, Compare panels) are saved or dropped only when the user says."""
        commit_typing()
        edited = [v for v in self.viewers() if v.modified]
        if not self.state.dirty and not edited:
            return True
        sb = QMessageBox.StandardButton
        if self.state.dirty and edited:
            title, what = "Unsaved changes", "this job and its scripts"
        elif self.state.dirty:
            title, what = "Unsaved job", "this job"
        else:
            title, what = "Unsaved script edits", "the scripts"
        r = QMessageBox.question(self, title, f"Save the changes to {what} first?",
                                 sb.Save | sb.Discard | sb.Cancel)  # fmt: skip
        if r == sb.Save:
            return self._save_all(edited)
        if r == sb.Discard:
            for v in self.viewers():  # as they are now, after the question
                if v.modified:
                    v.reload()
            return True
        return False

    def new_job(self) -> None:
        """Always asks first (it clears every step), and offers to save unsaved changes."""
        if self.state.locked:
            return
        commit_typing()
        sb = QMessageBox.StandardButton
        name = self.state.get("name") or "job"
        text = (f"Start a new job? Every step starts over, empty. The files “{name}” made stay "
                f"in {self.state.output_dir()}.")  # fmt: skip
        edited = [v for v in self.viewers() if v.modified]
        if self.state.dirty or edited:
            text += "\n\nThis job has changes that aren't saved. Save them first?"
            r = QMessageBox.question(self, "New job", text, sb.Save | sb.Discard | sb.Cancel)
            if r == sb.Cancel or (r == sb.Save and not self._save_all(edited)):
                return
        elif QMessageBox.question(self, "New job", text, sb.Yes | sb.No) != sb.Yes:
            return
        for v in self.viewers():
            if v.modified:
                v.reload()  # their edits were saved or discarded above
        self.state.new()
        self.navigate("idea")

    def _save_all(self, viewers) -> bool:
        if not all([v.save() for v in viewers]):
            return False
        return not self.state.dirty or self.save_job()

    def _job_reset(self) -> None:
        """A new or opened job: Compare panels showed the old job's scripts."""
        self._jobs_opened += 1
        for dock in self.findChildren(QDockWidget):
            if isinstance(dock, CompareDock):
                dock.close_now()

    def open_job(self, path=None, template: bool = False, asked: bool = False) -> None:
        """``template``: an example; Save then goes to the job's own folder, not over it.
        ``asked``: whether to save this job's changes has been answered already."""
        if self.state.locked or not (asked or self._ok_to_discard()):
            return
        if not path:
            start = str(self.state.path.parent if self.state.path else
                        self.state.output_dir().parent)  # fmt: skip
            path, _ = QFileDialog.getOpenFileName(self, "Open job", start, JOB_FILTER)
            if not path:
                return
        try:
            self.state.open(Path(path), template=template)
        except Exception as e:
            from steno_dictation.gui.problems import show_problem

            show_problem(self, f"Can't open {Path(path).name}", e)
            return
        if self.state.left_out:
            QMessageBox.information(
                self, "Some settings were left out",
                f"These settings in {Path(path).name} couldn't be read, so the job opened "
                f"without them:\n\n{chr(10).join(self.state.left_out)}\n\nThe file itself "
                "only changes when you save the job.")  # fmt: skip

    def save_job(self) -> bool:
        """Saves to the job's own folder (``job.yaml`` next to its scripts and recordings),
        unless it was opened from, or saved as, a file somewhere else."""
        commit_typing()
        try:
            self.state.save()
            return True
        except OSError as e:
            from steno_dictation.gui.problems import show_problem

            show_problem(self, "Can't save", e)
            return False

    def save_job_as(self) -> bool:
        commit_typing()
        default = str(self.state.save_target())
        path, _ = QFileDialog.getSaveFileName(self, "Save job", default, JOB_FILTER)
        if not path:
            return False
        try:
            self.state.save(Path(path))
            return True
        except OSError as e:
            from steno_dictation.gui.problems import show_problem

            show_problem(self, "Can't save", e)
            return False

    def check_updates(self) -> None:
        from steno_dictation.gui.background import run_in_background
        from steno_dictation.service import updates

        self.act_updates.setEnabled(False)  # one at a time: each shows its answer in a box
        run_in_background(updates.check, self._updates_checked)

    def auto_check_updates(self) -> None:
        """About twice a week, without a word unless there's a newer version. If GitHub can't be
        reached, the next hourly look tries again."""
        from steno_dictation.gui.background import run_in_background
        from steno_dictation.service import updates

        s = self.state.settings
        if (updates.REPO and s.get("check_updates", True)
                and updates.due(s.get("updates_checked"), time.time())):  # fmt: skip
            run_in_background(updates.check, self._auto_checked)

    def _auto_checked(self, result, error) -> None:
        if error is None:
            self._remember_update(result)

    def _remember_update(self, result) -> None:
        """Kept in the settings, so the notice is there at the next start without asking again."""
        s = self.state.settings
        s["updates_checked"] = time.time()
        s["update_found"] = {"latest": result.latest, "url": result.url} if result.newer else None
        self._show_update()

    def _known_update(self):
        """The newer version found earlier, or None (none, or it's installed by now)."""
        from steno_dictation.service import updates

        found = self.state.settings.get("update_found")
        if not isinstance(found, dict) or not found.get("latest") or not found.get("url"):
            return None
        update = updates.Update(updates.current_version(), str(found["latest"]),
                                str(found["url"]))  # fmt: skip
        return update if update.newer else None

    def _show_update(self) -> None:
        update = self._known_update()
        if update is not None:
            self.update_btn.setText(f"Update available: {update.latest.lstrip('vV')}")
            self.update_btn.setToolTip(f"You have version {update.current}. Click to get the new "
                                       "one.")  # fmt: skip
        self.update_btn.setVisible(
            update is not None and bool(self.state.settings.get("check_updates", True))
        )
        self.update_btn.adjustSize()
        bar = self.menuBar()  # it only makes room for its corner when it's laid out again
        QApplication.sendEvent(bar, QResizeEvent(bar.size(), bar.size()))

    def _offer_update(self) -> None:
        update = self._known_update()
        if update is not None:
            self._ask_to_update(update)

    def _ask_to_update(self, update) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        if QMessageBox.question(self, "Update available", (
                f"Version {update.latest.lstrip('vV')} is available (you have {update.current}). "
                "Open the download page?\n\nTo update, download the installer there, close this "
                "app, and run it. Your jobs, recordings, and settings stay.")
        ) == QMessageBox.StandardButton.Yes:  # fmt: skip
            QDesktopServices.openUrl(QUrl(update.url))

    def _updates_checked(self, result, error) -> None:
        self.act_updates.setEnabled(True)
        if error is None:
            self._remember_update(result)
        if error is not None:
            QMessageBox.information(self, "Check for updates", "Couldn't reach GitHub to check "
                                    "for updates. Check the internet connection.")  # fmt: skip
        elif result.newer:
            self._ask_to_update(result)
        else:
            QMessageBox.information(
                self, "Check for updates", f"You have the newest version ({result.current})."
            )

    def report_problem(self) -> None:
        from steno_dictation.gui.problems import save_report

        info = self.state.run
        extra = "\n\n".join(filter(None, [info.error, info.error_details, *info.warnings]))
        save_report(self, self.state.output_dir(), extra)

    def show_crash(self, exc: BaseException) -> None:
        """An unexpected error on the GUI thread (``applog.on_crash``): say so, don't vanish."""
        from steno_dictation.errors import explain
        from steno_dictation.gui.problems import ProblemDialog, open_problem

        if self._crash_dialog is not None:
            return  # one that repeats (in a timer, say) would bury the window; it's in the log
        why = explain(exc)
        text = f"{why.message} The app keeps running; if something looks wrong, restart it."
        self._crash_dialog = dlg = ProblemDialog(self, "Something went wrong", text, why.details,
                                                 job_dir=self.state.output_dir())  # fmt: skip
        dlg.finished.connect(self._crash_read)
        open_problem(dlg)

    def _crash_read(self, *_) -> None:
        self._crash_dialog = None

    def about(self) -> None:
        from steno_dictation import __version__

        QMessageBox.about(self, f"About {APP_TITLE}", (
            f"<b>{APP_TITLE}</b> {__version__}<br>Dictation practice for court reporters: "
            "recordings at an exact speed, each with its answer key, and grading for your "
            "transcripts.<br><br>The scripts are written by AI and the voices are computer "
            "voices. The scripts are made up for practice and are not fact-checked.<br><br>"
            "Scripts, recordings, and transcripts stay on this computer."))  # fmt: skip

    def tidy_job_folders(self) -> int:
        """Bring job folders made by earlier versions into today's layout (``layout``):
        recordings in ``recordings/``, their video, MP3, and answer key in ``media/``."""
        from steno_dictation.gui import state as state_mod
        from steno_dictation.service.scripts import tidy_jobs

        if self.state.run.active:
            return 0
        from steno_dictation.applog import clean_temp

        clean_temp()  # what stopped runs left behind
        moved = tidy_jobs(state_mod.OUTPUT_DIR / "jobs")
        if moved:
            self.state.scripts_changed.emit()
            self.pages["results"].refresh()
        return len(moved)

    def check_rented(self) -> None:
        """Cancel work a crash or a power cut left on a rented GPU (``rental.startup_check``; it
        asks RunPod nothing on a copy that never rented)."""
        from steno_dictation.gui.background import run_in_background
        from steno_dictation.service import rental, spend

        if spend.used():
            run_in_background(rental.startup_check, self._rented_checked)

    def _rented_checked(self, _result, _error) -> None:
        self.pages["runpod"].rented._show()  # what was spent may have changed

    def prune_scripts(self) -> int:
        """Delete scripts from earlier sessions older than the Settings limit (on by default,
        180 days). Never this session's scripts, never recordings."""
        from steno_dictation.gui import state as state_mod
        from steno_dictation.service.scripts import DEFAULT_KEEP_DAYS, prune

        s = self.state.settings
        if not s.get("prune_scripts", True) or self.state.run.active:
            return 0
        try:
            days = max(1, int(s.get("keep_days", DEFAULT_KEEP_DAYS)))
        except (TypeError, ValueError):
            days = DEFAULT_KEEP_DAYS
        keep = [p.parent for p in self.state.opened_scripts]
        keep += [p.parent for _, p in self.state.planned_scripts()
                 if self.state.script_status(p) == "session"]  # fmt: skip
        try:
            removed = prune(state_mod.OUTPUT_DIR / "jobs", days, keep=keep)
        except OSError:
            return 0
        self.pages["settings"].show_prune_result(len(removed))
        return len(removed)

    # --- theme and layout ------------------------------------------------------------------
    def set_theme(self, mode: str) -> None:
        self.state.settings["theme"] = mode
        THEME.apply_soon(mode)
        self.pages["settings"].restore_settings({})

    def _check_theme(self) -> None:
        self.theme_actions.get(THEME.mode, self.theme_actions["system"]).setChecked(True)

    def _system_theme_changed(self, *_) -> None:
        if THEME.mode == "system":
            THEME.apply()

    def _load_app_settings(self) -> None:
        s = load_settings()
        try:
            self.state.settings.update(json.loads(s.value("app/settings", "{}") or "{}"))
        except (TypeError, ValueError):
            pass

    def save_layout(self) -> None:
        s = load_settings()
        s.setValue("layout/version", LAYOUT_VERSION)
        s.setValue("layout/geometry", self.saveGeometry())
        s.setValue("layout/state", self.saveState(LAYOUT_VERSION))
        s.setValue("layout/page", self.stack.currentWidget().page_id)
        s.setValue("layout/pages", json.dumps({pid: p.save_settings()
                                               for pid, p in self.pages.items()}))  # fmt: skip
        s.setValue("app/settings", json.dumps(self.state.settings))
        s.setValue("job/path", str(self.state.path) if self.state.path else "")
        s.sync()

    def restore_layout(self) -> None:
        s = load_settings()
        if int(s.value("layout/version", 0) or 0) != LAYOUT_VERSION:
            return  # from another version (or none): keep the default layout
        geom, state = s.value("layout/geometry"), s.value("layout/state")
        if geom is not None:
            self.restoreGeometry(geom)
            self.fit_to_screen()  # it may have been another, larger screen
        if state is not None:
            self.restoreState(state, LAYOUT_VERSION)
        try:
            per_page = json.loads(s.value("layout/pages", "{}") or "{}")
        except (TypeError, ValueError):
            per_page = {}
        for pid, data in per_page.items():
            if pid in self.pages and isinstance(data, dict):
                self.pages[pid].restore_settings(data)
        page = s.value("layout/page", "idea")
        if page in self.pages:
            self.navigate(page)

    def reset_layout(self) -> None:
        compare = [d for d in self.findChildren(QDockWidget)
                   if d.objectName().startswith("compare:")]  # fmt: skip
        if any(v.modified for d in compare for v in self.viewers() if d.isAncestorOf(v)) and (
            QMessageBox.question(
                self,
                "Reset the panels",
                "This closes the Compare panels, and a script edited there "
                "isn't saved. Close them anyway?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )  # fmt: skip
            != QMessageBox.StandardButton.Yes
        ):
            return
        for dock in self.findChildren(QDockWidget):
            if isinstance(dock, CompareDock):
                dock.close_now()
        self.restoreState(self._default_state, LAYOUT_VERSION)

    # --- closing ---------------------------------------------------------------------------
    def hand_over(self, args: list[str]) -> None:
        """The app was started again, perhaps with a job file to open (``_listen_for_others``).
        While a dialog or a menu is open, the file waits: opened under it, the answer (rename,
        save as, "Make the recordings again?") would go to the new job."""
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()
        if args:
            self._handed_over = args
            self._open_handed_over()

    def _open_handed_over(self) -> None:
        if QApplication.activeModalWidget() or QApplication.activePopupWidget():
            self._hand_over_timer.start()  # look again in a moment
            return
        args, self._handed_over = self._handed_over, []
        if not args:
            return
        path = Path(args[0])
        if not self.state.locked:
            self.open_job(path)
            return
        box = QMessageBox(QMessageBox.Icon.Information, "A job is running",
                          f"{path.name} can be opened when the scripts or "
                          "recordings being made are done (File → Open job).",
                          QMessageBox.StandardButton.Ok, self)  # fmt: skip
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.open()  # without blocking

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 (Qt naming)
        if self.state.run.active and QMessageBox.question(
                self, "A job is running", "The app is still making this job's scripts or "
                "recordings. Stop and close the app? Scripts already written are kept.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:  # fmt: skip
            event.ignore()
            return
        setup = self.pages["setup"]
        if setup.downloading() and QMessageBox.question(
                self, "A download is still going", "Set up is still installing or downloading. "
                "Close the app anyway? Next time, press the button in Set up again: it goes on "
                "from where it stopped.", QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:  # fmt: skip
            event.ignore()
            return
        if not self._ok_to_discard():  # unsaved job settings and script edits
            event.ignore()
            return
        if self._handed_over and not self.state.locked:
            # a job was double-clicked in Explorer while the app asked: open it instead
            event.ignore()
            args, self._handed_over = self._handed_over, []
            self.open_job(Path(args[0]), asked=True)
            return
        self.save_layout()
        server = getattr(self, "_instance_server", None)
        if server is not None:
            server.close()  # from here on, starting the app opens a new window
        setup.stop_downloads()
        if self.state.run.active:
            # seconds, while Ollama lets go of the writer or RunPod is told to stop: a window
            # that stays up and doesn't answer looks broken, and gets killed halfway
            for w in (self, *self.findChildren(QDockWidget)):
                if w.isWindow():
                    w.hide()
            self.state.shutdown()  # kills the run's process tree, unloads Ollama
        event.accept()


APP_ID = "StenoDictation.App"  # Windows taskbar identity (the installer's shortcuts use it too)
RUNNING_MUTEX = "StenoDictation.Running"  # the installer waits for the app to close (AppMutex)
ICON = Path(__file__).resolve().parent / "assets" / "steno.ico"


def _windows_identity() -> None:
    """Group the app's windows under its own taskbar icon (not pythonw's), and hold a named
    mutex so the installer can tell the app is running."""
    if sys.platform != "win32":
        return
    import ctypes

    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        _take_mutex(ctypes.windll.kernel32)
    except (OSError, AttributeError):
        pass


def _take_mutex(kernel32) -> None:
    global _mutex, _another_copy
    _mutex = kernel32.CreateMutexW(None, False, RUNNING_MUTEX)
    last_error = getattr(kernel32, "GetLastError", lambda: 0)()
    _another_copy = bool(_mutex) and last_error == 183  # ERROR_ALREADY_EXISTS


def _wait_for_another_copy(seconds: float) -> None:
    """Let go of our mutex, wait, and take it again: the other copy's goes when it does, and ours
    would keep the name alive. Not held while waiting, or two launches that wait would each take
    the other for the copy that's closing."""
    global _mutex
    kernel32 = None
    if sys.platform == "win32" and _mutex:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        kernel32.CloseHandle(_mutex)
        _mutex = None
    time.sleep(seconds)
    if kernel32 is not None:
        _take_mutex(kernel32)


_mutex = None
_another_copy = False  # the mutex existed: another copy is open, or still starting
STARTING_WAIT_S = 30.0  # how long a second launch waits for a starting copy's window


def _instance_key() -> str:
    return f"steno-dictation-{os.environ.get('USERNAME') or os.environ.get('USER') or 'user'}"


def _pass_to_running(args: list[str]) -> bool:
    """If the app is already open, hand it ``args`` (a job file to open) and return True."""
    from PySide6.QtNetwork import QLocalSocket

    sock = QLocalSocket()
    sock.connectToServer(_instance_key())
    if not sock.waitForConnected(500):
        return False
    sock.write(json.dumps(args).encode("utf-8"))
    import time

    from PySide6.QtCore import QCoreApplication

    # Windows pipes finish writing through the event loop: keep it turning until the bytes are
    # out (this process exits right after, which would drop them)
    deadline = time.monotonic() + 2.0
    while sock.bytesToWrite() > 0 and time.monotonic() < deadline:
        QCoreApplication.processEvents()
        sock.waitForBytesWritten(50)
    sock.disconnectFromServer()
    return True


def _listen_for_others(win: "MainWindow"):
    """Later launches hand their arguments to this window (one app at a time: two windows would
    share settings, autosave, and the recent-jobs list)."""
    from PySide6.QtNetwork import QLocalServer

    QLocalServer.removeServer(_instance_key())  # a stale name left by a crash
    server = QLocalServer(win)
    server.listen(_instance_key())

    def accept():
        sock = server.nextPendingConnection()
        if sock is None:
            return

        def read():
            data = bytes(sock.readAll())
            if not data:
                return
            try:
                args = json.loads(data.decode("utf-8") or "[]")
            except ValueError:
                args = []
            win.hand_over([str(a) for a in args] if isinstance(args, list) else [])

        sock.readyRead.connect(read)
        if sock.bytesAvailable():  # it may all have arrived already
            read()

    server.newConnection.connect(accept)
    return server


_qt_messages_seen: set[str] = set()


def _log_qt_message(kind, context, message: str) -> None:
    """Qt's own warnings go to stderr, which the installed app doesn't have. Each once: one
    repeats on every repaint otherwise, and would push everything else out of the log."""
    if kind == QtMsgType.QtDebugMsg or kind == QtMsgType.QtInfoMsg or message in _qt_messages_seen:
        return
    if len(_qt_messages_seen) < 200:
        _qt_messages_seen.add(message)
    logging.getLogger("steno.qt").warning("%s", message)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv if argv is None else argv
    from steno_dictation import applog

    for name in ("stdout", "stderr"):  # pythonw: none; libraries that print must not crash
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))  # noqa: SIM115
    qInstallMessageHandler(_log_qt_message)
    _windows_identity()
    app = QApplication.instance() or QApplication(argv)
    app.setApplicationName(APP_TITLE)
    app.setOrganizationName("steno-dictation")
    if ICON.is_file():
        from PySide6.QtGui import QIcon

        app.setWindowIcon(QIcon(str(ICON)))
    # absolute: the open copy runs in another folder
    args = [str(Path(a).resolve()) for a in argv[1:] if not a.startswith("-")]
    if _pass_to_running(args):
        return 0  # the open window takes it from here
    if _another_copy:  # a copy is still starting (no window to hand to yet): wait for it
        deadline = time.monotonic() + STARTING_WAIT_S
        while _another_copy and time.monotonic() < deadline:
            _wait_for_another_copy(0.5)  # it was closing, not starting, if it's gone now
            if _pass_to_running(args):
                return 0
    applog.setup("app")  # after that: a second launch must not hold or rotate the open app's log
    applog.note_start()
    try:
        saved = json.loads(load_settings().value("app/settings", "{}") or "{}")
    except (TypeError, ValueError):
        saved = {}
    THEME.apply(saved.get("theme", "system"))  # before any widget exists
    win = MainWindow()
    applog.on_crash(win.show_crash)
    win._instance_server = _listen_for_others(win)
    if args:
        win.open_job(Path(args[0]))
    else:
        last = load_settings().value("job/path", "")
        if last and Path(last).exists():
            win.open_job(Path(last))
    win.show()
    hang_watch = QTimer(win)
    hang_watch.timeout.connect(applog.watch_for_hangs)
    hang_watch.start(15_000)
    applog.watch_for_hangs()
    code = app.exec()
    applog.stop_watching_for_hangs()
    applog.note_closed()
    return code


if __name__ == "__main__":
    sys.exit(main())
