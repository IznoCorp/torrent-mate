"""« … est disponible » is pushed once Plex shows the title, as every process of an environment builds its relay.

The journeys are written in a real ``app.db``; the filing is the dispatch's own event; no Plex is asked. Every title is
invented.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from personalscraper.api.notify.fcm import PushMessage
from personalscraper.app.accounts.actor import RoleKind
from personalscraper.app.accounts.ids import RoleId
from personalscraper.app.accounts.model import Account, Role
from personalscraper.app.accounts.rights import Right
from personalscraper.app.notifications.push_events import PushRelay
from personalscraper.app.notifications.push_memory import push_memory_of
from personalscraper.app.notifications.quiet_nights import QuietChannel
from personalscraper.app.notifications.wiring import build_morning_push, build_push_relay
from personalscraper.app.store.store import AppStore, build_app_store
from personalscraper.app.tunnels.model import BlockReason, ClosureReason, Rung, Tunnel, TunnelId
from personalscraper.conf.models.config import Config
from personalscraper.core.identity import MediaRef
from personalscraper.dispatch.commit_record import filing_for_journey
from personalscraper.dispatch.events import ItemDispatched
from personalscraper.i18n import Language
from personalscraper.push.dispatch import DispatchReport

_ALL = "account-sees-all"
_SHOW = "The Forgotten Lighthouse (2021)"
_SAID = "The Forgotten Lighthouse"
_FOLDER = Path("/Volumes/DiskA/Series") / _SHOW
_STAGED = f"/staging/002-TVSHOWS/{_SHOW}"


class _Push:
    """Records each push; a device takes it, unless told otherwise."""

    def __init__(self) -> None:
        """Start with nothing sent."""
        self.sent: list[PushMessage] = []
        self.dies = False

    def notify_account(self, account_id: str, message: PushMessage) -> DispatchReport:
        """Record the push.

        Args:
            account_id: The account.
            message: The message.

        Returns:
            One device took it.

        Raises:
            KeyboardInterrupt: The process is stopped once the push has left.
        """
        self.sent.append(message)
        if self.dies:
            raise KeyboardInterrupt
        return DispatchReport(delivered=1)

    @property
    def said(self) -> list[tuple[str, dict[str, str | float]]]:
        """Each push's code and parameters."""
        return [(message.code, dict(message.params)) for message in self.sent]


@pytest.fixture
def store(test_config: Config) -> Iterator[AppStore]:
    """The environment's ``app.db``, with one account that reads every acquisition.

    Args:
        test_config: The synthetic configuration.

    Yields:
        The store.
    """
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    app_store = build_app_store(test_config)
    rights = frozenset({Right.LIBRARY_READ, Right.ACQUISITION_FOLLOW, Right.ACQUISITION_SEE_OTHERS})
    app_store.roles.insert_role(Role(id=RoleId("role-all"), name="all", kind=RoleKind.ORDINARY, rights=rights), now=1.0)
    app_store.accounts.insert_account(
        Account(
            id=_ALL,
            name=_ALL,
            email=f"{_ALL}@example.org",
            avatar="",
            role_id="role-all",
            password_hash=None,
            created_at=1.0,
            updated_at=1.0,
            language=Language.FR,
        )
    )
    yield app_store
    app_store.close()


class _Environment:
    """One environment's relays: the worker that files, and the supervisor that looks each minute."""

    def __init__(self, config: Config, store: AppStore) -> None:
        """Hold them.

        Args:
            config: The synthetic configuration.
            store: Its ``app.db``.
        """
        self.config, self.store, self.push = config, store, _Push()

    def relay(self) -> PushRelay:
        """Build a process's relay, its sends made at once.

        Returns:
            The relay.
        """
        relay = build_push_relay(self.config, self.store, self.push)
        relay._defer = lambda send: send()
        return relay

    def file(self, journey: str | None, *episodes: tuple[int, int], run: str = "run-one") -> None:
        """File episodes of the show, in a process of its own.

        Args:
            journey: The journey whose dispatch it is; ``None`` for a pass over the whole staging.
            *episodes: Them.
            run: The run's correlation id.
        """
        event = ItemDispatched(
            source="dispatch.tv",
            item=_SHOW,
            target_disk=Path("/Volumes/DiskA"),
            category_id="tv_shows",
            action="merged",
            target_path=_FOLDER,
            media_ref=MediaRef(tvdb_id=800001),
            correlation_id=run,
            episodes=episodes,
        )
        with filing_for_journey(journey) if journey is not None else nullcontext():
            self.relay().on_item_dispatched(event)

    def look(self, minutes: float = 1) -> None:
        """Have a supervisor just started look at what waits.

        Args:
            minutes: How long after the filing.
        """
        relay = self.relay()
        relay.tell_arrivals(relay._clock() + minutes * 60)


