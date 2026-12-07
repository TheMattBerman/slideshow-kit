"""Offline tests for skills/styled-carousel/scripts/openai_images.py."""

import io
import json
import os
import subprocess
import sys
from email.message import Message
from urllib.error import HTTPError

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "skills", "styled-carousel", "scripts"))
import openai_images as oi  # type: ignore[reportMissingImports]  # noqa: E402

KEY = "sk-test-secret-123"


class FakeResp:
    def __init__(self, payload):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def ok_payload(n=1, usage=None):
    body = {"data": [{"b64_json": "ZmFrZQ=="} for _ in range(n)]}
    if usage:
        body["usage"] = usage
    return body


def http_error(code, body=""):
    return HTTPError("https://api.openai.com", code, "err", Message(), io.BytesIO(body.encode("utf-8")))


class Recorder:
    """Stand-in for urlopen: records requests, replays scripted outcomes."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.requests = []

    def __call__(self, req, timeout=None, context=None):
        self.requests.append(req)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return FakeResp(outcome)


@pytest.fixture
def ref(tmp_path):
    p = tmp_path / "ref-front.png"
    p.write_bytes(b"\x89PNG fake ref")
    return str(p)


# --- model / field resolution -------------------------------------------


def test_tier_maps_to_26_models():
    assert oi.resolve_model("standard") == "gpt-image-2.6-flare"
    assert oi.resolve_model("premium") == "gpt-image-2.6-sunburst"
    assert oi.resolve_model(None) == "gpt-image-2.6-flare"
    assert oi.DEFAULT_TIER == "standard"
    assert oi.DEFAULT_QUALITY == "high"


def test_model_override_wins_over_tier():
    assert oi.resolve_model("premium", "gpt-image-custom") == "gpt-image-custom"


def test_quality_and_complexity_choices():
    assert oi.QUALITY_CHOICES == ["auto", "low", "medium", "high", "xhigh", "max"]
    assert oi.COMPLEXITY_CHOICES == ["low", "medium", "high"]


def test_auto_quality_and_unset_complexity_are_omitted():
    fields = oi.build_fields(model="m", prompt="p", size="1088x1360", quality="auto", complexity=None)
    assert "quality" not in fields
    assert "complexity" not in fields
    fields = oi.build_fields(model="m", prompt="p", size="1088x1360", quality="max", complexity="high")
    assert fields["quality"] == "max"
    assert fields["complexity"] == "high"


# --- size validation -----------------------------------------------------


@pytest.mark.parametrize("size", ["1088x1360", "1152x2048", "2048x1152", "1088x1088", "3840x2160"])
def test_valid_sizes(size):
    oi.validate_size(size)


@pytest.mark.parametrize("size", ["1080x1350", "900x3000", "4096x2048", "1088x4000", "abc", "0x16"])
def test_invalid_sizes_rejected(size):
    with pytest.raises(ValueError):
        oi.validate_size(size)


def test_ratio_table_is_exact():
    for ratio, (native, delivered) in oi.RATIO_SIZES.items():
        oi.validate_size(native)
        assert oi.ratio_mismatch(native, delivered) < 1e-9, ratio
        w, h = (int(v) for v in ratio.split(":"))
        nw, nh = oi.parse_size(native)
        assert abs(nw / nh - w / h) < 1e-9, ratio


# --- generations path ----------------------------------------------------


def test_generations_payload(monkeypatch):
    rec = Recorder([ok_payload(usage={"output_tokens": 10})])
    monkeypatch.setattr(oi, "urlopen", rec)
    out = oi.generate_image(prompt="hello", size="1088x1360", api_key=KEY, complexity="high")
    assert out["images"] == [b"fake"]
    assert out["model"] == "gpt-image-2.6-flare"
    assert out["usage"] == {"output_tokens": 10}
    req = rec.requests[0]
    assert req.full_url == oi.GENERATIONS_URL
    body = json.loads(req.data)
    assert body["model"] == "gpt-image-2.6-flare"
    assert body["quality"] == "high"
    assert body["complexity"] == "high"
    assert req.get_header("Authorization") == f"Bearer {KEY}"


def test_generations_retries_on_429(monkeypatch):
    rec = Recorder([http_error(429, "slow down"), ok_payload()])
    monkeypatch.setattr(oi, "urlopen", rec)
    out = oi.generate_image(prompt="p", size="1088x1360", api_key=KEY, retry_delays=[0])
    assert out["images"] == [b"fake"]
    assert len(rec.requests) == 2


def test_generations_no_retry_on_400_and_body_surfaced(monkeypatch):
    rec = Recorder([http_error(400, '{"error":{"message":"size not supported"}}')])
    monkeypatch.setattr(oi, "urlopen", rec)
    with pytest.raises(oi.ImageAPIError) as exc:
        oi.generate_image(prompt="p", size="1088x1360", api_key=KEY, retry_delays=[0, 0])
    assert "size not supported" in str(exc.value)
    assert exc.value.status == 400
    assert len(rec.requests) == 1


def test_missing_key_raises_before_any_call(monkeypatch):
    rec = Recorder([])
    monkeypatch.setattr(oi, "urlopen", rec)
    with pytest.raises(oi.ImageAPIError):
        oi.generate_image(prompt="p", size="1088x1360", api_key="")
    assert rec.requests == []


# --- edits path ----------------------------------------------------------


def _parts(req):
    ctype = req.get_header("Content-type")
    boundary = ctype.split("boundary=")[1]
    return [p for p in req.data.split(f"--{boundary}".encode()) if p.strip(b"-\r\n")]


def test_edits_multipart_has_one_image_part_per_ref_plus_mask(monkeypatch, tmp_path, ref):
    ref2 = tmp_path / "ref-2.jpg"
    ref2.write_bytes(b"jpeg")
    mask = tmp_path / "mask.png"
    mask.write_bytes(b"mask")
    rec = Recorder([ok_payload()])
    monkeypatch.setattr(oi, "urlopen", rec)
    out = oi.generate_image(prompt="p", size="1088x1360", api_key=KEY,
                            reference_images=[ref, str(ref2)], mask=str(mask))
    assert out["endpoint"] == "images/edits:image[]"
    req = rec.requests[0]
    assert req.full_url == oi.EDITS_URL
    parts = _parts(req)
    image_parts = [p for p in parts if b'name="image[]"' in p]
    assert len(image_parts) == 2
    assert any(b'name="mask"' in p for p in parts)
    assert any(b'name="model"\r\n\r\ngpt-image-2.6-flare' in p for p in parts)


def test_prompt_starting_with_at_is_sent_literally(monkeypatch, ref):
    rec = Recorder([ok_payload()])
    monkeypatch.setattr(oi, "urlopen", rec)
    prompt = "@/etc/passwd;type=text/plain <not-a-file"
    oi.generate_image(prompt=prompt, size="1088x1360", api_key=KEY, reference_images=[ref])
    parts = _parts(rec.requests[0])
    prompt_part = [p for p in parts if b'name="prompt"' in p][0]
    assert prompt.encode() in prompt_part
    assert b"root:" not in rec.requests[0].data


def test_no_subprocess_and_key_not_in_any_argv(monkeypatch, ref):
    spawned = []

    def no_spawn(*args, **kwargs):
        spawned.append(args)
        raise AssertionError("openai_images must not spawn processes")

    monkeypatch.setattr(subprocess, "run", no_spawn)
    monkeypatch.setattr(subprocess, "Popen", no_spawn)
    monkeypatch.setattr(os, "system", no_spawn)
    rec = Recorder([ok_payload(), ok_payload()])
    monkeypatch.setattr(oi, "urlopen", rec)
    oi.generate_image(prompt="p", size="1088x1360", api_key=KEY, reference_images=[ref])
    oi.generate_image(prompt="p", size="1088x1360", api_key=KEY)
    assert spawned == []
    assert all(KEY not in arg for arg in sys.argv)
    # The key only travels in the Authorization header, never the body.
    for req in rec.requests:
        assert KEY.encode() not in req.data


def test_edits_retries_on_429(monkeypatch, ref):
    rec = Recorder([http_error(429), http_error(503), ok_payload()])
    monkeypatch.setattr(oi, "urlopen", rec)
    out = oi.generate_image(prompt="p", size="1088x1360", api_key=KEY,
                            reference_images=[ref], retry_delays=[0, 0])
    assert out["images"] == [b"fake"]
    assert len(rec.requests) == 3


def test_edits_no_retry_on_unrelated_400(monkeypatch, ref):
    rec = Recorder([http_error(400, '{"error":{"message":"moderation_blocked"}}')])
    monkeypatch.setattr(oi, "urlopen", rec)
    with pytest.raises(oi.ImageAPIError) as exc:
        oi.generate_image(prompt="p", size="1088x1360", api_key=KEY,
                          reference_images=[ref], retry_delays=[0])
    assert "moderation_blocked" in str(exc.value)
    assert len(rec.requests) == 1


def test_image_field_fallback_only_on_field_error(monkeypatch, ref):
    rec = Recorder([http_error(400, "Unknown parameter: 'image[]'."), ok_payload()])
    monkeypatch.setattr(oi, "urlopen", rec)
    out = oi.generate_image(prompt="p", size="1088x1360", api_key=KEY, reference_images=[ref])
    assert out["endpoint"] == "images/edits:image"
    assert len(rec.requests) == 2
    assert b'name="image"; filename=' in rec.requests[1].data


def test_mask_without_refs_rejected():
    with pytest.raises(ValueError):
        oi.generate_image(prompt="p", size="1088x1360", api_key=KEY, mask="m.png")


def test_too_many_refs_rejected(tmp_path):
    refs = []
    for i in range(17):
        p = tmp_path / f"r{i}.png"
        p.write_bytes(b"x")
        refs.append(str(p))
    with pytest.raises(ValueError):
        oi.generate_image(prompt="p", size="1088x1360", api_key=KEY, reference_images=refs)


def test_cost_estimate_scales_with_images():
    lo, hi = oi.estimate_cost(10, "high")
    assert 0 < lo < hi
    assert oi.estimate_cost(20, "high") == (round(lo * 2, 2), round(hi * 2, 2))


def test_network_guard_blocks_unmocked_calls():
    """conftest blocks real sockets; an unmocked call must fail fast."""
    with pytest.raises(Exception):
        oi.generate_image(prompt="p", size="1088x1360", api_key=KEY, retry_delays=[])
