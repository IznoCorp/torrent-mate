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


def test_the_module_s_right_sees_everybody_now_and_before(store: AppStore, filled: dict[str, int]) -> None:
    """No finer grain: who may see, sees who watches what, the home and the others."""
    everybody = {"home", "owner", "friend"}
    service, actor = _service(store), _actor(Right.PLAYBACK_VIEW)

    assert (_who_now(service, actor), _who_before(service, actor)) == (everybody, everybody)
    total, _ = service.read_viewings(actor)
    assert total == len(everybody) * 2
    people, devices, since = service.read_choices(actor)
    assert {one.name for one in people} == everybody
    assert {one.name for one in devices} == {f"{name}'s" for name in everybody}
    assert since is not None
    assert {one.person.name for one in service.read_medium(actor, "tmdb", "42", "movie")} == everybody


def test_the_remote_s_right_reads_no_viewing_and_nobody_s_playback(store: AppStore, filled: dict[str, int]) -> None:
    """The household commands; it is not told who watches."""
    service, actor = _service(store), _actor(Right.PLAYBACK_COMMAND)

    for read in (
        lambda: service.read_now(actor),
        lambda: service.read_viewings(actor),
        lambda: service.read_choices(actor),
        lambda: service.read_medium(actor, "tmdb", "42", "movie"),
        lambda: service.read_poster(actor, 1),
    ):
        with pytest.raises(AppForbidden):
            read()


def test_a_poster_is_relayed_of_a_viewing_that_exists(store: AppStore, filled: dict[str, int]) -> None:
    """A number guessed answers as one that does not exist."""
    asked: list[str] = []

    def picture(key: str) -> tuple[bytes, str]:
        asked.append(key)
        return b"img", "image/jpeg"

    service, actor = _service(store, picture=picture), _actor(Right.PLAYBACK_VIEW)
    _, [one, *_] = service.read_viewings(actor)

    assert one.played.poster == f"/api/v1/playback/viewings/{one.row.id}/poster"
    assert service.read_poster(actor, one.row.id) == (b"img", "image/jpeg")
    with pytest.raises(AppNotFound):
        service.read_poster(actor, 999_999)
    assert len(asked) == 1


def test_plex_not_heard_for_long_is_said_away_and_shows_nothing_playing(
    store: AppStore, filled: dict[str, int]
) -> None:
    """A listener that stopped leaves no stale playback on the screen."""
    service = _service(store)
    store.settings.set_setting("playback.heard_at", str(_NOW - 400))

    assert service.read_now(_actor(Right.PLAYBACK_VIEW)) == (_NOW - 400, "away", [])


def test_the_library_s_title_and_poster_are_shown_for_what_it_holds(store: AppStore, filled: dict[str, int]) -> None:
    """One title on every screen."""
    book = TitleBook({("movie", "tmdb", "42"): "Held"}, {("movie", "tmdb", "42"): "/api/v1/media/tmdb/42/poster"})
    view = PlaybackView(store, book=lambda: book, link_of=lambda account: (700, False, "u"))
    service = PlaybackService(store, view, clock=lambda: _NOW)

    seen = next(one for one in service.read_viewings(_actor(Right.PLAYBACK_VIEW))[1] if one.played.provider)

    assert (seen.played.title, seen.played.poster) == ("Held", "/api/v1/media/tmdb/42/poster")


def test_a_medium_s_viewings_are_found_by_its_ids_never_by_a_title(store: AppStore) -> None:
    """By the id the viewing carries or one its Plex item carries; a show's are its episodes'."""
    person = store.playback.put_person(1, plex_id=100, name="owner", circle=Circle.OWNER, now=_NOW)
    row = {"person_id": person, "source": "plex", "ended_at": _NOW, "finished": True, "title": "Same title"}
    film = {**row, "kind": "movie"}
    episode = {**row, "kind": "episode", "season": 1, "episode": 1, "show_key": "900", "rating_key": "901"}
    own = store.playback.add_viewing({**film, "provider": "tmdb", "provider_id": "42", "rating_key": "50"})
    by_item = store.playback.add_viewing({**film, "provider": "imdb", "provider_id": "tt1", "rating_key": "51"})
    shows = store.playback.add_viewing({**episode, "provider": "tvdb", "provider_id": "77"})
    store.playback.add_viewing({**film, "rating_key": "52"})  # unknown medium
    store.playback.add_viewing({**film, "provider": "tmdb", "provider_id": "43", "rating_key": "53"})
    store.playback.put_item_ids("51", [("tmdb", "42"), ("imdb", "tt1")])
    store.playback.put_item_ids("900", [("tvdb", "77"), ("tmdb", "42")])
    # An item matched since to another film: what the viewing says of that provider stands.
    store.playback.put_item_ids("53", [("tmdb", "42")])
    service, actor = _service(store), _actor(Right.PLAYBACK_VIEW)

    def ids(kind: str, provider: str, provider_id: str) -> set[int]:
        total, found = service.read_viewings(actor, kind=kind, medium=(provider, provider_id))
        assert total == len(found)
        return {one.row.id for one in found}

    assert ids("movie", "tmdb", "42") == {own, by_item}
    assert ids("episode", "tmdb", "42") == {shows}
    assert ids("movie", "tvdb", "999") == set()
    [seen] = service.read_medium(actor, "tmdb", "42", "show")
    assert seen.episodes == 1
