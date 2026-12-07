#!/usr/bin/env python3
"""Rendered-text QA for carousel slides.

One POST /v1/responses per image (gpt-5.6 by default, reasoning effort low,
strict json_schema). The model is asked to TRANSCRIBE the text it sees and
score legibility; it is never given the script as an answer key. Pass/fail is
decided here in Python: the transcription must match the slide text word for
word (lib/text_match.py) and every score floor must hold.

CLI (agent path, e.g. after Codex-native generation):
    qa_slides.py --run <run-dir> [--live --yes]
Without --live it only prints what it would check (no spend).
"""

from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import sys
import time
from typing import Any, Callable, Dict, List, Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

HERE = os.path.dirname(os.path.abspath(__file__))
KIT_DIR = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
for _p in (HERE, KIT_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from lib.text_match import compare  # noqa: E402

RESPONSES_URL = "https://api.openai.com/v1/responses"
DEFAULT_QA_MODEL = "gpt-5.6"
DEFAULT_DETAIL = "original"
DETAIL_CHOICES = ["original", "auto", "high", "low"]
REASONING_EFFORT = "low"
QA_RESULTS_FILE = "qa-results.json"
QA_RESULTS_SCHEMA_ID = "slideshow-kit/qa-results@1"

SCORE_KEYS = ["legibility", "contrast", "text_in_frame", "layout_fit", "artifact_free", "style_fit"]
DEFAULT_FLOORS: Dict[str, int] = {
    "legibility": 80,
    "text_in_frame": 90,
    "contrast": 75,
    "artifact_free": 70,
}

QA_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["transcribed_text", "scores", "issues", "summary"],
    "properties": {
        "transcribed_text": {"type": "string"},
        "scores": {
            "type": "object",
            "additionalProperties": False,
            "required": list(SCORE_KEYS),
            "properties": {k: {"type": "integer"} for k in SCORE_KEYS},
        },
        "issues": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
    },
}

# JSON Schema for qa-results.json (validated by validate_results below).
QA_RESULTS_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "required": ["schema", "status", "qa_model", "floors", "images"],
    "properties": {
        "schema": {"type": "string", "enum": [QA_RESULTS_SCHEMA_ID]},
        "status": {"type": "string", "enum": ["pass", "fail", "skipped"]},
        "qa_model": {"type": "string"},
        "floors": {"type": "object"},
        "images": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["slide_number", "size", "output_path", "verdict", "attempts",
                             "model", "qa_model", "scores", "missing_words", "extra_words",
                             "char_ratio", "issues", "reasons", "rejected"],
                "properties": {
                    "slide_number": {"type": "integer"},
                    "size": {"type": "string"},
                    "output_path": {"type": "string"},
                    "verdict": {"type": "string", "enum": ["pass", "fail", "error"]},
                    "attempts": {"type": "integer"},
                    "model": {"type": ["string", "null"]},
                    "qa_model": {"type": "string"},
                    "scores": {"type": "object"},
                    "missing_words": {"type": "array", "items": {"type": "string"}},
                    "extra_words": {"type": "array", "items": {"type": "string"}},
                    "char_ratio": {"type": "number"},
                    "issues": {"type": "array", "items": {"type": "string"}},
                    "reasons": {"type": "array", "items": {"type": "string"}},
                    "rejected": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
    },
}


class QAError(RuntimeError):
    pass


def build_rubric(*, ratio: Optional[str] = None, thread_indicator: bool = False) -> str:
    lines = [
        "You are the text-render QA gate for a social carousel slide.",
        "1. Transcribe EVERY piece of visible text in the image exactly as rendered, in reading "
        "order, including misspellings, stray characters and page numbers. Do not correct "
        "anything and do not guess at words you cannot read.",
        "2. Score 0-100 (integers):",
        "- legibility: can every word be read on a phone at feed size?",
        "- contrast: text versus background contrast.",
        "- text_in_frame: 100 means no text is cut off or touching the frame edge",
        "  (and, for 4:5 slides, all text sits inside the central 3:4 area).",
        "- layout_fit: one clear text block, sensible hierarchy, no overlaps.",
        "- artifact_free: 100 means no garbled glyphs, warped letters or rendering artifacts.",
        "- style_fit: looks like an intentional, native social slide.",
        "3. List concrete issues (e.g. 'word \"leverage\" misspelled', 'bottom line clipped').",
    ]
    if ratio:
        lines.append(f"The intended aspect ratio is {ratio}.")
    if thread_indicator:
        lines.append("A small thread indicator like 1/7 is expected; transcribe it too.")
    return "\n".join(lines)


