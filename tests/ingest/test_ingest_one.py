"""Tests for ``ingest_one`` — the ingest step's kernel on one torrent (K4b P5a).

The batch ``run_ingest`` loops over ``ingest_one``; a tunnel calls it on its own
release. The outcome names what happened: transferred (with its destination),
deferred (with its :class:`DeferralReason`) or skipped.
"""

import shutil
import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire.delete_authority import DeleteAuthority
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.entry_tracker import EntryTracker
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import (
    ProductionScope,
    TrackerConfig,
    TrackerEconomyConfig,
    TrackerProviderConfig,
)
from personalscraper.core.event_bus import EventBus
from personalscraper.ingest import deferral
from personalscraper.ingest.ingest import IngestContext, ingest_one, run_ingest
from personalscraper.ingest.outcome import DeferralReason, OutcomeKind
from personalscraper.ingest.tracker import IngestTracker
from tests.fixtures.config import CANONICAL_STAGING_DIRS


@pytest.fixture
def acquire_store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real acquire store on a temp ``acquire.db``, closed afterwards.

    Args:
        tmp_path: Root of the test tree.

    Yields:
        The store.
    """
    store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield store
    finally:
        store.close()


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


def _c411_resolver() -> EntryTracker:
    """The tracker resolver of a configuration where c411 declares its economy.

    Returns:
        The resolver: an untagged torrent runs on no configured tracker, so its rule is not unknown.
    """
    economy = TrackerEconomyConfig(target_ratio=2.0, min_seed_time=259_200)
    providers = {"c411": TrackerProviderConfig(enabled=True, economy=economy)}
    return EntryTracker(SimpleNamespace(tracker=TrackerConfig(providers=providers)))  # type: ignore[arg-type]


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


def test_a_ratio_deferral_carries_the_ratio_and_its_threshold(tmp_path: Path) -> None:
    """A ratio deferral names the live ratio and the threshold it is under."""
    config = _config(tmp_path, min_ratio=1.0)
    source = _source(tmp_path, "Low Ratio")
    ctx = _context(tmp_path, config, _client({"Low Ratio": source}))

    outcome = ingest_one(_torrent("Low Ratio", "hash_low", ratio=0.2), ctx)

    assert outcome.details == {"ratio": 0.2, "min_ratio": 1.0}


def test_absent_content_with_no_staged_copy_is_deferred_and_not_marked(tmp_path: Path) -> None:
    """Content path absent and no copy in staging → deferred(content_missing) with the path, never marked."""
    config = _config(tmp_path)
    missing = tmp_path / "complete" / "Gone (2024)"
    ctx = _context(tmp_path, config, _client({"Gone (2024)": missing}))

    outcome = ingest_one(_torrent("Gone (2024)", "hash_gone"), ctx)

    assert outcome.kind is OutcomeKind.DEFERRED
    assert outcome.reason is DeferralReason.CONTENT_MISSING
    assert outcome.details == {"path": str(missing)}
    assert outcome.dest is None
    assert not ctx.tracker.is_ingested("hash_gone")


def test_no_room_on_the_ingest_disk_is_deferred_and_not_marked(tmp_path: Path) -> None:
    """The ingest disk lacks room → deferred(insufficient_space) with the size and the floor, never marked."""
    config = _config(tmp_path)
    source = _source(tmp_path, "Big (2024)")
    ctx = _context(tmp_path, config, _client({"Big (2024)": source}))

    # A real copy (another volume): a same-volume clone would name the room it takes as well.
    with (
        patch("personalscraper.ingest.ingest._check_disk_space", return_value=False),
        patch("personalscraper.ingest.ingest._clones_in_place", return_value=False),
    ):
        outcome = ingest_one(_torrent("Big (2024)", "hash_big"), ctx)

    assert outcome.kind is OutcomeKind.DEFERRED
    assert outcome.reason is DeferralReason.INSUFFICIENT_SPACE
    assert outcome.details == {"size_bytes": 64, "min_free_gb": 0}
    assert not ctx.tracker.is_ingested("hash_big")
    assert not (tmp_path / "097-TEMP" / "Big (2024)").exists()


@pytest.mark.parametrize(
    ("clones", "kind"),
    [(True, OutcomeKind.TRANSFERRED), (False, OutcomeKind.DEFERRED)],
    ids=["same-volume-clone", "real-copy"],
)
def test_a_clone_on_the_same_volume_needs_only_the_floor(tmp_path: Path, clones: bool, kind: OutcomeKind) -> None:
    """A clone costs no free space: free space above the floor but below the content's size is enough."""
    config = _config(tmp_path)
    config.thresholds.min_free_space_staging_gb = 1
    source = _source(tmp_path, "The Rookie S01")
    ctx = _context(tmp_path, config, _client({"The Rookie S01": source}))
    usage = MagicMock(free=1024**3 + 10)

    with (
        patch("personalscraper.ingest.ingest.shutil.disk_usage", return_value=usage),
        patch("personalscraper.ingest.ingest._clones_in_place", return_value=clones),
    ):
        outcome = ingest_one(_torrent("The Rookie S01", "hash_rookie"), ctx)

    assert outcome.kind is kind


