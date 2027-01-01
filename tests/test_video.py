import json
import subprocess
from dataclasses import replace

import numpy as np
import pytest


def test_video_from_take_folder(tmp_path):
    import soundfile as sf

    from steno_dictation.layout import Take
    from steno_dictation.video import make_video, take_info

    files = Take(tmp_path)
    files.details.mkdir()
    sf.write(files.wav, np.zeros(24000 * 3, dtype="float32"), 24000)
    utt = [{"speaker": "NARRATOR", "text": "x", "start_s": 0.1, "end_s": 2.9}]
    files.timeline.write_text(
        json.dumps({"target_wpm": 180.0, "words": 9.0, "utterances": utt}), encoding="utf-8"
    )
    files.meta.write_text(json.dumps({"caption": "The Keepers", "llm": "x:y"}))
    info = take_info(tmp_path)
    assert info.category == "literary" and info.title == "The Keepers" and info.ai_written
    out = make_video(tmp_path, log=lambda s: None)
    assert out.exists() and out.stat().st_size > 1000 and out == files.video
    assert files.card.exists()


def _take(folder, dictation_s: float, intro_s: float | None = 0.0, meta: dict | None = None):
    """A silent two-voice take: ``intro_s`` of introductions, then ``dictation_s`` of dictation
    (``intro_s`` None: a timeline from before introductions existed)."""
    import soundfile as sf

    from steno_dictation.layout import Take

    files = Take(folder)
    files.details.mkdir(parents=True)
    sr = 16000
    sf.write(files.wav, np.zeros(int((dictation_s + (intro_s or 0)) * sr), np.float32), sr)
    utts = [{"speaker": "A" if i % 2 else "MR. X", "text": "x", "start_s": i, "end_s": i + 0.8}
            for i in range(int(dictation_s))]  # fmt: skip
    tl = {"target_wpm": 200, "words": 300, "utterances": utts}
    if intro_s is not None:
        tl["intro_s"] = intro_s
    files.timeline.write_text(json.dumps(tl), encoding="utf-8")
    if meta is not None:
        files.meta.write_text(json.dumps(meta), encoding="utf-8")
    return folder


def _frame(video, t: float) -> np.ndarray:
    """The video's picture at ``t`` seconds, RGB."""
    import imageio_ffmpeg

    from steno_dictation.video import H, W

    out = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-ss", f"{t:.3f}",
                          "-i", str(video), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt",
                          "rgb24", "-"], capture_output=True, check=True).stdout  # fmt: skip
    return np.frombuffer(out, np.uint8).reshape(H, W, 3)


