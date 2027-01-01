"""What a concluded search leaves on its wanted row: why it kept none, and the releases a person can pick from.

One recording for the two passes that search: the search pass, and the grab pass, whose own re-search may conclude
otherwise than the search that made the row takeable.

Mixed into the passes, so the bodies resolve ``self._store`` as they do inline.
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import replace
from typing import TYPE_CHECKING

from personalscraper.acquire.domain import WantedCandidate, aired_of_season
from personalscraper.acquire.numbering import ReleaseNumbering
from personalscraper.acquire.refusals import PICK_CAUSES, SearchRefusals
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Sequence

    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import WantedItem
    from personalscraper.acquire.orchestrator import SearchVerdict
    from personalscraper.api.tracker._base import TrackerResult

log = get_logger("acquire.service")

#: How many ranked survivors a concluded search keeps as the row's candidates (K3 P9b). The
#: release picker shows the head of the ranking, and a row's set is bounded.
MAX_CANDIDATES = 20

#: ``sqlite3.IntegrityError.sqlite_errorname`` of a foreign-key refusal: the one integrity error
#: ``_store_candidates`` swallows, because it means the wanted row is gone.
_FOREIGN_KEY_ERROR = "SQLITE_CONSTRAINT_FOREIGNKEY"


class SearchRecordMixin:
    """The stored set of a wanted row, replaced by each search that concludes."""

    _store: AcquireStore

    def _store_candidates(self, item: WantedItem, ranked: Sequence[tuple[TrackerResult, int]]) -> None:
        """Replace the row's candidates with what a CONCLUDED search ranked (K3 P9b, DESIGN O-7).

        Called only where the search concluded (``found`` is not ``None``): an outage is not
        knowledge, so its caller leaves the previous set as it was. A concluded search that
        ranked nothing (``not_found``) stores an empty set, which clears the old one — « I
        looked, there is nothing ».

        Each survivor is numbered once, here, by :meth:`ReleaseNumbering.parse`, so no reader
        of the candidates parses a name. A SEASON row hands the parser the season's aired
        episode count — the one :func:`~personalscraper.acquire.orchestrator.filter_to_season`
        proves a pack by — so a span covering the whole season is stored as a pack; an
        episode row passes none (DESIGN § 2.9).

        Args:
            item: The claimed item (``item.id`` non-None).
            ranked: What the search ranked, cut at :data:`MAX_CANDIDATES`; empty when nothing was.

        Raises:
            sqlite3.OperationalError: On a DB lock (isolated by :meth:`run_search`). A row deleted
                meanwhile (a foreign-key refusal) is logged and skipped, not raised.
            sqlite3.IntegrityError: Any other integrity failure (NOT NULL, a duplicate rank).
        """
        assert item.id is not None  # caller claimed it by id
        expected_count: int | None = None
        if item.kind == "season" and item.season is not None:
            expected_count = len(self._aired_episodes_for_season(item.followed_id, item.season)) or None
        searched_at = int(time.time())
        rows: list[WantedCandidate] = []
        for rank, (result, score) in enumerate(ranked[:MAX_CANDIDATES], start=1):
            season, episode = ReleaseNumbering.parse(result.title, expected_count=expected_count)
            rows.append(
                WantedCandidate(
                    rank=rank,
                    provider=result.provider,
                    title=result.title,
                    info_hash=result.info_hash,
                    size_bytes=result.size.bytes,
                    seeders=result.seeders,
                    resolution=result.resolution,
                    source=result.source,
                    language=result.language,
                    score=score,
                    season=season,
                    episode=episode,
                    searched_at=searched_at,
                    freeleech=result.freeleech,
                    download_factor=result.download_factor,
                    first_for_cost=result.first_for_cost,
                )
            )
        try:
            self._store.candidates.replace(item.id, rows)
        except sqlite3.IntegrityError as exc:
            if exc.sqlite_errorname != _FOREIGN_KEY_ERROR:
                # A NOT NULL or a duplicate rank is a bug, not a vanished row: swallowing it would
                # leave the old set under a fresh verdict with nothing saying so.
                raise
            # The row was deleted (its follow removed) between the re-fetch and this write: the
            # foreign key refuses the set. There is nothing left to attach candidates to, and
            # one vanished row must not abort the pass for every row behind it.
            log.warning("acquire.service.candidates_row_gone", wanted_id=item.id, error=str(exc))

    def _aired_episodes_for_season(self, followed_id: int, season: int) -> list[int]:
        """Return episode numbers of aired episodes for the given follow+season.

        Reads the aired catalogue via :attr:`_store.catalogue`,
        filtering the full series catalog to the requested season.

        Args:
            followed_id: FK to the ``followed_series`` row.
            season: Season number to filter for.

        Returns:
            Episode numbers of aired episodes in that season (may be empty).
        """
        aired_rows = self._store.catalogue.followed(followed_id).episodes
        # Aired by today (row 706): the cache holds the announced episodes too.
        return [int(r.episode) for r in aired_of_season(aired_rows, season)]


def refusals_of(verdict: SearchVerdict) -> SearchRefusals | None:
    """What a concluded search found and which profile demand refused it, for the wanted row (row 857).

    Args:
        verdict: The orchestrator's verdict.

    Returns:
        The refusals; ``None`` when the search did not conclude (no raw count).
    """
    if verdict.raw_count is None:
        return None
    return SearchRefusals(
        raw=verdict.raw_count,
        causes=dict(verdict.refusals),
        accepted_audio=tuple(sorted(verdict.accepted_audio)),
        max_release_size_gb=verdict.max_release_size_gb,
        max_release_size_for=verdict.max_release_size_for,
        freeleech_only_trackers=verdict.not_freeleech_on,
        unanswered_trackers=verdict.unanswered_on,
    )


def set_aside_of(verdict: SearchVerdict | None) -> SearchRefusals | None:
    """What the search that kept a release left beside it: the releases a filter refused, the trackers unread.

    Args:
        verdict: The verdict of the search that kept a release; ``None`` when it stated none.

    Returns:
        It, without the doubts a person was to lift (:data:`PICK_CAUSES`), whose pick is no longer owed;
        ``None`` when nothing was left aside.
    """
    if verdict is None or not (verdict.refusals or verdict.unanswered_on):
        return None
    aside = refusals_of(verdict)
    if aside is None:
        return None
    return replace(aside, causes={cause: n for cause, n in aside.causes.items() if cause not in PICK_CAUSES})


__all__ = ["MAX_CANDIDATES", "SearchRecordMixin", "refusals_of", "set_aside_of"]
