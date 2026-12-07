#!/usr/bin/env python3
"""Generate a styled carousel: resolve style, compose prompts, render via
OpenAI GPT Image (gpt-image-2.6-flare by default), then text-QA each slide.

Spend is opt-in: without --live, `api`/`auto` runs are dry-runs (prompts and
logs only) and `codex-native` writes a handoff manifest. With --live the run
prints a pre-flight estimate, refuses when the plan exceeds --max-images, and
asks for confirmation (non-TTY runs need --yes).

Output: PNGs + prompts.json + output-log.json (+ qa-results.json when QA ran)
in the output dir.
"""

import argparse
import datetime as dt
import glob
import json
import os
import re
import shutil
import sys
import time
from typing import List, NamedTuple, Optional

# Make the repo root importable so we can use lib/.
KIT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, KIT_DIR)

# Sibling modules live alongside this script (skills/styled-carousel/scripts/).
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from lib.brands_root import resolve_brands_root as _resolve_brands_root_global  # noqa: E402
from lib.design_md_parser import parse  # noqa: E402
from lib.style_resolver import resolve_with_artifact  # noqa: E402
from lib.voice_lint import lint_text  # noqa: E402
from lib.format_lint import lint_script_structure  # noqa: E402
from lib.visual_director import (  # noqa: E402
    CHARACTER_DRIVEN_TREATMENTS,
    DEFAULT_TEXT_MODEL,
    SceneDirection,
    direct_scenes,
    scene_direction_from_markdown,
    scene_direction_matches,
    scene_direction_to_markdown,
)
import gpt_image_2  # noqa: E402  # type: ignore[reportMissingImports]
import openai_images  # noqa: E402  # type: ignore[reportMissingImports]
import qa_slides  # noqa: E402  # type: ignore[reportMissingImports]
import script_parser  # noqa: E402  # type: ignore[reportMissingImports]
from openai_images import (  # noqa: E402  # type: ignore[reportMissingImports]
    COMPLEXITY_CHOICES,
    DEFAULT_QUALITY,
    DEFAULT_RATIO,
    DEFAULT_TIER,
    MODEL_TIERS,
    PRICING_AS_OF,
    QUALITY_CHOICES,
    RATIO_SIZES,
)


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Render a carousel script in a style. Dry-run unless --live.")
    p.add_argument("--brand", required=True)
    p.add_argument("--style", default=None,
                   help="Style name. Falls back to brand default_style, then 'social_native'.")
    p.add_argument("--script", required=True, help="Path to script markdown")
    p.add_argument("--output", default=None, help="Output directory")
    p.add_argument("--sizes", default=None,
                   help="Comma-separated ratios (4:5, 9:16, 1:1, 16:9), delivered sizes "
                        "(1080x1350) or native WxH in multiples of 16. Default: style "
                        "aspect_ratio, else 4:5.")
    p.add_argument("--provider", default="auto",
                   choices=["auto", "api", "codex-native"],
                   help="Image provider. auto uses codex-native inside Codex Desktop, api elsewhere.")
    spend = p.add_mutually_exclusive_group()
    spend.add_argument("--dry-run", action="store_true",
                       help="Write prompts and logs only (the default unless --live).")
    spend.add_argument("--live", action="store_true",
                       help="Call the OpenAI API (spends). Requires OPENAI_API_KEY.")
    spend.add_argument("--confirm-spend", action="store_true",
                       help="Deprecated alias for --live.")
    p.add_argument("--yes", action="store_true",
                   help="Skip the y/N spend confirmation (required for non-TTY --live runs).")
    p.add_argument("--tier", choices=sorted(MODEL_TIERS), default=DEFAULT_TIER,
                   help=f"standard={MODEL_TIERS['standard']} (default), "
                        f"premium={MODEL_TIERS['premium']}")
    p.add_argument("--model", default=None, help="Explicit image model id; overrides --tier")
    p.add_argument("--quality", choices=QUALITY_CHOICES, default=DEFAULT_QUALITY)
    p.add_argument("--complexity", choices=COMPLEXITY_CHOICES, default=None,
                   help="Omitted by default (model default: high).")
    p.add_argument("--max-images", type=int, default=None,
                   help="Hard cap on image API calls, rerolls included. "
                        "Default: slides x sizes (so rerolls need a higher cap).")
    p.add_argument("--qa", dest="qa", action="store_true", default=None,
                   help="Run text-render QA (default on with --live).")
    p.add_argument("--no-qa", dest="qa", action="store_false",
                   help="Skip text-render QA.")
    p.add_argument("--max-rerolls", type=int, default=1,
                   help="Max rerolls per failing image (default 1; bounded by --max-images).")
    p.add_argument("--qa-model", default=qa_slides.DEFAULT_QA_MODEL)
    p.add_argument("--qa-detail", choices=qa_slides.DETAIL_CHOICES, default=qa_slides.DEFAULT_DETAIL)
    p.add_argument("--director-model", default=DEFAULT_TEXT_MODEL,
                   help="Text model for the lazy scene director (character-driven styles).")
    p.add_argument("--brands-root", default=None,
                   help="Override brands_root (default: $SLIDESHOW_BRANDS_ROOT, global config, ./brands)")
    p.add_argument("--no-lint", action="store_true",
                   help="Skip the pre-render voice lint (logged as lint_skipped in output-log.json).")
    p.add_argument("--no-format-check", action="store_true",
                   help="Skip the format-aware structure lint.")
    p.add_argument("--no-visual-director", action="store_true",
                   help="Skip the visual-director LLM call; use generic per-slide framing.")
    args = p.parse_args(argv)
    if args.confirm_spend:
        print("[WARN] --confirm-spend is deprecated; use --live", file=sys.stderr)
        args.live = True
    if args.max_images is not None and args.max_images < 1:
        p.error("--max-images must be >= 1")
    if args.max_rerolls < 0:
        p.error("--max-rerolls must be >= 0")
    return args


