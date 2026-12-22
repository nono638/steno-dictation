"""Build the public website: the front page (``landing.html``) and the documentation, made
from the Markdown the app and the repository already use, so nothing is written twice.

    .\\scripts\\uv.ps1 run python website/build.py            # -> build/website
    .\\scripts\\uv.ps1 run python website/build.py --serve    # and preview it in a browser
    .\\scripts\\uv.ps1 run python website/build.py --release installer\\output\\<installer>.exe

Settings: ``REPO`` in ``service/updates.py`` (the one place for "owner/name") and
``website/site.toml`` (the uploaded release). Without either, the download is "coming soon".
Every link in the finished site is checked, and a broken one fails the build. Pages link to
each other with relative addresses, so the site works at any address, ``/<repo>/`` included.
Needs only Python 3.12 and markdown-it-py (the ``website`` dependency group).
"""

import argparse
import functools
import hashlib
import html
import json
import posixpath
import re
import shutil
import sys
import tomllib
from dataclasses import dataclass, replace
from html.parser import HTMLParser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from markdown_it import MarkdownIt

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = ROOT / "build" / "website"
NAME = "Steno Dictation Generator"
HELP = "src/steno_dictation/gui/help/"
INSTALLER = "Steno-Dictation-Generator-Setup-{}.exe"  # steno-dictation.iss: OutputBaseFilename
SPEEDS = (140, 180, 200, 225)
CSP = ("default-src 'none'; img-src 'self'; style-src 'self'; script-src 'self'; "
       "base-uri 'self'; form-action 'none'")  # fmt: skip


@dataclass(frozen=True)
class Doc:
    slug: str
    title: str  # in the menu
    source: str  # the Markdown file, from the repository's root
    about: str  # for search engines
    names: tuple[str, ...] = ()  # what Help calls it in *italics*: those become links


RUNPOD = Doc("rented-gpus", "Rented cloud GPUs", HELP + "runpod.md",
             "Making recordings on a graphics card rented from RunPod.",
             ("Rented cloud GPUs (RunPod)",))  # fmt: skip
GROUPS = (
    ("Start here", (
        Doc("install", "Install", "docs/install.md",
            "What your computer needs, how to install the app, and where files go."),
        Doc("getting-started", "Getting started", HELP + "start.md",
            "Set up, Quick start, and the eight steps from a topic to a graded transcript.",
            ("Getting started",)),
        Doc("guide", "User guide contents", "docs/user-guide.md",
            "Every page of the user guide, with what each one covers."),
    )),
    ("Using the app", (
        Doc("teachers-and-students", "For teachers and students", HELP + "teachers.md",
            "Choosing a speed, NCRA words and actual words, and making practice sets.",
            ("For teachers and students",)),
        Doc("grading", "Grading your transcript", HELP + "grading.md",
            "What counts as an error, how the score is worked out, and tracking progress.",
            ("Grading your transcript",)),
        Doc("runs", "Runs and stopping", HELP + "running.md",
            "What you see while the app works, stopping, and picking up again.",
            ("Runs and stopping",)),
        Doc("ollama", "Using Ollama", HELP + "ollama.md",
            "The free script writer that runs on your own computer.", ("Using Ollama",)),
        Doc("cloud-writers", "Claude and ChatGPT", HELP + "cloud.md",
            "Writing scripts with Claude or ChatGPT and your own API key.",
            ("Cloud script writers",)),
    )),
    ("Answers", (
        Doc("faq", "Questions", "docs/faq.md", "Short answers to common questions."),
        Doc("troubleshooting", "Troubleshooting", HELP + "troubleshooting.md",
            "The usual reasons a run doesn't finish, and what to do.", ("Troubleshooting",)),
        Doc("how-it-works", "How the app works", HELP + "how.md",
            "What happens between your topic and a finished recording.", ("How the app works",)),
        Doc("ai-scripts", "About AI-written scripts", HELP + "ai-content.md",
            "What to check before you record, and what is sent where.",
            ("About AI-written scripts",)),
        Doc("glossary", "Glossary", HELP + "glossary.md", "The words the app uses.",
            ("Glossary",)),
        Doc("licenses", "Licenses", "THIRD_PARTY_NOTICES.md",
            "The models and libraries the app uses, and their licenses."),
    )),
)  # fmt: skip


