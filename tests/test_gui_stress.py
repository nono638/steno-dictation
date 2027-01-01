"""A user who clicks and types at random, fast, while the app is busy (2026-12-31).

The real window with stand-ins at its edges (runs, installs, downloads, file pickers, web pages).
A timer acts every few milliseconds, so it goes on inside dialogs, menus, and message boxes too,
always where a person could (the open menu, else the dialog in front, else a window that isn't
blocked). Runs start and end, scripts and recordings appear and disappear, and another copy of
the app hands over a job, all at random moments. Any unexpected exception, or Qt complaint about
a deleted object or another thread, fails the test; a native crash ends pytest with its stack.

A longer hunt, one seed per process (the last actions before a problem are printed)::

    STENO_STRESS_SEEDS="1 2 3" STENO_STRESS_S=40 pytest tests/test_gui_stress.py -s
"""

import faulthandler
import os
import random
import shutil
import sys
import time
import traceback
import wave

import pytest
from PySide6.QtCore import QEventLoop, QObject, QPoint, Qt, QTimer, qInstallMessageHandler
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QTabBar,
    QTextEdit,
    QWidget,
)

import steno_dictation.jobsfolder as jobsfolder
from gui_helpers import _draft, _fake_recording, _saved_attempts, isolated, make_window  # noqa: F401

SEEDS = [int(s) for s in os.environ.get("STENO_STRESS_SEEDS", "1 2 3").split()]
SECONDS = float(os.environ.get("STENO_STRESS_S", "8"))
SLOW_S = float(os.environ.get("STENO_STRESS_SLOW_S", "0"))  # print actions slower than this
REAL_BOXES = {n: getattr(QMessageBox, n) for n in ("question", "warning", "information", "about")}
DISCARD, REAL_NO = QMessageBox.StandardButton.Discard, QMessageBox.StandardButton.No
BAD_QT = ("deleted", "different thread", "another thread", "QThread: Destroyed", "recursive")
K = Qt.Key
KEYS = [K.Key_Return, K.Key_Enter, K.Key_Space, K.Key_Escape, K.Key_Delete, K.Key_Backspace,
        K.Key_Tab, K.Key_Backtab, K.Key_Up, K.Key_Down, K.Key_Left, K.Key_Right, K.Key_Home,
        K.Key_End, K.Key_PageDown, K.Key_F5, K.Key_F6, K.Key_F1]  # fmt: skip
TYPED = ["knife", "a", "0", "225", "-1", "99999999999", "é世\U0001f600", ", ", "Q. Hi?\nA. Yes.\n",
         "http://x", "\\/:*?", "x" * 400, "\t", ""]  # fmt: skip
CTRL = [K.Key_Z, K.Key_Y, K.Key_S, K.Key_N, K.Key_O, K.Key_A, K.Key_V, K.Key_C, K.Key_X]
BUTTONS = QAbstractButton | QComboBox | QTabBar
FIELDS = QLineEdit | QPlainTextEdit | QTextEdit | QAbstractSpinBox | QAbstractItemView


