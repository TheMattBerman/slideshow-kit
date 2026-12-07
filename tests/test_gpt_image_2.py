"""gpt_image_2 is now a thin shim over openai_images. These tests pin the
old generate() contract and assert delegation (no curl, no subprocess)."""

import json
import os
import subprocess
import sys
from email.message import Message
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "skills", "styled-carousel", "scripts"))
import gpt_image_2  # type: ignore[reportMissingImports]  # noqa: E402
import openai_images  # type: ignore[reportMissingImports]  # noqa: E402


def fake_response(b64="ZmFrZQ==", n=1):
    m = MagicMock()
    m.read.return_value = json.dumps({"data": [{"b64_json": b64} for _ in range(n)]}).encode("utf-8")
    m.__enter__ = lambda _: m
    m.__exit__ = lambda *_: None
    return m


def test_default_model_is_flare():
    assert gpt_image_2.MODEL == "gpt-image-2.6-flare"


@patch("openai_images.urlopen")
def test_generate_writes_png(mock_urlopen, tmp_path):
    mock_urlopen.return_value = fake_response()
    out = tmp_path / "slide-01-1088x1360.png"
    meta = gpt_image_2.generate(prompt="test", size="1088x1360", output_path=str(out), api_key="sk-test")
    assert out.exists()
    assert out.stat().st_size > 0
    assert meta["model"] == "gpt-image-2.6-flare"
    assert meta["endpoint"] == "generations"


@patch("openai_images.urlopen")
def test_generate_retries_on_rate_limit(mock_urlopen, tmp_path):
    from urllib.error import HTTPError
    bad = HTTPError("u", 429, "Rate limited", Message(), None)
    mock_urlopen.side_effect = [bad, fake_response()]
    out = tmp_path / "slide.png"
    gpt_image_2.generate(prompt="test", size="1088x1360", output_path=str(out),
                         api_key="sk-test", retry_delays=[0])
    assert out.exists()


def test_generate_dry_run_writes_prompt_file_no_api(tmp_path):
    out = tmp_path / "slide.png"
    meta = gpt_image_2.generate(prompt="dry test", size="1088x1360",
                                output_path=str(out), api_key=None, dry_run=True)
    prompt_file = tmp_path / "slide.prompt.txt"
    assert prompt_file.exists()
    assert "model: gpt-image-2.6-flare" in prompt_file.read_text()
    assert not out.exists()
    assert meta["dry_run"] is True


def test_dry_run_prompt_path_for_non_png_output_does_not_clobber_output(tmp_path):
    out = tmp_path / "slide.webp"
    meta = gpt_image_2.generate(prompt="x", size="1088x1360", output_path=str(out),
                                api_key=None, dry_run=True)
    assert meta["prompt_path"] == str(tmp_path / "slide.prompt.txt")
    assert meta["prompt_path"] != str(out)


def test_generate_raises_when_no_api_key_and_not_dry(tmp_path):
    with pytest.raises(SystemExit):
        gpt_image_2.generate(prompt="x", size="1088x1360",
                             output_path=str(tmp_path / "s.png"), api_key=None, dry_run=False)


@patch("openai_images.urlopen")
def test_generate_with_reference_uses_edits_endpoint_in_process(mock_urlopen, tmp_path):
    mock_urlopen.return_value = fake_response()
    ref = tmp_path / "ref-front.png"
    ref.write_bytes(b"fake-png-bytes")
    out = tmp_path / "slide-01.png"
    with patch.object(subprocess, "run", side_effect=AssertionError("no curl")):
        meta = gpt_image_2.generate(prompt="test", size="1088x1360", output_path=str(out),
                                    api_key="sk-test", reference_images=[str(ref)])
    assert out.exists()
    req = mock_urlopen.call_args[0][0]
    assert req.full_url == "https://api.openai.com/v1/images/edits"
    assert meta["endpoint"] == "edits"
    assert meta["mode"] == "composition"


def test_generate_with_reference_dry_run_emits_prompt_file(tmp_path):
    ref = tmp_path / "ref-front.png"
    ref.write_bytes(b"fake-png-bytes")
    out = tmp_path / "slide.png"
    gpt_image_2.generate(prompt="dry test with ref", size="1088x1360", output_path=str(out),
                         api_key=None, dry_run=True, reference_images=[str(ref)])
    assert (tmp_path / "slide.prompt.txt").exists()
    assert not out.exists()


def test_generate_delegates_tier_quality_complexity(tmp_path):
    calls = {}

    def fake_generate_image(**kwargs):
        calls.update(kwargs)
        return {"images": [b"x"], "model": "gpt-image-2.6-sunburst",
                "endpoint": "images/generations", "usage": {"total_tokens": 5}, "duration_s": 0.1}

    with patch.object(openai_images, "generate_image", side_effect=fake_generate_image):
        meta = gpt_image_2.generate(prompt="p", size="1088x1360", output_path=str(tmp_path / "a.png"),
                                    api_key="sk-test", tier="premium", quality="xhigh", complexity="high")
    assert calls["tier"] == "premium"
    assert calls["quality"] == "xhigh"
    assert calls["complexity"] == "high"
    assert meta["model"] == "gpt-image-2.6-sunburst"
    assert meta["usage"] == {"total_tokens": 5}


def test_api_error_becomes_sys_exit(tmp_path):
    with patch.object(openai_images, "generate_image",
                      side_effect=openai_images.ImageAPIError("HTTP 400: bad")):
        with pytest.raises(SystemExit):
            gpt_image_2.generate(prompt="p", size="1088x1360",
                                 output_path=str(tmp_path / "a.png"), api_key="sk-test")


@patch("openai_images.urlopen")
def test_generate_via_edits_n5_returns_five_paths(mock_urlopen, tmp_path):
    mock_urlopen.return_value = fake_response(n=5)
    out = tmp_path / "slide.png"
    ref = tmp_path / "ref.png"
    ref.write_bytes(b"fake-ref-bytes")
    result = gpt_image_2.generate(prompt="multi-panel test", size="1088x1360", output_path=str(out),
                                  api_key="sk-test", reference_images=[str(ref)], n=5)
    assert len(result["output_paths"]) == 5
    for p in result["output_paths"]:
        assert os.path.getsize(p) > 0
    assert result["n"] == 5


def test_cli_final_size_ratio_mismatch_refused(tmp_path):
    script = os.path.join(os.path.dirname(__file__), "..", "skills", "styled-carousel",
                          "scripts", "gpt_image_2.py")
    env = {k: v for k, v in os.environ.items() if k != "OPENAI_API_KEY"}
    r = subprocess.run([sys.executable, script, "--prompt", "x", "--size", "1088x1360",
                        "--output", str(tmp_path / "a.png"), "--final-size", "1080x1080", "--dry-run"],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 2
    assert "--allow-distort" in r.stderr
