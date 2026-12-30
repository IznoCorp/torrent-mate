"""``FollowService`` stores a followed film's year, the client sending none (row 851).

The v1 client sends no year when it creates a follow, and the year is what tells a
sequel from its first film on a title-based tracker. The server reads it from the
provider it already reads: at the follow's creation, and with the poster on the
card's first read. All titles are invented; the providers are fakes.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.app.acquisition.follows import FollowService
from personalscraper.app.acquisition.model import AcquisitionKey
from tests.unit.app.acquisition.follow_world import ALICE, CADENCE, OWNER, SYSTEM, TODAY, FollowWorld, actor

FILM = AcquisitionKey.parse("tmdb:990010")


class _Tmdb:
    """A TMDB fake answering one film's details, and counting its calls."""

    def __init__(self, *, year: int | None, poster: str | None = None, original_language: str | None = None) -> None:
        self.year = year
        self.poster = poster
        self.original_language = original_language
        self.calls: list[int] = []

    def get_movie(self, provider_id: int) -> object:
        self.calls.append(provider_id)
        images = [SimpleNamespace(type="poster", url=self.poster)] if self.poster else []
        return SimpleNamespace(
            title="Invented Saga 5",
            year=self.year,
            overview=None,
            images=images,
            original_language=self.original_language,
        )

    def get_tv(self, provider_id: int) -> object:
        self.calls.append(provider_id)
        images = [SimpleNamespace(type="poster", url=self.poster)] if self.poster else []
        return SimpleNamespace(title="Invented Show", year=self.year, overview=None, images=images)


class _Clients:
    """Opens the ``(tmdb, tvdb)`` pair; the first *refusals* opens fail, as a provider that does not answer."""

    def __init__(self, tmdb: _Tmdb, *, refusals: int = 0) -> None:
        self.tmdb = tmdb
        self.refusals = refusals

    def __call__(self) -> AbstractContextManager[tuple[object, object]]:
        if self.refusals:
            self.refusals -= 1
            raise RuntimeError("provider unavailable")
        return nullcontext((self.tmdb, object()))


@pytest.fixture
def world(tmp_path: Path) -> Iterator[FollowWorld]:
    """A world with an empty acquire store, the seeded roster and an empty queue."""
    built = FollowWorld(tmp_path)
    try:
        yield built
    finally:
        built.close()


def _follows(world: FollowWorld, clients: _Clients) -> FollowService:
    """The world's follow service, with the provider clients given.

    Args:
        world: The world.
        clients: The provider clients.

    Returns:
        The service.
    """
    return FollowService(
        open_store=world.open_store,
        open_ownership=lambda: world.ownership,
        app_store=world.app_store,
        runs=world.runs,
        owner=lambda: OWNER,
        system=lambda: SYSTEM,
        bus=world.bus,
        clock=lambda: world.clock,
        today=lambda: TODAY,
        cadence=CADENCE,
        clients=clients,
    )


def _stored_year(world: FollowWorld) -> int | None:
    """The film follow's stored year."""
    rows = world.store.follow.find_all_by_ref(FILM.ref(), kind="movie")
    assert len(rows) == 1
    assert rows[0].id is not None
    whole = world.store.follow.get(rows[0].id)  # every column: the lookup by ref omits the year
    assert whole is not None
    return whole.year


class TestFilmYear:
    """A film followed with no year ends with its year in the store."""

    def test_a_film_created_without_year_has_it_read_and_stored(self, world: FollowWorld) -> None:
        """The client sends none: the provider's year is stored at creation (no poster, so the card stores nothing)."""
        tmdb = _Tmdb(year=2031)

        _follows(world, _Clients(tmdb)).create(actor(ALICE), FILM, title="Invented Saga 5", kind="movie", year=None)

        assert _stored_year(world) == 2031

    def test_a_year_sent_by_the_client_is_kept(self, world: FollowWorld) -> None:
        """A client that sends a year is welcome: neither the creation nor the card replaces it."""
        tmdb = _Tmdb(year=2031, poster="https://img.test/poster.jpg")

        _follows(world, _Clients(tmdb)).create(actor(ALICE), FILM, title="Invented Saga 5", kind="movie", year=2030)

        assert _stored_year(world) == 2030

    def test_a_provider_that_does_not_answer_leaves_the_create_standing(self, world: FollowWorld) -> None:
        """Fail-soft: the follow is created with no year, for the search to read it."""
        tmdb = _Tmdb(year=2031)

        _follows(world, _Clients(tmdb, refusals=2)).create(
            actor(ALICE), FILM, title="Invented Saga 5", kind="movie", year=None
        )

        assert _stored_year(world) is None

    def test_the_card_read_stores_the_year_with_the_poster(self, world: FollowWorld) -> None:
        """The creation's read failed; the card's first read stores the year beside the poster."""
        tmdb = _Tmdb(year=2031, poster="https://img.test/poster.jpg")

        _follows(world, _Clients(tmdb, refusals=1)).create(
            actor(ALICE), FILM, title="Invented Saga 5", kind="movie", year=None
        )

        assert _stored_year(world) == 2031

    @pytest.mark.parametrize("refusals", [0, 1], ids=["at the follow", "with the poster"])
    def test_a_show_followed_without_a_year_gets_it(self, world: FollowWorld, refusals: int) -> None:
        """A show followed from its sheet had no year, on its card and in its panel: it is read as a film's is."""
        show = AcquisitionKey.parse("tmdb:990011")
        tmdb = _Tmdb(year=2031, poster="https://img.test/poster.jpg")

        _follows(world, _Clients(tmdb, refusals=refusals)).create(
            actor(ALICE), show, title="Invented Show", kind="show", year=None
        )

        (row,) = world.store.follow.find_all_by_ref(show.ref(), kind="show")
        assert row.id is not None
        whole = world.store.follow.get(row.id)
        assert whole is not None
        assert whole.year == 2031
        card = world.store.follow.card(row.id)
        assert card is not None and card.poster_url == "https://img.test/poster.jpg"  # the card read did run


class TestOriginalLanguage:
    """The card's first read stores the film's original language beside its poster (row 857)."""

    def test_the_card_read_stores_the_original_language_with_the_poster(self, world: FollowWorld) -> None:
        """An untagged release of a French original is taken only once the follow holds ``fr``."""
        tmdb = _Tmdb(year=2031, poster="https://img.test/poster.jpg", original_language="fr")

        _follows(world, _Clients(tmdb)).create(actor(ALICE), FILM, title="Invented Saga 5", kind="movie", year=None)

        (row,) = world.store.follow.find_all_by_ref(FILM.ref(), kind="movie")
        assert row.id is not None
        whole = world.store.follow.get(row.id)
        assert whole is not None
        assert whole.original_language == "fr"
