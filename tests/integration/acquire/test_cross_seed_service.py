"""Integration tests for :class:`~personalscraper.acquire.cross_seed.CrossSeedService`.

Tests with faked tracker registry, transport, and torrent client covering the
10 planned cases (ACC-6). A real ``ConcreteAcquireStore`` on ``tmp_path`` and
real bencode for candidate ``.torrent`` bytes exercise ``parse_torrent_layout``
and ``structural_match`` without any parsing mocks.
"""

from __future__ import annotations

import dataclasses
import itertools
import logging
import time
from collections.abc import Collection, Iterator, Sequence
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from personalscraper.acquire._dedup import SearchOutcome
from personalscraper.acquire.cross_seed import CrossSeedResult, CrossSeedService
from personalscraper.acquire.events import CrossSeedInjected, CrossSeedRejected
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api._contracts import ApiError, MediaType, ProviderName
from personalscraper.api.torrent._base import TorrentItem, TorrentSource
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import (
    TorrentClientEntry,
    TorrentConfig,
    TrackerConfig,
    TrackerEconomyConfig,
    TrackerProviderConfig,
)
from personalscraper.conf.models.categories import CategoryConfig
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.conf.models.paths import PathConfig
from personalscraper.conf.models.watch_seed import CrossSeedConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.tags import SEED_ONLY, SEED_PURE
from personalscraper.core.units import ByteSize
from tests.fixtures.config import CANONICAL_STAGING_DIRS
from tests.fixtures.torrent_scope import (
    OTHER_CATEGORY,
    OTHER_CATEGORY_HASH,
    PREPROD_HASH,
    PROD_HASH,
    PRODUCTION_TORRENT_CONFIG,
    SCOPE,
    SCOPED_TORRENT_CONFIG,
    UNSCOPED_TORRENT_CONFIG,
    torrent,
)

# ---------------------------------------------------------------------------
# Bencode helpers — craft minimal valid .torrent bytes
# ---------------------------------------------------------------------------


def _bencode_str(s: bytes) -> bytes:
    """Encode a byte string in bencode format: ``<len>:<bytes>``."""
    return str(len(s)).encode() + b":" + s


def _bencode_int(i: int) -> bytes:
    """Encode an integer in bencode format: ``i<digits>e``."""
    return b"i" + str(i).encode() + b"e"


def _bencode_dict_items(items: list[tuple[bytes, bytes]]) -> bytes:
    """Encode a dict as ``d<key><value>...e`` from ordered pairs."""
    parts = [b"d"]
    for k, v in items:
        parts.append(_bencode_str(k))
        parts.append(v)
    parts.append(b"e")
    return b"".join(parts)


def _bencode_list(items: list[bytes]) -> bytes:
    """Encode a list as ``l<item>...e``."""
    parts = [b"l"]
    parts.extend(items)
    parts.append(b"e")
    return b"".join(parts)


def make_torrent_bytes(
    name: str = "movie",
    files: list[tuple[str, int]] | None = None,
    piece_length: int = 262144,
    meta_version: int | None = None,
    source: str | None = None,
) -> bytes:
    """Craft a minimal valid ``.torrent`` file as bencoded bytes.

    Produces a structurally valid bencode that both
    :func:`~personalscraper.api.torrent._base._bencode_info_hash` and
    :func:`~personalscraper.api.torrent._base.parse_torrent_layout` accept.

    Args:
        name: ``info.name`` — root name of the torrent.
        files: Ordered ``(relative_path, byte_size)`` pairs for multi-file
            torrents.  ``None`` produces a single-file torrent with a dummy
            ``length=1000`` entry.
        piece_length: ``info.piece length`` in bytes.
        meta_version: Optional ``info.meta version`` integer (v2 hybrid marker).
        source: Optional ``info.source`` marker a private tracker adds: the same layout under another info-hash.

    Returns:
        Raw bencoded bytes suitable for ``TorrentSource.from_file``.
    """
    info_items: list[tuple[bytes, bytes]] = [
        (b"name", _bencode_str(name.encode())),
        (b"piece length", _bencode_int(piece_length)),
        (b"pieces", _bencode_str(b"\x00" * 20)),  # one fake 20-byte SHA-1 hash
    ]
    if files is not None:
        file_entries: list[bytes] = []
        for fname, fsize in files:
            file_dict = _bencode_dict_items(
                [
                    (b"length", _bencode_int(fsize)),
                    (b"path", _bencode_list([_bencode_str(fname.encode())])),
                ]
            )
            file_entries.append(file_dict)
        info_items.append((b"files", _bencode_list(file_entries)))
    else:
        info_items.append((b"length", _bencode_int(1000)))

    if meta_version is not None:
        info_items.append((b"meta version", _bencode_int(meta_version)))
    if source is not None:
        info_items.append((b"source", _bencode_str(source.encode())))

    torrent = _bencode_dict_items(
        [
            (b"announce", _bencode_str(b"x")),
            (b"info", _bencode_dict_items(info_items)),
        ]
    )
    return torrent


# ---------------------------------------------------------------------------
# Config builder
# ---------------------------------------------------------------------------

pytestmark = pytest.mark.usefixtures("far_from_midnight")

_TRACKER_C411 = "c411"
_TRACKER_DRAUPNIRR = "draupnirr"

_SOURCE_HASH = "abc123def4567890abc123def4567890abc123de"  # 40-char hex
_CANDIDATE_HASH = "def456abc1237890def456abc1237890def456ab"


def _derive_injected_hash(torrent_bytes: bytes) -> str:
    """Return the v1 info-hash of *torrent_bytes* as lowercase hex."""
    return TorrentSource.from_file(torrent_bytes).info_hash


def _tracker_provider(
    enabled: bool = True,
    cross_seed: bool = True,
    min_seed_time: int = 86_400,
    min_ratio: float = 1.0,
) -> TrackerProviderConfig:
    """Build a :class:`TrackerProviderConfig` with economy set."""
    return TrackerProviderConfig(
        enabled=enabled,
        cross_seed=cross_seed,
        economy=TrackerEconomyConfig(
            target_ratio=2.0,
            min_ratio=min_ratio,
            min_seed_time=min_seed_time,
        ),
    )


def make_config(
    tmp_path: Path,
    *,
    cross_seed_enabled: bool = True,
    max_searches_per_day: int = 250,
    min_delay_between_searches_s: int = 30,
    exclude_recent_search_days: int = 3,
    verify_timeout_s: int = 120,
    tracker_providers: dict[str, TrackerProviderConfig] | None = None,
    tracker_priority: list[str] | None = None,
    tracker_priority_by_media_type: dict[str, list[str]] | None = None,
) -> Config:
    """Build a minimal :class:`Config` for :class:`CrossSeedService` tests.

    All paths are scoped under *tmp_path* so no real filesystem is touched.

    Args:
        tmp_path: Pytest temporary directory.
        cross_seed_enabled: Global kill-switch.
        max_searches_per_day: Daily sweep quota.
        min_delay_between_searches_s: Inter-search delay for sweep.
        exclude_recent_search_days: History look-back window.
        verify_timeout_s: Recheck verification timeout (default 120 for tests).
        tracker_providers: Per-tracker configuration dict.
        tracker_priority: Ordered tracker priority list.
        tracker_priority_by_media_type: Optional per-media-type priority
            overrides for :class:`TrackerConfig`.

    Returns:
        A validated :class:`Config` instance.
    """
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    staging_dir = tmp_path / "staging"
    staging_dir.mkdir(parents=True, exist_ok=True)
    disk_path = tmp_path / "disk_1"
    disk_path.mkdir(parents=True, exist_ok=True)

    if tracker_providers is None:
        tracker_providers = {
            _TRACKER_C411: _tracker_provider(),
            _TRACKER_DRAUPNIRR: _tracker_provider(),
        }
    if tracker_priority is None:
        tracker_priority = [_TRACKER_C411, _TRACKER_DRAUPNIRR]

    return Config(
        paths=PathConfig(
            staging_dir=staging_dir,
            torrent_complete_dir=tmp_path / "complete",
            data_dir=data_dir,
        ),
        disks=[
            DiskConfig(id="disk_1", path=disk_path, categories=["movies"]),
        ],
        staging_dirs=CANONICAL_STAGING_DIRS,
        categories={"movies": CategoryConfig(folder_name="Movies")},
        cross_seed=CrossSeedConfig(
            enabled=cross_seed_enabled,
            max_searches_per_day=max_searches_per_day,
            min_delay_between_searches_s=min_delay_between_searches_s,
            exclude_recent_search_days=exclude_recent_search_days,
            verify_timeout_s=verify_timeout_s,
        ),
        tracker=TrackerConfig(
            providers=tracker_providers,
            priority=tracker_priority,
            priority_by_media_type=tracker_priority_by_media_type or {},
        ),
    )


# ---------------------------------------------------------------------------
# Fake torrent client — implements all four protocols used by CrossSeedService
# ---------------------------------------------------------------------------


class FakeTorrentClient:
    """In-memory fake implementing all four torrent capability protocols.

    Implements :class:`TorrentLister`, :class:`TorrentInjector`,
    :class:`TorrentController`, and :class:`TorrentTagger`.

    Tracks injected hashes, tags, resumes, and deletes so tests can assert
    against the recorded calls.
    """

    def __init__(self, completed: list[TorrentItem] | None = None) -> None:
        """Initialise with an optional list of completed :class:`TorrentItem`.

        Args:
            completed: Pre-seeded list of completed torrents returned by
                :meth:`get_completed`. Each injection appends to this list.
        """
        self._completed: list[TorrentItem] = list(completed) if completed else []
        # Per-hash state maps.
        self._files: dict[str, list[tuple[str, int]]] = {}
        self._props: dict[str, dict[str, object]] = {}
        # Call records for assertions.
        self.injected: list[tuple[bytes, str, bool, bool]] = []  # (bytes, save_path, recheck, paused)
        self.injected_scope: list[tuple[str | None, list[str]]] = []  # (category, tags) per injection
        self.injected_hashes: list[str] = []
        self.resumed: list[str] = []
        self.deleted: list[tuple[str, bool]] = []  # (hash, delete_files)
        self.tags_added: dict[str, set[str]] = {}  # hash -> set of tags
        self.tags_removed: dict[str, set[str]] = {}  # hash -> set of tags
        self.by_hashes_calls: list[set[str]] = []  # hash sets ``get_by_hashes`` was asked for

    # -- Seeding helpers ------------------------------------------------------

    def seed_item(self, item: TorrentItem) -> None:
        """Register a completed torrent item."""
        self._completed.append(item)

    def seed_files(self, info_hash: str, files: list[tuple[str, int]]) -> None:
        """Pre-seed :meth:`list_files` response for *info_hash*."""
        self._files[info_hash] = list(files)

    def seed_properties(self, info_hash: str, props: dict[str, object]) -> None:
        """Pre-seed :meth:`properties` response for *info_hash*."""
        self._props[info_hash] = dict(props)

    # -- TorrentLister ---------------------------------------------------------

    def get_completed(self) -> list[TorrentItem]:
        """Return all completed torrents (pre-seeded + injected)."""
        return list(self._completed)

    def get_all_hashes(self) -> set[str]:
        """Return all known hashes."""
        return {t.hash for t in self._completed}

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Record the request and return the known torrents of those hashes."""
        self.by_hashes_calls.append(set(hashes))
        return [t for t in self._completed if t.hash in hashes]

    # -- TorrentInjector ------------------------------------------------------

    def inject(
        self,
        torrent_bytes: bytes,
        *,
        save_path: str,
        recheck: bool = True,
        paused: bool = True,
        category: str | None = None,
        tags: Sequence[str] = (),
    ) -> str:
        """Record the injection and return the derived info-hash.

        Args:
            torrent_bytes: Raw ``.torrent`` bytes.
            save_path: Target save directory.
            recheck: Whether to recheck after add.
            paused: Whether to add in paused state.
            category: Client category the torrent is filed under.
            tags: Tags the torrent carries.

        Returns:
            The v1 info-hash of the injected torrent.
        """
        info_hash = _derive_injected_hash(torrent_bytes)
        self.injected.append((torrent_bytes, save_path, recheck, paused))
        self.injected_hashes.append(info_hash)
        self.injected_scope.append((category, list(tags)))
        # Add a completed entry so _verify_injection can find it.
        name = f"cross-seed-{info_hash[:8]}"
        injected_item = TorrentItem(
            hash=info_hash,
            name=name,
            size_bytes=1000,
            progress=1.0,  # Immediately "verified" by default.
            state="pausedUP",
            save_path=save_path,
            category=category,
            tags=list(tags),
        )
        self._completed.append(injected_item)
        # Seed file list + properties for the injected hash so the next
        # list_files / properties call succeeds.
        self._files[info_hash] = self._files.get(_SOURCE_HASH, [("cross_seed.mkv", 1000)])
        self._props[info_hash] = {"piece_size": 262144}
        return info_hash

    def list_files(self, info_hash: str) -> list[tuple[str, int]]:
        """Return pre-seeded file list for *info_hash*."""
        return list(self._files.get(info_hash, []))

    def properties(self, info_hash: str) -> dict[str, object]:
        """Return pre-seeded properties for *info_hash*."""
        return dict(self._props.get(info_hash, {}))

    # -- TorrentController ----------------------------------------------------

    def pause(self, hash: str) -> None:
        """No-op stub."""

    def resume(self, hash: str) -> None:
        """Record the resume call."""
        self.resumed.append(hash)

    def delete(self, hash: str, *, delete_files: bool = False) -> None:
        """Record the delete call."""
        self.deleted.append((hash, delete_files))

    # -- TorrentTagger --------------------------------------------------------

    def add_tags(self, info_hash: str, tags: Sequence[str]) -> None:
        """Record added tags (idempotent)."""
        self.tags_added.setdefault(info_hash, set()).update(tags)

    def remove_tags(self, info_hash: str, tags: Sequence[str]) -> None:
        """Record removed tags (idempotent)."""
        self.tags_removed.setdefault(info_hash, set()).update(tags)


# ---------------------------------------------------------------------------
# Fake tracker + transport
# ---------------------------------------------------------------------------


class FakeTransport:
    """Minimal fake :class:`HttpTransport` — returns pre-seeded bytes by URL."""

    def __init__(
        self,
        provider_name: str = _TRACKER_DRAUPNIRR,
        responses: dict[str, bytes] | None = None,
    ) -> None:
        """Initialise with named provider and response map.

        Args:
            provider_name: Provider identifier (matches ``TrackerResult.provider``).
            responses: ``{url -> bytes}`` mapping for ``get_bytes``.
        """
        self.provider_name = provider_name
        self._responses: dict[str, bytes] = dict(responses) if responses else {}

    def seed(self, url: str, data: bytes) -> None:
        """Register a canned response for *url*."""
        self._responses[url] = data

    def get_bytes(self, url: str) -> bytes:
        """Return the pre-seeded bytes for *url*.

        Args:
            url: The download URL (matched exactly against seeded keys).

        Returns:
            The pre-seeded bytes.

        Raises:
            KeyError: No response seeded for *url*.
        """
        return self._responses[url]


class FakeTracker:
    """Fake :class:`TorrentSearchable` returning pre-seeded search results."""

    def __init__(
        self,
        provider: str,
        transport: FakeTransport | None = None,
        results: list[TrackerResult] | None = None,
    ) -> None:
        """Initialise with provider name and optional transport.

        Args:
            provider: Tracker provider name (e.g. ``"draupnirr"``).
            transport: Transport instance exposed via ``_open_transport``.
            results: Pre-seeded search results returned by ``search()``.
        """
        self._provider = provider
        self._open_transport = transport
        self._results: list[TrackerResult] = list(results) if results else []

    def seed_results(self, results: list[TrackerResult]) -> None:
        """Replace the result list returned by :meth:`search`."""
        self._results = list(results)

    def search(
        self,
        query: str,
        media_type: MediaType = MediaType.MOVIE,
        year: int | None = None,
    ) -> list[TrackerResult]:
        """Return pre-seeded results (ignoring *query*)."""
        return list(self._results)


def make_registry(
    trackers: dict[str, FakeTracker],
    priority: list[str] | None = None,
    priority_by_media_type: dict[str, list[str]] | None = None,
) -> FakeRegistry:
    """Build a fake :class:`TrackerRegistry` from :class:`FakeTracker` instances.

    Args:
        trackers: ``{name: FakeTracker}`` mapping.
        priority: Ordered tracker priority list (defaults to ``trackers`` keys).
        priority_by_media_type: Optional per-media-type priority overrides.

    Returns:
        A :class:`FakeRegistry` wrapping the trackers.
    """
    return FakeRegistry(trackers, priority or list(trackers.keys()), priority_by_media_type=priority_by_media_type)


class FakeRegistry:
    """Minimal fake :class:`TrackerRegistry` — no ranking, no materialization."""

    def __init__(
        self,
        trackers: dict[str, FakeTracker],
        priority: list[str],
        priority_by_media_type: dict[str, list[str]] | None = None,
    ) -> None:
        """Initialise with tracker map and priority order.

        Args:
            trackers: ``{name: FakeTracker}`` mapping.
            priority: Ordered tracker priority list.
            priority_by_media_type: Optional per-media-type priority overrides,
                mirroring the production :class:`TrackerRegistry` parameter.
        """
        self._trackers = trackers
        self._priority = priority
        self._priority_by_media_type: dict[str, list[str]] = priority_by_media_type or {}
        self.last_media_type: MediaType | None = None
        """The *media_type* argument received by the most recent
        :meth:`search_candidates` call, or ``None`` before the first call."""
        self._errored: set[str] = set()
        """Tracker names that should simulate an error in :meth:`search_candidates`."""

    def seed_errored(self, names: set[str]) -> None:
        """Configure which tracker names should simulate errors.

        On the next :meth:`search_candidates` call, trackers in this set
        are skipped (no results returned) and counted as errored.
        """
        self._errored = set(names)

    def _priority_for(self, media_type: str | None) -> list[str]:
        """Return the tracker order to use for the given *media_type*.

        Falls back to ``self._priority`` when no per-media-type override
        applies — mirrors the production
        :meth:`~personalscraper.api.tracker._registry.TrackerRegistry._priority_for`.
        """
        if media_type is None:
            return self._priority
        return self._priority_by_media_type.get(media_type, self._priority)

    def queryable_for(self, media_type: str) -> set[str]:
        """Return the set of tracker names queryable for *media_type*.

        Intersects ``_priority_for(media_type)`` with the trackers actually
        present in ``self._trackers`` whose client is not ``None``.  Mirrors
        the production
        :meth:`~personalscraper.api.tracker._registry.TrackerRegistry.queryable_for`.

        Args:
            media_type: ``"movie"`` or ``"tv"``.

        Returns:
            Set of tracker names that would be queried for the given
            media type.
        """
        priority = self._priority_for(media_type)
        return {name for name in priority if self._trackers.get(name) is not None}

    def search_candidates(
        self,
        query: str,
        media_type: MediaType = MediaType.MOVIE,
        year: int | None = None,
        *,
        only: Collection[str] | None = None,
    ) -> SearchOutcome:
        """Search every tracker, or the named ones, in priority order and return a raw :class:`SearchOutcome`.

        Args:
            query: Search query string.
            media_type: Media type filter.
            year: Optional release year.
            only: Names of the only trackers that may be queried, ``None`` for all of them.

        Returns:
            Merged :class:`SearchOutcome` with the results of the trackers queried.
        """
        self.last_media_type = media_type
        all_results: list[TrackerResult] = []
        queried = 0
        errored = 0
        errored_names: list[str] = []
        queried_names: list[str] = []
        for name in self._priority_for(str(media_type)):
            if only is not None and name not in only:
                continue
            tracker = self._trackers.get(name)
            if tracker is None:
                continue
            queried += 1
            queried_names.append(name)
            if name in self._errored:
                errored += 1
                errored_names.append(name)
                continue
            all_results.extend(tracker.search(query, media_type, year))
        return SearchOutcome(
            results=all_results,
            trackers_queried=queried,
            trackers_errored=errored,
            errored_names=errored_names,
            queried_names=queried_names,
        )

    def transports(self) -> dict[str, FakeTransport]:
        """Return a ``{tracker name → FakeTransport}`` map.

        Only trackers with a non-``None`` ``_open_transport`` are included,
        matching the production :meth:`TrackerRegistry.transports` contract.

        Returns:
            Dict mapping each tracker name to its materialized transport.
        """
        result: dict[str, FakeTransport] = {}
        for name, client in self._trackers.items():
            transport = getattr(client, "_open_transport", None)
            if transport is not None:
                result[name] = transport
        return result


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real :class:`ConcreteAcquireStore` on ``tmp_path/acquire.db``.

    The store opens lazily on first sub-store access.  Closed in ``finally``
    so any test failure doesn't leak the connection.
    """
    cfg = AcquireConfig(db_path=tmp_path / "acquire.db")
    s = build_acquire_store(cfg)
    try:
        yield s
    finally:
        s.close()