@pytest.fixture
def environment(test_config: Config, store: AppStore) -> _Environment:
    """The environment.

    Args:
        test_config: The synthetic configuration.
        store: Its ``app.db``.

    Returns:
        It.
    """
    return _Environment(test_config, store)


def _journey(store: AppStore, name: str, *carried: tuple[int, int]) -> Tunnel:
    """Save a journey on its Plex check.

    Args:
        store: The store.
        name: Its id.
        *carried: The episodes it carries.

    Returns:
        It.
    """
    journey = Tunnel(
        id=TunnelId(name),
        created_at=900,
        updated_at=900,
        staging_path=_STAGED,
        filed_path=str(_FOLDER),
        carried=carried,
    )
    journey.advance(Rung.DISPATCH, 901)
    journey.advance(Rung.PLEX, 902)
    store.tunnels.save(journey)
    return journey


def _shown(store: AppStore, journey: Tunnel) -> None:
    """Have Plex show what a journey filed.

    Args:
        store: The store.
        journey: The journey.
    """
    journey.done(950)
    store.tunnels.save(journey)


_AVAILABLE = ("acquisition.arrived.episode", {"title": _SAID, "episode": "S01E02"})
_FILED = ("acquisition.arrived.filed_episode", {"title": _SAID, "episode": "S01E02"})


def test_available_is_said_once_plex_shows_it(environment: _Environment, store: AppStore) -> None:
    """Nothing at the filing nor while the check waits; once at its end, whichever supervisor looks."""
    journey = _journey(store, "one", (1, 2))
    environment.file("one", (1, 2))
    environment.look()
    before = list(environment.push.said)
    _shown(store, journey)
    for _ in range(3):
        environment.look(minutes=2)
    environment.file("one", (1, 2))
    environment.look(minutes=40)

    assert before == []
    assert environment.push.said == [_AVAILABLE]


def test_plex_silent_for_half_an_hour_says_it_is_filed_and_never_again(
    environment: _Environment, store: AppStore
) -> None:
    """Past the bound the words claim the filing alone; Plex showing it later says nothing more."""
    journey = _journey(store, "one", (1, 2))
    environment.file("one", (1, 2))
    environment.look(minutes=29)
    before = list(environment.push.said)
    environment.look(minutes=31)
    _shown(store, journey)
    environment.look(minutes=32)

    assert before == []
    assert environment.push.said == [_FILED]


@pytest.mark.parametrize("reason", [BlockReason.PLEX_UNREACHABLE, BlockReason.PLEX_MATCH])
def test_a_check_plex_did_not_pass_says_it_is_filed(
    environment: _Environment, store: AppStore, reason: BlockReason
) -> None:
    """Plex does not answer, or shows another title: the wait ends there."""
    journey = _journey(store, "one", (1, 2))
    environment.file("one", (1, 2))
    journey.block(reason, {}, 940)
    store.tunnels.save(journey)
    environment.look()

    assert environment.push.said == [_FILED]


def test_a_journey_abandoned_before_its_check_ended_proves_nothing(environment: _Environment, store: AppStore) -> None:
    """It is done, and its Plex check never passed."""
    journey = _journey(store, "one", (1, 2))
    environment.file("one", (1, 2))
    journey.block(BlockReason.PLEX_MATCH, {}, 940)
    journey.done(941)
    store.tunnels.save(journey)
    environment.look()

    assert environment.push.said == [_FILED]


def test_a_medium_deleted_before_it_was_told_is_not_announced(environment: _Environment, store: AppStore) -> None:
    """Its files are gone: neither words are true."""
    journey = _journey(store, "one", (1, 2))
    environment.file("one", (1, 2))
    journey.close(ClosureReason.FILES_ABSENT, None, 940)
    store.tunnels.save(journey)
    environment.look()
    environment.look(minutes=40)

    assert environment.push.said == []


def test_a_pass_over_the_staging_says_at_once_it_is_filed(environment: _Environment) -> None:
    """No journey carries it, so no check will ever say that Plex shows it."""
    environment.file(None, (1, 2))

    assert environment.push.said == [_FILED]


