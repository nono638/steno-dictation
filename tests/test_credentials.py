from pathlib import Path

import pytest

from steno_dictation import credentials as cr

FAKE_ANT = "sk-ant-api03-" + "x" * 40 + "WXYZ"
FAKE_OAI = "sk-proj-" + "y" * 40 + "abcd"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Never touch the real keys file or real environment keys."""
    monkeypatch.setenv("STENO_KEYS_FILE", str(tmp_path / "keys.env"))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    return tmp_path / "keys.env"


def test_secret_never_shows_value():
    s = cr.Secret(FAKE_ANT)
    assert FAKE_ANT not in repr(s) and FAKE_ANT not in str(s) and FAKE_ANT not in f"{s}"
    assert s.masked() == "sk-ant-…WXYZ"
    assert s.reveal() == FAKE_ANT


def test_parse_keys_file_quotes_comments_unknown():
    values, warnings = cr.parse_keys_file(
        f'# comment\nANTHROPIC_API_KEY="{FAKE_ANT}"\nexport OPENAI_API_KEY={FAKE_OAI}\n'
        "OTHER_THING=1\nnot a line\n# OPENAI_API_KEY=sk-commented\n"
    )
    assert values == {"ANTHROPIC_API_KEY": FAKE_ANT, "OPENAI_API_KEY": FAKE_OAI}
    assert any("unknown name OTHER_THING" in w for w in warnings)
    assert any("not KEY=value" in w for w in warnings)


def test_init_never_overwrites_and_has_no_keys(isolated):
    path, created = cr.init_keys_file()
    assert created and path == isolated
    assert cr.parse_keys_file(path.read_text())[0] == {}
    path.write_text("ANTHROPIC_API_KEY=" + FAKE_ANT)
    assert cr.init_keys_file() == (path, False)
    assert FAKE_ANT in path.read_text()


def test_store_key_replaces_template_line_and_keeps_others(isolated):
    cr.store_key("openai", FAKE_OAI)
    cr.store_key("anthropic", FAKE_ANT)
    cr.store_key("anthropic", FAKE_ANT.replace("WXYZ", "QRST"))
    values, _ = cr.parse_keys_file(isolated.read_text())
    assert values == {
        "ANTHROPIC_API_KEY": FAKE_ANT.replace("WXYZ", "QRST"),
        "OPENAI_API_KEY": FAKE_OAI,
    }
    lines = isolated.read_text().splitlines()
    assert sum(ln.startswith("ANTHROPIC_API_KEY=") for ln in lines) == 1
    assert [ln for ln in lines if ln.startswith("#")] == [  # the instructions stay whole
        ln for ln in cr.TEMPLATE.splitlines() if ln.startswith("#")]  # fmt: skip


@pytest.mark.parametrize("value", ["sk-has space", "   ", ""])
def test_an_empty_key_or_one_with_spaces_is_never_saved(isolated, value):
    with pytest.raises(ValueError, match="empty or contains whitespace"):
        cr.store_key("openai", value)
    assert not isolated.exists()


def test_environment_wins_and_file_value_is_reported_unused(isolated, monkeypatch):
    cr.store_key("anthropic", FAKE_ANT)
    st = cr.key_status("anthropic")
    assert st.secret == cr.Secret(FAKE_ANT) and st.source == str(isolated)
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_ANT.replace("WXYZ", "ENVV"))
    st = cr.key_status("anthropic")
    assert st.source == "environment" and st.secret.masked().endswith("ENVV")
    assert any("file's value is unused" in w for w in st.warnings)


def test_missing_key_message_points_to_safe_setup():
    with pytest.raises(LookupError, match="steno keys set openai"):
        cr.get_key("openai")


def test_wrong_prefix_warns(isolated):
    isolated.write_text("ANTHROPIC_API_KEY=sk-proj-" + "z" * 30)
    assert any("doesn't start with 'sk-ant-'" in w for w in cr.key_status("anthropic").warnings)


def test_looks_like_key():
    assert cr.looks_like_key(f"api_key: {FAKE_ANT}")
    assert cr.looks_like_key(FAKE_OAI)
    assert not cr.looks_like_key("ask-me about blood spatter")
    assert not cr.looks_like_key("sk-short")


def test_keys_file_not_in_git_tree_by_default():
    assert not cr._in_unignored_git_tree(cr.config_dir() / cr.KEYS_FILENAME)


def test_help_mentions_location_and_rotation():
    text = cr.keys_help()
    assert str(cr.keys_file()) in text and "revoke" in text and "spending limit" in text


def test_secrets_compare_by_value_but_never_equal_a_plain_string():
    assert len({cr.Secret(FAKE_ANT), cr.Secret(FAKE_ANT), cr.Secret(FAKE_OAI)}) == 2
    assert cr.Secret(FAKE_ANT) != FAKE_ANT


def test_short_and_unknown_secrets_mask_without_leaking():
    assert cr.Secret("sk-tiny").masked() == "…"
    other = "hf_" + "q" * 20 + "9876"
    assert cr.Secret(other).masked() == "hf…9876"


@pytest.mark.parametrize(
    ("platform", "env", "expected"),
    [
        ("win32", {"APPDATA": "C:/Users/a/AppData/Roaming"}, "C:/Users/a/AppData/Roaming"),
        ("win32", {}, "HOME/AppData/Roaming"),
        ("darwin", {}, "HOME/Library/Application Support"),
        ("linux", {"XDG_CONFIG_HOME": "/xdg"}, "/xdg"),
        ("linux", {}, "HOME/.config"),
    ],
)
def test_config_dir_is_the_per_user_folder_for_each_platform(monkeypatch, platform, env, expected):
    home = cr.Path("/home/someone")
    monkeypatch.setattr(cr.sys, "platform", platform)
    monkeypatch.setattr(cr.Path, "home", staticmethod(lambda: home))
    for name in ("APPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    want = cr.Path(expected.replace("HOME", str(home))) / "steno-dictation"
    assert cr.config_dir() == want


def test_keys_file_defaults_to_the_config_dir(monkeypatch):
    monkeypatch.delenv("STENO_KEYS_FILE")
    assert cr.keys_file() == cr.config_dir() / "keys.env"


class _Stat:
    def __init__(self, mode):
        self.st_mode = mode


class _FakePath:
    def __init__(self, mode):
        self.mode = mode

    def stat(self):
        return _Stat(self.mode)

    def __str__(self):
        return "/home/someone/.config/steno-dictation/keys.env"


@pytest.mark.parametrize(
    ("mode", "warned"), [(0o100644, True), (0o100640, True), (0o100600, False)]
)
def test_keys_file_readable_by_others_warns_on_posix(monkeypatch, mode, warned):
    monkeypatch.setattr(cr.sys, "platform", "linux")
    monkeypatch.setattr(cr, "_in_unignored_git_tree", lambda p: False)
    warnings = cr.file_warnings(_FakePath(mode))
    assert any("chmod 600" in w for w in warnings) == warned


@pytest.mark.skipif(cr.sys.platform == "win32", reason="POSIX permission bits")
def test_new_keys_files_are_owner_only(isolated):
    cr.store_key("anthropic", FAKE_ANT)
    assert isolated.stat().st_mode & 0o077 == 0


def test_keys_file_inside_an_unignored_git_repo_warns(tmp_path, monkeypatch):
    import shutil
    import subprocess

    if not shutil.which("git"):
        pytest.skip("git not installed")
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
    keys = repo / "keys.env"
    keys.write_text("ANTHROPIC_API_KEY=" + FAKE_ANT)
    monkeypatch.setenv("STENO_KEYS_FILE", str(keys))
    st = cr.key_status("anthropic")
    assert st.secret == cr.Secret(FAKE_ANT)
    assert any("inside a git repository" in w for w in st.warnings)
    (repo / ".gitignore").write_text("keys.env\n")
    assert not any("git repository" in w for w in cr.key_status("anthropic").warnings)


@pytest.mark.parametrize(
    "error", [OSError("git not found"), cr.subprocess.TimeoutExpired("git", 10)]
)
def test_git_check_that_cannot_run_errs_on_the_side_of_warning(tmp_path, monkeypatch, error):
    (tmp_path / ".git").mkdir()
    keys = tmp_path / "keys.env"
    keys.write_text("")

    def fail(*a, **k):
        raise error

    monkeypatch.setattr(cr.subprocess, "run", fail)
    assert cr._in_unignored_git_tree(keys)


def test_whitespace_inside_a_key_warns(isolated):
    isolated.write_text(f'OPENAI_API_KEY="{FAKE_OAI[:20]} {FAKE_OAI[20:]}"\n')
    assert any("contains whitespace" in w for w in cr.key_status("openai").warnings)


def test_get_key_reads_the_file_without_touching_the_environment(isolated):
    import os

    cr.store_key("openai", f"  {FAKE_OAI}\n")
    assert cr.get_key("openai") == cr.Secret(FAKE_OAI)
    assert "OPENAI_API_KEY" not in os.environ
    assert not any(FAKE_OAI in v for v in os.environ.values())


def test_store_key_appends_to_a_hand_written_file_and_drops_duplicates(isolated):
    isolated.write_text(
        "# my keys\nANTHROPIC_API_KEY=sk-ant-old1\n# ANTHROPIC_API_KEY=sk-ant-old2\n"
    )
    cr.store_key("openai", FAKE_OAI)
    cr.store_key("anthropic", FAKE_ANT)
    text = isolated.read_text()
    assert text.startswith("# my keys\n") and "old1" not in text and "old2" not in text
    assert cr.parse_keys_file(text)[0] == {
        "ANTHROPIC_API_KEY": FAKE_ANT,
        "OPENAI_API_KEY": FAKE_OAI,
    }
    assert not isolated.with_suffix(".tmp").exists()


def test_redact_masks_stored_keys_and_key_shaped_text(isolated, monkeypatch):
    odd = "custom-key-" + "k" * 30  # stored, but not key-shaped: only known by value
    isolated.write_text(f"ANTHROPIC_API_KEY={odd}\n")
    monkeypatch.setenv("OPENAI_API_KEY", FAKE_OAI)
    google = "AIza" + "g" * 30
    text = f"auth failed for {odd}; openai={FAKE_OAI}; also {google} and hf_{'h' * 20}"
    out = cr.redact(text)
    for leaked in (odd, FAKE_OAI, google, "h" * 20):
        assert leaked not in out
    assert "auth failed for" in out and "…" in out


def test_redact_leaves_ordinary_text_alone_with_tiny_stored_values(isolated):
    isolated.write_text("ANTHROPIC_API_KEY=a\n")
    assert cr.redact("a plain sentence about a case") == "a plain sentence about a case"


def test_redact_still_works_when_the_keys_file_cannot_be_read(isolated):
    isolated.write_text("ANTHROPIC_API_KEY=" + FAKE_ANT, encoding="utf-16")  # Notepad "Unicode"
    out = cr.redact(f"key {FAKE_ANT} in a crash report")
    assert FAKE_ANT not in out and "in a crash report" in out


def test_a_keys_file_saved_as_unicode_in_notepad_still_works(isolated):
    isolated.write_text("OPENAI_API_KEY=sk-first1234567890abcd\n", encoding="utf-16")
    assert cr.key_status("openai").secret.reveal() == "sk-first1234567890abcd"
    cr.store_key("anthropic", FAKE_ANT)  # rewrites it as UTF-8, keeping the other key
    assert cr.get_key("anthropic").reveal() == FAKE_ANT
    assert cr.get_key("openai").reveal() == "sk-first1234567890abcd"


def test_redact_survives_os_errors(monkeypatch):
    def broken(provider):
        raise PermissionError("locked")

    monkeypatch.setattr(cr, "key_status", broken)
    assert FAKE_OAI not in cr.redact(f"x {FAKE_OAI}")


def test_the_template_and_blank_lines_parse_quietly():
    assert cr.parse_keys_file(cr.TEMPLATE + "\n\n   \n") == ({}, [])


def test_keys_file_lines_are_read_one_by_one_and_quotes_only_when_paired():
    values, warnings = cr.parse_keys_file(
        f'not a line\nOPENAI_API_KEY={FAKE_OAI}\nANTHROPIC_API_KEY=""\n'
    )
    assert values == {"OPENAI_API_KEY": FAKE_OAI}  # a bad line doesn't stop the reading; "" = none
    assert warnings == ["line 1: not KEY=value, ignored"]
    values, _ = cr.parse_keys_file(f'ANTHROPIC_API_KEY="{FAKE_ANT}\n')  # a closing quote missing
    assert values == {"ANTHROPIC_API_KEY": f'"{FAKE_ANT}'}  # kept as typed (and warned about)


def test_a_key_on_its_own_line_counts_for_the_service_it_starts_with():
    """2026-11-22: a keys file with only the key in it (no ANTHROPIC_API_KEY=) was ignored."""
    values, warnings = cr.parse_keys_file(f"{FAKE_ANT}\n{FAKE_OAI}\nrpa_{'z' * 30}\n")
    assert values == {"ANTHROPIC_API_KEY": FAKE_ANT, "OPENAI_API_KEY": FAKE_OAI,
                      "RUNPOD_API_KEY": f"rpa_{'z' * 30}"}  # fmt: skip
    assert warnings == []
    assert cr.parse_keys_file(f'"{FAKE_ANT}"\n')[0] == {"ANTHROPIC_API_KEY": FAKE_ANT}


@pytest.mark.parametrize("order", ["bare first", "named first"])
def test_a_named_line_wins_over_a_bare_key_whichever_comes_first(order):
    other = FAKE_ANT.replace("WXYZ", "QRST")
    lines = [FAKE_ANT, f"ANTHROPIC_API_KEY={other}"]
    text = "\n".join(lines if order == "bare first" else lines[::-1]) + "\n"
    assert cr.parse_keys_file(text)[0] == {"ANTHROPIC_API_KEY": other}


def test_a_line_on_its_own_that_isnt_a_key_is_warned_about_without_showing_it():
    _, warnings = cr.parse_keys_file("sk-ant-\nhello there\nsk-short\n")
    assert warnings == [f"line {n}: not KEY=value, ignored" for n in (1, 2, 3)]


def test_a_bare_key_in_the_file_is_read_and_replaced_by_a_new_one(isolated):
    other = FAKE_ANT.replace("WXYZ", "QRST")
    isolated.write_text(FAKE_ANT + "\n")
    assert cr.key_status("anthropic").secret.reveal() == FAKE_ANT
    cr.store_key("anthropic", other)
    assert FAKE_ANT not in isolated.read_text()
    assert cr.parse_keys_file(isolated.read_text())[0] == {"ANTHROPIC_API_KEY": other}


def test_setup_puts_the_same_starter_keys_file_where_the_app_looks():
    """Setup makes %APPDATA%\\steno-dictation\\keys.env (the app's keys_file on Windows) from
    installer/keys.env.template, which must be the app's own TEMPLATE: no keys, all comments."""
    root = Path(__file__).resolve().parents[1] / "installer"
    template = (root / "keys.env.template").read_bytes().decode("utf-8")
    assert template.replace("\r\n", "\n") == cr.TEMPLATE
    assert cr.parse_keys_file(template) == ({}, [])
    iss = (root / "steno-dictation.iss").read_text(encoding="utf-8")
    folder = "{userappdata}\\" + cr.APP_DIR_NAME
    assert f'DestDir: "{folder}"; DestName: "{cr.KEYS_FILENAME}"' in iss
    assert "onlyifdoesntexist uninsneveruninstall" in iss  # never replaced or uninstalled
    assert f'Name: "{folder}"; Flags: uninsneveruninstall' in iss


def test_secrets_of_different_values_are_never_equal():
    assert cr.Secret("sk-aaaa") != cr.Secret("sk-bbbb")
    assert cr.Secret("sk-bbbb") != cr.Secret("sk-aaaa")


def test_a_short_secret_is_masked_completely():
    assert cr.Secret("sk-123456789").masked() == "…"  # 12 characters: nothing shown
    assert cr.Secret("sk-1234567890").masked() == "sk-…7890"


def test_init_makes_the_folders_for_a_keys_file_elsewhere(tmp_path, monkeypatch):
    monkeypatch.setenv("STENO_KEYS_FILE", str(tmp_path / "a" / "b" / "keys.env"))
    path, created = cr.init_keys_file()
    assert created and path.is_file() and path.parent.name == "b"


def test_redact_masks_a_stored_value_of_eight_characters_or_more(isolated):
    isolated.write_text("ANTHROPIC_API_KEY=pass1234\nOPENAI_API_KEY=abcdefg\n")
    out = cr.redact("tried pass1234 and abcdefg")
    assert "pass1234" not in out and "abcdefg" in out


def test_redact_masks_logins_and_keys_in_web_addresses(isolated):
    text = cr.redact("GET https://me:hunter2@example.com/a?api_key=abc123&page=2&token=xyz")
    assert "hunter2" not in text and "abc123" not in text and "xyz" not in text
    assert "https://…@example.com/a?api_key=…&page=2&token=…" in text
    plain = "see https://example.com/a?b=c at 10:30"
    assert cr.redact(plain) == plain


from steno_dictation.credentials import _vault as _REAL_VAULT  # noqa: E402 (before patching)


class _FakeVault:
    """Stands in for the ``keyring`` module (Windows Credential Manager)."""

    def __init__(self):
        self.store = {}

    def get_password(self, service, name):
        return self.store.get((service, name))

    def set_password(self, service, name, value):
        self.store[(service, name)] = value

    def delete_password(self, service, name):
        del self.store[(service, name)]


@pytest.fixture
def vault(monkeypatch, tmp_path):
    import steno_dictation.credentials as cr

    v = _FakeVault()
    monkeypatch.setattr(cr, "_vault", lambda: v)
    monkeypatch.setenv("STENO_KEYS_FILE", str(tmp_path / "keys.env"))  # the old file's place
    for spec in cr.KEY_SPECS.values():
        monkeypatch.delenv(spec.env_var, raising=False)
    return v


def test_a_saved_key_goes_to_the_credential_store_not_a_plain_file(vault, tmp_path):
    import steno_dictation.credentials as cr

    where = cr.store_key("runpod", "rpa_" + "A" * 40)
    assert where == cr.VAULT_NAME
    assert vault.store[(cr.VAULT_SERVICE, "RUNPOD_API_KEY")] == "rpa_" + "A" * 40
    assert not (tmp_path / "keys.env").exists()  # nothing written in plain text
    st = cr.key_status("runpod")
    assert st.secret.reveal() == "rpa_" + "A" * 40 and st.source == cr.VAULT_NAME


def test_a_key_in_the_old_plain_file_moves_to_the_store_and_leaves_the_file(vault, tmp_path):
    import steno_dictation.credentials as cr

    old = tmp_path / "keys.env"
    old.write_text("# my keys\nOPENAI_API_KEY=sk-oldkey1234567890abcd\n", encoding="utf-8")
    st = cr.key_status("openai")
    assert st.secret.reveal() == "sk-oldkey1234567890abcd" and st.source == cr.VAULT_NAME
    assert vault.store[(cr.VAULT_SERVICE, "OPENAI_API_KEY")] == "sk-oldkey1234567890abcd"
    text = old.read_text(encoding="utf-8")
    assert "sk-oldkey" not in text and "# my keys" in text  # other lines kept
    assert cr.get_key("openai").reveal() == "sk-oldkey1234567890abcd"  # still found


def test_without_a_working_store_the_file_is_used(monkeypatch, tmp_path):
    import steno_dictation.credentials as cr

    monkeypatch.setenv("STENO_KEYS_FILE", str(tmp_path / "keys.env"))
    monkeypatch.delenv("RUNPOD_API_KEY", raising=False)
    where = cr.store_key("runpod", "rpa_" + "B" * 40)
    assert where == str(tmp_path / "keys.env")
    assert cr.key_status("runpod").secret.reveal() == "rpa_" + "B" * 40


def test_a_store_key_is_masked_in_logs(vault):
    import steno_dictation.credentials as cr

    cr.store_key("anthropic", "sk-ant-" + "Z" * 30)
    assert "Z" * 30 not in cr.redact("key was sk-ant-" + "Z" * 30)


def test_the_real_store_is_off_when_a_keys_file_is_named(monkeypatch, tmp_path):
    """Tests (and people who want a file) set STENO_KEYS_FILE: then the store isn't touched."""
    monkeypatch.setenv("STENO_KEYS_FILE", str(tmp_path / "keys.env"))
    assert _REAL_VAULT() is None  # the module's own function, not conftest's stand-in


class _BrokenVault(_FakeVault):
    """A store that fails: ``reading`` or ``saving`` raises; ``forgetful`` saves nothing."""

    def __init__(self, broken):
        super().__init__()
        self.broken = broken

    def get_password(self, service, name):
        if self.broken == "reading":
            raise RuntimeError("the store is locked")
        return super().get_password(service, name)

    def set_password(self, service, name, value):
        if self.broken == "saving":
            raise RuntimeError("the store is locked")
        if self.broken != "forgetful":
            super().set_password(service, name, value)


@pytest.mark.parametrize("broken", ["reading", "saving", "forgetful"])
def test_a_store_that_fails_leaves_the_key_in_the_file(monkeypatch, tmp_path, broken):
    monkeypatch.setattr(cr, "_vault", lambda: _BrokenVault(broken))
    keys = tmp_path / "keys.env"
    keys.write_text(f"OPENAI_API_KEY={FAKE_OAI}\n", encoding="utf-8")
    st = cr.key_status("openai")
    assert st.secret == cr.Secret(FAKE_OAI) and st.source == str(keys)
    assert FAKE_OAI in keys.read_text(encoding="utf-8")  # not removed: it's the only copy


def test_a_store_that_cant_save_means_the_key_goes_to_the_file(monkeypatch, tmp_path):
    monkeypatch.setattr(cr, "_vault", lambda: _BrokenVault("saving"))
    assert cr.store_key("openai", FAKE_OAI) == str(tmp_path / "keys.env")
    assert cr.parse_keys_file((tmp_path / "keys.env").read_text())[0] == {
        "OPENAI_API_KEY": FAKE_OAI
    }


def test_a_key_moved_to_the_store_but_not_out_of_the_file_says_the_file(
    vault, monkeypatch, tmp_path
):
    def locked(spec):
        raise PermissionError("keys.env is open in another program")

    monkeypatch.setattr(cr, "_remove_from_file", locked)
    (tmp_path / "keys.env").write_text(f"OPENAI_API_KEY={FAKE_OAI}\n", encoding="utf-8")
    st = cr.key_status("openai")
    assert st.secret == cr.Secret(FAKE_OAI) and st.source == str(tmp_path / "keys.env")
    assert vault.store[(cr.VAULT_SERVICE, "OPENAI_API_KEY")] == FAKE_OAI


@pytest.mark.parametrize("provider", list(cr.KEY_SPECS))
def test_a_new_key_put_in_the_file_replaces_the_stored_one(vault, tmp_path, provider):
    spec = cr.KEY_SPECS[provider]
    old, new = spec.prefix + "A" * 40, spec.prefix + "B" * 40
    cr.store_key(provider, old)
    (tmp_path / "keys.env").write_text(f"# mine\n{new}\n", encoding="utf-8")
    st = cr.key_status(provider)
    assert st.secret == cr.Secret(new) and st.source == cr.VAULT_NAME and st.warnings == []
    assert vault.store[(cr.VAULT_SERVICE, spec.env_var)] == new
    assert (tmp_path / "keys.env").read_text(encoding="utf-8") == "# mine\n"
    assert cr.get_key(provider) == cr.Secret(new)  # from the store now


def test_a_file_that_cant_be_changed_never_quietly_undoes_a_key_saved_in_the_app(
    vault, monkeypatch, tmp_path
):
    """The line can't be taken out of the file: `steno keys` warns, and saving a newer key in
    the app fails out loud (the file's key stays in use) until the file can be changed."""
    keys = tmp_path / "keys.env"
    keys.write_text(f"OPENAI_API_KEY={FAKE_OAI}\n", encoding="utf-8")
    newer = "sk-proj-" + "n" * 40
    with monkeypatch.context() as m:

        def locked(*args):
            raise PermissionError("keys.env is open in another program")

        m.setattr(cr, "_write_line", locked)
        (warning,) = cr.key_status("openai").warnings
        assert "couldn't be removed from" in warning and str(keys) in warning
        assert FAKE_OAI not in warning
        with pytest.raises(PermissionError):
            cr.store_key("openai", newer)
        assert cr.get_key("openai") == cr.Secret(FAKE_OAI)
    cr.store_key("openai", newer)
    st = cr.key_status("openai")
    assert st.secret == cr.Secret(newer) and st.warnings == []
    assert FAKE_OAI not in keys.read_text(encoding="utf-8")


@pytest.fixture
def fake_keyring(monkeypatch):
    """A stand-in ``keyring`` package (the real one is never imported), and no keys file
    named, so ``_vault`` looks for a store. Set ``backend`` to what ``get_keyring`` gives."""
    import sys
    import types

    monkeypatch.delenv("STENO_KEYS_FILE")
    fail = types.ModuleType("keyring.backends.fail")
    fail.Keyring = type("Keyring", (), {})
    backends = types.ModuleType("keyring.backends")
    backends.fail = fail
    keyring = types.ModuleType("keyring")
    keyring.backends = backends
    keyring.backend = None

    def get_keyring():
        if isinstance(keyring.backend, Exception):
            raise keyring.backend
        return keyring.backend

    keyring.get_keyring = get_keyring
    for name, module in (("keyring", keyring), ("keyring.backends", backends),
                         ("keyring.backends.fail", fail)):  # fmt: skip
        monkeypatch.setitem(sys.modules, name, module)
    return keyring


def test_a_working_credential_store_is_used(fake_keyring):
    fake_keyring.backend = type("WinVaultKeyring", (), {"priority": 5})()
    assert _REAL_VAULT() is fake_keyring


@pytest.mark.parametrize(
    "backend",
    [lambda kr: kr.backends.fail.Keyring(),  # keyring's "no store here"
     lambda kr: type("NullKeyring", (), {})(),
     lambda kr: type("ChainerBackend", (), {"priority": 0})(),
     lambda kr: RuntimeError("the store's service isn't running")],
)  # fmt: skip
def test_without_a_usable_credential_store_there_is_none(fake_keyring, backend):
    fake_keyring.backend = backend(fake_keyring)
    assert _REAL_VAULT() is None


# from the 2026-11-11 sweep (was in test_gui_sweep.py)
def test_redact_doesnt_start_git_for_every_log_line(tmp_path, monkeypatch):
    import steno_dictation.credentials as cr

    keys = tmp_path / "keys.env"
    monkeypatch.setenv("STENO_KEYS_FILE", str(keys))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    secret = "sk-ant-api03-" + "A" * 40 + "WXYZ"
    keys.write_text(f"ANTHROPIC_API_KEY={secret}\n", encoding="utf-8")
    monkeypatch.setattr(cr, "file_warnings", lambda path: pytest.fail("no git per log line"))
    out = cr.redact(f"the key was {secret}")
    assert secret not in out and "WXYZ" in out


def test_uninstalling_forgets_only_this_apps_keys(vault, monkeypatch, capsys):
    import steno_dictation.credentials as cr
    from steno_dictation import forget_keys

    for provider in ("anthropic", "runpod"):  # and no OpenAI key: that's fine
        cr.store_key(provider, cr.KEY_SPECS[provider].prefix + "A" * 40)
    vault.store[("Another program", "RUNPOD_API_KEY")] = "theirs"
    vault.store[(cr.VAULT_SERVICE, "SOMETHING_ELSE")] = "not a key of ours"
    assert forget_keys.main() == 0
    assert set(vault.store) == {("Another program", "RUNPOD_API_KEY"),
                                (cr.VAULT_SERVICE, "SOMETHING_ELSE")}  # fmt: skip
    # a key Windows won't let go of doesn't keep the others, and the uninstaller hears of it
    cr.store_key("anthropic", "sk-ant-" + "A" * 40)
    cr.store_key("runpod", "rpa_" + "A" * 40)
    real = vault.delete_password

    def stuck(service, name):
        if name == "ANTHROPIC_API_KEY":
            raise OSError("in use")
        real(service, name)

    monkeypatch.setattr(vault, "delete_password", stuck, raising=False)
    assert forget_keys.main() == 1
    assert (cr.VAULT_SERVICE, "RUNPOD_API_KEY") not in vault.store
    monkeypatch.setattr(cr, "_vault", lambda: None)  # no store to ask
    assert forget_keys.main() == 1
    assert capsys.readouterr() == ("", "")


# --- mutation sweep, 2026-12-31 ---------------------------------------------------------------
@pytest.mark.parametrize("priority, used", [(None, True), (1, True), (0.5, True), (-1, False)])
def test_a_store_is_used_unless_it_says_it_isnt_fit_for_it(fake_keyring, priority, used):
    attrs = {} if priority is None else {"priority": priority}
    fake_keyring.backend = type("SomeKeyring", (), attrs)()
    assert (_REAL_VAULT() is fake_keyring) is used


def test_people_are_told_where_their_key_goes(vault, monkeypatch, tmp_path):
    import sys

    if sys.platform == "win32":
        assert cr.key_location() == "Windows Credential Manager"
    assert cr.VAULT_NAME in cr.keys_help()
    monkeypatch.setattr(cr, "_vault", lambda: None)
    assert cr.key_location() == str(tmp_path / "keys.env")


@pytest.mark.parametrize("how", ["saved in the app", "read from the store"])
def test_a_stored_key_is_masked_whatever_it_looks_like(vault, monkeypatch, how):
    """Not every key is shaped like today's: what this session saved or read is masked too."""
    monkeypatch.setattr(cr, "_VAULT_SEEN", set())
    key = "rpa_x7Qm2"
    if how == "saved in the app":
        cr.store_key("runpod", key)
    else:
        vault.store[(cr.VAULT_SERVICE, "RUNPOD_API_KEY")] = key
        assert cr.get_key("runpod").reveal() == key
    assert key not in cr.redact(f"RunPod refused {key}")


@pytest.mark.parametrize("kept", [lambda v: v[:-5], lambda v: v + "~", lambda v: "zz"])
def test_a_store_that_keeps_something_else_isnt_trusted_with_the_key(monkeypatch, tmp_path, kept):
    class Mangling(_FakeVault):
        def set_password(self, service, name, value):
            super().set_password(service, name, kept(value))

    store = Mangling()
    monkeypatch.setattr(cr, "_vault", lambda: store)
    assert cr.store_key("openai", FAKE_OAI) == str(tmp_path / "keys.env")
    assert cr.get_key("openai") == cr.Secret(FAKE_OAI)


def test_a_key_with_words_after_it_isnt_taken_for_a_bare_key():
    values, (warning,) = cr.parse_keys_file(f"{FAKE_ANT} (the new one)\n")
    assert values == {} and FAKE_ANT not in warning


def test_saving_a_key_leaves_a_file_without_that_key_as_it_was(vault, isolated):
    mine = f"# OPENAI_API_KEY=here\r\n# my notes\nANTHROPIC_API_KEY={FAKE_ANT}\n\n\n".encode()
    isolated.write_bytes(mine)
    assert cr.store_key("openai", FAKE_OAI) == cr.VAULT_NAME
    assert isolated.read_bytes() == mine


@pytest.mark.parametrize("seconds", [-60, 60], ids=["an older file put back", "edited"])
def test_log_lines_mask_the_key_thats_in_the_file_now(isolated, monkeypatch, seconds):
    import os

    monkeypatch.setattr(cr, "_VAULT_SEEN", set())
    first, second = "rpa_first1", "rpa_other2"
    isolated.write_text(f"RUNPOD_API_KEY={first}\n", encoding="utf-8")
    monkeypatch.delenv("RUNPOD_API_KEY", raising=False)
    when = isolated.stat().st_mtime
    assert first not in cr.redact(f"with {first}")
    isolated.write_text(f"RUNPOD_API_KEY={second}\n", encoding="utf-8")
    os.utime(isolated, (when + seconds, when + seconds))
    assert second not in cr.redact(f"with {second}")


def test_log_lines_read_the_keys_file_once_while_it_stays_the_same(isolated, monkeypatch):
    isolated.write_text(f"OPENAI_API_KEY={FAKE_OAI}\n", encoding="utf-8")
    reads, real = [], cr._read_text
    monkeypatch.setattr(cr, "_read_text", lambda p: reads.append(p) or real(p))
    for _ in range(5):
        assert FAKE_OAI not in cr.redact(f"with {FAKE_OAI}")
    assert len(reads) == 1


def test_a_keys_file_that_cant_be_replaced_leaves_no_copy_of_the_keys(
    vault, isolated, monkeypatch, tmp_path
):
    """A keys.tmp with the other keys in plain text stayed next to it, and nothing said so."""
    isolated.write_text(f"ANTHROPIC_API_KEY={FAKE_ANT}\nOPENAI_API_KEY={FAKE_OAI}\n", "utf-8")
    before = isolated.read_bytes()

    def in_use(src, dst):
        raise PermissionError(13, "in use")

    monkeypatch.setattr(cr.os, "replace", in_use)
    with pytest.raises(PermissionError):
        cr.store_key("openai", FAKE_OAI)
    assert [p.name for p in tmp_path.iterdir()] == ["keys.env"]
    assert isolated.read_bytes() == before
