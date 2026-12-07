"""Resolve the brands root directory. The single resolver for every Python
entry point (shell scripts source scripts/_resolve_brands_root.sh, which
follows the same order).

Resolution order:
1. $SLIDESHOW_BRANDS_ROOT (then $BRANDS_ROOT, the legacy/internal alias that
   _resolve_brands_root.sh exports)
2. brands_root in ${XDG_CONFIG_HOME:-~/.config}/slideshow-kit/config.json
3. brands_root in the legacy ~/.clawd/slideshow-kit/config.json
   (read with a one-line deprecation warning; support ends in 0.10)
4. ./brands (resolved against the current directory)

CLI flags such as --brands-root take priority over all of these; callers
handle that before calling resolve_brands_root().
"""

from __future__ import annotations

import json
import os
import sys
from typing import Optional

LEGACY_CONFIG_REL = os.path.join(".clawd", "slideshow-kit", "config.json")


def config_dir() -> str:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "slideshow-kit")


def config_path() -> str:
    return os.path.join(config_dir(), "config.json")


def legacy_config_path() -> str:
    return os.path.join(os.path.expanduser("~"), LEGACY_CONFIG_REL)


def _read_brands_root(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return ""
    value = data.get("brands_root") if isinstance(data, dict) else None
    return value if isinstance(value, str) else ""


def global_config_file(warn: bool = True) -> Optional[str]:
    """Return the global config path in use (new path first, legacy second)."""
    new = config_path()
    if os.path.isfile(new):
        return new
    legacy = legacy_config_path()
    if os.path.isfile(legacy):
        if warn:
            print(f"[WARN] reading legacy config {legacy}; move it to {new} "
                  f"(legacy path support ends in 0.10)", file=sys.stderr)
        return legacy
    return None


def resolve_brands_root() -> str:
    """Return the absolute path to the brands root directory."""
    root = os.environ.get("SLIDESHOW_BRANDS_ROOT", "") or os.environ.get("BRANDS_ROOT", "")
    if not root:
        cfg = global_config_file()
        if cfg:
            root = _read_brands_root(cfg)
    if not root:
        root = "./brands"
    root = os.path.expanduser(root)
    if not os.path.isabs(root):
        root = os.path.abspath(root)
    return root


def brand_dir(brand: str) -> str:
    """Return the absolute path to a specific brand's workspace dir."""
    return os.path.join(resolve_brands_root(), brand)
