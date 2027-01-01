"""The rules a seed obligation is met by, and « unknown is never free » (rows 826, 832, 647 A1).

One key serves one rule: ``economy.min_ratio`` is the obligation's per-torrent floor only; the account's
standing floor is ``economy.account_min_ratio``; ``economy.seed_time_only`` makes an obligation met by seed
time alone, snapshotted on its row (``seed_rule``, migration 041). A row records ``unknown`` when its
tracker's rules are not written (a cross-seed to a tracker with no economy): nothing meets it, the delete
permit keeps its files, and it takes its tracker's rule and floors once they are written. A torrent whose
tracker declares no economy is never FREE, in the one predicate every decider shares.

Real store over a temp ``acquire.db``, real file trees under ``tmp_path``, fake torrent clients.
"""

from __future__ import annotations

import logging
import shutil
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire import store as store_module
from personalscraper.acquire.delete_authority import DeleteAuthority, StrictDeletePermit, obligation_state
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.entry_tracker import EntryTracker
from personalscraper.acquire.errors import AcquireMigrationError
from personalscraper.acquire.obligations import DEFAULT_SEED_RULE, rule_of, sweep_obligations, written_rule
from personalscraper.acquire.standing import RatioStanding, tracker_economies
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerConfig, TrackerEconomyConfig, TrackerProviderConfig
from personalscraper.core.delete_permit import ALLOW, ObligationState
from personalscraper.core.event_bus import EventBus
from personalscraper.core.sqlite import _migrate as migrate_module
from personalscraper.core.sqlite import apply_migrations
from personalscraper.ingest.ingest import IngestContext, ingest_one
from personalscraper.ingest.outcome import OutcomeKind
from personalscraper.ingest.tracker import IngestTracker
from tests.acquire.test_migrations import _LATEST_VERSION
from tests.fixtures.config import CANONICAL_STAGING_DIRS

_NOW = 1_800_000_000
_HOUR = 3600
_FLOOR_48H = 48 * _HOUR
#: Invented tracker names: one whose rule is seed time only, one meeting by time or ratio, one with no economy.
_TIME_ONLY = "tracker-time"
_TIME_OR_RATIO = "tracker-either"
_UNWRITTEN = "tracker-bare"


def _economy(**fields: object) -> TrackerEconomyConfig:
    """Build an economy block from its file form."""
    return TrackerEconomyConfig.model_validate({"target_ratio": 2.0, "min_seed_time": "48h", **fields})


def _providers(**overrides: TrackerProviderConfig) -> dict[str, TrackerProviderConfig]:
    """The three trackers: seed time only, time or ratio, and one with no economy block."""
    providers = {
        _TIME_ONLY: TrackerProviderConfig(enabled=True, economy=_economy(min_ratio=1.0, seed_time_only=True)),
        _TIME_OR_RATIO: TrackerProviderConfig(enabled=True, economy=_economy(min_ratio=1.0)),
        _UNWRITTEN: TrackerProviderConfig(enabled=True),
    }
    providers.update(overrides)
    return providers


def _entry_tracker(providers: dict[str, TrackerProviderConfig]) -> EntryTracker:
    """The resolver of a torrent's tracker over *providers* (it reads ``tracker.providers`` only)."""
    return EntryTracker(SimpleNamespace(tracker=TrackerConfig(providers=providers)))  # type: ignore[arg-type]


def _authority(
    store: ConcreteAcquireStore,
    providers: dict[str, TrackerProviderConfig] | None = None,
    *,
    resolver: bool = True,
) -> DeleteAuthority:
    """The delete authority as the composition builds it: the trackers' economies and their resolver."""
    providers = _providers() if providers is None else providers
    return DeleteAuthority(
        store=store,
        economy=tracker_economies(providers),
        event_bus=EventBus(),
        entry_tracker=_entry_tracker(providers) if resolver else None,
    )


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real acquire store on a temp ``acquire.db``, closed afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


def _oblige(
    store: ConcreteAcquireStore,
    info_hash: str,
    tracker: str,
    *,
    rule: str | None,
    min_seed_time_s: int = _FLOOR_48H,
    min_ratio: float = 1.0,
    added_at: int = _NOW - 10 * _HOUR,
    path: str | None = None,
    satisfied_at: int | None = None,
    cross_seed_of: str | None = None,
) -> int:
    """Insert an obligation row and return its id; ``rule`` ``None`` is a row written before migration 041."""
    return store.seed.add(
        SeedObligation(
            info_hash=info_hash,
            source_tracker=tracker,
            min_seed_time_s=min_seed_time_s,
            min_ratio=min_ratio,
            added_at=added_at,
            dispatched_path=path,
            satisfied_at=satisfied_at,
            cross_seed_of=cross_seed_of,
            seed_rule=rule,  # type: ignore[arg-type]
        )
    )


