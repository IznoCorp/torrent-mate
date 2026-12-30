"""The poster a medium is owed in its own language: filed with another's while a provider did not answer.

The filing notes it with what tells each such poster from any other (:meth:`ArtworkDownloader.give_own_language`): one
a person put there since is never replaced.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Final

from requests.exceptions import RequestException

from personalscraper.app.owed.model import Attempt, Outcome, OwedContext, OwedKind, OwedMedium
from personalscraper.lock import FolderBusy
from personalscraper.owed import OwedKindId
from personalscraper.scraper.artwork import content_mark
from personalscraper.scraper.missing_images import NotFiledYet, repair_poster_language

__all__ = ["POSTER_LANGUAGE"]


def _obtain(context: OwedContext, medium: OwedMedium) -> Attempt:
    """Ask the providers again, and give the poster in the medium's language in the place of the one noted.

    Args:
        context: What a try may use.
        medium: The medium, its progress naming the posters noted.

    Returns:
        ``OBTAINED`` once nothing is left to ask for: each poster was replaced, has none in that language, or is no
        longer the one noted. ``BUSY`` while none of them is filed: the scrape noted them before.
    """
    failed = Attempt(Outcome.FAILED, progress=medium.progress)
    try:
        noted = {name: (str(mark), season) for name, (mark, season) in json.loads(medium.progress or "{}").items()}
        given, still = repair_poster_language(
            medium.folder,
            noted,
            config=context.config,
            registry=context.registry,
            journal=context.journal,
            holding=context.holding,
        )
        unfiled = all(content_mark(medium.folder / name) != mark for name, (mark, _) in still.items())
    except FolderBusy as exc:
        return Attempt(Outcome.BUSY, str(exc), unfiled=isinstance(exc, NotFiledYet))
    except RequestException as exc:
        # The provider's, though it is counted among the disk's errors.
        return replace(failed, detail=type(exc).__name__)
    except OSError as exc:
        return replace(failed, outcome=Outcome.BLOCKED, detail=f"{type(exc).__name__}: {exc}")
    except Exception as exc:  # noqa: BLE001 — a provider raises many classes: each says it did not answer
        return replace(failed, detail=type(exc).__name__)
    if still:
        said = f"not given: {', '.join(still)}"
        return Attempt(Outcome.FAILED, said, progress=json.dumps(still), came=bool(given), unfiled=unfiled)
    return Attempt(Outcome.OBTAINED, came=bool(given))


POSTER_LANGUAGE: Final = OwedKind(id=OwedKindId.POSTER_LANGUAGE, lane="images", obtain=_obtain, holds_folder=False)
