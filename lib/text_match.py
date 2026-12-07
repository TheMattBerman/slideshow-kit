"""Pure text comparison for rendered-slide QA.

The vision model only transcribes; this module decides whether the rendered
words match the script. Nothing here touches the network.

normalize(): NFKC, case-fold, unify curly quotes and dashes, strip punctuation
except `$ % # @ . /` when they sit inside a token, collapse whitespace.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from typing import List, NamedTuple, Optional, Sequence

_QUOTES = {
    "‘": "'", "’": "'", "‚": "'", "‛": "'", "′": "'",
    "“": '"', "”": '"', "„": '"', "‟": '"', "″": '"',
    "«": '"', "»": '"',
}
_DASHES = "‐‑‒–—―−﹘﹣－"
# Characters kept when they are inside a token (e.g. $5, 50%, #1, @me, 2.5, 1/7).
_INNER_KEEP = set("$%#@./")

# Default allowance: thread-indicator tokens such as 1/7 or (1/7).
THREAD_INDICATOR_RE = re.compile(r"^\d{1,2}/\d{1,2}$")


def _normalize_token(tok: str) -> str:
    chars = [c for c in tok if c.isalnum() or c in _INNER_KEEP]
    # Strip kept symbols from the right edge when they are not followed by
    # anything (a trailing period/slash is punctuation, not part of the word).
    # `%` stays because "50%" is a token.
    while chars and chars[-1] in ".#@$/":
        chars.pop()
    while chars and chars[0] in "./%":
        chars.pop(0)
    return "".join(chars)


def normalize_tokens(text: str) -> List[str]:
    text = unicodedata.normalize("NFKC", text or "")
    for src, dst in _QUOTES.items():
        text = text.replace(src, dst)
    for d in _DASHES:
        text = text.replace(d, "-")
    text = text.casefold()
    # Dashes and other separators split words; apostrophes join them.
    text = text.replace("'", "")
    text = re.sub(r"[-_…]+", " ", text)
    out = []
    for raw in text.split():
        tok = _normalize_token(raw)
        if tok:
            out.append(tok)
    return out


def normalize(text: str) -> str:
    return " ".join(normalize_tokens(text))


class MatchResult(NamedTuple):
    exact: bool
    missing_words: List[str]
    extra_words: List[str]
    allowed_extras: List[str]
    char_ratio: float
    expected: str
    transcribed: str


def compare(
    expected_text: str,
    transcribed_text: str,
    *,
    allow_thread_indicator: bool = False,
    extra_allowed: Optional[Sequence[str]] = None,
) -> MatchResult:
    """Require the exact expected word sequence. Extras are tolerated only when
    they are thread-indicator tokens (when allowed) or listed in extra_allowed."""
    expected = normalize_tokens(expected_text)
    seen = normalize_tokens(transcribed_text)
    allowed_set = {normalize(t) for t in (extra_allowed or []) if normalize(t)}

    def is_allowed(tok: str) -> bool:
        return bool((allow_thread_indicator and THREAD_INDICATOR_RE.match(tok)) or tok in allowed_set)

    # Align first, then forgive only *inserted* allowed tokens, so a script
    # word that happens to look like an indicator (e.g. "24/7") still counts.
    missing: List[str] = []
    extra: List[str] = []
    allowed: List[str] = []
    dropped = set()
    matcher = difflib.SequenceMatcher(a=expected, b=seen, autojunk=False)
    for op, a0, a1, b0, b1 in matcher.get_opcodes():
        if op in ("replace", "delete"):
            missing.extend(expected[a0:a1])
        if op in ("replace", "insert"):
            for j in range(b0, b1):
                if is_allowed(seen[j]):
                    allowed.append(seen[j])
                    dropped.add(j)
                else:
                    extra.append(seen[j])

    kept = [tok for j, tok in enumerate(seen) if j not in dropped]
    exp_s, kept_s = " ".join(expected), " ".join(kept)
    ratio = difflib.SequenceMatcher(a=exp_s, b=kept_s, autojunk=False).ratio() if (exp_s or kept_s) else 1.0
    return MatchResult(
        exact=not missing and not extra,
        missing_words=missing,
        extra_words=extra,
        allowed_extras=allowed,
        char_ratio=round(ratio, 4),
        expected=exp_s,
        transcribed=kept_s,
    )
