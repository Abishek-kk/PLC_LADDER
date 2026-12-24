"""Text preprocessing: normalize, clean, and split instructions."""

from __future__ import annotations

import re


_CONTRACTIONS = {
    "don't": "do not", "doesn't": "does not", "won't": "will not",
    "can't": "cannot", "shouldn't": "should not", "wouldn't": "would not",
    "isn't": "is not", "aren't": "are not", "wasn't": "was not",
    "weren't": "were not", "it's": "it is", "that's": "that is",
    "i'm": "i am", "we're": "we are", "they're": "they are",
    "i'd": "i would", "we'd": "we would", "i'll": "i will",
}

_TECH_NORMALIZATIONS = {
    r"\be[\s-]?stop\b": "emergency stop",
    r"\bpb\b": "push button",
    r"\bls\b": "limit switch",
    r"\bno\s+contact\b": "normally open contact",
    r"\bnc\s+contact\b": "normally closed contact",
    r"\bn\.o\.": "normally open",
    r"\bn\.c\.": "normally closed",
    r"\bvfd\b": "variable frequency drive",
    r"\bplc\b": "plc",
}


def preprocess(text: str) -> list[str]:
    """Return a list of normalized instruction sentences."""
    text = text.lower().strip()

    for contraction, expansion in _CONTRACTIONS.items():
        text = text.replace(contraction, expansion)

    for pattern, replacement in _TECH_NORMALIZATIONS.items():
        text = re.sub(pattern, replacement, text)

    text = re.sub(r"[""\"']", "", text)
    text = re.sub(r"\s+", " ", text)

    sentences = _split_sentences(text)
    sentences = [s.strip().rstrip(".").strip() for s in sentences if s.strip()]
    sentences = [s for s in sentences if len(s) > 2]

    return sentences


def _split_sentences(text: str) -> list[str]:
    """Split text into sentences on period, semicolon, or newline."""
    protected = re.sub(r"(\d)\.(\d)", r"\1DECIMALDOT\2", text)
    parts = re.split(r"[.;!\n]+", protected)
    result = []
    for part in parts:
        part = part.replace("DECIMALDOT", ".")
        sub = re.split(r",\s*(?:and\s+)?(?=(?:then|also|next|after that|finally|first|second|third)\b)", part)
        result.extend(sub)
    return result