class Clicker(QObject):
    def __init__(self, win, seed: int):
        super().__init__()
        self.win, self.rng = win, random.Random(seed)
        self.did: list[str] = []
        self.problems: list[str] = []
        self.slow: list[str] = []
        self.count, self.on = 0, False

    def start(self) -> None:
        self.on = True
        QTimer.singleShot(0, self.tick)

    def tick(self) -> None:
        """Each action arranges the next one first, so if it opens a dialog and waits there, the
        next one happens in that dialog."""
        if self.on:
            QTimer.singleShot(self.rng.choice([0, 0, 0, 5, 30]), self.tick)
            self.act()

    def note(self, what: str) -> None:
        self.did.append(what)
        del self.did[:-40]

    def problem(self, text: str) -> None:
        self.problems.append(text + "\n  after: " + "\n         ".join(self.did[-12:]))

    # --- where a person could act now ---
    def front(self) -> QWidget | None:
        """The window that takes clicks now: an open menu, else the dialog in front."""
        app = QApplication.instance()
        top = app.activePopupWidget() or app.activeModalWidget()
        if top is not None:
            return top
        boxes = [w for w in app.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible()]
        modal = [w for w in boxes if w.isModal()]
        if modal:  # shown with open(): what's under it is blocked
            return modal[-1]
        return self.rng.choice(boxes) if boxes and self.rng.random() < 0.5 else self.win

    def act(self) -> None:
        """One thing a person does."""
        rng = self.rng
        self.count += 1
        top = self.front()
        if top is None or not top.isVisible():
            return
        n, t = self.count, time.monotonic()
        try:
            roll = rng.random()
            if rng.random() < 0.04:
                self.elsewhere()  # whatever is open: the outside world doesn't wait for it
            elif isinstance(top, QMenu):
                self.menu(top)
            elif roll < 0.55:
                self.click(top)
            elif roll < 0.8:
                self.keys(top)
            elif top is self.win:
                self.command()
        except Exception:  # noqa: BLE001 - from calling the app directly
            self.problem(traceback.format_exc())
        took = time.monotonic() - t
        if SLOW_S and took > SLOW_S and n == self.count and self.did:  # (no dialog inside it)
            self.slow.append(f"{took:.2f} s  {self.did[-1]}")

    def click(self, top: QWidget) -> None:
        rng = self.rng
        kinds = BUTTONS if rng.random() < 0.75 else FIELDS
        found = [w for w in top.findChildren(QWidget) if isinstance(w, kinds)
                 and w.isVisible() and w.isEnabled() and w.window() is top]  # fmt: skip
        if not found:
            top.close()
            return
        w = rng.choice(found)
        spot = w.viewport() if hasattr(w, "viewport") else w
        text = w.text() if isinstance(w, QAbstractButton) else w.objectName()
        times = rng.choice([1, 1, 1, 2, 5])
        self.note(f"click x{times} {type(w).__name__} {text!r} in {type(top).__name__}")
        for i in range(times):
            if not _usable(spot) or self.blocked(top):
                return
            at = QPoint(rng.randrange(max(1, spot.width())), rng.randrange(max(1, spot.height())))
            if isinstance(w, QAbstractButton):
                at = spot.rect().center()
            (QTest.mouseDClick if i == 1 else QTest.mouseClick)(
                spot, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at)  # fmt: skip

    def keys(self, top: QWidget) -> None:
        rng = self.rng
        w = QApplication.focusWidget()
        if w is None or w.window() is not top:
            w = top
        if rng.random() < 0.3 and isinstance(w, FIELDS):
            text = rng.choice(TYPED)
            self.note(f"paste {text[:12]!r} in {type(w).__name__}")
            QApplication.clipboard().setText(text)
            QTest.keyClick(w, K.Key_V, Qt.KeyboardModifier.ControlModifier)
            return
        ctrl = rng.random() < 0.3
        key = rng.choice(CTRL if ctrl else KEYS)
        times = rng.choice([1, 1, 3, 10])
        self.note(f"key x{times} {'Ctrl+' if ctrl else ''}{key.name} in {type(w).__name__}")
        mod = Qt.KeyboardModifier.ControlModifier if ctrl else Qt.KeyboardModifier.NoModifier
        for _ in range(times):  # held down
            if not _usable(w) or self.blocked(top):
                return
            QTest.keyClick(w, key, mod)

    def blocked(self, top: QWidget) -> bool:
        """The last click put something in front of ``top``."""
        app = QApplication.instance()
        ahead = app.activePopupWidget() or app.activeModalWidget()
        return ahead is not None and ahead is not top

    def menu(self, menu: QMenu) -> None:
        acts = [a for a in menu.actions() if a.isEnabled() and not a.isSeparator()]
        a = self.rng.choice([*acts, None])
        self.note(f"menu {a.text() if a else 'Esc'!r}")
        if a is None or a.menu():
            menu.close()
        else:
            QTest.mouseClick(menu, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                             menu.actionGeometry(a).center())  # fmt: skip

    def command(self) -> None:
        """Something from the menu bar, or a page."""
        rng = self.rng
        if rng.random() < 0.4:
            page = rng.choice(list(self.win.pages))
            self.note(f"go to {page}")
            self.win.navigate(page)
            return
        acts = [a for m in self.win.menuBar().actions() if m.menu()
                for a in m.menu().actions() if a.isEnabled() and not a.isSeparator()]  # fmt: skip
        sub = [b for a in acts if a.menu() for b in a.menu().actions() if b.isEnabled()]
        a = rng.choice([a for a in acts if not a.menu()] + sub)
        self.note(f"command {a.text()!r}")
        a.trigger()

    def elsewhere(self) -> None:
        """What happens around the app: files come and go, another copy hands over a job."""
        rng, st = self.rng, self.win.state
        what = rng.choice(["script", "recording", "delete", "hand over", "probe",
                           "autosave"] * 4 + ["theme"])  # fmt: skip
        self.note(f"meanwhile: {what}")
        out = st.output_dir()
        if what == "script":
            _draft(self.win, f"qa-{rng.randrange(1, 4)}",
                   "Q. Hello?\nA. Hi, knife-wielding man.\n" * rng.randrange(1, 200))  # fmt: skip
        elif what == "recording":
            _fake_recording_again(self.tmp, str(st.get("name")), f"r{rng.randrange(5)}")
            st.scripts_changed.emit()
        elif what == "delete" and self.tmp in out.parents and out.exists():
            shutil.rmtree(out, ignore_errors=True)
        elif what == "autosave":
            self.win._autosave_waits_until = 0.0
            self.win._autosave()
        elif what == "hand over":
            job = self.tmp / "handed.yaml"
            job.write_text("name: handed\nidea: a fire\ndrafts:\n- {name: qa, category: qa}\n",
                           encoding="utf-8")  # fmt: skip
            self.win.hand_over([str(job)])
        elif what == "probe":
            st.system.refresh()
        elif what == "theme":
            from steno_dictation.gui.theme import THEME

            THEME.apply(rng.choice(["light", "dark"]))


