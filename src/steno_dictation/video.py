"""Practice video from a take (H.264 + AAC MP4; plays anywhere, uploads to video sites as-is).

With illustrations (``illustrate.py``): one AI picture per scene, each slowly zooming, with soft
crossfades, under a title overlay (kind, title, WPM, facts, AI note). Without: a title card.
Both get a progress bar and an elapsed/total timer that count the dictation only; during
speaker introductions a "Dictation begins in N" countdown shows instead.

Pictures and text are drawn with Pillow; ffmpeg (bundled by imageio-ffmpeg) animates them.
"""

import json
import subprocess  # noqa: F401 - tests reach ffmpeg runs through this module
import sys  # noqa: F401
import textwrap
from dataclasses import dataclass
from pathlib import Path

from steno_dictation.layout import Take as TakeFiles
from steno_dictation.pipeline import ALIASES

W, H = 1920, 1080
FPS = 12
XFADE_S = 1.5  # crossfade between pictures
ZOOM = 0.10  # each picture zooms in by 10% over its time on screen
BAR_H, BAR_X, BAR_Y = 12, 120, H - 96
BAR_W = W - 2 * BAR_X
BG, PANEL, INK, MUTED, ACCENT = "#14202e", "#1d2d40", "#f2f5f8", "#9fb3c8", "#e0a526"
CATEGORY_NAMES = {"qa": "Q&A Testimony", "jury_charge": "Jury Charge", "literary": "Literary"}
AI_NOTE = "AI-written practice material. Facts, names, and procedure are not checked."

_FONT_DIRS = [Path("C:/Windows/Fonts"), Path("/usr/share/fonts/truetype/dejavu"),
              Path("/System/Library/Fonts/Supplemental"), Path("/Library/Fonts")]  # fmt: skip
_FONTS = {
    "regular": ["segoeui.ttf", "DejaVuSans.ttf", "Arial.ttf", "arial.ttf"],
    "bold": ["segoeuib.ttf", "DejaVuSans-Bold.ttf", "Arial Bold.ttf", "arialbd.ttf"],
}


@dataclass
class TakeInfo:
    title: str
    category: str
    wpm: float
    words: float
    duration_s: float  # the whole file, introduction included
    speakers: int
    ai_written: bool
    intro_s: float = 0.0  # introduction before the dictation starts

    @property
    def dictation_s(self) -> float:
        return max(0.1, self.duration_s - self.intro_s)


def find_font(kind: str = "regular") -> Path | None:
    for d in _FONT_DIRS:
        for name in _FONTS[kind]:
            if (d / name).exists():
                return d / name
    return None


def take_info(take_dir: Path, title: str | None = None) -> TakeInfo:
    """Read what the video shows from a take folder (timeline.json, plus script.json when the
    script was generated)."""
    import soundfile as sf

    files = TakeFiles(take_dir)
    tl = json.loads(files.timeline.read_text(encoding="utf-8"))
    speakers = sorted({u["speaker"] for u in tl["utterances"]})
    # voices as the recording's name counts them ("A" and "THE WITNESS" share one)
    voices = {u.get("voice") or ALIASES.get(u["speaker"], u["speaker"]) for u in tl["utterances"]}
    if speakers == ["NARRATOR"]:
        category = "literary"
    elif speakers == ["THE COURT"]:
        category = "jury_charge"
    else:
        category = "qa"
    meta = json.loads(files.meta.read_text(encoding="utf-8")) if files.meta.exists() else {}
    duration = sf.info(str(files.wav)).duration
    fallback = CATEGORY_NAMES.get(meta.get("category", category), "Dictation practice")
    return TakeInfo(
        title=title or meta.get("caption") or fallback,
        category=meta.get("category", category),
        wpm=tl["target_wpm"],
        words=tl["words"],
        duration_s=duration,
        speakers=len(voices),
        ai_written=bool(meta.get("llm")),
        intro_s=float(tl.get("intro_s", 0.0)),
    )


def _fmt(s: float) -> str:
    return f"{int(s // 60)}:{int(s % 60):02d}"


def _font(size: int, kind: str = "regular"):
    from PIL import ImageFont

    path = find_font(kind)
    return ImageFont.truetype(str(path), size) if path else ImageFont.load_default(size)


def _facts(info: TakeInfo) -> str:
    voices = "1 voice" if info.speakers == 1 else f"{info.speakers} voices"
    return f"{_fmt(info.dictation_s)}   ·   {info.words:,.0f} words   ·   {voices}"