def resolve_brands_root(override: Optional[str] = None) -> str:
    if override:
        return override
    return _resolve_brands_root_global()


def resolve_active_style(brand_dir: str, style_arg: Optional[str] = None) -> str:
    """Resolve the active style name. Order: --style flag, config default, social_native."""
    if style_arg:
        return style_arg
    config_path = os.path.join(brand_dir, "config.json")
    if os.path.isfile(config_path):
        with open(config_path) as f:
            cfg = json.load(f)
        if cfg.get("default_style"):
            return cfg["default_style"]
    return "social_native"


# ---------------------------------------------------------------------------
# Sizes
# ---------------------------------------------------------------------------

NATIVE_REQUESTS_FILE = "native-generation-requests.json"
_DELIVERED_TO_RATIO = {delivered: ratio for ratio, (_n, delivered) in RATIO_SIZES.items()}
_NATIVE_TO_RATIO = {native: ratio for ratio, (native, _d) in RATIO_SIZES.items()}


class SizeSpec(NamedTuple):
    native: str      # sent to the API
    delivered: str   # written to disk / used in filenames
    ratio: str       # e.g. "4:5", or "WxH" for custom sizes


def size_spec(value: str) -> SizeSpec:
    """Map a ratio, a known delivered size, or a native WxH to a SizeSpec.

    Raises ValueError for anything the 2.6 models cannot render.
    """
    v = value.strip().lower()
    if v in RATIO_SIZES:
        native, delivered = RATIO_SIZES[v]
        return SizeSpec(native, delivered, v)
    if v in _DELIVERED_TO_RATIO:
        ratio = _DELIVERED_TO_RATIO[v]
        return SizeSpec(RATIO_SIZES[ratio][0], v, ratio)
    if v in _NATIVE_TO_RATIO:
        ratio = _NATIVE_TO_RATIO[v]
        return SizeSpec(v, RATIO_SIZES[ratio][1], ratio)
    openai_images.validate_size(v)
    return SizeSpec(v, v, v)


def resolve_sizes(sizes_arg: Optional[str], tokens: dict) -> List[SizeSpec]:
    """Resolve renderer sizes from CLI, then style output_size / aspect_ratio,
    then the 4:5 default. Raises ValueError on an invalid size."""
    if sizes_arg:
        specs = [size_spec(s) for s in sizes_arg.split(",") if s.strip()]
        if specs:
            return specs

    output_size = tokens.get("output_size")
    if isinstance(output_size, str) and output_size.strip():
        return [size_spec(output_size)]

    aspect_ratio = tokens.get("aspect_ratio")
    if isinstance(aspect_ratio, str) and aspect_ratio.strip():
        ratio = aspect_ratio.strip()
        if ratio in RATIO_SIZES:
            return [size_spec(ratio)]
        print(f"[WARN] unsupported aspect_ratio {ratio!r}; using {DEFAULT_RATIO}", file=sys.stderr)

    return [size_spec(DEFAULT_RATIO)]


# ---------------------------------------------------------------------------
# Provider
# ---------------------------------------------------------------------------


def is_codex_desktop_env(env: Optional[dict] = None) -> bool:
    """Return True when running inside the Codex desktop app shell."""
    values = env if env is not None else os.environ
    originator = values.get("CODEX_INTERNAL_ORIGINATOR_OVERRIDE", "")
    return (
        originator == "Codex Desktop"
        and bool(values.get("CODEX_THREAD_ID"))
        and values.get("CODEX_SHELL") == "1"
    )


def resolve_generation_provider(provider_arg: str, dry_run: bool, live: bool = False) -> str:
    """Resolve the image provider for this run: dry-run | codex-native | api.

    `api` is only returned with live=True; otherwise api/auto runs are dry-runs.
    """
    if dry_run:
        return "dry-run"
    if provider_arg == "codex-native":
        return "codex-native"
    if provider_arg == "auto" and is_codex_desktop_env():
        return "codex-native"
    return "api" if live else "dry-run"


# ---------------------------------------------------------------------------
# Style + prompt composition
# ---------------------------------------------------------------------------


def style_dir_for(brand_dir: str, style_name: str, kit_dir: str) -> str:
    """Return the style directory path. Brand-local first, then kit reference."""
    brand_local = os.path.join(brand_dir, "styles", style_name)
    if os.path.isdir(brand_local):
        return brand_local
    kit_ref = os.path.join(kit_dir, "references", "styles", style_name)
    if os.path.isdir(kit_ref):
        return kit_ref
    raise FileNotFoundError(
        f"style '{style_name}' not found in {brand_local} or {kit_ref}")