def _usable(w) -> bool:
    try:
        return w.isVisible() and w.isEnabled()
    except RuntimeError:  # deleted by the click before
        return False


def _fake_recording_again(tmp, job, name):
    if not (tmp / "outputs" / "jobs" / job / "recordings" / name / "details").exists():
        folder = _fake_recording(tmp, job, name)
        with wave.open(str(folder / f"{name}.wav"), "wb") as f:  # two seconds of silence
            f.setparams((1, 2, 24000, 0, "NONE", ""))
            f.writeframes(bytes(2 * 2 * 24000))


@pytest.fixture
def edges(monkeypatch, tmp_path):
    """Nothing real is reached: no web pages, programs, downloads, or folders outside."""
    import socket
    import subprocess

    from PySide6.QtGui import QDesktopServices

    import steno_dictation._paths as paths
    import steno_dictation.gui.pages.setup as setup_mod
    import steno_dictation.service.firstrun as firstrun
    from steno_dictation.service import compute, installer

    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: True)
    for name, fn in REAL_BOXES.items():  # isolated answers them at once; here they really open
        monkeypatch.setattr(QMessageBox, name, fn)
    monkeypatch.setattr(QMessageBox, "aboutQt", lambda *a, **k: None)

    def picker(answers):
        def pick(parent=None, *a, **k):
            d = QDialog(parent)  # the system's own picker: it blocks the app, events go on
            d.setModal(True)
            QTimer.singleShot(30, d.accept)
            d.exec()
            return random.choice(answers)

        return pick

    text = tmp_path / "picked.txt"
    text.write_text("Q. Hello?\nA. Hi.\n", encoding="utf-8")
    saved = tmp_path / "saved"
    saved.mkdir()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", picker([("", ""), (str(text), "")]))
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        picker([("", ""), (str(saved / "out.yaml"), "")]))  # fmt: skip
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", picker([""]))

    def pretend(*a, **k):
        code = "import time\nfor i in range(3): print('step', i, flush=True); time.sleep(.1)"
        return installer.Command(sys.executable, ["-c", code], dict(os.environ), tmp_path,
                                 "Pretend install")  # fmt: skip

    for name in ("engine_sync", "model_download", "local_gpu_sync"):
        monkeypatch.setattr(installer, name, pretend)
    monkeypatch.setattr(installer, "started", lambda cmd: None)
    monkeypatch.setattr(installer, "finished", lambda cmd, ok: None)
    monkeypatch.setattr(installer, "uv_available", lambda: True)
    monkeypatch.setattr(installer, "pull_model", _pretend_pull)
    monkeypatch.setattr(firstrun, "ensure_ollama", lambda *a, **k: False)
    monkeypatch.setattr(compute, "save_compute", lambda *a, **k: None)
    monkeypatch.setattr(setup_mod, "LOG_DIR", tmp_path / "logs")
    # "Move my jobs" would move this test's jobs into the project's own outputs/ and stay there
    monkeypatch.setattr(jobsfolder, "move_jobs", _pretend_move)
    monkeypatch.setattr(jobsfolder, "save_choice", lambda folder: None)
    monkeypatch.setattr(paths, "OUTPUT_DIR", tmp_path / "outputs")

    real_popen = subprocess.Popen

    class Popen(real_popen):  # (a class: libraries subclass it)
        def __init__(self, args, *a, **k):
            if "fake_runner" not in str(args):
                raise OSError(f"the stress test tried to start {args}")
            super().__init__(args, *a, **k)

    monkeypatch.setattr(subprocess, "Popen", Popen)

    def refuse(*a, **k):
        raise ConnectionRefusedError("no network in the stress test")

    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


