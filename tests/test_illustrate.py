"""Video illustrations: scenes from the timeline, one description per scene, pictures drawn once."""

import json
from pathlib import Path

import pytest

from steno_dictation import illustrate
from steno_dictation.layout import Take
from steno_dictation.llm import ChatResult


def _take(folder: Path, n_utts: int, step: float = 10.0, meta: dict | None = None) -> Path:
    """A take with ``n_utts`` utterances ``step`` seconds apart, each filling its slot."""
    files = Take(folder)
    files.details.mkdir(parents=True)
    utts = [{"speaker": "A" if i % 2 else "MR. X", "text": f"line {i}", "start_s": i * step,
             "end_s": (i + 1) * step} for i in range(n_utts)]  # fmt: skip
    files.timeline.write_text(json.dumps({"utterances": utts}), encoding="utf-8")
    if meta is not None:
        files.meta.write_text(json.dumps(meta), encoding="utf-8")
    return folder


class LLM:
    """Replies with ``scenes`` and records every request."""

    name, model, local = "fake", "fake", True

    def __init__(self, scenes):
        self.scenes = scenes
        self.prompts = []

    def chat(self, messages, *, schema=None, **kw):
        self.prompts.append(messages[-1]["content"])
        return ChatResult(json.dumps({"scenes": self.scenes}), "fake")


def _lines(a: int, b: int) -> str:
    return " ".join(f"line {i}" for i in range(a, b))


def test_scenes_are_consecutive_and_hold_every_line_once(tmp_path):
    # 100 s: two scenes; the line starting exactly at 50 s belongs to the second only
    segs = illustrate.scene_segments(_take(tmp_path / "a", 10))
    assert segs == [
        {"start_s": 0.0, "end_s": 50.0, "text": _lines(0, 5)},
        {"start_s": 50.0, "end_s": 100.0, "text": _lines(5, 10)},
    ]
    segs = illustrate.scene_segments(_take(tmp_path / "b", 14))  # 140 s: three scenes
    assert [s["text"] for s in segs] == [_lines(0, 5), _lines(5, 10), _lines(10, 14)]
    assert segs[0]["start_s"] == 0.0 and segs[-1]["end_s"] == 140.0
    assert all(a["end_s"] == b["start_s"] for a, b in zip(segs, segs[1:], strict=False))
    assert 46.0 < segs[0]["end_s"] < 47.0


def test_scene_count_follows_the_length(tmp_path):
    assert len(illustrate.scene_segments(_take(tmp_path / "short", 2))) == 1  # 20 s
    assert len(illustrate.scene_segments(_take(tmp_path / "70s", 7))) == 2  # about 45 s each


def test_the_request_names_the_kind_caption_and_numbered_scenes(tmp_path):
    take = _take(tmp_path / "t", 10, meta={"caption": "State v. Doe", "category": "qa"})
    llm = LLM(["a courtroom", "a warehouse"])
    illustrate.describe_scenes([take], llm, seed=1, log=lambda s: 0)
    (prompt,) = llm.prompts
    assert 'This is a courtroom testimony transcript: "State v. Doe".' in prompt
    assert f"<scene 1>\n{_lines(0, 5)}\n</scene 1>" in prompt
    assert f"<scene 2>\n{_lines(5, 10)}\n</scene 2>" in prompt
    assert "exactly 2 descriptions" in prompt


def test_a_take_without_its_script_details_is_named_by_its_folder(tmp_path):
    bare = _take(tmp_path / "my take", 10)  # a take made before metadata was saved
    llm = LLM(["a", "b"])
    illustrate.describe_scenes([bare], llm, seed=1, log=lambda s: 0)
    assert 'This is a dictation practice text: "my take".' in llm.prompts[0]


def _prompts(take: Path) -> list[str]:
    plan = json.loads(Take(take).illustrations.read_text(encoding="utf-8"))
    return [s["prompt"] for s in plan["scenes"]]


def test_missing_descriptions_repeat_the_last_one_or_use_the_caption(tmp_path):
    meta = {"caption": "State v. Doe", "category": "qa"}
    for name, reply, want in [
        ("one", ["a courtroom"], ["a courtroom"] * 3),
        ("two", ["a courtroom", "a warehouse"], ["a courtroom", "a warehouse", "a warehouse"]),
        ("none", ["  "], ["State v. Doe"] * 3),
    ]:
        take = _take(tmp_path / name, 14, meta=meta)  # three scenes
        illustrate.describe_scenes([take], LLM(reply), seed=1, log=lambda s: 0)
        assert _prompts(take) == want, name


