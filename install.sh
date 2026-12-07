#!/usr/bin/env bash
# Install slideshow-kit as a SKILL.md skill (Claude Code by default).
# Compatible with macOS bash 3.2.
set -euo pipefail

KIT_DIR="$(cd "$(dirname "$0")" && pwd)"
KIT_NAME="slideshow-kit"
TARGET_BASE="$HOME/.claude/skills"
CODEX=0
DRY_RUN=0
WITH_POSTIZ=0
NO_DEPS_CHECK=0

usage() {
  cat <<USAGE
Usage: $0 [--target PATH] [--codex] [--dry-run] [--with-postiz] [--no-deps-check] [--help]

Install ${KIT_NAME} into an agent skills directory. Built for Claude Code and
Codex; works with any agent that reads SKILL.md skills (use --target).

Options:
  --target PATH     Skills directory to install into (default: ~/.claude/skills,
                    created if missing)
  --codex           Also install into \${CODEX_HOME:-~/.codex}/skills
  --dry-run         Print what would happen; copy nothing
  --with-postiz     Also install the postiz CLI (npm i -g postiz) and run
                    'postiz login' (skipped with a WARN when npm is missing)
  --no-deps-check   Skip the python3 / jq / PyYAML checks
  --help            Show this help
USAGE
}

while [ $# -gt 0 ]; do
  case "$1" in
    --target)
      [ $# -ge 2 ] || { echo "[FAIL] --target needs a path" >&2; exit 2; }
      TARGET_BASE="$2"; shift 2 ;;
    --codex) CODEX=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    --with-postiz) WITH_POSTIZ=1; shift ;;
    --no-deps-check) NO_DEPS_CHECK=1; shift ;;
    # Accepted for compatibility with older docs; postiz auth is opt-in now.
    --no-postiz-auth) shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown flag: $1" >&2; usage >&2; exit 2 ;;
  esac
done

# 1. Dependency checks (WARN only; the kit itself is copied regardless).
if [ "$NO_DEPS_CHECK" -eq 0 ]; then
  for cmd in python3 jq; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
      echo "[FAIL] missing required command: $cmd" >&2
      exit 1
    fi
  done
  if ! python3 -c 'import yaml' >/dev/null 2>&1; then
    echo "[WARN] PyYAML not importable by python3. Run: pip install -r \"$KIT_DIR/requirements.txt\""
  fi
fi

TARGETS="${TARGET_BASE%/}"
if [ "$CODEX" -eq 1 ]; then
  TARGETS="$TARGETS
${CODEX_HOME:-$HOME/.codex}/skills"
fi

copy_kit() {
  # copy_kit <dest>: copy the kit to <dest> without ever leaving <dest>
  # half-deleted. New content lands in <dest>.tmp.$$ first.
  local dest="$1" staging="$1.tmp.$$" old="$1.old.$$"
  rm -rf "$staging"
  mkdir -p "$staging"
  if command -v rsync >/dev/null 2>&1; then
    rsync -a --delete \
      --exclude '.git/' --exclude '/.github/' --exclude '/brands/' --exclude 'runs/' \
      --exclude 'output/' --exclude '__pycache__/' --exclude '.pytest_cache/' \
      --exclude '.env' --exclude '.worktrees/' \
      "$KIT_DIR/" "$staging/"
  else
    cp -R "$KIT_DIR"/. "$staging"/
    rm -rf "$staging/.git" "$staging/.github" "$staging/brands" "$staging/runs" \
      "$staging/evals/output" "$staging/.pytest_cache" "$staging/.env" "$staging/.worktrees"
    find "$staging" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
  fi
  if [ -e "$dest" ]; then
    mv "$dest" "$old"
  fi
  mv "$staging" "$dest"
  rm -rf "$old"
}

# 2. Install to each target.
OLD_IFS="$IFS"
IFS='
'
for base in $TARGETS; do
  IFS="$OLD_IFS"
  dest="$base/$KIT_NAME"
  if [ "$DRY_RUN" -eq 1 ]; then
    echo "[dry-run] mkdir -p '$base'"
    if command -v rsync >/dev/null 2>&1; then
      echo "[dry-run] rsync -a --delete '$KIT_DIR/' -> '$dest/' (via staging dir)"
    else
      echo "[dry-run] cp -R '$KIT_DIR/.' -> '$dest/' (via staging dir)"
    fi
    continue
  fi
  mkdir -p "$base"
  copy_kit "$dest"
  echo "[PASS] installed to $dest"
done
IFS="$OLD_IFS"

# 3. Optional postiz CLI.
if [ "$WITH_POSTIZ" -eq 1 ]; then
  if [ "$DRY_RUN" -eq 1 ]; then
    echo "[dry-run] npm install -g postiz && postiz login"
  elif ! command -v npm >/dev/null 2>&1; then
    echo "[WARN] --with-postiz: npm not found; skipping postiz CLI install"
  else
    if ! command -v postiz >/dev/null 2>&1; then
      echo "[INFO] installing postiz CLI"
      npm install -g postiz || echo "[WARN] npm install -g postiz failed"
    fi
    if command -v postiz >/dev/null 2>&1; then
      echo "[INFO] running postiz login (interactive)"
      postiz login || echo "[WARN] postiz login skipped or failed"
    fi
  fi
fi

# 4. Scaffold the global config (XDG).
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/slideshow-kit"
CONFIG="$CONFIG_DIR/config.json"
KIT_VERSION="$(cat "$KIT_DIR/VERSION" 2>/dev/null || echo unknown)"
if [ "$DRY_RUN" -eq 1 ]; then
  [ -f "$CONFIG" ] || echo "[dry-run] would scaffold $CONFIG (kit_version $KIT_VERSION)"
elif [ ! -f "$CONFIG" ]; then
  mkdir -p "$CONFIG_DIR"
  if command -v jq >/dev/null 2>&1; then
    jq -n --arg v "$KIT_VERSION" '{brands_root: null, default_brand: null, kit_version: $v}' > "$CONFIG"
  else
    printf '{\n  "brands_root": null,\n  "default_brand": null,\n  "kit_version": "%s"\n}\n' "$KIT_VERSION" > "$CONFIG"
  fi
  echo "[PASS] scaffolded $CONFIG"
fi

[ "$DRY_RUN" -eq 1 ] && { echo "[dry-run] nothing was copied"; exit 0; }

cat <<'NEXT'

[PASS] Slideshow Kit installed.

Next steps:
  1. Python deps:        pip install -r requirements.txt
  2. Brands location:    export SLIDESHOW_BRANDS_ROOT="$HOME/slideshow-brands"
  3. Scaffold a brand:   ./scripts/init_brand.sh <slug>
  4. Health check:       ./doctor.sh

Rendering is a dry-run unless you pass --live (spends OpenAI credits).
Optional: --with-postiz for publishing, references/telegram-setup.md for alerts.
NEXT
