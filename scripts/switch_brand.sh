#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -ne 1 ]; then
  echo "usage: $0 <slug>" >&2
  exit 2
fi

SLUG="$1"
# shellcheck disable=SC1091
source "$(dirname "$0")/_resolve_brands_root.sh"
GLOBAL_CONFIG_DIR="$SLIDESHOW_KIT_CONFIG_DIR"
GLOBAL_CONFIG="$SLIDESHOW_KIT_CONFIG"
KIT_VERSION="$(cat "$(dirname "$0")/../VERSION" 2>/dev/null || echo unknown)"

if [ ! -d "$BRANDS_ROOT/$SLUG" ]; then
  echo "[FAIL] brand workspace not found: $BRANDS_ROOT/$SLUG" >&2
  echo "       create with: ./scripts/init_brand.sh $SLUG" >&2
  exit 1
fi

mkdir -p "$GLOBAL_CONFIG_DIR"
if [ ! -f "$GLOBAL_CONFIG" ]; then
  # Carry settings over from the legacy config when it is the only one.
  LEGACY="$(_slideshow_kit_read_config 2>/dev/null || true)"
  if [ -n "$LEGACY" ] && [ -f "$LEGACY" ]; then
    jq --arg s "$SLUG" '.default_brand = $s' "$LEGACY" > "$GLOBAL_CONFIG"
  else
    jq -n --arg s "$SLUG" --arg v "$KIT_VERSION" \
      '{brands_root: null, default_brand: $s, kit_version: $v}' > "$GLOBAL_CONFIG"
  fi
else
  tmp="$(mktemp)"
  jq --arg s "$SLUG" '.default_brand = $s' "$GLOBAL_CONFIG" > "$tmp"
  mv "$tmp" "$GLOBAL_CONFIG"
fi

echo "[PASS] default brand set to $SLUG"