def test_a_clone_deferred_on_the_floor_names_the_room_it_takes(tmp_path: Path) -> None:
    """Below the floor a clone is deferred, naming that it takes no room (the space lift reads it)."""
    config = _config(tmp_path)
    source = _source(tmp_path, "The Rookie S01")
    ctx = _context(tmp_path, config, _client({"The Rookie S01": source}))

    with (
        patch("personalscraper.ingest.ingest._check_disk_space", return_value=False),
        patch("personalscraper.ingest.ingest._clones_in_place", return_value=True),
    ):
        outcome = ingest_one(_torrent("The Rookie S01", "hash_rookie"), ctx)

    assert outcome.reason is DeferralReason.INSUFFICIENT_SPACE
    assert outcome.details == {"size_bytes": 64, "min_free_gb": 0, "required_bytes": 0}


def test_a_failed_transfer_is_failed_and_not_marked(tmp_path: Path) -> None:
    """The transfer itself fails → failed(transfer failed), never marked."""
    config = _config(tmp_path)
    source = _source(tmp_path, "Broken (2024)")
    ctx = _context(tmp_path, config, _client({"Broken (2024)": source}))

    with patch("personalscraper.ingest.ingest.transfer_torrent", return_value=False):
        outcome = ingest_one(_torrent("Broken (2024)", "hash_broken"), ctx)

    assert outcome.kind is OutcomeKind.FAILED
    assert outcome.reason == "transfer failed"
    assert outcome.dest is None
    assert not ctx.tracker.is_ingested("hash_broken")


def test_a_copy_already_in_staging_is_skipped_with_its_place(
    tmp_path: Path, acquire_store: ConcreteAcquireStore
) -> None:
    """Content path absent but a copy staged → skipped(found_in_staging) with where it lives, and marked."""
    config = _config(tmp_path)
    staged = tmp_path / "001-MOVIES" / "Staged (2024)"
    staged.mkdir(parents=True)
    ctx = _context(tmp_path, config, _client({"Staged (2024)": tmp_path / "complete" / "Staged (2024)"}))
    ctx = replace(ctx, provenance=acquire_store.provenance)

    outcome = ingest_one(_torrent("Staged (2024)", "hash_staged"), ctx)

    assert outcome.kind is OutcomeKind.SKIPPED
    assert outcome.reason == "found_in_staging"
    assert outcome.dest == staged
    assert outcome.details is None
    assert ctx.tracker.is_ingested("hash_staged")
    assert acquire_store.provenance.hashes_under(str(staged)) == ["hash_staged"]


def test_a_destination_already_present_is_skipped_with_its_place(
    tmp_path: Path, acquire_store: ConcreteAcquireStore
) -> None:
    """The ingest destination already exists → skipped(already_exists) with the destination, and marked."""
    config = _config(tmp_path)
    source = _source(tmp_path, "Twice (2024)")
    ctx = _context(tmp_path, config, _client({"Twice (2024)": source}))
    present = tmp_path / "097-TEMP" / "Twice (2024)"
    shutil.copytree(source, present)  # a whole copy: only a verified one is already ingested
    ctx = replace(ctx, provenance=acquire_store.provenance)

    outcome = ingest_one(_torrent("Twice (2024)", "hash_twice"), ctx)

    assert outcome.kind is OutcomeKind.SKIPPED
    assert outcome.reason == "already_exists"
    assert outcome.dest == present
    assert ctx.tracker.is_ingested("hash_twice")
    assert acquire_store.provenance.hashes_under(str(present)) == ["hash_twice"]


