"""The pre-run passes of ``grab`` keep to the instance's scope in a shared client.

Both passes take hashes from the acquire store and look them up in the client:
under a scope, a hash whose torrent sits in another category belongs to another
instance and is neither read as ours nor deleted.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from rich.console import Console

from personalscraper.acquire import reconcile as reconcile_module
from personalscraper.acquire.context import AcquireContext
from personalscraper.acquire.delete_authority import DeleteAuthority
from personalscraper.acquire.domain import SeedObligation, WantedItem
from personalscraper.acquire.events import GrabReswitched
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.commands.grab import _reconcile_before_run, _reswitch_before_run
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TorrentScope, TrackerEconomyConfig
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.i18n import t
from tests._follows import follow_of

_SCOPE = TorrentScope(category="tm-dev", download_root=Path("/srv/tm-dev"))
_OWN_HASH = "a" * 40
_FOREIGN_HASH = "b" * 40


@pytest.fixture(autouse=True)
def _positive_readings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Read every download root as a mounted volume with room to spare (row 717)."""
    monkeypatch.setattr("personalscraper.acquire._reswitch.is_mounted", lambda _path: True)
    monkeypatch.setattr("personalscraper.acquire._reswitch._free_bytes", lambda _path: 10**15)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a store on a temp acquire.db and close it afterwards.

    A pass read the client connected a minute ago (row 717, R1): the reswitch passes these tests run are covered.
    """
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    s.stall_watch.record_read_pass(int(time.time()) - 60)
    try:
        yield s
    finally:
        s.close()


def _grab_row(store: ConcreteAcquireStore, info_hash: str, tvdb_id: int) -> None:
    """Insert a wanted row grabbed with *info_hash*."""
    rowid = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=tvdb_id),
            kind="episode",
            status="pending",
            enqueued_at=1_900_000_000,
            followed_id=follow_of(store, MediaRef(tvdb_id=tvdb_id), "episode"),
        )
    )
    assert store.wanted.claim_for_search(rowid, 1_900_000_100) is True
    store.wanted.mark_grabbed(rowid, info_hash)


def _dead(info_hash: str, category: str) -> TorrentItem:
    """A dead-swarm torrent of *category*, as the shared client reports it."""
    return TorrentItem(
        hash=info_hash,
        name="Show.S01E01.mkv",
        size_bytes=1,
        progress=0.0,
        state="stalledDL",
        category=category,
        swarm_seeds=0,
        content_path=Path("/srv/downloads/Show.S01E01.mkv"),
        save_path="/",  # a folder that exists, read mounted by the autouse readings (row 717)
        download_path="/",  # the folder it writes to while incomplete, stated by the client (row 717 round 2)
        # Added long past the reswitch grace for a fresh torrent (torrent-mate#1256).
        added_on=datetime(2026, 1, 1, tzinfo=UTC),
    )


def _owed(store: ConcreteAcquireStore, tmp_path: Path, info_hash: str) -> None:
    """Make the files of *info_hash* known to be owed, and the destruction journal answer: a switch may delete them."""
    store.seed.add(
        SeedObligation(
            info_hash=info_hash, source_tracker="c411", min_seed_time_s=259_200, min_ratio=1.0, added_at=1_900_000_000
        )
    )
    ensure_app_schema(tmp_path / "app.db")


def _client(*items: TorrentItem) -> MagicMock:
    """A client answering ``get_by_hashes`` over *items*, recording ``delete``."""
    client = MagicMock()
    client.get_by_hashes.side_effect = lambda hashes: [i for i in items if i.hash in hashes]
    client.get_all_hashes.return_value = {i.hash for i in items}  # the whole listing holds them (row 717, R2)
    client.connection_status.return_value = "connected"
    client.transfer_rate.return_value = 1  # the client transfers: its network works (row 717)
    return client


def _acquire(store: ConcreteAcquireStore, client: MagicMock) -> AcquireContext:
    """An acquire context holding *store* and *client*."""
    return SimpleNamespace(  # type: ignore[return-value]
        store=store, torrent_client=client, delete_authority=None, ownership=MagicMock()
    )


def test_scoped_reswitch_pass_never_deletes_another_instances_torrent(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """The stalled hash sits in category ``prod``: the pass deletes nothing."""
    _grab_row(store, _FOREIGN_HASH, 1)
    client = _client(_dead(_FOREIGN_HASH, "prod"))

    _reswitch_before_run(_acquire(store, client), EventBus(), Console(quiet=True), tmp_path / "app.db", scope=_SCOPE)

    client.delete.assert_not_called()


def test_scoped_reswitch_pass_still_deletes_its_own_dead_torrent(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """The stalled hash sits in the scope's category: it is switched as before."""
    _grab_row(store, _OWN_HASH, 2)
    _owed(store, tmp_path, _OWN_HASH)
    client = _client(_dead(_OWN_HASH, "tm-dev"))

    _reswitch_before_run(_acquire(store, client), EventBus(), Console(quiet=True), tmp_path / "app.db", scope=_SCOPE)

    client.delete.assert_called_once_with(_OWN_HASH, delete_files=True)


