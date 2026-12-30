"""``SheetReread``: a show's catalogue, read again behind the sheet that was opened on an old reading.

The daily refresh reads an ended show once a month, a share of them each day; a person looking at one now does
not wait for its turn, nor for the provider: the sheet answers from what is held and the reading follows.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from contextvars import copy_context
from pathlib import Path
from typing import Final

from personalscraper.acquire.catalogue import ENDED_AFTER_S, CatalogueStore, ProviderLookup, reread_show
from personalscraper.logger import get_logger

log = get_logger("app.library.reread")

#: How long a show asked is not asked again, seconds: a provider down is not asked at every opening.
_ASKED_TTL_S: Final[float] = 3600.0


def _in_a_thread(work: Callable[[], None]) -> None:
    """Run *work* on a thread of its own, in the caller's context.

    Args:
        work: What to run.
    """
    threading.Thread(target=copy_context().run, args=(work,), name="catalogue-reread", daemon=True).start()


class SheetReread:
    """Reads again the shows whose sheet was opened on a reading older than :data:`ENDED_AFTER_S`."""

    def __init__(
        self,
        *,
        db_path: Path,
        providers: ProviderLookup,
        clock: Callable[[], float] = time.time,
        spawn: Callable[[Callable[[], None]], None] = _in_a_thread,
    ) -> None:
        """Nothing is opened until a show is read.

        Args:
            db_path: Path of ``acquire.db``.
            providers: Where the provider clients are found; ``None`` for an unavailable one.
            clock: Epoch seconds.
            spawn: Runs a reading without making the caller wait.
        """
        self._db_path = db_path
        self._providers = providers
        self._clock = clock
        self._spawn = spawn
        self._asked: dict[tuple[str, str], float] = {}
        self._lock = threading.Lock()

    def ask(self, key: tuple[str, str], read_at: float | None) -> None:
        """Read the show again if its reading is old; return at once.

        Args:
            key: ``(provider, provider_id)``.
            read_at: When it was last read, epoch seconds; ``None`` (never) is left to the filing and the refresh.
        """
        now = self._clock()
        if read_at is None or now - read_at <= ENDED_AFTER_S:
            return
        with self._lock:
            if now - self._asked.get(key, float("-inf")) < _ASKED_TTL_S:
                return
            self._asked[key] = now
        self._spawn(lambda: self._read(key, now))

    def _read(self, key: tuple[str, str], now: float) -> None:
        """Ask the provider and write what it answered; a failure changes nothing.

        Args:
            key: ``(provider, provider_id)``.
            now: When it was asked, epoch seconds.
        """
        client = self._providers.get(key[0])
        if client is None:
            return
        store = CatalogueStore(self._db_path)
        try:
            reread_show(store, client, *key, now)
        except Exception as exc:  # noqa: BLE001 — fail-soft: the held rows stand, the refresh asks in its turn
            log.warning("app.library.reread_failed", provider=key[0], provider_id=key[1], error=str(exc))
        finally:
            store.close()
