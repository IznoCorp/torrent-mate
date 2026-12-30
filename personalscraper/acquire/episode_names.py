"""The episodes a release's name lists: the one reader of them, for what weighs a release and what times it.

Two callers read the same list, each with its own prudence. The size ceiling (``cost_limits.py``) REFUSES RATHER THAN
GUESSES: it stops at a number written without its ``E``. The length check (``show_length.py``) counts what the release
is to hold, and takes it.
"""

from __future__ import annotations

import re
from itertools import takewhile
from typing import Final

#: The episodes a name lists, the first and those written after it: ``S01E05E06``, ``S01E05-E06``, ``S01E01-10``.
#: Never the number a title or a resolution begins with (``S01E05.6.Feet``, ``S01E05-1080p``).
_LISTED: Final = re.compile(
    r"(?<![a-z0-9])s\d{1,3}[-._ ]?e(?P<first>\d{1,4})(?P<rest>(?:[-._ ]{0,3}e\d{1,4}(?![0-9])|-\d{1,3}(?![0-9a-z]))*)",
    re.IGNORECASE,
)


def episodes_listed(release_name: str, *, bare_numbers: bool) -> tuple[int, ...]:
    """Read the episodes a release's name lists, a range written out.

    Args:
        release_name: The release's name.
        bare_numbers: Whether a number written without its ``E`` counts: the ``-06`` of ``S01E05-06``. When not, the
            list stops before it.

    Returns:
        Their numbers, each once, in the order of the name; empty for a name that lists none, a whole season's.
    """
    found = _LISTED.search(release_name)
    if found is None:
        return ()
    written = re.findall(r"([-._ ]*)(e?)(\d+)", found["rest"], re.IGNORECASE)
    counted = takewhile(lambda one: bare_numbers or one[1], written)
    rest = [(separator, int(number)) for separator, _letter, number in counted]
    first = int(found["first"])
    if len(rest) == 1 and "-" in rest[0][0] and rest[0][1] > first:
        return tuple(range(first, rest[0][1] + 1))
    return tuple(dict.fromkeys((first, *(number for _, number in rest))))


__all__ = ["episodes_listed"]
