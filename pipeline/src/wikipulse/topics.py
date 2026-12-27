"""Interpretable subject facets. Do not pass current descriptions to historical fits."""

import json
import re
from functools import lru_cache
from pathlib import Path

# Prefer the page's description to incidental names in a work's title.
_TERMS: dict[str, str] = json.loads(Path(__file__).with_name("subjects.json").read_text("utf-8"))
_MATCHERS = [
    (name, re.compile(rf"\b(?:{terms})\b", re.IGNORECASE)) for name, terms in _TERMS.items()
]


@lru_cache(maxsize=20000)
def topic(title: str, description: str = "") -> str:
    """Return a primary browsing category; unknown is preferable to a guessed profession."""
    for text in (description, title.replace("_", " ")):
        if text:
            for name, matcher in _MATCHERS:
                if matcher.search(text):
                    return name
    return "Other"