@pytest.mark.parametrize(("running", "kept"), [(True, True), (False, True)])
def test_a_paused_origin_of_a_running_cross_seed_is_copied(
    tmp_path: Path, acquire_store: ConcreteAcquireStore, running: bool, kept: bool
) -> None:
    """No obligation and not seeding: an active pair makes it a copy (K6 P5), and so does no row at all.

    The ``(False, True)`` case: assertion reversed by the auditor's ruling A1 (no obligation row is
    « unknown », never « nothing owed »; it asserted a move).
    """
    if running:
        acquire_store.cross_seed_pairs.write_outcome(
            "hash_origin", "v3x", state="active", at=1_800_000_000, entry_hash="hash_entry"
        )
    source = _source(tmp_path, "Movie (2024)")
    client = _client({"Movie (2024)": source})
    client.is_seeding.return_value = False
    authority = DeleteAuthority(store=acquire_store, event_bus=EventBus())
    ctx = replace(_context(tmp_path, _config(tmp_path), client), seed_checker=authority)

    outcome = ingest_one(_torrent("Movie (2024)", "HASH_ORIGIN"), ctx)

    assert outcome.kind is OutcomeKind.TRANSFERRED
    assert (tmp_path / "097-TEMP" / "Movie (2024)" / "movie.mkv").exists()
    assert (source / "movie.mkv").exists() is kept


@pytest.mark.parametrize(
    ("reading", "copied"),
    [
        ("no_economy_block_no_row", True),
        ("rule_declared_no_row", True),
        ("store_unreadable", True),
        ("no_store", True),
        ("row_released", False),
        ("row_met", False),
    ],
)
def test_a_paused_torrent_is_moved_only_when_its_files_are_known_to_owe_nothing(
    tmp_path: Path,
    acquire_store: ConcreteAcquireStore,
    monkeypatch: pytest.MonkeyPatch,
    reading: str,
    copied: bool,
) -> None:
    """Audit A1: a torrent not seeding is moved only when its obligation row is released or met.

    No row (whether its tracker has an ``economy`` block or not), an absent store or a lookup that fails
    is not « nothing owed »: moving would remove the torrent from the client before its seed time, a
    hit-and-run. The economy model cannot declare « nothing owed » today, so only a row frees.
    """
    if reading in ("row_released", "row_met"):
        row_id = acquire_store.seed.add(
            SeedObligation(
                info_hash="hash_owing",
                source_tracker="c411",
                min_seed_time_s=259_200,
                min_ratio=1.0,
                added_at=1_800_000_000,
            )
        )
        if reading == "row_released":
            acquire_store.seed.release(row_id, 1_800_000_100, "removedHere")
        else:
            acquire_store.seed.mark_satisfied(row_id, 1_800_000_100, "seedTime")
    if reading == "store_unreadable":

        def _locked(info_hash: str) -> None:
            raise sqlite3.OperationalError("database is locked")

        monkeypatch.setattr(acquire_store.seed, "find_active_by_hash", _locked)
    source = _source(tmp_path, "Movie (2024)")
    client = _client({"Movie (2024)": source})
    client.is_seeding.return_value = False
    # c411 declares its economy in every case: its rows are read through it (row 832), and a declared
    # economy with no row is still UNKNOWN.
    economy = {"c411": TrackerEconomyConfig(target_ratio=1.0, min_seed_time=259_200)}
    # Wired as the composition wires it (rows 832, 647): without its tracker resolver nothing reads FREE.
    authority = DeleteAuthority(
        store=None if reading == "no_store" else acquire_store,
        economy=economy,
        event_bus=EventBus(),
        entry_tracker=_c411_resolver(),
    )
    ctx = replace(_context(tmp_path, _config(tmp_path), client), seed_checker=authority)

    torrent = _torrent("Movie (2024)", "hash_owing")
    torrent.tracker_url = None
    # [d95a32] point 5: added before the release, so a released row is of this torrent's life.
    torrent.added_on = datetime.fromtimestamp(1_799_999_000)
    outcome = ingest_one(torrent, ctx)

    assert outcome.kind is OutcomeKind.TRANSFERRED
    assert (tmp_path / "097-TEMP" / "Movie (2024)" / "movie.mkv").exists()
    assert (source / "movie.mkv").exists() is copied
    assert client.delete.called is not copied


# -- production's scope: a torrent added by hand is marked when it is taken ----------------------


