"""The library's synopses in the metadata language: filled by the suggestions refresh, read by the library's lists.

An NFO keeps the English text of a medium scraped before its translation existed, and nothing in it says so. A list
asks no provider: :func:`complete_synopses` asks for each medium held, once, with the provider calls the daily
refresh has left once the deck's cards are complete, and :func:`read_synopses` gives a list the texts of its rows.
The NFO is never written; its text stands wherever no other is known.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol

import requests

from personalscraper.acquire._synopsis_store import settled_media
from personalscraper.api._contracts import ApiError, CircuitOpenError, MediaType
from personalscraper.core.sqlite import connect_read_only
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire._synopsis_store import MediumKey
    from personalscraper.acquire.suggestions_refresh import HeldTitle

log = get_logger("acquire.library_synopses")

__all__ = [
    "EMPTY_ASKED_AGAIN_S",
    "Synopses",
    "SynopsesReader",
    "SynopsisClient",
    "complete_synopses",
    "lacks_synopses",
    "no_synopses",
    "read_synopses",
    "synopsis_for",
]

#: ``(kind, provider, id as text)`` → the text in the metadata language.
type Synopses = Mapping[MediumKey, str]

#: Reads the texts held for some media, each its kind and its ids by provider name.
type SynopsesReader = Callable[[Iterable[tuple[str, Mapping[str, int | str]]]], Synopses]

#: A medium no provider held a text for is asked again after a month: a translation is often written late.
EMPTY_ASKED_AGAIN_S: Final[int] = 30 * 86400

#: The providers asked, in the order the medium's sheet prefers them: a show's text is TVDB's, a film's TMDB's.
_ORDER: Final[Mapping[str, tuple[str, str]]] = {"show": ("tvdb", "tmdb"), "movie": ("tmdb", "tvdb")}

#: « No such id », or no text in that language: an answer, not an outage.
_NOT_FOUND: Final[int] = 404

#: Our key refused, or « too many requests »: the next medium would be answered the same, so that provider is
#: asked nothing more in the run.
_ASK_NO_MORE: Final[frozenset[int]] = frozenset({401, 403, 429})

#: The failures in a row after which a provider is taken for down and asked nothing more in the run. Its circuit
#: does not say it alone: a TVDB login that fails is tried again by the next call, on a circuit of its own.
_DOWN_AFTER: Final[int] = 3


class SynopsisClient(Protocol):
    """A provider that gives a title's synopsis in the metadata language."""

    def get_synopsis(self, provider_id: str, media_type: MediaType) -> str | None:
        """Read one synopsis, in one call.

        Args:
            provider_id: The title's id at this provider.
            media_type: ``"movie"`` or ``"tv"``.

        Returns:
            The text, or ``None`` when the provider holds none in that language.
        """
        ...


class _Unanswered(Exception):  # noqa: N818 — a turn of the pass, not an error told to anyone
    """A provider that could have held the text did not answer: the medium waits for a later run."""


def complete_synopses(
    store: AcquireStore,
    titles: Sequence[HeldTitle],
    clients: Mapping[str, SynopsisClient],
    *,
    language: str,
    now: int,
    calls: int,
) -> tuple[int, int]:
    """Ask the providers for the synopses the library still lacks in the metadata language.

    Each medium not answered for yet is asked by its ids, the provider its sheet prefers first, until one holds the
    text. A medium none holds a text for is recorded as such and asked again after :data:`EMPTY_ASKED_AGAIN_S`. An
    outage leaves the medium for the next run; a provider that refuses our key (401, 403), asks to slow down (429),
    has its circuit open or fails :data:`_DOWN_AFTER` times in a row is asked nothing more in this one.

    Args:
        store: The acquire store.
        titles: The titles the library holds, most recently added first: the order they are asked in.
        clients: The providers that can be asked, by name.
        language: The metadata language.
        now: Current unix time.
        calls: The most provider calls spent.

    Returns:
        The texts stored, and the media still to ask.
    """
    settled = store.synopses.settled(language, empty_since=now - EMPTY_ASKED_AGAIN_S)
    asking = dict(clients)
    failures = dict.fromkeys(clients, 0)
    left = calls
    stored = waiting = 0

    def ask(kind: str, provider: str, provider_id: str) -> str | None:
        """Spend one call; raises :class:`_Unanswered` when it may not be made or gave no answer."""
        nonlocal left
        if left <= 0 or provider not in asking:
            raise _Unanswered
        left -= 1
        try:
            text = asking[provider].get_synopsis(provider_id, MediaType.MOVIE if kind == "movie" else MediaType.TV)
        except (ApiError, CircuitOpenError, requests.RequestException) as exc:
            status = exc.http_status if isinstance(exc, ApiError) else None
            # ANY OTHER 4xx IS ABOUT THIS ID: the provider is up. A 5xx, an unreadable body (0) or no answer is not.
            failures[provider] = 0 if status is not None and 400 <= status < 500 else failures[provider] + 1
            if status == _NOT_FOUND:
                return None
            log.warning("acquire.library_synopses.unread", provider=provider, provider_id=provider_id, error=str(exc))
            if isinstance(exc, CircuitOpenError) or status in _ASK_NO_MORE or failures[provider] >= _DOWN_AFTER:
                del asking[provider]  # NO HAMMERING
                log.warning("acquire.library_synopses.provider_left", provider=provider, error=str(exc))
            raise _Unanswered from exc
        failures[provider] = 0
        return text

    for ref, kind in titles:
        known = {"tvdb": ref.tvdb_id, "tmdb": ref.tmdb_id}
        # Only the providers this instance holds a key for: one it cannot ask leaves nothing waiting.
        ids = [(name, str(known[name])) for name in _ORDER[kind] if known[name] is not None and name in clients]
        if not ids or any((kind, *one) in settled for one in ids):
            continue
        text: str | None = None
        unanswered = False
        for provider, provider_id in ids:
            try:
                text = ask(kind, provider, provider_id)
            except _Unanswered:
                unanswered = True
                continue
            if text is not None:
                break
        if text is None and unanswered:
            waiting += 1
            continue
        store.synopses.record(kind, *ids[0], language, text, now)
        settled.add((kind, *ids[0]))
        stored += text is not None
    return stored, waiting


