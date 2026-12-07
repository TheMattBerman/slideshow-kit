#!/usr/bin/env python3
"""OpenAI GPT Image client for slideshow-kit. Stdlib only (certifi optional).

- Tiers: `standard` -> gpt-image-2.6-flare (default), `premium` ->
  gpt-image-2.6-sunburst (opt-in; also used for QA rerolls). `model=` overrides.
- /v1/images/generations (JSON) when there are no reference images.
- /v1/images/edits (multipart built here, never via curl) with one `image[]`
  part per reference (1-16) and an optional `mask`.
- Retries 429/500/502/503/504 with backoff on both paths. Never retries other
  4xx. Surfaces the HTTP error body.
- Falls back from `image[]` to `image` only when the error names that field,
  so an unrelated 4xx never triggers a second paid call.

The API key only ever travels in the Authorization header of an in-process
request. No subprocess is spawned.
"""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import socket
import ssl
import sys
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

try:
    import certifi
    HAS_CERTIFI = True
except ImportError:  # pragma: no cover - depends on environment
    certifi = None  # type: ignore[assignment]
    HAS_CERTIFI = False

GENERATIONS_URL = "https://api.openai.com/v1/images/generations"
EDITS_URL = "https://api.openai.com/v1/images/edits"

MODEL_TIERS: Dict[str, str] = {
    "standard": "gpt-image-2.6-flare",
    "premium": "gpt-image-2.6-sunburst",
}
DEFAULT_TIER = "standard"
DEFAULT_QUALITY = "high"
QUALITY_CHOICES = ["auto", "low", "medium", "high", "xhigh", "max"]
COMPLEXITY_CHOICES = ["low", "medium", "high"]

RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
DEFAULT_RETRY_DELAYS = [2, 5, 15]
DEFAULT_TIMEOUT = 300
MAX_REFERENCE_IMAGES = 16

# Size rules for the 2.6 models: both edges multiples of 16, long:short ratio
# at most 3:1, each edge at most 3840 (above 2560x1440 is experimental).
SIZE_MULTIPLE = 16
MAX_EDGE = 3840
MAX_RATIO = 3.0

# ratio -> (native provider size, delivered platform size). Native sizes are
# exact ratios in multiples of 16; delivery is a same-ratio Lanczos resize.
RATIO_SIZES: Dict[str, Tuple[str, str]] = {
    "1:1": ("1088x1088", "1080x1080"),
    "4:5": ("1088x1360", "1080x1350"),
    "9:16": ("1152x2048", "1080x1920"),
    "16:9": ("2048x1152", "1920x1080"),
}
DEFAULT_RATIO = "4:5"

# Rough per-image cost ranges in USD, for the pre-flight estimate only. The
# API is token-priced ($30 per 1M image output tokens for both Flare and
# Sunburst as of the date below), so real cost varies with size and content.
PRICING_AS_OF = "2026-12-07"
PRICING_HINTS: Dict[str, Tuple[float, float]] = {
    "low": (0.01, 0.03),
    "medium": (0.04, 0.08),
    "high": (0.15, 0.30),
    "auto": (0.04, 0.30),
    "xhigh": (0.25, 0.50),
    "max": (0.35, 0.80),
}


class ImageAPIError(RuntimeError):
    """Raised when the Images API returns an error or an unusable payload."""

    def __init__(self, message: str, status: Optional[int] = None, body: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.body = body


def resolve_model(tier: Optional[str] = None, model: Optional[str] = None) -> str:
    """Explicit model wins; otherwise map the tier (unknown tier -> standard)."""
    if model:
        return model
    return MODEL_TIERS.get(tier or DEFAULT_TIER, MODEL_TIERS[DEFAULT_TIER])


def parse_size(size: str) -> Tuple[int, int]:
    try:
        left, right = size.lower().strip().split("x", 1)
        width, height = int(left), int(right)
    except (AttributeError, ValueError) as exc:
        raise ValueError(f"invalid size {size!r}: expected WxH, e.g. 1088x1360") from exc
    if width <= 0 or height <= 0:
        raise ValueError(f"invalid size {size!r}: edges must be positive")
    return width, height


def validate_size(size: str) -> Tuple[int, int]:
    """Validate a provider size for the 2.6 models. Raises ValueError."""
    width, height = parse_size(size)
    if width % SIZE_MULTIPLE or height % SIZE_MULTIPLE:
        raise ValueError(f"invalid size {size}: both edges must be multiples of {SIZE_MULTIPLE}")
    if max(width, height) > MAX_EDGE:
        raise ValueError(f"invalid size {size}: edges must be at most {MAX_EDGE}")
    if max(width, height) / min(width, height) > MAX_RATIO:
        raise ValueError(f"invalid size {size}: aspect ratio must be between 1:3 and 3:1")
    return width, height


def estimate_cost(images: int, quality: str) -> Tuple[float, float]:
    lo, hi = PRICING_HINTS.get(quality, PRICING_HINTS["auto"])
    return round(images * lo, 2), round(images * hi, 2)


def build_fields(
    *,
    model: str,
    prompt: str,
    size: str,
    quality: Optional[str],
    complexity: Optional[str] = None,
    n: int = 1,
) -> Dict[str, Any]:
    """Request fields shared by both endpoints. `auto` quality and an unset
    complexity are omitted so the model defaults apply."""
    fields: Dict[str, Any] = {"model": model, "prompt": prompt, "size": size, "n": n}
    if quality and quality != "auto":
        fields["quality"] = quality
    if complexity:
        fields["complexity"] = complexity
    return fields


def build_multipart(
    boundary: str,
    fields: Dict[str, Any],
    files: Sequence[Tuple[str, str, str, bytes]],
) -> bytes:
    """Encode multipart/form-data. Values are sent literally: a prompt that
    starts with `@` or `<` is text, never a file reference."""
    chunks: List[bytes] = []
    for name, value in fields.items():
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        chunks.append(str(value).encode("utf-8"))
        chunks.append(b"\r\n")
    for field_name, filename, mime, data in files:
        safe_name = filename.replace('"', "_").replace("\r", "_").replace("\n", "_")
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(
            f'Content-Disposition: form-data; name="{field_name}"; filename="{safe_name}"\r\n'.encode("utf-8")
        )
        chunks.append(f"Content-Type: {mime}\r\n\r\n".encode("utf-8"))
        chunks.append(data)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks)


