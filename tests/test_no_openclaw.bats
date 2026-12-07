#!/usr/bin/env bats
# OpenClaw / Hermes are no longer install targets. The only allowed mentions:
# CHANGELOG history, example social copy, the legacy-config fallback in the
# brands-root resolvers (and their tests), and uninstall.sh --legacy.

setup() {
  cd "$BATS_TEST_DIRNAME/.."
}

@test "no openclaw/clawd/hermes references outside the allowed files" {
  run bash -c "grep -rniIE 'openclaw|clawd|hermes' --exclude-dir=.git --exclude-dir=node_modules --exclude-dir=__pycache__ . \
    | grep -vE '^\./(CHANGELOG\.md|lib/hook_patterns\.py|references/hook-patterns\.md|references/concept-patterns/|lib/brands_root\.py|scripts/_brands_root\.py|scripts/_resolve_brands_root\.sh|uninstall\.sh|\.github/workflows/ci\.yml|tests/test_no_openclaw\.bats|tests/test_brands_root\.py|tests/test_brand_management\.bats|tests/test_uninstall\.bats)' \
    | grep -v 'github.com/TheMattBerman/openclaw-100k-posts-kit'"
  echo "$output"
  [ -z "$output" ]
}

@test "openclaw.example.json is gone" {
  [ ! -e openclaw.example.json ]
}

@test "SKILL.md files carry no openclaw metadata block" {
  if grep -q "openclaw" SKILL.md; then false; fi
  if grep -q "openclaw" skills/styled-carousel/SKILL.md; then false; fi
}
