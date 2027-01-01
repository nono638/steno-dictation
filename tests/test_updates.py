"""Help → Check for updates: only the latest-release request, with GitHub faked."""

import importlib.metadata
import tomllib

import httpx
import pytest

import steno_dictation
from steno_dictation.service import report, updates


def _github(monkeypatch, response: httpx.Response):
    sent = []

    def fake_get(url, **kw):
        sent.append((url, kw))
        response.request = httpx.Request("GET", url)
        return response

    monkeypatch.setattr(httpx, "get", fake_get)
    return sent


def test_check_reads_the_latest_release(monkeypatch):
    monkeypatch.setattr(updates, "current_version", lambda: "0.9.0")
    page = "https://github.com/o/r/releases/tag/v0.10.0"
    sent = _github(monkeypatch, httpx.Response(200, json={"tag_name": "v0.10.0", "html_url": page}))
    u = updates.check("o/r", timeout=3)
    assert u == updates.Update("0.9.0", "v0.10.0", page)
    assert u.newer
    url, kw = sent[0]
    assert url == "https://api.github.com/repos/o/r/releases/latest"
    assert kw["timeout"] == 3 and set(kw) == {"timeout", "headers"}  # nothing else is sent


def test_check_with_a_sparse_answer_points_at_the_releases_page(monkeypatch):
    monkeypatch.setattr(updates, "current_version", lambda: "1.0.0")
    _github(monkeypatch, httpx.Response(200, json={}))
    u = updates.check("o/r")
    assert u.latest == "0" and u.url == "https://github.com/o/r/releases" and not u.newer


def test_check_raises_when_github_says_no(monkeypatch):
    _github(monkeypatch, httpx.Response(403, json={"message": "rate limit exceeded"}))
    with pytest.raises(httpx.HTTPStatusError):
        updates.check("o/r")


def test_no_release_yet_means_nothing_newer(monkeypatch):
    monkeypatch.setattr(updates, "current_version", lambda: "0.14.0")
    _github(monkeypatch, httpx.Response(404, json={"message": "Not Found"}))
    u = updates.check("o/r")
    assert (u.current, u.latest, u.newer) == ("0.14.0", "0.14.0", False)


def test_every_place_shows_the_version_in_pyproject(monkeypatch):
    """Not the installed package's metadata: that stayed at 0.13.0 in the main checkout when
    0.14.0 was raised in a worktree, so About and the update check were wrong (2026-12-24)."""
    monkeypatch.setattr(importlib.metadata, "version", lambda name: "0.0.1")
    text = (steno_dictation._paths.APP_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    expected = tomllib.loads(text)["project"]["version"]
    assert steno_dictation._read_version() == expected
    assert steno_dictation.__version__ == updates.current_version() == report._version() == expected


@pytest.mark.parametrize("pyproject", [
    None, "not toml [", '[project]\nname = "steno-worker"\nversion = "9.9.9"\n',
    '[project]\nname = "steno-dictation"\n',
])  # fmt: skip
def test_the_version_without_a_usable_pyproject(tmp_path, monkeypatch, pyproject):
    if pyproject is not None:
        (tmp_path / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    monkeypatch.setattr(importlib.metadata, "version", lambda name: "1.2.3")
    assert steno_dictation._read_version(tmp_path) == "1.2.3"

    def missing(name):
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(importlib.metadata, "version", missing)
    assert steno_dictation._read_version(tmp_path) == "0"


@pytest.mark.parametrize("current, latest, newer", [
    ("0.9.0", "v0.10.0", True),  # numbers, not text
    ("1.2.0", "v1.2.0", False),
    ("1.2.0", "V1.3", True),
    ("1.10", "1.9.9", False),
    ("1.2", "1.2.1", True),
    ("1.0.0", "v1.0.rc", False),  # a part without digits counts as 0: never an update by itself
    ("0", "v0.1.0", True),  # an unusual layout, which can't say its version
    ("0.13.0", "v0.13.0-beta2", False),  # a pre-release comes before its release, not 0.13.2
    ("0.13.0-beta2", "v0.13.0", True),
    ("0.12.0", "v0.13.0-beta2", True),
    ("0.13.1", "v0.13.0-beta2", False),
    ("1.2.0", " v1.2 ", False),  # 1.2 is 1.2.0
    ("1.2", "v1.2.0", False),
    ("1", "v1.0", False),
    ("1.0.4", "v1.0.5", True),  # a zero in the middle counts
    ("1.0", "v1.0-rc.2", False),  # the 2 numbers the pre-release, not a 1.0.2
])  # fmt: skip
def test_versions_compare_numerically(current, latest, newer):
    assert updates.Update(current, latest, "u").newer is newer


DAY = 24 * 3600


@pytest.mark.parametrize(("last", "due"), [
    (None, True), ("yesterday", True), (True, True),  # never, or a damaged settings file
    (100 * DAY, False), (97 * DAY, False), (96.5 * DAY, True), (10 * DAY, True),
    (101 * DAY, True),  # the clock was ahead: never wait for that day to come
])  # fmt: skip
def test_an_automatic_check_is_due_about_twice_a_week(last, due):
    assert updates.due(last, now=100 * DAY) is due