def image_data_url(path: str) -> str:
    mime = mimetypes.guess_type(path)[0] or "image/png"
    with open(path, "rb") as f:
        return f"data:{mime};base64,{base64.b64encode(f.read()).decode('ascii')}"


def build_payload(
    image_path: str,
    *,
    model: str = DEFAULT_QA_MODEL,
    detail: str = DEFAULT_DETAIL,
    ratio: Optional[str] = None,
    thread_indicator: bool = False,
) -> Dict[str, Any]:
    return {
        "model": model,
        "reasoning": {"effort": REASONING_EFFORT},
        "input": [{
            "role": "user",
            "content": [
                {"type": "input_text", "text": build_rubric(ratio=ratio, thread_indicator=thread_indicator)},
                {"type": "input_image", "image_url": image_data_url(image_path), "detail": detail},
            ],
        }],
        "text": {
            "format": {
                "type": "json_schema",
                "name": "carousel_slide_qa",
                "strict": True,
                "schema": QA_SCHEMA,
            }
        },
    }


def _extract_output_text(body: Dict[str, Any]) -> str:
    if isinstance(body.get("output_text"), str) and body["output_text"].strip():
        return body["output_text"]
    chunks = []
    for item in body.get("output") or []:
        for part in (item.get("content") or []) if isinstance(item, dict) else []:
            if isinstance(part, dict) and part.get("type") == "output_text":
                chunks.append(part.get("text", ""))
    return "".join(chunks)


