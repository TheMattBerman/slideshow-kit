"""v0.9.0 render path: sizes, spend gate, output-log contract, director.

Everything runs in-process against generate_styled_carousel.main() with the
network mocked (conftest blocks real sockets)."""

import json
import os
import re
import struct
import sys
import zlib

import pytest

TESTS = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(TESTS)
sys.path.insert(0, TESTS)
sys.path.insert(0, os.path.join(KIT, "skills", "styled-carousel", "scripts"))
sys.path.insert(0, KIT)

import generate_styled_carousel as gsc  # type: ignore[reportMissingImports]  # noqa: E402
import openai_images  # type: ignore[reportMissingImports]  # noqa: E402
from test_generate_styled_carousel import setup_brand, write_style  # noqa: E402

SCRIPT = os.path.join(KIT, "examples", "test-script.md")


def solid_png(w, h):
    raw = (b"\x00" + b"\xf0\xf0\xf0" * w) * h

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


class ImageAPI:
    """Fake urlopen for openai_images: records request bodies."""

    def __init__(self):
        self.bodies = []

    def __call__(self, req, timeout=None, context=None):
        import base64
        data = req.data
        if data[:1] == b"{":
            body = json.loads(data)
        else:  # multipart
            body = {"multipart": True,
                    "model": re.search(rb'name="model"\r\n\r\n([^\r]+)', data).group(1).decode(),
                    "size": re.search(rb'name="size"\r\n\r\n([^\r]+)', data).group(1).decode()}
            m = re.search(rb'name="complexity"\r\n\r\n([^\r]+)', data)
            if m:
                body["complexity"] = m.group(1).decode()
        self.bodies.append(body)
        w, h = (int(x) for x in body["size"].split("x"))
        payload = {"data": [{"b64_json": base64.b64encode(solid_png(w, h)).decode()}],
                   "usage": {"output_tokens": 100, "total_tokens": 150}}

        class R:
            def read(self_inner):
                return json.dumps(payload).encode()

            def __enter__(self_inner):
                return self_inner

            def __exit__(self_inner, *a):
                return False

        return R()


@pytest.fixture
def brand(tmp_path):
    root = tmp_path / "brands"
    setup_brand(str(root))
    return root


def run(brand_root, out, *extra):
    return gsc.main(["--brand", "testbrand", "--script", SCRIPT, "--output", str(out),
                     "--brands-root", str(brand_root), "--no-format-check", *extra])


def test_default_style_is_4x5_native_1088x1360_delivered_1080x1350(brand, tmp_path):
    out = tmp_path / "out"
    assert run(brand, out, "--dry-run") == 0
    log = json.loads((out / "output-log.json").read_text())
    assert log["sizes"] == ["1088x1360"]
    assert log["delivered_sizes"] == ["1080x1350"]
    assert log["model"] == "gpt-image-2.6-flare"
    assert log["tier"] == "standard"
    assert log["quality"] == "high"
    assert all(r["status"] == "dry_run" for r in log["slide_results"])
    assert log["images_ok"] == 0 and log["images_planned"] == len(log["slide_results"])
    assert log["qa_status"] == "skipped"
    assert not (out / "qa-results.json").exists()
    first = log["slide_results"][0]
    assert first["output_path"].endswith("social_native-slide-01-1080x1350.png")
    prompt_txt = (out / "social_native-slide-01-1080x1350.prompt.txt").read_text()
    assert "size: 1088x1360" in prompt_txt
    assert "model: gpt-image-2.6-flare" in prompt_txt
    prompts = json.loads((out / "prompts.json").read_text())
    assert prompts["slide-01"]["text"]
    assert "central 3:4 area" in prompts["slide-01"]["prompt"]


def test_ratio_table_9x16_is_exact():
    spec = gsc.size_spec("9:16")
    assert spec == gsc.SizeSpec("1152x2048", "1080x1920", "9:16")
    assert 1152 / 2048 == 1080 / 1920 == 9 / 16
    assert gsc.size_spec("1080x1350") == gsc.SizeSpec("1088x1360", "1080x1350", "4:5")
    assert gsc.size_spec("1088x1360").delivered == "1080x1350"


def test_invalid_sizes_exit_2_before_anything(brand, tmp_path):
    out = tmp_path / "out"
    assert run(brand, out, "--sizes", "1080x1351", "--live", "--yes") == 2
    assert not out.exists()


