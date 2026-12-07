#!/usr/bin/env python3
"""Backward-compatible wrapper around openai_images.

The module name is historical: it no longer defaults to `gpt-image-2`
(deprecated by OpenAI). Rendering goes to `gpt-image-2.6-flare` by default
(`--tier premium` for `gpt-image-2.6-sunburst`, `--model` for anything else).

`generate()` keeps its old contract: it writes the image(s) to disk, returns a
metadata dict, and calls sys.exit(1) on unrecoverable failure.
"""
import argparse
import json
import os
import sys
from typing import List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import openai_images  # noqa: E402  # type: ignore[reportMissingImports]
from openai_images import (  # noqa: E402,F401  # type: ignore[reportMissingImports]
    COMPLEXITY_CHOICES,
    DEFAULT_QUALITY,
    DEFAULT_TIER,
    MODEL_TIERS,
    QUALITY_CHOICES,
    ImageAPIError,
)

# Default model (standard tier). Kept as a module constant for old callers.
MODEL = MODEL_TIERS[DEFAULT_TIER]


def _prompt_path_for(output_path: str) -> str:
    root, _ext = os.path.splitext(output_path)
    return root + ".prompt.txt"


def _numbered_paths(output_path: str, count: int) -> List[str]:
    if count == 1:
        return [output_path]
    root, ext = os.path.splitext(output_path)
    return [f"{root}-{i}{ext}" for i in range(1, count + 1)]


def generate(
    prompt: str,
    size: str,
    output_path: str,
    api_key: Optional[str],
    dry_run: bool = False,
    retry_delays: Optional[List[int]] = None,
    quality: str = DEFAULT_QUALITY,
    reference_images: Optional[List[str]] = None,
    n: int = 1,
    mask: Optional[str] = None,
    model: Optional[str] = None,
    tier: str = DEFAULT_TIER,
    complexity: Optional[str] = None,
) -> dict:
    """Generate one or more images and write them to disk.

    With `reference_images` the edits endpoint is used (`mask` makes it a
    surgical inpaint of the first reference). When n>1, paths are derived
    from output_path by inserting -N before the extension.
    """
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    refs = list(reference_images) if reference_images else []
    resolved_model = openai_images.resolve_model(tier, model)

    if mask is not None and not refs:
        print("[FAIL] mask requires at least one reference image", file=sys.stderr)
        sys.exit(1)

    if dry_run:
        prompt_path = _prompt_path_for(output_path)
        with open(prompt_path, "w", encoding="utf-8") as f:
            f.write(f"size: {size}\nmodel: {resolved_model}\ntier: {tier}\nquality: {quality}\n")
            if complexity:
                f.write(f"complexity: {complexity}\n")
            f.write(f"n: {n}\n")
            if refs:
                f.write(f"reference_images: {refs}\n")
            if mask:
                f.write(f"mask: {mask}\n")
            f.write(f"\n{prompt}\n")
        return {
            "dry_run": True,
            "prompt_path": prompt_path,
            "model": resolved_model,
            "tier": tier,
            "quality": quality,
            "complexity": complexity,
            "size": size,
            "reference_images": refs,
            "mask": mask,
            "n": n,
        }

    if not api_key:
        print("[FAIL] OPENAI_API_KEY required when not in dry-run mode", file=sys.stderr)
        sys.exit(1)
    if n != 1 and not refs:
        print("[FAIL] /generations path requires n=1; pass reference_images for batch", file=sys.stderr)
        sys.exit(1)

    try:
        result = openai_images.generate_image(
            prompt=prompt,
            size=size,
            api_key=api_key,
            model=model,
            tier=tier,
            quality=quality,
            complexity=complexity,
            reference_images=refs,
            mask=mask,
            n=n,
            retry_delays=retry_delays,
        )
    except (ImageAPIError, ValueError, OSError) as e:
        print(f"[FAIL] {resolved_model}: {e}", file=sys.stderr)
        sys.exit(1)

    paths = _numbered_paths(output_path, n)
    for path, data in zip(paths, result["images"]):
        with open(path, "wb") as f:
            f.write(data)

    endpoint = "edits" if refs else "generations"
    meta = {
        "dry_run": False,
        "model": result["model"],
        "tier": tier,
        "quality": quality,
        "complexity": complexity,
        "size": size,
        "output_path": output_path if n == 1 else None,
        "output_paths": paths,
        "endpoint": endpoint,
        "endpoint_detail": result["endpoint"],
        "usage": result.get("usage"),
        "duration_s": result.get("duration_s"),
        "n": n,
    }
    if refs:
        meta.update({
            "reference_images": refs,
            "mask": mask,
            "mode": "surgical" if mask else "composition",
        })
    return meta


