"""Tests for ``ingest_one`` — the ingest step's kernel on one torrent (K4b P5a).

The batch ``run_ingest`` loops over ``ingest_one``; a tunnel calls it on its own
release. The outcome names what happened: transferred (with its destination),
deferred (with its :class:`DeferralReason`) or skipped.
"""

from pathlib import Path
from unittest.mock import MagicMock, patch

from personalscraper.core.event_bus import EventBus
from personalscraper.ingest import deferral
from personalscraper.ingest.ingest import IngestContext, ingest_one, run_ingest
from personalscraper.ingest.outcome import DeferralReason, OutcomeKind
from personalscraper.ingest.tracker import IngestTracker
from tests.fixtures.config import CANONICAL_STAGING_DIRS


def _config(tmp_path: Path, *, min_ratio: float = 0.0) -> MagicMock:
    """Build the minimal config ``ingest_one`` reads.

    Args:
        tmp_path: Staging root.
        min_ratio: The ratio threshold (0.0 disables the guard).

    Returns:
        A config mock with the staging layout and the ingest thresholds.
    """
    config = MagicMock()
    config.staging_dirs = CANONICAL_STAGING_DIRS
    config.paths.staging_dir = tmp_path
    config.paths.data_dir = tmp_path / "data"
    config.ingest.min_ratio = min_ratio
    config.ingest.force_copy = False
    config.thresholds.min_free_space_staging_gb = 0
    config.torrent.active_scope.return_value = None
    return config


def _torrent(name: str, torrent_hash: str, *, ratio: float = 2.0) -> MagicMock:
    """Build a completed torrent with no tags.

    Args:
        name: Torrent name.
        torrent_hash: Info hash.
        ratio: Live ratio.

    Returns:
        A torrent mock.
    """
    torrent = MagicMock()
    torrent.name = name
    torrent.hash = torrent_hash
    torrent.ratio = ratio
    torrent.tags = []
    return torrent


def _client(sources: dict[str, Path]) -> MagicMock:
    """Build a seeding torrent client serving each torrent's content path.

    Args:
        sources: Torrent name → its content path.

    Returns:
        A client mock.
    """
    client = MagicMock()
    client.get_content_path.side_effect = lambda torrent: sources[torrent.name]
    client.is_seeding.return_value = True
    return client


def _context(tmp_path: Path, config: MagicMock, client: MagicMock) -> IngestContext:
    """Build an ingest context over a real tracker in ``tmp_path``.

    Args:
        tmp_path: Staging root.
        config: The config mock.
        client: The torrent client mock.

    Returns:
        The context ``ingest_one`` runs in.
    """
    ingest_dir = tmp_path / "097-TEMP"
    ingest_dir.mkdir(exist_ok=True)
    return IngestContext(
        config=config,
        client=client,
        tracker=IngestTracker(tmp_path / "data" / "ingested_torrents.json"),
        event_bus=EventBus(),
        scope=None,
        ingest_dir=ingest_dir,
        staging_dir=tmp_path,
        dry_run=False,
    )


def _source(tmp_path: Path, name: str) -> Path:
    """Create a completed torrent's content in the client's download dir.

    Args:
        tmp_path: Root of the test tree.
        name: Torrent name.

    Returns:
        The content directory.
    """
    source = tmp_path / "complete" / name
    source.mkdir(parents=True)
    (source / "movie.mkv").write_bytes(b"\x00" * 64)
    return source


def test_a_completed_torrent_is_transferred_and_marked(tmp_path: Path) -> None:
    """One completed torrent → transferred to the ingest dir, and the tracker marks it."""
    config = _config(tmp_path)
    source = _source(tmp_path, "Movie (2024)")
    ctx = _context(tmp_path, config, _client({"Movie (2024)": source}))

    outcome = ingest_one(_torrent("Movie (2024)", "hash_a"), ctx)

    dest = tmp_path / "097-TEMP" / "Movie (2024)"
    assert outcome.kind is OutcomeKind.TRANSFERRED
    assert outcome.dest == dest
    assert (dest / "movie.mkv").exists()
    assert ctx.tracker.is_ingested("hash_a")
    assert ctx.tally.report.success_count == 1


def test_a_ratio_deferral_is_deferred_and_not_marked(tmp_path: Path) -> None:
    """A torrent under the ratio threshold → deferred(ratio_below_threshold), never marked."""
    config = _config(tmp_path, min_ratio=1.0)
    source = _source(tmp_path, "Low Ratio")
    ctx = _context(tmp_path, config, _client({"Low Ratio": source}))

    outcome = ingest_one(_torrent("Low Ratio", "hash_low", ratio=0.2), ctx)

    assert outcome.kind is OutcomeKind.DEFERRED
    assert outcome.reason is DeferralReason.RATIO_BELOW_THRESHOLD
    assert not ctx.tracker.is_ingested("hash_low")
    assert not (tmp_path / "097-TEMP" / "Low Ratio").exists()


def test_deferral_reasons_are_the_deferral_module_s() -> None:
    """The kernel's deferral reasons are the strings the watcher's deferral module classifies."""
    assert DeferralReason.RATIO_BELOW_THRESHOLD == deferral.REASON_RATIO
    assert DeferralReason.CONTENT_MISSING == deferral.REASON_CONTENT_MISSING
    assert DeferralReason.INSUFFICIENT_SPACE == deferral.REASON_INSUFFICIENT_SPACE


def test_the_batch_calls_the_kernel_once_per_torrent(tmp_path: Path) -> None:
    """``run_ingest`` over two completed torrents calls ``ingest_one`` once for each."""
    config = _config(tmp_path)
    sources = {"Movie A": _source(tmp_path, "Movie A"), "Movie B": _source(tmp_path, "Movie B")}
    client = _client(sources)
    client.get_completed.return_value = [_torrent("Movie A", "hash_a"), _torrent("Movie B", "hash_b")]
    client.get_all_hashes.return_value = {"hash_a", "hash_b"}

    from personalscraper.ingest import ingest as ingest_module

    with patch.object(ingest_module, "ingest_one", wraps=ingest_module.ingest_one) as spy:
        report = run_ingest(MagicMock(), config=config, event_bus=EventBus(), torrent_client=client)

    assert [call.args[0].hash for call in spy.call_args_list] == ["hash_a", "hash_b"]
    assert report.success_count == 2