# ---------------------------------------------------------------------------
# Shared builder — CrossSeedService with two trackers (c411 origin, draupnirr target)
# ---------------------------------------------------------------------------


def _source_item(
    info_hash: str = _SOURCE_HASH,
    name: str = "Movie.2024.1080p.BluRay.x264-GROUP",
    save_path: str = "/data/torrents/Movie.2024.1080p.BluRay.x264-GROUP",
    tags: list[str] | None = None,
    progress: float = 1.0,
    content_path: str | None = None,
) -> TorrentItem:
    """Build a completed source :class:`TorrentItem`."""
    if tags is None:
        tags = [_TRACKER_C411]
    return TorrentItem(
        hash=info_hash,
        name=name,
        size_bytes=2_000_000_000,
        progress=progress,
        state="uploading",
        save_path=save_path,
        content_path=Path(content_path) if content_path else None,
        tags=list(tags),
    )


def _candidate_result(
    provider: str = _TRACKER_DRAUPNIRR,
    title: str = "Movie.2024.1080p.BluRay.x264-GROUP",
    download_url: str = "https://draupnirr.example.com/dl/123",
    info_hash: str | None = None,
    tracker_id: str = "456",
) -> TrackerResult:
    """Build a :class:`TrackerResult` representing a cross-seed candidate.

    *info_hash* defaults to ``None`` to skip the hash cross-check in
    :func:`resolve_source` — the actual info-hash of the crafted bencode
    bytes differs from any hardcoded placeholder. Tests that need the
    check can pass the real hash explicitly.
    """
    return TrackerResult(
        provider=provider,
        tracker_id=tracker_id,
        title=title,
        size=ByteSize(bytes=2_000_000_000),
        seeders=10,
        leechers=0,
        download_url=download_url,
        info_hash=info_hash,
    )


class FakeWallClock:
    """The wall clock the search delay is read on: it moves only when the service sleeps."""

    def __init__(self, sleep: Any = None) -> None:
        """Start at the present instant, so the quota's day is today.

        Args:
            sleep: Told of every sleep (default: nobody).
        """
        self.now = time.time()
        self._told = sleep

    def __call__(self) -> float:
        """Return the instant."""
        return self.now

    def sleep(self, seconds: float) -> None:
        """Move the clock forward by *seconds* without waiting.

        Args:
            seconds: The duration asked for.
        """
        self.now += seconds
        if self._told is not None:
            self._told(seconds)


def _build_service(
    config: Config,
    store: ConcreteAcquireStore,
    fake_client: FakeTorrentClient,
    fake_registry: FakeRegistry,
    clock: Any = None,
    sleep: Any = None,
    event_bus: EventBus | None = None,
) -> CrossSeedService:
    """Build a :class:`CrossSeedService` with all fakes wired in.

    Args:
        config: Test :class:`Config`.
        store: Real :class:`ConcreteAcquireStore`.
        fake_client: :class:`FakeTorrentClient` implementing all four protocols.
        fake_registry: :class:`FakeRegistry` for search + transport resolution.
        clock: Optional fake clock callable.
        sleep: Optional fake sleep callable.
        event_bus: Optional :class:`EventBus` for event assertion.  When
            ``None`` (default), a fresh :class:`EventBus` is created so
            emission is always exercised.

    Returns:
        A fully wired :class:`CrossSeedService`.
    """
    import time as _time_module

    if event_bus is None:
        event_bus = EventBus()

    # No test burns real time on the search delay; one that asserts sleeps passes ``sleep=``.
    wall_clock = FakeWallClock(sleep)

    return CrossSeedService(
        registry=fake_registry,  # type: ignore[arg-type]  # FakeRegistry, not TrackerRegistry
        lister=fake_client,
        injector=fake_client,
        controller=fake_client,
        tagger=fake_client,
        store=store,
        config=config,
        event_bus=event_bus,
        clock=clock if clock is not None else _time_module.monotonic,
        sleep=wall_clock.sleep,
        wall_clock=wall_clock,
    )


# ===========================================================================
# Tests: check()
# ===========================================================================


def _own_grab_tags(torrent_config: Any) -> list[str]:
    """Return the tags of a torrent the instance grabbed, as its grab path tags it.

    Args:
        torrent_config: The ``config.torrent`` section of the instance.

    Returns:
        The provider tag alone unscoped; the provider and the scope's grab tags under a scope.
    """
    scope = torrent_config.active_scope()
    return [_TRACKER_C411] if scope is None else [_TRACKER_C411, *scope.grab_tags]


def _scoped_check_scenario(
    tmp_path: Path,
    store: ConcreteAcquireStore,
    torrent_config: Any,
    source_save_path: str | None = None,
    source_tags: list[str] | None = None,
) -> tuple[CrossSeedService, FakeTorrentClient, str]:
    """Build a service whose source torrent matches one draupnirr candidate, under a given torrent config.

    Args:
        tmp_path: Pytest temporary directory.
        store: Real acquire store.
        torrent_config: The ``config.torrent`` section the service reads its scope from.
        source_save_path: The source torrent's save directory (default: under the scope's download root,
            where the injection will write).
        source_tags: The source torrent's tags (default: a grab of this instance, ``_own_grab_tags``).

    Returns:
        The service, the fake client, and the info hash the candidate injects as.
    """
    source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]
    item = dataclasses.replace(
        _source_item(tags=source_tags if source_tags is not None else _own_grab_tags(torrent_config)),
        category=SCOPE.category,
        save_path=source_save_path or str(SCOPE.download_root / "Movie.2024.1080p.BluRay.x264-GROUP"),
    )
    candidate_torrent = make_torrent_bytes(name=item.name, files=source_files, piece_length=262144)
    fake_client = FakeTorrentClient(completed=[item])
    fake_client.seed_files(_SOURCE_HASH, source_files)
    fake_client.seed_properties(_SOURCE_HASH, {"piece_size": 262144})
    candidate_url = "https://draupnirr.example.com/dl/123"
    transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
    transport.seed(candidate_url, candidate_torrent)
    registry = make_registry(
        {
            _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
            _TRACKER_DRAUPNIRR: FakeTracker(
                provider=_TRACKER_DRAUPNIRR,
                transport=transport,
                results=[_candidate_result(download_url=candidate_url)],
            ),
        },
        priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
    )
    cfg = make_config(tmp_path).model_copy(update={"torrent": torrent_config})
    svc = _build_service(cfg, store, fake_client, registry)
    return svc, fake_client, _derive_injected_hash(candidate_torrent)


class TestTheNameSearched:
    """A tracker lists a release by its name, never by the name of its file."""

    @pytest.mark.parametrize(
        ("name", "files", "asked"),
        [
            ("Film.2024.1080p-GROUP.mkv", ["Film.2024.1080p-GROUP.mkv"], "Film.2024.1080p-GROUP"),
            ("Film.2024.1080p-GROUP", ["Film.2024.1080p-GROUP/Film.2024.1080p-GROUP.mkv"], "Film.2024.1080p-GROUP"),
            ("Film.2024.TS", ["Film.2024.TS/film.mkv"], "Film.2024.TS"),
        ],
        ids=["a single file", "a folder", "a folder whose last word is an extension too"],
    )
    def test_the_extension_of_a_single_file_is_left_out(
        self, tmp_path: Path, store: ConcreteAcquireStore, name: str, files: list[str], asked: str
    ) -> None:
        """A search with the extension finds nothing where the release is listed without it."""
        client = FakeTorrentClient(completed=[_source_item(name=name)])
        client.seed_files(_SOURCE_HASH, [(path, 2_000_000_000) for path in files])
        client.seed_properties(_SOURCE_HASH, {"piece_size": 262144})
        registry = make_registry(
            {_TRACKER_DRAUPNIRR: FakeTracker(provider=_TRACKER_DRAUPNIRR, results=[])}, priority=[_TRACKER_DRAUPNIRR]
        )
        queries: list[str] = []
        search = registry.search_candidates

        def recording(query: str, *args: Any, **kwargs: Any) -> SearchOutcome:
            """Keep what is asked, then search."""
            queries.append(query)
            return search(query, *args, **kwargs)

        registry.search_candidates = recording  # type: ignore[method-assign]
        _build_service(make_config(tmp_path), store, client, registry).check(_SOURCE_HASH)

        assert queries == [asked]


