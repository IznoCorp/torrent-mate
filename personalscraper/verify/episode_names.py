"""The one episode-name pattern verify reads, for the pipeline gate and the library checks alike.

Verify gates what dispatch files, so it accepts exactly the episode names dispatch reads
(:func:`personalscraper.episode_names.episodes_read`) and refuses the others:

- the season has two digits or four (``S01``, the year-numbered ``S1946``);
- the episode has two to four digits (``E05``, ``E148``, ``E1015``, the zero-padded ``E024``): dispatch reads
  four at most, and a longer number as no episode;
- a range is the scraper's ``-Ezz`` (``S02E01-E151``) or a bare ``-zz`` (``S01E101-102``), and it is accepted when
  that one reader reads it whole.

This module judges the FORM a filed name has; what the name says is read by :mod:`personalscraper.episode_names`.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from personalscraper.episode_names import episode_span

if TYPE_CHECKING:
    from pathlib import Path

# A season of two digits, or four for a show whose provider numbers its seasons by year.
_SEASON = r"(?:\d{2}|\d{4})"
# An episode of two to four digits: dispatch reads four at most.
_EPISODE = r"\d{2,4}"

#: A whole episode file name: ``SxxExx`` (or a year season, an episode past 99), an optional range,
#: an optional `` - Title`` (the title-less ``SxxExx.ext`` is the scraper's fallback), an extension.
EPISODE_FILE_RE: re.Pattern[str] = re.compile(rf"^S{_SEASON}E{_EPISODE}(?:-E?(?P<end>{_EPISODE}))?(?: - .+)?\.\w+$")

#: The head of an episode NFO's name, as the former ``S??E??*.nfo`` glob read it, with the year season.
EPISODE_NFO_PREFIX_RE: re.Pattern[str] = re.compile(rf"^S{_SEASON}E\d{{2}}")


def is_episode_file_name(name: str) -> bool:
    """Tell whether a file name is a renamed episode verify lets dispatch file.

    Args:
        name: The file's name, extension included.

    Returns:
        True when the name matches :data:`EPISODE_FILE_RE` and its range, if any, is one dispatch
        reads whole.
    """
    match = EPISODE_FILE_RE.match(name)
    if match is None:
        return False
    if match["end"] is None:
        return True
    span = episode_span(name)
    return span is not None and span[1] < span[2] == int(match["end"])


def episode_nfo_paths(show_dir: Path) -> list[Path]:
    """Return every episode NFO under a show folder.

    Args:
        show_dir: The show's folder.

    Returns:
        The NFOs whose name starts with an episode marker, year seasons included, sorted by path.
    """
    return sorted(path for path in show_dir.rglob("S*E*.nfo") if EPISODE_NFO_PREFIX_RE.match(path.name))
