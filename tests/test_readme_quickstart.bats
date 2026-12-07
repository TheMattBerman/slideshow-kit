#!/usr/bin/env bats
# README Quick Start steps 3 and 4 must work verbatim in a fresh HOME.

setup() {
  TEST_HOME="$(mktemp -d)"
  export HOME="$TEST_HOME"
  export SLIDESHOW_BRANDS_ROOT="$TEST_HOME/slideshow-brands"   # step 2
  unset OPENAI_API_KEY TELEGRAM_BOT_TOKEN POSTIZ_API_KEY XDG_CONFIG_HOME
  export http_proxy="http://127.0.0.1:9" https_proxy="http://127.0.0.1:9"
  export HTTP_PROXY="$http_proxy" HTTPS_PROXY="$https_proxy"
  cd "$BATS_TEST_DIRNAME/.."
}

teardown() {
  rm -rf "$TEST_HOME"
}

# Print the first ```bash block under the README heading that starts with $1.
readme_block() {
  awk -v h="$1" '
    index($0, h) == 1 { inside = 1; next }
    inside && /^## / { exit }
    inside && /^### / { exit }
    inside && /^```bash$/ { grab = 1; next }
    grab && /^```$/ { exit }
    grab { print }
  ' README.md
}

@test "Quick Start steps 3 and 4 exist and step 4 is a dry run" {
  [ -n "$(readme_block '### 3. Create A Brand')" ]
  step4="$(readme_block '### 4. Render A Dry Run')"
  [[ "$step4" =~ "--dry-run" ]]
  [[ ! "$step4" =~ "--live" ]]
}

@test "Quick Start steps 3 and 4 run verbatim and write a 4:5 dry-run log" {
  readme_block '### 3. Create A Brand' > "$TEST_HOME/step3.sh"
  readme_block '### 4. Render A Dry Run' > "$TEST_HOME/step4.sh"
  run bash -e "$TEST_HOME/step3.sh"
  [ "$status" -eq 0 ]
  [ -f "$SLIDESHOW_BRANDS_ROOT/matt/brand-voice.md" ]
  run bash -e "$TEST_HOME/step4.sh"
  echo "$output"
  [ "$status" -eq 0 ]
  log="$SLIDESHOW_BRANDS_ROOT/matt/runs/quickstart/output-log.json"
  [ -f "$log" ]
  jq -e '.slide_results[0].status == "dry_run"
         and .model == "gpt-image-2.6-flare"
         and .sizes[0] == "1088x1360"
         and .delivered_sizes[0] == "1080x1350"' "$log"
  if ls "$SLIDESHOW_BRANDS_ROOT/matt/runs/quickstart/"*.png 2>/dev/null; then false; fi
}

@test "Quick Start step 5 is the only step with --live" {
  run grep -c -- "--live$" <(readme_block '### 5. Render For Real')
  [ "$output" -eq 1 ]
  for h in '### 1. Clone And Install' '### 2. Pick Where Brands Live' '### 3. Create A Brand' '### 4. Render A Dry Run'; do
    [[ ! "$(readme_block "$h")" =~ "--live" ]]
  done
}