def load_refs(style_dir: str, cap: int = 5) -> list:
    """Return up to `cap` ref image paths, sorted alphabetically."""
    refs_dir = os.path.join(style_dir, "refs")
    if not os.path.isdir(refs_dir):
        print(f"[WARN] {refs_dir} missing; generating without visual refs", file=sys.stderr)
        return []
    paths = sorted(glob.glob(os.path.join(refs_dir, "*.png"))
                   + glob.glob(os.path.join(refs_dir, "*.jpg"))
                   + glob.glob(os.path.join(refs_dir, "*.jpeg")))
    if len(paths) > cap:
        print(f"[INFO] {len(paths)} refs found; truncating to first {cap}", file=sys.stderr)
        paths = paths[:cap]
    return paths


_META_HEADINGS = [
    "When to swap to a different style",
    "When to swap",
    "Style swap guidance",
]


def strip_meta_sections(style_body: str) -> str:
    """Remove meta-guidance sections (e.g. '## When to swap') from a style body.

    A section starts at a heading whose title (case-insensitive) matches one
    of _META_HEADINGS, and ends at the next '## ' heading or end of file.
    """
    lines = style_body.splitlines(keepends=True)
    out: list = []
    i = 0
    while i < len(lines):
        line = lines[i]
        match = re.match(r"^##\s+(.+?)\s*$", line)
        if match and match.group(1).lower() in {h.lower() for h in _META_HEADINGS}:
            i += 1
            while i < len(lines) and not lines[i].startswith("## "):
                i += 1
            continue
        out.append(line)
        i += 1
    return "".join(out)


def serialize_tokens(tokens: dict) -> str:
    """Render the token dict as a constraint list for the prompt."""
    lines = []

    def walk(prefix: str, node) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                walk(f"{prefix}.{k}" if prefix else k, v)
        else:
            lines.append(f"{prefix}: {node}")

    walk("", tokens)
    return "\n".join(lines)


DEFAULT_SUBJECT = "the same person shown in the reference images"
CHARACTER_TRAITS_CAP = 300

# Framing templates keyed on the style's image_treatment token.
# When a style's image_treatment matches a key here, that framing replaces the
# default. Unknown/missing image_treatment falls back to DEFAULT_FRAMING_KEY.
FRAMING_TEMPLATES = {
    "screenshot_native": (
        "This slide is a typography-driven social carousel slide. Render the slide "
        "text below verbatim as the foreground typography of the composition. Do NOT "
        "illustrate or visualize the words: do NOT add icons, charts, grids, mockups, "
        "or imagery referenced in the text. The text IS the design."
    ),
    "iphone_candid": (
        "Candid iPhone-style photograph of {subject}. "
        "Same person, same hair, same wardrobe across the entire carousel.{traits}\n\n"
        "Scene: {visual}\n\n"
        "Render this exact text as clean typography integrated into the photograph. "
        "Place it where the negative space allows (top, bottom, or beside the "
        "figure). White or near-white sans-serif (system-ui, Inter, SF Pro). "
        "Do not paraphrase, abbreviate, or summarize the text. Render every word.\n\n"
        "Text:\n"
        "\"{caption_text}\"\n\n"
        "{ratio_line}"
    ),
}

DEFAULT_FRAMING_KEY = "screenshot_native"


def _markdown_section_bullets(md: str, heading: str) -> List[tuple]:
    """Return (key, value) pairs from `- Key: value` bullets under `# heading`."""
    out: List[tuple] = []
    in_section = False
    for line in md.splitlines():
        if line.startswith("# "):
            in_section = line[2:].strip().lower() == heading.lower()
            continue
        if in_section:
            m = re.match(r"^\s*-\s*([^:]+):\s*(.+?)\s*$", line)
            if m:
                out.append((m.group(1).strip(), m.group(2).strip()))
    return out


def character_framing(character_md: Optional[str]) -> tuple:
    """(subject, traits) for iphone_candid prompts from characters/character-default.md.

    Uses `# Identity` (Label) and `# Locked physical traits`. Falls back to a
    neutral subject and no traits.
    """
    if not character_md:
        return DEFAULT_SUBJECT, ""
    identity = dict(_markdown_section_bullets(character_md, "Identity"))
    label = identity.get("Label") or identity.get("label")
    subject = DEFAULT_SUBJECT + (f" ({label})" if label else "")
    traits = _markdown_section_bullets(character_md, "Locked physical traits")
    traits_text = "; ".join(f"{k}: {v}" for k, v in traits)
    if len(traits_text) > CHARACTER_TRAITS_CAP:
        traits_text = traits_text[:CHARACTER_TRAITS_CAP].rsplit(";", 1)[0]
    return subject, traits_text


def _ratio_line(ratio: Optional[str]) -> str:
    ratio = ratio or DEFAULT_RATIO
    try:
        if ":" in ratio:
            w, h = (float(x) for x in ratio.split(":"))
        else:
            w, h = (float(x) for x in ratio.lower().split("x"))
    except ValueError:
        return f"{ratio} aspect ratio."
    orientation = "Vertical" if w < h else ("Horizontal" if w > h else "Square")
    return f"{orientation} {ratio} aspect ratio."