@dataclass(frozen=True)
class Config:
    repo: str = ""  # "owner/name"
    version: str = ""
    sha256: str = ""
    size_mb: int = 0
    runpod: bool = False
    runpod_status: str = ""  # on the front page: how far renting has been tested

    def __post_init__(self):
        if self.repo and not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+", self.repo):
            raise SystemExit(f"updates.REPO should look like owner/name, not {self.repo!r}.")
        if self.version and not re.fullmatch(r"\d+(\.\d+)+", self.version):
            raise SystemExit(f"site.toml: version should look like 1.2.0, not {self.version!r}.")
        if self.sha256 and not re.fullmatch(r"[0-9a-fA-F]{64}", self.sha256):
            raise SystemExit("site.toml: sha256 should be the 64 characters of the .sha256 file.")

    @property
    def github(self) -> str:
        return f"https://github.com/{self.repo}" if self.repo else ""

    @property
    def address(self) -> str:
        """Where GitHub Pages serves the site."""
        if not self.repo:
            return ""
        owner, name = self.repo.split("/")
        host = f"{owner.lower()}.github.io"
        return f"https://{host}/" + ("" if name.lower() == host else f"{name}/")

    @property
    def installer(self) -> str:
        """The installer's address, once there is one ("" before)."""
        if not (self.repo and self.version):
            return ""
        return f"{self.github}/releases/download/v{self.version}/{INSTALLER.format(self.version)}"

    @property
    def groups(self) -> tuple:
        if not self.runpod:
            return GROUPS
        return tuple((g, (*docs, RUNPOD) if g == "Using the app" else docs) for g, docs in GROUPS)

    @property
    def docs(self) -> tuple[Doc, ...]:
        return tuple(d for _, docs in self.groups for d in docs)


def load_config() -> Config:
    # read as text: importing the app needs its libraries, which the website's build doesn't have
    updates = (ROOT / "src/steno_dictation/service/updates.py").read_text(encoding="utf-8")
    repo = re.search(r'^REPO\s*=\s*"([^"]*)"', updates, re.MULTILINE)[1]
    data = tomllib.loads((HERE / "site.toml").read_text(encoding="utf-8"))
    r, f = data["release"], data["features"]
    return Config(repo, r["version"], r["sha256"].lower(), r["size_mb"], f["runpod"],
                  f["runpod_status"])  # fmt: skip


def note_release(installer: Path) -> None:
    """Put the installer's version, checksum, and size in site.toml."""
    m = re.fullmatch(INSTALLER.format(r"(\d+(?:\.\d+)+)").replace(".exe", r"\.exe"), installer.name)
    if not m:
        raise SystemExit(f"{installer.name} isn't named like {INSTALLER.format('<version>')}.")
    data = installer.read_bytes()
    file = HERE / "site.toml"
    text = file.read_text(encoding="utf-8")
    for key, value in (("version", f'"{m[1]}"'),
                       ("sha256", f'"{hashlib.sha256(data).hexdigest()}"'),
                       ("size_mb", str(round(len(data) / 1e6)))):  # fmt: skip
        text = re.sub(rf"^{key} = .*$", f"{key} = {value}", text, flags=re.MULTILINE)
    file.write_text(text, encoding="utf-8", newline="\n")
    print(f"site.toml now offers version {m[1]}.")


# --- Markdown -> HTML -------------------------------------------------------------------------
def _plain(token) -> str:
    return "".join(t.content for t in token.children or () if t.type in ("text", "code_inline"))


def _slug(text: str, seen: dict[str, int]) -> str:
    slug = re.sub(r"\s+", "-", re.sub(r"[^\w\s-]", "", text.lower()).strip()) or "section"
    seen[slug] = seen.get(slug, 0) + 1
    return slug if seen[slug] == 1 else f"{slug}-{seen[slug] - 1}"


