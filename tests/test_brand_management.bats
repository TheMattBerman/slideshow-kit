#!/usr/bin/env bats

setup() {
  TEST_HOME="$(mktemp -d)"
  export HOME="$TEST_HOME"
  unset XDG_CONFIG_HOME BRANDS_ROOT
  export SLIDESHOW_BRANDS_ROOT="$TEST_HOME/brands"
  cd "$BATS_TEST_DIRNAME/.."
  ./scripts/init_brand.sh acme
  ./scripts/init_brand.sh beta
}
teardown() { rm -rf "$TEST_HOME"; }

@test "list_brands.sh lists all brand workspaces" {
  run ./scripts/list_brands.sh
  [ "$status" -eq 0 ]
  [[ "$output" =~ "acme" ]]
  [[ "$output" =~ "beta" ]]
}

@test "list_brands.sh marks default brand" {
  ./scripts/switch_brand.sh acme
  run ./scripts/list_brands.sh
  [[ "$output" =~ "acme (default)" ]] || [[ "$output" =~ acme.*default ]]
}

@test "switch_brand.sh sets default in global config" {
  run ./scripts/switch_brand.sh beta
  [ "$status" -eq 0 ]
  grep -q '"default_brand": "beta"' "$HOME/.config/slideshow-kit/config.json"
}

@test "switch_brand.sh fails on non-existent brand" {
  run ./scripts/switch_brand.sh nonexistent
  [ "$status" -eq 1 ]
}

@test "switch_brand.sh honors XDG_CONFIG_HOME" {
  export XDG_CONFIG_HOME="$TEST_HOME/xdg"
  run ./scripts/switch_brand.sh acme
  [ "$status" -eq 0 ]
  grep -q '"default_brand": "acme"' "$TEST_HOME/xdg/slideshow-kit/config.json"
}

@test "legacy global config is still read, with a deprecation WARN" {
  unset SLIDESHOW_BRANDS_ROOT
  mkdir -p "$HOME/.clawd/slideshow-kit"
  printf '{"brands_root": "%s", "default_brand": "beta"}\n' "$TEST_HOME/brands" \
    > "$HOME/.clawd/slideshow-kit/config.json"
  run ./scripts/list_brands.sh
  [ "$status" -eq 0 ]
  [[ "$output" =~ "beta (default)" ]]
  [[ "$output" =~ "legacy config" ]]
}

@test "new XDG config wins over the legacy config" {
  unset SLIDESHOW_BRANDS_ROOT
  mkdir -p "$HOME/.clawd/slideshow-kit" "$HOME/.config/slideshow-kit"
  echo '{"brands_root": "/nonexistent/legacy"}' > "$HOME/.clawd/slideshow-kit/config.json"
  printf '{"brands_root": "%s", "default_brand": "acme"}\n' "$TEST_HOME/brands" \
    > "$HOME/.config/slideshow-kit/config.json"
  run ./scripts/list_brands.sh
  [ "$status" -eq 0 ]
  [[ "$output" =~ "acme (default)" ]]
  [[ ! "$output" =~ "legacy config" ]]
}
