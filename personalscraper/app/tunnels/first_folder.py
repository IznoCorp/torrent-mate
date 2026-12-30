"""A show's second staged folder waits for the sheet of its first one.

The sort keeps apart a release that states its season's year (« Top Chef (2025) ») from the folder its show already has,
and the scrape puts it there once the two sheets say one show. Scraped before the first folder has its sheet, it proves
nothing yet: nobody is asked while a journey is still to write that sheet.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from personalscraper.app.tunnels.model import Rung, Tunnel
from personalscraper.app.tunnels.renames import JourneysOnFolder
from personalscraper.lock import tunnel_wait_of

__all__ = ["sheet_awaited", "sheet_settled"]

_SHEET: Final = "tvshow.nfo"

#: The rungs a journey stands on while its folder's sheet is still to be written.
_BEFORE_ITS_SHEET: Final = frozenset(tuple(Rung)[: tuple(Rung).index(Rung.SCRAPE) + 1])


def sheet_awaited(first: Path, waiter: Tunnel, journeys: JourneysOnFolder) -> bool:
    """Say whether another journey is still to write the sheet of a staged show folder.

    One blocked on its own question counts: that question is asked already, and its answer writes the sheet. One that
    ended, or whose folder a person left as it is, writes none.

    Args:
        first: The folder that bears the show's name.
        waiter: The journey whose folder would join it.
        journeys: Where the journeys on a folder are read.

    Returns:
        Whether one is; ``False`` for a folder that has its sheet, or that is gone.
    """
    if not first.is_dir() or (first / _SHEET).exists():
        return False
    # A journey names its folder as the disk spells it, which the show's title may not.
    spelled = next((one for one in first.parent.iterdir() if one.is_dir() and one.samefile(first)), first)
    return any(
        one.id != waiter.id and one.carries_staged_folder and one.rung in _BEFORE_ITS_SHEET
        for one in journeys.on_staging_path(str(spelled))
    )


def sheet_settled(waiter: Tunnel, journeys: JourneysOnFolder, locks: Path) -> bool:
    """Say whether a journey waiting for the sheet of another folder has nothing left to wait for.

    Args:
        waiter: The journey, waiting inside its scrape.
        journeys: Where the journeys on a folder are read.
        locks: Where the folder it waits on is recorded.

    Returns:
        Whether it runs again: the sheet is there, the folder was filed, no journey will write it, its own folder is
        gone, or nothing says what it waits on.
    """
    first = tunnel_wait_of(waiter.id, locks)
    own_gone = waiter.staging_path is None or not Path(waiter.staging_path).exists()
    return first is None or own_gone or not sheet_awaited(first, waiter, journeys)
