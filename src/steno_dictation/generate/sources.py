"""Source material for "inspired by / reimagine" generation (spec §12).

A source is pasted text, a file (.txt .md .html .pdf .docx .rtf), or a web page URL. URLs are
fetched by the app, not the LLM, so they work with local models too. Only the page request
leaves the machine. Text is extracted to plain readable prose (trafilatura for HTML).

Fetching guardrails: http(s) only; any address that isn't on the public internet (loopback,
private, link-local, shared 100.64/10, reserved, multicast) is refused unless ``allow_private``
(this matters for a hosted deployment: no reaching internal services); size cap, a timeout per
read and a deadline for the whole fetch. Every hop of a redirect chain is checked, and the
connection goes to the address that was checked, never to a second DNS lookup (2026-11-11: a
host could answer with a public address for the check and a private one for the connection).
Behind a proxy (Windows' setting or the environment; school and office networks) the fetch
goes through it, since a direct connection wouldn't work there: the proxy looks names up
itself, so the address can't be pinned, but every hop's host is still checked first
(``_proxied_client``). Source text is untrusted: the generator fences it and tells the model
to ignore instructions inside it.
"""

import ipaddress
import re
import socket
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

MAX_BYTES = 10 * 1024 * 1024
DEADLINE_S = 60.0  # a whole fetch, redirects included; each read also has its own timeout
# A page that doesn't come (no connection, a timeout, the site busy: 429 or 5xx) is asked for
# again, FETCH_TRIES times in all, each with its own deadline, after these pauses (2026-11-11).
# A refusal (403, 404), a private address, or a page that's too big isn't: it would be the same.
FETCH_TRIES = 3
FETCH_PAUSES_S = (2.0, 5.0)
_sleep = time.sleep  # tests replace it
PASTE_INSTEAD = "Or copy the text from your browser and paste it in as the source."
_now = time.monotonic  # tests replace it
USER_AGENT = "steno-dictation/0.1 (court-reporting practice material generator)"
FILE_TYPES = (".txt", ".md", ".html", ".htm", ".pdf", ".docx", ".rtf")


class SourceError(ValueError):
    pass


@dataclass(frozen=True)
class SourceDoc:
    title: str
    text: str
    origin: str  # URL, file path, or "pasted text"

    @property
    def words(self) -> int:
        return len(self.text.split())


_GUTENBERG = re.compile(
    r"\*\*\* ?START OF (?:THE|THIS) PROJECT GUTENBERG E(?:BOOK|TEXT)[^*]*\*\*\*(.*?)"
    r"(?:\*\*\* ?END OF (?:THE|THIS) PROJECT GUTENBERG|\Z)",
    re.S | re.I,
)


def normalize_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace(" ", " ")
    if m := _GUTENBERG.search(text):  # keep the book, drop the license header/footer
        text = m.group(1)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _html_to_text(html: str, origin: str) -> tuple[str, str]:
    import trafilatura

    # Tables are mostly infoboxes and navigation on real pages: noise for prose material.
    text = trafilatura.extract(html, include_comments=False, include_tables=False,
                               favor_recall=True, url=origin or None)  # fmt: skip
    meta = trafilatura.extract_metadata(html)
    title = (meta.title if meta and meta.title else "") or ""
    if not text:
        raise SourceError(
            f"The app found no readable text in {origin or 'that web page file'}. " + PASTE_INSTEAD
        )
    return title, text


# Pages that say Latin-1 are Windows-1252 inside, and browsers read them so
_LATIN = ("iso-8859-1", "iso8859-1", "latin-1", "latin1", "us-ascii", "ascii")


def _page_text(data: bytes) -> str:
    """A saved web page's characters: UTF-8, or the character set the page says it's in."""
    from steno_dictation.grading.files import decode_text

    said = re.search(rb"<meta[^>]*?charset\s*=\s*[\"']?\s*([\w.:-]+)", data[:4096], re.I)
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    try:
        name = said[1].decode("ascii").lower() if said else ""
        return data.decode(name) if name and name not in _LATIN else decode_text(data)
    except (LookupError, UnicodeDecodeError):  # an unknown name, or the page is wrong about it
        return decode_text(data)


def _sent_text(body: bytes, charset: str, html: bool) -> str:
    """A fetched page's characters. Many sites don't say the character set (or say Latin-1 for
    everything): then it's found as for a file, or "didn’t" came out as "didn�t" (2027-01-01)."""
    from steno_dictation.grading.files import decode_text

    if charset and charset.lower() not in _LATIN:
        try:
            return body.decode(charset, errors="replace")
        except LookupError:  # no such character set
            pass
    return _page_text(body) if html else decode_text(body)


