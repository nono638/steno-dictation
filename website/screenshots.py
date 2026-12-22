"""Take the website's screenshots again, after the app's look changes (Windows):

    .\\scripts\\uv.ps1 run python website/screenshots.py

Opens the real window off screen on made-up sample data in a temporary folder, with a made-up
graphics card, no keys, and no Ollama. Your own jobs, settings, keys, and grades are never read.
Writes website/static/shots/<name>-<light|dark>.webp; look at them before committing.
"""

import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
SHOTS = HERE / "static" / "shots"

JOB, TOPIC = "bakery-oven-fire", "Bakery Oven Fire"
IDEA = ("Cross-examination of a fire investigator about a fire in a bakery. The question is "
        "whether the oven's thermostat or a stack of flour sacks started it.")  # fmt: skip
SCRIPT = """BY MS. ALDERTON:
Q. Good morning, Mr. Whitcomb. You investigate fires for the county, is that right?
A. Yes. I have been with the fire marshal's office for eleven years.
Q. Were you called to the Maple Street bakery on the morning of March 4th?
A. I was. I arrived at about six fifteen, after the fire was out.
Q. What did you see when you walked into the kitchen?
A. Heavy soot on the ceiling, and a burn pattern on the wall behind the large oven.
Q. Did that pattern tell you where the fire began?
A. It told me the fire burned longest near the floor, between the oven and the flour sacks.
Q. Who had stacked flour sacks beside the oven?
A. The owner said the night baker did it. I never spoke to the night baker.
Q. You never interviewed him?
A. No. He had gone to visit his sister, and he did not return my calls.
Q. Let's talk about the thermostat. You removed it from the oven, correct?
A. I did. I sealed it in an evidence bag and sent it to the laboratory.
Q. And the laboratory found that the contacts were welded shut?
A. That's what the report says. The oven could not have turned itself off.
Q. So the oven kept heating all night, with no one in the building?
A. If the thermostat failed before closing, yes. I can't tell you when it failed.
Q. Could the heat of the fire have welded those contacts?
A. It's possible. I have seen that happen once before.
Q. Did you write that in your report?
A. No, I did not.
"""
# The same testimony as a student might write it: a few ordinary errors
SLIPS = (("eleven years", "ten years"), ("six fifteen, after", "six fifteen after"),
         ("burn pattern on", "burn pattern in"), ("near the floor,", "the floor,"),
         ("did not return", "didn't return"),
         ("once before.", "once before"))  # fmt: skip


def sample_job(jobs: Path) -> None:
    from steno_dictation.layout import Take, draft_dir, media_dir
    from steno_dictation.wordcount import count_words

    out = jobs / JOB
    words = count_words("\n".join(ln[3:] for ln in SCRIPT.splitlines()[1:])).syllabic_words
    meta = {"caption": TOPIC, "topic": TOPIC, "category": "qa"}
    draft = draft_dir(out, "qa")
    draft.mkdir(parents=True)
    (draft / "script.txt").write_text(SCRIPT, encoding="utf-8")
    (draft / "script.json").write_text(json.dumps(meta), encoding="utf-8")
    media_dir(out).mkdir()
    for wpm, nominal, off in ((180, 180.4, 4.1), (200, 199.6, 5.2), (225, 225.3, 6.8)):
        take = Take(out / "recordings" / f"qa-1-{wpm}wpm")
        take.details.mkdir(parents=True)
        take.wav.write_bytes(b"RIFF")
        result = {"target_wpm": wpm, "nominal_wpm": nominal, "words": words,
                  "duration_s": words / nominal * 60, "passed": True, "method": "syllabic",
                  "timeline": {"max_abs_dev_pct": off - 1},
                  "asr": {"max_abs_dev_pct": off, "wer": 0.012, "gap_count": 0,
                          "gaps": []}}  # fmt: skip
        take.result.write_text(json.dumps(result), encoding="utf-8")
        take.meta.write_text(json.dumps(meta), encoding="utf-8")
        take.script.write_text(SCRIPT, encoding="utf-8")
        take.media_file.write_text(json.dumps({"name": f"{wpm}wpm Q&A 2-voice {TOPIC}"}),
                                   encoding="utf-8")  # fmt: skip
        take.answer_key.write_text(SCRIPT, encoding="utf-8")
        take.mp3.write_bytes(b"")


def sample_grades() -> None:
    """Ten weeks of made-up practice, graded by the real grader."""
    from steno_dictation.grading import grade, history

    rng = random.Random(4)
    pages = []
    for n in range(5):  # about 5 minutes of words, each page a little different
        pages.append(SCRIPT.replace("Maple", ("Maple", "Cedar", "Walnut", "Birch", "Elm")[n]))
    key = "".join(pages)
    start = datetime.now().replace(hour=19, minute=10) - timedelta(days=70)
    for i, misses in enumerate((96, 90, 93, 78, 80, 66, 69, 58, 49, 52, 43, 37)):
        words = key.split(" ")
        for at in rng.sample(range(len(words)), misses):
            words[at] = ""
        written = re.sub(" +", " ", " ".join(words))
        wpm = 180 if i < 5 else 200
        rec = history.Recording(title=f"{wpm}wpm Q&A 2-voice {TOPIC}", job=JOB, wpm=wpm,
                                category="qa", minutes=5.0, words=float(wpm * 5))  # fmt: skip
        history.save(grade(key, written, words=rec.words), written, rec,
                     when=start + timedelta(days=6 * i), tags=("Serious",))  # fmt: skip


