"""One recording's whole journey (2026-11-07), with fakes only at the models: Quick start in the
real window → the real run process → the real files → Library → Grade → Progress → Report a
problem. The other tests each hold one side of these seams fixed with a hand-made fixture; this
one fails if the writer of a file and its reader stop agreeing."""

import json
import os
import re
import sys
import zipfile
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("silero_vad")  # the local-gpu group: not in a "RunPod only" install

from gui_helpers import isolated  # noqa: E402, F401 (the autouse fixture applies here too)
from steno_dictation.layout import Take  # noqa: E402
from steno_dictation.service import JobService, RunState  # noqa: E402

RUNNER = Path(__file__).with_name("journey_runner.py")
TOPIC = "a zzprivatetopic at a warehouse"


def _window(qtbot, tmp_path, spoken: Path):
    from steno_dictation.gui.app import MainWindow
    from steno_dictation.gui.state import AppState
    from steno_dictation.gui.theme import THEME
    from steno_dictation.service.jobservice import _runner_command

    def command(*args):
        real = _runner_command(*args)  # the app's own arguments, after "-m steno...runner"
        return [sys.executable, "-u", str(RUNNER), str(spoken), *real[4:]]

    THEME.apply("light")
    win = MainWindow(AppState(JobService(command, run_lock=tmp_path / "run.lock")), restore=False)
    qtbot.addWidget(win)
    return win


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def test_one_recording_from_quick_start_to_progress(qtbot, tmp_path):
    spoken = tmp_path / "spoken.jsonl"
    win = _window(qtbot, tmp_path, spoken)

    # Quick start: the common case, as a person does it
    quick = win.pages["quick"]
    quick.topic.setPlainText(TOPIC)
    quick.wpm.setValue(180)
    quick.minutes.setValue(1)
    quick.voices.setValue(2)
    ended = (RunState.DONE, RunState.FAILED, RunState.STOPPED)
    try:
        quick.go.click()
        qtbot.waitUntil(lambda: win.state.run.state in ended, timeout=120_000)
    finally:
        win.state.service.shutdown(20)  # a run that hangs is stopped, not left behind
    info = win.state.run
    assert info.state is RunState.DONE, f"{info.error}\n{info.log_path.read_text(encoding='utf-8')}"

    # the files one side wrote, as the other side reads them
    out = win.state.output_dir()
    take = Take(out / "recordings" / "quick-180wpm")
    assert take.wav.is_file() and take.answer_key.is_file() and take.mp3.is_file()
    result = json.loads(take.result.read_text(encoding="utf-8"))
    assert result["target_wpm"] == 180 and result["asr"]["wer"] == 0.0
    assert abs(result["nominal_wpm"] - 180) < 180 * 0.12  # the spec's tolerance

    # the answer key is the text recorded: every spoken word, in order, and nothing else
    key = take.answer_key.read_text(encoding="utf-8")
    said = [json.loads(line) for line in spoken.read_text(encoding="utf-8").splitlines()]
    lines = dict.fromkeys(s["text"] for s in said if not s["text"].startswith("I'm")
                          and s["text"] != "Ready, begin.")  # fmt: skip
    said_text = " ".join(lines)  # every line differs: one the pacer made again counts once
    key_lines = [re.sub(r"^(Q\.|A\.)\s*", "", line) for line in key.splitlines()
                 if not line.startswith("BY ")]  # fmt: skip
    assert _words(said_text) == _words(" ".join(key_lines))

    # Library lists it, and hands it to Grade
    win.navigate("results")
    lib = win.pages["results"]
    qtbot.waitUntil(lambda: lib.table.rowCount() == 1, timeout=5000)
    lib.table.selectRow(0)
    lib.grade_btn.click()
    grade = win.pages["grade"]
    assert win.current_page is grade and grade.recording.currentData() == str(take.folder)

    # one wrong word in an otherwise perfect transcript is exactly one error
    wrong = key.replace("sister", "brother", 1)
    assert wrong != key
    grade.transcript.setPlainText(wrong)
    grade.grade_btn.click()
    assert grade._grade.errors == 1
    grade.save_btn.click()

    # Progress shows that grade
    win.navigate("progress")
    progress = win.pages["progress"]
    assert progress.table.rowCount() == 1
    assert progress.speed.findData("180 WPM") > 0

    # Report a problem: enough to diagnose this run, and none of the person's words
    from steno_dictation.service.report import make_report

    with zipfile.ZipFile(make_report(tmp_path / "r.zip", out)) as z:
        texts = {n: z.read(n).decode("utf-8") for n in z.namelist()}
    run_logs = [t for n, t in texts.items() if n.startswith("job/run-")]
    assert run_logs and "--- tts" in run_logs[0] and "done" in run_logs[0]
    assert any(n.startswith("job/job-") and "wpm: 180" in t for n, t in texts.items())
    for name, text in texts.items():
        assert "zzprivatetopic" not in text, f"the topic reached {name} in the zip"
        assert "walking home along Main Street" not in text, f"script text reached {name}"
