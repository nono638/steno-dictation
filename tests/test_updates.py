"""Help → Check for updates: only the latest-release request, with GitHub faked."""

import importlib.metadata

import httpx
import pytest

from steno_dictation.service import updates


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


def test_current_version_falls_back_to_zero(monkeypatch):
    assert updates.current_version() == importlib.metadata.version("steno-dictation")

    def missing(name):
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(importlib.metadata, "version", missing)
    assert updates.current_version() == "0"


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
])  # fmt: skip
def test_versions_compare_numerically(current, latest, newer):
    assert updates.Update(current, latest, "u").newer is newer
