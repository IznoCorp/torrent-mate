"""Tests for the always-on SEED_PURE ingest skip (seed-pure feature, criteria 5-6).

Criterion 5 — golden: a completed torrent tagged seed-pure is skipped
(skip_count incremented, ItemProgressed emitted with reason='seed_pure',
no content resolution called).

Criterion 6 — ordering: a torrent that is both below-ratio AND seed-pure is
counted exactly once (the ratio check fires first; seed-pure never double-counts).
A non-tagged torrent is NOT skipped by the seed-pure check.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

from personalscraper.api.torrent._base import TorrentItem
from personalscraper.api.torrent.qbittorrent import QBitClient
from personalscraper.core.event_bus import EventBus
from personalscraper.core.tags import SEED_PURE
from personalscraper.ingest.ingest import run_ingest
from personalscraper.pipeline_events import ItemProgressed
from tests.fixtures.torrent_scope import (
    OTHER_CATEGORY_HASH,
    PREPROD_HASH,
    PROD_HASH,
    SCOPE,
    SCOPED_TORRENT_CONFIG,
    UNSCOPED_TORRENT_CONFIG,
    shared_client,
    torrent,
)


def _make_torrent(
    name: str,
    hash_: str,
    tags: list[str],
    ratio: float = 2.0,
    progress: float = 1.0,
) -> TorrentItem:
    """Build a minimal TorrentItem for ingest tests.

    Args:
        name: Torrent display name.
        hash_: Torrent info hash.
        tags: Tag labels carried by the torrent.
        ratio: Seed ratio (uploaded / downloaded).
        progress: Download progress (0.0 to 1.0).

    Returns:
        A TorrentItem populated with the given values.
    """
    return TorrentItem(
        hash=hash_,
        name=name,
        size_bytes=1024 * 1024 * 100,
        progress=progress,
        state="uploading",
        ratio=ratio,
        tags=tags,
    )


def _run_ingest(
    torrents: list[TorrentItem],
    min_ratio: float = 0.0,
    dry_run: bool = True,
) -> tuple[object, list[ItemProgressed]]:
    """Run run_ingest with a stub torrent client returning the given list.

    The stub's ``get_content_path`` raises ``AssertionError`` so any torrent
    reaching content resolution fails the test loudly — this is the guard that
    proves the seed-pure skip fires *before* content resolution.

    Args:
        torrents: Completed torrents the stub client returns.
        min_ratio: ``config.ingest.min_ratio`` value to use.
        dry_run: Whether to run in dry-run mode.

    Returns:
        A ``(report, emitted)`` pair where ``emitted`` collects every
        ``ItemProgressed`` event emitted during the run.
    """
    emitted: list[ItemProgressed] = []

    event_bus = EventBus()
    event_bus.subscribe(ItemProgressed, lambda e: emitted.append(e))

    mock_client = MagicMock()
    mock_client.get_completed.return_value = torrents
    mock_client.get_all_hashes.return_value = {t.hash for t in torrents}
    # get_content_path should NOT be called for seed-pure torrents
    mock_client.get_content_path.side_effect = AssertionError(
        "get_content_path called on a seed-pure torrent — skip failed"
    )

    mock_config = MagicMock()
    mock_config.torrent = UNSCOPED_TORRENT_CONFIG
    mock_config.ingest.min_ratio = min_ratio
    mock_config.paths.data_dir = Path("/tmp/test-ingest-seed-pure")
    mock_config.paths.staging_dir = Path("/tmp/test-staging")
    mock_config.thresholds.min_free_space_staging_gb = 0

    mock_settings = MagicMock()

    with (
        patch("personalscraper.ingest.ingest.staging_path", return_value=Path("/tmp/test-staging")),
        patch("personalscraper.ingest.ingest.find_ingest_dir", return_value="000-INGEST"),
        patch("personalscraper.ingest.ingest.IngestTracker") as mock_tracker_cls,
    ):
        mock_tracker = MagicMock()
        mock_tracker.is_ingested.return_value = False
        mock_tracker_cls.return_value = mock_tracker

        report = run_ingest(
            mock_settings,
            config=mock_config,
            event_bus=event_bus,
            dry_run=dry_run,
            torrent_client=mock_client,
        )

    return report, emitted


# ---------------------------------------------------------------------------
# Criterion 5 — golden: seed-pure torrent is skipped
# ---------------------------------------------------------------------------


def test_seed_pure_torrent_is_skipped() -> None:
    """A completed torrent tagged seed-pure is skipped: skip_count += 1."""
    torrent = _make_torrent("Ratio.Seed.2024", "aaa111", tags=[SEED_PURE])
    report, _ = _run_ingest([torrent])

    assert report.skip_count == 1, f"Expected skip_count=1, got {report.skip_count}"
    assert report.success_count == 0
    assert report.error_count == 0


def test_seed_pure_skip_emits_item_progressed_event() -> None:
    """Skipping a seed-pure torrent emits ItemProgressed(status='skipped', reason='seed_pure')."""
    torrent = _make_torrent("Ratio.Seed.2024", "aaa111", tags=[SEED_PURE])
    _, emitted = _run_ingest([torrent])

    skipped_events = [
        e
        for e in emitted
        if isinstance(e, ItemProgressed) and e.status == "skipped" and e.details.get("reason") == "seed_pure"
    ]
    assert len(skipped_events) == 1, (
        f"Expected exactly 1 ItemProgressed(status='skipped', reason='seed_pure'), "
        f"got {len(skipped_events)}. All events: {emitted}"
    )
    assert skipped_events[0].item == "Ratio.Seed.2024"
    assert skipped_events[0].step == "ingest"


def test_seed_pure_skip_does_not_call_get_content_path() -> None:
    """A seed-pure torrent is skipped before content resolution (get_content_path not called).

    The mock raises AssertionError if get_content_path is called — so this test
    failing means the skip is missing or fires too late.
    """
    torrent = _make_torrent("Ratio.Seed.2024", "aaa111", tags=[SEED_PURE])
    # _run_ingest's get_content_path.side_effect=AssertionError is the guard.
    # If the test reaches here without error, content resolution was correctly skipped.
    report, _ = _run_ingest([torrent])
    assert report.skip_count == 1


# ---------------------------------------------------------------------------
# Criterion 5 — non-tagged torrent is NOT skipped by the seed-pure check
# ---------------------------------------------------------------------------


def test_non_seed_pure_torrent_not_skipped_by_seed_check() -> None:
    """A torrent without the seed-pure tag is NOT skipped by the seed-pure check.

    We use a torrent with no tags — it should proceed past the seed-pure check.
    We stub get_content_path to return a non-existent path so it triggers the
    content-missing path, but skip_count is not incremented by the seed-pure check.
    """
    torrent = _make_torrent("Normal.Movie.2024", "bbb222", tags=[])

    emitted: list[ItemProgressed] = []
    event_bus = EventBus()
    event_bus.subscribe(ItemProgressed, lambda e: emitted.append(e))

    mock_client = MagicMock()
    mock_client.get_completed.return_value = [torrent]
    mock_client.get_all_hashes.return_value = {torrent.hash}
    mock_client.get_content_path.return_value = Path("/nonexistent/Normal.Movie.2024")

    mock_config = MagicMock()
    mock_config.torrent = UNSCOPED_TORRENT_CONFIG
    mock_config.ingest.min_ratio = 0.0
    mock_config.paths.data_dir = Path("/tmp/test-no-seed-skip")
    mock_config.paths.staging_dir = Path("/tmp/test-staging")
    mock_config.thresholds.min_free_space_staging_gb = 0

    with (
        patch("personalscraper.ingest.ingest.staging_path", return_value=Path("/tmp/test-staging")),
        patch("personalscraper.ingest.ingest.find_ingest_dir", return_value="000-INGEST"),
        patch("personalscraper.ingest.ingest.IngestTracker") as mock_tracker_cls,
    ):
        mock_tracker = MagicMock()
        mock_tracker.is_ingested.return_value = False
        mock_tracker_cls.return_value = mock_tracker

        run_ingest(
            MagicMock(),
            config=mock_config,
            event_bus=event_bus,
            dry_run=True,
            torrent_client=mock_client,
        )

    # get_content_path WAS called (torrent passed the seed-pure check)
    mock_client.get_content_path.assert_called_once()

    # No seed_pure skip event was emitted
    seed_pure_events = [e for e in emitted if e.details.get("reason") == "seed_pure"]
    assert len(seed_pure_events) == 0, f"Unexpected seed_pure skip events: {seed_pure_events}"


# ---------------------------------------------------------------------------
# Criterion 6 — ordering: below-ratio + seed-pure counted once (the triage fires first)
# ---------------------------------------------------------------------------


def test_seed_pure_and_below_ratio_counted_once() -> None:
    """A torrent that is both below-ratio AND seed-pure is counted exactly once.

    The triage fires first (rows 919, 988): a torrent kept for seeding is never the ingest's to take, so
    it does not wait on its ratio — deferred on the ratio, its request's closure never fired.
    skip_count == 1 (not 2).
    """
    # ratio=0.1, min_ratio=1.0 → the ratio would defer it, were the triage not asked first
    torrent = _make_torrent("Seed.And.Low.Ratio.2024", "ccc333", tags=[SEED_PURE], ratio=0.1)

    emitted: list[ItemProgressed] = []
    event_bus = EventBus()
    event_bus.subscribe(ItemProgressed, lambda e: emitted.append(e))

    mock_client = MagicMock()
    mock_client.get_completed.return_value = [torrent]
    mock_client.get_all_hashes.return_value = {torrent.hash}
    mock_client.get_content_path.side_effect = AssertionError("should not reach content resolution")

    mock_config = MagicMock()
    mock_config.torrent = UNSCOPED_TORRENT_CONFIG
    mock_config.ingest.min_ratio = 1.0  # the ratio check would fire
    mock_config.paths.data_dir = Path("/tmp/test-order")
    mock_config.paths.staging_dir = Path("/tmp/test-staging")
    mock_config.thresholds.min_free_space_staging_gb = 0

    with (
        patch("personalscraper.ingest.ingest.staging_path", return_value=Path("/tmp/test-staging")),
        patch("personalscraper.ingest.ingest.find_ingest_dir", return_value="000-INGEST"),
        patch("personalscraper.ingest.ingest.IngestTracker") as mock_tracker_cls,
    ):
        mock_tracker = MagicMock()
        mock_tracker.is_ingested.return_value = False
        mock_tracker_cls.return_value = mock_tracker

        report = run_ingest(
            MagicMock(),
            config=mock_config,
            event_bus=event_bus,
            dry_run=True,
            torrent_client=mock_client,
        )

    assert report.skip_count == 1, f"Expected skip_count=1 (counted once), got {report.skip_count}"

    # The reason is the triage's (seed_pure), NOT ratio_below_threshold
    ratio_events = [e for e in emitted if e.details.get("reason") == "ratio_below_threshold"]
    seed_pure_events = [e for e in emitted if e.details.get("reason") == "seed_pure"]
    assert len(seed_pure_events) == 1, f"Expected 1 seed_pure event (the triage fires first), got {seed_pure_events}"
    assert len(ratio_events) == 0, f"Expected 0 ratio_below_threshold events, got {ratio_events}"


# ---------------------------------------------------------------------------
# Client scope — the ingest reads only its own category of a shared client
# ---------------------------------------------------------------------------


def _ingest_over_shared_client(torrent_config: object) -> MagicMock:
    """Run a dry ingest over a client shared by several instances; return the client.

    Args:
        torrent_config: The ``config.torrent`` section the run reads its scope from.

    Returns:
        The mock client, whose ``get_content_path`` records which torrents were resolved.
    """
    client = shared_client()
    client.get_content_path.return_value = Path("/nonexistent/Movie")
    mock_config = MagicMock()
    mock_config.torrent = torrent_config
    mock_config.ingest.min_ratio = 0.0
    mock_config.paths.data_dir = Path("/tmp/test-ingest-scope")
    mock_config.paths.staging_dir = Path("/tmp/test-staging")
    mock_config.thresholds.min_free_space_staging_gb = 0
    with (
        patch("personalscraper.ingest.ingest.staging_path", return_value=Path("/tmp/test-staging")),
        patch("personalscraper.ingest.ingest.find_ingest_dir", return_value="000-INGEST"),
        patch("personalscraper.ingest.ingest.IngestTracker") as mock_tracker_cls,
    ):
        mock_tracker_cls.return_value.is_ingested.return_value = False
        run_ingest(MagicMock(), config=mock_config, event_bus=EventBus(), dry_run=True, torrent_client=client)
    return client


def test_ingest_under_scope_resolves_only_its_own_torrent() -> None:
    """Under a scope the other instance's torrent never reaches content resolution."""
    client = _ingest_over_shared_client(SCOPED_TORRENT_CONFIG)
    assert [c.args[0].hash for c in client.get_content_path.call_args_list] == [PREPROD_HASH]


