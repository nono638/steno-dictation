"""The public website (website/build.py): its links, its download states, and that it says the
same as the app."""

import hashlib
import importlib.util
import re
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def site():
    import sys

    spec = importlib.util.spec_from_file_location("website_build", ROOT / "website" / "build.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["website_build"] = module  # dataclasses look their module up
    spec.loader.exec_module(module)
    yield module
    del sys.modules["website_build"]


def _built(site, out: Path, **config) -> dict[str, str]:
    site.build(out, site.Config(**config))
    assert site.problems(out) == []
    return {p.stem: p.read_text(encoding="utf-8") for p in out.glob("*.html")}


def test_without_a_repository_the_download_is_coming_soon(site, tmp_path):
    pages = _built(site, tmp_path / "s")
    for name in ("index", "install"):
        assert "Download coming soon" in pages[name] and 'class="button"' not in pages[name]
    assert not any("github.com/" in re.sub(r"<code.*?</code>", "", text)
                   for name, text in pages.items() if name != "licenses")  # fmt: skip


def test_a_repository_with_no_release_yet_says_where_to_look(site, tmp_path):
    pages = _built(site, tmp_path / "r", repo="someone/steno")
    assert "Download coming soon" in pages["index"]
    assert "https://github.com/someone/steno/releases" in pages["index"]
    assert "early version of the website" in pages["index"]
    assert 'href="install.html#installing-from-source-developers"' in pages["index"]


def test_with_a_release_the_button_downloads_the_installer(site, tmp_path):
    sha = "ab" * 32
    pages = _built(site, tmp_path / "s", repo="Someone/steno", version="1.2.0", sha256=sha,
                   size_mb=29)  # fmt: skip
    url = ("https://github.com/Someone/steno/releases/download/v1.2.0/"
           "Steno-Dictation-Generator-Setup-1.2.0.exe")  # fmt: skip
    for name in ("index", "install"):
        assert f'class="button" href="{url}"' in pages[name] and "29 MB" in pages[name]
    assert f'href="{url}.sha256"' in pages["index"] and sha in pages["index"]
    assert '<link rel="canonical" href="https://someone.github.io/steno/">' in pages["index"]
    assert '<base href="/steno/">' in pages["404"]
    assert "coming soon" not in pages["index"]


def test_the_address_of_a_user_site_has_no_folder(site):
    assert site.Config(repo="Ann/ann.github.io").address == "https://ann.github.io/"
    with pytest.raises(SystemExit):
        site.Config(repo="https://github.com/ann/steno")


def test_the_installer_is_named_the_way_setup_is_built(site):
    iss = (ROOT / "installer" / "steno-dictation.iss").read_text(encoding="utf-8-sig")
    name = re.search(r"^OutputBaseFilename=(.+)$", iss, re.MULTILINE)[1]
    assert name.replace("{#AppVersion}", "{}") + ".exe" == site.INSTALLER


def test_the_repository_is_the_one_the_app_checks_for_updates(site):
    from steno_dictation.service import updates

    assert site.load_config().repo == updates.REPO


def _app_with_repo(tmp_path, line: str) -> Path:
    """A copy of the app's files as load_config reads them, with this REPO line."""
    service = tmp_path / "src" / "steno_dictation" / "service"
    service.mkdir(parents=True)
    text = (ROOT / "src/steno_dictation/service/updates.py").read_text(encoding="utf-8")
    text, n = re.subn(r"^REPO\s*=.*$", line, text, count=1, flags=re.MULTILINE)
    assert n == 1
    (service / "updates.py").write_text(text, encoding="utf-8")
    shutil.copy(ROOT / "website" / "site.toml", tmp_path)
    return tmp_path


def test_the_site_reads_the_repository_once_it_is_set(site, tmp_path, monkeypatch):
    """REPO is empty until the public repository exists: the site must find it when it's set."""
    app = _app_with_repo(tmp_path, 'REPO = "someone/steno"  # chosen')
    monkeypatch.setattr(site, "ROOT", app)
    monkeypatch.setattr(site, "HERE", app)
    assert site.load_config().repo == "someone/steno"


def test_a_repository_name_that_isnt_owner_slash_name_stops_the_build(site, tmp_path, monkeypatch):
    app = _app_with_repo(tmp_path, 'REPO = "https://github.com/someone/steno"')
    monkeypatch.setattr(site, "ROOT", app)
    monkeypatch.setattr(site, "HERE", app)
    with pytest.raises(SystemExit, match="owner/name"):
        site.load_config()


@pytest.mark.parametrize("runpod", [False, True])
@pytest.mark.parametrize("repo", ["", "someone/steno"])
def test_every_page_builds_and_every_link_checks_out(site, tmp_path, repo, runpod):
    pages = _built(site, tmp_path / "s", repo=repo, runpod=runpod)
    issues = '<a href="https://github.com/someone/steno/issues">Report a problem</a>'
    assert all((issues in text) is bool(repo) for text in pages.values())
    assert (tmp_path / "s" / "sitemap.xml").is_file() is bool(repo)


@pytest.mark.parametrize("repo, href, goes_to", [
    ("someone/steno", "../pyproject.toml#L1", "https://github.com/someone/steno/blob/main/"
                                              "pyproject.toml#L1"),
    ("", "../pyproject.toml", ""),  # no repository yet: just the link's text
    ("someone/steno", "../no-such-file.md", ""),  # never a dead link
    ("", "user-guide.md#start", "guide.html#start"),  # the site's own page
])  # fmt: skip
def test_a_link_to_a_repository_file_goes_to_github_only_when_there_is_one(site, repo, href,
                                                                           goes_to):  # fmt: skip
    cfg = site.Config(repo=repo)
    doc = next(d for d in cfg.docs if d.source == "docs/install.md")
    assert site._target(href, doc, {d.source: d.slug for d in cfg.docs}, cfg) == goes_to


@pytest.mark.parametrize("argv, download", [
    (["--repo", "", "--version", ""], "coming soon"),
    (["--repo", "someone/steno", "--version", ""], "coming soon"),
    (["--repo", "someone/steno", "--version", "1.2.0"],
     "https://github.com/someone/steno/releases/download/v1.2.0/"),
])  # fmt: skip
def test_the_build_command_checks_every_link(site, tmp_path, capsys, argv, download):
    assert site.main(["--out", str(tmp_path / "out"), *argv]) == 0
    out = capsys.readouterr().out
    assert "every link checked" in out and f"Download: {download}" in out
    assert (tmp_path / "out" / "index.html").is_file()


def test_the_build_command_fails_on_a_broken_link(site, tmp_path, capsys, monkeypatch):
    """The website workflow publishes only when this succeeds."""
    monkeypatch.setattr(site, "problems", lambda out: ["index.html: nothing at x.html"])
    assert site.main(["--out", str(tmp_path / "out")]) == 1
    assert "nothing at x.html" in capsys.readouterr().out


def test_release_fills_in_the_settings(site, tmp_path, monkeypatch):
    shutil.copy(ROOT / "website" / "site.toml", tmp_path)
    monkeypatch.setattr(site, "HERE", tmp_path)
    exe = tmp_path / "Steno-Dictation-Generator-Setup-1.2.0.exe"
    exe.write_bytes(b"x" * 2_000_000)
    site.note_release(exe)
    cfg = site.load_config()
    assert (cfg.version, cfg.size_mb) == ("1.2.0", 2)
    assert cfg.sha256 == hashlib.sha256(exe.read_bytes()).hexdigest()
    with pytest.raises(SystemExit):
        site.note_release(tmp_path / "other.exe")


def test_rented_gpus_stay_off_the_site_until_they_work(site, tmp_path):
    pages = _built(site, tmp_path / "off")
    assert "rented-gpus" not in pages
    for name, text in pages.items():
        assert "rented-gpus.html" not in text and "Rent a GPU" not in text, name
    pages = _built(site, tmp_path / "on", runpod=True)
    assert "rented-gpus.html" in pages["index"] and "rented-gpus.html" in pages["cloud-writers"]


def _section(page: str, heading: str) -> str:
    return re.search(rf'<section[^>]*aria-labelledby="{heading}".*?</section>', page, re.DOTALL)[0]


def test_the_front_page_says_how_recordings_can_be_made(site, tmp_path):
    pages = _built(site, tmp_path / "on", runpod=True, runpod_status="Tested < once.")
    ways = _section(pages["index"], "ways")
    assert "Three ways" in ways and ways.count("<dt>") == 3
    assert "<p>Tested &lt; once.</p>" in ways  # site.toml's sentence, as text
    assert "tried it once" in ways  # the processor alone
    ways = _section(_built(site, tmp_path / "off")["index"], "ways")
    assert "Two ways" in ways and ways.count("<dt>") == 2 and "RunPod" not in ways


def test_every_help_page_is_on_the_site(site):
    used = {d.source for d in site.Config(runpod=True).docs}
    assert {site.HELP + p.name for p in (ROOT / site.HELP).glob("*.md")} <= used


def test_help_pages_link_to_each_other(site):
    cfg = site.Config()
    start = next(d for d in cfg.docs if d.slug == "getting-started")
    assert '<a href="how-it-works.html">How the app works</a>' in site.render(start, cfg)[0]


def test_broken_links_and_outside_files_are_found(site, tmp_path):
    (tmp_path / "a.html").write_text(
        '<h1 id="x">A</h1><a href="b.html">b</a><a href="#y">y</a><a href="/c">c</a>'
        '<img src="https://example.com/i.png" alt=""><img src="a.html">',
        encoding="utf-8",
    )
    bad = "\n".join(site.problems(tmp_path))
    for part in ("nothing at b.html", "no heading for #y", "nothing at /c", "another site",
                 "no alt text"):  # fmt: skip
        assert part in bad


def test_it_never_empties_a_folder_that_isnt_a_site(site, tmp_path):
    (tmp_path / "notes.txt").write_text("mine", encoding="utf-8")
    with pytest.raises(SystemExit):
        site.build(tmp_path, site.Config())
    assert (tmp_path / "notes.txt").exists()


def test_the_front_page_opens_with_a_picture_of_the_app(site, tmp_path):
    page = _built(site, tmp_path / "s")["index"]
    hero = re.search(r'<section class="hero">.*?</section>', page, re.DOTALL)[0]
    assert "static/shots/app-light.webp" in hero and "static/shots/app-dark.webp" in hero
    assert "lazy" not in hero  # it's on screen at once
    assert "<script" not in page


EXPORT = ROOT / "scripts" / "export_public.py"


@pytest.mark.skipif(not EXPORT.exists(), reason="only in the development repository")
def test_the_public_copy_has_the_site_and_not_the_internal_notes():
    export = _load(EXPORT)
    public = {p for p in export.tracked() if not export.is_private(p)}
    assert {"website/build.py", "website/landing.html", "website/static/style.css",
            ".github/workflows/website.yml", "docs/install.md"} <= public  # fmt: skip
    assert not {p for p in public if p.startswith("docs/")} - {
        "docs/install.md", "docs/user-guide.md", "docs/faq.md", "docs/llm-and-keys.md",
        "docs/cli.md"}  # fmt: skip


@pytest.mark.skipif(not EXPORT.exists(), reason="only in the development repository")
def test_updating_the_public_copy_refuses_any_other_folder(tmp_path, capsys):
    export = _load(EXPORT)
    (tmp_path / "keep.txt").write_text("mine", encoding="utf-8")
    assert export.main([str(tmp_path), "--update"]) == 2
    assert (tmp_path / "keep.txt").exists()
