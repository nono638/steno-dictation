"""API keys for cloud services (Anthropic, OpenAI, RunPod), handled carefully.

Lookup order per key: the process environment (``ANTHROPIC_API_KEY`` / ``OPENAI_API_KEY`` /
``RUNPOD_API_KEY``, the SDKs' own convention), then the system's credential store, then the
keys file.

The credential store (since 2026-11-17, ``keyring``) is Windows Credential Manager: Windows
encrypts it with DPAPI, tied to the user's Windows login, so a copied file or another account
can't read the keys. (macOS: Keychain; Linux: Secret Service, when one is running.) Keys are
saved there. A key put in the plain-text keys file moves to the store the next time the key is
read, replacing the one stored before, and its line is removed from the file.

The keys file is the fallback where no store works (e.g. a Linux box without one), and the
only place used when ``STENO_KEYS_FILE`` is set (tests, and people who want a file). It lives
in the per-user config folder, outside any project:
  Windows  %APPDATA%\\steno-dictation\\keys.env
  macOS    ~/Library/Application Support/steno-dictation/keys.env
  Linux    $XDG_CONFIG_HOME/steno-dictation/keys.env (default ~/.config/...)

Keys are never written into ``os.environ`` (child processes such as TTS workers would inherit
them), never logged, and are masked whenever shown. ``KEYS_HELP`` is the user-facing guidance,
shared by the CLI (``steno keys``) and, later, the GUI.
"""

import os
import re
import stat
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

APP_DIR_NAME = "steno-dictation"
KEYS_FILENAME = "keys.env"


@dataclass(frozen=True)
class KeySpec:
    provider: str
    env_var: str
    prefix: str  # expected key prefix, for a sanity warning only
    console: str


KEY_SPECS = {
    "anthropic": KeySpec(
        "anthropic", "ANTHROPIC_API_KEY", "sk-ant-", "https://console.anthropic.com/settings/keys"
    ),
    "openai": KeySpec("openai", "OPENAI_API_KEY", "sk-", "https://platform.openai.com/api-keys"),
    # rented cloud GPUs (service/runpod.py); not a script writer
    "runpod": KeySpec(
        "runpod", "RUNPOD_API_KEY", "rpa_", "https://console.runpod.io/user/credentials"
    ),
}
WRITER_PROVIDERS = ("anthropic", "openai")  # the keys that let a cloud model write scripts
_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Z][A-Z0-9_]*)\s*=\s*(.*?)\s*$")


class Secret:
    """A string that never shows itself in repr/str/logs. ``reveal()`` only at the SDK call."""

    __slots__ = ("_value",)

    def __init__(self, value: str):
        self._value = value

    def reveal(self) -> str:
        return self._value

    def masked(self) -> str:
        v = self._value
        head = next((s.prefix for s in KEY_SPECS.values() if v.startswith(s.prefix)), "")
        return f"{head or v[:2]}…{v[-4:]}" if len(v) > 12 else "…"

    def __repr__(self) -> str:
        return f"Secret({self.masked()})"

    __str__ = __repr__

    def __eq__(self, other) -> bool:
        return isinstance(other, Secret) and other._value == self._value

    def __hash__(self) -> int:
        return hash(self._value)


@dataclass
class KeyStatus:
    provider: str
    secret: Secret | None
    source: str  # "environment", the file path, or "not set"
    warnings: list[str] = field(default_factory=list)


def config_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / APP_DIR_NAME


def keys_file() -> Path:
    override = os.environ.get("STENO_KEYS_FILE")
    return Path(override).expanduser() if override else config_dir() / KEYS_FILENAME


VAULT_SERVICE = "Steno Dictation Generator"  # the name shown in Windows Credential Manager
VAULT_NAME = "Windows Credential Manager" if sys.platform == "win32" else "the system keychain"


def _vault():
    """The ``keyring`` module when a real credential store works here, else None. Not used
    when ``STENO_KEYS_FILE`` is set: then the file is the only place (tests use that)."""
    if os.environ.get("STENO_KEYS_FILE"):
        return None
    try:
        import keyring
        from keyring.backends import fail

        backend = keyring.get_keyring()
        if isinstance(backend, fail.Keyring) or "null" in type(backend).__name__.lower():
            return None
        if getattr(backend, "priority", 1) <= 0:
            return None
        return keyring
    except Exception:  # no keyring, or a broken backend: the file still works
        return None