def call_vision(
    image_path: str,
    *,
    api_key: str,
    model: str = DEFAULT_QA_MODEL,
    detail: str = DEFAULT_DETAIL,
    ratio: Optional[str] = None,
    thread_indicator: bool = False,
    retry_delays: Optional[List[float]] = None,
    sleep: Callable[[float], None] = time.sleep,
) -> Dict[str, Any]:
    """One QA call. Returns the parsed model JSON plus `_usage`."""
    if not api_key:
        raise QAError("OPENAI_API_KEY required for live QA")
    data = json.dumps(build_payload(image_path, model=model, detail=detail, ratio=ratio,
                                    thread_indicator=thread_indicator)).encode("utf-8")
    delays = list([2, 5] if retry_delays is None else retry_delays)
    attempt = 0
    while True:
        req = Request(RESPONSES_URL, data=data, method="POST",
                      headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"})
        try:
            with urlopen(req, timeout=180) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            break
        except HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < len(delays):
                sleep(delays[attempt])
                attempt += 1
                continue
            try:
                detail_txt = e.read().decode("utf-8", errors="replace")[:1000]
            except Exception:
                detail_txt = ""
            raise QAError(f"QA HTTP {e.code}: {detail_txt or e.reason}") from e
        except URLError as e:
            raise QAError(f"QA network error: {e.reason}") from e
    text = _extract_output_text(body)
    try:
        parsed = json.loads(text)
    except (TypeError, json.JSONDecodeError) as e:
        raise QAError(f"QA response was not JSON: {text[:300]!r}") from e
    parsed["_usage"] = body.get("usage")
    return parsed


def evaluate(
    expected_text: str,
    response: Dict[str, Any],
    *,
    floors: Optional[Dict[str, int]] = None,
    allow_thread_indicator: bool = False,
) -> Dict[str, Any]:
    """Decide pass/fail in Python. The model's own opinion is never used."""
    floors = dict(DEFAULT_FLOORS if floors is None else floors)
    reasons: List[str] = []
    scores_in = response.get("scores") if isinstance(response, dict) else None
    transcribed = response.get("transcribed_text") if isinstance(response, dict) else None
    if not isinstance(scores_in, dict) or not isinstance(transcribed, str):
        return {
            "verdict": "error", "reasons": ["malformed QA response"], "scores": {},
            "missing_words": [], "extra_words": [], "char_ratio": 0.0,
            "issues": [], "transcribed_text": "",
        }
    scores = {k: int(scores_in.get(k, 0) or 0) for k in SCORE_KEYS}
    match = compare(expected_text, transcribed, allow_thread_indicator=allow_thread_indicator)
    if not match.exact:
        if match.missing_words:
            reasons.append(f"missing words: {' '.join(match.missing_words)}")
        if match.extra_words:
            reasons.append(f"extra words: {' '.join(match.extra_words)}")
        if not match.missing_words and not match.extra_words:
            reasons.append("word order differs from script")
    for key, floor in floors.items():
        if scores.get(key, 0) < floor:
            reasons.append(f"{key} {scores.get(key, 0)} < {floor}")
    issues = [str(i) for i in (response.get("issues") or []) if str(i).strip()]
    return {
        "verdict": "pass" if not reasons else "fail",
        "reasons": reasons,
        "scores": scores,
        "missing_words": match.missing_words,
        "extra_words": match.extra_words,
        "char_ratio": match.char_ratio,
        "issues": issues,
        "transcribed_text": transcribed,
    }


def fix_block(verdict: Dict[str, Any]) -> str:
    """Reroll addendum built from what the last attempt got wrong."""
    lines = ["", "# Fix (previous render failed text QA)"]
    if verdict.get("missing_words"):
        lines.append("- These words were missing or wrong; render them exactly: "
                     + " ".join(verdict["missing_words"]))
    if verdict.get("extra_words"):
        lines.append("- Do not add these words: " + " ".join(verdict["extra_words"]))
    for issue in (verdict.get("issues") or [])[:6]:
        lines.append(f"- {issue}")
    for reason in verdict.get("reasons") or []:
        if not reason.startswith(("missing words", "extra words")):
            lines.append(f"- Raise {reason.split(' ')[0]}: larger, higher-contrast text, well inside the frame.")
    return "\n".join(lines)


def load_floors(style_dir: Optional[str]) -> Dict[str, int]:
    """DEFAULT_FLOORS, overridden per style by `qa_floors` in style.yaml."""
    floors = dict(DEFAULT_FLOORS)
    if not style_dir:
        return floors
    path = os.path.join(style_dir, "style.yaml")
    if not os.path.isfile(path):
        return floors
    import yaml
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    override = data.get("qa_floors") or {}
    if not isinstance(override, dict):
        raise ValueError("style.yaml: qa_floors must be a mapping")
    for key, value in override.items():
        if key not in SCORE_KEYS:
            raise ValueError(f"style.yaml: qa_floors has unknown score {key!r}")
        if not isinstance(value, int) or not 0 <= value <= 100:
            raise ValueError(f"style.yaml: qa_floors[{key!r}] must be an int 0-100")
        floors[key] = value
    return floors


def _type_ok(value: Any, expected) -> bool:
    types = expected if isinstance(expected, list) else [expected]
    mapping = {"object": dict, "array": list, "string": str, "integer": int,
               "number": (int, float), "boolean": bool, "null": type(None)}
    for t in types:
        py = mapping[t]
        if isinstance(value, py) and not (t in ("integer", "number") and isinstance(value, bool)):
            return True
    return False


def validate_against(schema: Dict[str, Any], value: Any, path: str = "$") -> List[str]:
    """Minimal JSON Schema subset (type, enum, required, properties, items)."""
    errors: List[str] = []
    if "type" in schema and not _type_ok(value, schema["type"]):
        return [f"{path}: expected {schema['type']}, got {type(value).__name__}"]
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} not in {schema['enum']}")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}: missing {key}")
        for key, sub in (schema.get("properties") or {}).items():
            if key in value:
                errors.extend(validate_against(sub, value[key], f"{path}.{key}"))
    if isinstance(value, list) and "items" in schema:
        for i, item in enumerate(value):
            errors.extend(validate_against(schema["items"], item, f"{path}[{i}]"))
    return errors


def validate_results(doc: Dict[str, Any]) -> List[str]:
    return validate_against(QA_RESULTS_SCHEMA, doc)


def overall_status(images: List[Dict[str, Any]]) -> str:
    if not images:
        return "skipped"
    return "pass" if all(i["verdict"] == "pass" for i in images) else "fail"


