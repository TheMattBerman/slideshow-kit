"""lib/text_match.py: normalization and exact word-sequence matching."""

import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from lib.text_match import compare, normalize  # noqa: E402


@pytest.mark.parametrize("raw,expected", [
    ("Hello, World!", "hello world"),
    ("“Quoted” ‘text’", "quoted text"),
    ("it’s it's", "its its"),
    ("self—serve - fast–track", "self serve fast track"),
    ("$5 for 50% off #1 @matt", "$5 for 50% off #1 @matt"),
    ("v2.5 ships.", "v2.5 ships"),
    ("1. First item", "1 first item"),
    ("  lots   of\n\nspace  ", "lots of space"),
    ("Ｆｕｌｌｗｉｄｔｈ", "fullwidth"),  # NFKC
    ("STRASSE straße", "strasse strasse"),  # casefold
    ("**bold** _under_", "bold under"),
    ("and/or 3/7", "and/or 3/7"),
])
def test_normalize_table(raw, expected):
    assert normalize(raw) == expected


def test_exact_match_ignores_case_and_punctuation():
    r = compare("I wake up with an edge.", "i wake up with an edge")
    assert r.exact and r.missing_words == [] and r.extra_words == []
    assert r.char_ratio == 1.0


def test_missing_word_is_reported():
    r = compare("I wake up with an edge.", "I wake up with edge.")
    assert not r.exact
    assert r.missing_words == ["an"]
    assert r.extra_words == []
    assert r.char_ratio < 1.0


def test_extra_and_misspelled_words_reported():
    r = compare("save this for later", "save this for laterr today")
    assert not r.exact
    assert r.missing_words == ["later"]
    assert r.extra_words == ["laterr", "today"]


def test_thread_indicator_allowed_only_when_enabled():
    assert not compare("hook line here", "1/7 hook line here").exact
    r = compare("hook line here", "1/7 hook line here", allow_thread_indicator=True)
    assert r.exact
    assert r.allowed_extras == ["1/7"]


def test_word_order_matters():
    assert not compare("one two three", "three two one").exact


def test_script_word_that_looks_like_indicator_is_still_required():
    r = compare("build your 24/7 team", "build your team", allow_thread_indicator=True)
    assert not r.exact and r.missing_words == ["24/7"]
    assert compare("build your 24/7 team", "build your 24/7 team 6/6", allow_thread_indicator=True).exact