def test_finished_takes_are_skipped_and_the_rest_are_described(tmp_path):
    done = _take(tmp_path / "done", 10)
    files = Take(done)
    files.pictures.mkdir()
    for name in ("scene_01.png", "scene_02.png"):
        (files.pictures / name).write_bytes(b"png")
    plan = {"style": "s", "scenes": [{**s, "image": f"scene_{k + 1:02d}.png"} for k, s in
                                     enumerate(illustrate.scene_segments(done))]}  # fmt: skip
    files.illustrations.write_text(json.dumps(plan), encoding="utf-8")
    first, second = _take(tmp_path / "first", 10), _take(tmp_path / "second", 10)
    seen = []
    plans = illustrate.describe_scenes([first, done, second], LLM(["a", "b"]), seed=1,
                                       log=lambda s: 0, progress=seen.append)  # fmt: skip
    assert list(plans) == [first, second]
    assert seen == [1 / 3, 1.0]


def test_each_picture_gets_its_own_seed(tmp_path):
    take = _take(tmp_path / "t", 14)
    illustrate.describe_scenes([take], LLM(["a", "b", "c"]), seed=0, log=lambda s: 0)
    items = []

    class Images:
        def prepare(self, prompts):
            pass

        def generate(self, batch):
            items.extend(batch)
            for it in batch:
                Path(it["out"]).write_bytes(b"png")

    assert illustrate.draw_scenes([take], Images(), seed=0, log=lambda s: 0) == 3
    assert len({it["seed"] for it in items}) == 3


def test_every_prompt_is_encoded_before_any_drawing(tmp_path):
    """So the text encoder can leave memory first; nothing to draw, nothing to encode."""
    take = _take(tmp_path / "t", 14)
    illustrate.describe_scenes([take], LLM(["a", "b", "c"]), seed=0, log=lambda s: 0)
    calls = []

    class Images:
        def prepare(self, prompts):
            calls.append(("prepare", list(prompts)))

        def generate(self, batch):
            calls.append(("generate", batch[0]["prompt"]))
            Path(batch[0]["out"]).write_bytes(b"png")

    assert illustrate.draw_scenes([take], Images(), seed=0, log=lambda s: 0) == 3
    drawn = [c[1] for c in calls[1:]]
    assert calls[0] == ("prepare", drawn) and len(drawn) == 3
    assert all(c[0] == "generate" for c in calls[1:])
    calls.clear()
    assert illustrate.draw_scenes([take], Images(), seed=0, log=lambda s: 0) == 0
    assert calls == []


def test_without_an_nvidia_card_there_are_no_pictures(monkeypatch):
    from steno_dictation import imagegen
    from steno_dictation.service import system

    monkeypatch.setattr(system, "_nvml", lambda: None)
    assert "no NVIDIA" in imagegen.memory_problem()


@pytest.mark.parametrize("free_gb, problem", [(None, False), (24.0, False), (2.0, True)])
def test_memory_problem_says_when_the_card_is_too_full_to_draw(monkeypatch, free_gb, problem):
    """``None``: exactly ``MIN_FREE_GB`` free, which is enough."""
    import types

    from steno_dictation import imagegen
    from steno_dictation.service import system

    free = imagegen.MIN_FREE_GB if free_gb is None else free_gb
    card = types.SimpleNamespace(
        nvmlDeviceGetHandleByIndex=lambda i: i,
        nvmlDeviceGetMemoryInfo=lambda h: types.SimpleNamespace(free=free * system.GB),
    )
    monkeypatch.setattr(system, "_nvml", lambda: card)
    said = imagegen.memory_problem()
    assert (said is not None) is problem
    assert said is None or f"{free:.1f} GB" in said


def test_a_card_whose_memory_cant_be_read_is_worth_trying(monkeypatch):
    """A failure only costs a title card."""
    import types

    from steno_dictation import imagegen
    from steno_dictation.service import system

    def unreadable(i):
        raise RuntimeError("no reading")

    broken = types.SimpleNamespace(nvmlDeviceGetHandleByIndex=unreadable)
    monkeypatch.setattr(system, "_nvml", lambda: broken)
    assert imagegen.memory_problem() is None
    assert system.free_vram_gb() is None


