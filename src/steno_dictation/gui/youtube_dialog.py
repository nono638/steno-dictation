"""Play recordings' YouTube window (2026-11-03): a recording's title, description, and tags
(``youtube.py``) with Copy buttons, a link to YouTube Studio's upload page, and the video's
folder. Nothing is uploaded from the app: no YouTube account is connected (see youtube.py)."""

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from steno_dictation import youtube
from steno_dictation.gui.widgets import Banner, button, hbox, label
from steno_dictation.layout import Take

HOW = ("Upload the video in YouTube Studio, then paste these into its boxes (edit them here "
       "first if you like). When YouTube asks about <b>altered or synthetic content</b>, answer "
       "<b>Yes</b>: the voices are AI-generated.")  # fmt: skip


class YouTubeDialog(QDialog):
    def __init__(self, take: Take, parent=None):
        super().__init__(parent)
        self.take = take
        text = youtube.video_text(take)
        self.setWindowTitle("Post on YouTube")
        self.resize(640, 560)
        self.title = QLineEdit(text.title)
        self.title.setMaxLength(youtube.MAX_TITLE)
        self.description = QPlainTextEdit(text.description)
        self.tags = QLineEdit(text.tags_text)
        for box in (self.title, self.tags):
            box.setCursorPosition(0)  # show the start, not the end, of long text
        self.copy_buttons: dict[str, QPushButton] = {}
        form = QFormLayout()
        for key, name, widget in (("title", "Title:", self.title),
                                  ("description", "Description:", self.description),
                                  ("tags", "Tags:", self.tags)):  # fmt: skip
            copy = button("Copy", "ghost", "ph.copy", tip=f"Copy the {key} to paste into YouTube.")
            copy.clicked.connect(lambda _=False, k=key: self.copy(k))
            self.copy_buttons[key] = copy
            form.addRow(name, hbox(widget, copy) if key != "description" else widget)
            if key == "description":
                form.addRow("", hbox(None, copy))
        video = take.video
        self.no_video = Banner("This recording has no video yet, and YouTube needs one: make "
                               "it again with a video (step 5, Generate audio/video), then come "
                               "back here.",
                               "warn")  # fmt: skip
        self.no_video.setVisible(not video.exists())
        self.studio = button("Open YouTube Studio", "primary", "ph.youtube-logo",
                             tip="Opens YouTube's upload page in your browser (sign in "
                                 "there).")  # fmt: skip
        self.studio.clicked.connect(self.open_studio)
        self.folder = button("Show the video", "ghost", "ph.folder-open",
                             tip=str(video.parent))  # fmt: skip
        self.folder.clicked.connect(self.show_video)
        self.folder.setEnabled(video.exists())
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(label(HOW))
        lay.addWidget(self.no_video)
        lay.addLayout(form)
        lay.addLayout(hbox(self.studio, self.folder, None))
        lay.addWidget(close)

    def text(self, key: str) -> str:
        if key == "description":
            return self.description.toPlainText()
        return (self.title if key == "title" else self.tags).text()

    def copy(self, key: str) -> None:
        QGuiApplication.clipboard().setText(self.text(key))
        b = self.copy_buttons[key]
        b.setText("Copied")
        timer = QTimer(b)  # goes with the button if the window closes first
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: b.setText("Copy"))
        timer.start(1500)

    def open_studio(self) -> None:
        QDesktopServices.openUrl(QUrl(youtube.STUDIO_UPLOAD_URL))

    def show_video(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.take.video.parent)))
