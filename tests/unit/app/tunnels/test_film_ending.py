"""A film's follow ends once Plex shows the film, never at its filing (the operator's ruling of 2026-09-15).

Over a ``tmp_path`` ``app.db`` and acquire store: the reconciliation that follows a dispatch and the detection
keep a film whose journey is still on its way to its Plex check, and the end of that journey retires it.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire.detect import DetectOutcome, DetectService
from personalscraper.acquire.domain import FollowedSeries, FollowRequester, WantedItem
from personalscraper.acquire.events import FilmAcquired
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acquisition.follow_repository import FollowRepository
from personalscraper.app.acquisition.model import FollowId, InForce
from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.events import TunnelDone, identity_of
from personalscraper.app.tunnels.film_ending import FilmJourneys, FollowEnding
from personalscraper.app.tunnels.model import BlockReason, ClosureReason, Rung, Tunnel, TunnelId
from personalscraper.app.tunnels.remarks import follow_remark_of
from personalscraper.app.tunnels.service import TunnelService
from personalscraper.app.tunnels.show_ending import EndedShows
from personalscraper.conf.models.acquire import AcquireConfig, CadenceConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.indexer.events import LibraryScanCompleted
from personalscraper.reports.reasons import StepReasonCode
from personalscraper.subscribers.dispatch_reconcile import build_post_dispatch_reconcile_subscriber

_HASH = "c" * 40
_REF = MediaRef(tmdb_id=10_001)
#: When the journey of these tests filed its film.
_FILED_AT = 2
_SCANNED = LibraryScanCompleted(mode="enrich", scanned=1, errors=0, elapsed_s=0.1)


class _OwnsAll:
    """The library's ownership port: it holds everything, until its films are deleted."""

    #: Whether the library holds what it is asked about.
    holds = True

    def owns(self, media_ref: MediaRef, *, kind: str, season: int | None = None, episode: int | None = None) -> bool:
        """Answer the lookup.

        Args:
            media_ref: The work.
            kind: Its kind.
            season: Its season.
            episode: Its episode.

        Returns:
            Whether the library holds everything.
        """
        return self.holds


@pytest.fixture
def app(tmp_path: Path) -> Iterator[AppStore]:
    """A fresh ``app.db``.

    Args:
        tmp_path: The test's directory.

    Yields:
        The store.
    """
    store = AppStore(tmp_path / "app.db")
    try:
        yield store
    finally:
        store.close()


