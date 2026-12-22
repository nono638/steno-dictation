"""Help: short guides, with a search box. Topics are Markdown files in ``gui/help/`` or
generated from the code (engines from the engine catalog), so they stay true. To add a topic,
add a file and a line to ``TOPICS``. The same Markdown files are the user guide in ``docs/``."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor, QTextDocument
from PySide6.QtWidgets import QLineEdit, QListWidget, QListWidgetItem, QSplitter, QTextBrowser

from steno_dictation.gui.pages.base import Page, register
from steno_dictation.gui.theme import SPACE
from steno_dictation.gui.widgets import Card

HELP_DIR = Path(__file__).resolve().parent.parent / "help"


def _engines() -> str:
    from steno_dictation.service.installer import ENGINE_SIZES_GB, MODEL_SIZES_GB
    from steno_dictation.service.recommend import ENGINE_SPECS

    engine_gb, data_gb = ENGINE_SIZES_GB["qwen3tts"], MODEL_SIZES_GB["qwen3tts"]
    rows = "\n".join(
        f"| {s.label} | {s.summary} | "
        f"{'about ' + format(s.vram_gb, 'g') + ' GB' if s.vram_gb else 'none needed'} | "
        f"{s.license}{' (personal use only)' if s.personal_only else ''} |"
        for s in ENGINE_SPECS
    )
    return f"""# Voice engines

A voice engine is the program that reads scripts aloud. You rarely need to think about it:
the app uses Qwen3-TTS, the engine it was built around, and **Set up** installs it. With any
engine, the app sets the speed itself, so a recording hits its WPM whichever one you use.

## Why there are two downloads

**Set up** lists **Voice engine** and **Voice data** separately:

- **Voice engine** is the program (about {engine_gb:g} GB).
- **Voice data** is what the program has learned about speech, the part that lets it speak
  (about {data_gb:g} GB). Install the engine first, then the data.

Each is downloaded once and kept on this computer.

## How voices are given to speakers

The app comes with a library of voices. None of them is a real person's: each was designed
from a written description.

In a recording, each speaker (attorney, witness, judge) gets a voice that matches who they
are. The writer chooses each person's name and whether they are a man or a woman, and the
app gives them a voice to match, so a witness called Marcus doesn't speak with a woman's
voice. The same speaker keeps the same voice for the whole recording.

## Choosing another engine

In **Pick voices & speed**, turn on **More options** on the **Voices** card to see the **Voice
engine** list.

- **★** marks the engine recommended for this computer.
- **Greyed out** means the engine isn't installed, or it is turned off for commercial use.
- The note under the list says what the chosen engine is like.

One recording can use a different engine from the rest: turn on **More options** on the
**Recordings** card and pick it in that row's **Voice engine** column.

| Engine | What it's like | Graphics memory | License |
|---|---|---|---|
{rows}

Set up installs Qwen3-TTS. The other engines are for people who have added them to the app,
and some versions of the app don't include them.

## Commercial use

Each engine has a license that says how its voices may be used. Qwen3-TTS, the one Set up
installs, may be used commercially.

If you sell your recordings or use them in paid teaching, tick **I sell these recordings or
use them in paid teaching** under **Settings → Commercial use**. The app then turns off the
engines marked *personal use only* in the table. Recordings you already made aren't changed.

## For the curious

- **Speed.** Qwen3-TTS has no speed control of its own. It copies the pace of a short sample
  of each voice, so the app plays it a faster or slower sample, then measures every line and
  adjusts it. See *How the app works*.
- **Graphics memory.** The voice engine runs on the NVIDIA graphics card. The voices need
  about 5 GB of its memory free. With more free memory the app records several lines at a
  time, so recordings are made sooner. They play at the same speed either way.
- **Accents.** The library's accented voices are subtle with Qwen3-TTS. OmniVoice has
  trained accents, but it is for personal use only.