def _without_hidden(tokens: list, hidden: set[str]) -> list:
    """Leave out paragraphs and list items that send people to a page the site doesn't have."""
    out, i = [], 0
    while i < len(tokens):
        t = tokens[i]
        if t.type in ("paragraph_open", "list_item_open"):
            end = next(j for j in range(i, len(tokens)) if tokens[j].level == t.level
                       and tokens[j].type == t.type.replace("_open", "_close"))  # fmt: skip
            text = " ".join(_plain(x) for x in tokens[i:end] if x.type == "inline")
            if any(name in " ".join(text.split()) for name in hidden):
                i = end + 1
                continue
        out.append(t)
        i += 1
    return out


def render(doc: Doc, cfg: Config) -> tuple[str, list[tuple[str, str]]]:
    """The page's HTML and its second-level headings (id, text)."""
    md = MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"])
    text = (ROOT / doc.source).read_text(encoding="utf-8-sig")
    text = text.replace("git clone <repository>", f"git clone {cfg.github or '<repository>'}")
    by_source = {d.source: d.slug for d in cfg.docs}
    by_name = {n: d.slug for d in cfg.docs for n in d.names}
    hidden = set() if cfg.runpod else set(RUNPOD.names)
    tokens = _without_hidden(md.parse(text), hidden)
    seen: dict[str, int] = {}
    headings = []
    for i, t in enumerate(tokens):
        if t.type == "heading_open":
            words = _plain(tokens[i + 1])
            t.attrSet("id", _slug(words, seen))
            if t.tag == "h2":
                headings.append((t.attrGet("id"), words))
        if t.type != "inline":
            continue
        kept = []  # links: to the site's own page, to GitHub, or (nowhere to go) just text
        open_links = []
        for c in t.children:
            if c.type == "link_open":
                href = _target(c.attrGet("href"), doc, by_source, cfg)
                open_links.append(href)
                if not href:
                    continue
                c.attrSet("href", href)
            elif c.type == "link_close" and not open_links.pop():
                continue
            kept.append(c)
        t.children = kept
    out = md.renderer.render(tokens, md.options, {})
    # *Glossary* -> a link, when Help names one of its own pages
    out = re.sub(r"<em>([^<]+)</em>", lambda m: (
        f'<a href="{by_name[key]}.html">{m[1]}</a>'
        if (key := " ".join(html.unescape(m[1]).split())) in by_name and by_name[key] != doc.slug
        else m[0]), out)  # fmt: skip
    # addresses written out in the text (not inside a link or code)
    out = re.sub(r'(?<![">=/\w])(https://[^\s<>()]+[^\s<>().,;:])(?![^<]*</(?:a|code)>)',
                 r'<a href="\1">\1</a>', out)  # fmt: skip
    out = re.sub(r"<thead>\s*<tr>\s*(?:<th[^>]*></th>\s*)+</tr>\s*</thead>\s*", "", out)
    out = out.replace("<th></th>", "<td></td>")  # an empty corner cell isn't a heading
    out = out.replace(
        "<table>", '<div class="scroll" tabindex="0" role="region" aria-label="Table"><table>'
    ).replace("</table>", "</table></div>")
    return out, headings


def _target(href: str, doc: Doc, by_source: dict, cfg: Config) -> str:
    if re.match(r"[a-z]+:", href) or href.startswith("#"):
        return href
    path, _, fragment = href.partition("#")
    source = posixpath.normpath(posixpath.join(posixpath.dirname(doc.source), path))
    tail = f"#{fragment}" if fragment else ""
    if source in by_source:
        return f"{by_source[source]}.html{tail}"
    if cfg.github and (ROOT / source).is_file():
        return f"{cfg.github}/blob/main/{source}{tail}"
    return ""