def test_pictures_need_the_engine_and_a_finished_download_of_the_whole_model(tmp_path, monkeypatch):
    """A cancelled download leaves some shards, or all of them with the install unfinished."""
    from steno_dictation import imagegen
    from steno_dictation.service import installer

    monkeypatch.setenv("HF_HOME", str(tmp_path))
    state = {"engine": False, "finished": True}
    monkeypatch.setattr(installer, "engine_ready", lambda e: state["engine"])
    monkeypatch.setattr(installer, "model_downloaded", lambda e: state["finished"])
    shards = imagegen.model_dir() / "snapshots" / "abc" / "transformer"
    shards.mkdir(parents=True)

    def with_shards(n):
        for i in range(n):
            (shards / f"part-{i}.safetensors").write_bytes(b"")
        return imagegen.availability()

    ready, why = imagegen.availability()
    assert not ready and "isn't installed" in why
    state["engine"] = True
    assert "isn't downloaded" in imagegen.availability()[1]
    ready, why = with_shards(2)
    assert not ready and "isn't downloaded" in why
    assert with_shards(3) == (True, "")
    assert with_shards(4) == (True, "")
    state["finished"] = False
    ready, why = imagegen.availability()
    assert not ready and "about 33 GB" in why


class _Images:
    def __init__(self):
        self.drawn = []

    def prepare(self, prompts):
        pass

    def generate(self, batch):
        for it in batch:
            self.drawn.append(Path(it["out"]).name)
            Path(it["out"]).write_bytes(b"png of " + it["prompt"].encode())


def test_pictures_of_an_earlier_timeline_are_never_reused(tmp_path):
    """2026-11-11 review: pictures were cleared only when render.json said the text changed.
    A stopped run that removed render.json, or a new timeline (voices, seed, WPM), kept the
    old pictures and their scene times."""
    take = _take(tmp_path / "t", 14)  # three scenes: lines 0-4, 5-9, 10-13
    illustrate.describe_scenes([take], LLM(["a", "b", "c"]), seed=0, log=lambda s: 0)
    images = _Images()
    assert illustrate.draw_scenes([take], images, seed=0, log=lambda s: 0) == 3
    assert [s for _, s in illustrate.scenes_for_video(take)] == [0.0, 46.67, 93.33]

    _take_again(take, 14, step=9.0)  # the same lines, said faster: same scenes, new times
    assert [s for _, s in illustrate.scenes_for_video(take)] == [0.0, 42.0, 84.0]
    llm = LLM(["x"])
    assert illustrate.describe_scenes([take], llm, seed=0, log=lambda s: 0) == {}
    assert llm.prompts == []  # nothing to describe again or draw

    _take_again(take, 8)  # a different script: two scenes, other lines
    assert illustrate.scenes_for_video(take) is None  # not the old pictures
    illustrate.describe_scenes([take], LLM(["d", "e"]), seed=0, log=lambda s: 0)
    assert sorted(p.name for p in Take(take).pictures.glob("*.png")) == []  # old ones gone
    images.drawn.clear()
    assert illustrate.draw_scenes([take], images, seed=0, log=lambda s: 0) == 2
    assert len(illustrate.scenes_for_video(take)) == 2


def test_pictures_are_asked_for_without_text_at_the_videos_size(tmp_path):
    take = _take(tmp_path / "t", 10)
    illustrate.describe_scenes([take], LLM(["a courtroom", "a warehouse"]), seed=1,
                               log=lambda s: 0)  # fmt: skip
    items = []

    class Images(_Images):
        def generate(self, batch):
            items.extend(batch)
            super().generate(batch)

    assert illustrate.draw_scenes([take], Images(), seed=1, log=lambda s: 0) == 2
    assert [it["prompt"] for it in items] == [f"{s} {illustrate.STYLE}"
                                              for s in ("a courtroom", "a warehouse")]  # fmt: skip
    assert "No text" in illustrate.STYLE
    assert {(it["width"], it["height"]) for it in items} == {(illustrate.WIDTH, illustrate.HEIGHT)}


def test_the_video_gets_each_drawn_picture_with_its_scenes_start(tmp_path):
    take = _take(tmp_path / "t", 10)
    illustrate.describe_scenes([take], LLM(["a", "b"]), seed=1, log=lambda s: 0)
    illustrate.draw_scenes([take], _Images(), seed=1, log=lambda s: 0)
    scenes = illustrate.scenes_for_video(take)
    assert [(p.name, s) for p, s in scenes] == [("scene_01.png", 0.0), ("scene_02.png", 50.0)]
    assert all(p.parent == Take(take).pictures and p.is_file() for p, _ in scenes)