def _is_ssl_cert_error(err: BaseException) -> bool:
    """True iff err is an SSL certificate verification failure (bare or wrapped)."""
    if isinstance(err, URLError):
        reason = getattr(err, "reason", None)
        if isinstance(reason, ssl.SSLCertVerificationError):
            return True
        if isinstance(reason, ssl.SSLError) and "CERTIFICATE_VERIFY_FAILED" in str(reason):
            return True
    if isinstance(err, ssl.SSLCertVerificationError):
        return True
    if isinstance(err, ssl.SSLError) and "CERTIFICATE_VERIFY_FAILED" in str(err):
        return True
    return False


def _open_with_cert_fallback(req, timeout):
    """Open a request; on an SSL cert verify error, retry once with certifi."""
    try:
        return urlopen(req, timeout=timeout)
    except (URLError, ssl.SSLError) as e:
        if not _is_ssl_cert_error(e):
            raise
        if not HAS_CERTIFI:
            print(
                "[FAIL] SSL certificate verification failed and certifi is not "
                "installed. Install certifi (pip install certifi) to enable "
                "automatic SSL fallback.",
                file=sys.stderr,
            )
            raise
        print("[INFO] SSL verify failed against system bundle; retrying with certifi.", file=sys.stderr)
        assert certifi is not None
        ctx = ssl.create_default_context(cafile=certifi.where())
        return urlopen(req, timeout=timeout, context=ctx)


def _read_error_body(err: HTTPError) -> str:
    try:
        raw = err.read()
    except Exception:  # pragma: no cover - defensive
        return ""
    if not raw:
        return ""
    return raw.decode("utf-8", errors="replace")[:2000]


def post_json_with_retry(
    make_request: Callable[[], Request],
    *,
    label: str,
    retry_delays: Optional[Sequence[float]] = None,
    timeout: float = DEFAULT_TIMEOUT,
    sleep: Callable[[float], None] = time.sleep,
) -> Dict[str, Any]:
    """POST and decode JSON, retrying only on 429/5xx and connection errors.

    Read timeouts are NOT retried: the server may already have rendered (and
    billed) the image.
    """
    delays = list(DEFAULT_RETRY_DELAYS if retry_delays is None else retry_delays)
    attempt = 0
    while True:
        try:
            with _open_with_cert_fallback(make_request(), timeout=timeout) as resp:
                raw = resp.read()
            try:
                return json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ImageAPIError(f"{label}: non-JSON response: {raw[:300]!r}") from exc
        except HTTPError as e:
            body = _read_error_body(e)
            if e.code in RETRY_STATUSES and attempt < len(delays):
                print(f"[INFO] {label}: HTTP {e.code}; retrying in {delays[attempt]}s", file=sys.stderr)
                sleep(delays[attempt])
                attempt += 1
                continue
            raise ImageAPIError(f"{label}: HTTP {e.code}: {body or e.reason}", status=e.code, body=body) from e
        except (socket.timeout, TimeoutError) as e:
            raise ImageAPIError(f"{label}: timed out after {timeout}s (not retried; may have been billed)") from e
        except URLError as e:
            if attempt < len(delays):
                print(f"[INFO] {label}: network error ({e.reason}); retrying in {delays[attempt]}s", file=sys.stderr)
                sleep(delays[attempt])
                attempt += 1
                continue
            raise ImageAPIError(f"{label}: network error: {e.reason}") from e


def _auth_headers(api_key: str, content_type: str) -> Dict[str, str]:
    return {"Authorization": f"Bearer {api_key}", "Content-Type": content_type}