def _resolve_framing(tokens: dict, caption_text: str,
                     visual: Optional[str] = None,
                     ratio: Optional[str] = None,
                     subject: Optional[str] = None,
                     traits: str = "") -> str:
    """Return the framing paragraph for this style's image_treatment.

    Templates may contain `{caption_text}`, `{visual}`, `{subject}`, `{traits}`
    and `{ratio_line}` slots. We substitute via plain string .replace() (not
    .format()) because prompt punctuation may contain stray braces.
    """
    treatment = tokens.get("image_treatment")
    template = (
        FRAMING_TEMPLATES.get(treatment) if isinstance(treatment, str) else None
    )
    if template is None:
        template = FRAMING_TEMPLATES[DEFAULT_FRAMING_KEY]
    replacements = {
        "{subject}": subject or DEFAULT_SUBJECT,
        "{traits}": f" Locked traits: {traits}." if traits else "",
        "{ratio_line}": _ratio_line(ratio),
        "{visual}": visual or (
            "a candid moment that fits the slide's beat. Pose, expression, "
            "scene, and crop should vary from other slides in the carousel"
        ),
    }
    for slot, value in replacements.items():
        template = template.replace(slot, value)
    # caption last so slide text containing `{visual}` etc. is never expanded
    return template.replace("{caption_text}", caption_text)


def legibility_rules(role: str, ratio: Optional[str], thread_indicator: bool) -> str:
    hook = (role or "").upper() in ("HOOK", "COVER")
    lines = [
        "# Legibility rules",
        "- Keep ALL text inside a centered safe area with at least 6% margin on every edge.",
    ]
    if (ratio or DEFAULT_RATIO) == "4:5":
        lines.append("- Also keep all text inside the central 3:4 area (the profile-grid crop).")
    lines += [
        "- One text block per slide. Never place text over busy or detailed parts of the image.",
        f"- Minimum text height: about {'6%' if hook else '3.5%'} of the image height.",
    ]
    if thread_indicator:
        lines.append("- Render the slide text verbatim: no extra words or headings. A small "
                     "thread indicator (e.g. 2/7) is allowed; nothing else.")
    else:
        lines.append("- Render the slide text verbatim: no extra words, headings, captions or "
                     "page numbers.")
    return "\n".join(lines)


def _thread_indicator(tokens: dict) -> bool:
    chrome = tokens.get("ui_chrome")
    return bool(chrome.get("thread_indicator")) if isinstance(chrome, dict) else False


def compose_prompt(tokens: dict, style_body: str, role: str, body: str,
                   slide_idx: int, total_slides: int,
                   visual: Optional[str] = None,
                   ratio: Optional[str] = None,
                   subject: Optional[str] = None,
                   traits: str = "") -> str:
    treatment = tokens.get("image_treatment", "")
    if not isinstance(treatment, str):
        treatment = ""

    framing = _resolve_framing(tokens, body, visual, ratio=ratio, subject=subject, traits=traits)

    if treatment == "iphone_candid":
        # v0.7.5: slim prompt for character-driven slides. The framing template
        # already contains the visual + the exact caption + the no-paraphrase
        # directive. Token dump and DESIGN.md body are noise here.
        return "\n".join(["# Slide intent", framing])

    diet_body = strip_meta_sections(style_body)
    out = [
        "# Slide intent",
        f"slide {slide_idx + 1} of {total_slides}, role: {role}",
        "",
        framing,
        "",
        "slide text:",
        f'"{body}"',
        "",
        legibility_rules(role, ratio, _thread_indicator(tokens)),
        "",
        "# Tokens",
        serialize_tokens(tokens),
        "",
        "# Style intent",
        diet_body,
    ]
    return "\n".join(out)


def write_native_generation_requests(output_dir: str, requests: list) -> None:
    """Write Codex-native image generation handoff manifest."""
    path = os.path.join(output_dir, NATIVE_REQUESTS_FILE)
    manifest = {
        "_schema_version": 1,
        "provider": "codex-native",
        "status": "pending",
        "instructions": (
            "Codex Desktop should generate each request with native image generation "
            "and save the PNG exactly at output_path. Then run "
            "skills/styled-carousel/scripts/qa_slides.py --run <this dir> --live "
            "to text-check the slides."
        ),
        "requests": requests,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)


# ---------------------------------------------------------------------------
# Spend gate
# ---------------------------------------------------------------------------


def preflight_lines(*, slides: int, sizes: int, max_rerolls: int, max_images: int,
                    model: str, tier: str, quality: str, complexity: Optional[str],
                    qa: bool, qa_model: str) -> List[str]:
    planned = slides * sizes
    worst = planned * (1 + (max_rerolls if qa else 0))
    budget = max(0, max_images - planned) if qa else 0
    lo, hi = openai_images.estimate_cost(planned, quality)
    wlo, whi = openai_images.estimate_cost(min(worst, max_images), quality)
    lines = [
        f"[PREFLIGHT] model={model} (tier {tier}) quality={quality} "
        f"complexity={complexity or 'model default'}",
        f"[PREFLIGHT] planned images = {slides} slides x {sizes} size(s) = {planned}",
        f"[PREFLIGHT] worst case = {planned} x (1 + {max_rerolls if qa else 0} rerolls) = {worst}; "
        f"--max-images {max_images} -> reroll budget {budget}",
        f"[PREFLIGHT] approx image cost ${lo:.2f}-${hi:.2f} (up to ${wlo:.2f}-${whi:.2f} with rerolls); "
        f"estimate; token-priced, as of {PRICING_AS_OF}",
    ]
    if qa:
        lines.append(f"[PREFLIGHT] text QA: {qa_model}, one vision call per image (+1 per reroll)")
        if budget == 0 and max_rerolls > 0:
            lines.append("[PREFLIGHT] rerolls disabled by the --max-images cap; raise --max-images "
                         f"(e.g. {planned * (1 + max_rerolls)}) to allow them")
    return lines