@pytest.fixture
def acquire(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """A fresh ``acquire.db``.

    Args:
        tmp_path: The test's directory.

    Yields:
        The store.
    """
    store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield store
    finally:
        store.close()


def _grabbed_film(acquire: ConcreteAcquireStore) -> tuple[int, int]:
    """Follow a film and take its release.

    Args:
        acquire: The acquire store.

    Returns:
        The follow's id and its wanted row's.
    """
    followed = acquire.follow.add(FollowedSeries(media_ref=_REF, title="Nebula One", added_at=1, kind="movie"))
    wanted = acquire.wanted.add(
        WantedItem(media_ref=_REF, kind="movie", status="pending", enqueued_at=1, followed_id=followed)
    )
    acquire.wanted.mark_grabbed(wanted, _HASH)
    return followed, wanted


def _at_plex(app: AppStore, *, film: tuple[int, int] | None) -> Tunnel:
    """Save a tunnel that filed its film and runs its Plex check.

    Args:
        app: The app store.
        film: The follow and the wanted row it carries; ``None`` for a direct add.

    Returns:
        The tunnel.
    """
    tunnel = Tunnel(id=TunnelId("tunnel-1"), created_at=1, updated_at=1, info_hash=_HASH, media_key="tmdb:10001")
    if film is not None:
        tunnel.followed_id, tunnel.wanted_id = film
    tunnel.advance(Rung.DISPATCH, _FILED_AT)
    tunnel.filed_path = "/library/Nebula One (2026)"
    tunnel.advance(Rung.PLEX, _FILED_AT)
    app.tunnels.save(tunnel)
    return tunnel


def _ending(app: AppStore, tmp_path: Path) -> FollowEnding:
    """What ends a film's follow with its journey, as the composition roots build it.

    Args:
        app: The app store.
        tmp_path: The test's directory.

    Returns:
        The subscriber.
    """
    config = AcquireConfig(db_path=tmp_path / "acquire.db")
    return FollowEnding(
        app.tunnels,
        lambda: build_acquire_store(config),
        FilmJourneys(tmp_path / "app.db").on_their_way,
        EndedShows(app_db=tmp_path / "app.db", index_db=tmp_path / "library.db", plex=lambda: None),
        tmp_path,
    )


def _end(app: AppStore, tunnel: Tunnel, bus: EventBus) -> None:
    """Pass the tunnel's last rung, saved then announced as the rung runner does.

    Args:
        app: The app store.
        tunnel: The tunnel.
        bus: The bus.
    """
    tunnel.done(3)
    app.tunnels.save(tunnel)
    bus.emit(TunnelDone(**identity_of(tunnel)))


@pytest.mark.parametrize("carried", [True, False], ids=["its own request", "a torrent added by hand"])
def test_a_filed_film_keeps_its_follow_until_plex_agrees(
    app: AppStore, acquire: ConcreteAcquireStore, tmp_path: Path, carried: bool
) -> None:
    """The dispatch closes the request and leaves the follow; the passed Plex check removes it and says so."""
    followed, wanted = _grabbed_film(acquire)
    tunnel = _at_plex(app, film=(followed, wanted) if carried else None)
    bus = EventBus()
    said: list[FilmAcquired] = []
    bus.subscribe(FilmAcquired, said.append)
    lobe = SimpleNamespace(store=acquire, ownership=_OwnsAll())
    build_post_dispatch_reconcile_subscriber(
        bus,
        lobe,  # type: ignore[arg-type]
        on_their_way=FilmJourneys(tmp_path / "app.db").on_their_way,
    )

    bus.emit(_SCANNED)

    row, follow = acquire.wanted.get(wanted), acquire.follow.get(followed)
    assert row is not None and row.status == "done"
    assert follow is not None and follow.removed_at is None and follow.active
    assert said == []

    _ending(app, tmp_path).subscribe(bus)
    _end(app, tunnel, bus)

    ended = acquire.follow.get(followed)
    assert ended is not None and ended.removed_at is not None
    assert [event.followed_id for event in said] == [followed]
    assert [event.title for event in said] == [ended.shown_title]
    [kept] = follow_remark_of(tmp_path, tunnel.id)
    assert kept.code is StepReasonCode.FOLLOW_FILM_ENDED


def _detection(acquire: ConcreteAcquireStore, ownership: _OwnsAll, tmp_path: Path) -> DetectService:
    """The detection over the test's stores, reading the journeys as its composition roots do.

    Args:
        acquire: The acquire store.
        ownership: The library's answer.
        tmp_path: The test's directory.

    Returns:
        The service.
    """
    return DetectService(
        store=acquire,
        ownership=ownership,
        registry=MagicMock(),
        event_bus=EventBus(),
        config=SimpleNamespace(acquire=SimpleNamespace(cadence=CadenceConfig())),  # type: ignore[arg-type]
        journeys=FilmJourneys(tmp_path / "app.db"),
    )


def _detected(service: DetectService, *, dry_run: bool = False) -> list[DetectOutcome]:
    """Run one detection.

    Args:
        service: The service.
        dry_run: Whether it writes nothing.

    Returns:
        What it decided, item by item.
    """
    with patch("personalscraper.acquire.detect.poll_catalog", return_value=[]):
        result = service.run(series=None, dry_run=dry_run, today=date(2026, 1, 1), now=100)
    return [action.outcome for action in result.actions]


def _requests(acquire: ConcreteAcquireStore, followed: int) -> list[str]:
    """Read the statuses of a film's requests.

    Args:
        acquire: The acquire store.
        followed: The film's follow.

    Returns:
        One status per request.
    """
    return [row.status for row in acquire.wanted.list_for_followed(followed, kind="movie")]


def test_the_detection_leaves_a_film_whose_plex_check_is_owed(
    app: AppStore, acquire: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """An owned film still at its Plex check is no acquired film yet; once its journey ended, it is."""
    followed, wanted = _grabbed_film(acquire)
    tunnel = _at_plex(app, film=(followed, wanted))
    service = _detection(acquire, _OwnsAll(), tmp_path)

    assert _detected(service) == [DetectOutcome.SKIPPED_OWNED]
    kept = acquire.follow.get(followed)
    assert kept is not None and kept.removed_at is None

    _end(app, tunnel, EventBus())
    assert _detected(service) == [DetectOutcome.FILM_ACQUIRED]


def test_the_end_of_a_journey_leaves_a_film_still_wanted(
    app: AppStore, acquire: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """A journey that ends while its film's request is still open (a replacement asked again) keeps the follow."""
    followed, wanted = _grabbed_film(acquire)
    tunnel = _at_plex(app, film=(followed, wanted))
    bus = EventBus()
    _ending(app, tmp_path).subscribe(bus)

    _end(app, tunnel, bus)

    follow = acquire.follow.get(followed)
    assert follow is not None and follow.removed_at is None


def test_a_film_deleted_while_it_awaits_plex_is_not_asked_again(
    app: AppStore, acquire: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """The library no longer holds the film a journey filed: nothing is searched, and its follow ends with it."""
    followed, wanted = _grabbed_film(acquire)
    tunnel = _at_plex(app, film=(followed, wanted))
    acquire.wanted.mark_done(wanted)
    library = _OwnsAll()
    library.holds = False
    service = _detection(acquire, library, tmp_path)

    assert _detected(service) == [DetectOutcome.SKIPPED_DUP]
    assert _requests(acquire, followed) == ["done"]
    kept = acquire.follow.get(followed)
    assert kept is not None and kept.removed_at is None

    tunnel.close(ClosureReason.FILES_ABSENT, None, 3)
    app.tunnels.save(tunnel)
    assert _detected(service, dry_run=True) == [DetectOutcome.SKIPPED_DUP]
    assert _detected(service) == [DetectOutcome.SKIPPED_DUP]
    assert _requests(acquire, followed) == ["done"]
    ended = acquire.follow.get(followed)
    assert ended is not None and ended.removed_at is not None


@pytest.mark.parametrize("by", ["add", "refollow", "account"])
def test_a_film_followed_again_after_its_deletion_is_asked_again(
    app: AppStore, acquire: ConcreteAcquireStore, tmp_path: Path, by: str
) -> None:
    """A film a person follows again once its follow ended is wanted again, its earlier filing notwithstanding."""
    followed, wanted = _grabbed_film(acquire)
    acquire.requesters.upsert(FollowRequester(followed, "account-1", "follow", floor=None, paused=False, since=1))
    _end(app, _at_plex(app, film=(followed, wanted)), EventBus())
    acquire.wanted.mark_done(wanted)
    acquire.follow.delete(followed)
    if by == "add":
        acquire.follow.add(FollowedSeries(media_ref=_REF, title="Nebula One", added_at=50, kind="movie"))
    elif by == "refollow":
        acquire.follow.refollow(followed)
    else:
        follows = FollowRepository(acquire)
        removed = follows.get_by_id(FollowId(followed))
        assert removed is not None
        again = removed.followed_by(AccountId("account-1"), 50, owner=AccountId("account-1"))
        follows.save(again, InForce(floor=None, paused=False))
    library = _OwnsAll()
    library.holds = False

    assert _detected(_detection(acquire, library, tmp_path)) == [DetectOutcome.ENQUEUED]
    assert sorted(_requests(acquire, followed)) == ["done", "pending"]


def test_a_corrected_film_keeps_its_follow_until_its_correction_passes_plex(
    app: AppStore, acquire: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """The journey a correction ends hands its Plex check over: the follow ends with the correction, not before."""
    followed, wanted = _grabbed_film(acquire)
    tunnel = _at_plex(app, film=(followed, wanted))
    tunnel.block(BlockReason.PLEX_MATCH, {}, 3)
    app.tunnels.save(tunnel)
    acquire.wanted.mark_done(wanted)
    bus = EventBus()
    said: list[FilmAcquired] = []
    bus.subscribe(FilmAcquired, said.append)
    _ending(app, tmp_path).subscribe(bus)
    service = TunnelService(store=app, event_bus=bus, requesters=MagicMock(), plex=None)

    actor = Actor(
        account_id=AccountId("account-1"),
        name="account-1",
        role_id=RoleId("household"),
        role_kind=RoleKind.ORDINARY,
        role_rights=frozenset(Right),
        ceiling=InstanceCeiling(forbidden=frozenset(), read_only=False),
    )
    correction = service.correct_in_place(actor, tunnel.id, TunnelId("tunnel-2"))

    assert correction is not None
    kept = acquire.follow.get(followed)
    assert kept is not None and kept.removed_at is None
    assert said == []

    correction.resume(4)
    correction.advance(Rung.PLEX, 5)
    _end(app, correction, bus)
    ended = acquire.follow.get(followed)
    assert ended is not None and ended.removed_at is not None
    assert [event.followed_id for event in said] == [followed]
