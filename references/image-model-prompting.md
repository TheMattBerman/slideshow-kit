# Image Model Prompting Reference

Models, sizes, and known gotchas for the OpenAI Images API as the kit uses it. The client lives in `skills/styled-carousel/scripts/openai_images.py`; `gpt_image_2.py` is a thin compatibility shim over it.

## Models

| Tier | Model | Used for |
|---|---|---|
| `standard` (default) | `gpt-image-2.6-flare` | Every first render |
| `premium` | `gpt-image-2.6-sunburst` | Rerolls of slides that fail text QA, or `--tier premium` |

`--model <id>` overrides the tier. An explicit `--model` is kept on rerolls; only `complexity` is raised to `high`.

Legacy note: `gpt-image-2` was the kit's model through v0.8.x. A third-party guide reports it as deprecated on 2026-11-10 with API shutdown on 2027-02-10; confirm on OpenAI's deprecations page. The kit no longer sends it by default.

## Request fields

- `quality`: `auto`, `low`, `medium`, `high` (kit default), `xhigh`, `max`. `auto` is omitted from the payload. OpenAI's reference has listed `xhigh`/`max` as limited to some model versions; the kit passes the value through and surfaces any 400 body.
- `complexity`: `low`, `medium`, `high`, or unset (omitted, model default). Rerolls send `high`.
- Text-to-image calls go to `/v1/images/generations` (JSON). Calls with style refs go to `/v1/images/edits` (multipart, one `image[]` part per ref, 1-16 refs, optional `mask`).
- Responses are base64 (`{"data": [{"b64_json": "..."}]}`); `response_format` is not sent.

## Sizes

Both edges must be multiples of 16, the long edge at most 3840, and the aspect ratio between 1:3 and 3:1 (`validate_size`). The kit renders at the nearest valid native size and resizes to the delivered size with Pillow Lanczos.

| Ratio | Native render | Delivered |
|---|---|---|
| 4:5 (default) | 1088x1360 | 1080x1350 |
| 1:1 | 1088x1088 | 1080x1080 |
| 9:16 | 1152x2048 | 1080x1920 |
| 16:9 | 2048x1152 | 1920x1080 |

Without Pillow the native file is kept and `output-log.json` records `none:pillow_unavailable` for the resize. `gpt_image_2.py --final-size` refuses a target whose ratio differs from the native size unless `--allow-distort` is passed.

## Prompting for text-heavy slides

`compose_prompt` adds a `# Legibility rules` block to every slide prompt. Keep the same rules when writing prompts by hand:

- Keep all text inside a centered safe area with at least 6% margin on every edge. On 4:5, also keep it inside the central 3:4 area (the profile-grid crop).
- One text block per slide, never over busy parts of the image.
- Minimum text height about 6% of image height on the hook slide and 3.5% elsewhere.
- Render the slide text verbatim, no extra words or headings. Text QA compares every word.
- Rerolls append a `# Fix (previous render failed text QA)` block listing missing or extra words and the scores to raise.

## Quality / cost

Estimates per image from `PRICING_HINTS` (as of 2026-12-07; check OpenAI's pricing page):

| Quality | Per image |
|---|---|
| `low` | $0.01-0.03 |
| `medium` | $0.04-0.08 |
| `high` | $0.15-0.30 |
| `xhigh` | $0.25-0.50 |
| `max` | $0.35-0.80 |

High-quality renders can take 60-180 seconds. The client uses a 300s timeout.

## Auth

Set `OPENAI_API_KEY`. The key travels only in the `Authorization` header of an in-process HTTPS request, never in a subprocess argv. Do not commit keys; `.gitignore` covers `.env` and `*.key`.

## SSL on macOS Python.framework

Python from python.org on macOS can fail TLS with `CERTIFICATE_VERIFY_FAILED`. The client retries once with certifi's CA bundle when certifi is installed (`requirements-dev.txt`). To fix it globally:

```bash
export SSL_CERT_FILE=$(python3 -c "import certifi; print(certifi.where())")
```

## Retry semantics

- Retries HTTP 429 and 500/502/503/504, plus connection errors, with delays `[2, 5, 15]` seconds.
- Never retries other 4xx; the HTTP error body is surfaced.
- Never retries a read timeout: the server may already have rendered (and billed) the image.

## Save-first principle

Generated PNGs are written to disk immediately after the API response. Never reference an ephemeral provider URL as the canonical artifact.
