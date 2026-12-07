#!/usr/bin/env bash
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "$0")" && pwd)"

EXIT=0

check() {
  local level="$1"; local msg="$2"
  echo "[$level] $msg"
  if [ "$level" = "FAIL" ]; then EXIT=1; fi
  return 0
}

KIT_NAME="slideshow-kit"

# 1. Skill installs (Claude Code, Codex, or a custom --target via
#    SLIDESHOW_KIT_SKILLS_DIR).
installed=0
for path in "$HOME/.claude/skills/$KIT_NAME" \
            "${CODEX_HOME:-$HOME/.codex}/skills/$KIT_NAME" \
            "${SLIDESHOW_KIT_SKILLS_DIR:-/nonexistent}/$KIT_NAME"; do
  if [ -d "$path" ]; then
    check PASS "installed: $path"
    installed=1
  fi
done
if [ "$installed" -eq 0 ]; then
  check FAIL "no skill installs detected: run ./install.sh (or ./install.sh --codex)"
fi

# 2. Python runtime + modules
if command -v python3 >/dev/null 2>&1; then
  if python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
    check PASS "python3 $(python3 -c 'import platform; print(platform.python_version())')"
  else
    check FAIL "python3 >= 3.10 required (found $(python3 -c 'import platform; print(platform.python_version())' 2>/dev/null))"
  fi
  if python3 -c 'import yaml' 2>/dev/null; then
    check PASS "PyYAML importable"
  else
    check FAIL "PyYAML missing: pip install -r requirements.txt"
  fi
  python3 -c 'import PIL' 2>/dev/null \
    && check PASS "Pillow importable (1080-wide delivery resize)" \
    || check WARN "Pillow missing: slides are delivered at native size (pip install Pillow)"
  python3 -c 'import certifi' 2>/dev/null \
    && check PASS "certifi importable" \
    || check WARN "certifi missing: no SSL fallback on Python.org installs (pip install certifi)"
else
  check FAIL "python3 not found"
fi

# 3. jq (used by brand, publish and golden scripts)
if command -v jq >/dev/null 2>&1; then
  check PASS "jq: $(command -v jq)"
else
  check FAIL "jq missing (brew install jq / apt install jq)"
fi

# 4. OpenAI key + model defaults
if [ -n "${OPENAI_API_KEY:-}" ]; then
  check PASS "OPENAI_API_KEY present (live renders still need --live)"
else
  check WARN "OPENAI_API_KEY missing: dry-runs and codex-native work; --live renders and QA will refuse"
fi
models="$(python3 -c "import sys; sys.path.insert(0, '$REPO_ROOT/skills/styled-carousel/scripts'); import openai_images as o, qa_slides as q; print('standard=' + o.MODEL_TIERS['standard'] + ' (default), premium=' + o.MODEL_TIERS['premium'] + ', qa/director=' + q.DEFAULT_QA_MODEL)" 2>/dev/null || true)"
[ -n "$models" ] && echo "[INFO] image tiers: $models"

# 3. postiz CLI
if command -v postiz >/dev/null 2>&1; then
  check PASS "postiz CLI installed"
else
  check WARN "postiz CLI missing - install with: npm i -g postiz"
fi

# 3a. POSTIZ_API_URL sanity check (self-hosted gotcha)
if [ -n "${POSTIZ_API_URL:-}" ]; then
  if printf '%s' "$POSTIZ_API_URL" | grep -qE '/api/?$'; then
    check PASS "POSTIZ_API_URL set with /api suffix: $POSTIZ_API_URL"
  else
    check WARN "POSTIZ_API_URL is set but does not end in /api. Self-hosted postiz CLI requires the /api suffix; without it the CLI hits the auth UI and gets HTML back. Set POSTIZ_API_URL=<host>/api."
  fi
fi

# 4. Telegram (optional)
if [ -n "${TELEGRAM_BOT_TOKEN:-}" ]; then
  check PASS "TELEGRAM_BOT_TOKEN present"
else
  check WARN "TELEGRAM_BOT_TOKEN missing: Telegram check-in disabled (see references/telegram-setup.md)"
fi

# 5. Brands root
ENV_BRANDS_ROOT="${SLIDESHOW_BRANDS_ROOT:-${BRANDS_ROOT:-}}"
# shellcheck disable=SC1091
source "$(dirname "$0")/scripts/_resolve_brands_root.sh"
cfg_root=""
cfg_file="$(_slideshow_kit_read_config 2>/dev/null || true)"
if [ -n "$cfg_file" ]; then
  cfg_root="$(jq -r '.brands_root // empty' "$cfg_file" 2>/dev/null || true)"
