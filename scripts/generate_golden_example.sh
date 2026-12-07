#!/usr/bin/env bash
set -euo pipefail

# generate_golden_example.sh
#
# Publish a golden run from $BRANDS_ROOT/<brand>/runs/<date> into
# examples/<brand>-day-1-output/ for shipping with the kit.
#
# Copies the flat renderer output (<style>-slide-NN-<WxH>.png, excluding
# .rejected-N.png review copies) plus prompts.json, output-log.json and
# qa-results.json. Timestamps, durations and absolute paths are stripped from
# the JSON so the golden files are deterministic.
#
# Usage:
#   scripts/generate_golden_example.sh [BRAND] [SOURCE_DATE]
#
# Defaults: BRAND=matt, SOURCE_DATE=today

BRAND="${1:-matt}"
SOURCE_DATE="${2:-$(date +%Y-%m-%d)}"

KIT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck disable=SC1091
source "$(dirname "$0")/_resolve_brands_root.sh"

SRC="$BRANDS_ROOT/$BRAND/runs/$SOURCE_DATE"
DEST="${GOLDEN_DEST:-$KIT_DIR/examples/$BRAND-day-1-output}"

if ! command -v jq >/dev/null 2>&1; then
  echo "[FAIL] jq is required" >&2
  exit 1
fi

if [ ! -d "$SRC" ]; then
  echo "[FAIL] source run dir not found: $SRC" >&2
  echo "       check BRAND ($BRAND) and SOURCE_DATE ($SOURCE_DATE), or run the kit first." >&2
  exit 1
fi

if [ -e "$DEST" ]; then
  echo "[FAIL] destination already exists: $DEST" >&2
  echo "       remove it first if you want to regenerate." >&2
  exit 1
fi

png_count=0
for f in "$SRC"/*-slide-*.png; do
  [ -f "$f" ] || continue
  case "$f" in *.rejected-*.png) continue ;; esac
  mkdir -p "$DEST"
  cp "$f" "$DEST/"
  png_count=$((png_count + 1))
done

if [ "$png_count" -eq 0 ]; then
  echo "[FAIL] no <style>-slide-NN-<WxH>.png files found in $SRC" >&2
  exit 1
fi

# Deterministic JSON: drop volatile keys and make paths relative.
STRIP='
  def walk(f): . as $in
    | if type == "object" then reduce keys_unsorted[] as $k ({}; . + {($k): ($in[$k] | walk(f))}) | f
      elif type == "array" then map(walk(f)) | f
      else f end;
  def rel: if type == "string" and test("^/") then (split("/") | last) else . end;
  walk(
    if type == "object" then
      del(.started_at, .ended_at, .duration_s, .usage)
      | with_entries(.value |= rel)
    elif type == "array" then map(rel)
    else . end
  )'
for name in prompts.json output-log.json qa-results.json; do
  if [ -f "$SRC/$name" ]; then
    jq -S "$STRIP" "$SRC/$name" > "$DEST/$name"
  fi
done

echo "[PASS] golden example written to $DEST ($png_count PNGs)"
echo "[INFO] review and commit:"
echo "  git add examples/$BRAND-day-1-output"
echo "  git commit -m \"docs(examples): add $BRAND day-1 golden run output\""