def _row(store: ConcreteAcquireStore, obligation_id: int) -> sqlite3.Row:
    """Read one seed_obligation row back."""
    conn = sqlite3.connect(store._db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute("SELECT * FROM seed_obligation WHERE id = ?", (obligation_id,)).fetchone()  # type: ignore[no-any-return]
    finally:
        conn.close()


class _Client:
    """A torrent client answering ``get_by_hashes`` from fixed torrents."""

    def __init__(self, *items: SimpleNamespace) -> None:
        """Hold the torrents."""
        self.items = list(items)

    def get_by_hashes(self, hashes: set[str]) -> list[SimpleNamespace]:
        """Return the torrents of *hashes*."""
        return [item for item in self.items if item.hash in hashes]


def _seeded(info_hash: str, *, hours: float, ratio: float) -> SimpleNamespace:
    """A torrent the sweep reads, seeded *hours* at *ratio*."""
    return SimpleNamespace(
        hash=info_hash,
        seeding_time_s=int(hours * _HOUR),
        ratio=ratio,
        error_code=None,
        state="uploading",
        progress=1.0,
        completion_on=None,
        downloaded_bytes=None,
        content_path=None,
        save_path="",
    )


def _sweep(store: ConcreteAcquireStore, client: _Client, providers: dict[str, TrackerProviderConfig]) -> None:
    """Run one sweep pass with the configured economies."""
    sweep_obligations(
        store,
        client,  # type: ignore[arg-type]
        now=_NOW,
        rule=DEFAULT_SEED_RULE,
        event_bus=EventBus(),
        scope=None,
        economies=tracker_economies(providers),
    )


# -- the economy keys -----------------------------------------------------------------------------


def test_the_new_keys_default_to_todays_rules() -> None:
    """No ``account_min_ratio`` (no account floor written) and ``seed_time_only`` false (time OR ratio)."""
    economy = _economy()
    assert economy.account_min_ratio is None
    assert economy.seed_time_only is False
    assert written_rule(economy) == "time_or_ratio"
    assert written_rule(_economy(seed_time_only=True)) == "time_only"
    assert written_rule(None) == "unknown"


@pytest.mark.parametrize("value", [-0.1, float("nan"), float("inf"), 2.5])
def test_an_account_floor_must_be_finite_non_negative_and_under_the_target(value: float) -> None:
    """``account_min_ratio`` is refused negative, non-finite, or above ``target_ratio`` (2.0)."""
    with pytest.raises(ValueError, match="account_min_ratio"):
        _economy(account_min_ratio=value)


# -- b: the account's standing floor ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("account_floor", "observed", "expected"),
    [
        (None, 0.6, "under_target"),
        (None, 0.1, "under_target"),
        (None, 2.0, "comfortable"),
        (0.5, 0.6, "under_target"),
        (0.5, 2.5, "comfortable"),
        (0.5, 0.4, "under_floor"),
    ],
)
def test_the_account_standing_reads_its_own_floor_never_min_ratio(
    account_floor: float | None, observed: float, expected: str
) -> None:
    """Red b: with no account floor written there is no ``under_floor``; ``min_ratio`` is never read.

    At origin/develop an account at 0.6 with ``min_ratio`` absent read ``under_floor`` against the
    schema's default 1.0, a floor nobody wrote.
    """
    fields: dict[str, object] = {} if account_floor is None else {"account_min_ratio": account_floor}
    assert RatioStanding.classify(observed, _economy(**fields)) == expected


def test_a_per_torrent_floor_says_nothing_of_the_account() -> None:
    """``min_ratio`` 1.5 written, no account floor: an account at 0.6 is under its target, not its floor."""
    assert RatioStanding.classify(0.6, _economy(min_ratio=1.5)) == "under_target"


# -- c: met by seed time only ----------------------------------------------------------------------


def test_a_seed_time_only_row_is_not_met_by_ratio_and_a_time_or_ratio_row_is(store: ConcreteAcquireStore) -> None:
    """Red c: ratio 3.0 at 10 h of 48 h: the seed-time-only row stays unmet, the time-or-ratio one is met by ratio."""
    only = _oblige(store, "aaaa", _TIME_ONLY, rule="time_only")
    either = _oblige(store, "bbbb", _TIME_OR_RATIO, rule="time_or_ratio")

    _sweep(store, _Client(_seeded("aaaa", hours=10, ratio=3.0), _seeded("bbbb", hours=10, ratio=3.0)), _providers())

    assert (_row(store, only)["satisfied_at"], _row(store, only)["satisfied_by"]) == (None, None)
    assert (_row(store, either)["satisfied_at"], _row(store, either)["satisfied_by"]) == (_NOW, "ratio")


def test_a_seed_time_only_row_is_met_by_seed_time_at_its_floor(store: ConcreteAcquireStore) -> None:
    """At 48 h the seed-time-only row is met, by seed time."""
    only = _oblige(store, "aaaa", _TIME_ONLY, rule="time_only")

    _sweep(store, _Client(_seeded("aaaa", hours=48, ratio=0.2)), _providers())

    assert (_row(store, only)["satisfied_at"], _row(store, only)["satisfied_by"]) == (_NOW, "seedTime")


def test_a_row_written_time_or_ratio_is_judged_time_only_once_its_tracker_is(store: ConcreteAcquireStore) -> None:
    """Row 960: a time-or-ratio row of a tracker now seed-time-only is judged under the stricter kind, today's.

    Its written rule stays on the row (an audit), but the ratio no longer meets it: at 10 h of 48 h it is unmet.
    """
    either = _oblige(store, "aaaa", _TIME_ONLY, rule="time_or_ratio")

    _sweep(store, _Client(_seeded("aaaa", hours=10, ratio=3.0)), _providers())

    assert (_row(store, either)["satisfied_by"], _row(store, either)["seed_rule"]) == (None, "time_or_ratio")


