"""Step 6, Play recordings: the finished recordings with their pace check, and a player. Shows this
job's recordings, or every job's (2026-11-01), with a search box. The page id stays
"results"."""

from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from steno_dictation.applog import log_problem
from steno_dictation.errors import UserError
from steno_dictation.grading.files import read_transcript
from steno_dictation.gui.forms import rich_tip
from steno_dictation.gui.grading_widgets import filling
from steno_dictation.gui.inputs import ComboBox, Timeline
from steno_dictation.gui.learn import LearnMore
from steno_dictation.gui.pages.base import Page, register
from steno_dictation.gui.problems import show_problem
from steno_dictation.gui.sounds import MEDIA_MISSING, NO_SPEAKERS, media_missing, no_speakers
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
from steno_dictation.layout import SUMMARY, Take, media_dir
from steno_dictation.service.results import TakeResult, list_all_takes, list_takes

SEARCH_MS = 200  # after the last letter typed in the search box: each look reads every job
COLUMNS = ("Recording", "Length", "Speed (WPM)", "Pace check", "Clarity", "Script", "Job")
PLAY_TIP = ("Play or pause the recording. Drag the slider, or click on it, to move "
            "through it.")  # fmt: skip
PLAY_BUSY = ("This job's recordings are being made now, and playing one could stop the run from "
             "replacing it. Play it when the run is done.")  # fmt: skip
OPEN_ELSEWHERE = " The recording itself is fine: another program can open it."
CANT_OPEN = ("The app couldn't open this recording's sound file. It may have been moved or "
             "deleted, or another program may be using it. Files shows its folder.")  # fmt: skip
CANT_PLAY = "The app couldn't play this recording." + OPEN_ELSEWHERE
COLUMN_TIPS = (
    "The recording's name: its speed, type, number of voices, and topic. Its video, MP3, and "
    "answer key have the same name.",
    "How long the dictation runs, from the first word to the last (introductions not included).",
    "The speed, timed the way a dictation test is: words ÷ the time from the first word to the "
    "last, pauses included. NCRA counts every 1.4 syllables as a word; actual words counts "
    "the words as written. The voices talk a little faster than this between the pauses; pick "
    "a recording to see both speeds.",
    "Does the recording hold the speed you asked for all the way through? The app measures "
    "every 30 seconds of it. On pace: every 30 seconds is within 12% of the target speed. The "
    "number is how far the worst 30 seconds is off. Off pace: some stretch is further off "
    "than that; make the recording again if it matters to you.",
    "Are the voices clear, and did they say every word? The app listens to its own recording "
    "with speech recognition and compares what it hears with the script. Speech recognition "
    "mishears some names and unusual words, so a little under 100% is normal. ⚠ check a spot: "
    "it didn't hear 3 or more words in a row there, so a voice may have skipped them; point "
    "at the cell to see where to listen.",
    "The case or title of the script.",
    "The job it was made in (shown with All jobs).",
)


def pace_cell(t: TakeResult) -> str:
    """The Pace check column: "On pace, within 3.2%" / "Off pace, up to 14.1% off"."""
    if t.passed is None:
        return "—"
    if t.max_dev_pct is None:
        return "On pace" if t.passed else "Off pace"
    return (f"On pace, within {t.max_dev_pct:.1f}%" if t.passed
            else f"Off pace, up to {t.max_dev_pct:.1f}% off")  # fmt: skip


def gap_tip(notes) -> str:
    """Where the speech check didn't hear words in a row (``TakeResult.gap_notes``)."""

    def where(g: dict) -> str:
        what = f" ({g['designation']})" if g.get("designation") else ""
        s = int(round(g.get("audio_s") or 0))
        return f"near line {g.get('line')}{what}, about {s // 60}:{s % 60:02d} into the recording"

    notes = list(notes)
    if len(notes) == 1:
        said = f"didn't hear {notes[0].get('words')} words in a row {where(notes[0])}"
    else:
        said = (
            f"didn't hear several words in a row in {len(notes)} places: "
            + "; ".join(f"{g.get('words')} {where(g)}" for g in notes[:8])
            + ("; ..." if len(notes) > 8 else "")
        )
    return (f"The speech check {said}. Listen there; if words are missing, make the recording "
            "again (the answer key has them). Its report lists the words.")  # fmt: skip


