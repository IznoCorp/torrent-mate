"""Who may see whose viewings, on each of the reads."""

from __future__ import annotations

from typing import Any

import pytest

from personalscraper.app.accounts.account_repository import AccountRepository  # noqa: F401 — the store's accounts
from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.errors import AppForbidden, AppNotFound
from personalscraper.app.library.one_title import NO_LIBRARY_TITLES, TitleBook
from personalscraper.app.playback.model import Circle
from personalscraper.app.playback.service import PlaybackService, PlaybackView
from personalscraper.app.store.store import AppStore

_NOW = 2_000_000.0


#: Who reads what plays and the history.
_READER = (Right.PLAYBACK_VIEW, Right.PLAYBACK_HISTORY)


def _actor(*rights: Right, account: str = "acc-1") -> Actor:
    """An ordinary account holding some rights."""
    return Actor(
        account_id=AccountId(account),
        name="reader",
        role_id=RoleId("r"),
        role_kind=RoleKind.ORDINARY,
        role_rights=frozenset(rights),
        ceiling=InstanceCeiling(read_only=False, forbidden=frozenset()),
    )


@pytest.fixture
def filled(store: AppStore) -> dict[str, int]:
    """Three people, each with one viewing: the owner, one of the home, a friend. The reader is the owner."""
    people = {}
    for name, number, circle in (("owner", 1, Circle.OWNER), ("home", 7, Circle.HOME), ("friend", 8, Circle.FRIEND)):
        person = store.playback.put_person(number, plex_id=number * 100, name=name, circle=circle, now=_NOW)
        people[name] = person
        device = store.playback.put_device(f"tv-{number}", seen_at=_NOW, name=f"{name}'s", platform="tvOS")
        store.playback.add_viewing(
            {
                "person_id": person,
                "device_id": device,
                "source": "plex",
                "kind": "movie",
                "provider": "tmdb",
                "provider_id": "42",
                "title": f"A film seen by {name}",
                "rating_key": "50",
                "ended_at": _NOW - number,
                "finished": True,
            }
        )
        now = store.playback.add_viewing(
            {
                "person_id": person,
                "device_id": device,
                "source": "heard",
                "kind": "movie",
                "title": f"Playing for {name}",
                "rating_key": "51",
                "started_at": _NOW - 60,
                "finished": False,
            }
        )
        store.playback.put_now(
            session_key=str(number),
            viewing_id=now,
            session_id="s",
            state="playing",
            position_ms=1,
            position_at=_NOW,
            kbps=None,
            reason=None,
            play_id=f"play-{name}",
        )
    store.settings.set_setting("playback.heard_at", str(_NOW))
    store.settings.set_setting("playback.plex", "heard")
    return people


def _service(store: AppStore, *, me: int | None = 700, **kwargs: Any) -> PlaybackService:
    """The service, whose reader is linked to the plex.tv id given."""
    view = PlaybackView(
        store,
        book=lambda: NO_LIBRARY_TITLES,
        link_of=lambda account: None if me is None else (me, False, "uuid-1"),
        **kwargs,
    )
    return PlaybackService(store, view, clock=lambda: _NOW)


def _who_now(service: PlaybackService, actor: Actor) -> set[str]:
    """Who the reader is shown watching now."""
    return {one.person.name for one in service.read_now(actor)[2]}


def _who_before(service: PlaybackService, actor: Actor) -> set[str]:
    """Whose viewings the reader is shown."""
    return {one.person.name for one in service.read_viewings(actor)[1]}


def test_without_the_history_s_right_no_viewing_is_read(store: AppStore, filled: dict[str, int]) -> None:
    """What plays is the module's right; what was watched is another, everybody's right added or not."""
    service, actor = _service(store), _actor(Right.PLAYBACK_VIEW, Right.PLAYBACK_SEE_ALL)

    assert service.read_now(actor)[2]
    for read in (
        lambda: service.read_viewings(actor),
        lambda: service.read_choices(actor),
        lambda: service.read_medium(actor, "tmdb", "42", "movie"),
        lambda: service.read_poster(actor, 1),
    ):
        with pytest.raises(AppForbidden):
            read()