def _pretend_move(source, dest, *a, **k):
    raise jobsfolder.MoveCancelled("no jobs are moved in the stress test")


def _pretend_pull(name, progress, cancelled=lambda: False, **k):
    for i in range(20):
        if cancelled():
            return
        progress("downloading", i / 20)
        time.sleep(0.02)


@pytest.mark.parametrize("seed", SEEDS)
def test_random_clicks_and_keys(seed, qtbot, tmp_path, monkeypatch, edges):
    if SLOW_S:  # hunting: say where a process that never ends is stuck
        faulthandler.dump_traceback_later(SECONDS + 35, file=open(tmp_path / "stuck.txt", "w"))
    modes = random.Random(seed)
    win = make_window(
        qtbot, tmp_path, mode=modes.choice(["done", "fail", "crash", "noisy", "hang"])
    )
    # File > Quit ends the runs; the test then shows the window again, so it goes on listening
    monkeypatch.setattr(win.state, "shutdown", lambda *a: win.state.service.shutdown(10))
    _draft(win)
    for i in range(4):
        _fake_recording_again(tmp_path, "graded-job", f"r{i}")
    _saved_attempts(5)
    clicker = Clicker(win, seed)
    clicker.tmp = tmp_path

    def crashed(kind, exc, tb):
        clicker.problem("".join(traceback.format_exception(kind, exc, tb)))

    def qt_said(kind, context, message):
        if any(b in message for b in BAD_QT):
            clicker.problem(f"Qt: {message}")

    def unattended():
        """Nobody's there to answer from here on: not "Save the changes?" as the window closes,
        nor a message that something in the background opens late (the test hung on one)."""
        clicker.on = False
        monkeypatch.setattr(QMessageBox, "question",
                            lambda p, t, x, buttons=REAL_NO, *a, **k: DISCARD
                            if buttons & DISCARD else QMessageBox.StandardButton.Yes)  # fmt: skip
        for name in ("warning", "information", "about"):
            monkeypatch.setattr(QMessageBox, name, lambda *a, **k: QMessageBox.StandardButton.Ok)

    monkeypatch.setattr(sys, "excepthook", crashed)
    old = qInstallMessageHandler(qt_said)
    try:
        win.show()
        QTest.qWait(200)
        clicker.start()
        end = time.monotonic() + SECONDS
        while time.monotonic() < end and not clicker.problems:
            QTest.qWait(50)
            if not win.isVisible():  # File > Quit, answered Yes
                win.show()
        unattended()
        _close_everything(win)
        QTest.qWait(200)
    finally:
        unattended()
        qInstallMessageHandler(old)
        win.state.service.shutdown(10)
    if clicker.slow:
        print("\n".join(["", f"seed {seed}, slow:", *clicker.slow]))
    print(f"\nseed {seed}: {clicker.count} actions")
    assert not clicker.problems, "\n\n".join(clicker.problems[:3])
    assert clicker.count > 50


def _close_everything(win) -> None:
    for _ in range(50):
        app = QApplication.instance()
        top = app.activePopupWidget() or app.activeModalWidget()
        if top is None:
            return
        top.close()
        app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 20)
