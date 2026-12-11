"""The configuration models' field descriptions are developer text, in English."""

from __future__ import annotations

import re
from pathlib import Path

_MODELS = Path(__file__).resolve().parents[2] / "personalscraper" / "conf" / "models"

# An accented letter inside a description's string is French left in.
_DESCRIPTION = re.compile(r"description=\(?\s*((?:\"(?:[^\"\\]|\\.)*\"\s*)+)", re.DOTALL)
# The accented letters French uses, written as escapes: this file holds no French.
_FRENCH = re.compile(r"[\u00e0\u00e2\u00e7\u00e9\u00e8\u00ea\u00eb\u00ee\u00ef\u00f4\u00fb\u00f9]")


def test_no_field_description_is_french() -> None:
    """Every ``description=`` of ``conf/models`` is written in English."""
    found = [
        f"{path.name}: {text.strip()}"
        for path in sorted(_MODELS.glob("*.py"))
        for text in _DESCRIPTION.findall(path.read_text(encoding="utf-8"))
        if _FRENCH.search(text)
    ]
    assert not found, "\n".join(found)
