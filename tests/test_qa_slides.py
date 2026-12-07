"""Text-render QA: payload shape, Python-side verdict, rerolls, budget."""

import json
import os
import re
import sys

import pytest

TESTS = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(TESTS)
sys.path.insert(0, TESTS)
sys.path.insert(0, os.path.join(KIT, "skills", "styled-carousel", "scripts"))
sys.path.insert(0, KIT)

import generate_styled_carousel as gsc  # type: ignore[reportMissingImports]  # noqa: E402
import openai_images  # type: ignore[reportMissingImports]  # noqa: E402
import qa_slides  # type: ignore[reportMissingImports]  # noqa: E402
import script_parser  # type: ignore[reportMissingImports]  # noqa: E402
from test_generate_live_gate import SCRIPT, ImageAPI, run, solid_png  # noqa: E402
from test_generate_styled_carousel import setup_brand  # noqa: E402

PERFECT = {k: 100 for k in qa_slides.SCORE_KEYS}
SLIDES = script_parser.parse_script(SCRIPT).slides


def model_says(text, scores=None, issues=None):
    return {"transcribed_text": text, "scores": dict(scores or PERFECT),
            "issues": list(issues or []), "summary": "looks great"}


def _objects(schema):
    if isinstance(schema, dict):
        if schema.get("type") == "object":
            yield schema
        for v in schema.values():
            yield from _objects(v)
    elif isinstance(schema, list):
        for v in schema:
            yield from _objects(v)


# --- payload -------------------------------------------------------------


def test_payload_is_strict_json_schema_with_original_detail(tmp_path):
    img = tmp_path / "s.png"
    img.write_bytes(solid_png(16, 16))
    payload = qa_slides.build_payload(str(img))
    assert payload["model"] == "gpt-5.6"
    assert payload["reasoning"] == {"effort": "low"}
    fmt = payload["text"]["format"]
    assert fmt["type"] == "json_schema"
    assert fmt["name"] == "carousel_slide_qa"
    assert fmt["strict"] is True
    for obj in _objects(fmt["schema"]):
        assert obj["additionalProperties"] is False
        assert sorted(obj["required"]) == sorted(obj["properties"])
    content = payload["input"][0]["content"]
    image_part = [c for c in content if c["type"] == "input_image"][0]
    assert image_part["detail"] == "original"
    assert image_part["image_url"].startswith("data:image/png;base64,")


def test_payload_does_not_leak_the_answer_key(tmp_path):
    img = tmp_path / "s.png"
    img.write_bytes(solid_png(16, 16))
    payload = json.dumps(qa_slides.build_payload(str(img)))
    for slide in SLIDES:
        assert slide.body[:30] not in payload


def test_call_vision_posts_to_responses(tmp_path, monkeypatch):
    img = tmp_path / "s.png"
    img.write_bytes(solid_png(16, 16))
    seen = {}

    class R:
        def __init__(self, body):
            self.body = body

        def read(self):
            return json.dumps(self.body).encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake(req, timeout=None):
        seen["url"] = req.full_url
        return R({"output_text": json.dumps(model_says("hi")), "usage": {"input_tokens": 5}})

    monkeypatch.setattr(qa_slides, "urlopen", fake)
    out = qa_slides.call_vision(str(img), api_key="sk-test")
    assert seen["url"] == "https://api.openai.com/v1/responses"
    assert out["transcribed_text"] == "hi"
    assert out["_usage"] == {"input_tokens": 5}


# --- verdict in Python -----------------------------------------------------


def test_missing_word_fails_even_with_perfect_scores():
    v = qa_slides.evaluate("I wake up with an edge.", model_says("I wake up with edge."))
    assert v["verdict"] == "fail"
    assert v["missing_words"] == ["an"]


def test_model_cannot_override_verdict():
    resp = model_says("totally different words")
    resp["pass"] = True  # ignored even if a model sneaks it in
    assert qa_slides.evaluate("expected words here", resp)["verdict"] == "fail"


def test_score_floors_enforced():
    scores = dict(PERFECT, text_in_frame=89)
    v = qa_slides.evaluate("abc", model_says("abc", scores))
    assert v["verdict"] == "fail"
    assert any("text_in_frame 89 < 90" in r for r in v["reasons"])
    assert qa_slides.evaluate("abc", model_says("abc"))["verdict"] == "pass"


def test_malformed_response_is_error():
    assert qa_slides.evaluate("abc", {"scores": "nope"})["verdict"] == "error"


def test_qa_floors_overridable_in_style_yaml(tmp_path):
    (tmp_path / "style.yaml").write_text("qa_floors:\n  legibility: 60\n")
    floors = qa_slides.load_floors(str(tmp_path))
    assert floors["legibility"] == 60
    assert floors["text_in_frame"] == 90
    (tmp_path / "style.yaml").write_text("qa_floors:\n  vibes: 60\n")
    with pytest.raises(ValueError):
        qa_slides.load_floors(str(tmp_path))


def test_fix_block_mentions_missing_words_and_issues():
    v = qa_slides.evaluate("save this for later", model_says("save this for", issues=["bottom line clipped"]))
    block = qa_slides.fix_block(v)
    assert "later" in block and "bottom line clipped" in block


# --- integrated rerolls ------------------------------------------------------


@pytest.fixture
def brand(tmp_path):
    root = tmp_path / "brands"
    setup_brand(str(root))
    return root