def test_ingest_without_scope_resolves_every_completed_torrent() -> None:
    """Characterisation: no scope, every torrent is resolved as today."""
    client = _ingest_over_shared_client(UNSCOPED_TORRENT_CONFIG)
    resolved = {c.args[0].hash for c in client.get_content_path.call_args_list}
    # The run stops after two identical failures (no staging dir in this config), so the
    # third torrent is never reached; the two the other instances own are both resolved.
    assert {PROD_HASH, OTHER_CATEGORY_HASH} <= resolved


# ---------------------------------------------------------------------------
# Client scope — the ingest triages its own grabs and skips its seed-only cross-seeds
# ---------------------------------------------------------------------------


def _scoped_ingest(tags: list[str]) -> tuple[MagicMock, list[ItemProgressed]]:
    """Run a dry scoped ingest over one completed torrent of the scope's category.

    Args:
        tags: The torrent's tags.

    Returns:
        The mock client (``get_content_path`` records a resolved torrent) and the emitted events.
    """
    item = torrent(PREPROD_HASH, SCOPE.category, tags=tags)
    client = MagicMock(spec=QBitClient)
    client.get_completed.return_value = [item]
    client.get_by_category.return_value = [item]
    client.get_content_path.return_value = Path("/nonexistent/Movie")
    emitted: list[ItemProgressed] = []
    event_bus = EventBus()
    event_bus.subscribe(ItemProgressed, emitted.append)
    mock_config = MagicMock()
    mock_config.torrent = SCOPED_TORRENT_CONFIG
    mock_config.ingest.min_ratio = 0.0
    mock_config.paths.data_dir = Path("/tmp/test-ingest-scope")
    mock_config.paths.staging_dir = Path("/tmp/test-staging")
    mock_config.thresholds.min_free_space_staging_gb = 0
    with (
        patch("personalscraper.ingest.ingest.staging_path", return_value=Path("/tmp/test-staging")),
        patch("personalscraper.ingest.ingest.find_ingest_dir", return_value="000-INGEST"),
        patch("personalscraper.ingest.ingest.IngestTracker") as mock_tracker_cls,
    ):
        mock_tracker_cls.return_value.is_ingested.return_value = False
        run_ingest(MagicMock(), config=mock_config, event_bus=event_bus, dry_run=True, torrent_client=client)
    return client, emitted


