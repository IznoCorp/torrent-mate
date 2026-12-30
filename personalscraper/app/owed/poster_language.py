"""The poster a medium is owed in its own language: filed with another's while a provider did not answer.

The filing notes it with what tells each such poster from any other (:meth:`ArtworkDownloader.give_own_language`): one
a person put there since is never replaced.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Final

from personalscraper.api._contracts import MediaType
from personalscraper.app.owed.model import Attempt, Outcome, OwedContext, OwedKind, OwedMedium
from personalscraper.conf.sandbox_guard import assert_all_within_sandbox
from personalscraper.lock import FolderBusy
from personalscraper.naming_patterns import PATTERNS
from personalscraper.owed import OwedKindId
from personalscraper.process._journal import JournalUnreachable
from personalscraper.scraper._writeback import canonical_details
from personalscraper.scraper.artwork import ArtworkDownloader
from personalscraper.written_files import WrittenFiles

__all__ = ["POSTER_LANGUAGE"]


def _obtain(context: OwedContext, medium: OwedMedium) -> Attempt:
    """Ask the providers again, and give the poster in the medium's language in the place of the one noted.

    Args:
        context: What a try may use.
        medium: The medium, its progress naming the posters noted.

    Returns:
        ``OBTAINED`` once nothing is left to ask for: each poster was replaced, has none in that language, or is no
        longer the one noted.
    """
    from personalscraper.verify.checks.nfo import movie_nfo_of  # noqa: PLC0415 — verify imports the scraper

    show = medium.item.kind == "show"
    config = context.config
    artwork = ArtworkDownloader(
        artwork_language=config.scraper.artwork_language,
        db_path=config.indexer.db_path,
        written=WrittenFiles(config.app_db_path),
        registry=context.registry,
        journal=context.journal,
        holding=context.holding,
    )
    failed = Attempt(Outcome.FAILED, progress=medium.progress)
    try:
        assert_all_within_sandbox(config, medium.folder)
        noted = {name: (str(mark), season) for name, (mark, season) in json.loads(medium.progress or "{}").items()}
        sheet = medium.folder / PATTERNS.tvshow_nfo if show else movie_nfo_of(medium.folder, PATTERNS)
        details = canonical_details(sheet, medium.folder, kind="tvshow" if show else "movie", registry=context.registry)
        given, still = artwork.give_own_language(
            details, MediaType.TV if show else MediaType.MOVIE, medium.folder, noted
        )
    except FolderBusy as exc:
        return Attempt(Outcome.BUSY, str(exc))
    except (OSError, JournalUnreachable) as exc:
        return replace(failed, outcome=Outcome.BLOCKED, detail=f"{type(exc).__name__}: {exc}")
    except Exception as exc:  # noqa: BLE001 — a provider raises many classes: each says it did not answer
        return replace(failed, detail=type(exc).__name__)
    if still:
        said = f"not given: {', '.join(still)}"
        return Attempt(Outcome.FAILED, said, progress=json.dumps(still), came=bool(given))
    return Attempt(Outcome.OBTAINED, came=bool(given))


POSTER_LANGUAGE: Final = OwedKind(id=OwedKindId.POSTER_LANGUAGE, lane="images", obtain=_obtain, holds_folder=False)