def pace_text(t: TakeResult) -> str:
    """What the WPM numbers mean for one recording, in a sentence or two."""
    if t.wpm is None or not t.duration_s:
        return ""
    ncra = t.method == "syllabic"
    unit = "syllabic words (1.4 syllables each, the NCRA count)" if ncra else \
        "actual words (as written, the speed most people picture)"  # fmt: skip
    words = f"{t.words:,.0f} {unit} in {t.duration_text}" if t.words else t.duration_text
    out = (f"<b>{t.wpm:.0f} WPM overall</b>: {words}, counting the pauses between lines, which "
           "is how a dictation test is timed.")  # fmt: skip
    if t.speech_wpm:
        out += (f" Between those pauses the voices talk at about <b>{t.speech_wpm:.0f} WPM</b>, "
                "the speed your ear notices.")  # fmt: skip
    other = t.actual_words if ncra else t.syllabic_words
    if other:
        kind = "actual words" if ncra else "NCRA syllabic words"
        out += f" In {kind} ({other:,.0f}) it's {other / t.duration_s * 60:.0f} WPM."
    return out


def wpm_cell(t: TakeResult) -> str:
    """The WPM column: the number and how it counts words, so an NCRA take and an
    actual-words take of the same script can be told apart."""
    if t.wpm is None:
        return "?"
    text = f"{t.wpm:g} " + ("NCRA" if t.method == "syllabic" else "actual words")
    if t.target_wpm and abs(t.wpm - t.target_wpm) > 0.05:
        text += f" (target {t.target_wpm:g})"
    return text


def _fmt_time(ms: int) -> str:
    s = max(0, ms) // 1000
    return f"{s // 60}:{s % 60:02d}"


class Player:
    """Audio playback (QtMultimedia), created on first use."""

    def __init__(self, page):
        from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer

        self.player = QMediaPlayer(page)
        self.output = QAudioOutput(page)
        self.player.setAudioOutput(self.output)
        self.player.positionChanged.connect(page._position)
        self.player.durationChanged.connect(page._duration)
        self.player.playbackStateChanged.connect(page._playback)
        self.player.errorOccurred.connect(page._play_failed)
        self.devices = QMediaDevices(page)
        self.devices.audioOutputsChanged.connect(self._new_output)

    def _new_output(self) -> None:
        """Headphones plugged in or taken out: play where Windows plays now."""
        self.output.setDevice(self.devices.defaultAudioOutput())


