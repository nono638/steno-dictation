"""Step 8, Track progress (requested 2026-11-01: "if they do a bunch of 200-word-per-minute
dictations, they can see if they're progressing or not"): every saved grade
(``grading.history``) on an accuracy-over-time chart with the pass mark, filtered by speed,
kind, and tag, and a table of results the student manages: edit (tags, how they felt, a note,
a wrong speed or kind), tag several at once, discard (kept, left out of the chart and the
numbers), delete for good (asks first), and export to a spreadsheet.

The chart is one series (accuracy, the accent color, 2 px line with 8 px points) and a dashed
reference line for the pass mark, with a legend because there are two lines; hover a point for
its details; the table below is the same data as text."""

from dataclasses import replace
from pathlib import Path

from PySide6.QtCharts import (
    QChart,
    QChartView,
    QDateTimeAxis,
    QLineSeries,
    QScatterSeries,
    QValueAxis,
)
from PySide6.QtCore import QDateTime, QPointF, Qt, QUrl
from PySide6.QtGui import QAction, QColor, QCursor, QDesktopServices, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QFileDialog,
    QHeaderView,
    QMenu,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QToolTip,
    QWidget,
)

from steno_dictation.errors import UserError
from steno_dictation.grading import KINDS, PRESET_NAMES, PRESETS, history
from steno_dictation.grading.grade import percent
from steno_dictation.gui.background import run_in_background
from steno_dictation.gui.forms import rich_tip
from steno_dictation.gui.grading_widgets import EditResult, ManageTags, filling
from steno_dictation.gui.inputs import ComboBox
from steno_dictation.gui.learn import LearnMore
from steno_dictation.gui.pages.base import Page, register
from steno_dictation.gui.problems import show_problem
from steno_dictation.gui.theme import SPACE, THEME
from steno_dictation.gui.widgets import (
    Banner,
    Card,
    FlowLayout,
    FolderLink,
    button,
    hbox,
    label,
    tool_button,
)
from steno_dictation.layout import practice_dir

ALL = ""
UNTAGGED = "\x00untagged"
COLUMNS = ("When", "Accuracy", "Result", "Graded as", "Tags", "Feeling", "Recording", "Speed",
           "Type", "Errors", "Note")  # fmt: skip
RESULT, RECORDING, NOTE = 2, 6, 10
COLUMN_TIPS = (
    "When you saved the grade.",
    "The words dictated minus your errors, as a percentage of the words dictated.",
    "Pass: at or above the pass mark it was graded with (95% unless you changed it). Not yet: "
    "below it. Discarded: kept, but left out of the chart and the numbers.",
    "The grade you picked when you saved it. Score, above the chart, can show every result "
    "graded one way.",
    "Your own labels, e.g. Serious or Not serious. Change them with Tag or Edit.",
    "How you said you felt, from 1 (rough) to 10 (great), if you answered. Settings turns "
    "the question on.",
    "The recording you wrote from.",
    "The recording's speed, and whether it counts words the NCRA way or as written.",
    "Q&A, jury charge, literary, and so on.",
    "How many errors were counted.",
    "Your own note. Add one with Edit.",
)


