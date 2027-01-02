"""What the three read models' tests share (K5 P14): a fake client, a configuration, a store seeded on ``tmp_path``.

No real tracker, torrent client or provider is reached: the client is a fake holding fixed entries, and the
stores are ``acquire.db`` over a temporary directory.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from personalscraper.acquire.domain import (
    CrossSeedPublicationState,
    FollowedSeries,
    SeedObligation,
    SeedRuleName,
    WantedItem,
)
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent import TorrentUnreachableError
from personalscraper.api.torrent._base import TorrentErrorCode, TorrentItem
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import (
    TorrentConfig,
    TrackerConfig,
    TrackerEconomyConfig,
    TrackerProviderConfig,
)
from personalscraper.conf.models.config import Config
from personalscraper.core.identity import MediaRef
from tests.fixtures.torrent_scope import UNSCOPED_TORRENT_CONFIG

#: The clock every read model's test stands at.
NOW = 1_800_000_000

#: C411's seed-time floor, 72 hours.
FLOOR_S = 259_200

HASH_A = "a" * 40
HASH_B = "b" * 40
HASH_C = "c" * 40
HASH_D = "d" * 40
HASH_E = "e" * 40


class FakeClient:
    """A torrent client holding fixed entries and counting how often it is listed."""

    def __init__(self, items: list[TorrentItem]) -> None:
        """Hold the entries.

        Args:
            items: The torrents the client holds.
        """
        self.items = list(items)
        self.listings = 0

    def get_completed(self) -> list[TorrentItem]:
        """Return the completed entries."""
        return [item for item in self.items if item.progress >= 1.0]

    def get_all_hashes(self) -> set[str]:
        """Count a listing and return every hash."""
        self.listings += 1
        return {item.hash for item in self.items}

    def every_torrent(self) -> list[TorrentItem]:
        """Count a listing and return every entry."""
        self.listings += 1
        return list(self.items)

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Return the held entries among *hashes*."""
        return [item for item in self.items if item.hash in hashes]


class UnreachableClient(FakeClient):
    """A client that does not answer."""

    def get_all_hashes(self) -> set[str]:
        """Refuse as an unreachable client does.

        Raises:
            TorrentUnreachableError: Always.
        """
        raise TorrentUnreachableError(provider="qbittorrent", http_status=0, message="down")

    def every_torrent(self) -> list[TorrentItem]:
        """Refuse as an unreachable client does.

        Raises:
            TorrentUnreachableError: Always.
        """
        raise TorrentUnreachableError(provider="qbittorrent", http_status=0, message="down")


class NoTunnels:
    """A tunnel repository that knows no torrent."""

    def by_hash(self, info_hash: str) -> None:
        """Return no tunnel.

        Args:
            info_hash: The torrent's hash.
        """
        return None

    def by_hashes(self, hashes: object) -> dict[str, object]:
        """Return no tunnel for any.

        Args:
            hashes: The torrents' hashes.
        """
        return {}


class Session:
    """The borrowing of a client, as ``shared_torrent_client`` is borrowed."""

    def __init__(self, client: FakeClient | None) -> None:
        """Hold the client to lend.

        Args:
            client: The client, ``None`` when none is configured.
        """
        self.client = client

    @contextmanager
    def __call__(self) -> Iterator[FakeClient | None]:
        """Lend the client.

        Yields:
            The client.
        """
        yield self.client


def entry(
    info_hash: str,
    *,
    name: str | None = None,
    tags: list[str] | None = None,
    tracker_url: str | None = None,
    progress: float = 1.0,
    ratio: float = 2.0,
    state: str = "uploading",
    category: str | None = None,
    content_path: Path | None = None,
    size_bytes: int = 1_000,
    seeding_time_s: int | None = None,
    completion_on: int | None = None,
    error_code: TorrentErrorCode | None = None,
) -> TorrentItem:
    """Build a client entry.

    Args:
        info_hash: Its hash.
        name: Its name.
        tags: Its tags.
        tracker_url: Its announce URL.
        progress: Download progress.
        ratio: The client's ratio.
        state: The client's raw state.
        category: Its category.
        content_path: Where its content sits.
        size_bytes: Its size.
        seeding_time_s: Seconds seeded.
        completion_on: When its download ended.
        error_code: The client's error, as a code.

    Returns:
        The entry.
    """
    return TorrentItem(
        hash=info_hash,
        name=name or f"release-{info_hash[:4]}",
        size_bytes=size_bytes,
        progress=progress,
        state=state,
        category=category,
        tags=tags or [],
        tracker_url=tracker_url,
        ratio=ratio,
        content_path=content_path,
        completion_on=completion_on,
        seeding_time_s=seeding_time_s,
        error_code=error_code,
    )