def _bar_filled(frame) -> float:
    """How much of the progress bar is filled (its accent colour)."""
    from steno_dictation.video import BAR_H, BAR_W, BAR_X, BAR_Y

    row = frame[BAR_Y + BAR_H // 2, BAR_X : BAR_X + BAR_W].astype(int)
    return float((np.abs(row - [0xE0, 0xA5, 0x26]).sum(axis=1) < 60).mean())


def test_illustrated_video_lasts_as_long_as_the_audio_and_changes_pictures_on_cue(tmp_path):
    import imageio_ffmpeg
    from PIL import Image

    from steno_dictation.layout import Take
    from steno_dictation.video import FPS, XFADE_S, make_video

    intro, dictation = 2.7, 12.0
    take = _take(tmp_path / "t", dictation, intro)
    colors = [(220, 30, 30), (30, 30, 220), (30, 200, 30)]
    scenes = []
    for k, (color, start) in enumerate(zip(colors, [0.0, 4.0, 8.0], strict=True)):
        img = Take(take).pictures / f"scene_{k + 1:02d}.png"
        img.parent.mkdir(exist_ok=True)
        Image.new("RGB", (1344, 768), color).save(img)
        scenes.append((img, start))  # starts count from the start of the dictation
    out = make_video(take, scenes=scenes, log=lambda s: 0)
    _, secs = imageio_ffmpeg.count_frames_and_secs(str(out))
    assert secs == pytest.approx(intro + dictation, abs=1.5 / FPS)  # crossfades cost no time

    def picture(t):
        """Which picture fills the screen at ``t`` (None: two blended, mid-crossfade)."""
        center = _frame(out, t)[540, 960].astype(int)
        near = [k for k, c in enumerate(colors) if np.abs(center - c).sum() < 40]
        return near[0] if near else None

    after_fade = XFADE_S + 0.1
    times = [1.0, intro + 3.8, intro + 4 + after_fade, intro + 7.8, intro + 8 + after_fade,
             intro + dictation - 0.25]  # fmt: skip
    assert [picture(t) for t in times] == [0, 0, 1, 1, 2, 2]  # the first covers the intro
    # the progress bar counts the dictation only: empty during the intro, full at the end
    assert _bar_filled(_frame(out, 1.0)) == 0
    assert _bar_filled(_frame(out, intro + dictation / 2)) == pytest.approx(0.5, abs=0.03)
    assert _bar_filled(_frame(out, intro + dictation - 0.25)) > 0.97


def test_the_timer_waits_for_the_introductions_then_counts_the_dictation(tmp_path):
    from steno_dictation.video import BAR_X, BAR_Y, W, find_font, make_video

    if find_font("bold") is None:
        pytest.skip("no font for the timer")
    intro = 2.7
    take = _take(tmp_path / "t", 4.0, intro)
    out = make_video(take, scenes=[], log=lambda s: 0)  # the title card

    def text(t, left: bool):
        """Where text is drawn below the bar: the countdown (left) or the timer (right)."""
        rows = _frame(out, t)[BAR_Y + 20 : BAR_Y + 75].astype(int)
        part = rows[:, BAR_X : BAR_X + 900] if left else rows[:, W - BAR_X - 300 : W - BAR_X]
        return part.sum(axis=2) > 300  # light text on the dark card

    assert text(1.0, left=True).any() and not text(1.0, left=False).any()  # "begins in 2"
    first = text(intro + 0.2, left=False)
    assert first.any() and not text(intro + 0.2, left=True).any()
    assert (first != text(intro + 0.8, left=False)).mean() < 0.002  # still 00:00
    assert (first != text(intro + 1.2, left=False)).mean() > 0.005  # 00:01


def test_the_timer_keeps_counting_past_an_hour(tmp_path, monkeypatch):
    """The timer's own text, drawn by ffmpeg at 1:00:05: "60:05", as the total is written. (It
    started over at 00:00.)"""
    import re
    from pathlib import Path

    import imageio_ffmpeg

    from steno_dictation import video

    if video.find_font("bold") is None:
        pytest.skip("no font for the timer")
    seen = []

    def ffmpeg(cmd, **kw):
        seen.append(cmd[cmd.index("-filter_complex") + 1])
        Path(cmd[-1]).write_bytes(b"mp4")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    real = subprocess.run
    monkeypatch.setattr(video.subprocess, "run", ffmpeg)
    video.make_video(_take(tmp_path / "t", 4.0), scenes=[], log=lambda s: 0)
    monkeypatch.setattr(video.subprocess, "run", real)
    drawn = re.search(r"\[v1\](drawtext=.*?)\[v\]", seen[0]).group(1)
    drawn = re.sub(r":x=.*?:enable='[^']*'", ":x=5:y=5", drawn)

    def frame(text):
        out = tmp_path / "f.rgb"
        real([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "lavfi", "-i",
              f"color=black:s=400x60:r=1:d=1,setpts=PTS+3605/TB,{text}", "-frames:v", "1",
              "-f", "rawvideo", "-pix_fmt", "rgb24", str(out)], check=True)  # fmt: skip
        return np.frombuffer(out.read_bytes(), np.uint8)

    fixed = re.sub(r"text='.*? / ", lambda m: r"text='60\:05 / ", drawn)
    assert fixed != drawn and frame(fixed).any()
    assert np.array_equal(frame(drawn), frame(fixed))


def test_the_ai_note_follows_the_choice_made_for_the_video(tmp_path, monkeypatch):
    from PIL import Image

    from steno_dictation import video
    from steno_dictation.layout import Take

    def ffmpeg(cmd, **kw):
        with open(cmd[-1], "wb") as f:
            f.write(b"mp4")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(video.subprocess, "run", ffmpeg)
    take = _take(tmp_path / "t", 4.0, meta={"caption": "State v. Doe", "llm": "fake"})
    video.make_video(take, scenes=[], ai_written=False, log=lambda s: 0)
    info = video.take_info(take)
    assert info.ai_written  # the script says it was written by AI...
    shown = np.asarray(Image.open(Take(take).card))
    plain = video.draw_card(replace(info, ai_written=False), tmp_path / "plain.png")
    noted = video.draw_card(info, tmp_path / "noted.png")
    assert np.array_equal(shown, np.asarray(Image.open(plain)))  # ...but the video says not
    assert not np.array_equal(shown, np.asarray(Image.open(noted)))


def test_take_info_reads_kind_length_and_facts_from_the_take(tmp_path):
    from steno_dictation.video import _facts, take_info

    info = take_info(_take(tmp_path / "qa", 75.0, intro_s=None))  # no script.json, no intro_s
    assert info.category == "qa" and info.title == "Q&A Testimony" and not info.ai_written
    assert info.intro_s == 0 and info.dictation_s == pytest.approx(75.0)
    assert _facts(info) == "1:15   ·   300 words   ·   2 voices"
    assert _facts(replace(info, speakers=1, intro_s=15.0)) == "1:00   ·   300 words   ·   1 voice"
    assert _facts(replace(info, duration_s=135.0)).startswith("2:15 ")


def test_take_info_counts_only_the_dictation_after_the_introductions(tmp_path):
    from steno_dictation.video import take_info

    info = take_info(_take(tmp_path / "t", 20.0, intro_s=4.0))
    assert info.intro_s == 4.0 and info.dictation_s == pytest.approx(20.0, abs=0.01)


@pytest.mark.parametrize("pictures", [False, True])
def test_a_folder_with_a_percent_sign_in_its_name_gets_its_video(tmp_path, pictures):
    """2026-12-24: ffmpeg took "%d" in the path for a numbered series of pictures."""
    from PIL import Image

    from steno_dictation.video import make_video

    take = _take(tmp_path / "50%done", 3.0)
    scenes = []
    for i in range(2 if pictures else 0):
        png = take / f"scene_{i}.png"
        Image.new("RGB", (1344, 768), (90 * i, 50, 50)).save(png)
        scenes.append((png, 1.5 * i))
    out = make_video(take, scenes=scenes, log=lambda s: None, retry=False)
    assert _frame(out, 2.5).any()


@pytest.mark.parametrize("retry", [None, True, False])
def test_an_hour_long_video_has_hours_to_be_made_and_one_more_try(tmp_path, monkeypatch, retry):
    """A slow computer draws one at about the speed it plays."""
    import steno_dictation.pipeline.export as export
    import steno_dictation.video as video

    asked = []
    monkeypatch.setattr(export, "run_ffmpeg", lambda cmd, timeout, tries: asked.append(
        (timeout, tries)) or open(cmd[-1], "wb").close())  # fmt: skip
    folder, info = _take(tmp_path / "t", 3.0), video.take_info
    for seconds in (3.0, 3600.0):
        long_one = replace(info(folder), duration_s=seconds)
        monkeypatch.setattr(video, "take_info", lambda *a, i=long_one: i)
        video.make_video(folder, log=lambda s: None, **({} if retry is None else {"retry": retry}))
    (short, tries), (long, _) = asked
    assert short >= 300 and long >= 2 * 3600
    assert tries == (1 if retry is False else 2)


def test_the_timer_says_how_long_the_dictation_is_without_the_introductions(tmp_path, monkeypatch):
    import steno_dictation.pipeline.export as export
    import steno_dictation.video as video

    cmds = []
    monkeypatch.setattr(export, "run_ffmpeg", lambda cmd, *a: cmds.append(
        cmd[cmd.index("-filter_complex") + 1]) or open(cmd[-1], "wb").close())  # fmt: skip
    folder, info = _take(tmp_path / "t", 3.0), video.take_info
    for intro in (0.0, 12.0):
        at = replace(info(folder), duration_s=3725.4 + intro, intro_s=intro)
        monkeypatch.setattr(video, "take_info", lambda *a, i=at: i)
        video.make_video(folder, log=lambda s: None)
    assert all(r" / 62\:05'" in c for c in cmds)
    assert ["Meet the speakers" in c for c in cmds] == [False, True]