def draw_card(info: TakeInfo, out: Path) -> Path:
    """The plain title card (used when there are no illustrations)."""
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((120, 110, W - 120, H - 200), radius=36, fill=PANEL)
    d.rectangle((120, 150, 132, 330), fill=ACCENT)
    d.text((180, 150), "DICTATION PRACTICE", font=_font(40, "bold"), fill=MUTED)
    d.text((180, 205), CATEGORY_NAMES.get(info.category, info.category),
           font=_font(96, "bold"), fill=INK)  # fmt: skip
    right = W - 200
    d.text((right, 140), f"{info.wpm:g}", font=_font(250, "bold"), fill=ACCENT, anchor="ra")
    d.text((right, 420), "WORDS PER MINUTE", font=_font(40, "bold"), fill=MUTED, anchor="ra")
    y = 520
    for line in textwrap.wrap(info.title, 42)[:3]:
        d.text((180, y), line, font=_font(64), fill=INK)
        y += 84
    d.text((180, H - 300), _facts(info), font=_font(48), fill=MUTED)
    if info.ai_written:
        d.text((BAR_X, BAR_Y - 40), AI_NOTE, font=_font(28), fill=MUTED, anchor="lm")
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return out


def draw_overlay(info: TakeInfo, out: Path) -> Path:
    """Transparent title overlay for illustrated videos: soft dark gradients top and bottom so
    text stays readable on any picture, the kind, title, WPM, facts, and the AI note."""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    grad = Image.new("L", (1, H))
    for y in range(H):
        top = max(0.0, 1 - y / 190) * 150
        bottom = max(0.0, (y - (H - 420)) / 420) * 215
        grad.putpixel((0, y), int(min(255, top + bottom)))
    shade = Image.new("RGBA", (W, H), (8, 14, 22, 255))
    shade.putalpha(grad.resize((W, H)))
    img = Image.alpha_composite(img, shade)
    d = ImageDraw.Draw(img)
    kind = CATEGORY_NAMES.get(info.category, info.category).upper()
    d.text((BAR_X, 52), f"DICTATION PRACTICE   ·   {kind}", font=_font(30, "bold"),
           fill=(214, 224, 235, 235))  # fmt: skip
    if info.ai_written:
        d.text((W - BAR_X, 56), AI_NOTE, font=_font(22), fill=(200, 212, 225, 200), anchor="ra")
    # long captions get a smaller font rather than being cut off
    for size, width in ((58, 46), (50, 54), (44, 62)):  # noqa: B007 (used after the loop)
        lines = textwrap.wrap(info.title, width)
        if len(lines) <= 2:
            break
    if len(lines) > 2:
        lines = textwrap.wrap(info.title, width, max_lines=3, placeholder=" …")
    step = int(size * 1.15)
    y = BAR_Y - 70 - step * len(lines)
    for line in lines:
        d.text((BAR_X + 2, y + 3), line, font=_font(size, "bold"), fill=(0, 0, 0, 140))
        d.text((BAR_X, y), line, font=_font(size, "bold"), fill=INK)
        y += step
    d.text((BAR_X, BAR_Y - 54), _facts(info), font=_font(30), fill=(214, 224, 235, 255))
    right = W - BAR_X
    d.text((right, BAR_Y - 46), "WPM", font=_font(30, "bold"), fill=(214, 224, 235, 255),
           anchor="rs")  # fmt: skip
    d.text((right - 80, BAR_Y - 40), f"{info.wpm:g}", font=_font(110, "bold"), fill=ACCENT,
           anchor="rs")  # fmt: skip
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return out


def _escape_path(p: Path) -> str:
    """Path for an ffmpeg filter option: forward slashes, colons escaped."""
    return p.as_posix().replace(":", r"\:")


def _picture(path: Path) -> list[str]:
    """A picture as an ffmpeg input, by its exact name: otherwise a "%d" anywhere in its path
    (a folder "50%done") means a numbered series, and nothing is found."""
    return ["-f", "image2", "-pattern_type", "none", "-i", str(path)]


def _segments(scenes: list[tuple[Path, float]], intro_s: float, total: float):
    """(picture, seconds on screen) covering the whole file; the first picture also covers the
    introduction."""
    starts = [0.0] + [intro_s + s for _, s in scenes[1:]]
    ends = starts[1:] + [total]
    out = [(img, max(0.5, e - s)) for (img, _), s, e in zip(scenes, starts, ends, strict=True)]
    return out