def trackers_config() -> TrackerConfig:
    """The configured trackers: C411 and digitalcore, the two claiming ones, and one with no client.

    Returns:
        The ``tracker`` section.
    """
    return TrackerConfig(
        providers={
            "c411": TrackerProviderConfig(
                enabled=True,
                economy=TrackerEconomyConfig(target_ratio=2.0, min_ratio=1.0, min_seed_time=FLOOR_S),
            ),
            "digitalcore": TrackerProviderConfig(enabled=True),
            "v3x": TrackerProviderConfig(enabled=True, cross_seed=True),
            "draupnirr": TrackerProviderConfig(enabled=False),
            "lacale": TrackerProviderConfig(enabled=True),
        }
    )


def config_with(base: Config, torrent: TorrentConfig = UNSCOPED_TORRENT_CONFIG, **updates: object) -> Config:
    """The synthetic configuration with the tests' trackers and torrent client.

    Args:
        base: The ``test_config`` fixture.
        torrent: The ``torrent`` section.
        **updates: Further sections to replace.

    Returns:
        The configuration.
    """
    return base.model_copy(update={"tracker": trackers_config(), "torrent": torrent, **updates})


class Stores:
    """``acquire.db`` on a temporary directory: one store to seed, and the opener the read models take."""

    def __init__(self, tmp_path: Path) -> None:
        """Build the database.

        Args:
            tmp_path: The test's temporary directory.
        """
        self._config = AcquireConfig(db_path=tmp_path / "acquire.db")
        self.seeding = build_acquire_store(self._config)

    def open(self) -> ConcreteAcquireStore:
        """Open the store as a read model does, one per call.

        Returns:
            The store.
        """
        return build_acquire_store(self._config)

    def close(self) -> None:
        """Release the seeding store."""
        self.seeding.close()

    def publication(
        self,
        state: CrossSeedPublicationState,
        *,
        source: str = HASH_A,
        tracker: str = "v3x",
        info_hash: str = HASH_B,
        site_hash: str | None = None,
        draft_id: str | None = "d1",
    ) -> None:
        """Bring a publication to a state by the store's own moves, sent at ``NOW - 100``.

        A draft state is saved at ``NOW - 100`` as ``draft_id``, and not found at ``NOW - 40``.

        Args:
            state: Where it ends.
            source: The origin's hash.
            tracker: The tracker.
            info_hash: The built torrent's hash.
            site_hash: The tracker's own hash, once it took it.
            draft_id: The draft's identifier a draft state records, ``None`` when nothing gave it.
        """
        drafted = state in ("draft", "draft_missing")
        rows = self.seeding.publications
        assert rows.prepare(
            source,
            tracker,
            title="Release",
            sheet_digest="digest",
            asked_by="account",
            at=NOW - 110,
            act="draft" if drafted else "publication",
        )
        if state == "prepared":
            return
        assert rows.built(source, tracker, info_hash)
        assert rows.claim_sending(source, tracker, NOW - 100)
        if state == "refused":
            assert rows.answered_refused(source, tracker, NOW - 90)
        elif state == "unanswered":
            assert rows.unanswered(source, tracker)
        elif state in ("sent", "listed"):
            assert rows.answered_sent(source, tracker, NOW - 90, site_hash=site_hash)
            if state == "listed":
                assert rows.listed(source, tracker)
        elif drafted:
            assert rows.drafted(source, tracker, draft_id=draft_id)
            if state == "draft_missing":
                assert rows.draft_missing(source, tracker, NOW - 40)

    def follow(
        self,
        title: str,
        *,
        ref: MediaRef | None = None,
        kind: str = "show",
        poster: str | None = None,
        original_title: str | None = None,
    ) -> int:
        """Add a followed medium.

        Args:
            title: Its title.
            ref: Its provider ids.
            kind: ``"show"`` or ``"movie"``.
            poster: Its card's poster.
            original_title: Its original title.

        Returns:
            The follow's id.
        """
        followed_id = self.seeding.follow.add(
            FollowedSeries(
                media_ref=ref or MediaRef(tvdb_id=81189),
                title=title,
                original_title=original_title,
                active=True,
                added_at=NOW,
                kind=kind,  # type: ignore[arg-type]
            )
        )
        if poster is not None:
            self.seeding.follow.merge_metadata(followed_id, poster_url=poster, overview=None, year=None)
        return followed_id

    def grabbed(
        self,
        info_hash: str,
        followed_id: int,
        *,
        kind: str = "episode",
        season: int | None = 1,
        episode: int | None = 10,
        ref: MediaRef | None = None,
        claimed_at: int = NOW,
    ) -> int:
        """Add a wanted row committed to a torrent.

        Args:
            info_hash: The torrent's hash.
            followed_id: Its follow.
            kind: ``"movie"``, ``"episode"`` or ``"season"``.
            season: Its season.
            episode: Its episode.
            ref: Its provider ids.
            claimed_at: When the grab that took it claimed the row.

        Returns:
            The wanted row's id.
        """
        wanted_id = self.seeding.wanted.add(
            WantedItem(
                media_ref=ref or MediaRef(tvdb_id=81189),
                kind=kind,  # type: ignore[arg-type]
                status="pending",
                enqueued_at=NOW,
                followed_id=followed_id,
                season=season,
                episode=episode,
            )
        )
        # As the grab does: a search concluded the row takeable, then the grab claims it and commits the hash.
        self.seeding.wanted.set_status(wanted_id, "available")
        self.seeding.wanted.claim_for_grab(wanted_id, claimed_at)
        self.seeding.wanted.mark_grabbed(wanted_id, info_hash)
        return wanted_id

    def obligation(
        self,
        info_hash: str,
        tracker: str = "c411",
        *,
        added_at: int = NOW - 1_000,
        min_seed_time_s: int = FLOOR_S,
        min_ratio: float = 1.0,
        dispatched_path: str | None = None,
        cross_seed_of: str | None = None,
        seed_rule: SeedRuleName | None = None,
    ) -> int:
        """Add a seed obligation.

        Args:
            info_hash: The torrent's hash.
            tracker: Who it is owed to.
            added_at: When it began.
            min_seed_time_s: The seed-time floor.
            min_ratio: The ratio floor.
            dispatched_path: Where the files went.
            cross_seed_of: The origin's hash of a cross-seed copy.
            seed_rule: The rule it was written under; ``None`` for a row written before migration 041.

        Returns:
            The obligation's id.
        """
        return self.seeding.seed.add(
            SeedObligation(
                info_hash=info_hash,
                source_tracker=tracker,
                min_seed_time_s=min_seed_time_s,
                min_ratio=min_ratio,
                added_at=added_at,
                dispatched_path=dispatched_path,
                cross_seed_of=cross_seed_of,
                seed_rule=seed_rule,
            )
        )


class KeeperFake:
    """A publisher that keeps drafts: only what a page needs, beside the capability's other members."""

    max_drafts = 1

    def drafts(self) -> tuple[()]:
        """Hold none."""
        return ()

    def save_draft(self, publication: object) -> None:
        """Never asked by a read."""
        raise AssertionError("a read saves nothing")

    def delete_draft(self, draft_id: str) -> bool:
        """Never asked by a read."""
        raise AssertionError("a read deletes nothing")

    def draft_url(self, draft_id: str | None) -> str:
        """Name the draft's page."""
        return f"https://tracker.invalid/drafts/{draft_id}"