def _skip_reasons(emitted: list[ItemProgressed]) -> list[object]:
    """Return the reason of every ``skipped`` event."""
    return [e.details.get("reason") for e in emitted if e.status == "skipped"]


def test_ingest_under_scope_ingests_own_grab_carrying_seed_pure() -> None:
    """Under a scope an own grab is ingested, though it carries the seed-pure v0 prod reads."""
    client, emitted = _scoped_ingest(["c411", *SCOPE.grab_tags])
    assert [c.args[0].hash for c in client.get_content_path.call_args_list] == [PREPROD_HASH]
    assert "seed_pure" not in _skip_reasons(emitted)


def test_ingest_under_scope_skips_own_seed_only_cross_seed() -> None:
    """Under a scope an own seed-only cross-seed is skipped before content resolution."""
    client, emitted = _scoped_ingest(list(SCOPE.cross_seed_tags))
    client.get_content_path.assert_not_called()
    assert _skip_reasons(emitted) == ["seed_only"]


def test_ingest_under_scope_skips_a_torrent_without_the_instance_tag() -> None:
    """Under a scope a torrent of the category without the instance tag is not this instance's."""
    client, emitted = _scoped_ingest(["c411"])
    client.get_content_path.assert_not_called()
    assert _skip_reasons(emitted) == ["not_own"]
