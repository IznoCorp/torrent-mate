"""A dead download switched: the title keeps the instant it was asked, its record is closed, its followers told.

The titles, hashes and provider ids below are invented.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from rich.console import Console

from personalscraper.acquire._reswitch import SwitchedDownload
from personalscraper.acquire.domain import SeedObligation, WantedItem
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.notify.fcm import PushMessage
from personalscraper.app.accounts.rights import Right
from personalscraper.app.notifications.push_events import PushRelay
from personalscraper.app.notifications.push_memory import PushMemory
from personalscraper.app.notifications.quiet_nights import QuietChannel
from personalscraper.commands import acquisition_surroundings as surroundings
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.i18n import Language
from personalscraper.push.dispatch import DispatchReport
from tests._follows import follow_of

_REF = MediaRef(tvdb_id=7)
_ASKED = 1_900_000_000


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """A store on a temp ``acquire.db``."""
    built = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield built
    finally:
        built.close()


def _grabbed(store: ConcreteAcquireStore, info_hash: str, release: str, ref: MediaRef = _REF) -> int:
    """A wanted episode that took a release, with its journey record."""
    followed = follow_of(store, ref, "episode", "Lantern Street")
    rowid = store.wanted.add(
        WantedItem(
            media_ref=ref,
            kind="episode",
            status="pending",
            enqueued_at=_ASKED,
            followed_id=followed,
            season=1,
            episode=2,
        )
    )
    assert store.wanted.claim_for_search(rowid, _ASKED + 1)
    store.wanted.mark_grabbed(rowid, info_hash)
    store.provenance.upsert_grab(
        info_hash, followed_id=followed, media_ref=ref, kind="episode", grabbed_at=_ASKED + 2, release_name=release
    )
    return rowid


def test_a_switch_keeps_the_instant_the_title_was_asked(store: ConcreteAcquireStore) -> None:
    """The cadence clock restarts; the instant asked stays, a second switch included."""
    rowid = _grabbed(store, "aaaa", "First")
    assert store.wanted.asked_at_of(rowid) is None

    assert store.wanted.requeue_for_reswitch(rowid, "aaaa", _ASKED + 500)
    store.wanted.mark_grabbed(rowid, "bbbb")
    assert store.wanted.requeue_for_reswitch(rowid, "bbbb", _ASKED + 900)

    row = store.wanted.get(rowid)
    assert row is not None and row.enqueued_at == _ASKED + 900
    assert store.wanted.asked_at_of(rowid) == _ASKED


def test_a_record_no_torrent_and_nothing_carries_is_closed(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """A switched release's « grabbed » and a stopped journey's « scraped » go; what something carries stays."""
    rowid = _grabbed(store, "switched", "Switched")
    assert store.wanted.requeue_for_reswitch(rowid, "switched", _ASKED + 500)
    for info_hash in ("stopped", "held", "carried", "owed", "staged"):
        store.provenance.upsert_grab(info_hash, followed_id=1, media_ref=_REF, kind="episode", grabbed_at=_ASKED)
    store.provenance.set_ingest("stopped", ingest_path=str(tmp_path / "gone"), ingested_at=_ASKED)
    store.provenance.close_release("stopped")
    store.provenance.set_ingest("staged", ingest_path=str(tmp_path), ingested_at=_ASKED)
    store.seed.add(
        SeedObligation(info_hash="owed", source_tracker="c411", min_seed_time_s=1, min_ratio=1.0, added_at=_ASKED)
    )
    _grabbed(store, "wanted", "Wanted", MediaRef(tvdb_id=8))

    closed = store.provenance.prune_gone(
        frozenset({"held", "unrelated"}), lambda path: Path(path).exists(), carried=frozenset({"carried"})
    )

    assert closed == 2
    left = ("switched", "stopped", "held", "carried", "owed", "staged", "wanted")
    assert [one for one in left if store.provenance.knows(one)] == ["held", "carried", "owed", "staged", "wanted"]


def test_an_empty_client_closes_nothing(store: ConcreteAcquireStore) -> None:
    """A client holding nothing may be loading."""
    store.provenance.upsert_grab("stopped", followed_id=1, media_ref=_REF, kind="episode", grabbed_at=_ASKED)

    assert store.provenance.prune_gone(frozenset(), lambda _path: False, carried=frozenset()) == 0
    assert store.provenance.knows("stopped")


class _Accounts:
    """The asker, and an account that sees everything."""

    def holding(self, right: Right) -> list[SimpleNamespace]:
        """Both may follow."""
        return [SimpleNamespace(id=name, language=Language.FR) for name in ("asker", "keeper")]


class _Switches:
    """Every switch on."""

    def enabled(self, account_id: str, notification_type: str) -> bool:
        """On."""
        return True


class _Push:
    """Records each push and each notice."""

    def __init__(self) -> None:
        """Start empty."""
        self.sent: list[tuple[str, PushMessage]] = []
        self.kept: list[tuple[str, str, dict[str, str]]] = []

    def notify_account(self, account_id: str, message: PushMessage) -> DispatchReport:
        """Record the push."""
        self.sent.append((account_id, message))
        return DispatchReport(delivered=1)

    def keep(self, account_id: str, code: str, params: dict[str, str]) -> None:
        """Record the notice."""
        self.kept.append((account_id, code, params))


def _told_at(
    store: ConcreteAcquireStore, memory_file: Path, hour: int, minute: int, *, replaced: bool
) -> tuple[_Push, list[object]]:
    """Switch a row, take another release when *replaced*, then tell of it at a Paris instant."""
    rowid = _grabbed(store, "aaaa", "Lantern.Street.S01E02.OLD")
    assert store.wanted.requeue_for_reswitch(rowid, "aaaa", _ASKED + 500)
    if replaced:
        store.wanted.mark_grabbed(rowid, "bbbb")
        store.provenance.upsert_grab(
            "bbbb",
            followed_id=1,
            media_ref=_REF,
            kind="episode",
            grabbed_at=_ASKED + 600,
            release_name="Lantern.Street.S01E02.NEW",
        )
    push = _Push()
    at = datetime(2027, 1, 4, hour, minute, tzinfo=ZoneInfo("Europe/Paris")).timestamp()
    relay = PushRelay(
        _Accounts(),
        _Switches(),
        QuietChannel(push, lambda _account: 1, PushMemory(memory_file), clock=lambda: at),
        defer=lambda send: send(),
        notices=push,
        asked_by=lambda _ref, _kind: ("asker",),
        clock=lambda: at,
    )
    # One torrent that two requests held is told once.
    switched: Sequence[SwitchedDownload] = [SwitchedDownload(rowid, "aaaa", "Lantern.Street.S01E02.OLD")] * 2
    reasons = surroundings.tell_replaced(SimpleNamespace(store=store), switched, relay.push_replaced)  # type: ignore[arg-type]
    return push, [(one.code.value, dict(one.params)) for one in reasons]


def test_followers_are_told_once_what_stopped_and_what_replaced_it(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """A notice and a push to who asked, and the run names the title."""
    push, reasons = _told_at(store, tmp_path / "pushed.json", 14, 0, replaced=True)

    params = {
        "title": "Lantern Street S01E02",
        "stopped": "Lantern.Street.S01E02.OLD",
        "release": "Lantern.Street.S01E02.NEW",
    }
    assert push.kept == [("asker", "acquisition.arrived.replaced", params)]
    assert [(account, message.code, message.link) for account, message in push.sent] == [
        ("asker", "acquisition.arrived.replaced", "/acquisition?tab=now")
    ]
    assert reasons == [
        (
            "step.grab.replaced",
            {"name": params["title"], "stopped": params["stopped"], "release": params["release"]},
        )
    ]


@pytest.mark.parametrize(("hour", "minute", "rings"), [(22, 0, 0), (3, 0, 0), (8, 29, 0), (8, 30, 1), (21, 59, 1)])
def test_no_phone_rings_between_22_and_0830_local(
    store: ConcreteAcquireStore, tmp_path: Path, hour: int, minute: int, rings: int
) -> None:
    """At night the notice is kept and the push waits for the morning."""
    push, _reasons = _told_at(store, tmp_path / "pushed.json", hour, minute, replaced=False)

    assert [code for _account, code, _params in push.kept] == ["acquisition.arrived.stopped"]
    assert [message.link for _account, message in push.sent] == ["/acquisition?tab=follows"] * rings


def test_the_switch_closes_the_record_of_the_release_it_removed(
    store: ConcreteAcquireStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run through the grab's own surroundings: the switched release leaves no record « grabbed » for ever."""
    rowid = _grabbed(store, "aaaa", "First")

    def _switch(*_args: object, **_kwargs: object) -> SimpleNamespace:
        """The pass's writes: the row requeued."""
        store.wanted.requeue_for_reswitch(rowid, "aaaa", _ASKED + 500)
        from personalscraper.acquire._reswitch import ReswitchSummary

        return ReswitchSummary(switched=(SwitchedDownload(rowid, "aaaa", "First"),))

    monkeypatch.setattr("personalscraper.acquire._reswitch.reswitch_stalled", _switch)
    acquire = SimpleNamespace(
        store=store,
        torrent_client=SimpleNamespace(get_all_hashes=lambda: {"ANOTHER"}),
        delete_authority=None,
        grab=None,
    )

    switched = surroundings.reswitch_before_run(
        acquire,  # type: ignore[arg-type]
        EventBus(),
        Console(quiet=True),
        tmp_path / "app.db",
        scope=None,
    )

    assert [one.old_hash for one in switched] == ["aaaa"]
    assert not store.provenance.knows("aaaa")


def test_a_torrent_of_another_category_keeps_its_record(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """A torrent moved out of this instance's category is still in the client: its record is not closed."""

    class _Scoped:
        """A client whose own list leaves the other categories out."""

        def get_all_hashes(self) -> set[str]:
            """List this instance's torrents.

            Returns:
                Their hashes.
            """
            return {"MINE"}

        def get_all_hashes_whole(self) -> set[str]:
            """List every torrent.

            Returns:
                Their hashes.
            """
            return {"MINE", "MOVED"}

    for info_hash in ("moved", "gone"):
        store.provenance.upsert_grab(info_hash, followed_id=1, media_ref=_REF, kind="episode", grabbed_at=_ASKED)
        store.provenance.close_release(info_hash)

    surroundings._close_gone_journeys(
        SimpleNamespace(store=store, torrent_client=_Scoped()),  # type: ignore[arg-type]
        tmp_path / "no-app.db",
    )

    assert store.provenance.knows("moved")
    assert not store.provenance.knows("gone")
