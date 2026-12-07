"""Backward-compatible re-export of lib/brands_root.py (the single resolver).

Resolution order: --brands-root flag (caller), $SLIDESHOW_BRANDS_ROOT,
${XDG_CONFIG_HOME:-~/.config}/slideshow-kit/config.json, the legacy config
path (deprecated), then ./brands.
"""
import os
import sys

_KIT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _KIT_DIR not in sys.path:
    sys.path.insert(0, _KIT_DIR)

from lib.brands_root import (  # noqa: E402,F401
    brand_dir,
    config_dir,
    config_path,
    global_config_file,
    legacy_config_path,
    resolve_brands_root,
)
