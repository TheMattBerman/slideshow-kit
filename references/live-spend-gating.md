# Live-Spend Gating

The kit can spend real money: OpenAI image generation (`gpt-image-2.6-flare`, with `gpt-image-2.6-sunburst` rerolls), the `gpt-5.6` scene director and text QA, postiz scheduled publishing, and Telegram bot quota. Live-spend gating exists so a misconfigured brand can't burn down a credit card on day one.

## The hard rules (from spec §9)

1. **Every new brand defaults to `mode: "draft"`** in its `config.json`. Set by `scripts/init_brand.sh`: not configurable at scaffold time.
2. **`mode` flips to `"autopilot"` only by explicit user edit** of `<brands_root>/<slug>/config.json`. The kit never writes `"autopilot"` automatically.
3. **`autopilot` is gated on `runs_history >= 7`.** The daily loop refuses to run in autopilot mode for any brand with fewer than 7 historical runs. Operators must accumulate 7 days of draft-reviewed output before flipping the switch.
4. **Nothing spends without `--live`.** `generate_styled_carousel.py` and `qa_slides.py` are dry-runs unless `--live` is passed (`--confirm-spend` is a deprecated alias). A live run prints the plan (images, model, quality, estimated cost) and asks for confirmation; a non-interactive run must also pass `--yes`, or it exits non-zero before any call.
   - `--max-images` caps the billed images, rerolls included (default: slides × sizes, which leaves no room for rerolls). A run that plans more images than the cap refuses before any call.
   - Rerolls of slides that fail text QA only use whatever budget `--max-images` leaves above the planned images.
5. **`doctor.sh` warns** when any brand is in autopilot mode with `runs_history < 7`. Exit code stays 0 (warn, not fail), but the operator sees it on every health check.

## The rationale

- **Draft-first builds taste before scale.** The first 7 days of any brand are the noisiest: voice extraction is rough, perspective filters miss, visual-system bugs are unpatched. Drafts force human review until the loop is dialed.
- **One bad config can't drain the API budget.** A typo'd `mode` or copy-pasted `integration_ids` would otherwise schedule garbage to a real LinkedIn page. The 7-day floor forces real eyes on real output before automation.
- **Telegram alerts work even when postiz fails.** Live spend on postiz can fail; the operator finds out via Telegram. The decoupling rule (spec §7.3) plus the live-spend gate together make the system safe to leave running.

## Where the gate lives in code

- `workflows/daily-loop.md` Step 2: refuses to run if `mode == "autopilot" && runs_history < 7`.
- `doctor.sh`: WARN line per-brand when same condition is true.
- `scripts/publish_postiz.sh`: refuses `--mode autopilot` (or a brand config in autopilot) when `runs_history < 7`, exit 1, before any postiz call.
- `skills/styled-carousel/scripts/generate_styled_carousel.py`: dry-run unless `--live`; plan + confirm (`--yes` when non-interactive); `--max-images` budget. The daily loop passes `--live --yes` only after Step 2's gate passes.

## Flipping a brand to autopilot

After at least 7 successful draft runs:

```bash
# 1. Confirm runs_history (stdlib parse: no jq runtime dep)
grep -o '"runs_history":[0-9]*' <brands_root>/<slug>/config.json
# expect: 7 or higher

# 2. Edit config.json
$EDITOR <brands_root>/<slug>/config.json
# change "mode": "draft" to "mode": "autopilot"

# 3. Verify with doctor
./doctor.sh
# expect: PASS for that brand, no autopilot warning
```

If you flip to autopilot and runs_history is < 7, the next daily-loop run will refuse and exit non-zero with a clear message.

## Override (intentional risk)

The daily loop has no override. `publish_postiz.sh` accepts `--i-know-autopilot-is-ungated` for operators who publish by hand and accept the risk. Otherwise, accumulate the run history first, either by running 7 real days in draft or by manually incrementing `runs_history` in `config.json`. Manual increment is your foot, your bullet.

## What "draft" actually does

`mode: "draft"` makes `publish_postiz.sh` invoke `postiz posts:create -t draft` (postiz CLI v2.0.13). Posts land in the postiz UI, status `draft`, awaiting human approve-and-publish. No external publishing happens. Image generation still spends OpenAI credits when the loop passes `--live`: the draft gate is on publishing, not on generation.

To keep generation free too, leave `--live` off the render step. Without it every render is a dry-run (prompts and logs only).
