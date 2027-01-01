"""Small shared modules, from the 2026-12-31 mutation sweep: starting the app, and what an error
says when Windows speaks another language."""

import ctypes

import pytest

from steno_dictation import launch
from steno_dictation.errors import explain


@pytest.mark.parametrize("windll", ["missing", "failing"])
def test_a_start_up_message_goes_to_the_terminal_when_there_is_no_message_box(
    monkeypatch, capsys, windll
):
    class Failing:
        def __getattr__(self, name):
            raise OSError("no desktop")

    if windll == "missing":  # not Windows
        monkeypatch.delattr(ctypes, "windll", raising=False)
    else:
        monkeypatch.setattr(ctypes, "windll", Failing(), raising=False)
    launch._show("Run its Setup again to repair it.")
    assert "Run its Setup again" in capsys.readouterr().err
    monkeypatch.setattr(launch.sys, "stderr", None)  # the installed app has no console
    launch._show("Run its Setup again to repair it.")  # nowhere to say it: no second failure


@pytest.mark.parametrize("winerror", [126, 1114])
def test_a_library_that_wont_load_is_known_by_its_number_in_any_language(winerror):
    """Windows' own text is in the person's language; the number isn't."""
    e = OSError(22, "No se puede encontrar el módulo especificado")
    e.winerror = winerror
    assert explain(e).kind == "library"
    assert explain(OSError(22, "Otro problema")).kind != "library"


def test_a_stop_without_a_start_doesnt_let_the_next_run_sleep(monkeypatch):
    """Work that ends twice (a Stop, then the run's own end) leaves the count at none held."""
    import threading

    from steno_dictation import awake

    asked = []
    monkeypatch.setattr(awake, "_set_state", lambda flags: asked.append(bool(flags & 1)))

    def work():  # a thread of its own: the count is kept for each
        awake.stop()
        assert asked == []
        awake.start()
        assert asked == [True]
        awake.stop()
        awake.stop()
        with awake.awake():
            pass

    failed = []
    t = threading.Thread(target=lambda: failed.append(_error(work)))
    t.start()
    t.join(10)
    assert failed == [None] and asked == [True, False, True, False]


def _error(work):
    try:
        work()
    except BaseException as e:  # noqa: BLE001 - told to the test's own thread
        return e
    return None


@pytest.mark.parametrize("works", [True, False])
def test_the_app_knows_whether_windows_checks_certificates(monkeypatch, works):
    import sys
    import types

    from steno_dictation._tls import use_windows_certificates

    def inject():
        if not works:
            raise RuntimeError("no such thing here")

    fake = types.SimpleNamespace(inject_into_ssl=inject)
    monkeypatch.setitem(sys.modules, "truststore", fake)
    assert use_windows_certificates() is works
