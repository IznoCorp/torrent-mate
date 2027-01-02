"""The shows of the library with a season to propose: the rule, then the list each account reads.

The library is a fake reader over a real ``acquire.db``; titles and ids are invented.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import nullcontext
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.acquire.catalogue import CatalogueEpisode
from personalscraper.acquire.domain import FollowedSeries
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.acquire.viewed_seeds import SeedWeight
from personalscraper.acquire.viewed_suggestions import ViewedSeed
from personalscraper.app.acquisition.new_seasons import NewSeasons, season_to_propose
from personalscraper.app.acquisition.suggestions import Suggestions
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.indexer.library_view import IndexUnavailable
from tests.unit.app.acquisition.test_suggestions import _actor, _Library, _NoTitles, _Rejections

_TODAY = date(2027, 1, 2)


def _season(number: int, count: int, first: date | None) -> list[tuple[int, int, date | None]]:
    """A season of *count* episodes, one a week."""
    return [(number, at + 1, None if first is None else first + timedelta(weeks=at)) for at in range(count)]


def _held(season: int, count: int) -> set[tuple[int, int]]:
    return {(season, at + 1) for at in range(count)}


_TWO_YEARS_AGO = date(2025, 1, 2)
_THREE_YEARS_AGO = date(2024, 1, 2)
_LATELY = date(2026, 11, 2)


@pytest.mark.parametrize(
    ("held", "listed", "expected"),
    [
        pytest.param(
            _held(1, 10), _season(1, 10, _TWO_YEARS_AGO) + _season(2, 8, _LATELY), (2, _LATELY), id="out-lately"
        ),
        pytest.param(
            _held(1, 10),
            _season(1, 10, _TWO_YEARS_AGO) + _season(2, 8, date(2027, 2, 1)),
            (2, date(2027, 2, 1)),
            id="a-month-ahead",
        ),
        pytest.param(
            _held(1, 10),
            _season(1, 10, _TWO_YEARS_AGO) + _season(2, 8, date(2027, 2, 2)),
            None,
            id="announced-too-far-ahead",
        ),
        # The one announced does not bring back, months before, an older one nobody took; its month does.
        pytest.param(
            _held(1, 10),
            _season(1, 10, date(2019, 1, 2)) + _season(2, 8, _THREE_YEARS_AGO) + _season(3, 8, date(2027, 7, 9)),
            None,
            id="an-old-one-waits-for-the-next",
        ),
        # TWO EPISODES IN ONE FILE, or one missing: the show is kept up, and what it lacks is not what is proposed.
        pytest.param(
            _held(1, 9), _season(1, 10, _TWO_YEARS_AGO) + _season(2, 8, _LATELY), (2, _LATELY), id="one-short"
        ),
        pytest.param(
            _held(1, 7),
            _season(1, 10, _THREE_YEARS_AGO) + _season(2, 8, _TWO_YEARS_AGO),
            (2, _TWO_YEARS_AGO),
            id="set-on-73-shows",
        ),
        pytest.param(_held(1, 6), _season(1, 10, _TWO_YEARS_AGO) + _season(2, 8, _LATELY), None, id="too-many-missing"),
        pytest.param(_held(1, 3), _season(1, 10, _TWO_YEARS_AGO) + _season(2, 8, _LATELY), None, id="merely-tried"),
        pytest.param(_held(1, 9), _season(1, 10, _LATELY), None, id="a-hole-is-no-season"),
        pytest.param(
            _held(3, 10),
            _season(1, 10, date(2019, 1, 2)) + _season(2, 10, date(2020, 1, 2)) + _season(3, 10, _TWO_YEARS_AGO),
            None,
            id="an-older-season-is-not-new",
        ),
        pytest.param(
            _held(4, 10),
            _season(1, 10, date(2019, 1, 2))
            + _season(2, 10, date(2020, 1, 2))
            + _season(3, 10, date(2021, 1, 2))
            + _season(4, 10, _TWO_YEARS_AGO)
            + _season(5, 10, _LATELY),
            None,
            id="one-season-in-four",
        ),
        pytest.param(
            _held(1, 10), _season(1, 10, date(2019, 1, 2)) + _season(2, 8, _THREE_YEARS_AGO), None, id="out-long-ago"
        ),
        pytest.param(_held(1, 10), _season(1, 10, _TWO_YEARS_AGO) + _season(2, 8, None), None, id="no-date"),
        pytest.param(_held(0, 2), _season(1, 10, _LATELY), None, id="specials-alone"),
        pytest.param(set(), _season(1, 10, _LATELY), None, id="nothing-held"),
    ],
)
def test_which_season_is_proposed(
    held: set[tuple[int, int]], listed: list[tuple[int, int, date | None]], expected: tuple[int, date] | None
) -> None:
    """A season after the last one held, about to start or lately out, of a show that is kept up."""
    assert season_to_propose(held, listed, _TODAY) == expected


class _Index:
    """The library: two shows, each with its first season whole."""

    def live_items(self, kind: str | None = None) -> list[SimpleNamespace]:
        """The shows."""
        return [
            SimpleNamespace(
                item_id=at,
                kind="show",
                title=f"Show {at}",
                year=2024,
                ids={"tvdb": at, "tmdb": at + 100},
                has_local_poster=False,
                poster_url=None,
            )
            for at in (1, 2)
        ]

    def episode_files(self) -> list[SimpleNamespace]:
        """Five files a show, each of two episodes."""
        return [
            SimpleNamespace(item_id=at, season=1, numbers=range(first, first + 2))
            for at in (1, 2)
            for first in range(1, 11, 2)
        ]


@pytest.fixture
def acquire(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """A store whose catalogue lists a second season of both shows, the second's the later."""
    store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    today = date.today()
    for at in (1, 2):
        listed = _season(1, 10, today - timedelta(days=700)) + _season(2, 8, today + timedelta(days=10 * at - 15))
        store.catalogue.replace_show(
            "tvdb",
            str(at),
            status="Continuing",
            episodes=[CatalogueEpisode(season=s, episode=e, air_date=d, title=None) for s, e, d in listed],
            fetched_at=int(time.time()),
        )
    try:
        yield store
    finally:
        store.close()