class Vision:
    """Fake qa_slides.call_vision: slide 1 fails first, then passes."""

    def __init__(self, always_fail_first=False):
        self.calls = []
        self.always_fail_first = always_fail_first

    def __call__(self, path, **kwargs):
        self.calls.append(os.path.basename(path))
        n = int(re.search(r"slide-(\d+)", path).group(1))
        text = SLIDES[n - 1].body
        if n == 1 and (self.always_fail_first or self.calls.count(os.path.basename(path)) == 1):
            return model_says(" ".join(text.split()[:-1]))  # drop the last word
        return model_says(text)


def test_failing_slide_rerolled_once_on_sunburst(brand, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    api = ImageAPI()
    monkeypatch.setattr(openai_images, "urlopen", api)
    vision = Vision()
    monkeypatch.setattr(qa_slides, "call_vision", vision)
    out = tmp_path / "out"
    n = len(SLIDES)
    assert run(brand, out, "--live", "--yes", "--max-images", str(2 * n)) == 0

    assert len(api.bodies) == n + 1
    reroll = api.bodies[1]  # slide 1 is rerolled right after its first render
    assert reroll["model"] == "gpt-image-2.6-sunburst"
    assert reroll["complexity"] == "high"
    assert "# Fix (previous render failed text QA)" in reroll.get("prompt", "") or reroll.get("multipart")
    assert all(b["model"] == "gpt-image-2.6-flare" for i, b in enumerate(api.bodies) if i != 1)

    rejected = out / "social_native-slide-01-1080x1350.rejected-1.png"
    assert rejected.exists()
    doc = json.loads((out / "qa-results.json").read_text())
    assert qa_slides.validate_results(doc) == []
    assert doc["status"] == "pass"
    first = doc["images"][0]
    assert first["attempts"] == 2
    assert first["model"] == "gpt-image-2.6-sunburst"
    assert first["rejected"] == [rejected.name]
    log = json.loads((out / "output-log.json").read_text())
    assert log["qa_status"] == "pass"
    assert log["images_generated"] == n + 1


def test_still_failing_slide_exits_nonzero(brand, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    api = ImageAPI()
    monkeypatch.setattr(openai_images, "urlopen", api)
    monkeypatch.setattr(qa_slides, "call_vision", Vision(always_fail_first=True))
    out = tmp_path / "out"
    n = len(SLIDES)
    assert run(brand, out, "--live", "--yes", "--max-images", str(3 * n), "--max-rerolls", "1") == 1
    assert len(api.bodies) == n + 1  # exactly one reroll, per --max-rerolls
    doc = json.loads((out / "qa-results.json").read_text())
    assert qa_slides.validate_results(doc) == []
    assert doc["status"] == "fail"
    assert doc["images"][0]["verdict"] == "fail"
    assert "[QA-FAIL]" in capsys.readouterr().err
    log = json.loads((out / "output-log.json").read_text())
    assert log["qa_status"] == "fail"
    assert log["slides_ok"] == n - 1


def test_default_max_images_leaves_no_reroll_budget(brand, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    api = ImageAPI()
    monkeypatch.setattr(openai_images, "urlopen", api)
    monkeypatch.setattr(qa_slides, "call_vision", Vision())
    out = tmp_path / "out"
    assert run(brand, out, "--live", "--yes") == 1
    assert len(api.bodies) == len(SLIDES)  # cap honored: no reroll
    assert "rerolls disabled by the --max-images cap" in capsys.readouterr().err


def test_explicit_model_is_kept_on_reroll(brand, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    api = ImageAPI()
    monkeypatch.setattr(openai_images, "urlopen", api)
    monkeypatch.setattr(qa_slides, "call_vision", Vision())
    n = len(SLIDES)
    assert run(brand, tmp_path / "out", "--live", "--yes", "--model", "gpt-image-custom",
               "--max-images", str(2 * n)) == 0
    assert {b["model"] for b in api.bodies} == {"gpt-image-custom"}
    assert api.bodies[1]["complexity"] == "high"


def test_qa_skipped_in_dry_run_and_codex_native(brand, tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("QA must not run")

    monkeypatch.setattr(qa_slides, "call_vision", boom)
    out = tmp_path / "dry"
    assert run(brand, out, "--dry-run") == 0
    assert json.loads((out / "output-log.json").read_text())["qa_status"] == "skipped"
    out2 = tmp_path / "codex"
    assert run(brand, out2, "--provider", "codex-native") == 0
    log = json.loads((out2 / "output-log.json").read_text())
    assert log["qa_status"] == "skipped"
    assert not (out2 / "qa-results.json").exists()


def test_standalone_run_qa_after_codex_native(brand, tmp_path, monkeypatch):
    out = tmp_path / "codex"
    assert run(brand, out, "--provider", "codex-native") == 0
    manifest = json.loads((out / "native-generation-requests.json").read_text())
    for req in manifest["requests"]:  # pretend Codex rendered them
        with open(req["output_path"], "wb") as f:
            f.write(solid_png(16, 16))
    vision = Vision()
    doc = qa_slides.run_dir_qa(str(out), api_key="sk-test", vision=vision)
    assert qa_slides.validate_results(doc) == []
    assert doc["status"] == "fail"  # slide 1 fails, standalone mode never rerolls
    assert len(vision.calls) == len(manifest["requests"])
    assert json.loads((out / "output-log.json").read_text())["qa_status"] == "fail"


def test_standalone_cli_without_live_spends_nothing(brand, tmp_path, monkeypatch, capsys):
    out = tmp_path / "codex"
    assert run(brand, out, "--provider", "codex-native") == 0
    monkeypatch.setattr(qa_slides, "call_vision", lambda *a, **k: (_ for _ in ()).throw(AssertionError()))
    assert qa_slides.main(["--run", str(out)]) == 0
    assert "dry-run" in capsys.readouterr().out
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    assert qa_slides.main(["--run", str(out), "--live"]) == 1  # non-TTY without --yes