def _cant_read(name: str) -> SourceError:
    return SourceError(
        f"{name} can't be read: it may be damaged, locked with a password, or another kind of "
        "file than its name says. If it opens in another program, copy the text there and paste "
        "it in as the source."
    )


def _pdf_to_text(path: Path, name: str = "") -> str:
    """``name``: what to call it in a message, if not by its file name."""
    import pdfplumber

    name = name or path.name
    try:
        with pdfplumber.open(path) as pdf:
            pages = [p.extract_text() or "" for p in pdf.pages]
    except (OSError, MemoryError):
        raise
    except Exception as e:  # noqa: BLE001 - whatever pdfminer makes of a file that isn't right
        raise _cant_read(name) from e
    text = "\n\n".join(pages)
    if not text.strip():
        raise SourceError(
            f"{name} has no text the app can read: it looks like a scan (pictures of "
            "pages). Use a PDF with real text, or paste the text in as the source."
        )
    return text


def read_file(path: Path) -> SourceDoc:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in FILE_TYPES:
        raise SourceError(
            f"The app can't read this kind of file ({path.name}). Use one of these: "
            f"{', '.join(FILE_TYPES)}, or paste the text in as the source."
        )
    try:
        size = path.stat().st_size
    except OSError as e:
        raise SourceError(
            f"The source file {path.name} can't be opened. Check that it's still where it was "
            "(a USB stick or a network drive may be disconnected), then try again."
        ) from e
    if size > MAX_BYTES:
        raise SourceError(
            f"{path.name} is larger than {MAX_BYTES // 1_000_000} MB, too big for a source. Use a "
            "smaller file, or paste in the part you want."
        )
    from steno_dictation.grading.files import _docx_text, _text_or_rtf

    title = path.stem.replace("_", " ")
    if suffix in (".txt", ".md", ".rtf"):  # by what's in it, whatever its name says
        try:
            text = _text_or_rtf(path)  # Notepad's "Unicode" and older Windows files too
        except (OSError, MemoryError):
            raise
        except Exception as e:  # noqa: BLE001 - a cut-off or damaged RTF file
            raise _cant_read(path.name) from e
    elif suffix in (".html", ".htm"):
        t, text = _html_to_text(_page_text(path.read_bytes()), "")
        title = t or title
    elif suffix == ".pdf":
        text = _pdf_to_text(path)
    else:  # .docx
        try:
            text = _docx_text(path).replace("\n", "\n\n")  # tables too; paragraphs stay apart
        except (OSError, MemoryError):
            raise
        except Exception as e:  # noqa: BLE001 - an older .doc renamed, a cut-off download, ...
            raise _cant_read(path.name) from e
    text = normalize_text(text)
    if not text:
        raise SourceError(
            f"{path.name} has no text in it. Check that it's the right file (if its pages are "
            "pictures, the app can't read them), or paste the text in as the source."
        )
    return SourceDoc(title, text, str(path))


def _public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if ip.version == 6 and ip.ipv4_mapped:  # ::ffff:10.0.0.1 is 10.0.0.1
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def _check_host(host: str, allow_private: bool, unresolved_ok: bool = False) -> list[str]:
    """Resolve ``host`` once and return the addresses to connect to, in the resolver's order.
    Every one must be public (unless ``allow_private``), so a name with one private address
    is refused whichever address a connection would have picked. ``unresolved_ok`` (through a
    proxy, which looks names up itself): a name this computer can't resolve is let through."""
    host = host.strip("[]")
    try:
        ips = [ipaddress.ip_address(host)]  # an address already: nothing to look up
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, None)
        except (socket.gaierror, UnicodeError) as e:  # UnicodeError: "a..b" can't be a name
            if unresolved_ok:
                return []
            raise SourceError(
                f"The app couldn't find the website {host}. Check the address and the "
                "internet connection, then try again."
            ) from e
        ips = [ipaddress.ip_address(info[4][0].split("%")[0]) for info in infos]
    if not ips:
        raise SourceError(f"The app couldn't find the website {host}. Check the address.")
    for ip in ips:
        if not allow_private and not _public(ip):
            raise SourceError(
                f"{host} is on this computer or its own network ({ip}), not the public web, "
                "so the app won't open it. " + PASTE_INSTEAD
            )
    return list(dict.fromkeys(str(ip) for ip in ips))


