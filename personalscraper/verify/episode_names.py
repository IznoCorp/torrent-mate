"""The one episode-name pattern verify reads, for the pipeline gate and the library checks alike.

Verify gates what dispatch files, so it accepts exactly the episode names dispatch reads
(:func:`personalscraper.dispatch._item._covered_episodes`) and refuses the others:

- the season has two digits or four (``S01``, the year-numbered ``S1946``);
- the episode has two or three digits (``E05``, ``E148``, the zero-padded ``E024``). A fourth digit
  is refused on purpose: dispatch reads at most three, so ``E1000`` would be read as ``E100``;
- a range is the scraper's ``-Ezz`` (``S02E01-E151``, four end digits at most, as dispatch reads) or a
  bare ``-zz`` (``S01E101-102``). Its end must be above its start: dispatch reads a reversed or equal
  span as an unknown coverage. A bare range is accepted only within dispatch's own bound (span at most
  ``_MAX_BARE_SPAN``): beyond it dispatch reads the first episode alone.

Both patterns are built from the same season and episode fragments. The episode-name module shared
by every reader (verify, dispatch, scraper, enforce, indexer) is a later lot; this one serves verify.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

# A season of two digits, or four for a show whose provider numbers its seasons by year.
_SEASON = r"(?:\d{2}|\d{4})"
# An episode of two or three digits: dispatch reads three at most.
_EPISODE = r"\d{2,3}"

#: A whole episode file name: ``SxxExx`` (or a year season, a three-digit episode), an optional range,
#: an optional `` - Title`` (the title-less ``SxxExx.ext`` is the scraper's fallback), an extension.
EPISODE_FILE_RE: re.Pattern[str] = re.compile(
    rf"^S{_SEASON}E(?P<start>{_EPISODE})(?:-E(?P<e_end>\d{{2,4}})|-(?P<bare_end>{_EPISODE}))?(?: - .+)?\.\w+$"
)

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
    start = int(match.group("start"))
    e_end = match.group("e_end")
    if e_end is not None:
        return int(e_end) > start
    bare_end = match.group("bare_end")
    if bare_end is None:
        return True
    # Dispatch's own bound, imported: verify never holds a second copy of it. Imported here because
    # dispatch imports verify at module scope.
    from personalscraper.dispatch._item import _MAX_BARE_SPAN

    return start < int(bare_end) <= start + _MAX_BARE_SPAN


def episode_nfo_paths(show_dir: Path) -> list[Path]:
    """Return every episode NFO under a show folder.

    Args:
        show_dir: The show's folder.

    Returns:
        The NFOs whose name starts with an episode marker, year seasons included, sorted by path.
    """
    return sorted(path for path in show_dir.rglob("S*E*.nfo") if EPISODE_NFO_PREFIX_RE.match(path.name))