class TestInjectionCarriesScope:
    """A cross-seed injected under a client scope is filed in the scope's category with its tags."""

    def test_scoped_inject_passes_category_and_cross_seed_tags(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """The injector is handed the scope's category, the instance tags, seed-only and the v0 seed-pure."""
        svc, client, injected_hash = _scoped_check_scenario(tmp_path, store, SCOPED_TORRENT_CONFIG)
        result = svc.check(_SOURCE_HASH)
        assert result.injected == [injected_hash]
        assert client.injected_scope == [(SCOPE.category, ["tm-preprod", SEED_ONLY, SEED_PURE])]
        assert client.tags_added[injected_hash] == {"tm-preprod", SEED_ONLY, SEED_PURE}

    def test_scoped_inject_without_v0_flag_carries_no_seed_pure(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """With v0_seed_pure off a scoped cross-seed carries the instance tags and seed-only, never seed-pure."""
        scope = SCOPE.model_copy(update={"v0_seed_pure": False})
        config = TorrentConfig(active="qbit", clients={"qbit": TorrentClientEntry(scope=scope)})
        svc, client, injected_hash = _scoped_check_scenario(tmp_path, store, config)
        result = svc.check(_SOURCE_HASH)
        assert result.injected == [injected_hash]
        assert client.injected_scope == [(SCOPE.category, ["tm-preprod", SEED_ONLY])]
        assert SEED_PURE not in client.tags_added[injected_hash]

    def test_unscoped_inject_passes_no_category_and_no_tags(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """Characterisation: without a scope the injection is today's, no category and no tags."""
        svc, client, injected_hash = _scoped_check_scenario(tmp_path, store, UNSCOPED_TORRENT_CONFIG)
        result = svc.check(_SOURCE_HASH)
        assert result.injected == [injected_hash]
        assert client.injected_scope == [(None, [])]

    def test_verification_under_scope_reads_the_scoped_listing(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """Under a scope a completed torrent outside the category does not verify the injection."""
        svc, client, _ = _scoped_check_scenario(tmp_path, store, SCOPED_TORRENT_CONFIG)
        real_inject = client.inject

        def _inject_uncategorised(torrent_bytes: bytes, **kwargs: Any) -> str:
            """Inject as the client would, but filed in no category."""
            kwargs.pop("category", None)
            return real_inject(torrent_bytes, **kwargs)

        client.inject = _inject_uncategorised  # type: ignore[method-assign]
        ticks = iter([0.0, 2.0, 130.0])
        svc._clock = lambda: next(ticks)
        result = svc.check(_SOURCE_HASH)
        assert result.injected == []
        assert [reason for _, _, reason in result.rejected] == ["verify_timeout"]


class TestScopedSourceSelection:
    """Under a scope the cross-seed sources are the instance's own grabs, never its seed-only cross-seeds."""

    def test_own_grab_carrying_seed_pure_is_cross_seeded(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """An own grab tagged seed-pure for v0 is a source: a scope does not read seed-pure."""
        svc, _client, injected_hash = _scoped_check_scenario(
            tmp_path, store, SCOPED_TORRENT_CONFIG, source_tags=[_TRACKER_C411, "tm-preprod", SEED_PURE]
        )
        result = svc.check(_SOURCE_HASH)
        assert result.skip_reason is None
        assert result.injected == [injected_hash]

    def test_own_seed_only_cross_seed_is_skipped(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """An own seed-only torrent is a cross-seed already: skipped, nothing injected."""
        svc, client, _ = _scoped_check_scenario(
            tmp_path, store, SCOPED_TORRENT_CONFIG, source_tags=list(SCOPE.cross_seed_tags)
        )
        result = svc.check(_SOURCE_HASH)
        assert result.skip_reason == "seed_only"
        assert client.injected_scope == []

    def test_category_torrent_without_instance_tag_is_skipped(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """A torrent of the category without the instance tag is not this instance's: skipped."""
        svc, client, _ = _scoped_check_scenario(tmp_path, store, SCOPED_TORRENT_CONFIG, source_tags=[_TRACKER_C411])
        result = svc.check(_SOURCE_HASH)
        assert result.skip_reason == "not_own"
        assert client.injected_scope == []

    def test_sweep_checks_own_grabs_only(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """The scoped sweep checks the own grab (seed-pure or not), not the seed-only nor the untagged one."""
        svc, client, _ = _scoped_check_scenario(tmp_path, store, SCOPED_TORRENT_CONFIG)

        def own(hash_: str, tags: list[str]) -> TorrentItem:
            """Build a completed torrent of the scope's category."""
            return dataclasses.replace(_source_item(info_hash=hash_, tags=tags), category=SCOPE.category)

        client._completed = [
            own("1" * 40, ["tm-preprod", SEED_PURE]),
            own("2" * 40, list(SCOPE.cross_seed_tags)),
            own("3" * 40, [_TRACKER_C411]),
            own("4" * 40, ["tm-preprod"]),
        ]
        with patch.object(svc, "check", return_value=CrossSeedResult(skipped=True)) as check:
            svc.sweep()
        assert [c.args[0] for c in check.call_args_list] == ["1" * 40, "4" * 40]


class TestScopedInjectionNeverTakesAnotherInstancesHash:
    """Under a scope a candidate whose hash the client holds outside the category is refused untouched."""

    def test_hash_held_in_another_category_is_refused_with_no_write(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """No inject, recheck, resume nor delete: the other instance's torrent stays as it is."""
        svc, client, candidate_hash = _scoped_check_scenario(tmp_path, store, SCOPED_TORRENT_CONFIG)
        client.seed_item(torrent(candidate_hash, OTHER_CATEGORY))

        result = svc.check(_SOURCE_HASH)

        assert result.injected == []
        assert [reason for _, _, reason in result.rejected] == ["shared_hash"]
        assert client.injected == []
        assert client.resumed == []
        assert client.deleted == []

    def test_hash_held_with_no_category_is_refused(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """An uncategorised torrent belongs to the other instance as well."""
        svc, client, candidate_hash = _scoped_check_scenario(tmp_path, store, SCOPED_TORRENT_CONFIG)
        client.seed_item(torrent(candidate_hash, None))

        result = svc.check(_SOURCE_HASH)

        assert [reason for _, _, reason in result.rejected] == ["shared_hash"]
        assert client.injected == []

    def test_free_hash_is_injected_as_before(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """A hash the client does not hold is injected, after one lookup of that hash."""
        svc, client, candidate_hash = _scoped_check_scenario(tmp_path, store, SCOPED_TORRENT_CONFIG)

        result = svc.check(_SOURCE_HASH)

        assert result.injected == [candidate_hash]
        assert {candidate_hash} in client.by_hashes_calls

    def test_unscoped_held_hash_is_refused_with_no_write(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """Without a scope too, a hash the client holds is left as it is: no inject, resume nor delete."""
        svc, client, candidate_hash = _scoped_check_scenario(tmp_path, store, UNSCOPED_TORRENT_CONFIG)
        client.seed_item(torrent(candidate_hash, OTHER_CATEGORY))

        result = svc.check(_SOURCE_HASH)

        assert result.injected == []
        assert [reason for _, _, reason in result.rejected] == ["self_candidate"]
        assert client.injected == []
        assert client.resumed == []
        assert client.deleted == []


def _production_scenario(
    tmp_path: Path,
    store: ConcreteAcquireStore,
    source_category: str | None = None,
    source_tags: list[str] | None = None,
) -> tuple[CrossSeedService, FakeTorrentClient, str]:
    """Build :func:`_scoped_check_scenario` under production's scope, the source filed in *source_category*.

    Args:
        tmp_path: Pytest temporary directory.
        store: Real acquire store.
        source_category: The source's category; ``None`` = uncategorised, as a hand add.
        source_tags: The source's tags (default: a grab of production).

    Returns:
        The service, the fake client, and the info hash the candidate injects as.
    """
    svc, client, injected_hash = _scoped_check_scenario(
        tmp_path, store, PRODUCTION_TORRENT_CONFIG, source_tags=source_tags
    )
    client._completed = [dataclasses.replace(client._completed[0], category=source_category)]
    return svc, client, injected_hash


class TestProductionScope:
    """Production cross-seeds what is outside the sandboxes, and tags its entries ``tm-prod`` and ``seed-only``."""

    def test_a_hand_added_source_is_cross_seeded_with_production_tags(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """No category, ``tm-prod`` and ``seed-only``, never ``seed-pure``."""
        svc, client, injected_hash = _production_scenario(tmp_path, store, source_tags=[_TRACKER_C411])

        result = svc.check(_SOURCE_HASH)

        assert result.injected == [injected_hash]
        assert client.injected_scope == [(None, ["tm-prod", SEED_ONLY])]
        assert client.tags_added[injected_hash] == {"tm-prod", SEED_ONLY}

    @pytest.mark.parametrize("category", ["tm-preprod", "tm-dev"])
    def test_a_sandbox_source_is_never_searched(
        self, tmp_path: Path, store: ConcreteAcquireStore, category: str
    ) -> None:
        """Neither asked for by hash nor met by the sweep."""
        svc, client, _ = _production_scenario(tmp_path, store, source_category=category)

        result = svc.check(_SOURCE_HASH)
        with patch.object(svc, "check") as check:
            svc.sweep()

        assert result.skip_reason == "not_found"
        assert check.call_args_list == []
        assert client.injected == []

    def test_a_hash_a_sandbox_holds_is_refused_with_no_write(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """The preprod's torrent stays as it is."""
        svc, client, candidate_hash = _production_scenario(tmp_path, store)
        client.seed_item(torrent(candidate_hash, "tm-preprod"))

        result = svc.check(_SOURCE_HASH)

        assert [reason for _, _, reason in result.rejected] == ["shared_hash"]
        assert (client.injected, client.resumed, client.deleted) == ([], [], [])

    def test_an_underivable_hash_is_refused_with_no_write(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """Without a hash nobody can see that a sandbox holds the torrent: nothing is sent."""
        svc, client, _ = _production_scenario(tmp_path, store)

        with patch("personalscraper.acquire.cross_seed._bencode_info_hash", side_effect=ValueError("no info")):
            result = svc.check(_SOURCE_HASH)

        assert [reason for _, _, reason in result.rejected] == ["hash_underivable"]
        assert (client.injected, client.resumed, client.deleted) == ([], [], [])


class TestADeletionReadsWhoseTheTorrentIs:
    """A hash another instance adds between the lookup and the send is never removed."""

    @pytest.mark.parametrize(
        ("torrent_config", "holder_category"),
        [(PRODUCTION_TORRENT_CONFIG, "tm-preprod"), (SCOPED_TORRENT_CONFIG, None)],
        ids=["production-leaves-the-preprods", "the-preprod-leaves-productions"],
    )
    def test_a_duplicate_held_by_another_instance_is_left(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
        torrent_config: Any,
        holder_category: str | None,
    ) -> None:
        """The client answers the send as a duplicate: the check times out, nothing is deleted."""
        if torrent_config is PRODUCTION_TORRENT_CONFIG:
            svc, client, candidate_hash = _production_scenario(tmp_path, store)
        else:
            svc, client, candidate_hash = _scoped_check_scenario(tmp_path, store, torrent_config)

        def duplicate(torrent_bytes: bytes, **_: object) -> str:
            client.seed_item(torrent(candidate_hash, holder_category))
            return candidate_hash

        client.inject = duplicate  # type: ignore[method-assign]
        ticks = itertools.count(step=100)
        svc._clock = lambda: next(ticks)

        result = svc.check(_SOURCE_HASH)

        assert [reason for _, _, reason in result.rejected] == ["verify_timeout"]
        assert (client.deleted, client.resumed, client.tags_added) == ([], [], {})
        pair = store.cross_seed_pairs.get(_SOURCE_HASH, _TRACKER_DRAUPNIRR)
        assert pair is not None and pair.attempt_hash is None


class _CategoryAwareClient(FakeTorrentClient):
    """The fake client, defining categories like qBittorrent, counting the reads.

    Attributes:
        categories: Category name → save path.
        category_reads: How many times the categories were read.
    """

    def __init__(self, categories: dict[str, str], completed: list[TorrentItem] | None = None) -> None:
        """Hold the categories the client defines.

        Args:
            categories: Category name → save path.
            completed: Pre-seeded completed torrents.
        """
        super().__init__(completed)
        self.categories = categories
        self.category_reads = 0

    def get_categories(self) -> dict[str, str]:
        """Count the read and return the categories."""
        self.category_reads += 1
        return dict(self.categories)


def _category_aware(client: FakeTorrentClient, categories: dict[str, str]) -> _CategoryAwareClient:
    """Return a category-defining twin of *client* holding the same state."""
    twin = _CategoryAwareClient(categories)
    twin.__dict__.update({k: v for k, v in client.__dict__.items() if k != "categories"})
    return twin


class TestScopedInjectionNeedsItsCategory:
    """Under a scope the category must exist, filed under the scope's root, before an injection."""

    def _scenario(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
        categories: dict[str, str],
        torrent_config: Any,
        source_save_path: str | None = None,
    ) -> tuple[CrossSeedService, _CategoryAwareClient]:
        """Build the scoped scenario over a client defining *categories*."""
        svc, plain, _ = _scoped_check_scenario(tmp_path, store, torrent_config, source_save_path)
        client = _category_aware(plain, categories)
        svc._lister = client
        svc._injector = client
        svc._controller = client
        svc._tagger = client
        return svc, client

    def test_missing_category_is_refused_with_no_write(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """The client defines no category of the scope: nothing is injected, rechecked nor deleted."""
        svc, client = self._scenario(tmp_path, store, {"prod": "/srv/prod"}, SCOPED_TORRENT_CONFIG)

        result = svc.check(_SOURCE_HASH)

        assert result.injected == []
        assert [reason for _, _, reason in result.rejected] == ["category_missing"]
        assert client.injected == []
        assert client.resumed == []
        assert client.deleted == []

    def test_category_save_path_is_not_what_decides_the_destination(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """The injection sends an explicit save path, so the category's own save path says nothing."""
        svc, client = self._scenario(tmp_path, store, {SCOPE.category: "/elsewhere/complete"}, SCOPED_TORRENT_CONFIG)

        result = svc.check(_SOURCE_HASH)

        assert len(result.injected) == 1

    def test_source_save_path_outside_the_download_root_is_refused(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """The injection would write where the source lives: outside the scope's root, nothing is sent."""
        svc, client = self._scenario(
            tmp_path,
            store,
            {SCOPE.category: str(SCOPE.download_root / "complete")},
            SCOPED_TORRENT_CONFIG,
            source_save_path="/data/torrents/Movie.2024.1080p.BluRay.x264-GROUP",
        )

        result = svc.check(_SOURCE_HASH)

        assert result.injected == []
        assert [reason for _, _, reason in result.rejected] == ["save_path_outside_root"]
        assert client.injected == []
        assert client.resumed == []
        assert client.deleted == []

    def test_source_save_path_climbing_out_of_the_root_is_refused(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """The same normalisation as the grab check: ``..`` cannot climb out of the root."""
        svc, client = self._scenario(
            tmp_path,
            store,
            {SCOPE.category: str(SCOPE.download_root / "complete")},
            SCOPED_TORRENT_CONFIG,
            source_save_path=str(SCOPE.download_root / ".." / "prod"),
        )

        result = svc.check(_SOURCE_HASH)

        assert [reason for _, _, reason in result.rejected] == ["save_path_outside_root"]
        assert client.injected == []

    def test_category_under_the_download_root_is_injected(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """The category exists under the scope's root: the injection goes through."""
        save_path = str(SCOPE.download_root / "complete")
        svc, client = self._scenario(tmp_path, store, {SCOPE.category: save_path}, SCOPED_TORRENT_CONFIG)

        result = svc.check(_SOURCE_HASH)

        assert len(result.injected) == 1
        assert client.category_reads >= 1

    def test_unscoped_inject_never_reads_the_categories(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """Without a scope the injection is today's and the categories are not read."""
        svc, client = self._scenario(tmp_path, store, {}, UNSCOPED_TORRENT_CONFIG)

        result = svc.check(_SOURCE_HASH)

        assert len(result.injected) == 1
        assert client.category_reads == 0


class TestCheckHappyPath:
    """test_check_injects_on_match_and_tags_and_writes_obligation (ACC-6)."""

    def test_injects_on_match_and_tags_and_writes_obligation(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
    ) -> None:
        """Happy path: candidate matches → inject → verify → tag + obligation."""
        # -- Arrange ----------------------------------------------------------
        item = _source_item()
        source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]
        candidate_torrent = make_torrent_bytes(
            name=item.name,
            files=source_files,
            piece_length=262144,
        )
        injected_hash = _derive_injected_hash(candidate_torrent)

        # Fake torrent client seeded with the source item.
        fake_client = FakeTorrentClient(completed=[item])
        fake_client.seed_files(_SOURCE_HASH, source_files)
        fake_client.seed_properties(_SOURCE_HASH, {"piece_size": 262144})

        # Fake transport returning the matching .torrent bytes.
        candidate_url = "https://draupnirr.example.com/dl/123"
        fake_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        fake_transport.seed(candidate_url, candidate_torrent)

        # Fake tracker returning one candidate.
        fake_torrent_tracker = FakeTracker(
            provider=_TRACKER_DRAUPNIRR,
            transport=fake_transport,
            results=[_candidate_result(download_url=candidate_url)],
        )
        fake_c411_tracker = FakeTracker(
            provider=_TRACKER_C411,
            results=[],  # No candidates from origin tracker.
        )

        fake_registry = make_registry(
            {_TRACKER_C411: fake_c411_tracker, _TRACKER_DRAUPNIRR: fake_torrent_tracker},
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        injected_events: list[CrossSeedInjected] = []
        bus = EventBus()
        bus.subscribe(CrossSeedInjected, lambda e: injected_events.append(e))

        cfg = make_config(
            tmp_path,
            tracker_providers={
                _TRACKER_C411: _tracker_provider(),
                _TRACKER_DRAUPNIRR: _tracker_provider(min_seed_time=86_400, min_ratio=1.5),
            },
            tracker_priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        svc = _build_service(cfg, store, fake_client, fake_registry, event_bus=bus)

        # -- Act --------------------------------------------------------------
        result = svc.check(_SOURCE_HASH)

        # -- Assert -----------------------------------------------------------
        # Media type derived from release name (D6/D7).
        assert fake_registry.last_media_type == MediaType.MOVIE

        # Result shape.
        assert result.injected == [injected_hash]
        assert result.rejected == []
        assert result.skipped is False
        assert result.skip_reason is None

        # EventBus: exactly one CrossSeedInjected emitted with the right info_hash.
        assert len(injected_events) == 1
        assert injected_events[0].info_hash == injected_hash
        assert injected_events[0].source_tracker == _TRACKER_DRAUPNIRR
        assert injected_events[0].source_hash == _SOURCE_HASH
        assert injected_events[0].save_path == item.save_path

        # Torrent client calls.
        assert injected_hash in fake_client.resumed
        assert SEED_PURE in fake_client.tags_added.get(injected_hash, set())

        # SeedObligation written with target tracker's economy values.
        obligations = store.seed.find_active_under(Path(item.save_path))
        assert len(obligations) == 1
        ob = obligations[0]
        assert ob.info_hash == injected_hash
        assert ob.source_tracker == _TRACKER_DRAUPNIRR  # Target tracker.
        assert ob.min_seed_time_s == 86_400  # From draupnirr economy.
        assert ob.min_ratio == 1.5
        assert ob.dispatched_path == item.save_path

        # Search history recorded.
        assert store.cross_seed.was_searched_recently(_SOURCE_HASH, _TRACKER_DRAUPNIRR, days=3) is True


class TestCheckRecheckFails:
    """test_check_recheck_fails_removes_without_obligation (ACC-6)."""

    def test_recheck_fails_removes_without_obligation(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
    ) -> None:
        """Inject → recheck never reaches 100% → delete, no obligation."""
        # -- Arrange ----------------------------------------------------------
        item = _source_item()
        source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]
        candidate_torrent = make_torrent_bytes(
            name=item.name,
            files=source_files,
            piece_length=262144,
        )
        injected_hash = _derive_injected_hash(candidate_torrent)

        fake_client = FakeTorrentClient(completed=[item])
        fake_client.seed_files(_SOURCE_HASH, source_files)
        fake_client.seed_properties(_SOURCE_HASH, {"piece_size": 262144})

        # Override inject to NOT add the completed item — the lister will never
        # report the injected hash as completed.
        def _inject_no_complete(
            torrent_bytes: bytes,
            *,
            save_path: str,
            recheck: bool = True,
            paused: bool = True,
        ) -> str:
            info_hash = _derive_injected_hash(torrent_bytes)
            fake_client.injected.append((torrent_bytes, save_path, recheck, paused))
            fake_client.injected_hashes.append(info_hash)
            # IMPORTANT: do NOT add a completed entry — simulates recheck never finishing.
            fake_client._files[info_hash] = fake_client._files.get(_SOURCE_HASH, [])
            fake_client._props[info_hash] = {"piece_size": 262144}
            return info_hash

        fake_client.inject = _inject_no_complete  # type: ignore[method-assign]

        candidate_url = "https://draupnirr.example.com/dl/123"
        fake_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        fake_transport.seed(candidate_url, candidate_torrent)

        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                _TRACKER_DRAUPNIRR: FakeTracker(
                    provider=_TRACKER_DRAUPNIRR,
                    transport=fake_transport,
                    results=[_candidate_result(download_url=candidate_url)],
                ),
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        cfg = make_config(tmp_path)

        # Fake clock: each call returns the next tick.
        # Tick 0 → deadline=120. Tick 1 → enter loop (2.0 < 120). Tick 2 → exit (130 >= 120).
        clock_ticks = iter([0.0, 2.0, 130.0])
        sleep_log: list[float] = []

        rejected_events: list[CrossSeedRejected] = []
        bus = EventBus()
        bus.subscribe(CrossSeedRejected, lambda e: rejected_events.append(e))

        svc = _build_service(
            cfg,
            store,
            fake_client,
            fake_registry,
            clock=lambda: next(clock_ticks),
            sleep=lambda s: sleep_log.append(s),
            event_bus=bus,
        )

        # -- Act --------------------------------------------------------------
        result = svc.check(_SOURCE_HASH)

        # -- Assert -----------------------------------------------------------
        # Not injected.
        assert result.injected == []
        # Rejected with reason verify_timeout (deadline passed, no definitive
        # verdict — the current progress-only poll cannot distinguish a
        # completed-check-failed from a still-running recheck).
        assert len(result.rejected) == 1
        _, rejected_tracker, rejected_reason = result.rejected[0]
        assert rejected_tracker == _TRACKER_DRAUPNIRR
        assert rejected_reason == "verify_timeout"

        # EventBus: a CrossSeedRejected with reason=verify_timeout was emitted.
        recheck_rejections = [e for e in rejected_events if e.reason == "verify_timeout"]
        assert len(recheck_rejections) == 1
        assert recheck_rejections[0].info_hash == injected_hash
        assert recheck_rejections[0].tracker == _TRACKER_DRAUPNIRR
        assert recheck_rejections[0].source_hash == _SOURCE_HASH

        # Delete called (delete_files=False).
        assert any(h == injected_hash and not df for h, df in fake_client.deleted)

        # No obligation written.
        obligations = store.seed.find_active_under(Path(item.save_path))
        assert obligations == []

        # Sleep was called (poll interval).
        assert len(sleep_log) >= 1
        assert sleep_log[0] == 2  # _VERIFY_POLL_INTERVAL_S


class TestCheckIdempotent:
    """test_check_idempotent_rerun."""

    def test_idempotent_rerun(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
    ) -> None:
        """Second check() on same hash → skipped (recently searched)."""
        # -- Arrange ----------------------------------------------------------
        item = _source_item()
        source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]
        candidate_torrent = make_torrent_bytes(
            name=item.name,
            files=source_files,
            piece_length=262144,
        )

        fake_client = FakeTorrentClient(completed=[item])
        fake_client.seed_files(_SOURCE_HASH, source_files)
        fake_client.seed_properties(_SOURCE_HASH, {"piece_size": 262144})

        candidate_url = "https://draupnirr.example.com/dl/123"
        fake_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        fake_transport.seed(candidate_url, candidate_torrent)

        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                _TRACKER_DRAUPNIRR: FakeTracker(
                    provider=_TRACKER_DRAUPNIRR,
                    transport=fake_transport,
                    results=[_candidate_result(download_url=candidate_url)],
                ),
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        cfg = make_config(tmp_path, exclude_recent_search_days=3)
        svc = _build_service(cfg, store, fake_client, fake_registry)

        # -- Act --------------------------------------------------------------
        first = svc.check(_SOURCE_HASH)
        second = svc.check(_SOURCE_HASH)

        # -- Assert -----------------------------------------------------------
        # First run: injected (happy path).
        assert len(first.injected) == 1
        assert first.skipped is False

        # Second run: all target trackers recently searched → skipped.
        assert second.skipped is True
        assert second.skip_reason == "all_excluded_recent"
        assert second.injected == []


class TestCheckOriginExcluded:
    """test_check_origin_tracker_excluded (D5 — ACC-6)."""

    def test_origin_tracker_excluded(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
    ) -> None:
        """Source from c411 → c411 candidates excluded, draupnirr candidate injected.

        The promised scenario from the phase-10 plan: the origin tracker has
        candidates (which must be excluded), AND an eligible other tracker has
        candidates → only the non-origin tracker is used.  This proves the
        origin-exclusion guard works without relying on there being zero other
        trackers (the degenerate case tested before).
        """
        # -- Arrange ----------------------------------------------------------
        item = _source_item(tags=[_TRACKER_C411])
        source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]

        fake_client = FakeTorrentClient(completed=[item])
        fake_client.seed_files(_SOURCE_HASH, source_files)
        fake_client.seed_properties(_SOURCE_HASH, {"piece_size": 262144})

        # Matching .torrent bytes for the draupnirr candidate.
        candidate_torrent = make_torrent_bytes(
            name=item.name,
            files=source_files,
            piece_length=262144,
        )
        injected_hash = _derive_injected_hash(candidate_torrent)

        # c411 (origin) has candidates — must be excluded.
        fake_c411_transport = FakeTransport(provider_name=_TRACKER_C411)
        c411_results = [_candidate_result(provider=_TRACKER_C411, download_url="https://c411.example.com/dl/1")]

        # draupnirr (eligible) has a structurally-matching candidate → should be injected.
        draupnirr_url = "https://draupnirr.example.com/dl/456"
        fake_draupnirr_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        fake_draupnirr_transport.seed(draupnirr_url, candidate_torrent)
        draupnirr_results = [_candidate_result(provider=_TRACKER_DRAUPNIRR, download_url=draupnirr_url)]

        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(
                    provider=_TRACKER_C411,
                    transport=fake_c411_transport,
                    results=c411_results,
                ),
                _TRACKER_DRAUPNIRR: FakeTracker(
                    provider=_TRACKER_DRAUPNIRR,
                    transport=fake_draupnirr_transport,
                    results=draupnirr_results,
                ),
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        cfg = make_config(
            tmp_path,
            tracker_providers={
                _TRACKER_C411: _tracker_provider(),
                _TRACKER_DRAUPNIRR: _tracker_provider(min_seed_time=86_400, min_ratio=1.5),
            },
            tracker_priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )
        svc = _build_service(cfg, store, fake_client, fake_registry)

        # -- Act --------------------------------------------------------------
        result = svc.check(_SOURCE_HASH)

        # -- Assert -----------------------------------------------------------
        # draupnirr candidate was injected (origin c411 excluded → not iterated).
        assert result.injected == [injected_hash]
        assert result.rejected == []
        assert result.skipped is False

        # Injected hash was resumed and tagged.
        assert injected_hash in fake_client.resumed
        assert SEED_PURE in fake_client.tags_added.get(injected_hash, set())

        # Search history recorded for draupnirr only (c411 is origin → excluded).
        assert store.cross_seed.was_searched_recently(_SOURCE_HASH, _TRACKER_DRAUPNIRR, days=3) is True
        # c411 was never in remaining → no search recorded.
        obligations = store.seed.find_active_under(Path(item.save_path))
        assert len(obligations) == 1
        assert obligations[0].source_tracker == _TRACKER_DRAUPNIRR


class TestCheckSeedPureSkipped:
    """test_check_seed_pure_skipped."""

    def test_seed_pure_skipped(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
    ) -> None:
        """SEED_PURE-tagged torrent → skipped immediately."""
        # -- Arrange ----------------------------------------------------------
        item = _source_item(tags=[_TRACKER_C411, SEED_PURE])
        fake_client = FakeTorrentClient(completed=[item])

        fake_registry = make_registry({})

        cfg = make_config(tmp_path)
        svc = _build_service(cfg, store, fake_client, fake_registry)

        # -- Act --------------------------------------------------------------
        result = svc.check(_SOURCE_HASH)

        # -- Assert -----------------------------------------------------------
        assert result.skipped is True
        assert result.skip_reason == "seed_pure"
        assert result.injected == []
        # No searches should have been triggered.
        assert store.cross_seed.was_searched_recently(_SOURCE_HASH, _TRACKER_DRAUPNIRR, days=3) is False


class TestCheckV2HybridSkipped:
    """test_check_v2_hybrid_skipped."""

    def test_v2_hybrid_skipped(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
    ) -> None:
        """Local layout ``meta_version=2`` → skipped immediately.

        The fake injector's :meth:`properties` returns ``meta_version: 2``,
        and ``_build_local_layout`` reads it so the local layout has
        ``meta_version=2``.  The ``check()`` guard rejects it before any
        search.
        """
        # -- Arrange ----------------------------------------------------------
        item = _source_item()
        source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]

        fake_client = FakeTorrentClient(completed=[item])
        fake_client.seed_files(_SOURCE_HASH, source_files)
        fake_client.seed_properties(_SOURCE_HASH, {"piece_size": 262144, "meta_version": 2})

        fake_registry = make_registry({})
        cfg = make_config(tmp_path)
        svc = _build_service(cfg, store, fake_client, fake_registry)

        # -- Act --------------------------------------------------------------
        result = svc.check(_SOURCE_HASH)

        # -- Assert -----------------------------------------------------------
        assert result.skipped is True
        assert result.skip_reason == "v2_hybrid"
        assert result.injected == []


class TestCheckCrossSeedDisabledTracker:
    """test_check_cross_seed_disabled_tracker_excluded."""

    def test_cross_seed_disabled_tracker_excluded(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
    ) -> None:
        """Tracker with ``cross_seed=false`` is never searched or injected."""
        # -- Arrange ----------------------------------------------------------
        item = _source_item()
        source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]

        fake_client = FakeTorrentClient(completed=[item])
        fake_client.seed_files(_SOURCE_HASH, source_files)
        fake_client.seed_properties(_SOURCE_HASH, {"piece_size": 262144})

        candidate_torrent = make_torrent_bytes(name=item.name, files=source_files)
        fake_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        fake_transport.seed("https://draupnirr.example.com/dl/123", candidate_torrent)

        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                _TRACKER_DRAUPNIRR: FakeTracker(
                    provider=_TRACKER_DRAUPNIRR,
                    transport=fake_transport,
                    results=[_candidate_result(download_url="https://draupnirr.example.com/dl/123")],
                ),
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        # draupnirr has cross_seed=False — should be excluded.
        cfg = make_config(
            tmp_path,
            tracker_providers={
                _TRACKER_C411: _tracker_provider(cross_seed=True),
                _TRACKER_DRAUPNIRR: _tracker_provider(cross_seed=False),
            },
            tracker_priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )
        svc = _build_service(cfg, store, fake_client, fake_registry)

        # -- Act --------------------------------------------------------------
        result = svc.check(_SOURCE_HASH)

        # -- Assert -----------------------------------------------------------
        # c411 is origin (excluded), draupnirr cross_seed=False (excluded) → no remaining.
        assert result.skipped is True
        assert result.injected == []


# ===========================================================================
# Tests: sweep()
# ===========================================================================


class TestSweepQuotaExhausted:
    """test_sweep_quota_exhausted_stops."""

    def test_quota_exhausted_stops(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
    ) -> None:
        """``max_searches_per_day=2``, 3 eligible items → only 2 checked."""
        # -- Arrange ----------------------------------------------------------
        source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]

        items = [
            _source_item(info_hash=f"hash{i:040d}", name=f"Movie.{i}.2024", save_path=f"/data/Movie.{i}.2024")
            for i in range(3)
        ]
        # Items 0 and 1 tagged c411 (origin), item 2 tagged differently.
        items[2] = _source_item(
            info_hash=f"hash{2:040d}",
            name=f"Movie.{2}.2024",
            save_path=f"/data/Movie.{2}.2024",
        )

        fake_client = FakeTorrentClient(completed=list(items))
        for i in range(3):
            fake_client.seed_files(f"hash{i:040d}", source_files)
            fake_client.seed_properties(f"hash{i:040d}", {"piece_size": 262144})

        # For each item, the target tracker returns a matching candidate.
        # We need candidate torrents with matching names.
        candidate_bytes = [make_torrent_bytes(name=items[i].name, files=source_files) for i in range(3)]

        fake_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        for i, cb in enumerate(candidate_bytes):
            fake_transport.seed(f"https://draupnirr.example.com/dl/{i}", cb)

        fake_torrent_tracker = FakeTracker(
            provider=_TRACKER_DRAUPNIRR,
            transport=fake_transport,
            results=[
                _candidate_result(
                    provider=_TRACKER_DRAUPNIRR,
                    title=items[i].name,
                    download_url=f"https://draupnirr.example.com/dl/{i}",
                )
                for i in range(3)
            ],
        )

        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                _TRACKER_DRAUPNIRR: fake_torrent_tracker,
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        cfg = make_config(tmp_path, max_searches_per_day=2)
        sleep_log: list[float] = []
        svc = _build_service(cfg, store, fake_client, fake_registry, sleep=lambda s: sleep_log.append(s))

        # -- Act --------------------------------------------------------------
        result = svc.sweep()

        # -- Assert -----------------------------------------------------------
        assert result.checked == 2  # Only 2 of 3 (quota exhausted).
        assert result.quota_exhausted is True
        # All checks that ran should have injected (happy path).
        assert result.injected == 2


class TestSweepExcludeRecent:
    """test_sweep_exclude_recent_respected."""

    def test_exclude_recent_respected(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
    ) -> None:
        """Pre-recorded recent search → sweep skips it, quota not consumed."""
        # -- Arrange ----------------------------------------------------------
        source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]

        item = _source_item()
        # Pre-record a recent search for this source hash on draupnirr.
        store.cross_seed.record_search(_SOURCE_HASH, _TRACKER_DRAUPNIRR)

        fake_client = FakeTorrentClient(completed=[item])
        fake_client.seed_files(_SOURCE_HASH, source_files)
        fake_client.seed_properties(_SOURCE_HASH, {"piece_size": 262144})

        # draupnirr DOES have candidates, but search is excluded by recent history.
        candidate_torrent = make_torrent_bytes(name=item.name, files=source_files)
        fake_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        fake_transport.seed("https://draupnirr.example.com/dl/123", candidate_torrent)

        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                _TRACKER_DRAUPNIRR: FakeTracker(
                    provider=_TRACKER_DRAUPNIRR,
                    transport=fake_transport,
                    results=[_candidate_result(download_url="https://draupnirr.example.com/dl/123")],
                ),
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        cfg = make_config(tmp_path, max_searches_per_day=5, exclude_recent_search_days=3)
        svc = _build_service(cfg, store, fake_client, fake_registry)

        # -- Act --------------------------------------------------------------
        result = svc.sweep()

        # -- Assert -----------------------------------------------------------
        # The item is eligible (not seed_pure), but check() skips it because
        # draupnirr was recently searched → no tracker remaining → skipped.
        # Sweep only counts quota for non-skipped checks.
        assert result.checked == 1  # check() was called.
        assert result.injected == 0  # But nothing injected (skipped inside check).
        assert result.quota_exhausted is False
        # Daily quota was NOT incremented (check returned skipped).
        assert store.cross_seed.daily_searches_remaining(5) == 5


class TestSweepDelayRespected:
    """test_sweep_delay_respected."""

    def test_delay_respected(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
    ) -> None:
        """Fake sleep called with ``min_delay_between_searches_s`` between quota-counted checks.

        No real sleeping — assert ``sleep`` call count and arguments.
        """
        # -- Arrange ----------------------------------------------------------
        source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]

        items = [
            _source_item(info_hash=f"hash{i:040d}", name=f"Movie.{i}.2024", save_path=f"/data/Movie.{i}.2024")
            for i in range(3)
        ]

        fake_client = FakeTorrentClient(completed=list(items))
        for i in range(3):
            fake_client.seed_files(f"hash{i:040d}", source_files)
            fake_client.seed_properties(f"hash{i:040d}", {"piece_size": 262144})

        candidate_bytes = [make_torrent_bytes(name=items[i].name, files=source_files) for i in range(3)]

        fake_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        for i, cb in enumerate(candidate_bytes):
            fake_transport.seed(f"https://draupnirr.example.com/dl/{i}", cb)

        fake_torrent_tracker = FakeTracker(
            provider=_TRACKER_DRAUPNIRR,
            transport=fake_transport,
            results=[
                _candidate_result(
                    provider=_TRACKER_DRAUPNIRR,
                    title=items[i].name,
                    download_url=f"https://draupnirr.example.com/dl/{i}",
                )
                for i in range(3)
            ],
        )

        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                _TRACKER_DRAUPNIRR: fake_torrent_tracker,
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        min_delay = 15
        cfg = make_config(tmp_path, max_searches_per_day=10, min_delay_between_searches_s=min_delay)
        sleep_log: list[float] = []
        svc = _build_service(cfg, store, fake_client, fake_registry, sleep=lambda s: sleep_log.append(s))

        # -- Act --------------------------------------------------------------
        svc.sweep()

        # -- Assert -----------------------------------------------------------
        # 3 items → 3 checks, all non-skipped → 2 sleeps (after first, after second; no sleep after last).
        assert len(sleep_log) == 2
        assert sleep_log[0] == min_delay
        assert sleep_log[1] == min_delay


# ===========================================================================
# Tests: path-frame normalization (sub-phase 10.1 regression)
# ===========================================================================


class TestPathFrameNormalization:
    """Regression: root-prefixed qBit file list matches root-excluded torrent parse."""

    def test_root_prefixed_multi_file_matches_parsed_torrent(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
    ) -> None:
        """qBit-style root-prefixed paths normalize to match parsed .torrent layout.

        Regression for the bug where ``torrents/files`` returns names including
        the root folder (``"Show.S01/Season 01/ep1.mkv"``) while
        ``parse_torrent_layout`` yields root-excluded paths
        (``"Season 01/ep1.mkv"``), causing ``structural_match`` to string-compare
        and always return ``FILE_LIST_MISMATCH`` for real multi-file torrents.
        """
        # -- Arrange ----------------------------------------------------------
        item = _source_item(name="Show.S01")

        # qBit-style file list: root-PREFIXED paths (the real-world frame).
        qbit_files: list[tuple[str, int]] = [
            ("Show.S01/Season 01/ep1.mkv", 1_000_000_000),
            ("Show.S01/Season 01/ep2.mkv", 1_200_000_000),
        ]
        # Parsed .torrent layout: root-EXCLUDED paths (the candidate frame).
        parsed_files: list[tuple[str, int]] = [
            ("Season 01/ep1.mkv", 1_000_000_000),
            ("Season 01/ep2.mkv", 1_200_000_000),
        ]
        piece_length = 262144
        torrent_name = "Show.S01"

        fake_client = FakeTorrentClient(completed=[item])
        fake_client.seed_files(_SOURCE_HASH, qbit_files)
        fake_client.seed_properties(_SOURCE_HASH, {"piece_size": piece_length})

        # Candidate .torrent bytes with the ROOT-EXCLUDED frame (same tree).
        candidate_torrent = make_torrent_bytes(
            name=torrent_name,
            files=parsed_files,
            piece_length=piece_length,
        )
        injected_hash = _derive_injected_hash(candidate_torrent)

        candidate_url = "https://draupnirr.example.com/dl/123"
        fake_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        fake_transport.seed(candidate_url, candidate_torrent)

        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                _TRACKER_DRAUPNIRR: FakeTracker(
                    provider=_TRACKER_DRAUPNIRR,
                    transport=fake_transport,
                    results=[_candidate_result(download_url=candidate_url)],
                ),
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        cfg = make_config(tmp_path)
        svc = _build_service(cfg, store, fake_client, fake_registry)

        # -- Act --------------------------------------------------------------
        result = svc.check(_SOURCE_HASH)

        # -- Assert -----------------------------------------------------------
        # After normalization, the paths should match → MATCH → injected.
        assert result.injected == [injected_hash], (
            f"Expected injection of {injected_hash}, got rejected: {result.rejected}"
        )
        assert result.skipped is False

    def test_renamed_qbit_root_still_matches_by_file_structure(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
    ) -> None:
        """When qBit display name differs but file paths share one root, strip prevails.

        The normalization uses the first path component as the layout name
        (more truthful than the renameable qBit display name).  If the parsed
        .torrent uses the same root, they match.
        """
        # -- Arrange ----------------------------------------------------------
        # qBit was renamed to "Show.S01.Renamed" but files still live under "Show.S01/".
        item = _source_item(name="Show.S01.Renamed")
        qbit_files: list[tuple[str, int]] = [
            ("Show.S01/Season 01/ep1.mkv", 1_000_000_000),
            ("Show.S01/Season 01/ep2.mkv", 1_200_000_000),
        ]
        piece_length = 262144

        fake_client = FakeTorrentClient(completed=[item])
        fake_client.seed_files(_SOURCE_HASH, qbit_files)
        fake_client.seed_properties(_SOURCE_HASH, {"piece_size": piece_length})

        # Candidate .torrent: root = "Show.S01" (matches the file structure).
        candidate_torrent = make_torrent_bytes(
            name="Show.S01",
            files=[("Season 01/ep1.mkv", 1_000_000_000), ("Season 01/ep2.mkv", 1_200_000_000)],
            piece_length=piece_length,
        )
        injected_hash = _derive_injected_hash(candidate_torrent)

        candidate_url = "https://draupnirr.example.com/dl/renamed"
        fake_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        fake_transport.seed(candidate_url, candidate_torrent)

        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                _TRACKER_DRAUPNIRR: FakeTracker(
                    provider=_TRACKER_DRAUPNIRR,
                    transport=fake_transport,
                    results=[_candidate_result(download_url=candidate_url)],
                ),
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        cfg = make_config(tmp_path)
        svc = _build_service(cfg, store, fake_client, fake_registry)

        # -- Act --------------------------------------------------------------
        result = svc.check(_SOURCE_HASH)

        # -- Assert -----------------------------------------------------------
        # Normalization strips "Show.S01/" → name="Show.S01", matching candidate.
        assert result.injected == [injected_hash]

    def test_flat_multi_file_without_root_prefix_still_matches(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
    ) -> None:
        """Entries without '/' (flat multi-file) are left as-is with item.name.

        This is the existing behaviour for torrents where files live at the
        torrent root level — the frames agree without normalization.
        """
        # -- Arrange ----------------------------------------------------------
        item = _source_item(name="Flat.Release.2024")
        files: list[tuple[str, int]] = [
            ("Flat.Release.2024.part1.mkv", 1_000_000_000),
            ("Flat.Release.2024.part2.mkv", 800_000_000),
        ]
        piece_length = 524288

        fake_client = FakeTorrentClient(completed=[item])
        fake_client.seed_files(_SOURCE_HASH, files)
        fake_client.seed_properties(_SOURCE_HASH, {"piece_size": piece_length})

        # Candidate .torrent with matching flat multi-file structure.
        candidate_torrent = make_torrent_bytes(
            name=item.name,
            files=files,
            piece_length=piece_length,
        )
        injected_hash = _derive_injected_hash(candidate_torrent)

        candidate_url = "https://draupnirr.example.com/dl/flat"
        fake_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        fake_transport.seed(candidate_url, candidate_torrent)

        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                _TRACKER_DRAUPNIRR: FakeTracker(
                    provider=_TRACKER_DRAUPNIRR,
                    transport=fake_transport,
                    results=[_candidate_result(download_url=candidate_url)],
                ),
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        cfg = make_config(tmp_path)
        svc = _build_service(cfg, store, fake_client, fake_registry)

        # -- Act --------------------------------------------------------------
        result = svc.check(_SOURCE_HASH)

        # -- Assert -----------------------------------------------------------
        # Flat multi-file (no "/" in any entry) leaves files + name as-is → MATCH.
        assert result.injected == [injected_hash]

    def test_mixed_roots_leave_files_as_is(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
    ) -> None:
        """Entries with different first components are left as-is, using item.name.

        This is a rare but valid case (torrent with files in two different
        top-level directories).  The frames diverge and the name check will
        catch the mismatch when the candidate has a single root.
        """
        # -- Arrange ----------------------------------------------------------
        item = _source_item(name="Mixed.Release")
        mixed_files: list[tuple[str, int]] = [
            ("CD1/track01.flac", 30_000_000),
            ("CD2/track01.flac", 30_000_000),
        ]
        piece_length = 131072

        fake_client = FakeTorrentClient(completed=[item])
        fake_client.seed_files(_SOURCE_HASH, mixed_files)
        fake_client.seed_properties(_SOURCE_HASH, {"piece_size": piece_length})

        # Candidate .torrent with a single root "CD1" → names won't match.
        candidate_torrent = make_torrent_bytes(
            name="Mixed.Release",
            files=[("CD1/track01.flac", 30_000_000), ("CD2/track01.flac", 30_000_000)],
            piece_length=piece_length,
        )
        injected_hash = _derive_injected_hash(candidate_torrent)

        candidate_url = "https://draupnirr.example.com/dl/mixed"
        fake_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        fake_transport.seed(candidate_url, candidate_torrent)

        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                _TRACKER_DRAUPNIRR: FakeTracker(
                    provider=_TRACKER_DRAUPNIRR,
                    transport=fake_transport,
                    results=[_candidate_result(download_url=candidate_url)],
                ),
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        cfg = make_config(tmp_path)
        svc = _build_service(cfg, store, fake_client, fake_registry)

        # -- Act --------------------------------------------------------------
        result = svc.check(_SOURCE_HASH)

        # -- Assert -----------------------------------------------------------
        # Mixed roots → files left as-is, name=item.name="Mixed.Release".
        # Candidate has same name + same file list → should MATCH.
        assert result.injected == [injected_hash]


# ===========================================================================
# Tests: self-candidate guard (sub-phase 10.2)
# ===========================================================================


class TestCheckSelfCandidate:
    """test_check_self_candidate_rejected (sub-phase 10.2)."""

    def test_self_candidate_rejected_no_inject_no_delete(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
    ) -> None:
        """Candidate bytes hash to source hash → rejected self_candidate, no inject/delete."""
        # -- Arrange ----------------------------------------------------------
        source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]
        candidate_torrent = make_torrent_bytes(
            name="Movie.2024.1080p.BluRay.x264-GROUP",
            files=source_files,
            piece_length=262144,
        )
        real_hash = _derive_injected_hash(candidate_torrent)

        item = _source_item(info_hash=real_hash)
        fake_client = FakeTorrentClient(completed=[item])
        fake_client.seed_files(real_hash, source_files)
        fake_client.seed_properties(real_hash, {"piece_size": 262144})

        candidate_url = "https://draupnirr.example.com/dl/self"
        fake_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        fake_transport.seed(candidate_url, candidate_torrent)

        rejected_events: list[CrossSeedRejected] = []
        bus = EventBus()
        bus.subscribe(CrossSeedRejected, lambda e: rejected_events.append(e))

        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                _TRACKER_DRAUPNIRR: FakeTracker(
                    provider=_TRACKER_DRAUPNIRR,
                    transport=fake_transport,
                    results=[_candidate_result(download_url=candidate_url)],
                ),
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        cfg = make_config(tmp_path)
        svc = _build_service(cfg, store, fake_client, fake_registry, event_bus=bus)

        # -- Act --------------------------------------------------------------
        result = svc.check(real_hash)

        # -- Assert -----------------------------------------------------------
        # Rejected with self_candidate, NO inject, NO delete.
        assert result.injected == []
        assert len(result.rejected) == 1
        _, rejected_tracker, rejected_reason = result.rejected[0]
        assert rejected_tracker == _TRACKER_DRAUPNIRR
        assert rejected_reason == "self_candidate"
        assert len(fake_client.injected) == 0
        assert len(fake_client.deleted) == 0

        # EventBus: CrossSeedRejected with reason=self_candidate emitted.
        self_rejections = [e for e in rejected_events if e.reason == "self_candidate"]
        assert len(self_rejections) == 1
        assert self_rejections[0].source_hash == real_hash


class TestOriginUnresolvedWarning:
    """test_origin_unresolved_logs_warning (sub-phase 10.2)."""

    def test_origin_unresolved_logs_warning(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Origin unresolvable (no known tracker tag) → warning logged."""
        # -- Arrange ----------------------------------------------------------
        item = _source_item(tags=["unknown_tracker"])
        source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]

        fake_client = FakeTorrentClient(completed=[item])
        fake_client.seed_files(_SOURCE_HASH, source_files)
        fake_client.seed_properties(_SOURCE_HASH, {"piece_size": 262144})

        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                _TRACKER_DRAUPNIRR: FakeTracker(provider=_TRACKER_DRAUPNIRR, results=[]),
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        cfg = make_config(tmp_path)
        svc = _build_service(cfg, store, fake_client, fake_registry)

        # -- Act --------------------------------------------------------------
        with caplog.at_level(logging.WARNING, logger="personalscraper.acquire.cross_seed"):
            svc.check(_SOURCE_HASH)

        # -- Assert -----------------------------------------------------------
        assert any("origin_unresolved" in record.message for record in caplog.records), (
            f"Expected origin_unresolved WARNING, got: {[r.message for r in caplog.records]}"
        )


class TestSelfDeleteAverted:
    """test_self_delete_averted_belt_and_braces (sub-phase 10.2)."""

    def test_self_delete_averted_belt_and_braces(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
    ) -> None:
        """Belt-and-braces: verify-failure, injected_hash==info_hash → delete averted.

        When _bencode_info_hash raises ValueError the early self-candidate guard
        is bypassed (hash_uncomputable).  The inject still returns the source's
        own hash (qBit dedup), and if verify fails, the delete guard must
        prevent deleting the source torrent itself.
        """
        # -- Arrange ----------------------------------------------------------
        import personalscraper.acquire.cross_seed as cs_module

        source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]
        candidate_torrent = make_torrent_bytes(
            name="Movie.2024.1080p.BluRay.x264-GROUP",
            files=source_files,
            piece_length=262144,
        )

        # Source item with progress < 1.0 so _verify_injection does NOT
        # find it as "completed" — the original item and the injected hash
        # share the same hash (simulating qBit Conflict409 dedup), so a
        # progress=1.0 source would falsely pass verification.
        item = _source_item(info_hash=_SOURCE_HASH, progress=0.5)
        fake_client = FakeTorrentClient(completed=[item])
        fake_client.seed_files(_SOURCE_HASH, source_files)
        fake_client.seed_properties(_SOURCE_HASH, {"piece_size": 262144})

        # Override inject: return _SOURCE_HASH (simulating qBit Conflict409
        # when injecting the same torrent) and do NOT add a completed entry
        # → verify never succeeds.
        def _inject_returns_source(
            torrent_bytes: bytes,
            *,
            save_path: str,
            recheck: bool = True,
            paused: bool = True,
        ) -> str:
            fake_client.injected.append((torrent_bytes, save_path, recheck, paused))
            fake_client.injected_hashes.append(_SOURCE_HASH)
            fake_client._files[_SOURCE_HASH] = fake_client._files.get(_SOURCE_HASH, [])
            fake_client._props[_SOURCE_HASH] = {"piece_size": 262144}
            return _SOURCE_HASH

        fake_client.inject = _inject_returns_source  # type: ignore[method-assign]

        # Monkeypatch _bencode_info_hash to raise ValueError → early guard bypassed.
        original_bencode = cs_module._bencode_info_hash  # type: ignore[attr-defined]
        cs_module._bencode_info_hash = lambda data: (_ for _ in ()).throw(  # type: ignore[attr-defined]
            ValueError("hash_uncomputable")
        )

        try:
            candidate_url = "https://draupnirr.example.com/dl/self-bb"
            fake_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
            fake_transport.seed(candidate_url, candidate_torrent)

            fake_registry = make_registry(
                {
                    _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                    _TRACKER_DRAUPNIRR: FakeTracker(
                        provider=_TRACKER_DRAUPNIRR,
                        transport=fake_transport,
                        results=[_candidate_result(download_url=candidate_url)],
                    ),
                },
                priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
            )

            cfg = make_config(tmp_path)
            clock_ticks = iter([0.0, 2.0, 130.0])  # verify timeout after 2nd poll
            sleep_log: list[float] = []

            svc = _build_service(
                cfg,
                store,
                fake_client,
                fake_registry,
                clock=lambda: next(clock_ticks),
                sleep=lambda s: sleep_log.append(s),
            )

            # -- Act ----------------------------------------------------------
            result = svc.check(_SOURCE_HASH)

            # -- Assert -------------------------------------------------------
            # Verify failed → rejected, but delete was NOT called.
            assert result.injected == []
            assert len(result.rejected) >= 1
            assert any(r[2] == "verify_timeout" for r in result.rejected)
            assert len(fake_client.deleted) == 0, (
                f"Delete was called but should have been averted: {fake_client.deleted}"
            )
        finally:
            cs_module._bencode_info_hash = original_bencode  # type: ignore[attr-defined]


# ===========================================================================
# Tests: fail-safe finalization + sweep isolation (sub-phase 10.3)
# ===========================================================================


class TestSweepInjectErrorIsolation:
    """test_sweep_inject_api_error_continues (sub-phase 10.3a)."""

    def test_sweep_inject_api_error_continues(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Inject raises ApiError on Nth item → check() rejects inject_failed, sweep continues.

        Before sub-phase 11.3, inject ApiError propagated out of check()
        and was caught by the sweep-level except (logged sweep_item_error,
        item not counted as checked).  After 11.3, check() catches
        ApiError from inject and converts it to a CrossSeedRejected with
        reason inject_failed — the item is counted as checked (it was
        successfully evaluated, just the injection was rejected).
        """
        # -- Arrange ----------------------------------------------------------
        source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]

        items = [
            _source_item(info_hash=f"hash{i:040d}", name=f"Movie.{i}.2024", save_path=f"/data/Movie.{i}.2024")
            for i in range(3)
        ]

        fake_client = FakeTorrentClient(completed=list(items))
        for i in range(3):
            fake_client.seed_files(f"hash{i:040d}", source_files)
            fake_client.seed_properties(f"hash{i:040d}", {"piece_size": 262144})

        candidate_bytes = [make_torrent_bytes(name=items[i].name, files=source_files) for i in range(3)]

        fake_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        for i, cb in enumerate(candidate_bytes):
            fake_transport.seed(f"https://draupnirr.example.com/dl/{i}", cb)

        fake_torrent_tracker = FakeTracker(
            provider=_TRACKER_DRAUPNIRR,
            transport=fake_transport,
            results=[
                _candidate_result(
                    provider=_TRACKER_DRAUPNIRR,
                    title=items[i].name,
                    download_url=f"https://draupnirr.example.com/dl/{i}",
                )
                for i in range(3)
            ],
        )

        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                _TRACKER_DRAUPNIRR: fake_torrent_tracker,
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        # Make inject fail on the second call (item index 1).
        inject_calls: list[int] = [0]
        original_inject = fake_client.inject

        def _inject_fail_on_nth(
            torrent_bytes: bytes,
            *,
            save_path: str,
            recheck: bool = True,
            paused: bool = True,
        ) -> str:
            inject_calls[0] += 1
            if inject_calls[0] == 2:
                raise ApiError(
                    provider=ProviderName.QBITTORRENT,
                    http_status=0,
                    message="test injection failure",
                )
            return original_inject(torrent_bytes, save_path=save_path, recheck=recheck, paused=paused)

        fake_client.inject = _inject_fail_on_nth  # type: ignore[method-assign]

        cfg = make_config(tmp_path, max_searches_per_day=10)
        svc = _build_service(cfg, store, fake_client, fake_registry)

        # -- Act --------------------------------------------------------------
        with caplog.at_level(logging.WARNING, logger="personalscraper.acquire.cross_seed"):
            result = svc.sweep()

        # -- Assert -----------------------------------------------------------
        # After 11.3, check() catches inject ApiError internally and converts
        # it to a rejected inject_failed — the item IS counted as checked
        # (the check completed, injection was just rejected).
        assert result.checked == 3  # All 3 items evaluated; item 1 rejected inject_failed.
        assert result.injected == 2  # Items 0 and 2 succeeded; item 1 rejected.
        assert result.quota_exhausted is False

        # inject_failed rejection logged at WARNING from inside check().
        assert any("inject_failed" in record.message for record in caplog.records), (
            f"Expected inject_failed in WARNING, got: {[r.message for r in caplog.records]}"
        )


class TestObligationWriteFailure:
    """test_obligation_write_fails_deletes_and_rejects (sub-phase 10.3b)."""

    def test_obligation_write_fails_deletes_and_rejects(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
    ) -> None:
        """Obligation store write raises → injection deleted, no CrossSeedInjected emitted."""
        # -- Arrange ----------------------------------------------------------
        item = _source_item()
        source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]
        candidate_torrent = make_torrent_bytes(
            name=item.name,
            files=source_files,
            piece_length=262144,
        )
        injected_hash = _derive_injected_hash(candidate_torrent)

        fake_client = FakeTorrentClient(completed=[item])
        fake_client.seed_files(_SOURCE_HASH, source_files)
        fake_client.seed_properties(_SOURCE_HASH, {"piece_size": 262144})

        candidate_url = "https://draupnirr.example.com/dl/123"
        fake_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        fake_transport.seed(candidate_url, candidate_torrent)

        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                _TRACKER_DRAUPNIRR: FakeTracker(
                    provider=_TRACKER_DRAUPNIRR,
                    transport=fake_transport,
                    results=[_candidate_result(download_url=candidate_url)],
                ),
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        injected_events: list[CrossSeedInjected] = []
        rejected_events: list[CrossSeedRejected] = []
        bus = EventBus()
        bus.subscribe(CrossSeedInjected, lambda e: injected_events.append(e))
        bus.subscribe(CrossSeedRejected, lambda e: rejected_events.append(e))

        cfg = make_config(tmp_path)
        svc = _build_service(cfg, store, fake_client, fake_registry, event_bus=bus)

        # Monkeypatch store.seed.add to raise after verification succeeds.
        with patch.object(store.seed, "add", side_effect=RuntimeError("disk full")):
            # -- Act ----------------------------------------------------------
            result = svc.check(_SOURCE_HASH)

        # -- Assert -----------------------------------------------------------
        # Not injected.
        assert result.injected == []

        # Rejected with obligation_write_failed.
        assert len(result.rejected) == 1
        _, rejected_tracker, rejected_reason = result.rejected[0]
        assert rejected_tracker == _TRACKER_DRAUPNIRR
        assert rejected_reason == "obligation_write_failed"

        # Injection deleted (delete_files=False).
        assert any(h == injected_hash and not df for h, df in fake_client.deleted), (
            f"Expected delete of {injected_hash}, got: {fake_client.deleted}"
        )

        # No CrossSeedInjected emitted.
        assert len(injected_events) == 0

        # CrossSeedRejected with obligation_write_failed emitted.
        ob_failures = [e for e in rejected_events if e.reason == "obligation_write_failed"]
        assert len(ob_failures) == 1
        assert ob_failures[0].info_hash == injected_hash
        assert ob_failures[0].source_hash == _SOURCE_HASH


class TestResumeFailureKeepsObligation:
    """test_resume_fails_keeps_obligation_and_emits_event (sub-phase 10.3c)."""

    def test_resume_fails_keeps_obligation_and_emits_event(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Resume raises → obligation kept, ERROR logged, CrossSeedInjected still emitted."""
        # -- Arrange ----------------------------------------------------------
        item = _source_item()
        source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]
        candidate_torrent = make_torrent_bytes(
            name=item.name,
            files=source_files,
            piece_length=262144,
        )
        injected_hash = _derive_injected_hash(candidate_torrent)

        fake_client = FakeTorrentClient(completed=[item])
        fake_client.seed_files(_SOURCE_HASH, source_files)
        fake_client.seed_properties(_SOURCE_HASH, {"piece_size": 262144})

        candidate_url = "https://draupnirr.example.com/dl/123"
        fake_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        fake_transport.seed(candidate_url, candidate_torrent)

        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                _TRACKER_DRAUPNIRR: FakeTracker(
                    provider=_TRACKER_DRAUPNIRR,
                    transport=fake_transport,
                    results=[_candidate_result(download_url=candidate_url)],
                ),
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        injected_events: list[CrossSeedInjected] = []
        bus = EventBus()
        bus.subscribe(CrossSeedInjected, lambda e: injected_events.append(e))

        cfg = make_config(
            tmp_path,
            tracker_providers={
                _TRACKER_C411: _tracker_provider(),
                _TRACKER_DRAUPNIRR: _tracker_provider(min_seed_time=86_400, min_ratio=1.5),
            },
            tracker_priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        # Override resume to raise.
        original_resume = fake_client.resume

        def _resume_raises(hash: str) -> None:
            fake_client.resumed.append(hash)
            raise ApiError(
                provider=ProviderName.QBITTORRENT,
                http_status=0,
                message="test resume failure",
            )

        fake_client.resume = _resume_raises  # type: ignore[method-assign]

        svc = _build_service(cfg, store, fake_client, fake_registry, event_bus=bus)

        # -- Act --------------------------------------------------------------
        with caplog.at_level(logging.ERROR, logger="personalscraper.acquire.cross_seed"):
            result = svc.check(_SOURCE_HASH)

        # Restore original resume.
        fake_client.resume = original_resume  # type: ignore[method-assign]

        # -- Assert -----------------------------------------------------------
        # Injection counted as success despite resume failure.
        assert result.injected == [injected_hash]

        # Stranded paused injection logged at ERROR.
        assert any("stranded_paused_injection" in record.message for record in caplog.records), (
            f"Expected stranded_paused_injection ERROR, got: {[r.message for r in caplog.records]}"
        )

        # CrossSeedInjected emitted.
        assert len(injected_events) == 1
        assert injected_events[0].info_hash == injected_hash
        assert injected_events[0].source_tracker == _TRACKER_DRAUPNIRR

        # Obligation persisted.
        obligations = store.seed.find_active_under(Path(item.save_path))
        assert len(obligations) == 1
        assert obligations[0].info_hash == injected_hash


# ===========================================================================
# Tests: _media_type_for()
# ===========================================================================


class TestMediaTypeFor:
    """Unit tests for :func:`~personalscraper.acquire.cross_seed._media_type_for`."""

    def test_episode_style_name_returns_tv(self) -> None:
        """``"Show.S01E01.1080p.x264-GROUP"`` → :attr:`MediaType.TV`."""
        from personalscraper.acquire._cross_seed_support import _media_type_for

        result = _media_type_for("Show.S01E01.1080p.x264-GROUP")
        assert result == MediaType.TV

    def test_anime_style_name_returns_tv(self) -> None:
        """Anime episode pattern ``"[Group] Show - 01 (1080p)"`` → :attr:`MediaType.TV`."""
        from personalscraper.acquire._cross_seed_support import _media_type_for

        result = _media_type_for("[SubsPlease] Anime - 01 (1080p)")
        assert result == MediaType.TV

    def test_movie_style_name_returns_movie(self) -> None:
        """``"Movie.2024.1080p.BluRay.x264-GROUP"`` → :attr:`MediaType.MOVIE`."""
        from personalscraper.acquire._cross_seed_support import _media_type_for

        result = _media_type_for("Movie.2024.1080p.BluRay.x264-GROUP")
        assert result == MediaType.MOVIE

    def test_unknown_format_falls_back_to_movie(self) -> None:
        """A name guessit cannot classify → :attr:`MediaType.MOVIE` fallback."""
        from personalscraper.acquire._cross_seed_support import _media_type_for

        result = _media_type_for("SomeRandomFile.2024")
        assert result == MediaType.MOVIE

    def test_guessit_exception_falls_back_to_movie(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """When guessit raises an exception → :attr:`MediaType.MOVIE` fallback."""
        from personalscraper.acquire._cross_seed_support import _media_type_for

        def _raise(*args: object, **kwargs: object) -> None:
            raise RuntimeError("guessit failure")

        monkeypatch.setattr("personalscraper.acquire._cross_seed_support.guess", _raise)

        result = _media_type_for("Show.S01E01.1080p.x264-GROUP")
        assert result == MediaType.MOVIE


# ===========================================================================
# Tests: tracker-outage handling (sub-phase 10.7)
# ===========================================================================


class TestErroredTrackerNotRecorded:
    """test_errored_tracker_not_recorded_in_history (sub-phase 10.7a)."""

    def test_errored_tracker_not_recorded_search_history(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
    ) -> None:
        """Tracker that errors is NOT recorded in search history → retry possible.

        A tracker outage that suppresses retries for exclude_recent_search_days
        (3 d) is a silent data-loss bug.  Only trackers that actually succeeded
        (returned results or zero hits) should be recorded.
        """
        # -- Arrange ----------------------------------------------------------
        item = _source_item()
        source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]
        candidate_torrent = make_torrent_bytes(
            name=item.name,
            files=source_files,
            piece_length=262144,
        )

        fake_client = FakeTorrentClient(completed=[item])
        fake_client.seed_files(_SOURCE_HASH, source_files)
        fake_client.seed_properties(_SOURCE_HASH, {"piece_size": 262144})

        # draupnirr succeeds (has candidate), c411 errors.
        candidate_url = "https://draupnirr.example.com/dl/123"
        fake_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        fake_transport.seed(candidate_url, candidate_torrent)

        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                _TRACKER_DRAUPNIRR: FakeTracker(
                    provider=_TRACKER_DRAUPNIRR,
                    transport=fake_transport,
                    results=[_candidate_result(download_url=candidate_url)],
                ),
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )
        # c411 errors → no candidates from it, errored_names = ["c411"].
        fake_registry.seed_errored({_TRACKER_C411})

        cfg = make_config(tmp_path)
        svc = _build_service(cfg, store, fake_client, fake_registry)

        # -- Act --------------------------------------------------------------
        result = svc.check(_SOURCE_HASH)

        # -- Assert -----------------------------------------------------------
        # Injection succeeded via draupnirr (the non-errored tracker).
        assert len(result.injected) == 1

        # draupnirr (succeeded) IS recorded in search history.
        assert store.cross_seed.was_searched_recently(_SOURCE_HASH, _TRACKER_DRAUPNIRR, days=3) is True

        # c411 (errored) is NOT recorded → retry possible next check.
        assert store.cross_seed.was_searched_recently(_SOURCE_HASH, _TRACKER_C411, days=3) is False


class TestVerifyTimeoutConfig:
    """test_verify_timeout_s_default_and_used (sub-phase 10.7c)."""

    def test_verify_timeout_default_is_900(self) -> None:
        """Default ``verify_timeout_s`` is 900 (15 min), not the old 120 constant."""
        cfg = CrossSeedConfig()
        assert cfg.verify_timeout_s == 900, f"Expected default 900, got {cfg.verify_timeout_s}"

    def test_verify_timeout_below_30_rejected(self) -> None:
        """Values below 30 are rejected by pydantic validation."""
        from pydantic import ValidationError

        with pytest.raises(ValidationError):
            CrossSeedConfig(verify_timeout_s=10)

    def test_verify_timeout_above_7200_rejected(self) -> None:
        """Values above 7200 are rejected by pydantic validation."""
        from pydantic import ValidationError

        with pytest.raises(ValidationError):
            CrossSeedConfig(verify_timeout_s=8000)

    def test_verify_timeout_emits_reason_verify_timeout(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
    ) -> None:
        """Timeout during verify → rejection reason is ``verify_timeout``, not ``recheck_failed``."""
        # -- Arrange ----------------------------------------------------------
        item = _source_item()
        source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]
        candidate_torrent = make_torrent_bytes(
            name=item.name,
            files=source_files,
            piece_length=262144,
        )
        injected_hash = _derive_injected_hash(candidate_torrent)

        fake_client = FakeTorrentClient(completed=[item])
        fake_client.seed_files(_SOURCE_HASH, source_files)
        fake_client.seed_properties(_SOURCE_HASH, {"piece_size": 262144})

        # Override inject: do NOT add completed entry → verify never succeeds.
        def _inject_no_complete(
            torrent_bytes: bytes,
            *,
            save_path: str,
            recheck: bool = True,
            paused: bool = True,
        ) -> str:
            info_hash = _derive_injected_hash(torrent_bytes)
            fake_client.injected.append((torrent_bytes, save_path, recheck, paused))
            fake_client.injected_hashes.append(info_hash)
            fake_client._files[info_hash] = fake_client._files.get(_SOURCE_HASH, [])
            fake_client._props[info_hash] = {"piece_size": 262144}
            return info_hash

        fake_client.inject = _inject_no_complete  # type: ignore[method-assign]

        candidate_url = "https://draupnirr.example.com/dl/123"
        fake_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        fake_transport.seed(candidate_url, candidate_torrent)

        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                _TRACKER_DRAUPNIRR: FakeTracker(
                    provider=_TRACKER_DRAUPNIRR,
                    transport=fake_transport,
                    results=[_candidate_result(download_url=candidate_url)],
                ),
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        # Use a non-default verify_timeout_s to prove the config value is read.
        cfg = make_config(tmp_path, verify_timeout_s=60)
        clock_ticks = iter([0.0, 2.0, 65.0])  # deadline=60, tick 65 > 60 → timeout
        sleep_log: list[float] = []

        rejected_events: list[CrossSeedRejected] = []
        bus = EventBus()
        bus.subscribe(CrossSeedRejected, lambda e: rejected_events.append(e))

        svc = _build_service(
            cfg,
            store,
            fake_client,
            fake_registry,
            clock=lambda: next(clock_ticks),
            sleep=lambda s: sleep_log.append(s),
            event_bus=bus,
        )

        # -- Act --------------------------------------------------------------
        result = svc.check(_SOURCE_HASH)

        # -- Assert -----------------------------------------------------------
        # Rejection reason is verify_timeout, not recheck_failed.
        assert len(result.rejected) == 1
        _, _, rejected_reason = result.rejected[0]
        assert rejected_reason == "verify_timeout", f"Expected verify_timeout, got {rejected_reason}"

        # CrossSeedRejected with reason=verify_timeout emitted.
        timeout_rejections = [e for e in rejected_events if e.reason == "verify_timeout"]
        assert len(timeout_rejections) == 1
        assert timeout_rejections[0].info_hash == injected_hash


# ===========================================================================
# Tests: sub-phase 11.3 — inject/layout guards + self-delete + queried_names
# ===========================================================================


class TestCheckInjectApiError:
    """test_check_inject_api_error_rejected_inject_failed (11.3a)."""

    def test_inject_api_error_rejected_inject_failed(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
    ) -> None:
        """Inject raises ApiError → rejected inject_failed, check() continues."""
        # -- Arrange ----------------------------------------------------------
        item = _source_item()
        source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]

        fake_client = FakeTorrentClient(completed=[item])
        fake_client.seed_files(_SOURCE_HASH, source_files)
        fake_client.seed_properties(_SOURCE_HASH, {"piece_size": 262144})

        candidate_torrent = make_torrent_bytes(
            name=item.name,
            files=source_files,
            piece_length=262144,
        )
        candidate_url = "https://draupnirr.example.com/dl/123"
        fake_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        fake_transport.seed(candidate_url, candidate_torrent)

        # Override inject to raise ApiError.
        def _inject_raises_api_error(
            torrent_bytes: bytes,
            *,
            save_path: str,
            recheck: bool = True,
            paused: bool = True,
        ) -> str:
            raise ApiError(
                provider=ProviderName.QBITTORRENT,
                http_status=0,
                message="test inject failure",
            )

        fake_client.inject = _inject_raises_api_error  # type: ignore[method-assign]

        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                _TRACKER_DRAUPNIRR: FakeTracker(
                    provider=_TRACKER_DRAUPNIRR,
                    transport=fake_transport,
                    results=[_candidate_result(download_url=candidate_url)],
                ),
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        rejected_events: list[CrossSeedRejected] = []
        bus = EventBus()
        bus.subscribe(CrossSeedRejected, lambda e: rejected_events.append(e))

        cfg = make_config(tmp_path)
        svc = _build_service(cfg, store, fake_client, fake_registry, event_bus=bus)

        # -- Act --------------------------------------------------------------
        result = svc.check(_SOURCE_HASH)

        # -- Assert -----------------------------------------------------------
        # Not injected.
        assert result.injected == []
        # Rejected with inject_failed.
        assert len(result.rejected) == 1
        _, rejected_tracker, rejected_reason = result.rejected[0]
        assert rejected_tracker == _TRACKER_DRAUPNIRR
        assert rejected_reason == "inject_failed"

        # CrossSeedRejected with reason=inject_failed emitted.
        inject_failures = [e for e in rejected_events if e.reason == "inject_failed"]
        assert len(inject_failures) == 1
        assert inject_failures[0].tracker == _TRACKER_DRAUPNIRR
        assert inject_failures[0].source_hash == _SOURCE_HASH


class TestCheckInjectValueError:
    """test_check_inject_value_error_rejected_inject_failed (11.3a — ValueError variant)."""

    def test_inject_value_error_rejected_inject_failed(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
    ) -> None:
        """Inject raises ValueError → rejected inject_failed, check() continues."""
        # -- Arrange ----------------------------------------------------------
        item = _source_item()
        source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]

        fake_client = FakeTorrentClient(completed=[item])
        fake_client.seed_files(_SOURCE_HASH, source_files)
        fake_client.seed_properties(_SOURCE_HASH, {"piece_size": 262144})

        candidate_torrent = make_torrent_bytes(
            name=item.name,
            files=source_files,
            piece_length=262144,
        )
        candidate_url = "https://draupnirr.example.com/dl/123"
        fake_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        fake_transport.seed(candidate_url, candidate_torrent)

        # Override inject to raise ValueError (simulating hash_uncomputable in inject).
        def _inject_raises_value_error(
            torrent_bytes: bytes,
            *,
            save_path: str,
            recheck: bool = True,
            paused: bool = True,
        ) -> str:
            raise ValueError("hash_uncomputable")

        fake_client.inject = _inject_raises_value_error  # type: ignore[method-assign]

        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                _TRACKER_DRAUPNIRR: FakeTracker(
                    provider=_TRACKER_DRAUPNIRR,
                    transport=fake_transport,
                    results=[_candidate_result(download_url=candidate_url)],
                ),
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        rejected_events: list[CrossSeedRejected] = []
        bus = EventBus()
        bus.subscribe(CrossSeedRejected, lambda e: rejected_events.append(e))

        cfg = make_config(tmp_path)
        svc = _build_service(cfg, store, fake_client, fake_registry, event_bus=bus)

        # -- Act --------------------------------------------------------------
        result = svc.check(_SOURCE_HASH)

        # -- Assert -----------------------------------------------------------
        assert result.injected == []
        assert len(result.rejected) == 1
        _, rejected_tracker, rejected_reason = result.rejected[0]
        assert rejected_tracker == _TRACKER_DRAUPNIRR
        assert rejected_reason == "inject_failed"

        inject_failures = [e for e in rejected_events if e.reason == "inject_failed"]
        assert len(inject_failures) == 1
        assert inject_failures[0].tracker == _TRACKER_DRAUPNIRR
        assert inject_failures[0].source_hash == _SOURCE_HASH


class TestCheckEmptyFileList:
    """test_check_empty_file_list_skips (11.3b)."""

    def test_empty_file_list_skips_no_raise(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
    ) -> None:
        """Empty list_files → TorrentLayout ValueError → _build_local_layout returns None → skipped."""
        # -- Arrange ----------------------------------------------------------
        item = _source_item()

        fake_client = FakeTorrentClient(completed=[item])
        # Seed empty file list — TorrentLayout.__post_init__ raises ValueError
        # for empty files, but _build_local_layout catches it and returns None.
        fake_client.seed_files(_SOURCE_HASH, [])
        fake_client.seed_properties(_SOURCE_HASH, {"piece_size": 262144})

        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                _TRACKER_DRAUPNIRR: FakeTracker(provider=_TRACKER_DRAUPNIRR, results=[]),
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        cfg = make_config(tmp_path)
        svc = _build_service(cfg, store, fake_client, fake_registry)

        # -- Act --------------------------------------------------------------
        result = svc.check(_SOURCE_HASH)

        # -- Assert -----------------------------------------------------------
        # Skipped (local layout is None) — no raise, no crash.
        assert result.skipped is True
        assert result.skip_reason == "no_piece_size"
        assert result.injected == []


class TestObligationWriteFailSelfHash:
    """test_obligation_write_fail_self_hash_no_delete (11.3c)."""

    def test_obligation_write_fail_self_hash_no_delete(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Obligation write fails AND injected_hash == source_hash → delete averted."""
        # -- Arrange ----------------------------------------------------------
        item = _source_item()
        source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]
        candidate_torrent = make_torrent_bytes(
            name=item.name,
            files=source_files,
            piece_length=262144,
        )

        fake_client = FakeTorrentClient(completed=[item])
        fake_client.seed_files(_SOURCE_HASH, source_files)
        fake_client.seed_properties(_SOURCE_HASH, {"piece_size": 262144})

        # Override inject to return _SOURCE_HASH (simulating qBit Conflict409).
        def _inject_returns_source(
            torrent_bytes: bytes,
            *,
            save_path: str,
            recheck: bool = True,
            paused: bool = True,
        ) -> str:
            fake_client.injected.append((torrent_bytes, save_path, recheck, paused))
            fake_client.injected_hashes.append(_SOURCE_HASH)
            fake_client._files[_SOURCE_HASH] = fake_client._files.get(_SOURCE_HASH, [])
            fake_client._props[_SOURCE_HASH] = {"piece_size": 262144}
            return _SOURCE_HASH

        fake_client.inject = _inject_returns_source  # type: ignore[method-assign]

        candidate_url = "https://draupnirr.example.com/dl/self-ob"
        fake_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        fake_transport.seed(candidate_url, candidate_torrent)

        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                _TRACKER_DRAUPNIRR: FakeTracker(
                    provider=_TRACKER_DRAUPNIRR,
                    transport=fake_transport,
                    results=[_candidate_result(download_url=candidate_url)],
                ),
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        cfg = make_config(tmp_path)
        svc = _build_service(cfg, store, fake_client, fake_registry)

        # Monkeypatch store.seed.add to raise after verification succeeds.
        with patch.object(store.seed, "add", side_effect=RuntimeError("disk full")):
            with caplog.at_level(logging.ERROR, logger="personalscraper.acquire.cross_seed"):
                # -- Act ----------------------------------------------------------
                result = svc.check(_SOURCE_HASH)

        # -- Assert -----------------------------------------------------------
        # Rejected with obligation_write_failed.
        assert len(result.rejected) == 1
        _, _, rejected_reason = result.rejected[0]
        assert rejected_reason == "obligation_write_failed"

        # NO delete was called (self-delete averted).
        assert len(fake_client.deleted) == 0, (
            f"Delete was called but self-delete guard should have averted it: {fake_client.deleted}"
        )

        # self_delete_averted logged at ERROR.
        assert any("self_delete_averted" in record.message for record in caplog.records), (
            f"Expected self_delete_averted ERROR, got: {[r.message for r in caplog.records]}"
        )


class TestTrackerAbsentFromRegistryNotRecorded:
    """test_tracker_absent_from_registry_not_recorded (11.3d)."""

    def test_tracker_absent_from_registry_not_recorded(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
    ) -> None:
        """Tracker in remaining but absent from registry → NOT recorded as searched.

        When a tracker is not registered (client None in the registry), it
        never appears in queried_names.  The record_search filter must skip
        it — otherwise it gets a false 3-day lockout.
        """
        # -- Arrange ----------------------------------------------------------
        item = _source_item()
        source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]

        fake_client = FakeTorrentClient(completed=[item])
        fake_client.seed_files(_SOURCE_HASH, source_files)
        fake_client.seed_properties(_SOURCE_HASH, {"piece_size": 262144})

        # Only c411 is registered — draupnirr is absent (client None in
        # FakeRegistry).  c411 is origin (excluded from remaining),
        # draupnirr is in remaining but not in queried_names.
        fake_registry = make_registry(
            {_TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[])},
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        cfg = make_config(tmp_path)
        svc = _build_service(cfg, store, fake_client, fake_registry)

        # -- Act --------------------------------------------------------------
        result = svc.check(_SOURCE_HASH)

        # -- Assert -----------------------------------------------------------
        # No candidates from any tracker → no injection.
        assert result.injected == []

        # draupnirr was in remaining but NOT in queried_names → NOT recorded.
        assert store.cross_seed.was_searched_recently(_SOURCE_HASH, _TRACKER_DRAUPNIRR, days=3) is False, (
            "draupnirr should NOT be recorded as searched — it was never queried (client None)"
        )

        # c411 is origin → excluded from remaining → never recorded either.
        assert store.cross_seed.was_searched_recently(_SOURCE_HASH, _TRACKER_C411, days=3) is False


# ===========================================================================
# Tests: sub-phase 11.4 — sweep item-error accounting + throttle-hole fix
# ===========================================================================


class TestSweepItemErrors:
    """test_sweep_item_errors_counted_and_throttle_holds (11.4a)."""

    def test_one_item_raises_item_errors_counted_quota_consumed(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """One item's search raises in sweep → item_errors=1, quota consumed, throttle holds.

        ``check`` claims its quota unit and waits out the delay before it searches, so a search that
        raises has been counted and the next torrent still waits: errors cannot fast-iterate.
        """
        # -- Arrange ----------------------------------------------------------
        source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]

        items = [
            _source_item(info_hash=f"hash{i:040d}", name=f"Movie.{i}.2024", save_path=f"/data/Movie.{i}.2024")
            for i in range(3)
        ]

        fake_client = FakeTorrentClient(completed=list(items))
        for i in range(3):
            fake_client.seed_files(f"hash{i:040d}", source_files)
            fake_client.seed_properties(f"hash{i:040d}", {"piece_size": 262144})

        candidate_bytes = [make_torrent_bytes(name=items[i].name, files=source_files) for i in range(3)]

        fake_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        for i, cb in enumerate(candidate_bytes):
            fake_transport.seed(f"https://draupnirr.example.com/dl/{i}", cb)

        fake_torrent_tracker = FakeTracker(
            provider=_TRACKER_DRAUPNIRR,
            transport=fake_transport,
            results=[
                _candidate_result(
                    provider=_TRACKER_DRAUPNIRR,
                    title=items[i].name,
                    download_url=f"https://draupnirr.example.com/dl/{i}",
                )
                for i in range(3)
            ],
        )

        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                _TRACKER_DRAUPNIRR: fake_torrent_tracker,
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        # Make the tracker search raise on its second call (item index 1).
        search_calls = [0]
        original_search = fake_registry.search_candidates

        def _search_raises_on_nth(*args: Any, **kwargs: Any) -> SearchOutcome:
            search_calls[0] += 1
            if search_calls[0] == 2:
                raise RuntimeError("simulated transient error")
            return original_search(*args, **kwargs)

        cfg = make_config(tmp_path, max_searches_per_day=10)
        sleep_log: list[float] = []
        svc = _build_service(cfg, store, fake_client, fake_registry, sleep=lambda s: sleep_log.append(s))

        # -- Act --------------------------------------------------------------
        with (
            patch.object(fake_registry, "search_candidates", _search_raises_on_nth),
            caplog.at_level(logging.ERROR, logger="personalscraper.acquire.cross_seed"),
        ):
            result = svc.sweep()

        # -- Assert -----------------------------------------------------------
        # Item 0 succeeded, item 1 errored, item 2 succeeded.
        assert result.checked == 2  # Two items returned normally.
        assert result.injected == 2  # Both successful checks injected.
        assert result.item_errors == 1  # One item raised.
        assert result.quota_exhausted is False

        # sweep_item_error logged at ERROR.
        assert any("sweep_item_error" in record.message for record in caplog.records), (
            f"Expected sweep_item_error ERROR, got: {[r.message for r in caplog.records]}"
        )

        # Throttle holds: sleep was called between items (at least 2 sleeps for
        # 3 items where none were skipped).  Before the fix, need_sleep was
        # never set on error paths, so the loop would fast-iterate without delay.
        assert len(sleep_log) >= 2, f"Expected >= 2 sleeps (throttle held), got {len(sleep_log)}"

        # Quota was consumed for all 3 items (including the errored one).
        # daily_searches_remaining starts at 10; 3 quota units consumed → 7 remaining.
        assert store.cross_seed.daily_searches_remaining(10) == 7, (
            f"Expected 7 remaining (3 consumed), got {store.cross_seed.daily_searches_remaining(10)}"
        )

    def test_all_items_raise_checked_zero_item_errors_positive(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Every item raises → checked=0, item_errors>0 (total failure signal)."""
        # -- Arrange ----------------------------------------------------------
        source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]

        items = [
            _source_item(info_hash=f"hash{i:040d}", name=f"Movie.{i}.2024", save_path=f"/data/Movie.{i}.2024")
            for i in range(2)
        ]

        fake_client = FakeTorrentClient(completed=list(items))
        for i in range(2):
            fake_client.seed_files(f"hash{i:040d}", source_files)
            fake_client.seed_properties(f"hash{i:040d}", {"piece_size": 262144})

        candidate_bytes = [make_torrent_bytes(name=items[i].name, files=source_files) for i in range(2)]

        fake_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        for i, cb in enumerate(candidate_bytes):
            fake_transport.seed(f"https://draupnirr.example.com/dl/{i}", cb)

        fake_torrent_tracker = FakeTracker(
            provider=_TRACKER_DRAUPNIRR,
            transport=fake_transport,
            results=[
                _candidate_result(
                    provider=_TRACKER_DRAUPNIRR,
                    title=items[i].name,
                    download_url=f"https://draupnirr.example.com/dl/{i}",
                )
                for i in range(2)
            ],
        )

        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                _TRACKER_DRAUPNIRR: fake_torrent_tracker,
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        # Make every check() call raise.
        import personalscraper.acquire.cross_seed as cs_module

        def _check_always_raises(self: Any, info_hash: str) -> CrossSeedResult:
            raise RuntimeError("simulated persistent error")

        cfg = make_config(tmp_path, max_searches_per_day=10)
        svc = _build_service(cfg, store, fake_client, fake_registry)

        # -- Act --------------------------------------------------------------
        with (
            patch.object(cs_module.CrossSeedService, "check", _check_always_raises),
            caplog.at_level(logging.ERROR, logger="personalscraper.acquire.cross_seed"),
        ):
            result = svc.sweep()

        # -- Assert -----------------------------------------------------------
        assert result.checked == 0  # No item returned normally.
        assert result.injected == 0
        assert result.item_errors == 2  # Both items errored.
        assert result.quota_exhausted is False

        # Both errors logged.
        error_count = sum(1 for r in caplog.records if "sweep_item_error" in r.message)
        assert error_count == 2, f"Expected 2 sweep_item_error, got {error_count}"


# ===========================================================================
# Tests: sub-phase 12.1 — media-type-scoped queryable trackers
# ===========================================================================


class TestCheckMediaTypeQueryableScope:
    """test_check_tracker_excluded_by_media_type_override_not_searched_not_recorded (12.1)."""

    def test_tracker_excluded_by_media_type_override_not_searched_not_recorded(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Tracker excluded from media-type priority → NOT searched, NOT recorded.

        When a ``priority_by_media_type`` override is a strict subset, a tracker
        that is enabled + ``cross_seed=True`` but excluded from the override is
        NOT a target for that media type.  It must not be searched, not recorded,
        and a second ``check()`` with all real targets excluded-recent must
        short-circuit via ``all_excluded_recent`` instead of re-searching.
        """
        # -- Arrange ----------------------------------------------------------
        item = _source_item()
        source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]
        candidate_torrent = make_torrent_bytes(
            name=item.name,
            files=source_files,
            piece_length=262144,
        )

        fake_client = FakeTorrentClient(completed=[item])
        fake_client.seed_files(_SOURCE_HASH, source_files)
        fake_client.seed_properties(_SOURCE_HASH, {"piece_size": 262144})

        # draupnirr has candidates (queryable for movies), "third" has candidates
        # too but is excluded from the movie priority override.
        candidate_url = "https://draupnirr.example.com/dl/123"
        fake_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        fake_transport.seed(candidate_url, candidate_torrent)

        third_url = "https://third.example.com/dl/456"
        fake_third_transport = FakeTransport(provider_name="third")

        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                _TRACKER_DRAUPNIRR: FakeTracker(
                    provider=_TRACKER_DRAUPNIRR,
                    transport=fake_transport,
                    results=[_candidate_result(download_url=candidate_url)],
                ),
                "third": FakeTracker(
                    provider="third",
                    transport=fake_third_transport,
                    results=[_candidate_result(provider="third", download_url=third_url)],
                ),
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR, "third"],
            priority_by_media_type={"movie": [_TRACKER_C411, _TRACKER_DRAUPNIRR]},
        )

        cfg = make_config(
            tmp_path,
            tracker_providers={
                _TRACKER_C411: _tracker_provider(),
                _TRACKER_DRAUPNIRR: _tracker_provider(),
                "third": _tracker_provider(),
            },
            tracker_priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR, "third"],
            tracker_priority_by_media_type={"movie": [_TRACKER_C411, _TRACKER_DRAUPNIRR]},
        )
        svc = _build_service(cfg, store, fake_client, fake_registry)

        # -- Act: first check -------------------------------------------------
        with caplog.at_level(logging.DEBUG, logger="personalscraper.acquire.cross_seed"):
            first = svc.check(_SOURCE_HASH)

        # -- Assert: first check ----------------------------------------------
        # Injection succeeded via draupnirr.
        assert len(first.injected) == 1

        # "third" was in eligible (enabled + cross_seed + not origin) but NOT
        # queryable for movies → dropped from remaining before search.
        # NOT recorded as searched.
        assert store.cross_seed.was_searched_recently(_SOURCE_HASH, "third", days=3) is False, (
            "third should NOT be recorded — it was excluded from movie priority override"
        )

        # draupnirr IS recorded as searched.
        assert store.cross_seed.was_searched_recently(_SOURCE_HASH, _TRACKER_DRAUPNIRR, days=3) is True

        # DEBUG log emitted for the dropped tracker.
        debug_messages = [r.message for r in caplog.records if r.levelno == logging.DEBUG]
        assert any("cross_seed_tracker_not_queryable_for_type" in msg for msg in debug_messages), (
            f"Expected cross_seed_tracker_not_queryable_for_type DEBUG, got: {debug_messages}"
        )

        # -- Act: second check ------------------------------------------------
        second = svc.check(_SOURCE_HASH)

        # -- Assert: second check ---------------------------------------------
        # draupnirr was recently searched → excluded from remaining.
        # third is not queryable for movies → excluded from remaining.
        # remaining empty → all_excluded_recent short-circuit fires.
        assert second.skipped is True, (
            f"Expected second check to skip, got skipped={second.skipped} reason={second.skip_reason}"
        )
        assert second.skip_reason == "all_excluded_recent"
        assert second.injected == []

    def test_default_config_no_override_queryable_for_returns_full_set(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
    ) -> None:
        """No priority_by_media_type override → queryable_for returns full eligible set.

        The default config path is unchanged — with no override, all eligible
        trackers are queryable and the existing happy-path behaviour is preserved.
        """
        # -- Arrange ----------------------------------------------------------
        item = _source_item()
        source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]
        candidate_torrent = make_torrent_bytes(
            name=item.name,
            files=source_files,
            piece_length=262144,
        )

        fake_client = FakeTorrentClient(completed=[item])
        fake_client.seed_files(_SOURCE_HASH, source_files)
        fake_client.seed_properties(_SOURCE_HASH, {"piece_size": 262144})

        candidate_url = "https://draupnirr.example.com/dl/123"
        fake_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        fake_transport.seed(candidate_url, candidate_torrent)

        # Default config: no priority_by_media_type override.
        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                _TRACKER_DRAUPNIRR: FakeTracker(
                    provider=_TRACKER_DRAUPNIRR,
                    transport=fake_transport,
                    results=[_candidate_result(download_url=candidate_url)],
                ),
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        cfg = make_config(tmp_path)
        svc = _build_service(cfg, store, fake_client, fake_registry)

        # -- Act --------------------------------------------------------------
        result = svc.check(_SOURCE_HASH)

        # -- Assert -----------------------------------------------------------
        # Default config: happy path unchanged — injection succeeds.
        assert len(result.injected) == 1
        assert result.skipped is False


# ===========================================================================
# Tests: sub-phase 13.1 — precise skip_reason
# ===========================================================================


class TestCheckNotQueryableForMediaType:
    """test_check_not_queryable_for_media_type_skip_reason (13.1)."""

    def test_not_queryable_for_media_type_when_no_eligible_tracker_is_queryable(
        self,
        tmp_path: Path,
        store: ConcreteAcquireStore,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """All eligible trackers excluded from media-type override → not_queryable_for_media_type.

        When the only eligible trackers are absent from the per-media-type
        priority override, the skip reason is ``not_queryable_for_media_type``
        — NOT ``all_excluded_recent`` because no eligible tracker was ever
        queryable for this media type.
        """
        # -- Arrange ----------------------------------------------------------
        item = _source_item()  # tagged c411 (origin)
        source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]

        fake_client = FakeTorrentClient(completed=[item])
        fake_client.seed_files(_SOURCE_HASH, source_files)
        fake_client.seed_properties(_SOURCE_HASH, {"piece_size": 262144})

        # draupnirr has candidates but is NOT in the movie priority override.
        candidate_torrent = make_torrent_bytes(
            name=item.name,
            files=source_files,
            piece_length=262144,
        )
        candidate_url = "https://draupnirr.example.com/dl/123"
        fake_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        fake_transport.seed(candidate_url, candidate_torrent)

        # "third" also has candidates but is NOT in the movie override.
        third_url = "https://third.example.com/dl/456"
        fake_third_transport = FakeTransport(provider_name="third")

        # movie override = [c411] only.  c411 is the origin → excluded
        # from eligible.  draupnirr + third are eligible but NOT queryable for
        # movies → remaining becomes empty at the media-type filter step.
        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                _TRACKER_DRAUPNIRR: FakeTracker(
                    provider=_TRACKER_DRAUPNIRR,
                    transport=fake_transport,
                    results=[_candidate_result(download_url=candidate_url)],
                ),
                "third": FakeTracker(
                    provider="third",
                    transport=fake_third_transport,
                    results=[_candidate_result(provider="third", download_url=third_url)],
                ),
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR, "third"],
            priority_by_media_type={"movie": [_TRACKER_C411]},
        )

        cfg = make_config(
            tmp_path,
            tracker_providers={
                _TRACKER_C411: _tracker_provider(),
                _TRACKER_DRAUPNIRR: _tracker_provider(),
                "third": _tracker_provider(),
            },
            tracker_priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR, "third"],
            tracker_priority_by_media_type={"movie": [_TRACKER_C411]},
        )
        svc = _build_service(cfg, store, fake_client, fake_registry)

        # -- Act: first check -------------------------------------------------
        with caplog.at_level(logging.DEBUG, logger="personalscraper.acquire.cross_seed"):
            first = svc.check(_SOURCE_HASH)

        # -- Assert: first check ----------------------------------------------
        # Skipped — NO eligible tracker is queryable for movies.
        assert first.skipped is True, f"Expected skipped, got skipped={first.skipped} reason={first.skip_reason}"
        assert first.skip_reason == "not_queryable_for_media_type", (
            f"Expected not_queryable_for_media_type, got: {first.skip_reason}"
        )
        assert first.injected == []

        # DEBUG log emitted for each dropped tracker.
        debug_messages = [r.message for r in caplog.records if r.levelno == logging.DEBUG]
        assert any("cross_seed_tracker_not_queryable_for_type" in msg for msg in debug_messages), (
            f"Expected cross_seed_tracker_not_queryable_for_type DEBUG, got: {debug_messages}"
        )

        # No search history recorded (trackers were dropped before search).
        assert store.cross_seed.was_searched_recently(_SOURCE_HASH, _TRACKER_DRAUPNIRR, days=3) is False
        assert store.cross_seed.was_searched_recently(_SOURCE_HASH, "third", days=3) is False

        # -- Act: second check ------------------------------------------------
        second = svc.check(_SOURCE_HASH)

        # -- Assert: second check ---------------------------------------------
        # Same reason on re-check — the media-type filter still drops everything.
        assert second.skipped is True
        assert second.skip_reason == "not_queryable_for_media_type", (
            f"Expected not_queryable_for_media_type on re-check, got: {second.skip_reason}"
        )


# ===========================================================================
# Client scope — the engine lists only the instance's own category
# ===========================================================================


def _shared_client_service(
    tmp_path: Path, store: ConcreteAcquireStore, torrent_config: Any
) -> tuple[CrossSeedService, list[str]]:
    """Build a service over a client holding a prod, an other-category and a preprod torrent.

    Args:
        tmp_path: Pytest temporary directory.
        store: Real acquire store.
        torrent_config: The ``config.torrent`` section the service reads its scope from.

    Returns:
        The service and the list recording every hash ``check`` is called with.
    """
    client = FakeTorrentClient(
        completed=[
            torrent(PROD_HASH, None),
            torrent(OTHER_CATEGORY_HASH, OTHER_CATEGORY),
            torrent(PREPROD_HASH, "tm-preprod"),
        ]
    )
    cfg = make_config(tmp_path).model_copy(update={"torrent": torrent_config})
    svc = _build_service(cfg, store, client, make_registry({}, priority=[]))
    checked: list[str] = []

    def _record(info_hash: str) -> CrossSeedResult:
        """Record the hash and answer an empty result."""
        checked.append(info_hash)
        return CrossSeedResult()

    svc.check = _record  # type: ignore[method-assign]
    return svc, checked


class TestClientScope:
    """The sweep and the source lookup see only the scope's category."""

    def test_sweep_under_scope_checks_only_its_own_torrent(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """Under a scope the sweep never searches for the other instance's torrent."""
        svc, checked = _shared_client_service(tmp_path, store, SCOPED_TORRENT_CONFIG)
        svc.sweep()
        assert checked == [PREPROD_HASH]

    def test_sweep_without_scope_checks_every_torrent(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """Characterisation: no scope, the sweep checks every torrent as today."""
        svc, checked = _shared_client_service(tmp_path, store, UNSCOPED_TORRENT_CONFIG)
        svc.sweep()
        assert sorted(checked) == sorted([PROD_HASH, OTHER_CATEGORY_HASH, PREPROD_HASH])

    def test_sweep_without_scope_skips_a_seed_pure_torrent_and_checks_an_untagged_one(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """Unscoped, the sweep leaves a ``seed-pure`` torrent alone and checks an untagged one."""
        seed_pure_item = torrent(PROD_HASH, None)
        seed_pure_item.tags = [SEED_PURE]
        untagged_item = torrent(OTHER_CATEGORY_HASH, None)
        untagged_item.tags = []
        client = FakeTorrentClient(completed=[seed_pure_item, untagged_item])
        cfg = make_config(tmp_path).model_copy(update={"torrent": UNSCOPED_TORRENT_CONFIG})
        svc = _build_service(cfg, store, client, make_registry({}, priority=[]))
        checked: list[str] = []

        def _record(info_hash: str) -> CrossSeedResult:
            """Record the hash and answer an empty result."""
            checked.append(info_hash)
            return CrossSeedResult()

        svc.check = _record  # type: ignore[method-assign]
        svc.sweep()
        assert checked == [OTHER_CATEGORY_HASH]

    def test_source_lookup_under_scope_ignores_the_other_instances_torrent(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """Under a scope a foreign hash is not a source; an own one is."""
        svc, _ = _shared_client_service(tmp_path, store, SCOPED_TORRENT_CONFIG)
        assert svc._find_completed(PROD_HASH) is None
        assert svc._find_completed(OTHER_CATEGORY_HASH) is None
        assert svc._find_completed(PREPROD_HASH) is not None

    def test_source_lookup_without_scope_finds_either_torrent(
        self, tmp_path: Path, store: ConcreteAcquireStore
    ) -> None:
        """Characterisation: no scope, both hashes are found."""
        svc, _ = _shared_client_service(tmp_path, store, UNSCOPED_TORRENT_CONFIG)
        assert svc._find_completed(PROD_HASH) is not None
        assert svc._find_completed(OTHER_CATEGORY_HASH) is not None
        assert svc._find_completed(PREPROD_HASH) is not None


class TestCrossSeedObligationOrigin:
    """K5: a verified injection's obligation names the torrent it was cross-seeded from."""

    def test_obligation_carries_cross_seed_of(self, tmp_path: Path, store: ConcreteAcquireStore) -> None:
        """The injected torrent's obligation row holds the origin's hash in ``cross_seed_of``."""
        item = _source_item()
        source_files = [("Movie.2024.1080p.BluRay.x264-GROUP.mkv", 2_000_000_000)]
        candidate_torrent = make_torrent_bytes(name=item.name, files=source_files, piece_length=262144)
        injected_hash = _derive_injected_hash(candidate_torrent)

        fake_client = FakeTorrentClient(completed=[item])
        fake_client.seed_files(_SOURCE_HASH, source_files)
        fake_client.seed_properties(_SOURCE_HASH, {"piece_size": 262144})
        candidate_url = "https://draupnirr.example.com/dl/123"
        fake_transport = FakeTransport(provider_name=_TRACKER_DRAUPNIRR)
        fake_transport.seed(candidate_url, candidate_torrent)
        fake_registry = make_registry(
            {
                _TRACKER_C411: FakeTracker(provider=_TRACKER_C411, results=[]),
                _TRACKER_DRAUPNIRR: FakeTracker(
                    provider=_TRACKER_DRAUPNIRR,
                    transport=fake_transport,
                    results=[_candidate_result(download_url=candidate_url)],
                ),
            },
            priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )
        cfg = make_config(
            tmp_path,
            tracker_providers={
                _TRACKER_C411: _tracker_provider(),
                _TRACKER_DRAUPNIRR: _tracker_provider(min_seed_time=86_400, min_ratio=1.5),
            },
            tracker_priority=[_TRACKER_C411, _TRACKER_DRAUPNIRR],
        )

        result = _build_service(cfg, store, fake_client, fake_registry, event_bus=EventBus()).check(_SOURCE_HASH)

        assert result.injected == [injected_hash]
        row = store._conn.execute(
            "SELECT cross_seed_of FROM seed_obligation WHERE info_hash = ?", (injected_hash,)
        ).fetchone()
        assert row is not None
        assert row[0] == _SOURCE_HASH
