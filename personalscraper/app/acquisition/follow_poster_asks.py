"""``FollowPosterAsks``: the poster of a follow that has none, asked of its provider outside the reader's request.

A follow is created with no poster. Its provider used to be asked by each read of the list, inside the request, and a
title with no poster was asked again by every one. A read now answers with what is stored and leaves the ask to a worker
of its own; the poster is told by ``AcquisitionChanged`` when it comes, which the page answers by reading again.

What did not come is remembered beside what the library's media are owed (table ``owed`` of ``app.db``), under the
follow's medium: why, and when it may be asked again. The hourly pass (:mod:`personalscraper.app.owed.work`) tries none
of these rows, but drops those of a medium the library does not hold a week after their last try: a ``since`` moved at
each try is what keeps them until then, and no wait here is longer.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import AbstractContextManager, closing
from contextvars import copy_context
from typing import TYPE_CHECKING, Final

from personalscraper.acquire.events import AcquisitionChanged
from personalscraper.acquire.metadata_enrich import FollowMetadata, PosterChoice, enrich_follow_metadata
from personalscraper.app.owed.model import DAY_S, HOUR_S, Cause, medium_keys
from personalscraper.app.store.owed_repository import OwedRow
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import FollowedSeries
    from personalscraper.app.store.store import AppStore
    from personalscraper.core.event_bus import EventBus

__all__ = ["FOLLOW_POSTER", "PERSON_WAIT_S", "FollowPosterAsks", "answer_by"]

log = get_logger("app.follow_posters")

#: What a follow's medium is owed, as ``owed`` names it. No kind the library's media may miss: they have their own.
FOLLOW_POSTER: Final = "follow_poster"
#: How long the creation of a follow waits for its providers, all its asks together, seconds.
PERSON_WAIT_S: Final = 5.0
#: The wait after each failure in a row, seconds; the last one repeats.
_FAILED_WAITS_S: Final = (HOUR_S, 3 * HOUR_S, 12 * HOUR_S, DAY_S)
#: The wait after a provider said it has no poster, seconds.
_NONE_WAIT_S: Final = 7 * DAY_S


def answer_by[T](until: float, ask: Callable[[], T]) -> T | None:
    """Ask on a thread of its own, and wait for the answer until a moment.

    Args:
        until: The moment, on the monotonic clock.
        ask: The ask; it never raises.

    Returns:
        The answer; ``None`` when it did not come in time, and is lost.
    """
    answer: Future[T] = Future()
    _start(lambda: answer.set_result(ask()))
    return _wait(answer, until)


def _start(run: Callable[[], None]) -> None:
    """Run something on a thread of its own, in the caller's context.

    Args:
        run: It.
    """
    threading.Thread(target=copy_context().run, args=(run,), name="follow-ask", daemon=True).start()


def _wait[T](answer: Future[T], until: float) -> T | None:
    """Wait for an answer until a moment.

    Args:
        answer: It.
        until: The moment, on the monotonic clock.

    Returns:
        It, or ``None`` when it did not come in time.
    """
    try:
        return answer.result(timeout=max(0.0, until - time.monotonic()))
    except TimeoutError:
        log.info("app.follows.provider_not_waited")
        return None


class FollowPosterAsks:
    """The posters being asked, and the memory of those that did not come."""

    def __init__(
        self,
        *,
        clients: Callable[[], AbstractContextManager[tuple[object, object]]],
        open_store: Callable[[], AcquireStore],
        app_store: AppStore,
        bus: EventBus,
        clock: Callable[[], float],
        poster_of: PosterChoice | None = None,
    ) -> None:
        """Hold what an ask uses; no thread is started yet.

        Args:
            clients: Opens the ``(tmdb, tvdb)`` clients of one ask.
            open_store: Opens the acquire store, closed after use.
            app_store: ``app.db``: what did not come.
            bus: Where a poster that came is told.
            clock: The epoch clock.
            poster_of: Chooses the poster as the scrape files it; ``None`` takes the first one a provider names.
        """
        self._poster_of = poster_of
        self._clients = clients
        self._open_store = open_store
        self._app_store = app_store
        self._bus = bus
        self._clock = clock
        self._lock = threading.Lock()
        self._asking: dict[int, Future[str | None]] = {}
        self._worker: ThreadPoolExecutor | None = None
        self._closed = False

    def ask(self, row: FollowedSeries, until: float | None = None) -> str | None:
        """Have a follow's poster asked, unless it is being asked or its next try is not due.

        Args:
            row: The follow's row, whole, with no poster.
            until: How long a person's own act waits for it, on the monotonic clock; ``None`` for a read, which
                waits for nothing.

        Returns:
            The poster's address when it came in time; ``None`` otherwise, a read's answer always.
        """
        medium = _medium(row)
        if row.id is None or medium is None:
            return None
        with self._lock:
            answer = self._asking.get(row.id)
            if answer is None:
                if self._closed or not self._is_due(medium):
                    return None
                answer = self._asking[row.id] = Future()
                self._launch(row, medium, answer, apart=until is not None)
        return None if until is None else _wait(answer, until)

    def close(self) -> None:
        """Start no ask any more; one that runs ends on its own, and finds its stores closed."""
        with self._lock:
            self._closed = True
            worker, self._worker = self._worker, None
        if worker is not None:
            worker.shutdown(wait=False, cancel_futures=True)

    def _launch(self, row: FollowedSeries, medium: str, answer: Future[str | None], *, apart: bool) -> None:
        """Start one ask: the reads' one after the other on one worker, a person's without waiting for those.

        Args:
            row: The follow's row.
            medium: Its medium's key.
            answer: What a waiting creation waits on.
            apart: Whether a person waits for it.
        """
        if apart:
            _start(lambda: self._fill(row, medium, answer))
            return
        if self._worker is None:
            self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="follow-poster")
        self._worker.submit(self._fill, row, medium, answer)

    def _is_due(self, medium: str) -> bool:
        """Whether a medium's poster may be asked now.

        Args:
            medium: Its key.

        Returns:
            Whether nothing remembered says to wait.
        """
        kept = self._kept(medium)
        return kept is None or kept.next_try is None or kept.next_try <= self._clock()

    def _kept(self, medium: str) -> OwedRow | None:
        """What is remembered of a medium's last ask.

        Args:
            medium: Its key.

        Returns:
            It, or ``None``.
        """
        return next((one for one in self._app_store.owed.rows([medium]) if one.kind == FOLLOW_POSTER), None)

    def _fill(self, row: FollowedSeries, medium: str, answer: Future[str | None]) -> None:
        """Ask, store or remember, tell the screens, and hand the poster to who waits.

        Args:
            row: The follow's row.
            medium: Its medium's key.
            answer: What a creation waits on.
        """
        poster: str | None = None
        try:
            found, failed = self._read(row)
            poster = found.poster_url
            if poster is None:
                self._remember(medium, Cause.FAILED if failed else Cause.NONE_FOUND, failed)
            elif self._store_found(row, found):
                self._app_store.owed.forget(medium, FOLLOW_POSTER)
            else:
                self._remember(medium, Cause.FAILED, "the poster could not be stored")
        except Exception:  # ``app.db`` refuses the write, or a stop closed it: a later read asks again
            log.warning("app.follows.poster_not_remembered", followed_id=row.id, exc_info=True)
        finally:
            with self._lock:
                self._asking.pop(row.id or 0, None)
            answer.set_result(poster)
        if poster is not None:
            self._bus.emit(AcquisitionChanged(media_ref=row.media_ref))

    def _read(self, row: FollowedSeries) -> tuple[FollowMetadata, str | None]:
        """Ask the providers.

        Args:
            row: The follow's row.

        Returns:
            What they said, and why one did not answer, if one did not.
        """
        unanswered: list[str] = []
        try:
            with self._clients() as (tmdb_client, tvdb_client):
                found = enrich_follow_metadata(
                    row.media_ref,
                    row.kind,
                    tmdb_client=tmdb_client,
                    tvdb_client=tvdb_client,
                    existing=FollowMetadata(title=row.title, year=row.year),
                    unanswered=unanswered,
                    poster_of=self._poster_of,
                )
        except Exception as exc:  # the poster is a nicety: the follow stands whatever the provider does
            log.warning("app.follows.poster_unresolved", followed_id=row.id, exc_info=True)
            return FollowMetadata(), f"{type(exc).__name__}: {exc}"
        return found, "; ".join(unanswered) or None

    def _store_found(self, row: FollowedSeries, found: FollowMetadata) -> bool:
        """Store a poster, with what rides with it.

        Args:
            row: The follow's row.
            found: What the providers said.

        Returns:
            Whether the store took it.
        """
        try:
            with closing(self._open_store()) as store:
                store.follow.merge_metadata(
                    row.id or 0,
                    poster_url=found.poster_url,
                    overview=None,
                    # The year rides with the poster when the row has none: it tells a sequel from its first film
                    # (row 851), and two shows of one name apart. A stored year wins in the enrichment.
                    year=found.year,
                    # So does the original language, which tells whether an untagged release is French (row 857).
                    original_language=found.original_language,
                )
        except Exception:  # said and remembered: every read would otherwise ask again
            log.warning("app.follows.poster_not_stored", followed_id=row.id, exc_info=True)
            return False
        return True

    def _remember(self, medium: str, cause: Cause, detail: str | None) -> None:
        """Remember that no poster came, and when it may be asked again.

        Args:
            medium: The medium's key.
            cause: Why.
            detail: The provider's own words.
        """
        now = self._clock()
        before = self._kept(medium)
        attempts = before.attempts + 1 if before is not None and before.cause == cause else 1
        failed = cause is Cause.FAILED
        wait = _FAILED_WAITS_S[min(attempts, len(_FAILED_WAITS_S)) - 1] if failed else _NONE_WAIT_S
        self._app_store.owed.save(
            OwedRow(
                medium,
                FOLLOW_POSTER,
                now,
                cause=cause,
                detail=detail,
                attempts=attempts,
                last_try=now,
                next_try=now + wait,
            )
        )
        log.info("app.follows.poster_absent", medium=medium, cause=cause, detail=detail, next_try_in_s=wait)


def _medium(row: FollowedSeries) -> str | None:
    """The key a follow's medium is remembered under.

    Args:
        row: The follow's row.

    Returns:
        It; ``None`` for a follow with no provider id, which no provider can be asked about.
    """
    ref = row.media_ref
    ids: dict[str, int | str] = {
        name: value for name, value in (("tvdb", ref.tvdb_id), ("tmdb", ref.tmdb_id), ("imdb", ref.imdb_id)) if value
    }
    return next(iter(medium_keys(row.kind, ids)), None)
