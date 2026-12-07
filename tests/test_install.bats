#!/usr/bin/env bats

setup() {
  TEST_HOME="$(mktemp -d)"
  export HOME="$TEST_HOME"
  unset XDG_CONFIG_HOME CODEX_HOME
  cd "$BATS_TEST_DIRNAME/.."
  # npm spy: any call is recorded (installs must not touch npm by default).
  mkdir -p "$TEST_HOME/spy"
  cat > "$TEST_HOME/spy/npm" <<'SH'
#!/usr/bin/env bash
echo "npm $*" >> "$HOME/npm-calls.log"
SH
  chmod +x "$TEST_HOME/spy/npm"
  export PATH="$TEST_HOME/spy:$PATH"
}


# Build a PATH dir that links every tool on the system PATH except the named ones.
path_without() {
  local dir="$1"; shift
  mkdir -p "$dir"
  local d f n skip x
  for d in /usr/local/bin /usr/bin /bin; do
    [ -d "$d" ] || continue
    for f in "$d"/*; do
      n="${f##*/}"
      skip=0
      for x in "$@"; do [ "$n" = "$x" ] && skip=1; done
      [ "$skip" -eq 1 ] && continue
      [ -e "$dir/$n" ] || [ -L "$dir/$n" ] || ln -s "$f" "$dir/$n" 2>/dev/null || true
    done
  done
}

teardown() {
  rm -rf "$TEST_HOME"
}

@test "install.sh creates ~/.claude/skills when missing and copies the kit" {
  [ ! -d "$HOME/.claude" ]
  run ./install.sh --no-deps-check
  [ "$status" -eq 0 ]
  [ -f "$HOME/.claude/skills/slideshow-kit/SKILL.md" ]
  [ -f "$HOME/.claude/skills/slideshow-kit/skills/styled-carousel/scripts/openai_images.py" ]
  [ ! -d "$HOME/.claude/skills/slideshow-kit/.git" ]
}

@test "install.sh does not install into ~/.codex without --codex" {
  mkdir -p "$HOME/.codex/skills"
  run ./install.sh --no-deps-check
  [ "$status" -eq 0 ]
  [ ! -d "$HOME/.codex/skills/slideshow-kit" ]
}

@test "install.sh --codex also installs into CODEX_HOME/skills" {
  export CODEX_HOME="$TEST_HOME/codex-home"
  run ./install.sh --codex --no-deps-check
  [ "$status" -eq 0 ]
  [ -f "$HOME/.claude/skills/slideshow-kit/SKILL.md" ]
  [ -f "$CODEX_HOME/skills/slideshow-kit/SKILL.md" ]
}

@test "install.sh --target installs into a custom skills dir" {
  run ./install.sh --target "$TEST_HOME/agent/skills" --no-deps-check
  [ "$status" -eq 0 ]
  [ -f "$TEST_HOME/agent/skills/slideshow-kit/SKILL.md" ]
  [ ! -d "$HOME/.claude/skills/slideshow-kit" ]
}

@test "install.sh --dry-run copies nothing" {
  run ./install.sh --dry-run --codex --no-deps-check
  [ "$status" -eq 0 ]
  [[ "$output" =~ "[dry-run]" ]]
  [ ! -e "$HOME/.claude" ]
  [ ! -e "$HOME/.codex" ]
  [ ! -e "$HOME/.config/slideshow-kit/config.json" ]
}

@test "install.sh never calls npm without --with-postiz" {
  run ./install.sh --no-deps-check
  [ "$status" -eq 0 ]
  [ ! -f "$HOME/npm-calls.log" ]
}

@test "install.sh --with-postiz installs the postiz CLI via npm" {
  # Hide any real postiz/npm so the spy is the only npm on PATH.
  path_without "$TEST_HOME/nopostiz" postiz npm
  PATH="$TEST_HOME/spy:$TEST_HOME/nopostiz" run ./install.sh --no-deps-check --with-postiz
  [ "$status" -eq 0 ]
  grep -q "npm install -g postiz" "$HOME/npm-calls.log"
}

@test "install.sh scaffolds the XDG global config with the kit VERSION" {
  run ./install.sh --no-deps-check
  [ "$status" -eq 0 ]
  [ -f "$HOME/.config/slideshow-kit/config.json" ]
  [ "$(jq -r .kit_version "$HOME/.config/slideshow-kit/config.json")" = "$(cat VERSION)" ]
}

@test "install.sh re-install replaces stale files and keeps a working install" {
  ./install.sh --no-deps-check
  echo stale > "$HOME/.claude/skills/slideshow-kit/stale-file.txt"
  run ./install.sh --no-deps-check
  [ "$status" -eq 0 ]
  [ ! -f "$HOME/.claude/skills/slideshow-kit/stale-file.txt" ]
  [ -f "$HOME/.claude/skills/slideshow-kit/SKILL.md" ]
}

@test "install.sh without rsync falls back to cp and leaves a working install" {
  ./install.sh --no-deps-check
  # PATH with every tool except rsync.
  path_without "$TEST_HOME/norsync" rsync
  PATH="$TEST_HOME/norsync" run ./install.sh --no-deps-check
  [ "$status" -eq 0 ]
  [ -f "$HOME/.claude/skills/slideshow-kit/SKILL.md" ]
  [ -f "$HOME/.claude/skills/slideshow-kit/scripts/init_brand.sh" ]
  [ ! -d "$HOME/.claude/skills/slideshow-kit/.git" ]
  if ls -d "$HOME/.claude/skills/slideshow-kit".tmp.* 2>/dev/null; then false; fi
}

@test "install.sh rejects unknown flags" {
  run ./install.sh --bogus
  [ "$status" -eq 2 ]
}