def test_a_broken_picture_plan_is_described_again(tmp_path):
    take = _take(tmp_path / "t", 10)
    files = Take(take)
    files.pictures.mkdir()
    files.illustrations.write_text("{half a plan", encoding="utf-8")  # a stopped run
    assert illustrate.scenes_for_video(take) is None
    seen = []
    plans = illustrate.describe_scenes([take], LLM(["a", "b"]), seed=1, log=lambda s: 0,
                                       progress=seen.append)  # fmt: skip
    assert list(plans) == [take] and seen == [1.0]
    assert _prompts(take) == ["a", "b"]


def test_a_plan_without_its_pictures_is_not_used_for_the_video(tmp_path):
    take = _take(tmp_path / "t", 10)
    illustrate.describe_scenes([take], LLM(["a", "b"]), seed=1, log=lambda s: 0)
    assert illustrate.scenes_for_video(take) is None  # planned, but nothing drawn yet


def test_takes_without_a_plan_are_skipped_when_drawing(tmp_path):
    take, untouched = _take(tmp_path / "t", 10), _take(tmp_path / "no-plan", 2)
    illustrate.describe_scenes([take], LLM(["a", "b"]), seed=1, log=lambda s: 0)
    seen = []
    assert illustrate.draw_scenes([untouched, take], _Images(), 1, lambda s: 0, seen.append) == 2
    assert seen == [0.5, 1.0] and not Take(untouched).pictures.exists()


def _take_again(folder: Path, n_utts: int, step: float = 10.0) -> None:
    """The take made again: a new timeline.json, its pictures folder left as it was."""
    files = Take(folder)
    utts = [{"speaker": "A" if i % 2 else "MR. X", "text": f"line {i}" if n_utts > 10 else
             f"other {i}", "start_s": i * step, "end_s": (i + 1) * step}
            for i in range(n_utts)]  # fmt: skip
    files.timeline.write_text(json.dumps({"utterances": utts}), encoding="utf-8")


def test_a_plan_whose_pictures_arent_all_drawn_is_kept(tmp_path):
    """2026-12-31: after a Stop, or an edit of the descriptions, they were written anew and the
    pictures already drawn kept: half of them showed other people and places."""
    take = _take(tmp_path / "t", 14)
    illustrate.describe_scenes([take], LLM(["a", "b", "c"]), seed=0, log=lambda s: 0)
    plan = Take(take).illustrations
    plan.write_text(plan.read_text(encoding="utf-8").replace('"b"', '"mine"'), encoding="utf-8")
    (Take(take).pictures / "scene_01.png").write_bytes(b"PNG")
    llm = LLM(["x", "y", "z"])
    assert illustrate.describe_scenes([take], llm, seed=0, log=lambda s: 0) == {}
    assert llm.prompts == [] and '"mine"' in plan.read_text(encoding="utf-8")


def test_an_engine_started_again_gets_every_prompt_left(monkeypatch):
    """Not one at a time: each would load the big text encoder again, beside the painter."""
    from steno_dictation import imagegen

    sent = []
    monkeypatch.setattr(imagegen, "EngineWorker", lambda name: None)
    monkeypatch.setattr(imagegen, "call_retrying", lambda w, op, n, **kw: sent.append((op, kw)))
    images = imagegen.ImageGenerator()
    images.prepare(["a", "b", "c"])
    for p in "ab":
        images.generate([{"prompt": p}])
    assert [kw["prompts"] for _, kw in sent] == [["a", "b", "c"], ["a", "b", "c"], ["b", "c"]]


@pytest.mark.parametrize("change", [
    lambda s: s + [{"text": "line 99", "image": "scene_01.png"}],  # a scene too many
    lambda s: s[:1],
    lambda s: [s[0], "not a scene"],
    lambda s: [s[0], {**s[1], "text": "aaa"}],
    lambda s: [s[0], {**s[1], "text": "zzz"}],
], ids=["one more", "one less", "damaged", "other text", "other text, later"])  # fmt: skip
def test_a_plan_that_doesnt_fit_the_recording_is_described_again(tmp_path, change):
    """The video would show the wrong scene's picture, or stop on a damaged plan."""
    take = _take(tmp_path / "t", 10)
    illustrate.describe_scenes([take], LLM(["a", "b"]), seed=1, log=lambda s: 0)
    illustrate.draw_scenes([take], _Images(), seed=1, log=lambda s: 0)
    plan_file = Take(take).illustrations
    plan = json.loads(plan_file.read_text(encoding="utf-8"))
    plan["scenes"] = change(plan["scenes"])
    plan_file.write_text(json.dumps(plan), encoding="utf-8")
    assert illustrate.scenes_for_video(take) is None
    illustrate.describe_scenes([take], LLM(["c", "d"]), seed=1, log=lambda s: 0)
    assert _prompts(take) == ["c", "d"]
