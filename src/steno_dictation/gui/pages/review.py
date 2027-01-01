"""Step 3, Review script: read the scripts that were written, edit and save them, compare two side
by side, or bring back a script from an earlier session (split from the Scripts page 2026-11-01,
so writing and reading are separate steps)."""

import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QSplitter, QWidget

from steno_dictation import layout
from steno_dictation.gui.forms import rich_tip
from steno_dictation.gui.learn import LearnMore
from steno_dictation.gui.pages.base import Page, register
from steno_dictation.gui.pages.scripts import planned_scripts, take_for_script, written
from steno_dictation.gui.script_viewer import ScriptViewer, script_meta
from steno_dictation.gui.theme import SPACE
from steno_dictation.gui.widgets import Banner, Card, FolderLink, button, hbox


@register
class ReviewPage(Page):
    page_id = "review"
    title = "Review script"
    subtitle = "Read each script before you record it. Fix anything, then press Save."
    icon = "ph.book-open"
    step, order, editing, scroll = 3, 25, True, False
    tips = """**Read before you record.** Scripts are written by an AI and nobody has checked
the facts: names, dates, and procedure can be wrong. Edit anything here and press **Save**;
recordings use the saved text.

**Your words** from step 1: the ones a script must include are highlighted in green, with
the line each is on. Words to avoid show in red. A script that's missing one, or has one it
shouldn't, isn't recorded until it's fixed.

**Compare** opens a script in its own panel next to this one, to read two side by side.

**Earlier scripts**: the list shows scripts written since you opened the app. Older ones are
kept on this computer: **Open an earlier script** brings one back to read, edit, or record."""

    def __init__(self, state, parent=None):
        super().__init__(state, parent)
        self.src = "page:review"
        self.empty = Banner(
            "No scripts yet. Write them in step 2 (Write script), then read them here.", "info"
        )
        go = button("Go to Write script", "ghost", "ph.arrow-left")
        go.clicked.connect(lambda: self.state.navigate.emit("scripts"))
        self.empty_box = QWidget()
        self.empty_box.setLayout(hbox(self.empty, go))
        self.list = QListWidget()
        self.list.setMinimumWidth(240)
        self.list.setWordWrap(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setSpacing(2)
        self.list.currentItemChanged.connect(self._picked)
        self.compare_btn = button(
            "Compare",
            "ghost",
            "ph.squares-four",
            rich_tip(
                "Open this script in its own panel. Then pick another one here to read the "
                "two side by side."
            ),
        )
        self.compare_btn.clicked.connect(self._compare)
        self.earlier_btn = button(
            "Open an earlier script…",
            "ghost",
            "ph.folder-open",
            rich_tip(
                "Scripts written before you opened the app aren't listed here, but "
                "they're kept on this computer. Pick one to read, edit, or record it again."
            ),
        )
        self.earlier_btn.clicked.connect(self._open_earlier)
        self.record_btn = button(
            "Record this script",
            "ghost",
            "ph.microphone",
            rich_tip(
                "Add a recording of this earlier script (225 WPM; change the speed in "
                "Pick voices & speed)."
            ),
        )
        self.record_btn.clicked.connect(self._record)
        self.record_btn.hide()
        self.next_btn = button("Next: voices and speed", "primary", "ph.arrow-right")
        self.next_btn.clicked.connect(lambda: self.state.navigate.emit("audio"))
        self.header_row.addWidget(
            LearnMore(
                state,
                "ai",
                "About AI-written scripts",
                "What to check before you record, and what the writer can get wrong. Opens Help.",
            )
        )
        left = Card("Scripts", "Written since you opened the app.")
        left.body.setSpacing(2 * SPACE)
        left.body.addWidget(self.list, 1)
        left.body.addLayout(hbox(self.compare_btn, self.record_btn, None))
        left.body.addWidget(self.earlier_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.where = FolderLink("Saved in", stacked=True)
        left.body.addWidget(self.where)
        left.body.addWidget(self.next_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.viewer = ScriptViewer(state)
        right = Card()
        right.body.addWidget(self.viewer, 1)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(left)
        split.addWidget(right)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([300, 700])
        split.setHandleWidth(3 * SPACE)
        self.content.addWidget(self.empty_box)
        self.content.addWidget(split, 1)
        self._planned = None
        state.job_changed.connect(self._on_job_changed)
        state.scripts_changed.connect(self.rescan)
        state.path_changed.connect(self.rescan)
        self.rescan()

    def _on_job_changed(self, source: str) -> None:
        if planned_scripts(self.state) != self._planned:
            self.rescan()  # only when the list itself changes (not on every keystroke)

    def rescan(self, *_) -> None:
        planned = planned_scripts(self.state)
        self.where.set_path(
            layout.scripts_dir(self.state.output_dir()),
            "One folder per script: the script, what it was written from (made-from.yaml), "
            "and everything the writer was sent and wrote back (writer-log.json).",
        )
        keep = self.viewer.path
        self.list.blockSignals(True)
        self.list.clear()
        select = first = None
        paths = {p.resolve() for _, p in planned}
        opened = [
            (p.parent.name, p)
            for p in self.state.opened_scripts
            if p.resolve() not in paths and p.exists()
        ]
        for name, path in planned + opened:
            exists = written(self.state, path)
            m = script_meta(path) if exists else {}
            lines = [name if not m.get("caption") else f"{name} · {m['caption']}"]
            if (name, path) in opened:
                day = time.strftime("%b %d", time.localtime(path.stat().st_mtime))
                lines.append(f"earlier script, {day}")
            elif exists:
                words = m.get("words")
                lines.append(
                    f"{words:,.0f} words" if isinstance(words, (int, float)) else "written"
                )
            else:
                lines.append("not written yet")
            item = QListWidgetItem("\n".join(lines))
            item.setData(Qt.ItemDataRole.UserRole, str(path))
            item.setData(Qt.ItemDataRole.UserRole + 1, (name, path) in opened)
            item.setToolTip(str(path))
            if not exists:
                item.setForeground(self.palette().placeholderText())
            self.list.addItem(item)
            if exists:
                first = first or path
                select = path if path == keep else select
        self.list.blockSignals(False)
        self._planned = planned
        self.empty_box.setVisible(first is None)
        self.next_btn.setEnabled(first is not None)
        # last: it may ask about unsaved edits, and this list may be made again meanwhile
        # (None: nothing's written yet, so don't keep showing an old script)
        self._open(select or first, quiet=True)

    def _picked(self, item, _previous) -> None:
        if item is not None:
            self._open(Path(item.data(Qt.ItemDataRole.UserRole)))

    def _open(self, path: Path | None, quiet: bool = False) -> None:
        """Show a script of the list, or go back to the one shown (its edits are kept, or this
        one can't be read)."""
        shown = path is not None and written(self.state, path)
        opened = self.viewer.set_path(path if shown else None, quiet)
        if not opened:
            path = self.viewer.path
            # the list highlights the row that was clicked only after this
            QTimer.singleShot(0, self, self._highlight_current)
        if not self._select(path) and opened and path is not None:
            self.rescan()  # another job was opened while a question was up

    def _select(self, path: Path | None) -> bool:
        """Mark the script at ``path`` in the list. It's looked up by path: the rows may have
        been made again since anyone last held one."""
        role = Qt.ItemDataRole.UserRole
        paths = [Path(self.list.item(i).data(role)) for i in range(self.list.count())]
        self.list.blockSignals(True)
        try:
            self.list.setCurrentRow(paths.index(path) if path in paths else -1)
        finally:
            self.list.blockSignals(False)
        item = self.list.currentItem()
        self.compare_btn.setEnabled(self.viewer.path is not None)
        self.record_btn.setVisible(item is not None and bool(item.data(role + 1)))
        return item is not None

    def _highlight_current(self) -> None:
        self.list.setCurrentRow(self.list.currentRow())

    def _open_earlier(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        from steno_dictation.gui.state import OUTPUT_DIR

        out = self.state.output_dir()
        start = out if out.exists() else OUTPUT_DIR / "jobs"
        path, _ = QFileDialog.getOpenFileName(
            self, "Open an earlier script", str(start), "Scripts (script.txt *.txt);;All files (*)"
        )
        if path:
            self.open_earlier(Path(path))

    def open_earlier(self, path: Path) -> None:
        self.state.open_script(path)  # rescans this page
        for i in range(self.list.count()):
            if Path(self.list.item(i).data(Qt.ItemDataRole.UserRole)) == Path(path):
                self.list.setCurrentRow(i)
                break

    def _record(self) -> None:
        path = self.viewer.path
        if path is None:
            return
        takes = [dict(v) for v in self.state.get("variants") or []]
        self.state.set(("variants",), [*takes, take_for_script(path)], self.src)
        self.state.navigate.emit("audio")

    def _compare(self) -> None:
        if self.viewer.path:
            win = self.window()
            if hasattr(win, "open_compare"):
                win.open_compare(self.viewer.path)

    def editors(self):
        return [self.record_btn]

    def done(self) -> bool:
        planned = self._planned or []
        return bool(planned) and all(written(self.state, p) for _, p in planned)