def _decode_images(payload: Dict[str, Any], label: str) -> List[bytes]:
    items = payload.get("data") or []
    if not items:
        raise ImageAPIError(f"{label}: response missing data: {str(payload)[:500]}")
    out: List[bytes] = []
    for item in items:
        b64 = item.get("b64_json") if isinstance(item, dict) else None
        if not b64:
            raise ImageAPIError(f"{label}: response item missing b64_json: {str(item)[:300]}")
        out.append(base64.b64decode(b64))
    return out


def _is_image_field_error(status: Optional[int], body: str) -> bool:
    if status not in (400, 422):
        return False
    lowered = body.lower()
    return "image[]" in body or "unknown parameter" in lowered or "unrecognized" in lowered


def ratio_mismatch(native: str, target: str) -> float:
    nw, nh = parse_size(native)
    tw, th = parse_size(target)
    return abs(nw / nh - tw / th)


def resize_to(path: str, target: str) -> str:
    """Lanczos-resize the PNG at `path` to `target` (same ratio) in place.

    Returns the postprocess label for the output log. Without Pillow the
    native file is kept and "none:pillow_unavailable" is returned.
    """
    try:
        from PIL import Image  # type: ignore[import-not-found]
    except ImportError:
        return "none:pillow_unavailable"
    tw, th = parse_size(target)
    with Image.open(path) as img:
        if img.size == (tw, th):
            return "none:native-size-match"
        out = img.convert("RGB").resize((tw, th), Image.LANCZOS)
    out.save(path, "PNG", optimize=True)
    return "resize:lanczos"


def generate_image(
    *,
    prompt: str,
    size: str,
    api_key: str,
    model: Optional[str] = None,
    tier: str = DEFAULT_TIER,
    quality: Optional[str] = DEFAULT_QUALITY,
    complexity: Optional[str] = None,
    reference_images: Optional[Sequence[str]] = None,
    mask: Optional[str] = None,
    n: int = 1,
    retry_delays: Optional[Sequence[float]] = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> Dict[str, Any]:
    """Call the Images API. Returns {"images": [bytes], "model", "endpoint",
    "usage", "duration_s"}. Raises ImageAPIError / ValueError."""
    if not api_key:
        raise ImageAPIError("OPENAI_API_KEY required for live image generation")
    if complexity is not None and complexity not in COMPLEXITY_CHOICES:
        raise ValueError(f"complexity must be one of {COMPLEXITY_CHOICES}, got {complexity!r}")
    refs = list(reference_images or [])
    if mask is not None and not refs:
        raise ValueError("mask requires at least one reference image")
    if len(refs) > MAX_REFERENCE_IMAGES:
        raise ValueError(f"at most {MAX_REFERENCE_IMAGES} reference images, got {len(refs)}")
    resolved_model = resolve_model(tier, model)
    fields = build_fields(
        model=resolved_model, prompt=prompt, size=size,
        quality=quality, complexity=complexity, n=n,
    )
    started = time.monotonic()

    if not refs:
        body = json.dumps(fields).encode("utf-8")

        def make_request() -> Request:
            return Request(GENERATIONS_URL, data=body,
                           headers=_auth_headers(api_key, "application/json"), method="POST")

        payload = post_json_with_retry(make_request, label=f"{resolved_model} generations",
                                       retry_delays=retry_delays, timeout=timeout)
        endpoint = "images/generations"
    else:
        ref_files = []
        for path in refs:
            with open(path, "rb") as f:
                data = f.read()
            ref_files.append((os.path.basename(path), mimetypes.guess_type(path)[0] or "image/png", data))
        mask_file = None
        if mask is not None:
            with open(mask, "rb") as f:
                mask_file = ("mask", os.path.basename(mask), mimetypes.guess_type(mask)[0] or "image/png", f.read())

        payload = None
        endpoint = ""
        last_error: Optional[ImageAPIError] = None
        for field_name in ("image[]", "image"):
            files = [(field_name, name, mime, data) for name, mime, data in ref_files]
            if mask_file is not None:
                files.append(mask_file)
            boundary = f"----slideshowkit-{uuid.uuid4().hex}"
            multipart = build_multipart(boundary, fields, files)

            def make_request(multipart=multipart, boundary=boundary) -> Request:
                return Request(EDITS_URL, data=multipart,
                               headers=_auth_headers(api_key, f"multipart/form-data; boundary={boundary}"),
                               method="POST")

            try:
                payload = post_json_with_retry(make_request, label=f"{resolved_model} edits[{field_name}]",
                                               retry_delays=retry_delays, timeout=timeout)
                endpoint = f"images/edits:{field_name}"
                break
            except ImageAPIError as err:
                last_error = err
                if field_name == "image[]" and _is_image_field_error(err.status, err.body):
                    print("[INFO] edits endpoint rejected `image[]`; retrying with `image`", file=sys.stderr)
                    continue
                raise
        if payload is None:
            raise last_error or ImageAPIError("edits failed for unknown reason")

    images = _decode_images(payload, resolved_model)
    return {
        "images": images,
        "model": resolved_model,
        "endpoint": endpoint,
        "usage": payload.get("usage"),
        "duration_s": round(time.monotonic() - started, 2),
    }
