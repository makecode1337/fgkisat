"""Text helpers shared by the Metrix API code.

Parsers never invent values: anything not found is returned as None and, where useful,
a warning string is added so the UI can show "ei tiedossa".
"""

from __future__ import annotations

import html
import re

SERIES_SEPARATOR = " → "  # Metrix uses "&rarr;" between parent and child names


class ParseError(ValueError):
    pass


def clean_text(s: str | None) -> str:
    """Decode HTML entities (Metrix sends "&rarr;", "&amp;") and collapse whitespace."""
    if s is None:
        return ""
    s = html.unescape(str(s))
    return re.sub(r"\s+", " ", s).strip()


def split_series_name(name: str) -> tuple[str | None, str]:
    """'Parent → Child' -> ('Parent', 'Child'); plain names -> (None, name)."""
    if SERIES_SEPARATOR in name:
        parent, child = name.split(SERIES_SEPARATOR, 1)
        return parent.strip(), child.strip()
    return None, name
