#!/usr/bin/env bash
# init_brand.sh <slug> [--force] [--reset-dna]
#
# Scaffold a brand workspace. Safe to re-run:
#   --force      re-run on an existing workspace: add any missing DNA files,
#                styles and config keys. Never overwrites brand-voice.md,
#                brand-perspective.md or visual-system.md, and keeps
#                runs_history, postiz, mode and created_on in config.json.
#   --reset-dna  (with or without --force) overwrite the three DNA files from
#                templates, after backing them up to <brand>/.backup/<timestamp>/.
set -euo pipefail

usage() {
  echo "usage: $0 <slug> [--force] [--reset-dna]" >&2
  exit 2
}

[ "$#" -ge 1 ] || usage

SLUG="$1"
FORCE=0
RESET_DNA=0
shift
for arg in "$@"; do
  case "$arg" in
    --force) FORCE=1 ;;
    --reset-dna) RESET_DNA=1 ;;
    *) echo "unknown flag: $arg" >&2; usage ;;
  esac
done

# Validate slug
if ! [[ "$SLUG" =~ ^[a-z0-9][a-z0-9-]*$ ]]; then
  echo "[FAIL] slug must be lowercase alnum + hyphens, starting alnum" >&2
  exit 1
fi

if ! command -v jq >/dev/null 2>&1; then
  echo "[FAIL] jq is required (brew install jq / apt install jq)" >&2
  exit 1
fi

KIT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
TEMPLATES="$KIT_DIR/references/brand-templates"
# shellcheck disable=SC1091
source "$(dirname "$0")/_resolve_brands_root.sh"
BRAND_DIR="$BRANDS_ROOT/$SLUG"
TODAY="$(date +%Y-%m-%d)"
DNA_FILES="brand-voice.md brand-perspective.md visual-system.md"

if [ -d "$BRAND_DIR" ] && [ "$FORCE" -ne 1 ] && [ "$RESET_DNA" -ne 1 ]; then
  echo "[FAIL] brand workspace already exists: $BRAND_DIR (use --force to add missing files; existing DNA is kept)" >&2
  exit 1
fi

mkdir -p "$BRAND_DIR"

if [ "$RESET_DNA" -eq 1 ]; then
  BACKUP="$BRAND_DIR/.backup/$(date +%Y%m%d-%H%M%S)"
  backed_up=0
  for f in $DNA_FILES; do
    if [ -f "$BRAND_DIR/$f" ]; then
      mkdir -p "$BACKUP"
      cp -p "$BRAND_DIR/$f" "$BACKUP/$f"
      rm -f "$BRAND_DIR/$f"
      backed_up=1
    fi
  done
  [ "$backed_up" -eq 1 ] && echo "[INFO] backed up brand DNA to $BACKUP"
fi

for f in $DNA_FILES; do
  src="$TEMPLATES/$f"
  dst="$BRAND_DIR/$f"
  if [ ! -f "$src" ]; then
    echo "[FAIL] template not found: $src" >&2
    exit 1
  fi
  if [ -f "$dst" ]; then
    echo "[INFO] kept existing $f"
    continue
  fi
  sed -e "s/<slug>/$SLUG/g" -e "s/<YYYY-MM-DD>/$TODAY/g" "$src" > "$dst"
done

# config.json: defaults merged UNDER any existing values, so re-running never
# resets runs_history, postiz.integration_ids, mode or created_on.
CONFIG_PATH="$BRAND_DIR/config.json"
DEFAULTS="$(jq -n --arg slug "$SLUG" --arg today "$TODAY" '{
  brand: $slug,
  mode: "draft",
  lookback_days: 7,
  posts_per_day: 1,
  default_style: "social_native",
  styles_per_day: ["social_native"],
  checkin: {channel: "agent", timeout_minutes: 30, telegram_chat_id: null},
  postiz: {integration_ids: []},
  stealads: {enabled: false, brand: null},
  created_on: $today,
  runs_history: 0
}')"
tmp="$(mktemp)"
if [ -f "$CONFIG_PATH" ]; then
  if ! jq -e 'type == "object"' "$CONFIG_PATH" >/dev/null 2>&1; then
    rm -f "$tmp"
    echo "[FAIL] $CONFIG_PATH is not a JSON object; fix or move it before re-running" >&2
    exit 1
  fi
  # Recursive merge: existing values win over defaults.
  jq --argjson d "$DEFAULTS" '$d * .' "$CONFIG_PATH" > "$tmp"
  # Only rewrite when something was actually added (keeps the file byte-identical otherwise).
  if jq -e --slurpfile a "$CONFIG_PATH" --slurpfile b "$tmp" -n '$a[0] == $b[0]' >/dev/null; then
    rm -f "$tmp"
  else
    mv "$tmp" "$CONFIG_PATH"
    echo "[INFO] added missing keys to config.json"
  fi
else
  printf '%s\n' "$DEFAULTS" > "$tmp"
  mv "$tmp" "$CONFIG_PATH"
fi

mkdir -p "$BRAND_DIR/runs"

# v0.6.0: copy the kit's social_native reference style as a starting
# selectable, unless the brand already has its own copy.
mkdir -p "$BRAND_DIR/styles"
if [ ! -d "$BRAND_DIR/styles/social_native" ]; then
  cp -R "$KIT_DIR/references/styles/social_native" "$BRAND_DIR/styles/"
fi

echo "[PASS] brand workspace ready at $BRAND_DIR"
echo "[INFO] edit the three DNA files, then run: ./doctor.sh"
