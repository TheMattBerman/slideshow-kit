#!/usr/bin/env bash
# Remove slideshow-kit skill installs. Brand workspaces are kept unless
# --purge-brands is passed. Compatible with macOS bash 3.2.
set -euo pipefail

KIT_NAME="slideshow-kit"
TARGET_BASE="$HOME/.claude/skills"
CODEX=0
LEGACY=0
YES=0
PURGE_BRANDS=0

usage() {
  cat <<USAGE
Usage: $0 [--target PATH] [--codex] [--legacy] [--yes] [--purge-brands] [--help]

Options:
  --target PATH    Skills directory to remove from (default: ~/.claude/skills)
  --codex          Also remove from \${CODEX_HOME:-~/.codex}/skills
  --legacy         Also remove old installs from ~/.clawd/skills and
                   \$OPENCLAW_HOME/skills (pre-0.9 installer locations)
  --yes            Do not ask for confirmation
  --purge-brands   Also delete the resolved brands root (DESTRUCTIVE)
USAGE
}

while [ $# -gt 0 ]; do
  case "$1" in
    --target)
      [ $# -ge 2 ] || { echo "[FAIL] --target needs a path" >&2; exit 2; }
      TARGET_BASE="$2"; shift 2 ;;
    --codex) CODEX=1; shift ;;
    --legacy) LEGACY=1; shift ;;
    --yes) YES=1; shift ;;
    --purge-brands) PURGE_BRANDS=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown flag: $1" >&2; usage >&2; exit 2 ;;
  esac
done

TARGETS="${TARGET_BASE%/}/$KIT_NAME"
if [ "$CODEX" -eq 1 ]; then
  TARGETS="$TARGETS
${CODEX_HOME:-$HOME/.codex}/skills/$KIT_NAME"
fi
if [ "$LEGACY" -eq 1 ]; then
  TARGETS="$TARGETS
$HOME/.clawd/skills/$KIT_NAME"
  if [ -n "${OPENCLAW_HOME:-}" ]; then
    TARGETS="$TARGETS
$OPENCLAW_HOME/skills/$KIT_NAME"
  fi
fi

OLD_IFS="$IFS"
IFS='
'
if [ "$YES" -ne 1 ]; then
  echo "Will remove:"
  for t in $TARGETS; do [ -d "$t" ] && echo "  $t"; done
  IFS="$OLD_IFS"
  read -rp "Continue? [y/N] " ans
  [ "$ans" = "y" ] || [ "$ans" = "Y" ] || exit 0
  IFS='
'
fi

for t in $TARGETS; do
  if [ -d "$t" ]; then
    rm -rf "$t"
    echo "[PASS] removed $t"
  fi
done
IFS="$OLD_IFS"

if [ "$PURGE_BRANDS" -eq 1 ]; then
  # shellcheck disable=SC1091
  source "$(dirname "$0")/scripts/_resolve_brands_root.sh"
  if [ -d "$BRANDS_ROOT" ]; then
    rm -rf "$BRANDS_ROOT"
    echo "[PASS] removed brand workspaces at $BRANDS_ROOT"
  fi
else
  echo "[INFO] preserved brand workspaces (use --purge-brands to remove)"
fi
