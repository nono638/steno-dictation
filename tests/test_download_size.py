"""installer/download_size.py: the sizes behind Setup's download progress bar. Nothing is
downloaded: the server lookup is faked."""

import importlib.util
from pathlib import Path

from packaging.tags import Tag

_path = Path(__file__).resolve().parents[1] / "installer" / "download_size.py"
_spec = importlib.util.spec_from_file_location("download_size", _path)
ds = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ds)

WIN = [Tag("cp312", "cp312", "win_amd64"), Tag("cp312", "abi3", "win_amd64"),
       Tag("py3", "none", "any")]  # fmt: skip
EXPORT = """\
# a comment
-e .
numpy==2.3.0
av==19.0.1 ; sys_platform == 'never'
torch==2.14.1+cu130
en-core-web-sm @ https://example.invalid/en_core_web_sm-3.8.0-py3-none-any.whl
Docopt==0.6.2
"""
LOCK = {"package": [
    {"name": "numpy", "version": "2.3.0", "wheels": [
        {"url": "https://x/numpy-2.3.0-cp312-cp312-manylinux_2_28_x86_64.whl", "size": 1},
        {"url": "https://x/numpy-2.3.0-cp312-cp312-win_amd64.whl", "size": 100},
        {"url": "https://x/numpy-2.3.0-cp313-cp313-win_amd64.whl", "size": 2}]},
    {"name": "numpy", "version": "1.0.0", "wheels": [
        {"url": "https://x/numpy-1.0.0-cp312-cp312-win_amd64.whl", "size": 999}]},
    {"name": "av", "version": "19.0.1", "wheels": [
        {"url": "https://x/av-19.0.1-cp312-cp312-win_amd64.whl", "size": 10**9}]},
    {"name": "torch", "version": "2.14.1+cu130", "wheels": [
        {"url": "https://t/torch-2.14.1%2Bcu130-cp312-cp312-win_amd64.whl"}]},
    {"name": "en-core-web-sm", "version": "3.8.0", "wheels": [
        {"url": "https://example.invalid/en_core_web_sm-3.8.0-py3-none-any.whl"}]},
    {"name": "docopt", "version": "0.6.2", "sdist": {"url": "https://x/docopt-0.6.2.tar.gz",
                                                     "size": 7}},
]}  # fmt: skip


def test_needed_follows_markers_and_skips_the_project():
    assert ds.needed(EXPORT) == ["numpy", "torch", "en-core-web-sm", "docopt"]


def test_the_wheel_for_this_platform_is_counted():
    numpy = LOCK["package"][0]
    assert ds.wheel_size(numpy, WIN, ask=lambda url: None) == 100
    assert ds.wheel_size(LOCK["package"][5], WIN, ask=lambda url: None) == 7  # sdist only
    assert ds.wheel_size({"wheels": [{"url": "https://x/a-1-cp313-cp313-linux.whl"}]}, WIN,
                         ask=lambda url: 5) is None  # fmt: skip


def test_unsized_wheels_ask_the_server():
    asked = []
    torch = LOCK["package"][3]
    assert ds.wheel_size(torch, WIN, ask=lambda url: asked.append(url) or 2000) == 2000
    assert asked == ["https://t/torch-2.14.1%2Bcu130-cp312-cp312-win_amd64.whl"]


def test_sizes_match_versions_and_estimate_what_isnt_known():
    installed = {"numpy": 300, "torch": 6000, "en-core-web-sm": 40, "docopt": 21}
    server = {"https://t/torch-2.14.1%2Bcu130-cp312-cp312-win_amd64.whl": 2000}
    unpacked, down = ds.sizes(LOCK, EXPORT, WIN, unpacked=lambda n, v: installed[n],
                              ask=server.get)  # fmt: skip
    # numpy 2.3.0's wheel (not 1.0.0's); en-core-web-sm's server gave no size: estimated
    # from the others' unpacked/download ratio
    ratio = (300 + 6000 + 21) / (100 + 2000 + 7)
    assert unpacked == 300 + 6000 + 40 + 21
    assert down == 100 + 2000 + round(40 / ratio) + 7


def test_an_uninstalled_package_is_estimated_from_its_download():
    installed = {"numpy": 300, "torch": None, "en-core-web-sm": None, "docopt": None}
    unpacked, down = ds.sizes(LOCK, EXPORT, WIN, unpacked=lambda n, v: installed[n],
                              ask=lambda url: 2000 if "torch" in url else None)  # fmt: skip
    assert down == 100 + 2000 + 7  # en-core-web-sm known nowhere: left out
    assert unpacked == 300 + round(2000 * 3) + round(7 * 3)


def test_main_writes_both_sizes(tmp_path, monkeypatch):
    lock = tmp_path / "uv.lock"
    lock.write_text('[[package]]\nname = "numpy"\nversion = "2.3.0"\n')
    export = tmp_path / "export.txt"
    export.write_text("﻿numpy==2.3.0\n", encoding="utf-8")  # PowerShell's BOM
    seen = []
    monkeypatch.setattr(ds, "sizes", lambda lk, ex: seen.append((lk, ex)) or (280, 100))
    out = tmp_path / "size.txt"
    assert ds.main([str(lock), str(export), str(out)]) == 0
    assert out.read_text(encoding="ascii") == "280 100\n"
    assert seen == [({"package": [{"name": "numpy", "version": "2.3.0"}]}, "numpy==2.3.0\n")]