def write_results(run_dir: str, images: List[Dict[str, Any]], *, qa_model: str,
                  floors: Dict[str, int]) -> Dict[str, Any]:
    doc = {
        "schema": QA_RESULTS_SCHEMA_ID,
        "status": overall_status(images),
        "qa_model": qa_model,
        "floors": floors,
        "images": images,
    }
    with open(os.path.join(run_dir, QA_RESULTS_FILE), "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2)
    return doc


def image_record(*, entry: Dict[str, Any], verdict: Dict[str, Any], attempts: int, qa_model: str,
                 rejected: List[str]) -> Dict[str, Any]:
    return {
        "slide_number": int(entry.get("slide_number") or 0),
        "role": entry.get("role"),
        "size": entry.get("size") or "",
        "output_path": os.path.basename(entry.get("output_path") or ""),
        "verdict": verdict["verdict"],
        "attempts": attempts,
        "model": entry.get("model"),
        "qa_model": qa_model,
        "scores": verdict.get("scores", {}),
        "missing_words": verdict.get("missing_words", []),
        "extra_words": verdict.get("extra_words", []),
        "char_ratio": float(verdict.get("char_ratio", 0.0)),
        "issues": verdict.get("issues", []),
        "reasons": verdict.get("reasons", []),
        "rejected": [os.path.basename(p) for p in rejected],
        "transcribed_text": verdict.get("transcribed_text", ""),
    }


def run_dir_qa(run_dir: str, *, api_key: str, qa_model: str = DEFAULT_QA_MODEL,
               detail: str = DEFAULT_DETAIL,
               vision: Callable[..., Dict[str, Any]] = call_vision) -> Dict[str, Any]:
    """QA every rendered image listed in a run's output-log.json (no rerolls)."""
    with open(os.path.join(run_dir, "output-log.json"), encoding="utf-8") as f:
        log = json.load(f)
    with open(os.path.join(run_dir, "prompts.json"), encoding="utf-8") as f:
        prompts = json.load(f)
    floors = log.get("qa_floors") or dict(DEFAULT_FLOORS)
    thread = bool(log.get("thread_indicator"))
    images: List[Dict[str, Any]] = []
    for entry in log.get("slide_results", []):
        path = entry.get("output_path") or ""
        if not os.path.isabs(path):
            path = os.path.join(run_dir, os.path.basename(path))
        if not os.path.isfile(path):
            continue
        text = (prompts.get(f"slide-{int(entry['slide_number']):02d}") or {}).get("text")
        if text is None:
            verdict = {"verdict": "error", "reasons": ["no slide text in prompts.json"]}
        else:
            try:
                resp = vision(path, api_key=api_key, model=qa_model, detail=detail,
                              ratio=entry.get("ratio"), thread_indicator=thread)
                verdict = evaluate(text, resp, floors=floors, allow_thread_indicator=thread)
            except QAError as e:
                verdict = {"verdict": "error", "reasons": [str(e)]}
        images.append(image_record(entry=entry, verdict=verdict, attempts=1, qa_model=qa_model, rejected=[]))
    doc = write_results(run_dir, images, qa_model=qa_model, floors=floors)
    log["qa_status"] = doc["status"]
    with open(os.path.join(run_dir, "output-log.json"), "w", encoding="utf-8") as f:
        json.dump(log, f, indent=2)
    return doc


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Text-render QA for a carousel run directory.")
    ap.add_argument("--run", required=True, help="Run directory containing output-log.json and prompts.json")
    ap.add_argument("--live", action="store_true", help="Call the vision model (spends; needs OPENAI_API_KEY)")
    ap.add_argument("--yes", action="store_true", help="Skip the confirmation prompt (required when not a TTY)")
    ap.add_argument("--qa-model", default=DEFAULT_QA_MODEL)
    ap.add_argument("--detail", choices=DETAIL_CHOICES, default=DEFAULT_DETAIL)
    args = ap.parse_args(argv)

    log_path = os.path.join(args.run, "output-log.json")
    if not os.path.isfile(log_path):
        print(f"[FAIL] {log_path} not found", file=sys.stderr)
        return 2
    with open(log_path, encoding="utf-8") as f:
        log = json.load(f)
    candidates = [e for e in log.get("slide_results", [])
                  if os.path.isfile(e.get("output_path") or "")
                  or os.path.isfile(os.path.join(args.run, os.path.basename(e.get("output_path") or "")))]
    print(f"[INFO] {len(candidates)} rendered image(s) to check with {args.qa_model}")
    if not args.live:
        print("[INFO] dry-run (pass --live to spend on vision QA)")
        return 0
    api_key = os.environ.get("OPENAI_API_KEY", "")
    if not api_key:
        print("[FAIL] OPENAI_API_KEY required for --live QA", file=sys.stderr)
        return 1
    if not args.yes:
        if not sys.stdin.isatty():
            print("[FAIL] non-interactive --live run requires --yes", file=sys.stderr)
            return 1
        reply = input(f"Run {len(candidates)} vision QA call(s)? [y/N] ").strip().lower()
        if reply not in ("y", "yes"):
            print("[INFO] cancelled")
            return 1
    doc = run_dir_qa(args.run, api_key=api_key, qa_model=args.qa_model, detail=args.detail)
    failed = [i for i in doc["images"] if i["verdict"] != "pass"]
    print(f"[{'PASS' if not failed else 'FAIL'}] qa_status={doc['status']} "
          f"({len(doc['images']) - len(failed)}/{len(doc['images'])} passed); see {QA_RESULTS_FILE}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
