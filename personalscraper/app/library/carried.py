"""The carried writes of the library index, for the reprise of v0's data.

A line of the destructive journal with its own date, and the date a title entered the library. Both
go through the indexer, announce nothing and never overwrite. One-off: deleted with the reprise.
"""

from __future__ import annotations

import math
from pathlib import Path

from personalscraper.app.carried import invalid, require_text
from personalscraper.app.errors import AppConflict, AppNotFound, RefusalCode
from personalscraper.app.library.identity import Provider, parse_media_ref
from personalscraper.core.carried import CarriedAnswer
from personalscraper.core.identity import MediaRef
from personalscraper.indexer.destructive_journal import (
    OP_CLOSED,
    OP_DELETE,
    OP_METADATA_REFRESH,
    OP_MOVE,
    OP_OVERWRITE,
    carry_destruction_row,
)
from personalscraper.indexer.entry_date import TitleAmbiguous, TitleNotFound, carry_date_created

__all__ = ["carry_destruction", "carry_entry_date"]

#: The operations the journal holds.
_OPERATIONS = (OP_OVERWRITE, OP_DELETE, OP_METADATA_REFRESH, OP_MOVE, OP_CLOSED)


def carry_destruction(
    db_path: Path,
    *,
    ts: float,
    op: str,
    path: str,
    actor: str,
    detail: str | None = None,
    run_uid: str | None = None,
) -> CarriedAnswer:
    """Append a line of v0's destructive journal, with its own date.

    Args:
        db_path: v1's ``app.db``, where the destructive journal is.
        ts: When it happened, epoch seconds.
        op: The operation kind.
        path: What it was done to.
        actor: What did it.
        detail: Its stored sentence, when it has one.
        run_uid: Its run, when known.

    Returns:
        ``carried``, ``already there`` or ``differs``.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``date``, ``op``, ``path`` or ``actor``.
        sqlite3.Error: The journal cannot be written.
    """
    if not math.isfinite(ts) or ts <= 0:
        raise invalid("date", "Not a date.")
    if op not in _OPERATIONS:
        raise invalid("op", "Unknown operation.")
    require_text(path, "path")
    require_text(actor, "actor")
    return carry_destruction_row(db_path, ts=ts, op=op, path=path, actor=actor, detail=detail, run_uid=run_uid)


def carry_entry_date(
    db_path: Path,
    *,
    kind: str,
    ref: MediaRef | None,
    folder: str | None,
    entered_at: int,
) -> CarriedAnswer:
    """Give a title of v1's index the date it entered v0's library.

    Args:
        db_path: v1's ``library.db``.
        kind: ``"movie"`` or ``"show"``.
        ref: The title's provider ids, ``None`` for a title v0 held none of.
        folder: Its media folder, which names it when no id does.
        entered_at: When it entered, epoch seconds.

    Returns:
        ``carried``, ``already there`` or ``differs`` (the index holds an older date).

    Raises:
        AppBadRequest: ``request.invalid`` naming ``kind``, ``date``, ``provider`` or ``providerId``.
        AppNotFound: ``media.not_found``.
        AppConflict: ``media.ambiguous``.
        sqlite3.Error: The index cannot be written.
    """
    if kind not in ("movie", "show"):
        raise invalid("kind", "Unknown kind.")
    if entered_at <= 0:
        raise invalid("date", "Not a date.")
    if ref is None and not folder:
        raise invalid("providerId", "A title is named by an id or a folder.")
    ids: list[tuple[str, str]] = []
    if ref is not None:
        held = ((Provider.TVDB, ref.tvdb_id), (Provider.TMDB, ref.tmdb_id), (Provider.IMDB, ref.imdb_id))
        for provider, provider_id in held:
            if provider_id is not None:
                parse_media_ref(provider.value, str(provider_id))
                ids.append((provider.value, str(provider_id)))
    # What the refusals name: the first id, when there is one.
    params = {"provider": ids[0][0]} if ids else {}
    try:
        return carry_date_created(db_path, kind=kind, ids=ids, folder=folder, entered_at=entered_at)
    except TitleNotFound as exc:
        raise AppNotFound("No medium answers this id.", code=RefusalCode.MEDIA_NOT_FOUND, params=params) from exc
    except TitleAmbiguous as exc:
        raise AppConflict(
            "Several library rows or folders hold this id.", code=RefusalCode.MEDIA_AMBIGUOUS, params=params
        ) from exc