# --- pages ------------------------------------------------------------------------------------
def layout(cfg: Config, slug: str, title: str, about: str, body: str, kind: str) -> str:
    file = "" if slug == "index" else f"{slug}.html"
    e = html.escape

    def nav(href: str, text: str, here: bool = False) -> str:
        return f'<a href="{href}"{" aria-current=page" if here else ""}>{text}</a>'

    links = [nav("install.html", "Install", slug == "install"),
             nav("guide.html", "User guide", kind == "doc" and slug not in ("install", "faq")),
             nav("faq.html", "Questions", slug == "faq")]  # fmt: skip
    if cfg.github:
        links.append(nav(cfg.github, "GitHub"))
    social = ""
    if cfg.address:
        social = (
            f'<link rel="canonical" href="{cfg.address}{file}">\n'
            f'<meta property="og:url" content="{cfg.address}{file}">\n'
            f'<meta property="og:image" content="{cfg.address}static/icon.png">\n'
        )
    base = ""
    if slug == "404":  # served for any missing address, however deep
        base = f'<base href="/{cfg.address.split("/", 3)[3] if cfg.address else ""}">\n'
    report = f'<a href="{cfg.github}/issues">Report a problem</a>. ' if cfg.github else ""
    script = '<script src="static/demo.js" defer></script>\n' if slug == "index" else ""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{CSP}">
{base}<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>{e(title)}</title>
<meta name="description" content="{e(about)}">
<meta property="og:title" content="{e(title)}">
<meta property="og:description" content="{e(about)}">
<meta property="og:type" content="website">
{social}<link rel="icon" href="static/favicon.ico">
<link rel="stylesheet" href="static/style.css">
{script}</head>
<body class="{kind}">
<a class="skip" href="#main">Skip to the page</a>
<header class="top">
<a class="brand" href="index.html"><img src="static/icon.png" alt="" width="32" height="32">
{NAME}</a>
<nav aria-label="Main">{"".join(links)}</nav>
</header>
{body}
<footer>
<p>{NAME} is free and open source, under the
<a href="https://www.apache.org/licenses/LICENSE-2.0">Apache License 2.0</a>. The models and
libraries it uses have <a href="licenses.html">their own licenses</a>.</p>
<p>{report}This site sets no cookies and tracks nobody.</p>
</footer>
</body>
</html>
"""


def doc_page(doc: Doc, cfg: Config) -> str:
    content, headings = render(doc, cfg)
    menu = "".join(
        f"<h2>{group}</h2><ul>" + "".join(
            f'<li><a href="{d.slug}.html"{" aria-current=page" if d is doc else ""}>'
            f"{html.escape(d.title)}</a></li>" for d in docs) + "</ul>"
        for group, docs in cfg.groups)  # fmt: skip
    toc = ""
    if len(headings) > 3:
        items = "".join(f'<li><a href="#{i}">{html.escape(t)}</a></li>' for i, t in headings)
        toc = f'<details class="toc"><summary>On this page</summary><ul>{items}</ul></details>'
        content = content.replace("</h1>", "</h1>\n" + toc, 1)
    if doc.slug == "install":
        content = content.replace("</h1>", f"</h1>\n{download(cfg)}", 1)
    body = f"""<div class="docs">
<nav class="menu" aria-label="Documentation">
<details class="pages"><summary>All pages: {html.escape(doc.title)}</summary>{menu}</details>
<div class="wide">{menu}</div>
</nav>
<main id="main">
{content}</main>
</div>"""
    return layout(cfg, doc.slug, f"{doc.title} | {NAME}", doc.about, body, "doc")


def download(cfg: Config) -> str:
    if not cfg.installer:
        where = (f' It will be on <a href="{cfg.github}/releases">the GitHub releases page</a>. '
                 'Until then, you can get the app only as '
                 f'<a href="{cfg.github}">source code</a>. If '
                 "you’re used to typing commands, you can "
                 '<a href="install.html#installing-from-source-developers">run it from that</a>.'
                 if cfg.github else "")  # fmt: skip
        return ('<div class="download"><p class="soon"><strong>Download coming soon.</strong> This '
                "is an early version of the website, and there’s no installer to download "
                f"yet.{where}</p></div>")  # fmt: skip
    size = f", {cfg.size_mb} MB" if cfg.size_mb else ""
    return (
        f'<div class="download"><a class="button" href="{cfg.installer}">Download for '
        f"Windows</a><p>Version {cfg.version}{size}. Free, with no account.</p></div>"
    )


def checksum(cfg: Config) -> str:
    if not cfg.installer:
        return "<p>The installer's SHA-256 checksum will be listed here with the download.</p>"
    value = (f'<p>SHA-256 of version {cfg.version}:<br><code class="hash">{cfg.sha256}</code></p>'
             if cfg.sha256 else "")  # fmt: skip
    return (
        f'{value}<p><a href="{cfg.installer}.sha256">Checksum file</a> and '
        f'<a href="{cfg.github}/releases">all versions</a> on GitHub. '
        '<a href="install.html#checking-the-download-optional">How to check it</a>.</p>'
    )


def transcript() -> str:
    """The front page's transcript. Each word carries its syllables, for the pace demo."""
    data = json.loads((HERE / "hero.json").read_text(encoding="utf-8"))
    out = []
    for speaker, line in data["lines"]:
        words = " ".join(
            f'<span data-s="{syllables(w, data["syllables"])}">{html.escape(w)}</span>'
            for w in line.split()
        )
        out.append(f'<p class="{speaker.lower()}"><b>{speaker}.</b> {words}</p>')
    return "\n".join(out)


