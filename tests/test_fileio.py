import pytest

from steno_dictation.fileio import atomic_path, atomic_write_text


def test_atomic_write_replaces_whole_file_or_nothing(tmp_path):
    dest = tmp_path / "d" / "script.txt"
    atomic_write_text(dest, "first")
    with pytest.raises(RuntimeError), atomic_path(dest) as tmp:
        tmp.write_text("half a scri", encoding="utf-8")
        raise RuntimeError("killed mid-write")
    assert dest.read_text(encoding="utf-8") == "first"  # untouched
    assert [p.name for p in dest.parent.iterdir()] == ["script.txt"]  # no temp left
    atomic_write_text(dest, "second")
    assert dest.read_text(encoding="utf-8") == "second"


def test_temp_keeps_the_suffix_for_format_sniffing_writers(tmp_path):
    with atomic_path(tmp_path / "ref_x1.200.wav") as tmp:
        assert tmp.suffix == ".wav" and tmp.parent == tmp_path
        tmp.write_bytes(b"x")
    assert (tmp_path / "ref_x1.200.wav").read_bytes() == b"x"


# from the 2026-11-11 sweep (was in test_gui_sweep.py)
def test_the_atomic_replace_waits_out_a_brief_lock(tmp_path, monkeypatch):
    import steno_dictation.fileio as fileio

    tries = []
    real = fileio.os.replace

    def flaky(src, dest):
        tries.append(1)
        if len(tries) < 3:
            raise PermissionError(32, "in use by another process")
        real(src, dest)

    monkeypatch.setattr(fileio.os, "replace", flaky)
    monkeypatch.setattr(fileio, "REPLACE_WAITS_S", (0, 0, 0))
    fileio.atomic_write_text(tmp_path / "a.txt", "hi")
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "hi" and len(tries) == 3
    monkeypatch.setattr(fileio.os, "replace", lambda s, d: (_ for _ in ()).throw(
        PermissionError(5, "Access is denied")))  # fmt: skip
    with pytest.raises(PermissionError):
        fileio.atomic_write_text(tmp_path / "b.txt", "hi")
    assert not list(tmp_path.glob(".b.*"))  # the temp file is cleaned up