fi
if [ -z "$ENV_BRANDS_ROOT" ] && [ -z "$cfg_root" ]; then
  check WARN "brands root is cwd-relative ($BRANDS_ROOT). Skills run from any directory; set SLIDESHOW_BRANDS_ROOT (or brands_root in $SLIDESHOW_KIT_CONFIG)"
else
  check PASS "brands root: $BRANDS_ROOT"
fi

# 6. Per-brand health
if [ -d "$BRANDS_ROOT" ]; then
  for brand_dir in "$BRANDS_ROOT"/*/; do
    [ -d "$brand_dir" ] || continue
    slug="$(basename "$brand_dir")"
    missing=()
    for f in brand-voice.md brand-perspective.md visual-system.md; do
      [ -f "$brand_dir/$f" ] || missing+=("$f")
    done
    if [ "${#missing[@]}" -eq 0 ]; then
      check PASS "brand[$slug]: all DNA files present"
    else
      check FAIL "brand[$slug]: missing ${missing[*]}"
    fi

    # Autopilot live-spend gate (per references/live-spend-gating.md)
    cfg="$brand_dir/config.json"
    if [ -f "$cfg" ]; then
      bmode="$(grep -o '"mode":[^,}]*' "$cfg" | head -n1 | sed 's/.*"mode"://; s/[" ]//g')"
      bruns="$(grep -o '"runs_history":[0-9]*' "$cfg" | head -n1 | sed 's/.*"runs_history"://')"
      if [ "${bmode:-}" = "autopilot" ] && [ "${bruns:-0}" -lt 7 ]; then
        check WARN "brand[$slug]: autopilot mode with only ${bruns:-0} runs of history (required: 7); see references/live-spend-gating.md"
      fi
    fi

    # v0.6.0: warn if any brand has an empty or missing styles dir.
    styles_dir="$brand_dir/styles"
    if [ ! -d "$styles_dir" ]; then
      echo "[WARN] brand $slug has no styles/ dir; run scripts/init_brand.sh --force or scripts/add_style.sh" >&2
    else
      style_count=$(find "$styles_dir" -mindepth 1 -maxdepth 1 -type d 2>/dev/null | wc -l | tr -d ' ')
      if [ "$style_count" -eq 0 ]; then
        echo "[WARN] brand $slug has empty styles/ dir; run scripts/add_style.sh" >&2
      fi
    fi

    # v0.6.1: warn if brand visual-system.md is prose-shaped or hybrid-shaped (Bug 19 guard).
    visual_system="$brand_dir/visual-system.md"
    if [ -f "$visual_system" ]; then
      first=$(head -n1 "$visual_system")
      needs_migration=0
      if [ "$first" != "---" ]; then
        needs_migration=1
      else
        # Hybrid: frontmatter exists but no canonical visual-token keys.
        frontmatter=$(awk 'NR==1{next} /^---$/{exit} {print}' "$visual_system")
        if ! echo "$frontmatter" | grep -qE '^(palette|typography|layout|image_treatment|ui_chrome):'; then
          needs_migration=1
        fi
      fi
      if [ "$needs_migration" -eq 1 ]; then
        if [ "$first" != "---" ]; then
          echo "[WARN] brand $slug: visual-system.md is prose-shaped, brand-layer tokens are not contributing to the resolver merge."
        else
          echo "[WARN] brand $slug: visual-system.md is missing visual-token frontmatter, brand-layer tokens are not contributing to the resolver merge."
        fi
        echo "       Run: ./scripts/migrate_brand_visual_system.sh --brand $slug"
      fi
    fi

    # v0.6.1: lint brand-voice.md for kit-default rule violations.
    brand_voice="$brand_dir/brand-voice.md"
    if [ -f "$brand_voice" ]; then
      lint_status=0
      lint_out=$("$REPO_ROOT/scripts/lint_script.sh" "$brand_voice" 2>&1) || lint_status=$?
      if [ "$lint_status" -ne 0 ]; then
        while IFS= read -r line; do
          case "$line" in
            *"["*"]"*)
              rule_id=$(echo "$line" | sed -E 's/.*\[([^]]+)\].*/\1/')
              echo "[WARN] brand $slug: brand-voice.md violates $rule_id"
              ;;
          esac
        done <<< "$lint_out"
      fi
      unset lint_status
    fi
  done
else
  check WARN "no brands found at $BRANDS_ROOT: run scripts/init_brand.sh <slug>"
fi

exit "$EXIT"