def syllables(word: str, table: dict[str, int]) -> int:
    return table.get(word.strip(".,?").lower(), 1)


def shot(name: str, alt: str) -> str:
    """A screenshot that follows light and dark."""
    width, height = webp_size(HERE / "static" / "shots" / f"{name}-light.webp")
    return (f'<picture><source srcset="static/shots/{name}-dark.webp" '
            f'media="(prefers-color-scheme: dark)"><img src="static/shots/{name}-light.webp" '
            f'alt="{html.escape(alt)}" width="{width}" height="{height}" loading="lazy">'
            "</picture>")  # fmt: skip


def webp_size(path: Path) -> tuple[int, int]:
    head = path.read_bytes()[:30]
    if head[12:16] != b"VP8 ":  # what screenshots.py writes
        raise SystemExit(f"{path.name}: save it as a lossy WebP (website/screenshots.py does).")
    return (int.from_bytes(head[26:28], "little") & 0x3FFF,
            int.from_bytes(head[28:30], "little") & 0x3FFF)  # fmt: skip


def landing(cfg: Config) -> str:
    body = (HERE / "landing.html").read_text(encoding="utf-8")
    # {{if runpod}} ... {{end}}: only when the app can rent a GPU
    body = re.sub(r"\{\{if runpod\}\}(.*?)\{\{end\}\}", lambda m: m[1] if cfg.runpod else "",
                  body, flags=re.DOTALL)  # fmt: skip
    body = re.sub(r'\{\{shot (\w+) "([^"]+)"\}\}', lambda m: shot(m[1], m[2]), body)
    parts = {
        "download": download(cfg),
        "checksum": checksum(cfg),
        "transcript": transcript(),
        "numbers": "".join(f"<li>{n}</li>" for n in range(1, 41)),
        "speeds": "".join(
            f'<label><input type="radio" name="wpm" value="{s}"{" checked" * (s == 225)}>'
            f"<span>{s}</span></label>" for s in SPEEDS),
        "source": (f' The source code is <a href="{cfg.github}">on GitHub</a>.'
                   if cfg.github else ""),
        "ways": "Three" if cfg.runpod else "Two",
        "runpod_status": (f"<p>{html.escape(cfg.runpod_status, quote=False)}</p>"
                          if cfg.runpod_status else ""),
    }  # fmt: skip
    body = re.sub(r"\{\{(\w+)\}\}", lambda m: parts[m[1]], body)
    about = ("A free Windows app that makes dictation practice for court reporting students: "
             "testimony on any topic, read aloud at an exact speed, with an answer key and "
             "grading.")  # fmt: skip
    return layout(cfg, "index", f"{NAME}: dictation practice at an exact speed", about, body,
                  "home")  # fmt: skip


def build(out: Path, cfg: Config) -> list[Path]:
    if out.exists():
        if any(out.iterdir()) and not (out / "static" / "style.css").is_file():
            raise SystemExit(f"{out} has other files in it; pick a new folder.")
        shutil.rmtree(out)
    shutil.copytree(HERE / "static", out / "static")
    missing = ('<main id="main" class="lost"><h1>That page isn\'t here</h1><p>Try '
               '<a href="index.html">the front page</a> or '
               '<a href="guide.html">the user guide</a>.</p></main>')  # fmt: skip
    pages = {"index": landing(cfg), **{d.slug: doc_page(d, cfg) for d in cfg.docs},
             "404": layout(cfg, "404", f"Page not found | {NAME}", "Page not found.", missing,
                           "home")}  # fmt: skip
    for slug, text in pages.items():
        (out / f"{slug}.html").write_text(text, encoding="utf-8", newline="\n")
    if cfg.address:
        urls = "".join(f"<url><loc>{cfg.address}{'' if s == 'index' else s + '.html'}</loc></url>"
                       for s in pages if s != "404")  # fmt: skip
        (out / "sitemap.xml").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns='
            f'"http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>\n',
            encoding="utf-8",
        )
    return sorted(out.glob("*.html"))