def summary(rows: list[history.Attempt], mixed: bool = True) -> str:
    """ "8 attempts · best 97.2% · last 3 average 95.8% (first 3: 92.1%) · most common: dropped
    words". ``mixed``: say so if the results were graded different ways (they're shown as
    saved)."""
    if not rows:
        return ""
    acc = [a.accuracy for a in rows]
    bits = [f"{len(rows)} attempt{'s' * (len(rows) != 1)}", f"best {percent(max(acc))}%"]
    n = min(5, len(rows) // 2)
    if n:
        first, last = sum(acc[:n]) / n, sum(acc[-n:]) / n
        bits.append(f"last {n} average {last:.1f}% (first {n}: {first:.1f}%)")
    ways = {a.preset for a in rows}
    if mixed and len(ways) > 1:
        bits.append("graded different ways (" + ", ".join(
            name for w, name in PRESET_NAMES.items() if w in ways)
            + "): pick one under Score to compare like with like")  # fmt: skip
    kinds: dict[str, int] = {}
    for a in rows:
        for k, v in a.by_kind.items():
            kinds[k] = kinds.get(k, 0) + v
    if kinds:
        top = max(kinds, key=kinds.get)
        bits.append(f"most common: {KINDS.get(top, top).lower()}")
    return " · ".join(bits)


@register
class ProgressPage(Page):
    page_id = "progress"
    title = "Track progress"
    subtitle = "Your graded transcripts over time: are you getting more accurate?"
    icon = "ph.chart-line-up"
    step, order = 8, 47
    tips = """Every transcript you grade and **save** in step 7 shows up here.

**Speed**, **Type**, and **Tag** narrow the chart to one type of practice, e.g. *200 WPM* Q&A
tagged *Serious*, so you compare like with like. The dashed line is the pass mark.

**Score** picks the grade shown: *As saved*, or every result graded the same way
(*Certification exam*, *Balanced*, or *Most lenient*), so a strict grade and a lenient one never
look like a change in your writing.

**Tags** are yours: *Serious* (you really tried) and *Not serious* (a quick check) to start;
**Manage tags** adds, renames, and deletes them. Select results and press **Tag** to tag
several at once.

**Edit** (or double-click a row) changes a result's tags, how you felt, a note, or a wrong
speed or type. The score itself stays as graded.

**Discard** keeps a result but leaves it out of the chart and the numbers (tick *Show
discarded* to see it again and **Restore** it). **Delete** removes it for good, with its
transcript; it asks first.

**Export** saves the results as a spreadsheet (CSV) for Excel or a teacher. Everything stays
on this computer, in the *practice* folder (link above)."""

    def __init__(self, state, parent=None):
        super().__init__(state, parent)
        self._all: list[history.Attempt] = []
        self._rows: list[history.Attempt] = []  # the table's rows, oldest first
        self._chart_rows: list[history.Attempt] = []  # the same without discarded ones
        self.speed = ComboBox()
        self.kind = ComboBox()
        self.tag = ComboBox()
        for box in (self.speed, self.kind, self.tag):
            box.currentIndexChanged.connect(self._filter)
        for box, what in ((self.speed, "one speed"), (self.kind, "one type of dictation"),
                          (self.tag, "one of your tags")):  # fmt: skip
            box.setToolTip(rich_tip(f"Show only results for {what}, in the chart and in the "
                                    "table, so you compare like with like."))  # fmt: skip
        self.score_as = ComboBox()
        self.score_as.addItem("As saved", ALL)
        for key in PRESETS:
            self.score_as.addItem(PRESET_NAMES[key], key)
        self.score_as.setToolTip(rich_tip(
            "Which grade the chart, the averages, and the table show. As saved: the one you "
            "picked for each result. Or see every result graded the same way."))  # fmt: skip
        self.score_as.currentIndexChanged.connect(self._filter)
        self._scores: dict[Path, dict] = {}  # results saved before the three grades were kept
        self._working = False
        self.show_discarded = QCheckBox("Show discarded")
        self.show_discarded.setToolTip(rich_tip(
            "Also list the results you discarded (in gray). They stay out of the chart and "
            "the numbers; select one and press Restore to count it again."))  # fmt: skip
        self.show_discarded.toggled.connect(self._filter)
        self.empty = Banner("", "info")
        self.stats = label("", "caption")

        self.chart = QChart()
        self.chart.legend().setAlignment(Qt.AlignmentFlag.AlignBottom)
        self.chart_view = QChartView(self.chart)
        self.chart_view.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.chart_view.setMinimumHeight(300)
        refresh = tool_button("ph.arrow-clockwise", "Look for new results")
        refresh.clicked.connect(self.refresh)
        chart_card = Card("Accuracy over time", action=refresh)
        self.where = FolderLink("Saved in")
        chart_card.body.addWidget(self.where)
        pickers = []
        for name, box in (("Score:", self.score_as), ("Speed:", self.speed),
                          ("Type:", self.kind), ("Tag:", self.tag)):  # fmt: skip
            pair = QWidget()
            pair.setLayout(hbox(label(name, wrap=False), box))
            pickers.append(pair)
        chart_card.body.addWidget(_flow(*pickers))
        chart_card.body.addWidget(self.empty)
        self.stats.setToolTip(rich_tip(
            "For the results shown: how many, your best, and the average of your latest few "
            "next to your first few, so you can see which way you're heading. Most common is "
            "the kind of error you make most."))  # fmt: skip
        self.chart_view.setToolTip(rich_tip(
            "Each dot is one graded transcript. The dashed line is the pass mark. Point at a "
            "dot for its details."))  # fmt: skip
        chart_card.body.addWidget(self.stats)
        chart_card.body.addWidget(self.chart_view)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        for c, tip in enumerate(COLUMN_TIPS):
            self.table.horizontalHeaderItem(c).setToolTip(rich_tip(tip))
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        # long recording names would push the tags, feeling, and note out of view
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(RECORDING, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(RECORDING, 230)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.setMinimumHeight(200)
        self.table.cellDoubleClicked.connect(self._edit_row)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.edit_btn = button("Edit…", "ghost", "ph.pencil-simple",
                               "Tags, how you felt, a note, or a wrong speed or type.")  # fmt: skip
        self.edit_btn.clicked.connect(self.edit_selected)
        self.tag_btn = button("Tag", "ghost", "ph.tag", "Add or remove a tag on the selected "
                              "results.")  # fmt: skip
        self.tag_menu = QMenu(self)
        self.tag_menu.aboutToShow.connect(self._fill_tag_menu)
        self.tag_btn.setMenu(self.tag_menu)
        self.discard_btn = button(
            "Discard",
            "ghost",
            "ph.eye-slash",
            "Keep it, but leave it out of the chart and the numbers.",
        )
        self.discard_btn.clicked.connect(self.toggle_discard)
        self.delete_btn = button("Delete…", "ghost", "ph.trash",
                                 "Delete for good, with its transcript (asks first).")  # fmt: skip
        self.delete_btn.clicked.connect(self.delete_selected)
        self.open_btn = button("Open marked-up copy", "ghost", "ph.file-text",
                               "Open your transcript with every error marked, in your web "
                               "browser, to read or print.")  # fmt: skip
        self.open_btn.clicked.connect(self._open_selected)
        manage = button("Manage tags…", "ghost", "ph.tag-simple",
                        "Add, rename, reorder, or delete your tags.")  # fmt: skip
        learn = LearnMore(state, "grading#How the score is worked out", "How scores are worked out",
                          "Opens Help: what counts as an error and what the pass mark "
                          "means.")  # fmt: skip
        manage.clicked.connect(self._manage_tags)
        self.export_btn = button("Export…", "ghost", "ph.export", "Save these results as a "
                        "spreadsheet (CSV) to open in Excel or send to a teacher. Every way of "
                        "grading each one, tags, and notes; not your transcripts.")  # fmt: skip
        self.export_btn.clicked.connect(self._export)
        attempts = Card("Results")
        attempts.body.addWidget(_flow(self.show_discarded, learn, manage, self.export_btn))
        attempts.body.addWidget(self.table)
        attempts.body.addWidget(_flow(self.edit_btn, self.tag_btn, self.discard_btn,
                                      self.delete_btn, self.open_btn))  # fmt: skip
        self.content.addWidget(chart_card)
        self.content.addWidget(attempts)
        THEME.changed.connect(self._draw)
        self.refresh()

    # --- data ------------------------------------------------------------------------------
    def refresh(self, *_) -> None:
        self.where.set_path(practice_dir(), "Each graded transcript: what you wrote, the score, "
                            "and a printable marked-up copy.")  # fmt: skip
        self._all = history.attempts()
        speeds = sorted({a.recording.speed for a in self._all} - {""}, key=_speed_order)
        kinds = sorted({a.recording.kind for a in self._all} - {""})
        names = history.tag_names()
        tags = names + sorted({t for a in self._all for t in a.tags} - set(names))
        choices = (
            (self.speed, [("All speeds", ALL)] + [(s, s) for s in speeds]),
            (self.kind, [("All types", ALL)] + [(k, k) for k in kinds]),
            (self.tag, [("All tags", ALL)] + [(t, t) for t in tags] + [("No tag", UNTAGGED)]),
        )
        for box, items in choices:
            current = box.currentData()
            box.blockSignals(True)
            box.clear()
            for text, data in items:
                box.addItem(text, data)
            box.setCurrentIndex(max(0, box.findData(current)))
            box.blockSignals(False)
        self._filter()

    def _matches(self, a: history.Attempt) -> bool:
        speed, kind, tag = (b.currentData() or ALL for b in (self.speed, self.kind, self.tag))
        return ((not speed or a.recording.speed == speed)
                and (not kind or a.recording.kind == kind)
                and (not tag or (not a.tags if tag == UNTAGGED else tag in a.tags)))  # fmt: skip

    def _filter(self, *_) -> None:
        self._work_out_scores()
        found = [self._scored(a) for a in self._all if self._matches(a)]
        self._chart_rows = [a for a in found if not a.discarded]
        self._rows = found if self.show_discarded.isChecked() else self._chart_rows
        hidden = len(found) - len(self._chart_rows)
        if not self._all:
            note = "Nothing graded yet. Grade a transcript in step 7 and press Save to my progress."
        elif not found:
            note = "No results with this speed, type, and tag."
        elif not self._chart_rows:
            note = "Every result here is discarded. Tick Show discarded to see them."
        else:
            note = ""
        self.empty.set_text(note)
        stats = summary(self._chart_rows, mixed=not self.score_as.currentData())
        lost = sum(not self._scores_for(a) for a in self._chart_rows)
        if self.score_as.currentData() and lost:
            stats += f" · {lost} can't be graded again, shown as saved"
        if self._working:
            stats = "Working out this grade for older results…"
        if hidden:
            stats += f"{' · ' if stats else ''}{hidden} discarded, not counted"
        self.stats.setText(stats)
        self.chart_view.setVisible(bool(self._chart_rows))
        self._fill_table()
        self._draw()

    def _scored(self, a: history.Attempt) -> history.Attempt:
        """``a`` with the grade picked under Score (its saved one if that can't be known)."""
        key = self.score_as.currentData()
        scores = self._scores_for(a).get(key) if key else None
        # the kinds of errors were counted with the saved rules, so they don't go with it
        return replace(a, errors=scores["errors"], accuracy=scores["accuracy"],
                       passed=scores["passed"], by_kind={}) if scores else a  # fmt: skip

    def _scores_for(self, a: history.Attempt) -> dict:
        return a.scores or self._scores.get(a.folder, {})

    def _work_out_scores(self) -> None:
        """Results saved by a version with other rules: grade them with today's, off
        the GUI thread (a tenth of a second each)."""
        old = [a for a in self._all if not a.scores and a.folder not in self._scores]
        if not self.score_as.currentData() or not old or self._working:
            return
        self._working = True
        run_in_background(lambda: {a.folder: history.scores_of(a) for a in old},
                          self._scores_ready)  # fmt: skip

    def _scores_ready(self, scores, error) -> None:
        self._working = False
        # (after an error: shown as saved, and not tried again until the app starts again)
        self._scores.update(scores or {a.folder: {} for a in self._all if not a.scores})
        self._filter()

    def _fill_table(self) -> None:
        with filling(self.table):
            self._fill_rows()
        if self._rows:
            self.table.selectRow(0)
        self._selection_changed()

    def _fill_rows(self) -> None:
        rows = list(reversed(self._rows))  # newest first
        self.table.setRowCount(len(rows))
        muted = QColor(THEME.color("muted"))
        for r, a in enumerate(rows):
            result = "Discarded" if a.discarded else "Pass" if a.passed else "Not yet"
            cells = (f"{a.when:%b %d, %Y %I:%M %p}", f"{percent(a.accuracy)}%", result,
                     PRESET_NAMES.get(a.preset, a.preset),
                     ", ".join(a.tags), str(a.feeling or ""), a.recording.title,
                     a.recording.speed or "—", a.recording.kind or "—", str(a.errors),
                     a.note.replace("\n", " "))  # fmt: skip
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if a.discarded:
                    item.setForeground(muted)
                    font = QFont(item.font())
                    font.setItalic(True)
                    item.setFont(font)
                elif c == RESULT:
                    item.setForeground(QColor(THEME.color("success" if a.passed else "danger")))
                if c == NOTE and a.note:
                    item.setToolTip(a.note)
                elif c == RECORDING:
                    item.setToolTip(text)
                self.table.setItem(r, c, item)

    # --- chart -----------------------------------------------------------------------------
    def _draw(self) -> None:
        p = THEME.palette
        chart = self.chart
        chart.removeAllSeries()
        for axis in chart.axes():
            chart.removeAxis(axis)
        chart.setBackgroundBrush(QColor(p.surface))
        chart.setPlotAreaBackgroundVisible(False)
        chart.legend().setLabelColor(QColor(p.text2))
        rows = self._chart_rows
        if not rows:
            return
        accent = QColor(p.accent)
        line, points = QLineSeries(), QScatterSeries()
        line.setName("Accuracy")
        line.setPen(QPen(accent, 2))
        points.setMarkerSize(9)
        points.setColor(accent)
        points.setBorderColor(QColor(p.surface))  # a surface ring keeps overlapping points apart
        for a in rows:
            pt = QPointF(QDateTime(a.when).toMSecsSinceEpoch(), a.accuracy)
            line.append(pt)
            points.append(pt)
        pass_mark = rows[-1].pass_percent
        mark = QLineSeries()
        same = all(a.pass_percent == pass_mark for a in rows)
        mark.setName(f"Pass mark ({pass_mark:g}%)" if same else
                     f"Latest pass mark ({pass_mark:g}%)")  # fmt: skip
        pen = QPen(QColor(p.muted), 1.5)
        pen.setStyle(Qt.PenStyle.DashLine)
        mark.setPen(pen)
        t0 = QDateTime(rows[0].when).toMSecsSinceEpoch()
        t1 = QDateTime(rows[-1].when).toMSecsSinceEpoch()
        if t1 - t0 < 3_600_000:  # one point, or all within an hour: give the axis some width
            t0, t1 = t0 - 43_200_000, t1 + 43_200_000
        mark.append(t0, pass_mark)
        mark.append(t1, pass_mark)
        for s in (mark, line, points):
            chart.addSeries(s)
        chart.legend().markers(points)[0].setVisible(False)  # the line's entry covers it
        x = QDateTimeAxis()
        x.setFormat("MMM d")
        x.setRange(QDateTime.fromMSecsSinceEpoch(t0), QDateTime.fromMSecsSinceEpoch(t1))
        x.setTickCount(min(6, max(2, len(rows))))
        lo = min(min(a.accuracy for a in rows), pass_mark)
        y = QValueAxis()
        y.setRange(max(0, (int(lo) // 5) * 5 - 5), 100)
        y.setTickType(QValueAxis.TickType.TicksDynamic)  # a line every 5%: 80, 85, 90, ...
        y.setTickAnchor(0)
        y.setTickInterval(5)
        y.setLabelFormat("%d%%")
        for axis in (x, y):
            axis.setLabelsColor(QColor(p.text2))
            axis.setGridLineColor(QColor(p.border))
            axis.setLinePenColor(QColor(p.border))
        chart.addAxis(x, Qt.AlignmentFlag.AlignBottom)
        chart.addAxis(y, Qt.AlignmentFlag.AlignLeft)
        for s in (mark, line, points):
            s.attachAxis(x)
            s.attachAxis(y)
        points.hovered.connect(self._hover)

    def _hover(self, point: QPointF, state: bool) -> None:
        if not state:
            QToolTip.hideText()
            return
        a = min(self._chart_rows, key=lambda a: abs(QDateTime(a.when).toMSecsSinceEpoch()
                                                    - point.x()) + abs(a.accuracy - point.y())
                * 1e6)  # fmt: skip
        extra = "".join([f"\nTags: {', '.join(a.tags)}" if a.tags else "",
                         f"\nFeeling: {a.feeling}/10" if a.feeling else ""])  # fmt: skip
        QToolTip.showText(QCursor.pos(), f"{a.recording.title}\n{a.when:%b %d, %Y %I:%M %p}\n"
                          f"{percent(a.accuracy)}% · {a.errors} error{'s' * (a.errors != 1)} · "
                          f"{'passed' if a.passed else 'not passed yet'}{extra}")  # fmt: skip

    # --- rows ------------------------------------------------------------------------------
    def selected(self) -> list[history.Attempt]:
        newest_first = list(reversed(self._rows))
        rows = sorted({i.row() for i in self.table.selectedItems()})
        return [newest_first[r] for r in rows if r < len(newest_first)]

    def _selection_changed(self) -> None:
        picked = self.selected()
        for b in (self.tag_btn, self.discard_btn, self.delete_btn):
            b.setEnabled(bool(picked))
        self.edit_btn.setEnabled(len(picked) == 1)
        self.open_btn.setEnabled(len(picked) == 1 and picked[0].graded_view.exists())
        restore = bool(picked) and all(a.discarded for a in picked)
        self.discard_btn.setText("Restore" if restore else "Discard")

    def _edit_row(self, row: int, _col: int) -> None:
        self.table.selectRow(row)
        self.edit_selected()

    def edit_selected(self) -> None:
        picked = self.selected()
        if len(picked) != 1:
            return
        saved = next(a for a in self._all if a.folder == picked[0].folder)  # with its own score
        EditResult(saved, self).exec()
        self._refresh_keeping_selection()  # after Cancel too: Manage tags in it saves by itself

    def _fill_tag_menu(self) -> None:
        self.tag_menu.clear()
        picked = self.selected()
        names = history.tag_names()
        for name in names + sorted({t for a in picked for t in a.tags} - set(names)):
            act = QAction(name.replace("&", "&&"), self.tag_menu, checkable=True)
            act.setChecked(bool(picked) and all(name in a.tags for a in picked))
            act.triggered.connect(lambda on, n=name: self.set_tag(n, on))
            self.tag_menu.addAction(act)
        self.tag_menu.addSeparator()
        manage = QAction("Manage tags…", self.tag_menu)
        manage.triggered.connect(self._manage_tags)
        self.tag_menu.addAction(manage)

    def set_tag(self, name: str, on: bool) -> None:
        """Add (or take off) a tag on every selected result."""
        try:
            self.state.check_can_save()  # the jobs folder is being moved
            for a in self.selected():
                tags = [*a.tags, name] if on and name not in a.tags else \
                    [t for t in a.tags if t != name or on]  # fmt: skip
                if tuple(tags) != a.tags:
                    history.update(a.folder, tags=tags)
        except (OSError, UserError) as e:  # a result removed, locked, or damaged outside the app
            show_problem(self, "Couldn't change the tags", e)
        self._refresh_keeping_selection()

    def toggle_discard(self) -> None:
        picked = self.selected()
        restore = bool(picked) and all(a.discarded for a in picked)
        try:
            self.state.check_can_save()
            for a in picked:
                history.update(a.folder, discarded=not restore)
        except (OSError, UserError) as e:
            show_problem(self, "Couldn't change the result", e)
        self._refresh_keeping_selection()

    def delete_selected(self) -> None:
        picked = self.selected()
        if not picked:
            return
        try:
            self.state.check_can_save()
        except OSError as e:
            show_problem(self, "Couldn't delete the results", e)
            return
        first = picked[0]
        what = (f"the result from {first.when:%B %d, %Y %I:%M %p} ({percent(first.accuracy)}%)"
                if len(picked) == 1 else f"these {len(picked)} results")  # fmt: skip
        sb = QMessageBox.StandardButton
        answer = QMessageBox.question(  # No if Enter or Space is pressed: it can't be undone
            self, "Delete for good?",
            f"Are you sure you want to delete {what}? The transcript and the marked-up copy are "
            "deleted too, and this can't be undone. (To keep a result but leave it out of the "
            "chart, use Discard instead.)", sb.Yes | sb.No, sb.No)  # fmt: skip
        if answer != sb.Yes:
            return
        failed = None
        for a in picked:
            try:
                history.delete(a.folder)
            except (OSError, ValueError) as e:
                if a.folder.exists():  # (already gone is what was asked for)
                    failed = e
        self.refresh()
        # nothing picked, and the keyboard away from Delete: pressing it again mustn't go on to
        # a result nobody chose
        self.table.setFocus()
        self.table.clearSelection()
        if failed is not None:
            show_problem(self, "Couldn't delete every result", failed)

    def _refresh_keeping_selection(self) -> None:
        keep = {a.folder for a in self.selected()}
        self.refresh()
        newest_first = list(reversed(self._rows))
        self.table.blockSignals(True)  # each row picked would look at the whole pick again
        self.table.clearSelection()
        mode = self.table.selectionMode()
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        for r, a in enumerate(newest_first):
            if a.folder in keep:
                self.table.selectRow(r)
        self.table.setSelectionMode(mode)
        self.table.blockSignals(False)
        self._selection_changed()

    def _open_selected(self) -> None:
        picked = self.selected()
        if len(picked) == 1 and picked[0].graded_view.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(picked[0].graded_view)))

    def _manage_tags(self) -> None:
        if ManageTags(self).exec() == QDialog.DialogCode.Accepted:
            self.refresh()

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export results",
                                              str(Path.home() / "Steno results.csv"),
                                              "Spreadsheet (*.csv)")  # fmt: skip
        if path:
            self.export_to(Path(path))

    def export_to(self, path: Path) -> None:
        """The table's results (with the filters, discarded ones only if shown) as CSV, off the
        GUI thread: older results are graded every way first."""
        folders = {a.folder for a in self._rows}
        rows = [a for a in self._all if a.folder in folders]  # as saved, whatever's shown
        self.export_btn.setEnabled(False)
        self.export_btn.setText("Exporting…")
        run_in_background(lambda: history.export_csv(rows, path), self._exported)

    def _exported(self, _result, error) -> None:
        self.export_btn.setEnabled(True)
        self.export_btn.setText("Export…")
        if error is not None:  # e.g. the file is open in Excel
            show_problem(self, "Couldn't export the results", error)

    def save_settings(self) -> dict:
        return {"score_as": self.score_as.currentData()}

    def restore_settings(self, data: dict) -> None:
        self.score_as.setCurrentIndex(max(0, self.score_as.findData(data.get("score_as") or ALL)))

    def shown(self) -> None:
        self.refresh()

    def done(self) -> bool:
        return bool(self._all)


def _flow(*widgets) -> QWidget:
    """The widgets in a row, on a second line in a small window."""
    row = QWidget()
    lay = FlowLayout(row, spacing=2 * SPACE)
    for w in widgets:
        lay.addWidget(w)
    return row


def _speed_order(speed: str) -> tuple:
    head = speed.split(" ")[0]
    return (float(head) if head.replace(".", "").isdigit() else 0.0, speed)