def test_without_the_module_s_right_nothing_is_read(store: AppStore, filled: dict[str, int]) -> None:
    """The four reads refuse."""
    service, nobody = _service(store), _actor()

    for read in (
        lambda: service.read_now(nobody),
        lambda: service.read_viewings(nobody),
        lambda: service.read_choices(nobody),
        lambda: service.read_medium(nobody, "tmdb", "42", "movie"),
    ):
        with pytest.raises(AppForbidden):
            read()


@pytest.mark.parametrize(
    ("rights", "now", "before"),
    [
        ((), {"home"}, {"home"}),
        ((Right.PLAYBACK_SEE_HOME,), {"home", "owner"}, {"home"}),
        ((Right.PLAYBACK_SEE_ALL,), {"home", "owner", "friend"}, {"home", "owner", "friend"}),
    ],
)
def test_each_right_opens_its_circle(
    store: AppStore, filled: dict[str, int], rights: tuple[Right, ...], now: set[str], before: set[str]
) -> None:
    """Oneself always; the home now; everybody, now and before."""
    service, actor = _service(store), _actor(*_READER, *rights)

    assert (_who_now(service, actor), _who_before(service, actor)) == (now, before)
    total, _ = service.read_viewings(actor)
    assert total == len(before) * 2
    people, devices, since = service.read_choices(actor)
    assert {one.name for one in people} == before
    assert {one.name for one in devices} == {f"{name}'s" for name in before}
    assert since is not None
    assert {one.person.name for one in service.read_medium(actor, "tmdb", "42", "movie")} == before


def test_an_account_without_a_plex_link_has_no_viewing_of_its_own(store: AppStore, filled: dict[str, int]) -> None:
    """Nothing is guessed from a name."""
    service, actor = _service(store, me=None), _actor(*_READER)

    assert (_who_now(service, actor), service.read_viewings(actor), service.read_choices(actor)) == (
        set(),
        (0, []),
        ([], [], None),
    )


def test_asking_for_somebody_else_without_the_right_gives_nothing(store: AppStore, filled: dict[str, int]) -> None:
    """The filter narrows what may be seen; it never widens it."""
    service = _service(store)

    assert service.read_viewings(_actor(*_READER), person=filled["friend"]) == (0, [])


def test_a_poster_is_relayed_only_of_a_viewing_the_reader_may_see(store: AppStore, filled: dict[str, int]) -> None:
    """A number guessed answers as one that does not exist."""
    asked: list[str] = []

    def picture(key: str) -> tuple[bytes, str]:
        asked.append(key)
        return b"img", "image/jpeg"

    service, actor = _service(store, picture=picture), _actor(*_READER)
    total, [mine, *_] = service.read_viewings(actor)

    assert mine.played.poster == f"/api/v1/playback/viewings/{mine.row.id}/poster"
    assert service.read_poster(actor, mine.row.id) == (b"img", "image/jpeg")
    friend = _service(store, me=800, picture=picture).read_viewings(actor)[1][0]
    with pytest.raises(AppNotFound):
        service.read_poster(actor, friend.row.id)
    assert asked == ["50"] or asked == ["51"]


def test_plex_not_heard_for_long_is_said_away_and_shows_nothing_playing(
    store: AppStore, filled: dict[str, int]
) -> None:
    """A listener that stopped leaves no stale playback on the screen."""
    service = _service(store)
    store.settings.set_setting("playback.heard_at", str(_NOW - 400))

    assert service.read_now(_actor(*_READER)) == (_NOW - 400, "away", [])


def test_the_library_s_title_and_poster_are_shown_for_what_it_holds(store: AppStore, filled: dict[str, int]) -> None:
    """One title on every screen."""
    book = TitleBook({("movie", "tmdb", "42"): "Held"}, {("movie", "tmdb", "42"): "/api/v1/media/tmdb/42/poster"})
    view = PlaybackView(store, book=lambda: book, link_of=lambda account: (700, False, "u"))
    service = PlaybackService(store, view, clock=lambda: _NOW)

    [seen] = [one for one in service.read_viewings(_actor(*_READER))[1] if one.played.provider]

    assert (seen.played.title, seen.played.poster) == ("Held", "/api/v1/media/tmdb/42/poster")
