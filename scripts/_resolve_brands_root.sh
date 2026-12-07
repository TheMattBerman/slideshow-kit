#!/usr/bin/env bash
# Source this file from kit scripts that need the brands root.
# Exports BRANDS_ROOT (absolute) and SLIDESHOW_KIT_CONFIG (global config path
# to write to).
#
# Resolution order (mirrors lib/brands_root.py):
#   1. $SLIDESHOW_BRANDS_ROOT env var (then $BRANDS_ROOT, the legacy alias)
#   2. brands_root in ${XDG_CONFIG_HOME:-~/.config}/slideshow-kit/config.json
#   3. brands_root in the legacy ~/.clawd/slideshow-kit/config.json
#      (one-line deprecation WARN; support ends in 0.10)
#   4. ./brands (CWD-relative, resolved to absolute)
#
# Compatible with macOS bash 3.2.

SLIDESHOW_KIT_CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/slideshow-kit"
SLIDESHOW_KIT_CONFIG="$SLIDESHOW_KIT_CONFIG_DIR/config.json"
SLIDESHOW_KIT_LEGACY_CONFIG="$HOME/.clawd/slideshow-kit/config.json"

# Print the global config file currently in use (new path, else legacy), or
# nothing. Warns once on stderr when only the legacy file exists.
_slideshow_kit_read_config() {
  if [ -f "$SLIDESHOW_KIT_CONFIG" ]; then
    printf '%s' "$SLIDESHOW_KIT_CONFIG"
  elif [ -f "$SLIDESHOW_KIT_LEGACY_CONFIG" ]; then
    echo "[WARN] reading legacy config $SLIDESHOW_KIT_LEGACY_CONFIG; move it to $SLIDESHOW_KIT_CONFIG (legacy path support ends in 0.10)" >&2
    printf '%s' "$SLIDESHOW_KIT_LEGACY_CONFIG"
  fi
}

_resolve_brands_root() {
  local root="" cfg=""
  if [ -n "${SLIDESHOW_BRANDS_ROOT:-}" ]; then
    root="$SLIDESHOW_BRANDS_ROOT"
  elif [ -n "${BRANDS_ROOT:-}" ]; then
    root="$BRANDS_ROOT"
  else
    cfg="$(_slideshow_kit_read_config)"
    if [ -n "$cfg" ]; then
      root="$(jq -r '.brands_root // empty' "$cfg" 2>/dev/null || true)"
    fi
  fi
  if [ -z "$root" ] || [ "$root" = "null" ]; then
    root="./brands"
  fi
  # Expand leading ~
  case "$root" in
    "~") root="$HOME" ;;
    "~/"*) root="$HOME/${root#\~/}" ;;
  esac
  # Resolve to absolute (CWD-relative if not already absolute)
  case "$root" in
    /*) ;;
    ./*) root="$PWD/${root#./}" ;;
    *) root="$PWD/$root" ;;
  esac
  printf '%s' "$root"
}

BRANDS_ROOT="$(_resolve_brands_root)"
export BRANDS_ROOT SLIDESHOW_KIT_CONFIG SLIDESHOW_KIT_CONFIG_DIR