def test_unscoped_reswitch_pass_is_unchanged(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Without a scope the category plays no part."""
    _grab_row(store, _FOREIGN_HASH, 3)
    _owed(store, tmp_path, _FOREIGN_HASH)
    client = _client(_dead(_FOREIGN_HASH, "prod"))

    _reswitch_before_run(_acquire(store, client), EventBus(), Console(quiet=True), tmp_path / "app.db", scope=None)

    client.delete.assert_called_once_with(_FOREIGN_HASH, delete_files=True)


def _reconciled_items(
    monkeypatch: pytest.MonkeyPatch, store: ConcreteAcquireStore, client: MagicMock, scope: TorrentScope | None
) -> dict[str, TorrentItem] | None:
    """Run the reconcile pass and return the client view it handed the sweep."""
    seen: list[dict[str, TorrentItem] | None] = []

    def _capture(_store: object, _ownership: object, client_items: dict[str, TorrentItem] | None, **_kw: object):
        seen.append(client_items)
        return reconcile_module.ReconcileSummary()

    monkeypatch.setattr(reconcile_module, "reconcile_wanted", _capture)
    _reconcile_before_run(_acquire(store, client), EventBus(), Console(quiet=True), scope=scope)
    return seen[0]


def test_scoped_reconcile_view_leaves_out_another_instances_torrent(
    monkeypatch: pytest.MonkeyPatch, store: ConcreteAcquireStore
) -> None:
    """The sweep is handed only the scope's torrents."""
    _grab_row(store, _OWN_HASH, 4)
    _grab_row(store, _FOREIGN_HASH, 5)
    client = _client(_dead(_OWN_HASH, "tm-dev"), _dead(_FOREIGN_HASH, "prod"))

    assert set(_reconciled_items(monkeypatch, store, client, _SCOPE) or {}) == {_OWN_HASH}


def test_unscoped_reconcile_view_keeps_every_torrent(
    monkeypatch: pytest.MonkeyPatch, store: ConcreteAcquireStore
) -> None:
    """Without a scope the sweep sees both torrents."""
    _grab_row(store, _OWN_HASH, 6)
    _grab_row(store, _FOREIGN_HASH, 7)
    client = _client(_dead(_OWN_HASH, "tm-dev"), _dead(_FOREIGN_HASH, "prod"))

    assert set(_reconciled_items(monkeypatch, store, client, None) or {}) == {_OWN_HASH, _FOREIGN_HASH}


def test_scoped_reconcile_hands_the_sweep_the_foreign_hashes(
    monkeypatch: pytest.MonkeyPatch, store: ConcreteAcquireStore
) -> None:
    """A stored hash held in another category reaches the sweep as ``foreign``."""
    _grab_row(store, _OWN_HASH, 8)
    _grab_row(store, _FOREIGN_HASH, 9)
    client = _client(_dead(_OWN_HASH, "tm-dev"), _dead(_FOREIGN_HASH, "prod"))
    seen: dict[str, object] = {}

    def _capture(_store: object, _ownership: object, _items: object, **kw: object):
        seen.update(kw)
        return reconcile_module.ReconcileSummary()

    monkeypatch.setattr(reconcile_module, "reconcile_wanted", _capture)
    _reconcile_before_run(_acquire(store, client), EventBus(), Console(quiet=True), scope=_SCOPE)

    assert seen["foreign"] == {_FOREIGN_HASH}


def test_a_switch_that_kept_its_files_says_why_on_the_operator_line(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """Audit 12: a removed torrent whose files stayed (no obligation recorded) tells the operator the reason."""
    _grab_row(store, _OWN_HASH, 2)
    console = Console(record=True, width=400)

    _reswitch_before_run(
        _acquire(store, _client(_dead(_OWN_HASH, "tm-dev"))), EventBus(), console, tmp_path / "app.db", scope=_SCOPE
    )

    assert t("cli_acquisition.grab.reswitch_kept_obligation_unknown") in console.export_text()


def test_a_client_that_cannot_be_read_says_so_on_the_operator_line(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Audit 12 RS-3: a pass that switches nothing because the client is unreadable says why, as the others do."""
    _grab_row(store, _OWN_HASH, 2)
    client = _client()
    client.get_by_hashes.side_effect = RuntimeError("connection refused")
    console = Console(record=True, width=400)

    _reswitch_before_run(_acquire(store, client), EventBus(), console, tmp_path / "app.db", scope=None)

    assert t("cli_acquisition.grab.reswitch_withheld_client_unavailable", downloads=0) in console.export_text()


def test_a_delete_that_raised_is_said_on_the_operator_line(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Row 717 R3: a delete that raised names its torrent and the error's class to the operator."""
    _grab_row(store, _OWN_HASH, 2)
    _owed(store, tmp_path, _OWN_HASH)
    client = _client(_dead(_OWN_HASH, "tm-dev"))
    client.delete.side_effect = TimeoutError("qbit hiccup")
    console = Console(record=True, width=400)

    _reswitch_before_run(_acquire(store, client), EventBus(), console, tmp_path / "app.db", scope=_SCOPE)

    said = t("cli_acquisition.grab.reswitch_delete_unknown", name="Show.S01E01.mkv", error="TimeoutError")
    assert said in console.export_text()


def test_a_grab_of_unknown_size_is_said_on_the_operator_line(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Row 717 round 1: a dead grab whose size the client does not say stays, and the operator reads which one."""
    _grab_row(store, _OWN_HASH, 2)
    _owed(store, tmp_path, _OWN_HASH)
    unsized = _dead(_OWN_HASH, "tm-dev")
    unsized.size_bytes = 0
    client = _client(unsized)
    console = Console(record=True, width=400)

    _reswitch_before_run(_acquire(store, client), EventBus(), console, tmp_path / "app.db", scope=_SCOPE)

    client.delete.assert_not_called()
    assert t("cli_acquisition.grab.reswitch_size_unknown", name="Show.S01E01.mkv") in console.export_text()


def test_a_gap_pass_says_so_on_the_operator_line(tmp_path: Path) -> None:
    """Row 717 round 1 finding 1: the first pass after a gap switches nothing and says why."""
    gapped = build_acquire_store(AcquireConfig(db_path=tmp_path / "gapped.db"))
    try:
        _grab_row(gapped, _OWN_HASH, 2)
        _owed(gapped, tmp_path, _OWN_HASH)
        client = _client(_dead(_OWN_HASH, "tm-dev"))
        console = Console(record=True, width=400)

        _reswitch_before_run(_acquire(gapped, client), EventBus(), console, tmp_path / "app.db", scope=_SCOPE)

        client.delete.assert_not_called()
        assert t("cli_acquisition.grab.reswitch_withheld_pass_gap", downloads=1) in console.export_text()
    finally:
        gapped.close()


def test_grabs_of_unknown_size_are_counted_and_named_on_the_operator_line(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """Row 717 round 2, auditor's condition: the report COUNTS the grabs left for an unknown size, names each."""
    hashes = {"c" * 40: "Show.S01E01.mkv", "d" * 40: "Show.S01E02.mkv"}
    items = []
    for tvdb_id, (info_hash, name) in enumerate(hashes.items(), start=10):
        _grab_row(store, info_hash, tvdb_id)
        _owed(store, tmp_path, info_hash)
        unsized = _dead(info_hash, "tm-dev")
        unsized.name = name
        unsized.size_bytes = 0
        items.append(unsized)
    # A third incomplete grab that progresses: the two unsized ones count as judged dead (row 932), so without it
    # the pass would read « every grab stalled » and name neither.
    live = "e" * 40
    _grab_row(store, live, 20)
    progressing = _dead(live, "tm-dev")
    progressing.state, progressing.progress, progressing.swarm_seeds = "downloading", 0.4, 5
    items.append(progressing)
    client = _client(*items)
    console = Console(record=True, width=400)

    _reswitch_before_run(_acquire(store, client), EventBus(), console, tmp_path / "app.db", scope=_SCOPE)

    said = console.export_text()
    client.delete.assert_not_called()
    assert t("cli_acquisition.grab.reswitch_size_unknown_count", releases=2) in said
    for name in hashes.values():
        assert t("cli_acquisition.grab.reswitch_size_unknown", name=name) in said


def test_a_grab_whose_download_path_is_not_stated_is_counted_and_named(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """Row 717 round 2, auditor ruling 2: an unstated write folder: the grab stays, counted, named."""
    _grab_row(store, _OWN_HASH, 2)
    _owed(store, tmp_path, _OWN_HASH)
    unstated = _dead(_OWN_HASH, "tm-dev")
    unstated.download_path = ""
    client = _client(unstated)
    console = Console(record=True, width=400)

    _reswitch_before_run(_acquire(store, client), EventBus(), console, tmp_path / "app.db", scope=_SCOPE)

    said = console.export_text()
    client.delete.assert_not_called()
    assert t("cli_acquisition.grab.reswitch_download_path_unknown_count", releases=1) in said
    assert t("cli_acquisition.grab.reswitch_download_path_unknown", name="Show.S01E01.mkv") in said


def _two_dead_beside_a_live_one(store: ConcreteAcquireStore, tmp_path: Path) -> MagicMock:
    """Two dead, owed grabs (``c…``, ``d…``) and one that progresses (``e…``), as the shared client reports them."""
    items = []
    for tvdb_id, info_hash in enumerate(("c" * 40, "d" * 40), start=10):
        _grab_row(store, info_hash, tvdb_id)
        _owed(store, tmp_path, info_hash)
        items.append(_dead(info_hash, "tm-dev"))
    _grab_row(store, "e" * 40, 20)
    progressing = _dead("e" * 40, "tm-dev")
    progressing.state, progressing.progress, progressing.swarm_seeds = "downloading", 0.4, 5
    items.append(progressing)
    return _client(*items)


def test_every_grab_stalled_together_is_said_on_the_operator_line(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Row 932: two dead grabs and nothing that progresses switch nothing, and the operator reads why."""
    for tvdb_id, info_hash in enumerate(("c" * 40, "d" * 40), start=10):
        _grab_row(store, info_hash, tvdb_id)
        _owed(store, tmp_path, info_hash)
    client = _client(_dead("c" * 40, "tm-dev"), _dead("d" * 40, "tm-dev"))
    console = Console(record=True, width=400)

    _reswitch_before_run(_acquire(store, client), EventBus(), console, tmp_path / "app.db", scope=_SCOPE)

    client.delete.assert_not_called()
    assert t("cli_acquisition.grab.reswitch_withheld_all_stalled", downloads=2) in console.export_text()


def test_unreadable_stall_marks_are_said_on_the_operator_line(
    store: ConcreteAcquireStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Row 932: a stall mark that cannot be read switches nothing, and the operator reads why."""
    _grab_row(store, _OWN_HASH, 2)
    _owed(store, tmp_path, _OWN_HASH)
    client = _client(_dead(_OWN_HASH, "tm-dev"))

    def _locked(_info_hash: str) -> None:
        raise OSError("database is locked")

    monkeypatch.setattr(store.stall_watch, "get", _locked)
    console = Console(record=True, width=400)

    _reswitch_before_run(_acquire(store, client), EventBus(), console, tmp_path / "app.db", scope=_SCOPE)

    client.delete.assert_not_called()
    assert t("cli_acquisition.grab.reswitch_withheld_marks_unreadable", downloads=1) in console.export_text()


def test_a_second_switch_that_raises_leaves_the_first_on_the_operator_line(
    store: ConcreteAcquireStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Row 932, the auditor's condition: the second switch raises; the first one's event and summary line stay."""
    client = _two_dead_beside_a_live_one(store, tmp_path)
    requeue = store.wanted.requeue_for_reswitch

    def _second_raises(wanted_id: int, info_hash: str, now: int) -> bool:
        if info_hash == "d" * 40:
            raise OSError("database is locked")
        return requeue(wanted_id, info_hash, now)

    monkeypatch.setattr(store.wanted, "requeue_for_reswitch", _second_raises)
    bus = EventBus()
    seen: list[GrabReswitched] = []
    bus.subscribe(GrabReswitched, seen.append)
    console = Console(record=True, width=400)

    _reswitch_before_run(_acquire(store, client), bus, console, tmp_path / "app.db", scope=_SCOPE)

    said = console.export_text()
    assert [event.old_hash for event in seen] == ["c" * 40]
    assert t("cli_acquisition.grab.reswitch_summary", reswitched=1, checked=3) in said
    assert t("cli_acquisition.grab.reswitch_stopped", name="Show.S01E01.mkv", error="OSError") in said


def test_a_switch_whose_settlement_raises_is_said_replaced_on_the_operator_line(
    store: ConcreteAcquireStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Row 932, correction (a): the first switch is replaced, then its settlement raises: the line says it was."""
    client = _two_dead_beside_a_live_one(store, tmp_path)

    def _raises(*_args: object, **_kwargs: object) -> None:
        raise OSError("database is locked")

    monkeypatch.setattr("personalscraper.acquire._reswitch.release_entry", _raises)
    console = Console(record=True, width=400)

    _reswitch_before_run(_acquire(store, client), EventBus(), console, tmp_path / "app.db", scope=_SCOPE)

    said = console.export_text()
    after = t("cli_acquisition.grab.reswitch_stopped_after_switch", name="Show.S01E01.mkv", error="OSError")
    assert after in said
    assert t("cli_acquisition.grab.reswitch_stopped", name="Show.S01E01.mkv", error="OSError") not in said


# -- The reswitch judges the files with the delete permit's own rules -----------------------------------------

_C411 = TrackerEconomyConfig(target_ratio=1.0, min_seed_time=259_200)


class _TrackerWithRules:
    """An entry-tracker resolver for which every torrent runs on a tracker whose rules are written."""

    def rule_unknown(self, _item: TorrentItem) -> bool:
        """Say that the torrent's tracker declares its rules."""
        return False


def _stamped(store: ConcreteAcquireStore, tmp_path: Path, tracker: str) -> SimpleNamespace:
    """Stamp met an obligation of *tracker* on the dead grab, and build the context the pass reads.

    Args:
        store: The acquire store.
        tmp_path: The test's scratch directory, where the destruction journal answers.
        tracker: The tracker the obligation names.

    Returns:
        An acquire context whose delete authority knows the rules of ``c411`` alone.
    """
    _grab_row(store, _OWN_HASH, 2)
    row = store.seed.add(
        SeedObligation(
            info_hash=_OWN_HASH, source_tracker=tracker, min_seed_time_s=0, min_ratio=0.0, added_at=1_900_000_000
        )
    )
    store.seed.mark_satisfied(row, 1_900_000_100, "seedTime")
    ensure_app_schema(tmp_path / "app.db")
    authority = DeleteAuthority(
        store,
        economy={"c411": _C411},
        event_bus=EventBus(),
        entry_tracker=_TrackerWithRules(),  # type: ignore[arg-type]
    )
    context = _acquire(store, _client(_dead(_OWN_HASH, "tm-dev")))
    context.delete_authority = authority  # type: ignore[misc]
    return context  # type: ignore[return-value]


def test_a_stamped_row_whose_rules_are_unwritten_keeps_the_dead_grabs_files(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """A stamp under rules nobody wrote frees nothing: the switch removes the entry, keeps the files, says why."""
    context = _stamped(store, tmp_path, "bare-tracker")
    console = Console(record=True, width=400)

    _reswitch_before_run(context, EventBus(), console, tmp_path / "app.db", scope=_SCOPE)  # type: ignore[arg-type]

    context.torrent_client.delete.assert_called_once_with(_OWN_HASH, delete_files=False)
    assert t("cli_acquisition.grab.reswitch_kept_obligation_unknown") in console.export_text()


def test_a_met_row_under_written_rules_still_lets_the_dead_grabs_files_go(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """The counterpart: the permit's rules read the row free, so the files leave with the entry."""
    context = _stamped(store, tmp_path, "c411")

    _reswitch_before_run(context, EventBus(), Console(quiet=True), tmp_path / "app.db", scope=_SCOPE)  # type: ignore[arg-type]

    context.torrent_client.delete.assert_called_once_with(_OWN_HASH, delete_files=True)
