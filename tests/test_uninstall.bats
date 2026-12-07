#!/usr/bin/env bats

setup() {
  TEST_HOME="$(mktemp -d)"
  export HOME="$TEST_HOME"
  unset XDG_CONFIG_HOME  # never read or write the real ~/.config
  unset CODEX_HOME OPENCLAW_HOME
  mkdir -p "$HOME/.claude/skills/slideshow-kit"
  echo "fake" > "$HOME/.claude/skills/slideshow-kit/SKILL.md"
  cd "$BATS_TEST_DIRNAME/.."
}

teardown() {
  rm -rf "$TEST_HOME"
}

@test "uninstall.sh removes kit from ~/.claude/skills" {
  run ./uninstall.sh --yes
  [ "$status" -eq 0 ]
  [ ! -d "$HOME/.claude/skills/slideshow-kit" ]
}

@test "uninstall.sh preserves brand workspaces by default" {
  export SLIDESHOW_BRANDS_ROOT="$HOME/brands"
  mkdir -p "$HOME/brands/matt"
  echo "voice" > "$HOME/brands/matt/brand-voice.md"
  run ./uninstall.sh --yes
  [ -f "$HOME/brands/matt/brand-voice.md" ]
}

@test "uninstall.sh --codex and --target remove those installs" {
  mkdir -p "$HOME/.codex/skills/slideshow-kit" "$HOME/agent/skills/slideshow-kit"
  run ./uninstall.sh --yes --codex
  [ ! -d "$HOME/.codex/skills/slideshow-kit" ]
  run ./uninstall.sh --yes --target "$HOME/agent/skills"
  [ ! -d "$HOME/agent/skills/slideshow-kit" ]
}

@test "uninstall.sh leaves legacy installs alone unless --legacy" {
  mkdir -p "$HOME/.clawd/skills/slideshow-kit" "$HOME/oc/skills/slideshow-kit"
  export OPENCLAW_HOME="$HOME/oc"
  run ./uninstall.sh --yes
  [ -d "$HOME/.clawd/skills/slideshow-kit" ]
  run ./uninstall.sh --yes --legacy
  [ "$status" -eq 0 ]
  [ ! -d "$HOME/.clawd/skills/slideshow-kit" ]
  [ ! -d "$HOME/oc/skills/slideshow-kit" ]
}
