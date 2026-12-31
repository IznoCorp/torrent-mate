"""The episodes a release's name lists, for what weighs a release and what times it.

The name is read by the one reader of episodes (:mod:`personalscraper.episode_names`). A release also lists episodes a
file's name is never taken to cover (``S01E05.E06``, ``S01E05 - E08``): they are read here, after those. Two callers
read the same list, each with its own prudence. The size ceiling (``cost_limits.py``) REFUSES RATHER THAN GUESSES: it
stops at a number written without its ``E``. The length check (``show_length.py``) counts what the release is to hold,
and takes it.
"""

from __future__ import annotations

import re
from typing import Final

from personalscraper.episode_names import episodes_read

#: What the list goes on with, one episode at a time: « .E06 », « - E08 », « -E07 ».
_THEN: Final = re.compile(r"(?P<to>[._ ]{0,2}-)?[-._ ]{0,3}E(?P<number>\d{1,4})(?!\d)", re.IGNORECASE)


def episodes_listed(release_name: str, *, bare_numbers: bool) -> tuple[int, ...]:
    """Read the episodes a release's name lists, a range written out.

    Args:
        release_name: The release's name.
        bare_numbers: Whether a number written without its ``E`` counts: the ``-06`` of ``S01E05-06``. When not, the
            list stops before it.

    Returns:
        Their numbers, each once, in order; empty for a name that lists none, a whole season's.
    """
    read = episodes_read(release_name)
    if read is None:
        return ()
    if not bare_numbers and read.bare_from is not None:
        return tuple(number for number in read.numbers if number <= read.bare_from)
    numbers, at = set(read.numbers), read.end
    while (then := _THEN.match(release_name, at)) is not None:
        number, last = int(then["number"]), max(numbers)
        numbers.update(range(last + 1, number + 1) if then["to"] and number > last else (number,))
        at = then.end()
    return tuple(sorted(numbers))


__all__ = ["episodes_listed"]