def confirm_spend(yes: bool) -> bool:
    if yes:
        return True
    if not sys.stdin.isatty():
        print("[FAIL] non-interactive --live run requires --yes (refusing to spend)", file=sys.stderr)
        return False
    reply = input("Proceed with live generation? [y/N] ").strip().lower()
    return reply in ("y", "yes")


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def render_one(*, prompt: str, refs: list, spec: SizeSpec, output_path: str, dry_run: bool,
               model: Optional[str], tier: str, quality: str, complexity: Optional[str]) -> dict:
    """Render one image via the gpt_image_2 shim, then deliver at spec.delivered."""
    meta = gpt_image_2.generate(
        prompt=prompt,
        size=spec.native,
        output_path=output_path,
        api_key=os.environ.get("OPENAI_API_KEY"),
        dry_run=dry_run,
        reference_images=refs,
        model=model,
        tier=tier,
        quality=quality,
        complexity=complexity,
    )
    if not dry_run:
        if spec.native == spec.delivered:
            meta["postprocess"] = "none:native-size-match"
        else:
            meta["postprocess"] = openai_images.resize_to(output_path, spec.delivered)
    return meta


def _rejected_path(output_path: str, n: int) -> str:
    root, ext = os.path.splitext(output_path)
    return f"{root}.rejected-{n}{ext}"