def test_a_pack_rings_once_when_plex_shows_every_episode(environment: _Environment, store: AppStore) -> None:
    """Three journeys share the folder one dispatch filed: one push, once the last of them is checked."""
    journeys = [_journey(store, f"e{number}", (1, number)) for number in (1, 2, 3)]
    environment.file("e1", (1, 1), (1, 2), (1, 3))
    for journey in journeys[:2]:
        _shown(store, journey)
    environment.look()
    before = list(environment.push.said)
    _shown(store, journeys[2])
    environment.look(minutes=2)

    assert before == []
    assert environment.push.said == [
        ("acquisition.arrived.episodes", {"title": _SAID, "first": "S01E01", "last": "E03"})
    ]


def test_episodes_filed_one_by_one_each_ring(environment: _Environment, store: AppStore) -> None:
    """Two filings of the show are two arrivals, each told when its own check ends."""
    for number in (1, 2):
        _shown(store, _journey(store, f"e{number}", (1, number)))
        environment.file(f"e{number}", (1, number), run=f"run-{number}")
    environment.look()

    assert [params["episode"] for _, params in environment.push.said] == ["S01E01", "S01E02"]


def test_a_supervisor_stopped_as_it_sends_says_it_again_without_ringing(
    environment: _Environment, store: AppStore
) -> None:
    """The next one repeats the same words in the former's place, marked the device silent; then no more."""
    journey = _journey(store, "one", (1, 2))
    environment.file("one", (1, 2))
    _shown(store, journey)
    environment.push.dies = True
    with pytest.raises(KeyboardInterrupt):
        environment.look()
    environment.push.dies = False
    environment.look(minutes=45)
    environment.look(minutes=46)

    assert environment.push.said == [_AVAILABLE, _AVAILABLE]
    assert [message.webpush_data().get("resent") for message in environment.push.sent] == [None, "true"]
    assert len({message.tag for message in environment.push.sent}) == 1


def test_an_arrival_waiting_in_an_unwritable_memory_is_told_at_once(
    environment: _Environment, store: AppStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What cannot be kept would be lost: it is said as filed instead."""
    _journey(store, "one", (1, 2))

    def refused(*_args: object) -> None:
        raise OSError("read-only")

    monkeypatch.setattr("personalscraper.core.json_ttl_cache.atomic_write_json", refused)
    environment.file("one", (1, 2))

    assert environment.push.said == [_FILED]


def test_an_arrival_left_half_sent_at_its_filing_is_still_told_when_it_waits(
    environment: _Environment, store: AppStore
) -> None:
    """Said to be leaving is not said: the supervisor tells it all the same."""
    environment.push.dies = True
    with pytest.raises(KeyboardInterrupt):
        environment.file("one", (1, 2))  # its journey is unknown yet: said at once, as filed
    environment.push.dies = False
    _journey(store, "one", (1, 2))
    environment.file("one", (1, 2))
    environment.look(minutes=31)

    assert len(environment.push.said) == 2


@pytest.mark.parametrize(
    ("removed", "told"),
    [(None, True), ("folder", False), ("disk", True)],
    ids=["still there", "deleted in the night", "disk not mounted"],
)
def test_a_medium_shown_at_night_and_deleted_before_morning_is_not_announced(
    environment: _Environment, store: AppStore, tmp_path: Path, removed: str | None, told: bool
) -> None:
    """Its journey is done, which nothing ever closes: the folder it filed into says whether it is still held."""
    category = tmp_path / "Series"
    folder = category / _SHOW
    folder.mkdir(parents=True)
    night = datetime(2027, 1, 4, 23, tzinfo=ZoneInfo("Europe/Paris")).timestamp()
    channel = QuietChannel(
        environment.push, lambda _account: 1, push_memory_of(environment.config), clock=lambda: night
    )
    _shown(store, _journey(store, "one", (1, 2)))
    relay = build_push_relay(environment.config, store, channel)
    relay._defer = lambda send: send()
    event = ItemDispatched(
        source="dispatch.tv",
        item=_SHOW,
        target_disk=tmp_path,
        category_id="tv_shows",
        action="merged",
        target_path=folder,
        media_ref=MediaRef(tvdb_id=800001),
        correlation_id="run-one",
        episodes=((1, 2),),
    )
    with filing_for_journey("one"):
        relay.on_item_dispatched(event)
    relay.tell_arrivals(relay._clock() + 60)
    assert environment.push.said == []

    if removed is not None:
        folder.rmdir()
    if removed == "disk":
        category.rmdir()
    # The same look by day, through the environment's own reads of the journeys.
    build_morning_push(environment.config, store, environment.push).tick(night + 10 * 3600)

    assert environment.push.said == ([_AVAILABLE] if told else [])
