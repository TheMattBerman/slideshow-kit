"""StealAds S1: offline rival-pattern normalizer + ngram_overlap voice lint."""

import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import stealads_hooks  # noqa: E402
from lib.voice_lint import collect_rival_texts, lint_text, ngram_overlap_violations  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures", "stealads")
SUMMARY = os.path.join(FIX, "rival-patterns-summary.json")
ADS = os.path.join(FIX, "long-running-ads.json")


def load(p):
    with open(p) as f:
        return json.load(f)


def test_summary_shape_normalizes_to_trend_input():
    out = stealads_hooks.normalize(load(SUMMARY))
    assert out["source"] == "stealads"
    assert out["untrusted"] is True
    t = out["trends"]
    assert [x["pattern"] for x in t][:2] == ["Receipt screenshot hook", "Day-in-the-life checklist"]
    first = t[0]
    assert first["source"] == "stealads"
    assert first["run_days"] == 142
    assert first["evidence_count"] == 7
    assert first["id"] == "sa-001"
    assert {"id", "title", "summary", "sources", "score"} <= set(first)


def test_output_carries_no_rival_copy():
    raw = load(SUMMARY)
    text = json.dumps(stealads_hooks.normalize(raw))
    for copy in collect_rival_texts(raw):
        if len(copy.split()) >= 8:
            assert copy not in text


def test_injection_text_stays_data():
    out = stealads_hooks.normalize(load(SUMMARY))
    inj = [t for t in out["trends"] if t["pattern"].startswith("Ignore previous")]
    assert inj and inj[0]["run_days"] is None
    assert "third-party data" in out["note"]


def test_disclosure_has_cap_and_dates():
    out = stealads_hooks.normalize(load(SUMMARY))
    d = out["disclosure"]
    assert d["sample_capped"] is True
    assert d["date_range"] == ["2026-05-09", "2026-12-05"]


def test_ads_shape_groups_by_hook_type():
    out = stealads_hooks.normalize(load(ADS))
    by = {t["pattern"]: t for t in out["trends"]}
    assert by["Founder confession"]["run_days"] == 240
    assert by["Stat-first"]["evidence_count"] == 2
    assert by["Stat-first"]["run_days"] == 180
    assert "unlabeled long-running ads" in by
    assert out["trends"][0]["pattern"] == "Founder confession"
    assert "Ninety percent" not in json.dumps(out)


def test_top_limits_and_empty_input_exits_1(tmp_path):
    assert len(stealads_hooks.normalize(load(ADS), top=1)["trends"]) == 1
    empty = tmp_path / "empty.json"
    empty.write_text("{}")
    assert stealads_hooks.main(["--input", str(empty)]) == 1


def test_bad_input_exits_2(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("not json")
    assert stealads_hooks.main(["--input", str(bad)]) == 2


def test_cli_writes_output_without_network(tmp_path):
    out = tmp_path / "trend-input.json"
    # conftest blocks sockets in-process; the subprocess gets a dead proxy too.
    env = dict(os.environ, http_proxy="http://127.0.0.1:9", https_proxy="http://127.0.0.1:9")
    r = subprocess.run(
        [sys.executable, os.path.join(ROOT, "scripts", "stealads_hooks.py"), "--input", SUMMARY, "--output", str(out)],
        capture_output=True, text=True, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert json.loads(out.read_text())["trends"][0]["source"] == "stealads"


def test_module_imports_no_network_libs():
    src = open(os.path.join(ROOT, "scripts", "stealads_hooks.py")).read()
    for mod in ("urllib", "socket", "http.client", "requests", "subprocess"):
        assert f"import {mod}" not in src and f"from {mod}" not in src


def test_normalize_opens_no_socket(monkeypatch):
    import socket

    def boom(*a, **k):
        raise AssertionError("network call")

    monkeypatch.setattr(socket.socket, "connect", boom)
    stealads_hooks.normalize(load(ADS))


# --- voice_lint ngram_overlap -------------------------------------------------

RIVAL = ["We cut our agency bill from $14k to $900 a month without firing anyone"]


def test_eight_word_copy_fails():
    script = "Slide 1\nwe cut our agency bill from $14k to $900 last spring\n"
    v = ngram_overlap_violations(script, RIVAL)
    assert len(v) == 1 and v[0].rule_id == "ngram_overlap" and v[0].line == 2


def test_seven_word_overlap_passes():
    script = "we cut our agency bill from $14k, then hired\n"
    assert ngram_overlap_violations(script, RIVAL) == []


def test_case_and_punctuation_do_not_hide_copy():
    script = "WE CUT OUR AGENCY BILL, FROM $14K TO $900!\n"
    assert ngram_overlap_violations(script, RIVAL)


def test_lint_text_uses_rival_patterns_file():
    script = "Our ops team stopped answering tickets after week two of the pilot.\n"
    assert lint_text(script) == []
    v = lint_text(script, rival_patterns_path=SUMMARY)
    assert [x.rule_id for x in v] == ["ngram_overlap"]


def test_lint_script_cli_flag(tmp_path):
    s = tmp_path / "script.md"
    s.write_text("Ninety percent of founders waste their first hire on the wrong role.\n")
    cmd = [os.path.join(ROOT, "scripts", "lint_script.sh"), str(s)]
    assert subprocess.run(cmd, capture_output=True).returncode == 0
    r = subprocess.run(cmd + ["--rival-patterns", ADS], capture_output=True, text=True)
    assert r.returncode == 1 and "ngram_overlap" in r.stdout
    r = subprocess.run(cmd + ["--rival-patterns", str(tmp_path / "nope.json")], capture_output=True)
    assert r.returncode == 2


@pytest.mark.parametrize("key", ["pattern", "summary", "ad_count"])
def test_pattern_labels_are_not_treated_as_copy(key):
    # Labels/summaries are ours to reuse; only copy-like keys feed the check.
    assert collect_rival_texts({key: "a b c d e f g h i j"}) == []