def main(argv: Optional[List[str]] = None) -> int:
    started = time.monotonic()
    started_at = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    args = parse_args(argv)

    # Validate explicit sizes before anything else (and before any spend).
    if args.sizes:
        try:
            resolve_sizes(args.sizes, {})
        except ValueError as e:
            print(f"[FAIL] --sizes: {e}", file=sys.stderr)
            return 2

    brands_root = resolve_brands_root(args.brands_root)
    brand_dir = os.path.join(brands_root, args.brand)
    if not os.path.isdir(brand_dir):
        print(f"[FAIL] brand workspace not found: {brand_dir}", file=sys.stderr)
        return 1

    style_name = resolve_active_style(brand_dir, args.style)
    try:
        style_dir = style_dir_for(brand_dir, style_name, KIT_DIR)
    except FileNotFoundError as e:
        print(f"[FAIL] {e}", file=sys.stderr)
        return 1
    style_design = os.path.join(style_dir, "DESIGN.md")
    brand_design = os.path.join(brand_dir, "visual-system.md")

    if not os.path.isfile(style_design):
        print(f"[FAIL] style DESIGN.md missing: {style_design}", file=sys.stderr)
        return 1
    if not os.path.isfile(brand_design):
        print(f"[FAIL] brand visual-system.md missing: {brand_design}", file=sys.stderr)
        return 1

    style_body = parse(style_design).body

    # v0.6.1: pre-render voice lint runs first (before parse + format lint).
    lint_skipped = False
    if args.no_lint:
        lint_skipped = True
    else:
        brand_voice_path = os.path.join(brand_dir, "brand-voice.md")
        brand_voice_arg = brand_voice_path if os.path.exists(brand_voice_path) else None
        with open(args.script) as f:
            script_text = f.read()
        violations = lint_text(script_text, brand_voice_path=brand_voice_arg)
        if violations:
            for v in violations:
                print(f"{args.script}:{v.line}:{v.column} [{v.rule_id}] {v.message}",
                      file=sys.stderr)
            return 1

    # v0.7.0: format-aware parse + structure lint.
    format_check_skipped = False
    try:
        parsed = script_parser.parse_script(args.script)
    except ValueError as e:
        print(f"{args.script}: parse error: {e}", file=sys.stderr)
        return 1

    if args.no_format_check:
        format_check_skipped = True
    else:
        with open(args.script) as f:
            full_script_text = f.read()
        # Strip frontmatter for lint (same body the walker sees).
        body_for_lint = full_script_text
        if body_for_lint.startswith("---"):
            parts = body_for_lint.split("---", 2)
            if len(parts) >= 3:
                body_for_lint = parts[2]
        brand_voice_path = os.path.join(brand_dir, "brand-voice.md")
        bv_arg = brand_voice_path if os.path.exists(brand_voice_path) else None
        style_dir_for_lint = (
            os.path.join(brand_dir, "styles", style_name)
            if os.path.isdir(os.path.join(brand_dir, "styles", style_name))
            else None
        )
        format_violations = lint_script_structure(
            body_for_lint,
            parsed.format_name,
            parsed.close_action,
            brand_voice_path=bv_arg,
            style_dir=style_dir_for_lint,
        )
        if format_violations:
            for v in format_violations:
                print(f"{args.script}:{v.line}:{v.column} [{v.rule_id}] {v.message}",
                      file=sys.stderr)
            return 1

    sections = [(slide.slot_role, slide.body) for slide in parsed.slides]
    if not sections:
        print(f"[FAIL] no slide sections found in {args.script}", file=sys.stderr)
        return 1

    output_dir = args.output or os.path.join(
        brand_dir, "runs", dt.date.today().isoformat())
    os.makedirs(output_dir, exist_ok=True)

    tokens = resolve_with_artifact(brand_design, style_design, output_dir)
    try:
        specs = resolve_sizes(args.sizes, tokens)
    except ValueError as e:
        print(f"[FAIL] style size: {e}", file=sys.stderr)
        return 2
    generation_provider = resolve_generation_provider(args.provider, args.dry_run, args.live)
    if generation_provider == "dry-run" and not args.dry_run:
        print("[INFO] dry-run (pass --live to spend)", file=sys.stderr)
    refs = load_refs(style_dir)
    thread_indicator = _thread_indicator(tokens)
    try:
        qa_floors = qa_slides.load_floors(style_dir)
    except ValueError as e:
        print(f"[FAIL] {e}", file=sys.stderr)
        return 1

    image_model = openai_images.resolve_model(args.tier, args.model)
    planned = len(sections) * len(specs)
    max_images = args.max_images if args.max_images is not None else planned
    qa_enabled = generation_provider == "api" and args.qa is not False

    # v0.8.0: scene-direction.md cache + lazy direct_scenes fallback.
    image_treatment = tokens.get("image_treatment", "")
    is_character_driven = (
        isinstance(image_treatment, str)
        and image_treatment in CHARACTER_DRIVEN_TREATMENTS
    )
    scene_direction: Optional[SceneDirection] = None
    scene_direction_source = ""
    scene_md_path = os.path.join(output_dir, "scene-direction.md")
    roles = [role for role, _ in sections]

    # Path 1: a pre-existing scene-direction.md wins (typically from Stage 3),
    # unless it no longer lines up with the script.
    if os.path.isfile(scene_md_path):
        try:
            with open(scene_md_path, encoding="utf-8") as f:
                cached = scene_direction_from_markdown(f.read())
            if scene_direction_matches(cached, roles):
                scene_direction = cached
                scene_direction_source = cached.source
                print(f"[INFO] using pre-existing scene-direction.md (source: {scene_direction_source})",
                      file=sys.stderr)
            else:
                print(f"[WARN] scene-direction.md stale ({len(cached.slides)} briefs for "
                      f"{len(roles)} slides or roles differ); regenerating", file=sys.stderr)
        except Exception as e:
            print(f"[WARN] failed to parse scene-direction.md: {e}; will regenerate", file=sys.stderr)

    director_needed = (
        scene_direction is None
        and is_character_driven
        and not args.no_visual_director
        and args.live
    )
    if scene_direction is None and is_character_driven and not args.no_visual_director and not args.live:
        print("[INFO] visual director skipped (no --live); using generic per-slide framing",
              file=sys.stderr)

    # Spend gate: before the first paid call of any kind.
    if generation_provider == "api" or director_needed:
        if not os.environ.get("OPENAI_API_KEY"):
            print("[FAIL] OPENAI_API_KEY is required for --live (no calls made)", file=sys.stderr)
            return 1
        if generation_provider == "api":
            if planned > max_images:
                print(f"[FAIL] planned images {planned} exceed --max-images {max_images} "
                      f"(no calls made)", file=sys.stderr)
                return 1
            for line in preflight_lines(slides=len(sections), sizes=len(specs),
                                        max_rerolls=args.max_rerolls, max_images=max_images,
                                        model=image_model, tier=args.tier, quality=args.quality,
                                        complexity=args.complexity, qa=qa_enabled,
                                        qa_model=args.qa_model):
                print(line, file=sys.stderr)
        else:
            print(f"[PREFLIGHT] one scene-director call on {args.director_model}", file=sys.stderr)
        if not confirm_spend(args.yes):
            print("[INFO] cancelled; no calls made", file=sys.stderr)
            return 1

    # Path 2: lazy director (live only).
    character_path = os.path.join(brand_dir, "characters", "character-default.md")
    character_profile: Optional[str] = None
    if os.path.isfile(character_path):
        with open(character_path, encoding="utf-8") as f:
            character_profile = f.read()
    if director_needed:
        with open(brand_design, encoding="utf-8") as f:
            brand_design_text = f.read()
        try:
            scene_direction = direct_scenes(
                parsed_slides=[(s.slot_role, s.body, s.heading) for s in parsed.slides],
                brand_design=brand_design_text or "(no visual system)",
                character_profile=character_profile,
                api_key=os.environ.get("OPENAI_API_KEY", ""),
                model=args.director_model,
            )
            with open(scene_md_path, "w", encoding="utf-8") as f:
                f.write(scene_direction_to_markdown(scene_direction))
            scene_direction_source = scene_direction.source
            print(f"[INFO] generated scene-direction.md via lazy fallback "
                  f"({len(scene_direction.slides)} slides)", file=sys.stderr)
        except Exception as e:
            print(f"[WARN] direct_scenes failed ({e}); falling back to generic framing",
                  file=sys.stderr)

    visuals_by_idx: dict = {}
    if scene_direction is not None:
        visuals_by_idx = {i: brief.scene_brief for i, brief in enumerate(scene_direction.slides)}
    visual_director_used = bool(visuals_by_idx)
    subject, traits = character_framing(character_profile)

    prompts_log: dict = {}
    slide_results: list = []
    native_requests: list = []
    qa_images: list = []
    images_generated = 0
    reroll_budget = max(0, max_images - planned) if qa_enabled else 0

    try:
        for idx, (role, body) in enumerate(sections):
            visual = visuals_by_idx.get(idx)
            slide_prompts = {}
            for spec in specs:
                prompt = compose_prompt(
                    tokens, style_body, role, body, idx, len(sections),
                    visual=visual, ratio=spec.ratio, subject=subject, traits=traits,
                )
                slide_prompts[spec.ratio] = prompt
                output_path = os.path.join(
                    output_dir, f"{style_name}-slide-{idx + 1:02d}-{spec.delivered}.png")
                entry = {
                    "slide_idx": idx,
                    "slide_number": idx + 1,
                    "role": role,
                    "size": spec.delivered,
                    "native_size": spec.native,
                    "delivered_size": spec.delivered,
                    "ratio": spec.ratio,
                    "output_path": output_path,
                    "status": "pending",
                    "error": None,
                    "model": image_model,
                    "tier": args.tier,
                    "quality": args.quality,
                    "complexity": args.complexity,
                    "endpoint": None,
                    "duration_s": None,
                    "usage": None,
                    "postprocess": None,
                    "attempts": 0,
                }
                if generation_provider == "codex-native":
                    entry["status"] = "pending_codex_native"
                    entry["model"] = None
                    native_requests.append({
                        "slide_idx": idx,
                        "slide_number": idx + 1,
                        "role": role,
                        "size": spec.native,
                        "delivered_size": spec.delivered,
                        "output_path": output_path,
                        "prompt": prompt,
                        "text": body,
                        "reference_images": refs,
                    })
                    slide_results.append(entry)
                    continue

                dry = generation_provider == "dry-run"
                try:
                    meta = render_one(prompt=prompt, refs=refs, spec=spec, output_path=output_path,
                                      dry_run=dry, model=args.model, tier=args.tier,
                                      quality=args.quality, complexity=args.complexity)
                    entry["status"] = "dry_run" if dry else "ok"
                    entry["model"] = meta.get("model", image_model)
                    if not dry:
                        images_generated += 1
                        entry["attempts"] = 1
                        entry["endpoint"] = meta.get("endpoint_detail") or meta.get("endpoint")
                        entry["duration_s"] = meta.get("duration_s")
                        entry["usage"] = meta.get("usage")
                        entry["postprocess"] = meta.get("postprocess")
                    else:
                        entry["endpoint"] = "edits" if refs else "generations"
                        entry["prompt_path"] = meta.get("prompt_path")
                except SystemExit as e:
                    # gpt_image_2.generate() calls sys.exit(1) on unrecoverable
                    # failure. Capture and continue with the next image.
                    if not dry:
                        images_generated += 1
                        entry["attempts"] = 1
                    entry["status"] = "failed"
                    entry["error"] = f"image call failed (sys.exit {getattr(e, 'code', 1)})"
                    print(f"[WARN] slide {idx + 1} ({role}) {spec.delivered} failed; continuing",
                          file=sys.stderr)
                except Exception as e:
                    entry["status"] = "failed"
                    entry["error"] = f"{type(e).__name__}: {e}"
                    print(f"[WARN] slide {idx + 1} ({role}) raised {type(e).__name__}: {e}; continuing",
                          file=sys.stderr)
                slide_results.append(entry)

                # Text QA (+ rerolls) for this image.
                if qa_enabled and entry["status"] == "ok":
                    rejected: list = []
                    attempts = 1
                    while True:
                        try:
                            resp = qa_slides.call_vision(
                                output_path, api_key=os.environ.get("OPENAI_API_KEY", ""),
                                model=args.qa_model, detail=args.qa_detail,
                                ratio=spec.ratio, thread_indicator=thread_indicator)
                            verdict = qa_slides.evaluate(body, resp, floors=qa_floors,
                                                         allow_thread_indicator=thread_indicator)
                        except qa_slides.QAError as e:
                            verdict = {"verdict": "error", "reasons": [str(e)]}
                        if verdict["verdict"] != "fail" or attempts > args.max_rerolls or reroll_budget <= 0:
                            break
                        # Reroll: keep the failed render for review, escalate to premium.
                        rej = _rejected_path(output_path, attempts)
                        shutil.move(output_path, rej)
                        rejected.append(rej)
                        reroll_budget -= 1
                        images_generated += 1
                        attempts += 1
                        reroll_tier = args.tier if args.model else "premium"
                        print(f"[INFO] slide {idx + 1} {spec.delivered} failed QA "
                              f"({'; '.join(verdict['reasons'])}); reroll {attempts - 1} on "
                              f"{openai_images.resolve_model(reroll_tier, args.model)}", file=sys.stderr)
                        try:
                            meta = render_one(prompt=prompt + "\n" + qa_slides.fix_block(verdict), refs=refs,
                                              spec=spec, output_path=output_path, dry_run=False,
                                              model=args.model, tier=reroll_tier, quality=args.quality,
                                              complexity="high")
                        except SystemExit:
                            entry["status"] = "failed"
                            entry["error"] = "reroll image call failed"
                            verdict = {"verdict": "error", "reasons": ["reroll image call failed"]}
                            break
                        entry.update({
                            "model": meta.get("model"),
                            "tier": reroll_tier,
                            "complexity": "high",
                            "endpoint": meta.get("endpoint_detail") or meta.get("endpoint"),
                            "duration_s": meta.get("duration_s"),
                            "usage": meta.get("usage"),
                            "postprocess": meta.get("postprocess"),
                        })
                    entry["attempts"] = attempts
                    entry["qa_verdict"] = verdict["verdict"]
                    qa_images.append(qa_slides.image_record(
                        entry=entry, verdict=verdict, attempts=attempts,
                        qa_model=args.qa_model, rejected=rejected))
            prompts_log[f"slide-{idx + 1:02d}"] = {
                "role": role,
                "text": body,
                "prompt": next(iter(slide_prompts.values())),
                "prompts_by_ratio": slide_prompts if len(slide_prompts) > 1 else None,
                "refs": [os.path.basename(p) for p in refs],
            }
    finally:
        images_ok = sum(1 for r in slide_results if r["status"] == "ok")
        images_failed = sum(1 for r in slide_results if r["status"] == "failed")
        images_dry = sum(1 for r in slide_results if r["status"] == "dry_run")
        requested = sum(1 for r in slide_results if r["status"] == "pending_codex_native")
        by_slide: dict = {}
        for r in slide_results:
            by_slide.setdefault(r["slide_number"], []).append(r)
        qa_failed_keys = {(i["slide_number"], i["size"]) for i in qa_images if i["verdict"] != "pass"}
        slides_ok = sum(
            1 for rs in by_slide.values()
            if rs and all(r["status"] == "ok" and (r["slide_number"], r["size"]) not in qa_failed_keys
                          for r in rs)
        )
        slides_failed = sum(1 for rs in by_slide.values() if any(r["status"] == "failed" for r in rs))

        if qa_enabled:
            qa_doc = qa_slides.write_results(output_dir, qa_images, qa_model=args.qa_model, floors=qa_floors)
            qa_status = qa_doc["status"]
        else:
            qa_status = "skipped"

        if native_requests:
            write_native_generation_requests(output_dir, native_requests)

        with open(os.path.join(output_dir, "prompts.json"), "w") as f:
            json.dump(prompts_log, f, indent=2)

        with open(os.path.join(output_dir, "output-log.json"), "w") as f:
            json.dump({
                "brand": args.brand,
                "style": style_name,
                "model": image_model,
                "tier": args.tier,
                "quality": args.quality,
                "complexity": args.complexity,
                "slides": len(sections),
                "slide_count": len(sections),
                "sizes": [s.native for s in specs],
                "delivered_sizes": [s.delivered for s in specs],
                "ratios": [s.ratio for s in specs],
                "images_planned": planned,
                "images_ok": images_ok,
                "images_failed": images_failed,
                "images_dry_run": images_dry,
                "images_generated": images_generated,
                "max_images": max_images,
                "max_rerolls": args.max_rerolls,
                "slides_ok": slides_ok,
                "slides_completed": slides_ok,
                "slides_failed": slides_failed,
                "slides_requested": requested,
                "dry_run": generation_provider == "dry-run",
                "live": bool(args.live),
                "generation_provider": generation_provider,
                "native_generation_requests": (
                    NATIVE_REQUESTS_FILE if native_requests else None
                ),
                "qa_status": qa_status,
                "qa_model": args.qa_model if qa_enabled else None,
                "qa_floors": qa_floors,
                "thread_indicator": thread_indicator,
                "lint_skipped": lint_skipped,
                "format_name": parsed.format_name,
                "close_action": parsed.close_action,
                "format_check_skipped": format_check_skipped,
                "visual_director_used": visual_director_used,
                "director_model": args.director_model if director_needed else None,
                "scene_direction_source": scene_direction_source,
                "slide_results": slide_results,
                "started_at": started_at,
                "ended_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "duration_s": round(time.monotonic() - started, 2),
            }, f, indent=2)

    if images_failed:
        print(f"[PARTIAL] {images_ok} of {planned} image(s) rendered in {style_name} style; "
              f"{images_failed} failed (see output-log.json)", file=sys.stderr)
        return 1
    if native_requests:
        print(f"[HANDOFF] {len(native_requests)} Codex-native image request(s) written to "
              f"{os.path.join(output_dir, NATIVE_REQUESTS_FILE)}")
        return 0
    if generation_provider == "dry-run":
        print(f"[DRY-RUN] {images_dry} prompt(s) for {len(sections)} slide(s) x {len(specs)} size(s) "
              f"in {style_name} style; nothing was rendered")
        return 0
    if qa_status == "fail":
        bad = [i for i in qa_images if i["verdict"] != "pass"]
        print(f"[QA-FAIL] {len(bad)} of {len(qa_images)} image(s) still fail text QA after rerolls; "
              f"see qa-results.json", file=sys.stderr)
        return 1
    print(f"[PASS] {images_ok} image(s) ({len(sections)} slide(s) x {len(specs)} size(s)) in "
          f"{style_name} style; qa_status={qa_status}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
