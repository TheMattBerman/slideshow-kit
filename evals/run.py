#!/usr/bin/env python3
"""Slideshow Kit smoke-eval harness.

Exercises the daily-loop pipeline end-to-end against fixtures with no API
calls and no writes outside evals/output/. Pass criteria: every stage emits
a "pass" status; exit 0.

Stages:
    1. load_brand_dna                          : read fixture brand DNA + config
    2. filter_trends                           : apply perspective filter to fixture trends
    3. apply_voice_lens                        : text-only voice transform per trend
    4. build_styled_script[screenshot_native]  : script dict for a typography style
    5. build_styled_script[iphone_candid]      : script dict for a character-driven style
    6. publish_dry_run                         : emit post-NN.json payloads (no postiz call)
    7. render_dry_run                          : generate_styled_carousel.main() in dry-run
    8. qa_mock                                 : qa_slides verdicts on fixture model responses
    9. log_run                                 : write summary.json under evals/output/

summary.json carries no timestamps when EVAL_DETERMINISTIC=1 (the default).
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import sys


KIT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
FIXTURES = os.path.join(KIT_DIR, "evals", "fixtures")
OUTPUT = os.path.join(KIT_DIR, "evals", "output")


def log(stage: str, status: str, detail: str = "") -> None:
    print(f"[eval] {stage}: {status} {detail}".rstrip())


def parse_frontmatter_and_body(path: str) -> tuple[dict, str]:
    text = open(path).read()
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.DOTALL)
    if not m:
        return {}, text
    fm: dict = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, _, v = line.partition(":")
            fm[k.strip()] = v.strip()
    return fm, m.group(2)


def parse_perspective_pillars(body: str) -> list[str]:
    out = []
    in_section = False
    for line in body.splitlines():
        if line.strip().startswith("# Pillars"):
            in_section = True
            continue
        if in_section and line.startswith("# "):
            break
        if in_section and line.strip().startswith("- "):
            out.append(line.strip()[2:].strip())
    return out


def parse_voice_principles(body: str) -> list[str]:
    out = []
    in_section = False
    for line in body.splitlines():
        if line.strip().startswith("# Voice Principles"):
            in_section = True
            continue
        if in_section and line.startswith("# "):
            break
        if in_section and line.strip().startswith("- "):
            out.append(line.strip()[2:].strip())
    return out


def parse_visual_palette(body: str) -> dict:
    out = {}
    in_section = False
    for line in body.splitlines():
        if line.strip().startswith("# Palette"):
            in_section = True
            continue
        if in_section and line.startswith("# "):
            break
        if in_section and line.strip().startswith("- "):
            entry = line.strip()[2:]
            if ":" in entry:
                k, _, v = entry.partition(":")
                out[k.strip()] = v.strip()
    return out


def stage_load_brand_dna() -> dict:
    voice_fm, voice_body = parse_frontmatter_and_body(
        os.path.join(FIXTURES, "brand-voice-fixture.md"))
    persp_fm, persp_body = parse_frontmatter_and_body(
        os.path.join(FIXTURES, "brand-perspective-fixture.md"))
    visual_fm, visual_body = parse_frontmatter_and_body(
        os.path.join(FIXTURES, "visual-system-fixture.md"))
    with open(os.path.join(FIXTURES, "brand-config-fixture.json")) as f:
        config = json.load(f)
    return {
        "voice": {"frontmatter": voice_fm, "principles": parse_voice_principles(voice_body), "body": voice_body},
        "perspective": {"frontmatter": persp_fm, "pillars": parse_perspective_pillars(persp_body), "body": persp_body},
        "visual": {"frontmatter": visual_fm, "palette": parse_visual_palette(visual_body), "body": visual_body},
        "config": config,
    }


def stage_filter_trends(brand: dict) -> list[dict]:
    with open(os.path.join(FIXTURES, "trends-sample.json")) as f:
        trends_doc = json.load(f)
    pillars_lower = [p.lower() for p in brand["perspective"]["pillars"]]
    selected = []
    for t in trends_doc["trends"]:
        text = (t["title"] + " " + t["summary"]).lower()
        if any(any(word in text for word in p.split() if len(word) > 3) for p in pillars_lower):
            selected.append(t)
    if not selected:
        selected = trends_doc["trends"][:1]
    return selected[: brand["config"]["posts_per_day"] * 3]  # over-select for test richness


def stage_apply_voice_lens(brand: dict, trends: list[dict]) -> list[dict]:
    out = []
    for t in trends:
        out.append({
            "trend_id": t["id"],
            "hook_options": [
                f"i used to think {t['title'].lower()} was hype.",
                f"→ {t['title'].lower()}.",
            ],
            "outcome": f"now {t['summary'].split('.')[0].lower()}.",
            "voice_principles_applied": brand["voice"]["principles"][:2],
        })
    return out


DETERMINISTIC = os.environ.get("EVAL_DETERMINISTIC", "1") != "0"
STAGE_TYPE_SCRIPT = "build_styled_script[screenshot_native]"
STAGE_CANDID_SCRIPT = "build_styled_script[iphone_candid]"


def stage_build_type_script(brand: dict, lensed: list[dict]) -> list[dict]:
    out = []
    palette = brand["visual"]["palette"]
    for entry in lensed:
        out.append({
            "format": "branded",
            "style": "screenshot_native",
            "trend_id": entry["trend_id"],
            "slides": [
                {"role": "HOOK", "text": entry["hook_options"][1]},
                {"role": "REVEAL", "text": entry["outcome"]},
                {"role": "SETUP", "text": "here's the actual playbook:"},
                {"role": "EXAMPLES", "text": "1. ...\n2. ...\n3. ..."},
                {"role": "OUTCOME", "text": entry["outcome"]},
                {"role": "CTA", "text": "save."},
            ],
            "palette": palette,
            "sizes": ["1080x1350", "1080x1080"],
        })
    return out


def stage_build_candid_script(brand: dict, lensed: list[dict]) -> list[dict]:
    brand_slug = brand["config"]["brand"]
    out = []
    for entry in lensed:
        out.append({
            "format": "social-native",
            "style": "iphone_candid",
            "brand": brand_slug,
            "trend_id": entry["trend_id"],
            "character_lock": "30s solo operator at desk, daylight, tired-but-grinning",
            "slides": [
                {"role": "candid-1", "text": entry["hook_options"][0]},
                {"role": "candid-2", "text": "(same person, new frame)"},
                {"role": "candid-3", "text": entry["outcome"]},
            ],
            "sizes": ["1080x1080", "1080x1920"],
        })
    return out


def stage_publish_dry_run(brand: dict, branded: list[dict], native: list[dict], out_dir: str) -> dict:
    posts_dir = os.path.join(out_dir, "posts")
    os.makedirs(posts_dir, exist_ok=True)
    integration_ids = brand["config"]["postiz"]["integration_ids"]
    style_name = "eval_fixture_style"
    n = 0
    for script in branded + native:
        n += 1
        post = {
            "caption": script["slides"][0]["text"] + "\n\n" + script["slides"][-1]["text"],
            "images": [
                f"{style_name}-slide-{i + 1:02d}-1080x1350.png"
                for i in range(len(script["slides"]))
            ],
            "platforms": ["linkedin", "instagram"]
                if script["format"] == "branded"
                else ["instagram", "threads"],
            "target_integrations": integration_ids,
            "scheduled_for": "2026-05-06T15:00:00Z",
            "style": style_name,
        }
        with open(os.path.join(posts_dir, f"post-{n:02d}.json"), "w") as f:
            json.dump(post, f, indent=2)
    # Simulate postiz dry-run response
    with open(os.path.join(FIXTURES, "postiz-response-fixture.json")) as f:
        sample_resp = json.load(f)
    return {
        "posts_emitted": n,
        "mode": "dry-run",
        "style": style_name,
        "sample_response": sample_resp,
    }


def _seed_brand(root: str) -> str:
    """Copy the fixture DNA into evals/output/brands/<slug> (never ./brands)."""
    brand_dir = os.path.join(root, "evalbrand")
    os.makedirs(brand_dir, exist_ok=True)
    for src, dst in [("brand-voice-fixture.md", "brand-voice.md"),
                     ("brand-perspective-fixture.md", "brand-perspective.md"),
                     ("visual-system-fixture.md", "visual-system.md")]:
        shutil.copy(os.path.join(FIXTURES, src), os.path.join(brand_dir, dst))
    return brand_dir


def stage_render_dry_run(out_dir: str) -> dict:
    """Run the real renderer in dry-run against the shipped example script."""
    scripts_dir = os.path.join(KIT_DIR, "skills", "styled-carousel", "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import contextlib
    import io
    import generate_styled_carousel as gsc  # type: ignore[import-not-found]

    brands = os.path.join(out_dir, "brands")
    _seed_brand(brands)
    render_dir = os.path.join(out_dir, "render")
    err = io.StringIO()
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
        rc = gsc.main([
            "--brand", "evalbrand",
            "--script", os.path.join(KIT_DIR, "examples", "test-script.md"),
            "--output", render_dir,
            "--brands-root", brands,
            "--dry-run",
        ])
    if rc != 0:
        raise RuntimeError(f"render_dry_run exit {rc}: {err.getvalue()[-500:]}")
    with open(os.path.join(render_dir, "output-log.json")) as f:
        log = json.load(f)
    checks = {
        "model": log.get("model") == "gpt-image-2.6-flare",
        "native_4x5": log.get("sizes") == ["1088x1360"],
        "status_dry_run": all(r["status"] == "dry_run" for r in log["slide_results"]),
    }
    if not all(checks.values()):
        raise RuntimeError(f"render_dry_run checks failed: {checks}")
    return {"images_planned": log["images_planned"], "sizes": log["sizes"], "model": log["model"]}


def stage_qa_mock() -> dict:
    """qa_slides.evaluate() against recorded model responses (no network)."""
    scripts_dir = os.path.join(KIT_DIR, "skills", "styled-carousel", "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import qa_slides  # type: ignore[import-not-found]

    expected = "I wake up with an edge, and you can too."
    outcomes = {}
    for name, want in [("qa-response-pass.json", "pass"),
                       ("qa-response-missing-word.json", "fail"),
                       ("qa-response-low-contrast.json", "fail")]:
        with open(os.path.join(FIXTURES, name)) as f:
            resp = json.load(f)
        got = qa_slides.evaluate(expected, resp)["verdict"]
        if got != want:
            raise RuntimeError(f"qa_mock: {name} -> {got}, expected {want}")
        outcomes[name] = got
    return {"cases": outcomes}


def stage_log_run(out_dir: str, payload: dict) -> str:
    summary_path = os.path.join(out_dir, "summary.json")
    with open(summary_path, "w") as f:
        json.dump(payload, f, indent=2)
    return summary_path


def main() -> int:
    print("[eval] no-network mode: fixtures only, no external calls")
    if os.path.isdir(OUTPUT):
        shutil.rmtree(OUTPUT)
    os.makedirs(OUTPUT, exist_ok=True)

    started = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    stages: dict = {}

    try:
        brand = stage_load_brand_dna()
        stages["load_brand_dna"] = {"status": "pass", "pillars": len(brand["perspective"]["pillars"])}
        log("load_brand_dna", "PASS", f"({len(brand['perspective']['pillars'])} pillars)")

        trends = stage_filter_trends(brand)
        stages["filter_trends"] = {"status": "pass", "count": len(trends)}
        log("filter_trends", "PASS", f"({len(trends)} trends after filter)")

        lensed = stage_apply_voice_lens(brand, trends)
        stages["apply_voice_lens"] = {"status": "pass", "count": len(lensed)}
        log("apply_voice_lens", "PASS", f"({len(lensed)} lensed entries)")

        branded = stage_build_type_script(brand, lensed)
        stages[STAGE_TYPE_SCRIPT] = {"status": "pass", "count": len(branded)}
        log(STAGE_TYPE_SCRIPT, "PASS", f"({len(branded)} scripts)")

        native = stage_build_candid_script(brand, lensed)
        stages[STAGE_CANDID_SCRIPT] = {"status": "pass", "count": len(native)}
        log(STAGE_CANDID_SCRIPT, "PASS", f"({len(native)} scripts)")

        publish = stage_publish_dry_run(brand, branded, native, OUTPUT)
        stages["publish_dry_run"] = {"status": "pass", **publish}
        log("publish_dry_run", "PASS", f"({publish['posts_emitted']} posts emitted)")

        render = stage_render_dry_run(OUTPUT)
        stages["render_dry_run"] = {"status": "pass", **render}
        log("render_dry_run", "PASS", f"({render['images_planned']} prompts at {render['sizes'][0]})")

        qa = stage_qa_mock()
        stages["qa_mock"] = {"status": "pass", **qa}
        log("qa_mock", "PASS", f"({len(qa['cases'])} fixture verdicts)")

        def summary() -> dict:
            doc = {"status": "ok", "stages": stages}
            if not DETERMINISTIC:
                doc["started_at"] = started
                doc["ended_at"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            return doc

        summary_path = stage_log_run(OUTPUT, summary())
        stages["log_run"] = {"status": "pass", "path": os.path.relpath(summary_path, KIT_DIR)}
        log("log_run", "PASS", summary_path)

        # Re-write final summary now that log_run is itself green
        with open(summary_path, "w") as f:
            json.dump(summary(), f, indent=2)

    except Exception as exc:
        log("FATAL", "FAIL", str(exc))
        with open(os.path.join(OUTPUT, "summary.json"), "w") as f:
            json.dump({"status": "fail", "error": str(exc), "stages": stages}, f, indent=2)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
