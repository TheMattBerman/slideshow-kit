#!/usr/bin/env bats

setup() {
  KIT_DIR="$(cd "$BATS_TEST_DIRNAME/.." && pwd)"
  cd "$KIT_DIR"
  TMP="$(mktemp -d)"
  export HOME="$TMP/home"
  unset XDG_CONFIG_HOME  # never read or write the real ~/.config
  export SLIDESHOW_BRANDS_ROOT="$TMP/brands"
  RUN="$SLIDESHOW_BRANDS_ROOT/acme/runs/2026-12-01"
  mkdir -p "$RUN"
  echo png > "$RUN/social_native-slide-01-1080x1350.png"
  echo png > "$RUN/social_native-slide-02-1080x1350.png"
  echo png > "$RUN/social_native-slide-01-1080x1350.rejected-1.png"
  cat > "$RUN/output-log.json" <<JSON
{"model":"gpt-image-2.6-flare","started_at":"2026-12-01T10:00:00Z","ended_at":"2026-12-01T10:01:00Z",
 "duration_s":61.2,"slide_results":[{"output_path":"$RUN/social_native-slide-01-1080x1350.png","duration_s":3.1,"usage":{"t":1}}]}
JSON
  echo '{"slide-01":{"text":"hi","prompt":"p"}}' > "$RUN/prompts.json"
  echo '{"schema":"slideshow-kit/qa-results@1","status":"pass","images":[]}' > "$RUN/qa-results.json"
  export GOLDEN_DEST="$TMP/golden"
}

teardown() { rm -rf "$TMP"; }

@test "generate_golden_example.sh copies flat slides and JSON, deterministically" {
  run ./scripts/generate_golden_example.sh acme 2026-12-01
  [ "$status" -eq 0 ]
  [ -f "$GOLDEN_DEST/social_native-slide-01-1080x1350.png" ]
  [ -f "$GOLDEN_DEST/social_native-slide-02-1080x1350.png" ]
  [ ! -f "$GOLDEN_DEST/social_native-slide-01-1080x1350.rejected-1.png" ]
  [ -f "$GOLDEN_DEST/prompts.json" ]
  [ -f "$GOLDEN_DEST/qa-results.json" ]
  if grep -q "started_at\|ended_at\|duration_s\|usage" "$GOLDEN_DEST/output-log.json"; then false; fi
  if grep -q "$TMP" "$GOLDEN_DEST/output-log.json"; then false; fi
  [ "$(jq -r '.slide_results[0].output_path' "$GOLDEN_DEST/output-log.json")" = "social_native-slide-01-1080x1350.png" ]
}

@test "generate_golden_example.sh fails when the run has no slides" {
  rm "$SLIDESHOW_BRANDS_ROOT"/acme/runs/2026-12-01/*.png
  run ./scripts/generate_golden_example.sh acme 2026-12-01
  [ "$status" -eq 1 ]
}