def main():
    ap = argparse.ArgumentParser(description="Generate one image via OpenAI GPT Image (gpt-image-2.6-flare by default).")
    ap.add_argument("--prompt", required=True)
    ap.add_argument("--size", required=True, help="Native provider size, e.g. 1088x1360 (multiples of 16)")
    ap.add_argument("--output", required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--tier", choices=sorted(MODEL_TIERS), default=DEFAULT_TIER,
                    help=f"standard={MODEL_TIERS['standard']} (default), premium={MODEL_TIERS['premium']}")
    ap.add_argument("--model", default=None, help="Explicit image model id; overrides --tier")
    ap.add_argument("--quality", choices=QUALITY_CHOICES, default=DEFAULT_QUALITY)
    ap.add_argument("--complexity", choices=COMPLEXITY_CHOICES, default=None,
                    help="Model complexity hint (omitted by default: model default is high)")
    ap.add_argument(
        "--reference-image",
        action="append",
        default=[],
        help="Path to a reference image. Repeat for multiple (max 16). The first ref is the base "
             "image for surgical edits; additional refs are treated as design ingredients.",
    )
    ap.add_argument(
        "--mask",
        default=None,
        help="Path to a mask image (PNG with alpha). Transparent pixels mark the region to "
             "redraw. Requires at least one --reference-image.",
    )
    ap.add_argument(
        "--final-size",
        default=None,
        help="Optional delivery dimensions as WxH (e.g. 1080x1350). After generation the "
             "output is Lanczos-resized to these exact dimensions. The ratio must match "
             "--size (e.g. 1088x1360 -> 1080x1350); a mismatch is refused unless "
             "--allow-distort is passed. No crop, no content edit.",
    )
    ap.add_argument("--allow-distort", action="store_true",
                    help="Allow --final-size with a different aspect ratio (stretches the image).")
    args = ap.parse_args()

    if args.final_size:
        try:
            delta = openai_images.ratio_mismatch(args.size, args.final_size)
        except ValueError as e:
            print(f"[FAIL] {e}", file=sys.stderr)
            sys.exit(2)
        if delta > 0.005 and not args.allow_distort:
            print(
                f"[FAIL] --final-size {args.final_size} has a different aspect ratio than "
                f"--size {args.size}; resizing would distort. Pass --allow-distort to force.",
                file=sys.stderr,
            )
            sys.exit(2)

    result = generate(
        prompt=args.prompt,
        size=args.size,
        output_path=args.output,
        api_key=os.environ.get("OPENAI_API_KEY"),
        dry_run=args.dry_run,
        quality=args.quality,
        reference_images=args.reference_image,
        mask=args.mask,
        model=args.model,
        tier=args.tier,
        complexity=args.complexity,
    )

    if args.final_size and not args.dry_run:
        try:
            from PIL import Image  # only needed for --final-size
        except ImportError:
            print("[FAIL] --final-size requires Pillow (pip install Pillow)", file=sys.stderr)
            sys.exit(1)
        tw, th = openai_images.parse_size(args.final_size)
        for p in result.get("output_paths") or []:
            with Image.open(p) as img:
                out = img.convert("RGB").resize((tw, th), Image.LANCZOS)
            out.save(p, "PNG", optimize=True)
        result["final_size"] = args.final_size
        result["resize_aspect_delta"] = round(openai_images.ratio_mismatch(args.size, args.final_size), 4)

    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