def test_without_live_no_network_even_with_key(brand, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    api = ImageAPI()
    monkeypatch.setattr(openai_images, "urlopen", api)
    out = tmp_path / "out"
    assert run(brand, out, "--provider", "api") == 0
    assert api.bodies == []
    log = json.loads((out / "output-log.json").read_text())
    assert log["generation_provider"] == "dry-run"
    assert {r["status"] for r in log["slide_results"]} == {"dry_run"}


def test_live_non_tty_without_yes_refuses_before_any_call(brand, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    api = ImageAPI()
    monkeypatch.setattr(openai_images, "urlopen", api)
    assert run(brand, tmp_path / "out", "--provider", "api", "--live") != 0
    assert api.bodies == []
    assert "--yes" in capsys.readouterr().err


def test_live_without_key_refuses(brand, tmp_path, monkeypatch):
    api = ImageAPI()
    monkeypatch.setattr(openai_images, "urlopen", api)
    assert run(brand, tmp_path / "out", "--provider", "api", "--live", "--yes") == 1
    assert api.bodies == []


def test_max_images_below_plan_aborts_before_first_call(brand, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    api = ImageAPI()
    monkeypatch.setattr(openai_images, "urlopen", api)
    assert run(brand, tmp_path / "out", "--live", "--yes", "--max-images", "2") == 1
    assert api.bodies == []
    assert "exceed --max-images" in capsys.readouterr().err


def test_confirm_spend_is_deprecated_alias(brand, tmp_path, monkeypatch, capsys):
    api = ImageAPI()
    monkeypatch.setattr(openai_images, "urlopen", api)
    assert run(brand, tmp_path / "out", "--confirm-spend", "--yes") == 1  # no key
    err = capsys.readouterr().err
    assert "deprecated" in err and "OPENAI_API_KEY" in err


def test_live_output_log_records_model_tier_quality_usage(brand, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    api = ImageAPI()
    monkeypatch.setattr(openai_images, "urlopen", api)
    out = tmp_path / "out"
    assert run(brand, out, "--live", "--yes", "--no-qa", "--complexity", "medium") == 0
    err = capsys.readouterr().err
    assert "[PREFLIGHT] planned images" in err and "estimate; token-priced" in err
    log = json.loads((out / "output-log.json").read_text())
    assert log["model"] == "gpt-image-2.6-flare"
    assert log["images_ok"] == log["images_planned"] == len(api.bodies)
    assert log["slides_ok"] == log["slides"]
    entry = log["slide_results"][0]
    assert entry["status"] == "ok"
    assert entry["model"] == "gpt-image-2.6-flare"
    assert entry["tier"] == "standard"
    assert entry["quality"] == "high"
    assert entry["complexity"] == "medium"
    assert entry["usage"] == {"output_tokens": 100, "total_tokens": 150}
    assert entry["native_size"] == "1088x1360" and entry["delivered_size"] == "1080x1350"
    assert entry["duration_s"] is not None
    assert api.bodies[0]["size"] == "1088x1360"
    assert api.bodies[0]["complexity"] == "medium"
    assert log["qa_status"] == "skipped"


def test_delivered_png_is_resized_when_pillow_present(brand, tmp_path, monkeypatch):
    pil = pytest.importorskip("PIL.Image")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr(openai_images, "urlopen", ImageAPI())
    out = tmp_path / "out"
    assert run(brand, out, "--live", "--yes", "--no-qa") == 0
    with pil.open(out / "social_native-slide-01-1080x1350.png") as img:
        assert img.size == (1080, 1350)
    log = json.loads((out / "output-log.json").read_text())
    assert log["slide_results"][0]["postprocess"] == "resize:lanczos"


def test_delivery_without_pillow_keeps_native(monkeypatch, tmp_path):
    import builtins
    real_import = builtins.__import__

    def no_pil(name, *a, **k):
        if name == "PIL" or name.startswith("PIL."):
            raise ImportError("no PIL")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", no_pil)
    p = tmp_path / "x.png"
    p.write_bytes(solid_png(32, 32))
    assert openai_images.resize_to(str(p), "16x16") == "none:pillow_unavailable"


# --- character-driven styles -------------------------------------------------

CANDID = """---
name: iphone_candid
extends: brand
aspect_ratio: "4:5"
image_treatment: "iphone_candid"
---

# Style: iPhone Candid
"""


def _fake_director(captured, n=None):
    from lib.visual_director import SceneBrief, SceneDirection

    def fake(parsed_slides, **kwargs):
        captured.update(kwargs)
        captured["calls"] = captured.get("calls", 0) + 1
        return SceneDirection(
            slides=[SceneBrief(role=s[0], scene_brief=f"scene {i}", tone="calm")
                    for i, s in enumerate(parsed_slides)],
            source="renderer_fallback")
    return fake


def test_director_reads_visual_system_md(brand, tmp_path, monkeypatch):
    write_style(str(brand / "testbrand"), "iphone_candid", CANDID)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr(openai_images, "urlopen", ImageAPI())
    captured = {}
    monkeypatch.setattr(gsc, "direct_scenes", _fake_director(captured))
    out = tmp_path / "out"
    assert run(brand, out, "--style", "iphone_candid", "--live", "--yes", "--no-qa") == 0
    assert captured["calls"] == 1
    assert "Primary accent" in captured["brand_design"]  # from visual-system.md
    assert captured["model"] == "gpt-5.6"
    log = json.loads((out / "output-log.json").read_text())
    assert log["visual_director_used"] is True


def test_director_not_called_without_live(brand, tmp_path, monkeypatch):
    write_style(str(brand / "testbrand"), "iphone_candid", CANDID)
    captured = {}
    monkeypatch.setattr(gsc, "direct_scenes", _fake_director(captured))
    assert run(brand, tmp_path / "out", "--style", "iphone_candid") == 0
    assert "calls" not in captured


def test_stale_scene_direction_is_regenerated(brand, tmp_path, monkeypatch, capsys):
    write_style(str(brand / "testbrand"), "iphone_candid", CANDID)
    out = tmp_path / "out"
    out.mkdir()
    (out / "scene-direction.md").write_text(
        "# Scene direction (source: stage_3)\n\n"
        "## Slide 1 (HOOK)\n**Tone:** calm\n**Scene:** old one\n\n"
        "## Slide 2 (CTA)\n**Tone:** calm\n**Scene:** old two\n")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr(openai_images, "urlopen", ImageAPI())
    captured = {}
    monkeypatch.setattr(gsc, "direct_scenes", _fake_director(captured))
    assert run(brand, out, "--style", "iphone_candid", "--live", "--yes", "--no-qa") == 0
    assert "scene-direction.md stale" in capsys.readouterr().err
    assert captured["calls"] == 1
    assert "old one" not in (out / "scene-direction.md").read_text()


def test_matching_scene_direction_cache_is_reused(brand, tmp_path, monkeypatch):
    from lib.visual_director import SceneBrief, SceneDirection, scene_direction_to_markdown
    import script_parser  # type: ignore[reportMissingImports]
    write_style(str(brand / "testbrand"), "iphone_candid", CANDID)
    roles = [s.slot_role for s in script_parser.parse_script(SCRIPT).slides]
    out = tmp_path / "out"
    out.mkdir()
    (out / "scene-direction.md").write_text(scene_direction_to_markdown(SceneDirection(
        slides=[SceneBrief(r, f"cached {i}", "calm") for i, r in enumerate(roles)], source="stage_3")))
    captured = {}
    monkeypatch.setattr(gsc, "direct_scenes", _fake_director(captured))
    assert run(brand, out, "--style", "iphone_candid") == 0
    assert "calls" not in captured
    prompts = json.loads((out / "prompts.json").read_text())
    assert "cached 0" in prompts["slide-01"]["prompt"]


def test_iphone_candid_prompt_has_no_man_or_beard_by_default():
    out = gsc.compose_prompt({"image_treatment": "iphone_candid"}, "", "HOOK", "hello there",
                             0, 3, ratio="4:5")
    assert not re.search(r"\bman\b", out, re.I)
    assert "beard" not in out.lower()
    assert "the same person shown in the reference images" in out
    assert "Vertical 4:5 aspect ratio." in out
    assert "9:16" not in out


def test_iphone_candid_prompt_uses_character_file(tmp_path):
    md = open(os.path.join(KIT, "examples", "test-snc-character.md")).read()
    md = md.replace("Facial hair state: clean-shaven", "Facial hair state: full beard")
    subject, traits = gsc.character_framing(md)
    out = gsc.compose_prompt({"image_treatment": "iphone_candid"}, "", "HOOK", "hi", 0, 3,
                             ratio="9:16", subject=subject, traits=traits)
    assert "(the operator)" in out
    assert "full beard" in out
    assert "Vertical 9:16 aspect ratio." in out


def test_slide_text_with_template_slots_is_not_expanded():
    out = gsc.compose_prompt({"image_treatment": "iphone_candid"}, "", "HOOK",
                             "literal {visual} and {subject}", 0, 1)
    assert '"literal {visual} and {subject}"' in out
