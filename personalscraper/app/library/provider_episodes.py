"""``ProviderEpisodes``: the episodes of a show the library does not hold, read from its provider.

The aired catalogue (``acquire.db``) is filled for the shows the library holds. The sheet of any other show, opened
from a search or a suggestion, named its seasons and said « diffusion inconnue » of each and « no episode read » of a
show ended decades ago. Its episodes are read here when its sheet is opened: at once for the whole show (two calls per
500 episodes at TVDB, one per twenty seasons at TMDB, never one per season), kept for :data:`EPISODES_TTL_S`, and never
stored — nothing of a show merely looked at enters ``acquire.db``.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Callable, Sequence
from concurrent.futures import Future
from contextvars import copy_context
from typing import TYPE_CHECKING, Final, Protocol, runtime_checkable

from personalscraper.acquire.catalogue import CatalogueEpisode, ProviderLookup, air_date_of
from personalscraper.api.metadata.title_mode import TitleMode, title_mode
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.api.metadata._base import EpisodeInfo

log = get_logger("app.library.provider_episodes")

#: How long a show's episodes are reused, seconds: an announced date moves by days, not by hours.
EPISODES_TTL_S: Final[float] = 6 * 3600.0
#: How long a read that failed is not asked again, seconds: a sheet makes two reads, and each would wait for it.
FAILED_TTL_S: Final[float] = 60.0
#: How long a sheet waits for its episodes, seconds: past it the sheet opens without them, its seasons' read follows.
SHEET_WAIT_S: Final[float] = 5.0
#: How many shows' episodes are kept.
EPISODES_MAX: Final[int] = 64


@runtime_checkable
class WholeShowClient(Protocol):
    """A provider client that answers every episode of a show at once."""

    def get_every_episode(self, series_id: str | int, seasons: Sequence[int]) -> list[EpisodeInfo]:
        """Return the show's episodes, each carrying its season."""
        ...


class ProviderEpisodes:
    """The episodes of the shows looked at, read from the providers and kept for a while."""

    def __init__(self, providers: ProviderLookup, clock: Callable[[], float]) -> None:
        """Start empty.

        Args:
            providers: Where the provider clients are found.
            clock: Epoch seconds.
        """
        self._providers = providers
        self._clock = clock
        self._entries: OrderedDict[tuple[str, str], tuple[tuple[CatalogueEpisode, ...] | None, float]] = OrderedDict()
        #: The shows whose last read the provider did not answer, and what it raised.
        self._failed: dict[tuple[str, str], Exception] = {}
        self._lock = threading.Lock()
        self._reading: dict[tuple[str, str], Future[tuple[CatalogueEpisode, ...] | None]] = {}

    def read(
        self, provider: str, provider_id: str, seasons: Sequence[int], *, wait_s: float | None = None
    ) -> list[CatalogueEpisode] | None:
        """Read a show's episodes, from what is kept or from its provider.

        THE SHEET AND ITS SEASONS ASK TOGETHER: the second waits for the first one's answer instead of asking the
        provider again. A provider that does not answer leaves the episodes unknown, never a sheet unopened. The
        provider is asked on a thread of its own: a reader that stops waiting (*wait_s*) leaves the read running,
        and the next one finds its answer.

        Args:
            provider: ``"tvdb"`` or ``"tmdb"``.
            provider_id: The show's id at that provider.
            seasons: The seasons its sheet names.
            wait_s: How long the answer is waited for, seconds; ``None`` waits for it.

        Returns:
            The episodes, by season then number; ``None`` when they are not known, or not yet.
        """
        key = (provider, provider_id)
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None and entry[1] > self._clock():
                self._entries.move_to_end(key)
                return None if entry[0] is None else list(entry[0])
            answer = self._reading.get(key)
            if answer is None:
                answer = self._reading[key] = Future()
                threading.Thread(
                    target=copy_context().run,
                    args=(self._fill, key, seasons, answer),
                    name=f"provider-episodes-{provider}-{provider_id}",
                    daemon=True,
                ).start()
        try:
            episodes = answer.result(timeout=wait_s)
        except TimeoutError:
            log.info("app.library.provider_episodes_not_waited", provider=provider, provider_id=provider_id)
            return None
        return None if episodes is None else list(episodes)

    def failure_of(self, provider: str, provider_id: str) -> Exception | None:
        """Tell « the provider did not answer » from « it lists no episode »: both leave the episodes unknown.

        Args:
            provider: ``"tvdb"`` or ``"tmdb"``.
            provider_id: The show's id at that provider.

        Returns:
            What the last read raised; ``None`` when it was answered, or none is kept.
        """
        with self._lock:
            return self._failed.get((provider, provider_id))

    def _fill(
        self, key: tuple[str, str], seasons: Sequence[int], answer: Future[tuple[CatalogueEpisode, ...] | None]
    ) -> None:
        """Ask the provider, keep what it answered and hand it to every reader waiting.

        Args:
            key: The provider and the show's id there.
            seasons: The seasons its sheet names.
            answer: What the readers wait on.
        """
        episodes: tuple[CatalogueEpisode, ...] | None = None
        failure: Exception | None = None
        try:
            episodes = self._ask(*key, seasons)
        except Exception as exc:  # noqa: BLE001 — fail-soft: the episodes stay unknown, the sheet answers
            failure = exc
            log.warning("app.library.provider_episodes_failed", provider=key[0], provider_id=key[1], error=str(exc))
        finally:
            with self._lock:
                self._failed.pop(key, None)
                if failure is not None:
                    self._failed[key] = failure
                kept_for = FAILED_TTL_S if episodes is None else EPISODES_TTL_S
                self._entries[key] = (episodes, self._clock() + kept_for)
                self._entries.move_to_end(key)
                while len(self._entries) > EPISODES_MAX:
                    self._failed.pop(self._entries.popitem(last=False)[0], None)
                self._reading.pop(key, None)
            answer.set_result(episodes)

    def _ask(self, provider: str, provider_id: str, seasons: Sequence[int]) -> tuple[CatalogueEpisode, ...] | None:
        """Ask the provider for every episode of a show.

        Args:
            provider: The provider.
            provider_id: The show's id there.
            seasons: The seasons its sheet names.

        Returns:
            The episodes, or ``None`` when the provider cannot answer them at once, or lists none.

        Raises:
            Exception: What the client raises when the provider does not answer.
        """
        client = self._providers.get(provider)
        if not isinstance(client, WholeShowClient):
            return None
        with title_mode(TitleMode.AS_SERVED):
            answered = client.get_every_episode(provider_id, seasons)
        found: dict[tuple[int, int], CatalogueEpisode] = {}
        for info in answered:
            place = (info.season_number, info.episode_number)
            found.setdefault(place, CatalogueEpisode(*place, air_date_of(info.air_date), info.title or None))
        return tuple(found[place] for place in sorted(found)) or None
