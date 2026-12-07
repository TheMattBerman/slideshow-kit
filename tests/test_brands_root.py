"""lib/brands_root.py: one resolver for every Python entry point."""

import json
import os
import sys

KIT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, KIT_DIR)

from lib import brands_root as br  # noqa: E402


def _clean(monkeypatch, home):
    monkeypatch.setenv("HOME", str(home))
    for var in ("SLIDESHOW_BRANDS_ROOT", "BRANDS_ROOT", "XDG_CONFIG_HOME"):
        monkeypatch.delenv(var, raising=False)


def test_env_wins(monkeypatch, tmp_path):
    _clean(monkeypatch, tmp_path)
    monkeypatch.setenv("SLIDESHOW_BRANDS_ROOT", str(tmp_path / "b"))
    assert br.resolve_brands_root() == str(tmp_path / "b")


def test_xdg_config_then_legacy(monkeypatch, tmp_path, capsys):
    _clean(monkeypatch, tmp_path)
    legacy = tmp_path / ".clawd" / "slideshow-kit"
    legacy.mkdir(parents=True)
    (legacy / "config.json").write_text(json.dumps({"brands_root": "/legacy/root"}))
    assert br.resolve_brands_root() == "/legacy/root"
    assert "legacy config" in capsys.readouterr().err

    new = tmp_path / ".config" / "slideshow-kit"
    new.mkdir(parents=True)
    (new / "config.json").write_text(json.dumps({"brands_root": "/new/root"}))
    assert br.resolve_brands_root() == "/new/root"
    assert "legacy" not in capsys.readouterr().err


def test_xdg_config_home_respected(monkeypatch, tmp_path):
    _clean(monkeypatch, tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert br.config_path() == str(tmp_path / "xdg" / "slideshow-kit" / "config.json")


def test_default_is_cwd_brands_not_author_paths(monkeypatch, tmp_path):
    _clean(monkeypatch, tmp_path)
    monkeypatch.chdir(tmp_path)
    assert br.resolve_brands_root() == str(tmp_path / "brands")


def test_python_entry_points_share_the_resolver(monkeypatch, tmp_path):
    _clean(monkeypatch, tmp_path)
    monkeypatch.setenv("SLIDESHOW_BRANDS_ROOT", str(tmp_path / "shared"))
    from lib import concept_corpus
    sys.path.insert(0, os.path.join(KIT_DIR, "scripts"))
    import _brands_root  # type: ignore[reportMissingImports]
    assert concept_corpus._resolve_brands_root(None) == str(tmp_path / "shared")
    assert _brands_root.resolve_brands_root() == str(tmp_path / "shared")
