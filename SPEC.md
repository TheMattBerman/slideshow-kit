# Slideshow Kit: Spec

Technical contract for inputs, outputs, and validation rules.

## Brand DNA contract

Three required files per brand at `<brands_root>/<slug>/`:

### brand-voice.md
- YAML frontmatter: `brand`, `extracted-from` (paste|interview|hybrid|manual), `extracted-on` (YYYY-MM-DD), `sample-count` (int)
- Markdown sections (all required): `# Voice Principles`, `# Structure`, `# Signature Patterns`, `# What NOT to Do`, `# Length / Format`

### brand-perspective.md
- YAML frontmatter: `brand`, `extracted-from`, `last-updated` (YYYY-MM-DD)
- Markdown sections (all required): `# ICP`, `# Pillars`, `# Hot Takes`, `# Things We Don't Talk About`, `# Trend Filters`

### visual-system.md
- YAML frontmatter: `brand`, `last-updated`
- Markdown sections (all required): `# Palette`, `# Typography`, `# Layout`, `# Vibe Rules`, `# Output sizes`

Validators in `tests/test_validate_brand.py` check presence of all required sections and frontmatter keys.

## Brand workspace contract

`<brands_root>/<slug>/`:
- `brand-voice.md` (required)
- `brand-perspective.md` (required)
- `visual-system.md` (required)
- `config.json` (auto-created by init_brand.sh: postiz integration ids, telegram chat_id, mode, lookback_days)
- `runs/<YYYY-MM-DD>/` (created per daily run)

### config.json schema

`<brands_root>/<slug>/config.json` is auto-created by `init_brand.sh`. `init_brand.sh --force` adds missing keys and never rewrites existing ones (`runs_history`, `postiz`, `mode`, `created_on` survive).

- `mode` (`draft` | `autopilot`): live-spend mode. New brands start in `draft`; see `references/live-spend-gating.md`.
- `runs_history` (int): completed daily runs. Autopilot needs 7 or more.
- `lookback_days` (int): daily-loop trend lookback window
- `posts_per_day`, `default_style`, `styles_per_day`: daily-loop render plan
- `checkin` (object): `channel`, `timeout_minutes`, `telegram_chat_id`
- `postiz` (object): `integration_ids`
- `stealads` (object): `enabled` (default `false`), `brand` (StealAds brand name or `null`). Enables the optional, read-only daily-loop Step 3b.
- `created_on` (YYYY-MM-DD)

## Global config

`${XDG_CONFIG_HOME:-~/.config}/slideshow-kit/config.json`: `brands_root`, `default_brand`, `kit_version`. The pre-0.9 location is still read with a one-line deprecation WARN (removed in 0.10). Brands-root resolution: `--brands-root` flag, `$SLIDESHOW_BRANDS_ROOT` (or `$BRANDS_ROOT`), global config, legacy config, `./brands`.

## Carousel skill contract

`skills/styled-carousel/scripts/generate_styled_carousel.py`

Inputs:
- `--brand <slug>` (required), `--script <path>` (required), `--style <name>` (default: brand `default_style`)
- `--output <dir>` (default `<brands_root>/<slug>/runs/<date>/`)
- `--sizes <list>`: ratios (`4:5`, `1:1`, `9:16`, `16:9`) or exact sizes. Default: the style's `output_size`/`aspect_ratio`, else `4:5`.
- Spend: dry-run unless `--live` (`--confirm-spend` is a deprecated alias). `--yes` is required when stdin is not a TTY. `--max-images N` caps billed images, rerolls included (default slides × sizes).
- Model: `--tier standard|premium` (`gpt-image-2.6-flare` / `gpt-image-2.6-sunburst`), `--model <id>`, `--quality` (default `high`), `--complexity`.
- QA: `--qa`/`--no-qa` (on by default for live API runs), `--max-rerolls` (default 1), `--qa-model` (default `gpt-5.6`).

Outputs:
- One PNG per slide per size: `<style>-slide-<NN>-<WxH>.png` at the delivered size. Rerolled-away images stay as `*.rejected-<N>.png`.
- Dry-run: one `<style>-slide-<NN>-<WxH>.prompt.txt` per image instead of PNGs.
- `prompts.json`: exact prompt and slide text per slide
- `output-log.json` (see below)
- `qa-results.json` (live runs with QA; see below)

Exit codes: 0 all slides ok (and QA passed when run); 1 any slide failed or still fails QA, or the spend gate refused before any call (no `OPENAI_API_KEY`, no `--yes` off a TTY, planned images over `--max-images`); 2 usage or invalid size.

### output-log.json

Top level: `brand`, `style`, `model`, `tier`, `quality`, `complexity`, `slides`, `sizes` (native render sizes), `delivered_sizes`, `ratios`, `images_planned`, `images_ok`, `images_failed`, `images_dry_run`, `images_generated` (rerolls included), `max_images`, `max_rerolls`, `slides_ok`, `slides_completed`, `slides_failed`, `dry_run`, `live`, `generation_provider` (`dry-run` | `api` | `codex-native`), `qa_status` (`pass` | `fail` | `skipped`), `qa_model`, `qa_floors`, `format_name`, `close_action`, lint flags, `visual_director_used`, `director_model`, `scene_direction_source`, `started_at`, `ended_at`, `duration_s`.

`slide_results[]`: `slide_number`, `role`, `ratio`, `size`/`native_size`, `delivered_size`, `status` (`ok` | `failed` | `dry_run` | `pending_codex_native`), `model`, `tier`, `quality`, `complexity`, `endpoint`, `attempts`, `usage` (as returned by the API), `postprocess` (resize method, or `none:pillow_unavailable`), `output_path`, `prompt_path`, `duration_s`, `error`.

### qa-results.json

Schema id `slideshow-kit/qa-results@1`, validated by `qa_slides.validate_results`. Top level: `schema`, `status` (`pass` | `fail` | `skipped`), `qa_model`, `floors`, `images[]`. Each image: `slide_number`, `size`, `output_path`, `verdict` (`pass` | `fail` | `error`), `attempts`, `model`, `qa_model`, `scores`, `missing_words`, `extra_words`, `char_ratio`, `issues`, `reasons`, `rejected`.

The vision model (`gpt-5.6`, strict JSON schema) only transcribes and scores. Python decides: a slide fails on any missing or extra word (thread indicators like `2/7` are forgiven) or any score below its floor (defaults: legibility 80, text_in_frame 90, contrast 75, artifact_free 70; override with `qa_floors` in the style's `style.yaml`). The daily loop builds `post-NN.json` only from runs with `qa_status == "pass"`.

## Cross-agent install contract

`install.sh` copies the kit into one or more skills directories:
- `--target PATH` (default `~/.claude/skills/`, created if missing)
- `--codex` adds `${CODEX_HOME:-~/.codex}/skills/`

The copy lands in `<target>/slideshow-kit.tmp.<pid>` first (rsync with excludes, or `cp -R` when rsync is missing) and is moved into place only after it succeeds. `--dry-run` prints the plan and copies nothing. `--with-postiz` is the only path that calls npm. The installer scaffolds `${XDG_CONFIG_HOME:-~/.config}/slideshow-kit/config.json` with `kit_version` from `VERSION`. Missing python3/jq/PyYAML are WARNs; `--no-deps-check` skips them.

## Doctor contract

`doctor.sh` exits 0 if all checks PASS or WARN, exits 1 if any check FAILs. Output format: one line per check, prefix `[PASS]`, `[WARN]`, or `[FAIL]`.
