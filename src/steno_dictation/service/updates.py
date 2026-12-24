"""Compares this version with the newest GitHub release: Help → Check for updates (2026-11-01),
and by itself about twice a week while the app is open (2026-12-24; Settings → Updates turns
that off). It only tells the user: nothing is downloaded or installed.

``REPO`` is set once the public repository exists ("owner/name"); until then the menu item is
hidden and nothing is checked. Sends nothing but the request for the latest release.
"""

from dataclasses import dataclass

REPO = "nono638/steno-dictation"
CHECK_EVERY_S = 3.5 * 24 * 3600  # about twice a week


@dataclass(frozen=True)
class Update:
    current: str
    latest: str
    url: str

    @property
    def newer(self) -> bool:
        return _key(self.latest) > _key(self.current)


def _key(version: str) -> tuple:
    """``1.2.0`` → ((1, 2, 0), 1). Each part's leading digits count ("0-beta2" is 0, not 2), and
    anything after them makes it a pre-release, which comes before the release itself."""
    parts, final = [], 1
    for bit in version.strip().lstrip("vV").split("."):
        digits = len(bit) - len(bit.lstrip("0123456789"))
        parts.append(int(bit[:digits]) if digits else 0)
        if bit[digits:]:
            final = 0
            break  # "1.0-rc.2": the rest names the pre-release
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()  # 1.2 == 1.2.0
    return tuple(parts), final


def due(last: object, now: float) -> bool:
    """Whether to check again by itself. ``last``: when GitHub last answered (seconds since
    1970), from the settings file: missing, damaged, or in the future (the clock was wrong)
    counts as never."""
    if isinstance(last, bool) or not isinstance(last, int | float):
        return True
    return not 0 <= now - last < CHECK_EVERY_S


def current_version() -> str:
    from steno_dictation import __version__

    return __version__


def check(repo: str = REPO, timeout: float = 10.0) -> Update:
    """The newest release. Raises ``httpx.HTTPError`` when GitHub can't be reached. GitHub
    answers 404 when nothing is released yet (only drafts or test versions): then this version
    counts as the newest."""
    import httpx

    r = httpx.get(f"https://api.github.com/repos/{repo}/releases/latest", timeout=timeout,
                  headers={"Accept": "application/vnd.github+json"})  # fmt: skip
    if r.status_code == 404:
        this = current_version()
        return Update(this, this, f"https://github.com/{repo}/releases")
    r.raise_for_status()
    data = r.json()
    return Update(current_version(), str(data.get("tag_name", "0")),
                  str(data.get("html_url", f"https://github.com/{repo}/releases")))  # fmt: skip