def _production_context(tmp_path: Path, client: MagicMock, *, dry_run: bool = False) -> IngestContext:
    """Build an ingest context under production's scope.

    Args:
        tmp_path: Staging root.
        client: The torrent client mock.
        dry_run: Preview only.

    Returns:
        The context.
    """
    scope = ProductionScope(sandbox_categories=("tm-preprod", "tm-dev"))
    return replace(_context(tmp_path, _config(tmp_path), client), scope=scope, dry_run=dry_run)


def test_production_marks_the_hand_added_torrent_it_takes(tmp_path: Path) -> None:
    """Transferred, and tagged ``tm-prod``."""
    client = _client({"Film": _source(tmp_path, "Film")})
    torrent = _torrent("Film", "a" * 40)
    torrent.category = None

    outcome = ingest_one(torrent, _production_context(tmp_path, client))

    assert outcome.kind is OutcomeKind.TRANSFERRED
    client.add_tags.assert_called_once_with("a" * 40, ["tm-prod"])


def test_production_marks_nothing_already_marked_nor_on_a_preview(tmp_path: Path) -> None:
    """A torrent carrying the tag is left as it is, and a dry run writes nothing."""
    client = _client({"Film": _source(tmp_path, "Film"), "Other": _source(tmp_path, "Other")})
    marked = _torrent("Film", "a" * 40)
    marked.category, marked.tags = None, ["tm-prod"]
    previewed = _torrent("Other", "b" * 40)
    previewed.category = None

    ingest_one(marked, _production_context(tmp_path, client))
    ingest_one(previewed, _production_context(tmp_path, client, dry_run=True))

    client.add_tags.assert_not_called()


def test_a_tag_the_client_refuses_does_not_fail_the_ingest(tmp_path: Path) -> None:
    """The media is taken all the same."""
    client = _client({"Film": _source(tmp_path, "Film")})
    client.add_tags.side_effect = RuntimeError("client away")
    torrent = _torrent("Film", "a" * 40)
    torrent.category = None

    outcome = ingest_one(torrent, _production_context(tmp_path, client))

    assert outcome.kind is OutcomeKind.TRANSFERRED


@pytest.mark.parametrize("category", ["tm-preprod", "tm-dev"])
def test_production_never_takes_nor_marks_a_sandbox_torrent(tmp_path: Path, category: str) -> None:
    """A sandbox's torrent is left where it is, untagged."""
    client = _client({"Film": _source(tmp_path, "Film")})
    torrent = _torrent("Film", "a" * 40)
    torrent.category = category

    outcome = ingest_one(torrent, _production_context(tmp_path, client))

    assert (outcome.kind, outcome.reason) == (OutcomeKind.SKIPPED, "not_own")
    client.add_tags.assert_not_called()


@pytest.mark.parametrize(
    ("added_on", "copied"),
    [(1_800_000_200, True), (1_800_000_000, False)],
    ids=["released_before_the_torrent_came_back", "released_in_this_life"],
)
def test_a_released_row_moves_only_the_torrent_of_the_life_it_was_released_in(
    tmp_path: Path, acquire_store: ConcreteAcquireStore, added_on: int, copied: bool
) -> None:
    """Auditor 5: a row released before the torrent was (re-)added frees nothing: the torrent is copied."""
    row_id = acquire_store.seed.add(
        SeedObligation(
            info_hash="hash_back",
            source_tracker="c411",
            min_seed_time_s=259_200,
            min_ratio=1.0,
            added_at=1_799_000_000,
        )
    )
    acquire_store.seed.release(row_id, 1_800_000_100, "removedHere")
    source = _source(tmp_path, "Movie (2024)")
    client = _client({"Movie (2024)": source})
    client.is_seeding.return_value = False
    ctx = replace(
        _context(tmp_path, _config(tmp_path), client),
        seed_checker=DeleteAuthority(
            store=acquire_store,
            economy={"c411": TrackerEconomyConfig(target_ratio=1.0, min_seed_time=259_200)},
            event_bus=EventBus(),
            entry_tracker=_c411_resolver(),
        ),
    )
    torrent = _torrent("Movie (2024)", "hash_back")
    torrent.tracker_url = None
    torrent.added_on = datetime.fromtimestamp(added_on)

    outcome = ingest_one(torrent, ctx)

    assert outcome.kind is OutcomeKind.TRANSFERRED
    assert (source / "movie.mkv").exists() is copied