def test_a_seed_time_only_row_is_vetoed_by_the_permit_before_its_seed_time(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """``_decide`` reads the wall clock, never the ratio: at 10 h of 48 h it vetoes the library folder."""
    folder = tmp_path / "library" / "Film (2001)"
    folder.mkdir(parents=True)
    _oblige(store, "aaaa", _TIME_ONLY, rule="time_only", added_at=int(time.time()) - 10 * _HOUR, path=str(folder))
    _sweep(store, _Client(_seeded("aaaa", hours=10, ratio=3.0)), _providers())

    decision = _authority(store).may_delete(folder)

    assert decision is not ALLOW


# -- rows written before migration 041 (seed_rule NULL) -------------------------------------------


def test_a_row_with_no_recorded_rule_reads_its_trackers_rule_now(store: ConcreteAcquireStore) -> None:
    """The auditor's addition: an unmet NULL row of a tracker now seed-time-only is read time only.

    The NULL row of a time-or-ratio tracker is met by ratio as before; neither row is rewritten.
    """
    only = _oblige(store, "aaaa", _TIME_ONLY, rule=None)
    either = _oblige(store, "bbbb", _TIME_OR_RATIO, rule=None)

    _sweep(store, _Client(_seeded("aaaa", hours=10, ratio=3.0), _seeded("bbbb", hours=10, ratio=3.0)), _providers())

    assert _row(store, only)["satisfied_at"] is None
    assert _row(store, either)["satisfied_by"] == "ratio"
    assert (_row(store, only)["seed_rule"], _row(store, either)["seed_rule"]) == (None, None)


def test_a_row_with_no_recorded_rule_of_a_tracker_with_no_economy_reads_unknown(store: ConcreteAcquireStore) -> None:
    """A NULL row whose tracker declares no economy reads ``unknown``: not met, even past its floor, not rewritten."""
    oid = _oblige(store, "aaaa", _UNWRITTEN, rule=None)
    row = store.seed.find_active_by_hash("aaaa")
    assert row is not None

    assert rule_of(row, tracker_economies(_providers())) == "unknown"
    _sweep(store, _Client(_seeded("aaaa", hours=100, ratio=3.0)), _providers())

    assert (_row(store, oid)["satisfied_at"], _row(store, oid)["seed_rule"]) == (None, None)


def test_a_satisfied_row_stays_satisfied_under_a_stricter_rule(store: ConcreteAcquireStore) -> None:
    """A NULL row met by ratio before its tracker turned seed-time-only keeps its ``satisfied_at``."""
    oid = _oblige(store, "aaaa", _TIME_ONLY, rule=None, satisfied_at=_NOW - 100)
    store.seed.mark_satisfied(oid, _NOW - 100, "ratio")  # no-op: the row is already satisfied

    _sweep(store, _Client(_seeded("aaaa", hours=1, ratio=0.0)), _providers())

    assert _row(store, oid)["satisfied_at"] == _NOW - 100


# -- an 'unknown' row: never met, adopted once its tracker's rules are written --------------------


def test_a_cross_seed_row_of_a_tracker_with_no_economy_is_never_met(store: ConcreteAcquireStore) -> None:
    """Red: an ``unknown`` cross-seed row at floors 0 / 0.0 is not met at its first sweep.

    At origin/develop the same row (no rule recorded) was met at the first sweep that read any seeding
    time, by seed time ``>= 0``, and then read FREE by every decider.
    """
    oid = _oblige(store, "aaaa", _UNWRITTEN, rule="unknown", min_seed_time_s=0, min_ratio=0.0, cross_seed_of="ffff")

    _sweep(store, _Client(_seeded("aaaa", hours=1, ratio=0.5)), _providers())

    assert _row(store, oid)["satisfied_at"] is None


def test_an_unknown_row_adopts_its_trackers_rules_once_they_are_written(
    store: ConcreteAcquireStore, caplog: pytest.LogCaptureFixture
) -> None:
    """The first sweep that finds the tracker's economy writes its rule AND floors once, logged before/after.

    The pass judges the row under them at once (48 h seeded: met by seed time); a second sweep writes
    nothing more, and rules removed again later leave the adopted row as it is.
    """
    oid = _oblige(store, "aaaa", _UNWRITTEN, rule="unknown", min_seed_time_s=0, min_ratio=0.0, cross_seed_of="ffff")
    written = _providers(
        **{_UNWRITTEN: TrackerProviderConfig(enabled=True, economy=_economy(min_ratio=0.7, seed_time_only=True))}
    )

    with caplog.at_level(logging.INFO):
        _sweep(store, _Client(_seeded("aaaa", hours=10, ratio=3.0)), written)
    adopted = _row(store, oid)
    assert (adopted["seed_rule"], adopted["min_seed_time_s"], adopted["min_ratio"]) == ("time_only", _FLOOR_48H, 0.7)
    assert adopted["satisfied_at"] is None  # 10 h of 48 h, ratio 3.0 frees nothing under seed time only
    assert caplog.text.count("acquire.obligations.rule_adopted") == 1
    assert "rule_before" in caplog.text and "min_ratio_after" in caplog.text

    caplog.clear()
    with caplog.at_level(logging.INFO):
        _sweep(store, _Client(_seeded("aaaa", hours=11, ratio=3.0)), written)
    assert "acquire.obligations.rule_adopted" not in caplog.text

    _sweep(store, _Client(_seeded("aaaa", hours=12, ratio=3.0)), _providers())  # the economy removed again
    again = _row(store, oid)
    assert (again["seed_rule"], again["min_seed_time_s"], again["min_ratio"]) == ("time_only", _FLOOR_48H, 0.7)


def test_adoption_never_touches_a_met_a_released_or_a_known_row(store: ConcreteAcquireStore) -> None:
    """Only an open, unmet ``unknown`` row is adopted; the store's guard refuses every other."""
    met = _oblige(store, "aaaa", _UNWRITTEN, rule="unknown", min_seed_time_s=0, min_ratio=0.0, satisfied_at=_NOW - 5)
    released = _oblige(store, "bbbb", _UNWRITTEN, rule="unknown", min_seed_time_s=0, min_ratio=0.0)
    store.seed.release(released, _NOW - 5, "removedHere")
    known = _oblige(store, "cccc", _UNWRITTEN, rule="time_or_ratio", min_ratio=0.3)

    assert store.seed.adopt_rule(met, "time_only", _FLOOR_48H, 0.7) is False
    assert store.seed.adopt_rule(released, "time_only", _FLOOR_48H, 0.7) is False
    assert store.seed.adopt_rule(known, "time_only", _FLOOR_48H, 0.7) is False
    assert [(_row(store, i)["seed_rule"], _row(store, i)["min_ratio"]) for i in (met, released, known)] == [
        ("unknown", 0.0),
        ("unknown", 0.0),
        ("time_or_ratio", 0.3),
    ]


# -- the one predicate: the tracker arm -----------------------------------------------------------


def _client_torrent(info_hash: str, *, tags: list[str], tracker_url: str | None = None) -> TorrentItem:
    """A completed, paused torrent of the client, added before any row was released."""
    return TorrentItem(
        hash=info_hash,
        name="Release.2001",
        size_bytes=64,
        progress=1.0,
        state="pausedUP",
        tags=tags,
        tracker_url=tracker_url,
        added_on=datetime.fromtimestamp(_NOW - 20 * _HOUR),
    )


@pytest.mark.parametrize(
    ("case", "tracker", "tags", "url"),
    [
        # A cross-seed's entry carries no tracker tag: its tracker is its announce host's.
        ("cross_seed_row_met_on_zero_floors", "draupnirr", ["seed-pure"], "https://draupnirr.xyz/announce/x"),
        ("met_row_whose_economy_was_removed", _UNWRITTEN, [_UNWRITTEN], None),
    ],
)
def test_a_met_row_of_a_tracker_with_no_economy_is_unknown_never_free(
    store: ConcreteAcquireStore, case: str, tracker: str, tags: list[str], url: str | None
) -> None:
    """Red: the row alone reads FREE (as origin/develop answered); its tracker's rules unwritten make it UNKNOWN."""
    floors = {"min_seed_time_s": 0, "min_ratio": 0.0} if case.startswith("cross_seed") else {}
    _oblige(store, "aaaa", tracker, rule=None, satisfied_at=_NOW - 5, **floors)  # type: ignore[arg-type]
    providers = _providers(draupnirr=TrackerProviderConfig(enabled=True))
    item = _client_torrent("aaaa", tags=tags, tracker_url=url)
    resolver = _entry_tracker(providers)

    no_arm = obligation_state(store, "aaaa", added_on=item.added_on, rule_unknown=False, economies=None)
    assert no_arm.state is ObligationState.FREE
    assert resolver.rule_unknown(item) is True
    reading = obligation_state(
        store, "aaaa", added_on=item.added_on, rule_unknown=resolver.rule_unknown(item), economies=None
    )
    assert reading.state is ObligationState.UNKNOWN
    assert _authority(store, providers).obligation_state(item) is ObligationState.UNKNOWN


def test_a_met_row_of_a_tracker_with_no_economy_is_unknown_when_its_torrent_names_no_tracker(
    store: ConcreteAcquireStore,
) -> None:
    """Red A3: a torrent its resolver cannot name, whose row's tracker has no economy, reads UNKNOWN.

    Its tag is lost and its announce host is no configured tracker's, so the resolver names nothing;
    the row still names its tracker, which declares no economy. At e0195b9e7 the row alone decided: FREE.
    """
    _oblige(store, "aaaa", _UNWRITTEN, rule=None, satisfied_at=_NOW - 5)
    item = _client_torrent("aaaa", tags=[], tracker_url="https://tracker.invalid/announce/x")
    assert _entry_tracker(_providers()).rule_unknown(item) is False

    assert _authority(store).obligation_state(item) is ObligationState.UNKNOWN
    rows = obligation_state(
        store, "aaaa", added_on=item.added_on, rule_unknown=False, economies=tracker_economies(_providers())
    )
    assert rows.state is ObligationState.UNKNOWN


def test_a_met_row_of_a_tracker_with_an_economy_is_free(store: ConcreteAcquireStore) -> None:
    """The control: a met row of a tracker whose economy is written reads FREE through the authority."""
    _oblige(store, "aaaa", _TIME_OR_RATIO, rule="time_or_ratio", satisfied_at=_NOW - 5)

    assert _authority(store).obligation_state(_client_torrent("aaaa", tags=[_TIME_OR_RATIO])) is ObligationState.FREE


def test_an_authority_built_with_no_tracker_resolver_never_reads_free(store: ConcreteAcquireStore) -> None:
    """Wired with no ``EntryTracker`` the tracker arm cannot be read: a met row reads UNKNOWN, never FREE."""
    _oblige(store, "aaaa", _TIME_OR_RATIO, rule="time_or_ratio", satisfied_at=_NOW - 5)

    authority = _authority(store, resolver=False)

    assert authority.obligation_state(_client_torrent("aaaa", tags=[_TIME_OR_RATIO])) is ObligationState.UNKNOWN


def test_the_composition_wires_the_tracker_resolver_into_the_delete_authority(store: ConcreteAcquireStore) -> None:
    """``build_acquire_context`` hands the authority its resolver: a met row of a tracker with an economy moves.

    Wired with nothing, the same torrent would read UNKNOWN (the test above) and every met torrent would be
    copied.
    """
    from personalscraper.acquire._factory import build_acquire_context  # noqa: PLC0415 — the composition under test

    _oblige(store, "aaaa", _TIME_OR_RATIO, rule="time_or_ratio", satisfied_at=_NOW - 5)
    config = MagicMock()
    config.tracker = TrackerConfig(providers=_providers())
    with patch("personalscraper.acquire._factory.build_tracker_registry", return_value=MagicMock()):
        ctx = build_acquire_context(config, MagicMock(), event_bus=EventBus(), cb_policy=MagicMock(), store=store)

    authority = ctx.delete_authority
    assert authority is not None
    assert authority.obligation_state(_client_torrent("aaaa", tags=[_TIME_OR_RATIO])) is ObligationState.FREE
    assert authority.obligation_state(_client_torrent("aaaa", tags=[_UNWRITTEN])) is ObligationState.UNKNOWN


# -- the ingest copies what is unknown (d, and the tracker arm) on a real tree --------------------


def _ingest_config(tmp_path: Path) -> MagicMock:
    """The minimal config ``ingest_one`` reads (no ratio floor)."""
    config = MagicMock()
    config.staging_dirs = CANONICAL_STAGING_DIRS
    config.paths.staging_dir = tmp_path
    config.paths.data_dir = tmp_path / "data"
    config.ingest.min_ratio = 0.0
    config.ingest.force_copy = False
    config.thresholds.min_free_space_staging_gb = 0
    config.torrent.active_scope.return_value = None
    return config


def _ingest(
    tmp_path: Path, store: ConcreteAcquireStore, item: TorrentItem, providers: dict[str, TrackerProviderConfig]
) -> Path:
    """Ingest *item* (paused, not seeding) from a real download tree; return its source folder."""
    source = tmp_path / "complete" / item.name
    source.mkdir(parents=True)
    (source / "movie.mkv").write_bytes(b"\x01" * 64)
    client = MagicMock()
    client.get_content_path.side_effect = lambda torrent: source
    client.is_seeding.return_value = False
    ingest_dir = tmp_path / "097-TEMP"
    ingest_dir.mkdir()
    authority = _authority(store, providers)
    ctx = IngestContext(
        config=_ingest_config(tmp_path),
        client=client,
        tracker=IngestTracker(tmp_path / "data" / "ingested_torrents.json"),
        event_bus=EventBus(),
        scope=None,
        ingest_dir=ingest_dir,
        staging_dir=tmp_path,
        dry_run=False,
        seed_checker=authority,
    )
    outcome = ingest_one(item, ctx)
    assert outcome.kind is OutcomeKind.TRANSFERRED
    assert (ingest_dir / item.name / "movie.mkv").read_bytes() == b"\x01" * 64
    return source


def test_a_paused_torrent_of_a_tracker_with_no_economy_and_no_row_is_copied(
    tmp_path: Path, store: ConcreteAcquireStore
) -> None:
    """d, a pinning test: already COPIED at origin/develop (row 647 A1): no row is UNKNOWN; the payload stays."""
    source = _ingest(tmp_path, store, _client_torrent("aaaa", tags=[_UNWRITTEN]), _providers())

    assert (source / "movie.mkv").read_bytes() == b"\x01" * 64


def test_a_paused_torrent_with_a_met_row_of_a_tracker_with_no_economy_is_copied(
    tmp_path: Path, store: ConcreteAcquireStore
) -> None:
    """Red: a met row whose tracker has no economy: MOVED at origin/develop, COPIED now, payload byte for byte."""
    _oblige(store, "aaaa", _UNWRITTEN, rule=None, satisfied_at=_NOW - 5)

    source = _ingest(tmp_path, store, _client_torrent("aaaa", tags=[_UNWRITTEN]), _providers())

    assert (source / "movie.mkv").read_bytes() == b"\x01" * 64


def test_a_paused_torrent_with_a_met_row_of_a_tracker_with_an_economy_is_moved(
    tmp_path: Path, store: ConcreteAcquireStore
) -> None:
    """The control: a met row of a tracker whose economy is written is FREE, so the paused torrent is moved."""
    _oblige(store, "aaaa", _TIME_OR_RATIO, rule="time_or_ratio", satisfied_at=_NOW - 5)

    source = _ingest(tmp_path, store, _client_torrent("aaaa", tags=[_TIME_OR_RATIO]), _providers())

    assert not (source / "movie.mkv").exists()


# -- f: the delete permit keeps the seeded payload of an 'unknown' row ----------------------------


def test_the_permit_keeps_the_seeded_payload_of_an_unknown_cross_seed_row(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """Red f: the cross-seed row's ``dispatched_path`` is the seeded payload itself; its rules unwritten: VETO.

    At origin/develop the same row (floors 0 / 0.0) was ALLOWED at once by the wall-clock fallback.
    """
    payload = tmp_path / "downloads" / "Release.2001"
    payload.mkdir(parents=True)
    _oblige(
        store,
        "aaaa",
        _UNWRITTEN,
        rule="unknown",
        min_seed_time_s=0,
        min_ratio=0.0,
        added_at=int(time.time()) - _HOUR,  # past its floors of 0: only the rule keeps it
        path=str(payload),
        cross_seed_of="ffff",
    )

    decision = _authority(store).may_delete(payload)

    assert decision is not ALLOW
    assert decision.owed_until is None  # type: ignore[union-attr]
    assert "seeding rules not written" in decision.reason  # type: ignore[union-attr]


def test_the_permit_is_unchanged_for_a_library_copy(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """A grab row backfilled with its library folder, past its seed time: ALLOW, as before."""
    folder = tmp_path / "library" / "Film (2001)"
    folder.mkdir(parents=True)
    _oblige(
        store, "aaaa", _TIME_OR_RATIO, rule="time_or_ratio", added_at=int(time.time()) - 100 * _HOUR, path=str(folder)
    )

    assert _authority(store).may_delete(folder) is ALLOW


def _pre_041_cross_seed(store: ConcreteAcquireStore, tmp_path: Path, tracker: str, *, met: bool) -> Path:
    """A cross-seed row written before migration 041 (rule NULL, floors 0 / 0.0) on its seeded payload."""
    payload = tmp_path / "downloads" / "Release.2001"
    payload.mkdir(parents=True)
    _oblige(
        store,
        "aaaa",
        tracker,
        rule=None,
        min_seed_time_s=0,
        min_ratio=0.0,
        added_at=int(time.time()) - _HOUR,  # past its floor of 0 s: the wall clock alone would free it
        path=str(payload),
        satisfied_at=int(time.time()) - 60 if met else None,  # the sweep at develop met every 0 / 0.0 row
        cross_seed_of="ffff",
    )
    return payload


@pytest.mark.parametrize("met", [False, True], ids=["unmet-past-its-0s-floor", "stamped-satisfied"])
def test_the_permit_refuses_a_pre_041_cross_seed_row_of_a_tracker_with_no_economy(
    store: ConcreteAcquireStore, tmp_path: Path, met: bool
) -> None:
    """Red (round 1, finding 2 / A1): the permit VETOES a pre-041 row of a tracker with no economy, met or not.

    Read through the one resolver, the NULL row is ``unknown``: no ``owed_until``. ALLOWED at
    e0195b9e7 in both states.

    This test REVERSES the one that pinned the gap (``…keeps_todays_permit``).
    """
    payload = _pre_041_cross_seed(store, tmp_path, _UNWRITTEN, met=met)

    decision = _authority(store).may_delete(payload)

    assert decision is not ALLOW
    assert decision.owed_until is None  # type: ignore[union-attr]
    assert "seeding rules not written" in decision.reason  # type: ignore[union-attr]


def test_the_permit_refuses_a_written_row_met_before_its_trackers_economy_was_removed(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """The permit's tracker arm: a row snapshotted ``time_or_ratio`` and met, its tracker's economy since removed.

    Its rule reads ``time_or_ratio`` (the snapshot), but its tracker declares no economy now: unknown, VETO.
    """
    folder = tmp_path / "library" / "Film (2001)"
    folder.mkdir(parents=True)
    _oblige(
        store,
        "aaaa",
        _UNWRITTEN,
        rule="time_or_ratio",
        added_at=int(time.time()) - 100 * _HOUR,
        path=str(folder),
        satisfied_at=int(time.time()) - 60,
    )

    decision = _authority(store).may_delete(folder)

    assert decision is not ALLOW
    assert decision.rules_unwritten_tracker == _UNWRITTEN  # type: ignore[union-attr]


@pytest.mark.parametrize("met", [False, True], ids=["unmet-past-its-0s-floor", "stamped-satisfied"])
def test_the_permit_reads_a_pre_041_row_of_a_tracker_with_an_economy_under_todays_floor(
    store: ConcreteAcquireStore, tmp_path: Path, met: bool
) -> None:
    """Row 960: the same row, its tracker's economy written — judged under today's 48 h, stricter than its 0 s.

    Past its own 0 s floor, or stamped met on it with no fresh reading, it is owed until today's floor.
    """
    payload = _pre_041_cross_seed(store, tmp_path, _TIME_OR_RATIO, met=met)

    decision = _authority(store).may_delete(payload)

    assert decision is not ALLOW
    # A cross-seed owes nothing (ruling 2027-01-01): its files are kept for being shared.
    assert "files shared with a cross-seed" in decision.reason  # type: ignore[union-attr]


def test_the_permit_frees_a_pre_041_row_of_a_tracker_with_an_economy_past_todays_floor(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """The control: past today's 48 h, the binding floor, the wall clock frees it as before."""
    payload = _pre_041_cross_seed(store, tmp_path, _TIME_OR_RATIO, met=False)
    with closing(sqlite3.connect(store._db_path)) as conn, conn:
        conn.execute("UPDATE seed_obligation SET added_at = ?", (int(time.time()) - 49 * _HOUR,))

    assert _authority(store).may_delete(payload) is ALLOW


def test_the_library_permit_refuses_a_pre_041_cross_seed_row_of_a_tracker_with_no_economy(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """The web's read-only permit decides the same, through the economies it is built with."""
    payload = _pre_041_cross_seed(store, tmp_path, _UNWRITTEN, met=True)
    permit = StrictDeletePermit(store._db_path, economies=tracker_economies(_providers()))

    assert permit.may_delete(payload) is not ALLOW
    assert _authority(store).may_delete(payload) is not ALLOW


# -- migration 041 --------------------------------------------------------------------------------


def _store_at_40(tmp_path: Path) -> Path:
    """Build an ``acquire.db`` migrated to 40 holding one obligation row; return its path."""
    scripts = tmp_path / "migrations-40"
    scripts.mkdir()
    for script in Path(store_module.__file__).parent.joinpath("migrations").glob("*.sql"):
        if int(script.name.split("_", 1)[0]) <= 40:  # the chain as it stood at 40, later scripts left out
            shutil.copy(script, scripts / script.name)
    db = tmp_path / "old" / "acquire.db"
    db.parent.mkdir()
    conn = sqlite3.connect(db)
    apply_migrations(conn, scripts)
    conn.execute(
        "INSERT INTO seed_obligation (info_hash, source_tracker, min_seed_time_s, min_ratio, added_at, satisfied_at) "
        "VALUES ('aaaa', 'tracker-either', 172800, 0.0, 1, 2)"
    )
    conn.commit()
    conn.close()
    return db


def test_the_migration_adds_the_rule_and_leaves_every_row_as_it_was(tmp_path: Path) -> None:
    """An existing store at 40 opens at 41: its rows keep their floors and ``satisfied_at``, rule NULL."""
    db = _store_at_40(tmp_path)

    store = build_acquire_store(AcquireConfig(db_path=db))
    try:
        rows = store.seed.list_unreleased()
    finally:
        store.close()

    conn = sqlite3.connect(db)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == _LATEST_VERSION
        row = conn.execute("SELECT min_seed_time_s, min_ratio, satisfied_at, seed_rule FROM seed_obligation").fetchone()
    finally:
        conn.close()
    assert row == (172800, 0.0, 2, None)
    assert [r.seed_rule for r in rows] == [None]


def test_a_store_already_migrated_is_left_alone(tmp_path: Path) -> None:
    """Reopening a store at 41 runs nothing: the column exists once, the row keeps its rule."""
    db = tmp_path / "acquire.db"
    first = build_acquire_store(AcquireConfig(db_path=db))
    try:
        _oblige(first, "aaaa", _TIME_ONLY, rule="time_only")
    finally:
        first.close()

    second = build_acquire_store(AcquireConfig(db_path=db))
    try:
        assert [r.seed_rule for r in second.seed.list_unreleased()] == ["time_only"]
    finally:
        second.close()
    conn = sqlite3.connect(db)
    try:
        columns = [c[1] for c in conn.execute("PRAGMA table_info(seed_obligation)")]
        assert columns.count("seed_rule") == 1
        assert conn.execute("PRAGMA user_version").fetchone()[0] == _LATEST_VERSION
    finally:
        conn.close()


@pytest.mark.parametrize("snapshot", [True, False], ids=["restored-from-snapshot", "rolled-back-alone"])
def test_a_migration_failing_after_its_alter_leaves_the_store_at_40(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, snapshot: bool
) -> None:
    """041 failing on its version insert, AFTER its ALTER ran: no column, version 40, the row intact.

    A trigger refuses the insert of version 41, so the ALTER has already added the column when the
    script raises. Both guards of the runner are shown: the snapshot restored, and with no snapshot
    the script's own ``BEGIN … COMMIT`` rolled back (SQLite's DDL is transactional).
    """
    db = _store_at_40(tmp_path)
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TRIGGER refuse_41 BEFORE INSERT ON schema_version WHEN NEW.version = 41 "
        "BEGIN SELECT RAISE(ABORT, 'refused'); END"
    )
    conn.commit()
    conn.close()
    if not snapshot:
        monkeypatch.setattr(migrate_module, "_snapshot", lambda conn, path: None)

    store = build_acquire_store(AcquireConfig(db_path=db))
    with pytest.raises(AcquireMigrationError) as raised:
        store.seed.list_unreleased()
    store.close()

    assert "refused" in str(raised.value.__cause__)
    conn = sqlite3.connect(db)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 40
        assert 41 not in {row[0] for row in conn.execute("SELECT version FROM schema_version")}
        assert "seed_rule" not in [c[1] for c in conn.execute("PRAGMA table_info(seed_obligation)")]
        assert conn.execute("SELECT info_hash, min_ratio, satisfied_at FROM seed_obligation").fetchall() == [
            ("aaaa", 0.0, 2)
        ]
    finally:
        conn.close()


def test_a_written_rule_survives_a_round_trip(store: ConcreteAcquireStore) -> None:
    """Each rule a writer snapshots reads back as written."""
    for info_hash, rule in (("aaaa", "time_or_ratio"), ("bbbb", "time_only"), ("cccc", "unknown")):
        _oblige(store, info_hash, _TIME_ONLY, rule=rule)

    rules = {row.info_hash: row.seed_rule for row in store.seed.list_unreleased()}

    assert rules == {"aaaa": "time_or_ratio", "bbbb": "time_only", "cccc": "unknown"}


# -- every writer snapshots the rule ---------------------------------------------------------------


def test_the_cross_seed_writer_records_unknown_floors_untouched(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """The one writer of ``unknown``: a cross-seed to a tracker with no economy, floors 0 / 0.0 as before."""
    from personalscraper.acquire._cross_seed_injection import CrossSeedInjection  # noqa: PLC0415

    config = SimpleNamespace(tracker=TrackerConfig(providers=_providers()))
    for tracker, entry in ((_UNWRITTEN, "aaaa"), (_TIME_ONLY, "bbbb")):
        writer = SimpleNamespace(_config=config, _store=store, _open_obligations=lambda h, t: [])
        assert CrossSeedInjection.owe(writer, entry, tracker, "ffff", str(tmp_path))  # type: ignore[arg-type]

    rows = {row.info_hash: row for row in store.seed.list_unreleased()}
    assert (rows["aaaa"].seed_rule, rows["aaaa"].min_seed_time_s, rows["aaaa"].min_ratio) == ("unknown", 0, 0.0)
    assert (rows["bbbb"].seed_rule, rows["bbbb"].min_seed_time_s, rows["bbbb"].min_ratio) == (
        "time_only",
        _FLOOR_48H,
        1.0,
    )


@pytest.mark.parametrize("min_ratio", [0.0, 0.7])
def test_the_crash_window_writer_records_its_trackers_rule(store: ConcreteAcquireStore, min_ratio: float) -> None:
    """``record_grab_obligation`` (a grab recovered from the crash window) snapshots ``time_only``.

    And its tracker's own ``economy.min_ratio`` (round 1, finding 3), never the model's default 1.0.
    """
    client = MagicMock()
    client.get_by_hashes.return_value = [_client_torrent("aaaa", tags=[_TIME_ONLY])]
    providers = _providers(
        **{_TIME_ONLY: TrackerProviderConfig(enabled=True, economy=_economy(min_ratio=min_ratio, seed_time_only=True))}
    )
    authority = DeleteAuthority(
        store=store, torrent_client=client, economy=tracker_economies(providers), event_bus=EventBus()
    )

    assert authority.record_grab_obligation("aaaa") is True
    assert [(row.seed_rule, row.min_ratio) for row in store.seed.list_unreleased()] == [("time_only", min_ratio)]


def test_the_store_refuses_a_rule_it_does_not_know(store: ConcreteAcquireStore) -> None:
    """Migration 041's CHECK: a rule outside the three names is refused by the database."""
    with pytest.raises(sqlite3.IntegrityError):
        _oblige(store, "aaaa", _TIME_ONLY, rule="ratio_only")


def test_a_veto_for_unwritten_rules_lifts_once_the_rules_are_written_with_no_restart(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """Row 914: a deletion kept because its tracker's rules are not written is lifted by writing them.

    No screen lifted that veto: the settings screen listed no economy key for a tracker without the block (row 887),
    and the web's permit held the rules of its start (row 868). The permit now asks the rules at each
    decision: the block written, the same permit judges the row under it.
    """
    payload = _pre_041_cross_seed(store, tmp_path, _UNWRITTEN, met=True)
    rules = {"now": tracker_economies(_providers())}
    permit = StrictDeletePermit(store._db_path, economies=lambda: rules["now"])
    kept = permit.may_delete(payload)
    assert kept is not ALLOW and kept.rules_unwritten_tracker == _UNWRITTEN  # type: ignore[union-attr]

    written = TrackerProviderConfig(enabled=True, economy=_economy(min_ratio=1.0))
    rules["now"] = tracker_economies(_providers(**{_UNWRITTEN: written}))

    # The rules written, the row is judged under them: no longer « unknown », owed until a date that
    # lifts it by itself (or free at once, had its seeding already met them).
    judged = permit.may_delete(payload)
    assert judged is not ALLOW
    assert judged.rules_unwritten_tracker is None  # type: ignore[union-attr]
    assert judged.owed_until is not None  # type: ignore[union-attr]