"""


def _keys() -> str:
    """The cloud-writer guide, then the command-line details (for the CLI's ``steno keys``)."""
    from steno_dictation.credentials import keys_help

    guide = (HELP_DIR / "cloud.md").read_text(encoding="utf-8")
    return guide + "\n\n## From the command line\n\n```\n" + keys_help() + "\n```\n"


TOPICS = (  # id, title, Markdown file or generator
    ("start", "Getting started", "start.md"),
    ("teachers", "For teachers and students", "teachers.md"),
    ("grading", "Grading your transcript", "grading.md"),
    ("troubleshooting", "Troubleshooting", "troubleshooting.md"),
    ("ollama", "Using Ollama (local script writing)", "ollama.md"),
    ("keys", "Cloud script writers (Claude, ChatGPT)", _keys),
    ("runpod", "Rented cloud GPUs (RunPod)", "runpod.md"),
    ("engines", "Voice engines", _engines),
    ("running", "Runs and stopping", "running.md"),
    ("how", "How the app works", "how.md"),
    ("ai", "About AI-written scripts", "ai-content.md"),
    ("glossary", "Glossary", "glossary.md"),
)


def topic_text(tid: str) -> str:
    src = next(t[2] for t in TOPICS if t[0] == tid)
    return src() if callable(src) else (HELP_DIR / src).read_text(encoding="utf-8")


@register
class HelpPage(Page):
    page_id = "help"
    title = "Help"
    subtitle = "Guides for each part of the app."
    icon = "ph.question"
    order, scroll = 95, False

    def __init__(self, state, parent=None):
        super().__init__(state, parent)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search help…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._find_next)
        self.topics = QListWidget()
        self.topics.setMaximumWidth(280)
        for tid, title, _ in TOPICS:
            item = QListWidgetItem(title)
            item.setData(Qt.ItemDataRole.UserRole, tid)
            self.topics.addItem(item)
        self.topics.currentRowChanged.connect(self._show)
        self.view = QTextBrowser(openExternalLinks=True)
        self.view.document().setDocumentMargin(4 * SPACE)
        left, right = Card(), Card()
        left.body.addWidget(self.search)
        left.body.addWidget(self.topics)
        right.body.addWidget(self.view)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(left)
        split.addWidget(right)
        split.setStretchFactor(1, 3)
        split.setHandleWidth(3 * SPACE)
        self.content.addWidget(split, 1)
        self.topics.setCurrentRow(0)

    def show_topic(self, topic: str) -> None:
        """Open a topic: ``"glossary"``, or ``"glossary#Clarity"`` to open it at a heading."""
        topic, _, heading = topic.partition("#")
        ids = [t[0] for t in TOPICS]
        if topic not in ids:
            return
        if self.search.text():  # a link names its topic: a search mustn't hide it
            self.search.clear()
        self.topics.setCurrentRow(ids.index(topic))
        if heading.strip():
            self._go_to_heading(heading)

    def _go_to_heading(self, heading: str) -> bool:
        """Scroll so the heading is at the top of the view. An unknown heading changes
        nothing (the topic stays at its start)."""
        want = " ".join(heading.split()).casefold()
        block = self.view.document().begin()
        while block.isValid():
            if block.blockFormat().headingLevel() and (
                " ".join(block.text().split()).casefold() == want
            ):
                self.view.moveCursor(QTextCursor.MoveOperation.End)  # so it lands at the top
                self.view.setTextCursor(QTextCursor(block))
                self.view.ensureCursorVisible()
                return True
            block = block.next()
        return False

    def _show(self, row: int) -> None:
        item = self.topics.item(row) if row >= 0 else None
        if item is None:
            return
        text = topic_text(item.data(Qt.ItemDataRole.UserRole))
        if text.lstrip().startswith("<"):
            self.view.setHtml(text)
        else:
            self.view.setMarkdown(text)
        if self.search.text().strip():
            self._find_next()

    def _filter(self, query: str) -> None:
        """Show only topics that mention every word typed, and highlight the first match."""
        words = query.lower().split()
        first = None
        for i in range(self.topics.count()):
            item = self.topics.item(i)
            tid = item.data(Qt.ItemDataRole.UserRole)
            hay = (item.text() + " " + topic_text(tid)).lower()
            hit = all(w in hay for w in words)
            item.setHidden(not hit)
            if hit and first is None:
                first = i
        if first is not None and (self.topics.currentRow() < 0
                                  or self.topics.currentItem().isHidden()):  # fmt: skip
            self.topics.setCurrentRow(first)
        elif first is not None:
            self._find_next()

    def _find_next(self) -> None:
        words = self.search.text().split()
        if not words:
            return
        if not self.view.find(words[0]):
            self.view.moveCursor(self.view.textCursor().MoveOperation.Start)
            self.view.find(words[0], QTextDocument.FindFlag(0))

    def save_settings(self) -> dict:
        item = self.topics.currentItem()
        return {"topic": item.data(Qt.ItemDataRole.UserRole) if item else "start"}

    def restore_settings(self, data: dict) -> None:
        self.show_topic(data.get("topic", "start"))