def make_video(take_dir: Path, out: Path | None = None, title: str | None = None,
               ai_written: bool | None = None, log=print, scenes=None,
               retry: bool = True) -> Path:  # fmt: skip
    """``ai_written`` None = detect from the take's script.json (generated scripts).
    ``scenes`` [(picture, start_s)], None = use the take's illustrations if it has them
    ([] = a title card even if it has them). ``retry``: a failed ffmpeg run is tried again."""
    import imageio_ffmpeg

    take_dir = Path(take_dir)
    files = TakeFiles(take_dir)
    info = take_info(take_dir, title)
    if ai_written is not None:
        info.ai_written = ai_written
    out = Path(out or files.video)
    out.parent.mkdir(parents=True, exist_ok=True)
    if scenes is None:
        from steno_dictation.illustrate import scenes_for_video

        scenes = scenes_for_video(take_dir)
    audio = files.audio
    total, intro = info.duration_s, info.intro_s
    inputs, graph = [], []
    if scenes:
        segs = _segments(scenes, intro, total)
        for i, (img, dur) in enumerate(segs):
            last = i == len(segs) - 1
            frames = max(2, round((dur + (0 if last else XFADE_S)) * FPS))
            inputs += _picture(img)
            graph.append(  # a slow, steady zoom toward the center (Ken Burns)
                f"[{i}:v]scale=2880:-2,zoompan=z='1+{ZOOM}*on/{frames}':d={frames}:"
                f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={W}x{H}:fps={FPS},"
                f"setsar=1,format=yuv420p[s{i}]"
            )
        last, offset = "[s0]", 0.0
        for i in range(1, len(segs)):
            offset += segs[i - 1][1]
            graph.append(f"{last}[s{i}]xfade=transition=fade:duration={XFADE_S}:"
                         f"offset={offset:.3f}[x{i}]")  # fmt: skip
            last = f"[x{i}]"
        overlay = draw_overlay(info, files.overlay)
        n = len(segs)
        inputs += _picture(overlay)
        graph.append(f"{last}[{n}:v]overlay=0:0,format=yuv420p[base]")
        audio_index = n + 1
    else:
        card = draw_card(info, files.card)
        inputs += ["-loop", "1", "-framerate", str(FPS), *_picture(card)]
        graph.append("[0:v]format=yuv420p[base]")
        audio_index = 1
    inputs += ["-i", str(audio)]
    # progress bar: a track, filled from the left as the dictation plays (not the intro)
    span = max(0.1, total - intro)
    graph += [
        f"color=c=0x24364c:s={BAR_W}x{BAR_H}:r={FPS}:d={total:.3f}[track]",
        f"color=c=0xe0a526:s={BAR_W}x{BAR_H}:r={FPS}:d={total:.3f}[fill]",
        f"[track][fill]overlay=x='-w+w*clip((t-{intro:.3f})/{span:.3f},0,1)':y=0[bar]",
        f"[base][bar]overlay=x={BAR_X}:y={BAR_Y}:shortest=1[v1]",
    ]
    font = find_font("bold")
    if font:
        ff = f"fontfile='{_escape_path(font)}'"
        total_txt = rf"{int(span // 60):02d}\:{int(span % 60):02d}"
        at = f"max(0,floor(t-{intro:.3f}))"  # not gmtime's %M:%S: that starts over after an hour
        timer = (f"[v1]drawtext={ff}:fontsize=36:fontcolor=0xd6e0eb:x={W - BAR_X}-tw:"
                 f"y={BAR_Y + 26}:enable='gte(t,{intro:.3f})':"
                 rf"text='%{{eif\:floor({at}/60)\:d\:2}}\:%{{eif\:mod({at},60)\:d\:2}}"
                 rf" / {total_txt}'")  # fmt: skip
        if intro > 0.5:  # countdown while the speakers introduce themselves
            timer += "[v2]"
            graph.append(timer)
            graph.append(
                f"[v2]drawtext={ff}:fontsize=40:fontcolor=0xe0a526:x={BAR_X}:y={BAR_Y + 26}:"
                f"enable='lt(t,{intro:.3f})':"
                rf"text='Meet the speakers.  Dictation begins in %{{eif\:ceil({intro:.3f}-t)\:d}}'"
                "[v]"
            )  # fmt: skip
        else:
            graph.append(timer + "[v]")
    else:
        graph[-1] = graph[-1].replace("[v1]", "[v]")
    cmd = [
        imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error", *inputs,
        "-filter_complex", ";".join(graph), "-map", "[v]", "-map", f"{audio_index}:a",
        "-c:v", "libx264", "-preset", "faster", "-crf", "24", "-r", str(FPS),
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
        "-t", f"{total:.3f}", "-movflags", "+faststart",
    ]  # fmt: skip
    kind = f"{len(scenes)} illustrations" if scenes else "title card"
    log(f"video: {out} ({_fmt(total)}, {info.category}, {info.wpm:g} WPM, {kind})")
    from steno_dictation.fileio import atomic_path
    from steno_dictation.pipeline.export import FFMPEG_TRIES, run_ffmpeg

    with atomic_path(out) as tmp:  # a stopped run never leaves half a video behind
        # tried once more if it fails; what ffmpeg said goes to the log and into the error
        run_ffmpeg([*cmd, str(tmp)], max(600.0, 6 * total), FFMPEG_TRIES if retry else 1)
    return out