def _vault_get(spec: "KeySpec") -> str | None:
    vault = _vault()
    if vault is None:
        return None
    try:
        value = vault.get_password(VAULT_SERVICE, spec.env_var) or None
    except Exception:
        return None
    if value:
        _VAULT_SEEN.add(value)
    return value


def _vault_set(spec: "KeySpec", value: str) -> bool:
    vault = _vault()
    if vault is None:
        return False
    try:
        vault.set_password(VAULT_SERVICE, spec.env_var, value)
        ok = vault.get_password(VAULT_SERVICE, spec.env_var) == value
    except Exception:
        return False
    if ok:
        _VAULT_SEEN.add(value)
    return ok


def forget_all() -> bool:
    """Delete this app's keys, and nothing else, from the credential store: for uninstalling
    (``forget_keys``). False if one may still be there."""
    vault = _vault()
    if vault is None:
        return False
    gone = True
    for spec in KEY_SPECS.values():
        try:
            if vault.get_password(VAULT_SERVICE, spec.env_var) is not None:
                vault.delete_password(VAULT_SERVICE, spec.env_var)
                gone = gone and vault.get_password(VAULT_SERVICE, spec.env_var) is None
        except Exception:  # noqa: BLE001 - go on to the others; the caller says what to do
            gone = False
    return gone


def key_location() -> str:
    """Where a newly saved key goes, in words for the user."""
    return VAULT_NAME if _vault() is not None else str(keys_file())


def _bare_key_name(line: str) -> str | None:
    """The variable a line that's only a key belongs to, told by how it starts (the name and
    "=" left out: "sk-ant-..." is ANTHROPIC_API_KEY), else None."""
    line = line.strip().strip("\"'")
    if not line or re.search(r"[\s=]", line):
        return None
    for spec in sorted(KEY_SPECS.values(), key=lambda s: -len(s.prefix)):  # sk-ant- before sk-
        if line.startswith(spec.prefix) and len(line) > len(spec.prefix) + 8:
            return spec.env_var
    return None


def parse_keys_file(text: str) -> tuple[dict[str, str], list[str]]:
    """``KEY=value`` lines; ``#`` comments; optional quotes. A line that's only a key counts
    for the service its start names (``_bare_key_name``). Unknown names are reported."""
    known = {s.env_var for s in KEY_SPECS.values()}
    values, warnings = {}, []
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = _LINE_RE.match(line)
        if not m:
            if bare := _bare_key_name(line):
                values.setdefault(bare, line.strip("\"'"))  # a NAME=value line wins
                continue
            warnings.append(f"line {n}: not KEY=value, ignored")
            continue
        name, value = m.groups()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if name not in known:
            warnings.append(f"line {n}: unknown name {name}, ignored")
        elif value:
            values[name] = value
    return values, warnings


def file_warnings(path: Path) -> list[str]:
    out = []
    if sys.platform != "win32":
        mode = path.stat().st_mode
        if mode & (stat.S_IRWXG | stat.S_IRWXO):
            out.append(f"{path} is readable by other users; run: chmod 600 '{path}'")
    if _in_unignored_git_tree(path):
        out.append(
            f"{path} is inside a git repository and not ignored. It could be committed and "
            "pushed. Move it to the default location or add it to .gitignore."
        )
    return out