def lacks_synopses(db_path: Path, titles: Sequence[HeldTitle], *, language: str, now: int) -> bool:
    """Say whether a medium held was never asked for its synopsis in the metadata language, read-only.

    A store that is absent, or older than the table (its first writer migrates it), holds no synopsis yet.

    Args:
        db_path: ``acquire.db``.
        titles: The titles the library holds.
        language: The metadata language.
        now: Current unix time.

    Returns:
        ``True`` when :func:`complete_synopses` would ask for one of them, a provider it can ask given.

    Raises:
        sqlite3.Error: The store cannot be read: nothing is known.
    """
    settled: set[MediumKey] = set()
    if db_path.exists():
        with closing(connect_read_only(db_path)) as conn:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'library_synopsis'").fetchone() is not None:
                settled = settled_media(conn, language, empty_since=now - EMPTY_ASKED_AGAIN_S)
    for ref, kind in titles:
        ids = [(kind, name, str(value)) for name, value in (("tvdb", ref.tvdb_id), ("tmdb", ref.tmdb_id)) if value]
        if ids and settled.isdisjoint(ids):
            return True
    return False


def read_synopses(
    db_path: Path, language: str, media: Iterable[tuple[str, Mapping[str, int | str]]]
) -> dict[MediumKey, str]:
    """Read the texts held for some media, read-only and fail-soft.

    A store that is absent, locked or older than the table answers nothing: the lists then draw the NFO's text.

    Args:
        db_path: ``acquire.db``.
        language: The metadata language.
        media: The media, each its kind and its ids by provider name.

    Returns:
        The texts, by each id one is held under.
    """
    keys = [[kind, provider, str(value)] for kind, ids in media for provider, value in ids.items()]
    if not keys:
        return {}
    try:
        with closing(connect_read_only(db_path)) as conn:
            rows = conn.execute(
                "SELECT s.kind, s.provider, s.provider_id, s.overview FROM json_each(?) k"
                " JOIN library_synopsis s ON s.kind = k.value ->> 0 AND s.provider = k.value ->> 1"
                " AND s.provider_id = k.value ->> 2 AND s.language = ? WHERE s.overview IS NOT NULL",
                (json.dumps(keys), language),
            ).fetchall()
    except sqlite3.Error as exc:
        log.warning("acquire.library_synopses.store_unread", error=str(exc), error_type=type(exc).__name__)
        return {}
    return {(str(kind), str(provider), str(provider_id)): str(text) for kind, provider, provider_id, text in rows}


def no_synopses(_media: Iterable[tuple[str, Mapping[str, int | str]]]) -> Synopses:
    """Hold no text at all: the reader of a service built without the store.

    Args:
        _media: The media asked for.

    Returns:
        Nothing.
    """
    return {}


def synopsis_for(synopses: Synopses, kind: str, ids: Mapping[str, int | str]) -> str | None:
    """The text held for one medium.

    Args:
        synopses: What a :data:`SynopsesReader` answered.
        kind: ``"movie"`` or ``"show"``: a film and a show can share a provider number.
        ids: The medium's provider ids, by provider name.

    Returns:
        The text, or ``None`` when none is held.
    """
    found = (synopses.get((kind, provider, str(value))) for provider, value in ids.items())
    return next((text for text in found if text), None)
