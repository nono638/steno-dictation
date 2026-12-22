"""How much the installer's environment download is, for its progress bar (build.ps1 runs this).

  python installer/download_size.py <uv.lock> <export.txt> <out.txt>

<export.txt> is `uv export --no-default-groups ... --format requirements.txt`: the packages a
release installs. For each one (on this machine's platform, which is the release's: Windows
x64, Python 3.12) it adds up
- the download: the size of the wheel uv picks, from the lock file (or the server, for the
  PyTorch index and direct URLs, which the lock doesn't size);
- the unpacked size: the files of the same version installed in this checkout's .venv
  (uv unpacks each wheel into its cache while downloading, and Setup's progress helper
  measures that; install-progress.ps1).
Writes "<unpacked bytes> <download bytes>" to <out.txt>.
"""

from __future__ import annotations

import sys
import tomllib
from importlib import metadata
from pathlib import Path
from urllib.parse import unquote, urlparse

from packaging.markers import Marker
from packaging.tags import Tag, sys_tags
from packaging.utils import canonicalize_name, parse_wheel_filename

# unpacked / downloaded, for a package whose sizes aren't both known (measured: PySide6 2.8)
FALLBACK_RATIO = 2.5


def needed(export: str) -> list[str]:
    """Names of the packages in a requirements export that install on this machine."""
    names = []
    for line in export.splitlines():
        line = line.strip()
        if not line or line.startswith(("#", "-")):
            continue
        spec, _, marker = line.partition(";")
        if marker.strip() and not Marker(marker.strip()).evaluate():
            continue
        name = spec.split("==")[0].split("@")[0].strip()
        names.append(str(canonicalize_name(name)))
    return names


def _versions(export: str) -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for line in export.splitlines():
        spec = line.partition(";")[0].strip()
        if "==" in spec:
            name, version = spec.split("==", 1)
            out[str(canonicalize_name(name))] = version.strip()
    return out


def best_wheel(package: dict, tags: list[Tag]) -> dict | None:
    """The wheel uv would download for this lock entry (the best tag match); its sdist if it
    has no wheels; None if nothing fits this machine."""
    rank = {tag: i for i, tag in enumerate(tags)}
    best: tuple[int, dict] | None = None
    for wheel in package.get("wheels", []):
        filename = unquote(Path(urlparse(wheel["url"]).path).name)
        _, _, _, wheel_tags = parse_wheel_filename(filename)
        ranks = [rank[t] for t in wheel_tags if t in rank]
        if ranks and (best is None or min(ranks) < best[0]):
            best = (min(ranks), wheel)
    if best is None:
        return None if package.get("wheels") else package.get("sdist")
    return best[1]


def remote_size(url: str) -> int | None:
    """The file's size from the server (the PyTorch index and direct URLs aren't sized in the
    lock), or None if it can't be asked."""
    import httpx

    try:
        response = httpx.head(url, follow_redirects=True, timeout=30)
        response.raise_for_status()
        return int(response.headers["content-length"])
    except (httpx.HTTPError, KeyError, ValueError):
        return None


def wheel_size(package: dict, tags: list[Tag], ask=remote_size) -> int | None:
    """Download size of what uv fetches for this lock entry, or None if unknown."""
    wheel = best_wheel(package, tags)
    if wheel is None:
        return None
    if wheel.get("size") is not None:
        return wheel["size"]
    return ask(wheel["url"]) if "url" in wheel else None


def installed_size(name: str, version: str | None) -> int | None:
    """Bytes of this package's files as installed in the running environment, or None if it
    isn't installed at this version."""
    try:
        dist = metadata.distribution(name)
    except metadata.PackageNotFoundError:
        return None
    if version is not None and dist.version != version:
        return None
    return sum(f.size or 0 for f in dist.files or [])


def sizes(lock: dict, export: str, tags: list[Tag] | None = None,
          unpacked=installed_size, ask=remote_size) -> tuple[int, int]:  # fmt: skip
    """(unpacked bytes, download bytes) of everything the export installs here."""
    tags = list(sys_tags()) if tags is None else tags
    versions = _versions(export)
    by_name: dict[str, list[dict]] = {}
    for package in lock.get("package", []):
        by_name.setdefault(str(canonicalize_name(package["name"])), []).append(package)
    pairs: list[tuple[int | None, int | None]] = []
    for name in needed(export):
        version = versions.get(name)
        candidates = [p for p in by_name.get(name, [])
                      if version is None or p.get("version") == version]  # fmt: skip
        down = wheel_size(candidates[0], tags, ask) if candidates else None
        pairs.append((unpacked(name, version), down))
    known = [(u, d) for u, d in pairs if u and d]
    ratio = sum(u for u, _ in known) / sum(d for _, d in known) if known else FALLBACK_RATIO
    total_unpacked = total_down = 0
    for u, d in pairs:
        if u is None and d is None:
            continue
        total_unpacked += u if u is not None else round(d * ratio)
        total_down += d if d is not None else round(u / ratio)
    return total_unpacked, total_down


def main(argv: list[str]) -> int:
    lock_path, export_path, out_path = argv
    lock = tomllib.loads(Path(lock_path).read_text(encoding="utf-8"))
    export = Path(export_path).read_text(encoding="utf-8-sig")
    unpacked, down = sizes(lock, export)
    Path(out_path).write_text(f"{unpacked} {down}\n", encoding="ascii")
    print(f"download {down / 1e9:.2f} GB, unpacked {unpacked / 1e9:.2f} GB")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