def _in_unignored_git_tree(path: Path) -> bool:
    if not any((p / ".git").exists() for p in path.resolve().parents):
        return False
    try:
        r = subprocess.run(
            ["git", "check-ignore", "-q", str(path)],
            cwd=path.parent,
            capture_output=True,
            timeout=10,
            **({"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}),
        )
    except (OSError, subprocess.TimeoutExpired):
        return True  # can't tell: warn
    return r.returncode != 0  # 0 = ignored


def _read_text(path: Path) -> str:
    """The keys file as text: UTF-8, or UTF-16 (Notepad's "Unicode"), which keys survive."""
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    return raw.decode("utf-8-sig", errors="replace")


def _read_file(path: Path) -> tuple[dict[str, str], list[str]]:
    if not path.exists():
        return {}, []
    values, warnings = parse_keys_file(_read_text(path))
    return values, warnings + file_warnings(path)


def key_status(provider: str) -> KeyStatus:
    spec = KEY_SPECS[provider]
    path = keys_file()
    values, warnings = _read_file(path)
    env = os.environ.get(spec.env_var)
    if env:
        secret, source = Secret(env), "environment"
        if spec.env_var in values:
            warnings.append(f"{spec.env_var} is set in the environment; the file's value is unused")
    elif value := values.get(spec.env_var):  # newer than a stored one: saving clears the file
        secret, source = Secret(value), str(path)
        if _vault_get(spec) == value or _vault_set(spec, value):  # move it out of the plain text
            try:
                _remove_from_file(spec)
                source = VAULT_NAME
            except OSError:
                warnings.append(
                    f"{spec.env_var} couldn't be removed from {path}, so it's still there as "
                    "plain text, and it's used instead of any other saved key. Delete its line."
                )
    elif (stored := _vault_get(spec)) is not None:
        secret, source = Secret(stored), VAULT_NAME
    else:
        return KeyStatus(provider, None, "not set", warnings)
    if not secret.reveal().startswith(spec.prefix):
        warnings.append(
            f"{spec.env_var} doesn't start with {spec.prefix!r}; check it was pasted whole"
        )
    if re.search(r"\s", secret.reveal()):
        warnings.append(f"{spec.env_var} contains whitespace; check it was pasted correctly")
    return KeyStatus(provider, secret, source, warnings)


def get_key(provider: str) -> Secret:
    st = key_status(provider)
    if st.secret is None:
        spec = KEY_SPECS[provider]
        raise LookupError(
            f"No {provider} API key. Run `steno keys set {provider}` (stores it in "
            f"{key_location()}), or set {spec.env_var}. See `steno keys help`."
        )
    return st.secret


TEMPLATE = """\
# Steno Dictation Generator: API keys for the cloud script writers (Claude, ChatGPT) and
# RunPod. You only need this if you use one of them.
#
# The easy way: in the app, Settings -> Cloud script writers -> "Set the Claude key..." and
# paste it there. Or put it in this file:
#
#   1. Paste your key on a line of its own below (no "#" in front), either with its name,
#      like: ANTHROPIC_API_KEY=sk-ant-...   or on its own, like: sk-ant-...
#      (The app tells the services apart by how the key starts: sk-ant- is Claude,
#      sk- is ChatGPT/OpenAI, rpa_ is RunPod.)
#   2. Save this file (keep the name keys.env, in this folder).
#   3. Open the app. The first time it uses the key, it moves it into Windows Credential
#      Manager (encrypted for your Windows sign-in) and removes it from this file.
#
# Keep it private: never email it, paste it in a chat, or copy this file to a shared or
# synced folder. Use a key just for this app, with a spending limit set on the company's
# website, and if it's ever exposed, cancel it there and make a new one.

"""


def init_keys_file() -> tuple[Path, bool]:
    """Create the template (no keys) with owner-only permissions. Never overwrites."""
    path = keys_file()
    if path.exists():
        return path, False
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(TEMPLATE)
    return path, True


def store_key(provider: str, value: str) -> str:
    """Save one key: in the credential store when there is one (and then remove any copy from
    the plain-text file), else in the keys file. Returns where it went, in words. OSError if the
    file can't be changed: a key left in it still wins (``key_status``), so this one isn't saved."""
    spec = KEY_SPECS[provider]
    value = value.strip()
    if not value or re.search(r"\s", value):
        raise ValueError("key is empty or contains whitespace")
    if _vault_set(spec, value):
        _remove_from_file(spec)
        return VAULT_NAME
    path, _ = init_keys_file()
    _write_line(path, spec, f"{spec.env_var}={value}")
    return str(path)


def _write_line(path: Path, spec: KeySpec, new: str | None) -> None:
    """Replace the key's line in the file (``None``: remove it), keeping the other lines."""
    lines = _read_text(path).splitlines()
    pat = re.compile(rf"^\s*#?\s*(?:export\s+)?{spec.env_var}\s*=")
    out, done = [], False
    for line in lines:
        if pat.match(line) or _bare_key_name(line) == spec.env_var:  # (a key on its own too)
            if new is not None and not done:
                out.append(new)
            done = True
        else:
            out.append(line)
    if new is not None and not done:
        out.append(new)
    tmp = path.with_suffix(".tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(out).rstrip("\n") + "\n")
        os.replace(tmp, path)
    finally:  # the file couldn't be changed: no second copy of the keys stays next to it
        tmp.unlink(missing_ok=True)
    _FILE_CACHE.clear()


def _remove_from_file(spec: KeySpec) -> None:
    path = keys_file()
    if path.exists() and spec.env_var in _read_file(path)[0]:
        _write_line(path, spec, None)


_KEYLIKE = re.compile(r"\b(?:sk-(?:ant-|proj-)?|hf_|AIza|xai-|gsk_|rpa_)[A-Za-z0-9_\-]{12,}")
_URL_LOGIN = re.compile(r"(?<=://)[^/\s:@]+:[^/\s@]+(?=@)")  # https://user:password@host
_URL_SECRET = re.compile(r"(?i)([?&](?:api[_-]?key|key|token|access_token|secret|password)=)"
                         r"[^&\s\"']+")  # fmt: skip


def redact(text: str) -> str:
    """``text`` with API keys masked: the stored keys themselves, anything shaped like a key, and
    logins or keys in a web address. For logs and problem reports that leave this computer."""
    text = _URL_LOGIN.sub("…", text)
    text = _URL_SECRET.sub(r"\1…", text)
    for value in _stored_values():
        if len(value) >= 8:
            secret = Secret(value)
            text = text.replace(secret.reveal(), secret.masked())
    return _KEYLIKE.sub(lambda m: Secret(m.group(0)).masked(), text)


_FILE_CACHE: dict = {}  # keys file -> ((mtime_ns, size), its values)


def _stored_values() -> list[str]:
    """The keys as set now (environment, then the keys file). ``redact`` runs for every log
    line, so this reads the file only when it changed and skips ``file_warnings`` (which may
    start ``git``)."""
    path = keys_file()
    try:
        st = path.stat()
        stamp = (st.st_mtime_ns, st.st_size)
        cached = _FILE_CACHE.get(path)
        if cached is None or cached[0] != stamp:
            cached = (stamp, parse_keys_file(_read_text(path))[0])
            _FILE_CACHE.clear()
            _FILE_CACHE[path] = cached
        values = cached[1]
    except (OSError, ValueError):  # no file, unreadable, or not text
        values = {}
    out = []
    for spec in KEY_SPECS.values():
        value = os.environ.get(spec.env_var) or values.get(spec.env_var)
        if value:
            out.append(value)
    out += [v for v in _VAULT_SEEN if v not in out]
    return out


_VAULT_SEEN: set[str] = set()  # keys read from the store this session, for ``redact``


def looks_like_key(value: str) -> bool:
    """For refusing keys pasted into job files or settings that might be shared."""
    return bool(re.search(r"\b(?:sk-(?:ant-|proj-)?|rpa_)[A-Za-z0-9_\-]{16,}", value))


KEYS_HELP = """\
Using cloud AI models (Claude, OpenAI) with your own API keys
================================================================
Local models through Ollama need no key, and nothing leaves your computer. A key is needed
only if you choose a cloud provider for script writing.

1. Get a key
   - Claude:  https://console.anthropic.com/settings/keys
   - OpenAI:  https://platform.openai.com/api-keys
   Make a NEW key just for this app and name it (e.g. "steno-dictation"). That way you can
   revoke it without breaking anything else.

2. Limit the damage a leaked key could do
   - Set a monthly spending limit or budget alert in the provider's console.
   - OpenAI: create the key inside a dedicated project, with only the permissions it needs.
   - Claude: put the key in a workspace with a spend limit.

3. Store it with `steno keys set anthropic` (or `openai`, `runpod`)
   It asks for the key without showing it and saves it in:
       {where}
   On Windows that's Windows Credential Manager: encrypted by Windows for your sign-in, so
   another account or a copy of your files can't read it. (Where there's no such store, a
   file in your user folder, outside every project folder, is used instead.) You can also set
   the environment variable ANTHROPIC_API_KEY / OPENAI_API_KEY / RUNPOD_API_KEY, which takes
   precedence. A key in the older plain-text file ({path}) moves to the store the first time
   it's used.

4. Never
   - type a key directly in a command (it is saved in your shell history)
   - paste it into job files, scripts, chat messages, email, or screenshots
   - keep it in a cloud-synced folder (OneDrive, Dropbox, iCloud) or a git repository
   - share the keys file; each person should use their own key

5. If a key might have been exposed: revoke it in the console immediately, create a new
   one, run `steno keys set ...` again, and check the console's usage page for charges.

6. Privacy: with a cloud provider, your scenario, keywords, and guidance text are sent to
   that company to write the script. Student transcripts and grading never leave your
   computer. Choose Ollama (local) if that matters for a job.

Check what is configured (keys are shown masked): `steno keys`
"""


def keys_help() -> str:
    return KEYS_HELP.format(path=keys_file(), where=key_location())