def settle(app, seconds: float = 0.6) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


def main() -> None:
    import steno_dictation.gui.system_info as system_info
    import steno_dictation.gui.widgets as widgets
    from steno_dictation import layout
    from steno_dictation.service.recommend import OllamaStatus
    from steno_dictation.service.system import GpuInfo, Hardware

    card = GpuInfo(0, "NVIDIA GeForce RTX 4070", 12.0, "581.29", 8.9)
    hardware = Hardware("Windows 11", "Processor", 8, 16, 32.0, (card,))
    system_info._probe = lambda: (hardware, OllamaStatus(False, "http://127.0.0.1:11434"), {})

    # the folder an installed copy would show, not this computer's
    shown = r"C:\Users\Ann\Steno Dictation Generator"
    real = os.environ["STENO_OUTPUT_DIR"]
    widgets.short_path = lambda p: str(p).replace(real, shown)

    from PIL import Image
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtWidgets import QApplication, QScrollArea

    app = QApplication([])
    sample_job(layout.jobs_dir())
    sample_grades()

    from steno_dictation.gui.app import MainWindow
    from steno_dictation.gui.state import AppState
    from steno_dictation.gui.theme import THEME

    THEME.apply("light")
    win = MainWindow(AppState(), restore=False)
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    win.resize(1220, 860)
    win.show()
    win.docks["tips"].hide()
    state = win.state
    state.set(("name",), JOB)
    state.set(("idea",), IDEA)
    state.set(("drafts", 0, "count"), 1)
    state.set(("drafts", 0, "speakers"), 2)
    (layout.draft_dir(state.output_dir(), "qa") / "script.txt").touch()  # written just now
    state.scripts_changed.emit()
    written = SCRIPT
    for right, wrong in SLIPS:
        assert right in written, right
        written = written.replace(right, wrong, 1)

    def cards(page) -> list:
        return [w for w in page.findChildren(widgets.Card) if w.isVisible()]

    def graded(page):
        page._fill_recordings()
        page.recording.setCurrentIndex(2)  # the 225 WPM one
        page._show_selected()
        page.transcript.setPlainText(written)
        page.grade_btn.click()
        settle(app)
        bar = page.findChild(QScrollArea).verticalScrollBar()
        bar.setValue(bar.maximum())
        return page.result

    # page -> the part of it to show (prepared first); the sidebar stays out of the pictures
    shots = {
        "idea": lambda p: cards(p)[0],
        "review": lambda p: p.viewer.parentWidget(),
        "results": lambda p: cards(p)[0],
        "grade": graded,
        "progress": lambda p: cards(p)[0],
    }
    SHOTS.mkdir(parents=True, exist_ok=True)
    for theme in ("light", "dark"):
        THEME.apply(theme)
        for name, part in shots.items():
            win.navigate(name)
            settle(app)
            widget = part(win.pages[name])
            settle(app)
            image = win.grab().toImage()
            scale = image.devicePixelRatio()
            at, pad = widget.mapTo(win, QPoint(0, 0)), 12
            box = (at.x() - pad, at.y() - pad, widget.width() + 2 * pad, widget.height() + 2 * pad)
            file = Path(os.environ["STENO_OUTPUT_DIR"]).parent / "shot.png"
            image.copy(*(round(v * scale) for v in box)).save(str(file))
            with Image.open(file) as im:
                im.convert("RGB").save(SHOTS / f"{name}-{theme}.webp", quality=88, method=6)
                print(name, theme, im.size, flush=True)
    os._exit(0)  # nothing to save


def run() -> int:
    """The window in a process of its own, so its files are closed and can be deleted after."""
    with tempfile.TemporaryDirectory(prefix="steno-shots-") as tmp:
        env = {
            **os.environ,
            "STENO_OUTPUT_DIR": str(Path(tmp) / "Steno Dictation Generator"),
            "STENO_KEYS_FILE": str(Path(tmp) / "keys.env"),
            "STENO_GUI_SETTINGS": str(Path(tmp) / "gui.ini"),
            "OLLAMA_HOST": "http://127.0.0.1:9",
            "QT_QPA_PLATFORM": "windows",
        }  # fmt: skip  (real fonts; never on screen)
        return subprocess.run([sys.executable, __file__, "--child"], env=env).returncode


if __name__ == "__main__":
    main() if "--child" in sys.argv else sys.exit(run())