def _service(
    tmp_path: Path,
    rejections: _Rejections,
    watched: dict[str, list[ViewedSeed]] | None = None,
    seen: dict[str, set[str]] | None = None,
) -> Suggestions:
    """The service; every account has seen both shows unless told otherwise."""

    def open_store() -> ConcreteAcquireStore:
        return build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))

    return Suggestions(
        open_store=open_store,
        open_ownership=_Library,
        open_index=lambda: nullcontext(_NoTitles()),
        cursor_key=lambda: b"k" * 32,
        rejections=rejections,
        owner=lambda: "account-a",
        bus=EventBus(),
        new_seasons=NewSeasons(open_index=lambda: nullcontext(_Index()), open_store=open_store).read,
        viewed=lambda actor, _store: (watched or {}).get(actor.account_id, []),
        seen=lambda actor: {"show:tvdb:1", "show:tvdb:2"} if seen is None else seen.get(actor.account_id, set()),
    )


def test_the_list_says_the_season_and_its_day_page_after_page(tmp_path: Path, acquire: ConcreteAcquireStore) -> None:
    """The latest season first, each card once, the total on the first page."""
    service = _service(tmp_path, _Rejections({}))

    first = service.read(_actor("account-a"), None, limit=1, apart="seasons")
    second = service.read(_actor("account-a"), first.after, limit=1, apart="seasons")

    assert [(card.provider_id, card.reason, card.season) for card in (*first.items, *second.items)] == [
        ("2", "new_season", 2),
        ("1", "new_season", 2),
    ]
    assert first.items[0].airs_on == date.today() + timedelta(days=5)
    assert (first.seasons_total, second.seasons_total) == (2, None)
    assert service.read(_actor("account-a"), None).seasons_total == 2


def test_a_show_followed_or_rejected_is_not_proposed_to_that_account(
    tmp_path: Path, acquire: ConcreteAcquireStore
) -> None:
    """Followed by one, rejected by another under another of its ids: a third account is still offered both."""
    acquire.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=1), title="Show 1", added_at=1))
    service = _service(tmp_path, _Rejections({"account-b": {("tmdb", "102", "show")}}))

    def read(account: str) -> list[str]:
        return [card.provider_id for card in service.read(_actor(account), None, apart="seasons").items]

    assert (read("account-a"), read("account-b"), read("account-c")) == (["2"], ["1"], ["2", "1"])


def test_a_library_that_cannot_be_read_proposes_nothing(tmp_path: Path, acquire: ConcreteAcquireStore) -> None:
    """No list, never an error over the suggestions; and it is asked again at the next reading."""

    def unreadable() -> nullcontext[_Index]:
        raise IndexUnavailable("no index")

    opened = [unreadable, lambda: nullcontext(_Index())]
    found = NewSeasons(
        open_index=lambda: opened.pop(0)(),
        open_store=lambda: build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db")),
    )

    assert found.read() == ()
    assert len(found.read()) == 2


def test_a_season_is_proposed_to_who_watches_the_show_alone(tmp_path: Path, acquire: ConcreteAcquireStore) -> None:
    """By any id of the show, and each account by its own viewings; nobody saw the first show, nobody is told of it."""
    watching = ViewedSeed(MediaRef(tmdb_id=102), "show", SeedWeight.PART, time.time(), "Show 2")
    service = _service(tmp_path, _Rejections({}), {"account-a": [watching]}, {"account-c": {"show:tvdb:2"}})

    def read(account: str) -> list[str]:
        return [card.provider_id for card in service.read(_actor(account), None, apart="seasons").items]

    assert (read("account-a"), read("account-b"), read("account-c")) == (["2"], [], ["2"])
    assert service.read(_actor("account-b"), None).seasons_total == 0