# --- checking the result ----------------------------------------------------------------------
class _Page(HTMLParser):
    def __init__(self, text: str):
        super().__init__()
        self.ids, self.links, self.loads, self.no_alt = [], [], [], 0
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if "id" in a:
            self.ids.append(a["id"])
        if tag == "a" and "href" in a:
            self.links.append(a["href"])
        if tag in ("img", "script", "source", "iframe") or (
            tag == "link" and a.get("rel") in ("stylesheet", "icon")
        ):
            self.loads.append(a.get("src") or a.get("srcset") or a.get("href") or "")
        if tag == "img" and "alt" not in a:
            self.no_alt += 1


def problems(out: Path) -> list[str]:
    """Broken links, files loaded from other sites, repeated ids, and pictures without alt."""
    pages = {p.name: _Page(p.read_text(encoding="utf-8")) for p in out.glob("*.html")}
    bad = []
    for name, page in pages.items():
        for url in page.loads:
            if "//" in url:
                bad.append(f"{name}: loads {url} from another site")
        for url in page.links + page.loads:
            if re.match(r"(https|mailto):", url):
                continue
            path, _, fragment = url.partition("#")
            target = path or name
            if url.startswith("/") or ":" in path or not (out / target).is_file():
                bad.append(f"{name}: nothing at {url}")
            elif fragment and target in pages and fragment not in pages[target].ids:
                bad.append(f"{name}: no heading for {url}")
        bad += [f"{name}: id {i} is used twice" for i in set(page.ids) if page.ids.count(i) > 1]
        if page.no_alt:
            bad.append(f"{name}: a picture has no alt text")
    for css in out.rglob("*.css"):
        if re.search(r"url\(|@import", css.read_text(encoding="utf-8")):
            bad.append(f"{css.name}: loads another file")
    return bad


class _Preview(SimpleHTTPRequestHandler):
    """Serves the site under /<repo>/, the way GitHub Pages does."""

    prefix = "/"

    def translate_path(self, path: str) -> str:
        if path.startswith(self.prefix):
            return super().translate_path("/" + path[len(self.prefix) :])
        return super().translate_path("/nothing-here")

    def send_error(self, code, message=None, explain=None):
        if code != 404:
            return super().send_error(code, message, explain)
        page = (Path(self.directory) / "404.html").read_bytes()
        self.send_response(404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(page)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=OUT, help="where to build (it's emptied first)")
    ap.add_argument("--serve", action="store_true", help="then preview it on this computer")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument(
        "--release",
        type=Path,
        metavar="INSTALLER",
        help="first put this installer's version, checksum, and size in site.toml",
    )
    ap.add_argument("--repo", help="try another owner/name (for a preview)")
    ap.add_argument("--version", help="try another release version (for a preview)")
    args = ap.parse_args(argv)
    if args.release:
        note_release(args.release)
    cfg = load_config()
    changes = {k: v for k in ("repo", "version") if (v := getattr(args, k)) is not None}
    if args.version is not None:
        changes |= {"sha256": "", "size_mb": 0}  # another release's
    cfg = replace(cfg, **changes)
    pages = build(args.out.resolve(), cfg)
    bad = problems(args.out.resolve())
    print("\n".join(bad) or f"{len(pages)} pages in {args.out}, every link checked.")
    print(f"Repository: {cfg.repo or 'not set'}. Download: {cfg.installer or 'coming soon'}")
    if bad:
        return 1
    if args.serve:
        _Preview.prefix = "/" + (cfg.address.split("/", 3)[3] if cfg.address else "")
        handler = functools.partial(_Preview, directory=str(args.out.resolve()))
        with ThreadingHTTPServer(("127.0.0.1", args.port), handler) as server:
            print(f"Preview: http://127.0.0.1:{args.port}{_Preview.prefix} (Ctrl+C stops it)")
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
