#!/usr/bin/env bats

setup() {
  TEST_HOME="$(mktemp -d)"
  export HOME="$TEST_HOME"
  unset XDG_CONFIG_HOME  # never read or write the real ~/.config
  export SLIDESHOW_BRANDS_ROOT="$TEST_HOME/brands"
  cd "$BATS_TEST_DIRNAME/.."
}
teardown() { rm -rf "$TEST_HOME"; }

@test "init_brand.sh creates workspace with three template files" {
  run ./scripts/init_brand.sh testbrand
  [ "$status" -eq 0 ]
  [ -d "$SLIDESHOW_BRANDS_ROOT/testbrand" ]
  [ -f "$SLIDESHOW_BRANDS_ROOT/testbrand/brand-voice.md" ]
  [ -f "$SLIDESHOW_BRANDS_ROOT/testbrand/brand-perspective.md" ]
  [ -f "$SLIDESHOW_BRANDS_ROOT/testbrand/visual-system.md" ]
  [ -f "$SLIDESHOW_BRANDS_ROOT/testbrand/config.json" ]
}

@test "init_brand.sh fails on duplicate brand without --force" {
  ./scripts/init_brand.sh testbrand
  run ./scripts/init_brand.sh testbrand
  [ "$status" -eq 1 ]
  [[ "$output" =~ "already exists" ]]
}

@test "init_brand.sh --force preserves brand DNA and config state" {
  ./scripts/init_brand.sh testbrand
  B="$SLIDESHOW_BRANDS_ROOT/testbrand"
  echo "custom voice" > "$B/brand-voice.md"
  echo "custom perspective" > "$B/brand-perspective.md"
  echo "custom visual" > "$B/visual-system.md"
  jq '.runs_history = 12 | .mode = "autopilot" | .postiz.integration_ids = ["int-1","int-2"] | .created_on = "2026-01-01"' \
    "$B/config.json" > "$B/c.tmp" && mv "$B/c.tmp" "$B/config.json"
  cp "$B/brand-voice.md" "$TEST_HOME/voice.before"
  cp "$B/brand-perspective.md" "$TEST_HOME/persp.before"
  run ./scripts/init_brand.sh testbrand --force
  [ "$status" -eq 0 ]
  cmp "$B/brand-voice.md" "$TEST_HOME/voice.before"
  cmp "$B/brand-perspective.md" "$TEST_HOME/persp.before"
  grep -q "^custom visual$" "$B/visual-system.md"
  [ "$(jq -r '.runs_history' "$B/config.json")" = "12" ]
  [ "$(jq -c '.postiz.integration_ids' "$B/config.json")" = '["int-1","int-2"]' ]
  [ "$(jq -r '.mode' "$B/config.json")" = "autopilot" ]
  [ "$(jq -r '.created_on' "$B/config.json")" = "2026-01-01" ]
}

@test "init_brand.sh --force restores a missing DNA file and missing config keys" {
  ./scripts/init_brand.sh testbrand
  B="$SLIDESHOW_BRANDS_ROOT/testbrand"
  rm "$B/brand-perspective.md"
  echo '{"brand":"testbrand","runs_history":3}' > "$B/config.json"
  run ./scripts/init_brand.sh testbrand --force
  [ "$status" -eq 0 ]
  grep -q "brand: testbrand" "$B/brand-perspective.md"
  [ "$(jq -r '.runs_history' "$B/config.json")" = "3" ]
  [ "$(jq -r '.default_style' "$B/config.json")" = "social_native" ]
  [ "$(jq -r '.mode' "$B/config.json")" = "draft" ]
}

@test "init_brand.sh --force leaves an unchanged config.json byte-identical" {
  ./scripts/init_brand.sh testbrand
  B="$SLIDESHOW_BRANDS_ROOT/testbrand"
  cp "$B/config.json" "$TEST_HOME/config.before"
  run ./scripts/init_brand.sh testbrand --force
  [ "$status" -eq 0 ]
  cmp "$B/config.json" "$TEST_HOME/config.before"
}

@test "init_brand.sh --reset-dna backs up then rewrites DNA from templates" {
  ./scripts/init_brand.sh testbrand
  B="$SLIDESHOW_BRANDS_ROOT/testbrand"
  echo "custom voice" > "$B/brand-voice.md"
  run ./scripts/init_brand.sh testbrand --force --reset-dna
  [ "$status" -eq 0 ]
  if grep -q "^custom voice$" "$B/brand-voice.md"; then false; fi
  grep -q "brand: testbrand" "$B/brand-voice.md"
  backup="$(find "$B/.backup" -name brand-voice.md | head -n1)"
  [ -n "$backup" ]
  grep -q "^custom voice$" "$backup"
}

@test "init_brand.sh --force keeps a customized brand-local style" {
  ./scripts/init_brand.sh testbrand
  B="$SLIDESHOW_BRANDS_ROOT/testbrand"
  echo "# my tweaks" >> "$B/styles/social_native/DESIGN.md"
  run ./scripts/init_brand.sh testbrand --force
  [ "$status" -eq 0 ]
  grep -q "# my tweaks" "$B/styles/social_native/DESIGN.md"
}

@test "init_brand.sh substitutes <slug> in templates" {
  ./scripts/init_brand.sh acme
  grep -q "brand: acme" "$SLIDESHOW_BRANDS_ROOT/acme/brand-voice.md"
  grep -q "brand: acme" "$SLIDESHOW_BRANDS_ROOT/acme/brand-perspective.md"
  grep -q "brand: acme" "$SLIDESHOW_BRANDS_ROOT/acme/visual-system.md"
}

@test "init_brand.sh copies social_native style into new brand" {
  run ./scripts/init_brand.sh styleddemo
  [ "$status" -eq 0 ]
  [ -d "$SLIDESHOW_BRANDS_ROOT/styleddemo/styles/social_native" ]
  [ -f "$SLIDESHOW_BRANDS_ROOT/styleddemo/styles/social_native/DESIGN.md" ]
}

@test "init_brand.sh writes default_style: social_native to config.json" {
  run ./scripts/init_brand.sh styleddemo
  [ "$status" -eq 0 ]
  grep -q '"default_style": "social_native"' "$SLIDESHOW_BRANDS_ROOT/styleddemo/config.json" \
    || grep -q '"default_style":"social_native"' "$SLIDESHOW_BRANDS_ROOT/styleddemo/config.json"
}

@test "init_brand.sh --force preserves social_native after re-init" {
  ./scripts/init_brand.sh styleddemo
  run ./scripts/init_brand.sh styleddemo --force
  [ "$status" -eq 0 ]
  grep -q "social_native" "$SLIDESHOW_BRANDS_ROOT/styleddemo/config.json"
  [ -d "$SLIDESHOW_BRANDS_ROOT/styleddemo/styles/social_native" ]
}