@register
class ResultsPage(Page):
    page_id = "results"
    title = "Play recordings"
    subtitle = "Your finished recordings: listen, open the answer key, and see each one's checks."
    icon = "ph.books"
    step, order = 6, 40
    tips = """**WPM** is measured the way NCRA times dictation: words ÷ the time from the first
word to the last, *pauses included*, where a word is 1.4 syllables. To fit the pauses in, the
voices talk faster than that while they speak (about 245 WPM in a 225 recording): that's the speed
your ear notices. Pick a recording to see both numbers.

**NCRA or actual words**: a recording marked *actual words* holds its WPM in written words,
the speed most people picture. Which is faster depends on the words: NCRA counts 1.4
syllables as a word, so long words (common in testimony) make an NCRA recording slower in
actual words, and short everyday words make it faster. Make both from the same script (*Counted as:
Both* in Pick voices & speed) to hear the difference side by side.

**Pace check**: does the recording hold its speed all the way through? Every 30 seconds
of it is measured. *On pace* means every 30 seconds is within 12% of the target WPM; the
number is how far the worst one is off. *Off pace*: make the recording again if it matters.

**Clarity**: the app listens to its own recording with speech recognition and compares what
it hears with the script. A little under 100% is normal (names and unusual words get
misheard). *⚠ check a spot* means several words in a row weren't heard: point at the cell
to see where, and listen there.

**All jobs** lists every recording you've made; type in the search box to find one by speed,
type, or topic (e.g. *225 Q&A* or *fire*).

**Where the files are**: every recording's video, MP3, and answer key are side by side in the
job's *media* folder (the link above the table), named by speed, type, voices, and topic, e.g.
*225wpm Q&A 4-voice Blood Spatter Expert.mp4*. **Files** opens a recording's working files in
*recordings*: the full-quality sound file (WAV), the pace report, and the script; the video's
pictures are in *pictures*, and the timing data in *details*.

**YouTube…** gives a recording's title, description, and tags with Copy buttons, and opens
YouTube Studio's upload page: upload the video there and paste them in. The app never signs
in to YouTube. The same text is saved next to the video as *… youtube.txt*."""

    def __init__(self, state, parent=None):
        super().__init__(state, parent)
        self._player = None
        self._problem_with = None  # the recording the sound message is about
        self._takes: list[TakeResult] = []
        self.empty = Banner("No recordings yet. Make them in step 5, Generate audio/video (or "
                            "with Quick start).", "info")  # fmt: skip
        self.scope = ComboBox()
        self.scope.addItem("This job", "job")
        self.scope.addItem("All jobs", "all")
        self.scope.setToolTip("Show this job's recordings, or every recording you've made.")
        self.learn = LearnMore(state, "glossary#The checks on each recording",
                               "What do these checks mean?",
                               "Opens Help: WPM, NCRA and actual words, the pace check, and "
                               "clarity, explained.")  # fmt: skip
        self.scope.currentIndexChanged.connect(self.refresh)
        self.search = QLineEdit()
        self.search.setToolTip(rich_tip(
            "Type a speed, a type (Q&A, jury charge), or a word from the topic to find a "
            "recording. Several "
            "words narrow it down: 225 Q&A fire."))  # fmt: skip
        self.search.setPlaceholderText("Search, e.g. 225 Q&A fire")
        self.search.setClearButtonEnabled(True)
        self._search_timer = QTimer(self, singleShot=True, interval=SEARCH_MS)
        self._search_timer.timeout.connect(self.refresh)
        self.search.textChanged.connect(self._typed)
        self.search.returnPressed.connect(self.refresh)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        for c, tip in enumerate(COLUMN_TIPS):
            self.table.horizontalHeaderItem(c).setToolTip(rich_tip(tip))
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setDefaultSectionSize(36)
        self.table.setMinimumHeight(180)
        self.table.itemSelectionChanged.connect(self._selected)
        refresh = tool_button("ph.arrow-clockwise", "Look for new recordings")
        refresh.clicked.connect(self.refresh)
        takes = Card("Recordings", action=refresh)
        self.where = FolderLink("Saved in")
        takes.body.addWidget(self.where)
        takes.body.addLayout(hbox(self.scope, self.search, self.learn))
        takes.body.addWidget(self.empty)
        takes.body.addWidget(self.table)

        self.now = label("Pick a recording above.", "h2")
        self.pace = label("", "caption")
        self.pace.hide()
        self.play_btn = button("Play", "primary", "ph.play",
                               tip=PLAY_TIP)  # fmt: skip
        self.play_btn.clicked.connect(self._toggle)
        self.slider = Timeline()
        self.slider.seek.connect(self._seek)
        self.time = label("0:00 / 0:00", "caption", wrap=False)
        self.video_btn = button("Video", "ghost", "ph.film-strip")
        self.key_btn = button("Answer key", "ghost", "ph.file-text")
        self.copy_btn = button("Copy answer key", "ghost", "ph.copy",
                               tip="Copy the exact words dictated, to paste into another "
                                   "program.")  # fmt: skip
        self.copy_btn.clicked.connect(self._copy_key)
        self.report_btn = button("Pace report", "ghost", "ph.article",
                                 tip="The full check of this recording: the speed of every 30 "
                                     "seconds, the pauses, and words to listen for.")  # fmt: skip
        self.folder_btn = button("Files", "ghost", "ph.folder-open")
        self.grade_btn = button("Grade my transcript", "ghost", "ph.check-square-offset",
                                tip="Check what you wrote from this recording against its "
                                    "answer key (step 7).")  # fmt: skip
        self.grade_btn.clicked.connect(self._grade)
        self.youtube_btn = button("YouTube…", "ghost", "ph.youtube-logo",
                                  tip="A title, description, and tags to copy into YouTube "
                                      "Studio when you upload this recording's video.")  # fmt: skip
        self.youtube_btn.clicked.connect(self._youtube)
        for b, fn in ((self.video_btn, lambda t: t.video),
                      (self.key_btn, lambda t: Take(t.folder).answer_key),
                      (self.report_btn, lambda t: Take(t.folder).report),
                      (self.folder_btn, lambda t: t.folder)):  # fmt: skip
            b.clicked.connect(lambda _=False, fn=fn: self._open(fn))
        player = Card("Player")
        player.body.addWidget(self.now)
        player.body.addWidget(self.pace)
        player.body.addLayout(hbox(self.play_btn, self.slider, self.time))
        self.sound_problem = Banner("", "warn")  # why nothing is heard
        self.open_sound = button("Open the recording", "ghost", "ph.arrow-square-out",
                                 "Open the sound file in the program Windows uses for "
                                 "it.")  # fmt: skip
        self.open_sound.clicked.connect(lambda: self._open(lambda t: t.audio))
        self.sound_problem.layout().addWidget(self.open_sound)
        self.sound_problem.hide()
        player.body.addWidget(self.sound_problem)
        files = QWidget()
        flow = FlowLayout(files, spacing=SPACE)  # a second line in a small window
        for b in (self.video_btn, self.key_btn, self.copy_btn, self.report_btn, self.folder_btn,
                  self.youtube_btn, self.grade_btn):  # fmt: skip
            flow.addWidget(b)
        player.body.addWidget(files)
        self.summary_btn = button("Open the job summary", "link",
                                  tip="One page listing everything this job made: each script "
                                      "and recording with its speed and checks.")  # fmt: skip
        self.summary_btn.clicked.connect(lambda: self._open_path(self.state.output_dir() / SUMMARY))
        self.content.addWidget(takes)
        self.content.addWidget(player)
        self.content.addWidget(self.summary_btn, 0, Qt.AlignmentFlag.AlignLeft)
        state.run_changed.connect(self._run_changed)
        state.path_changed.connect(self.refresh)
        state.job_reset.connect(self._job_reset)
        state.job_changed.connect(self._job_changed)
        self._was_active = False
        self._shown_dir = None
        self.refresh()

    # --- data ----------------------------------------------------------------------------------
    def _typed(self, *_) -> None:
        self._search_timer.start()

    def refresh(self, *_) -> None:
        self._search_timer.stop()
        was = self._current() if hasattr(self, "_takes") else None
        self._shown_dir = self.state.output_dir()
        self.where.set_path(
            media_dir(self._shown_dir), "Every recording's video, MP3, and answer key."
        )
        self.summary_btn.setEnabled((self._shown_dir / SUMMARY).exists())
        everything = self.scope.currentData() == "all"
        found = (list_all_takes(self._shown_dir.parent) if everything
                 else list_takes(self._shown_dir))  # fmt: skip
        words = self.search.text().lower().split()
        self._takes = [t for t in found if all(
            w in f"{t.title} {t.caption} {t.job}".lower() for w in words)]  # fmt: skip
        self.table.setColumnHidden(6, not everything)
        self.empty.setVisible(not self._takes)
        self.empty.text.setText(
            "No recordings match the search." if found and words else
            "No recordings yet. Make them in step 5, Generate audio/video (or with Quick "
            "start).")  # fmt: skip
        self.table.setVisible(bool(self._takes))
        self.table.blockSignals(True)  # no pick while the rows change: what's playing would stop
        with filling(self.table):
            self._fill_rows()
        again = next((r for r, t in enumerate(self._takes)
                      if was is not None and t.folder == was.folder), None)  # fmt: skip
        if again is not None:  # the same recording stays picked, wherever it is now
            self.table.selectRow(again)
        elif self._takes and not self.table.selectedItems():
            self.table.selectRow(0)
        self.table.blockSignals(False)
        self._selected()

    def _fill_rows(self) -> None:
        self.table.setRowCount(len(self._takes))
        for r, t in enumerate(self._takes):
            target = wpm_cell(t)
            check = pace_cell(t)
            heard = "—" if t.wer is None else f"{100 - 100 * t.wer:.1f}%"
            if t.wer is not None and t.gaps:  # a warning beside clarity: never the pace mark
                heard += f", ⚠ check {t.gaps} spot" + ("s" if t.gaps > 1 else "")
            cells = (t.title, t.duration_text, target, check, heard, t.caption, t.job)
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if c == 3 and t.passed is not None:
                    item.setForeground(QColor(THEME.color("success" if t.passed else "danger")))
                if c == 4 and t.wer is not None and t.gaps:
                    item.setForeground(QColor(THEME.color("warn_text")))
                    item.setToolTip(rich_tip(gap_tip(t.gap_notes)) if t.gap_notes else "")
                self.table.setItem(r, c, item)

    def _let_go(self) -> None:
        """Stop playing, and close the recording's file."""
        if self._player is not None and not self._player.player.source().isEmpty():
            self._player.player.stop()
            self._player.player.setSource(QUrl())

    def _job_reset(self) -> None:
        self._let_go()
        self.refresh()

    def _job_changed(self, *_) -> None:
        if self.state.output_dir() != self._shown_dir:
            self.refresh()  # the job was renamed: its takes are in another folder

    def _run_changed(self, info) -> None:
        if info.active and not self._was_active:
            # the player keeps its file open even when stopped, and Windows then won't let
            # the run replace that recording's MP3 (it would fail at export)
            self._let_go()
        if self._was_active and not info.active:
            self.refresh()  # a run just ended: new takes may be there
        elif info.active != self._was_active:
            self._selected()  # Play is off for the job being made
        self._was_active = info.active

    def _being_made(self, t: TakeResult) -> bool:
        """Is ``t`` in the job being made now? The player holds its file open, and Windows
        then won't let the run replace it, so it isn't played until the run ends."""
        run = self.state.run
        return run.active and (run.out_dir is None or Path(run.out_dir) in Path(t.folder).parents)

    def _current(self) -> TakeResult | None:
        rows = {i.row() for i in self.table.selectedItems()}
        return self._takes[min(rows)] if rows and min(rows) < len(self._takes) else None

    def _selected(self) -> None:
        t = self._current()
        for b in (self.play_btn, self.key_btn, self.copy_btn, self.report_btn, self.folder_btn,
                  self.grade_btn, self.youtube_btn):  # fmt: skip
            b.setEnabled(t is not None)
        self.video_btn.setEnabled(t is not None and t.video is not None)
        self.slider.setEnabled(t is not None)
        if t is None:
            self.now.setText("Pick a recording above.")
            self.pace.hide()
            self._let_go()  # nothing on the page could stop it
            return
        self.now.setText(f"{t.title}" + (f": {t.caption}" if t.caption else ""))
        self.folder_btn.setToolTip(rich_tip(
            f"Open this recording's own folder: the full-quality sound file (WAV), the pace "
            f"report, the script, and the video's pictures. {t.folder}"))  # fmt: skip
        self.key_btn.setToolTip(rich_tip(
            f"Open the answer key: the exact words dictated, to check your transcript "
            f"against. {Take(t.folder).answer_key}"))  # fmt: skip
        self.video_btn.setToolTip(rich_tip(
            f"Open the video: the recording with a title, a progress bar, and a timer. "
            f"{t.video}" if t.video else
            "This recording has no video. Turn videos on in step 5, Generate audio/video, "
            "and make it again."))  # fmt: skip
        self.pace.setText(pace_text(t))
        self.pace.setVisible(bool(self.pace.text()))
        busy = self._being_made(t)
        self.play_btn.setEnabled(not busy)
        self.play_btn.setToolTip(rich_tip(PLAY_BUSY if busy else PLAY_TIP))
        if t.folder != self._problem_with:
            self.sound_problem.hide()  # it was about another recording
        source = QUrl() if busy else QUrl.fromLocalFile(str(t.audio))
        if self._player is not None and self._player.player.source() != source:
            # another recording; the same one (a refresh: page shown, autosave, run end,
            # search typing) keeps playing where it was
            self._player.player.stop()
            self._player.player.setSource(source)

    # --- playback ------------------------------------------------------------------------------
    def _toggle(self) -> None:
        t = self._current()
        if t is None or self._being_made(t):
            return
        try:
            from PySide6.QtMultimedia import QMediaPlayer

            if self._player is None:
                self._player = Player(self)
        except ImportError:  # Windows without its media features
            self._say_silent(MEDIA_MISSING + OPEN_ELSEWHERE)
            return
        p = self._player.player
        if p.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            p.pause()
            return
        self.sound_problem.hide()
        if media_missing(p):
            self._say_silent(MEDIA_MISSING + OPEN_ELSEWHERE)
            return
        if no_speakers():
            self._say_silent(NO_SPEAKERS, can_open=False)
            return
        if p.error() != QMediaPlayer.Error.NoError:
            p.setSource(QUrl())  # it failed before: read the file again
        if p.source().isEmpty():  # new, or let go of when a run started
            p.setSource(QUrl.fromLocalFile(str(t.audio)))
        p.play()

    def _say_silent(self, text: str, can_open: bool = True, details: str = "") -> None:
        """Say under the Play button why nothing is heard (and in the log)."""
        t = self._current()
        self._problem_with = t.folder if t is not None else None
        self.open_sound.setVisible(can_open)
        self.sound_problem.set_text(text)
        log_problem("Can't play the recording", text, details)

    def _play_failed(self, error, details: str = "") -> None:
        from PySide6.QtMultimedia import QMediaPlayer

        if error == QMediaPlayer.Error.NoError:
            return
        gone = error == QMediaPlayer.Error.ResourceError
        self._say_silent(CANT_OPEN if gone else CANT_PLAY, not gone, details)

    def _seek(self, ms: int) -> None:
        if self._player is not None:
            self._player.player.setPosition(ms)
        else:
            self.slider.setValue(0)  # nothing is loaded yet: Play starts at the beginning

    def _position(self, ms: int) -> None:
        if not self.slider.isSliderDown():
            self.slider.setValue(ms)
        total = self._player.player.duration() if self._player else 0
        self.time.setText(f"{_fmt_time(ms)} / {_fmt_time(total)}")

    def _duration(self, ms: int) -> None:
        self.slider.setRange(0, ms)

    def _playback(self, playback_state) -> None:
        from PySide6.QtMultimedia import QMediaPlayer

        playing = playback_state == QMediaPlayer.PlaybackState.PlayingState
        self.play_btn.setText("Pause" if playing else "Play")
        self.play_btn.setIcon(THEME.icon("ph.pause" if playing else "ph.play", "on_accent"))

    def _grade(self) -> None:
        t = self._current()
        if t is not None:
            if self._player is not None:
                self._player.player.pause()
            self.state.request_grade(t.folder)

    def _youtube(self) -> None:
        t = self._current()
        if t is not None:
            from steno_dictation.gui.youtube_dialog import YouTubeDialog

            try:
                dialog = YouTubeDialog(Take(t.folder), self)
            except Exception as e:  # noqa: BLE001 - its saved data is damaged: explained
                show_problem(self, "Couldn't read this recording's details", e)
                return
            dialog.exec()
            dialog.deleteLater()

    def _copy_key(self) -> None:
        t = self._current()
        if t is None:
            return
        try:
            text = read_transcript(Take(t.folder).answer_key)
        except Exception as e:  # noqa: BLE001 - shown to the user, explained
            show_problem(self, "Couldn't read the answer key", e)
            return
        QGuiApplication.clipboard().setText(text)
        self.copy_btn.setText("Copied")
        QTimer.singleShot(1500, self._copied_shown)

    def _copied_shown(self) -> None:
        self.copy_btn.setText("Copy answer key")

    def _open(self, fn) -> None:
        t = self._current()
        if t is not None:
            self._open_path(fn(t))

    def _open_path(self, path: Path | None) -> None:
        if path is None:
            return
        if Path(path).exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        else:
            show_problem(self, "Couldn't open it", UserError(
                f"{Path(path).name} isn't there. It may have been moved or deleted."))  # fmt: skip

    def shown(self) -> None:
        self.refresh()

    def done(self) -> bool:
        return bool(self._takes)
