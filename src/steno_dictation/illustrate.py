"""Illustrations for take videos (requested 2026-10-22): one AI picture per scene, made on this
computer. The take is split into scenes of about ``SCENE_S`` seconds; the script writer (the
job's LLM) describes a calm, text-free picture for each, from that part of the script; the
image model (Z-Image-Turbo) draws them. Plans and pictures are kept in the take's
``pictures/`` folder (``illustrations.json``, ``scene_NN.png``; image names in the plan are
relative to it) and reused by later runs.

GPU order (models one at a time): LLM writes all descriptions, unload; image model draws all
pictures, unload.
"""

import json
from pathlib import Path

from steno_dictation.fileio import atomic_write_text
from steno_dictation.layout import Take

SCENE_S = 45.0
MAX_SCENES = 12
WIDTH, HEIGHT = 1344, 768  # 16:9, multiples of 16
STYLE = (
    "Editorial illustration, soft painterly style, muted natural colors, gentle cinematic "
    "light, calm mood, 16:9 composition. No text, no letters, no words, no captions, no signs, "
    "no logos, no watermark."
)
KINDS = {"qa": "courtroom testimony transcript", "jury_charge": "judge's jury instructions",
         "literary": "piece of writing read aloud"}  # fmt: skip
SCHEMA = {
    "type": "object",
    "properties": {"scenes": {"type": "array", "items": {"type": "string"}}},
    "required": ["scenes"],
}
SYSTEM = """\
You describe pictures for an illustrator. Each description is one or two plain sentences (at
most 60 words) about what the picture shows: the setting, the people as ordinary adults (no
real or famous people), objects, light, and mood. Never ask for written text, signs, numbers,
or logos in the picture. Keep it suitable for a classroom: no gore or graphic violence. Keep
places and people consistent from scene to scene.
For testimony, picture the events, places, and objects being described (the scene of the
incident, the weather, the vehicles or documents involved), not people talking in a
courtroom: at most the first scene may show the courtroom."""
REQUEST = """\
This is a {kind}: "{caption}". It is split into {n} consecutive scenes below. Write one picture
description per scene, in order, that fits what happens in that part.

{scenes}

Reply as JSON: {{"scenes": [...]}} with exactly {n} descriptions."""


def scene_segments(take_dir: Path) -> list[dict]:
    """Consecutive scenes (start_s, end_s, text) covering the dictation, from timeline.json.
    Times are from the start of the dictation (after any introduction)."""
    tl = json.loads(Take(take_dir).timeline.read_text(encoding="utf-8"))
    utts = tl["utterances"]
    end = utts[-1]["end_s"]
    n = max(1, min(MAX_SCENES, round(end / SCENE_S)))
    out = []
    for k in range(n):
        lo, hi = end * k / n, end * (k + 1) / n
        text = " ".join(u["text"] for u in utts if lo <= u["start_s"] < hi)
        out.append({"start_s": 0.0 if k == 0 else round(lo, 2), "end_s": round(hi, 2),
                    "text": text[:1500]})  # fmt: skip
    return out


def _current(take_dir: Path) -> dict | None:
    """The take's illustration plan if it fits the take as it is now: the same scenes, each
    with the same lines (its times updated from the timeline). A recording made again from
    another script, or with a timeline that groups the lines differently (other voices,
    seed, or WPM), needs new pictures (2026-11-11: they were kept when render.json was gone,
    and a new timeline kept the old scene times)."""
    files = Take(take_dir)
    try:
        plan = json.loads(files.illustrations.read_text(encoding="utf-8"))
        segs = scene_segments(take_dir)
    except (OSError, ValueError, KeyError, IndexError):
        return None
    scenes = plan.get("scenes") if isinstance(plan, dict) else None
    if (
        not isinstance(scenes, list)
        or len(scenes) != len(segs)
        or not all(
            isinstance(s, dict) and s.get("text") == g["text"]
            for s, g in zip(scenes, segs, strict=True)
        )
    ):
        return None
    for s, g in zip(scenes, segs, strict=True):
        s["start_s"], s["end_s"] = g["start_s"], g["end_s"]
    return plan