def _pinned_transport(allow_private: bool, deadline: float, timeout_s: float):
    """An httpx transport that checks every request's host (redirect hops too) and connects
    to a checked address: the URL gets the IP, while the Host header and the TLS name
    (``sni_hostname``, which the certificate is checked against) keep the host name. Like a
    normal connection, it tries the next address when one refuses (Windows lists ::1 first
    for localhost)."""
    import httpx

    class Pinned(httpx.HTTPTransport):
        def handle_request(self, request: httpx.Request) -> httpx.Response:
            host = request.url.host
            ips = _check_host(host, allow_private)
            for i, ip in enumerate(ips):
                left = deadline - _now()
                if left <= 0:
                    raise httpx.TimeoutException("the deadline passed", request=request)
                read = min(timeout_s, left)
                pinned = httpx.Request(
                    request.method,
                    request.url.copy_with(host=ip),
                    headers=request.headers,  # Host: the name, set when the request was made
                    stream=request.stream,
                    extensions={
                        **request.extensions,
                        "sni_hostname": host,
                        "timeout": {"connect": min(10.0, left), "read": read, "write": read,
                                    "pool": min(10.0, left)},
                    },
                )  # fmt: skip
                try:
                    return super().handle_request(pinned)
                except httpx.ConnectError:
                    if i == len(ips) - 1:
                        raise
            raise AssertionError("unreachable")  # _check_host never returns an empty list

    return Pinned()


def _system_proxy(url: str) -> str | None:
    """The proxy Windows (or the environment) sets for ``url``, or None. School and office
    networks often allow the web only through one."""
    import urllib.request

    parsed = urlparse(url)
    try:
        proxies = urllib.request.getproxies()
        if not proxies or urllib.request.proxy_bypass(parsed.hostname or ""):
            return None
    except Exception:  # noqa: BLE001 - unreadable proxy settings: connect directly
        return None
    proxy = proxies.get(parsed.scheme) or proxies.get("https") or proxies.get("http")
    if proxy and "://" not in proxy:
        proxy = f"http://{proxy}"  # Windows' setting is often just host:port
    return proxy or None


def _proxied_client(proxy: str, headers: dict, timeout_s: float, allow_private: bool,
                    deadline: float):  # fmt: skip
    """A client that goes through ``proxy``. The proxy looks names up itself, so the address
    can't be pinned; every hop's host is still checked here first (refused if it resolves to a
    local or private address), and a name only the proxy can resolve is let through. The
    proxy can't reach this computer's own services (its localhost is its own)."""
    import httpx

    def check(request: httpx.Request) -> None:
        if _now() > deadline:
            raise httpx.TimeoutException("the deadline passed", request=request)
        _check_host(request.url.host, allow_private, unresolved_ok=True)

    return httpx.Client(headers=headers, follow_redirects=True, proxy=proxy, trust_env=False,
                        timeout=httpx.Timeout(timeout_s, connect=10.0),
                        event_hooks={"request": [check]})  # fmt: skip


def fetch_url(
    url: str, allow_private: bool = False, timeout_s: float = 30.0, deadline_s: float | None = None
) -> SourceDoc:
    """``timeout_s`` bounds each read; ``deadline_s`` (default ``DEADLINE_S``) the whole fetch,
    so a server that sends a byte now and then can't keep it going. A page that doesn't come
    is asked for again (``FETCH_TRIES``)."""
    import httpx

    try:
        parsed = urlparse(url)
        httpx.URL(url)  # as strict as the request will be ("http://site.com:x", a stray tab)
    except (ValueError, httpx.InvalidURL):
        parsed = None
    if parsed is None or parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise SourceError(
            f"That isn't a web address the app can open: {url}. Only http:// and https:// "
            "addresses work."
        )
    limit = DEADLINE_S if deadline_s is None else deadline_s
    for attempt in range(FETCH_TRIES):
        try:
            body, ctype, encoding, final = _fetch_once(url, allow_private, timeout_s, limit)
            break
        except _TryAgain as e:
            if attempt == FETCH_TRIES - 1:
                raise SourceError(str(e)) from e
            _sleep(FETCH_PAUSES_S[min(attempt, len(FETCH_PAUSES_S) - 1)])
    if ctype == "application/pdf" or str(final).lower().endswith(".pdf"):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "page.pdf"
            p.write_bytes(bytes(body))
            text, title = _pdf_to_text(p, str(final)), Path(parsed.path).stem or parsed.hostname
    elif ctype in ("text/plain", "text/markdown"):
        text, title = _sent_text(bytes(body), encoding, html=False), parsed.hostname
    else:
        title, text = _html_to_text(_sent_text(bytes(body), encoding, html=True), str(final))
        title = title or parsed.hostname
    text = normalize_text(text)
    if not text:
        raise SourceError(f"There's no text at {final}. Check the address. " + PASTE_INSTEAD)
    return SourceDoc(title, text, str(final))


class _TryAgain(SourceError):
    """The page didn't come this time (no connection, a timeout, a busy site): worth asking
    again. Its message is the one the user sees if it never comes."""


