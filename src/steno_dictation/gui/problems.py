"""Problems, said plainly (2026-11-01): what happened and what to do first, then things to
check, with the technical details one click away (Technical details, Copy details), the run
log, Help's troubleshooting page, and Report a problem (a zip of the logs with API keys
masked, to send to whoever is helping)."""

import time
from pathlib import Path

from PySide6.QtCore import QStandardPaths, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QPlainTextEdit,
    QVBoxLayout,
)

from steno_dictation.applog import log_problem
from steno_dictation.errors import explain
from steno_dictation.gui.theme import SPACE
from steno_dictation.gui.widgets import button, label


class ProblemDialog(QDialog):
    def __init__(self, parent, title: str, message: str, details: str = "",
                 warnings: tuple[str, ...] = (), log_path: Path | None = None,
                 job_dir: Path | None = None):  # fmt: skip
        super().__init__(parent)
        self.setWindowTitle(title)
        log_problem(title, message, details, warnings)
        self.setMinimumWidth(520)
        self._details, self._job_dir = details, job_dir
        lay = QVBoxLayout(self)
        lay.setSpacing(3 * SPACE)
        if message:
            lay.addWidget(label(message, selectable=True))
        if warnings:
            lay.addWidget(label("Things to check" if not message else "Also worth knowing", "h3"))
            for w in warnings:
                lay.addWidget(label(f"• {w}", selectable=True))
        self.text = QPlainTextEdit(details)
        self.text.setReadOnly(True)
        self.text.setVisible(False)
        self.text.setMinimumHeight(220)
        row = QHBoxLayout()
        if details:
            show = button("Technical details", "ghost", "ph.code",
                          "Show or hide the technical description of what went wrong. You "
                          "don't need it; it helps whoever you ask for help.")  # fmt: skip
            show.setCheckable(True)
            show.toggled.connect(self.text.setVisible)
            copy = button(
                "Copy details",
                "ghost",
                "ph.copy",
                "Copy the technical details, to paste into an email to whoever is helping you.",
            )
            copy.clicked.connect(self._copy)
            row.addWidget(show)
            row.addWidget(copy)
        if log_path and Path(log_path).exists():
            open_log = button("Open the run log", "ghost", "ph.file-text",
                              "Every message the run wrote, as a text file.")  # fmt: skip
            open_log.clicked.connect(lambda: QDesktopServices.openUrl(
                QUrl.fromLocalFile(str(log_path))))  # fmt: skip
            row.addWidget(open_log)
        report = button("Report a problem…", "ghost", "ph.lifebuoy",
                        "Save one file (a zip) with the app's logs, to attach to an email "
                        "asking for help. It leaves out scripts, recordings, and transcripts, "
                        "and hides API keys and your topic and sources. Look through it before "
                        "you send it.")  # fmt: skip
        report.clicked.connect(self._report)
        row.addWidget(report)
        self._state = getattr(parent.window(), "state", None) if parent is not None else None
        if hasattr(self._state, "help_requested"):
            fixes = button("Common fixes", "ghost", "ph.question",
                           "Opens Help at Troubleshooting: the usual causes and what to do. "
                           "This window closes.")  # fmt: skip
            fixes.clicked.connect(self._help)
            row.addWidget(fixes)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(self.text)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        box.rejected.connect(self.reject)
        box.accepted.connect(self.accept)
        lay.addWidget(box)

    def _copy(self) -> None:
        from steno_dictation.credentials import redact

        QGuiApplication.clipboard().setText(redact(self._details))

    def _help(self) -> None:
        self._state.help_requested.emit("troubleshooting")
        self.reject()

    def _report(self) -> None:
        save_report(self, self._job_dir, self._details)


def desktop_dir() -> Path:
    """The Desktop, wherever it is: OneDrive's backup moves it out of the user folder."""
    place = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation)
    return Path(place) if place and Path(place).is_dir() else Path.home()


def save_report(parent, job_dir: Path | None = None, extra: str = "") -> Path | None:
    """Ask where to save a problem report, write it, and show it in Explorer."""
    from steno_dictation.service.report import make_report

    default = desktop_dir() / f"steno-problem-{time.strftime('%Y%m%d-%H%M')}.zip"
    path, _ = QFileDialog.getSaveFileName(parent, "Save a problem report", str(default),
                                          "Zip files (*.zip)")  # fmt: skip
    if not path:
        return None
    try:
        out = make_report(Path(path), job_dir, extra)
    except OSError as e:
        show_problem(parent, "Couldn't save the report", e)
        return None
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(out.parent)))
    return out


def show_problem(parent, title: str, exc: BaseException, job_dir: Path | None = None) -> None:
    """An exception, explained (``errors.explain``), in a ProblemDialog."""
    why = explain(exc)
    open_problem(ProblemDialog(parent, title, why.message, why.details, job_dir=job_dir))


def open_problem(dlg: QDialog) -> QDialog:
    """Show a dialog without blocking (window-modal); it deletes itself when closed."""
    from PySide6.QtCore import Qt

    dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dlg.open()
    return dlg