def _done(take_dir: Path) -> dict | None:
    """A finished illustration plan for this take, if it fits the take and every picture
    exists."""
    plan = _current(take_dir)
    if plan is None:
        return None
    pictures = Take(take_dir).pictures
    scenes = plan["scenes"]
    if scenes and all((pictures / s.get("image", "")).is_file() for s in scenes):
        return plan
    return None


def _forget(files: Take) -> None:
    """Remove a plan and pictures that don't fit the take any more."""
    files.illustrations.unlink(missing_ok=True)
    for png in files.pictures.glob("scene_*.png"):
        png.unlink(missing_ok=True)


def describe_scenes(take_dirs: list[Path], llm, seed: int, log=print, progress=None) -> dict:
    """Write picture descriptions for takes that need them. Returns {take_dir: plan}. One that
    still fits is kept, whether or not its pictures are drawn: the person may have edited it, and
    the pictures drawn before a Stop are from it."""
    from steno_dictation.generate.script_gen import ScriptGenerator

    gen = ScriptGenerator(llm, log=log)
    plans = {}
    for i, take_dir in enumerate(take_dirs):
        take_dir, files = Path(take_dir), Take(take_dir)
        if _current(take_dir) is not None:
            continue
        _forget(files)  # pictures of another script or timeline
        meta = json.loads(files.meta.read_text(encoding="utf-8")) if files.meta.exists() else {}
        segs = scene_segments(take_dir)
        scenes_text = "\n\n".join(f"<scene {k + 1}>\n{s['text']}\n</scene {k + 1}>"
                                  for k, s in enumerate(segs))  # fmt: skip
        user = REQUEST.format(kind=KINDS.get(meta.get("category", ""), "dictation practice text"),
                              caption=meta.get("caption") or take_dir.name, n=len(segs),
                              scenes=scenes_text)  # fmt: skip
        data = gen._json(SYSTEM, user, SCHEMA, seed + i, max_tokens=300 * len(segs) + 512,
                         temperature=0.7)  # fmt: skip
        found = [str(x).strip() for x in data["scenes"] if str(x).strip()]
        descriptions = (found + [found[-1] if found else meta.get("caption", "a courtroom")]
                        * len(segs))[: len(segs)]  # fmt: skip
        for k, s in enumerate(segs):
            s["prompt"] = descriptions[k]
            s["image"] = f"scene_{k + 1:02d}.png"
        plans[take_dir] = {"style": STYLE, "scenes": segs}
        files.pictures.mkdir(parents=True, exist_ok=True)
        atomic_write_text(files.illustrations, json.dumps(plans[take_dir], indent=2))
        log(f"[{take_dir.name}] {len(segs)} scene descriptions")
        if progress:
            progress((i + 1) / len(take_dirs))
    return plans


def draw_scenes(take_dirs: list[Path], images, seed: int, log=print, progress=None) -> int:
    """Draw every missing picture of the takes' plans. Returns how many were drawn."""
    todo = []
    for take_dir in take_dirs:
        files = Take(take_dir)
        plan = _current(take_dir)
        if plan is None:  # none, or one for another script or timeline: described first
            continue
        for k, s in enumerate(plan["scenes"]):
            out = files.pictures / s["image"]
            if not out.is_file():
                todo.append({"prompt": f"{s['prompt']} {plan.get('style', STYLE)}",
                             "out": str(out), "width": WIDTH, "height": HEIGHT,
                             "seed": seed + k})  # fmt: skip
    if todo:  # all the prompts first: then the text encoder can leave memory before any drawing
        images.prepare([item["prompt"] for item in todo])
    for i, item in enumerate(todo):  # one at a time: progress, and a Stop loses one picture
        images.generate([item])
        if progress:
            progress((i + 1) / len(todo))
    if todo:
        log(f"illustrations: {len(todo)} picture(s) drawn")
    return len(todo)


def scenes_for_video(take_dir: Path) -> list[tuple[Path, float]] | None:
    """(picture, start_s from the dictation start) for the video, or None."""
    plan = _done(take_dir)
    if not plan:
        return None
    pictures = Take(take_dir).pictures
    return [(pictures / s["image"], float(s["start_s"])) for s in plan["scenes"]]