def _fetch_once(url: str, allow_private: bool, timeout_s: float, limit: float):
    """One try at ``url``: (body, content type, the character set the site names ("" if none),
    final address)."""
    import httpx

    headers = {"User-Agent": USER_AGENT, "Accept": "text/html,application/pdf,text/plain"}
    deadline = _now() + limit
    too_slow = (f"{url} took longer than {limit:g} seconds to download. Try again later. "
                + PASTE_INSTEAD)  # fmt: skip
    no_answer = (f"The app couldn't get {url}. Check the address and the internet connection, "
                 "then try again. " + PASTE_INSTEAD)  # fmt: skip

    proxy = _system_proxy(url)
    if proxy:
        client = _proxied_client(proxy, headers, timeout_s, allow_private, deadline)
    else:
        client = httpx.Client(
            headers=headers,
            follow_redirects=True,
            timeout=httpx.Timeout(timeout_s, connect=10.0),
            transport=_pinned_transport(allow_private, deadline, timeout_s),
            trust_env=False,  # proxies are chosen above, by _system_proxy
        )
    try:
        with client, client.stream("GET", url) as r:
            code = r.status_code
            if code == 429 or code >= 500:
                raise _TryAgain(
                    f"The website didn't send {url}: it answered with error {code} and may be "
                    "busy. Try again in a few minutes. " + PASTE_INSTEAD
                )
            if code in (401, 403):
                raise SourceError(
                    f"The website won't give {url} to the app (error {code}): it may want a "
                    "login, or it turns programs away. " + PASTE_INSTEAD
                )
            if code in (404, 410):
                raise SourceError(
                    f"The website says there is no page at {url} (error {code}). Check the address."
                )
            if code >= 400:
                raise SourceError(
                    f"The website wouldn't send {url} (error {code}). Check the address. "
                    + PASTE_INSTEAD
                )
            final = r.url
            body = bytearray()
            for chunk in r.iter_bytes():
                body += chunk
                if len(body) > MAX_BYTES:
                    raise SourceError(
                        f"{url} is larger than {MAX_BYTES // 1_000_000} MB, too big for a source. "
                        "Paste in the part you want instead."
                    )
                if _now() > deadline:
                    raise SourceError(too_slow)
            ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
            encoding = r.charset_encoding or ""
    except httpx.TimeoutException as e:
        if _now() >= deadline:  # a whole minute already: another wouldn't be kind
            raise SourceError(too_slow) from e
        raise _TryAgain(no_answer) from e
    except httpx.HTTPError as e:
        raise _TryAgain(no_answer) from e
    return body, ctype, encoding, final


def pasted_text(text: str) -> SourceDoc:
    if not text.strip():
        raise SourceError("A source is empty. Add its text, file, or web address, or remove it.")
    return SourceDoc("pasted text", normalize_text(text), "pasted text")


def load_source(item: str, allow_private: bool = False) -> SourceDoc:
    """A URL, an existing file path, or (otherwise) pasted text."""
    item = item.strip()
    if re.match(r"^https?://", item, re.I):
        return fetch_url(item, allow_private)
    if len(item) < 260 and "\n" not in item:
        p = Path(item).expanduser()
        if p.suffix.lower() in FILE_TYPES and p.exists():
            return read_file(p)
    return pasted_text(item)


# --- originality ---------------------------------------------------------------------------
_TOKEN = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")


def _tokens(text: str) -> list[str]:
    # curly and straight apostrophes are the same word: "didn’t" is "didn't"
    return _TOKEN.findall(re.sub("[‘’ʼ]", "'", text.lower()))


def verbatim_runs(text: str, sources: list[SourceDoc], n: int = 12) -> list[str]:
    """Word runs of >= ``n`` words in ``text`` copied verbatim from a source (case and
    punctuation ignored), merged where they overlap. Returned as normalized word strings."""
    grams = set()
    for s in sources:
        toks = _tokens(s.text)
        grams.update(tuple(toks[i : i + n]) for i in range(len(toks) - n + 1))
    toks = _tokens(text)
    hits = [i for i in range(len(toks) - n + 1) if tuple(toks[i : i + n]) in grams]
    runs, start, end = [], None, None
    for i in hits:
        if start is not None and i <= end:
            end = i + n
        else:
            if start is not None:
                runs.append(" ".join(toks[start:end]))
            start, end = i, i + n
    if start is not None:
        runs.append(" ".join(toks[start:end]))
    return runs


def contains_run(line: str, run: str) -> bool:
    """Whether ``line`` contains part of a run: any 6 consecutive words of it."""
    lt, rt = " ".join(_tokens(line)), run.split()
    return any(" ".join(rt[i : i + 6]) in lt for i in range(max(1, len(rt) - 5)))
