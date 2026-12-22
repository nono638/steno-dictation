"""The voice library: committed voices load, and reference clips are time-compressed and cached
(atomically: a stopped run must never leave a truncated clip that later runs reuse)."""

import json
import os

import numpy as np
import pytest
import soundfile as sf

import steno_dictation.voicelib as vl

SR = 24000


@pytest.fixture
def lib(tmp_path, monkeypatch):
    """A one-voice library (stereo reference, optional fields left out) and a cache in tmp."""
    root = tmp_path / "voices"
    d = root / "tester"
    d.mkdir(parents=True)
    t = np.arange(2 * SR) / SR
    stereo = np.stack([0.3 * np.sin(2 * np.pi * 220 * t), 0.3 * np.sin(2 * np.pi * 330 * t)], 1)
    sf.write(d / "ref.flac", stereo.astype(np.float32), SR)
    (d / "voice.json").write_text(json.dumps({
        "id": "tester", "name": "Tester", "gender": "male", "accent": "General American",
        "description": "a test voice", "ref_text": "Hello there."}), encoding="utf-8")  # fmt: skip
    monkeypatch.setattr(vl, "LIBRARY_DIR", root)
    monkeypatch.setattr(vl, "CACHE_DIR", tmp_path / "cache")
    vl.library.cache_clear()
    yield root
    vl.library.cache_clear()


def test_committed_voices_are_complete_and_cover_the_cast():
    from steno_dictation import jobs
    from steno_dictation.tts.clone import COURT_CAST, COURT_SPARES

    lib = vl.library()
    for v in lib.values():
        assert v.path.is_file(), v.id
        assert v.gender in ("male", "female") and v.ref_text.strip(), v.id
    cast = {*COURT_CAST.values(), *COURT_SPARES, *jobs._CLONE_ROLE_VOICES.values(),
            *jobs._MALE_SPARES, *jobs._FEMALE_SPARES,
            *(x for pool in jobs._WITNESSES.values() for x in pool)}  # fmt: skip
    assert cast <= set(lib)
    assert all(lib[x].gender == "male" for x in jobs._MALE_SPARES + jobs._WITNESSES["male"])
    assert all(lib[x].gender == "female" for x in jobs._FEMALE_SPARES + jobs._WITNESSES["female"])


def test_optional_fields_have_defaults(lib):
    v = vl.get_voice("tester")
    assert v.role == "any" and v.natural_wpm == {} and v.reviewed is False
    assert v.path == lib / "tester" / "ref.flac"


def test_unknown_voice_names_the_known_ones(lib):
    with pytest.raises(KeyError, match="unknown voice 'nobody'. Known: tester"):
        vl.get_voice("nobody")


def test_reference_is_compressed_to_mono_in_the_cache(lib):
    v = vl.get_voice("tester")
    fast = vl.reference_audio(v, 1.25)
    audio, sr = sf.read(fast, dtype="float32")
    assert sr == SR and audio.ndim == 1
    assert len(audio) / (2 * SR) == pytest.approx(1 / 1.25, rel=0.02)
    assert fast.parent == vl.CACHE_DIR / "voices" / "tester"


@pytest.fixture
def no_stretch(monkeypatch):
    """After this, making a clip again fails: only cached clips can be returned."""
    import steno_dictation.pipeline.mix as mix

    def refuse(*a):
        raise AssertionError("a cached clip is reused, not made again")

    def apply():
        monkeypatch.setattr(mix, "time_stretch", refuse)

    return apply


def test_each_speed_to_three_places_has_its_own_cached_clip(lib, no_stretch):
    v = vl.get_voice("tester")
    fast = vl.reference_audio(v, 1.25)
    assert vl.reference_audio(v, 1.0) != fast
    assert vl.reference_audio(v, 1.252) != fast  # the pacer's speeds differ by 0.001s
    no_stretch()
    assert vl.reference_audio(v, 1.2501) == fast  # speeds round to 3 places


def test_clips_of_a_redesigned_voice_are_made_again(lib, no_stretch):
    v = vl.get_voice("tester")
    fast = vl.reference_audio(v, 1.25)
    no_stretch()
    newer = fast.stat().st_mtime + 10
    os.utime(v.path, (newer, newer))  # the reference is newer than its clips
    with pytest.raises(AssertionError, match="made again"):
        vl.reference_audio(v, 1.25)


def test_a_failed_write_leaves_no_cached_clip(lib, monkeypatch):
    from pathlib import Path

    def killed(path, *a, **k):
        Path(path).write_bytes(b"RIFF half a clip")
        raise KeyboardInterrupt  # a Stop in the middle of writing the clip

    monkeypatch.setattr(sf, "write", killed)
    v = vl.get_voice("tester")
    with pytest.raises(KeyboardInterrupt):
        vl.reference_audio(v, 1.4)
    folder = vl.CACHE_DIR / "voices" / "tester"
    assert not folder.exists() or list(folder.iterdir()) == []


def test_a_clip_held_open_by_another_process_is_used_as_is(lib, monkeypatch):
    import contextlib

    import steno_dictation.fileio as fileio

    v = vl.get_voice("tester")

    @contextlib.contextmanager
    def locked(dest):
        raise PermissionError("in use")
        yield  # pragma: no cover

    monkeypatch.setattr(fileio, "atomic_path", locked)
    with pytest.raises(PermissionError):  # nothing on disk to fall back on
        vl.reference_audio(v, 1.1)
    dest = vl.CACHE_DIR / "voices" / "tester" / "ref_x1.100.wav"
    dest.parent.mkdir(parents=True)
    dest.write_bytes(b"written by the other process")
    os.utime(dest, (0, 0))  # older than the reference, so it would be made again
    assert vl.reference_audio(v, 1.1) == dest


def test_set_natural_wpm_updates_voice_json_and_the_library(lib):
    assert vl.get_voice("tester").natural_wpm == {}
    vl.set_natural_wpm("tester", "qwen3tts", 212.345)
    vl.set_natural_wpm("tester", "chatterbox", 190.0)
    assert vl.get_voice("tester").natural_wpm == {"qwen3tts": 212.3, "chatterbox": 190.0}
    raw = (lib / "tester" / "voice.json").read_text(encoding="utf-8")
    assert json.loads(raw)["ref_text"] == "Hello there." and raw.endswith("}\n")


def test_a_mono_reference_is_compressed_as_is(lib):
    v = vl.get_voice("tester")
    t = np.arange(2 * SR) / SR
    sf.write(v.path, (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32), SR)
    audio, sr = sf.read(vl.reference_audio(v, 1.25), dtype="float32")
    assert audio.ndim == 1 and len(audio) / (2 * SR) == pytest.approx(1 / 1.25, rel=0.02)
