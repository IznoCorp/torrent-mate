"""The library routes: the listing, its categories, the recents, the incomplete shows, a membership and a deletion.

Each route makes ONE library service call; these tests hold the wire: the bodies'
shapes, the query parameters' spelling, the statuses and ``Problem`` codes the contract
declares, the rights each operation asks, and the preprod ceiling refusing the deletion.
The facts themselves are proved in ``tests/unit/app/library``; here the service answers
fixed facts, save the deletion served end to end by the composed service over a fixture
index, its deletion authority reading the configured ``acquire.db``.
"""

from __future__ import annotations

import os
import time
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.rights import Right
from personalscraper.app.errors import AppConflict, AppNotFound, AppUnavailable, RefusalCode
from personalscraper.app.library.deleting import LibraryDeletion
from personalscraper.app.library.deletion import (
    DeletionPreview,
    DeletionReport,
    MediaDeletion,
    PlexOutcome,
    PreviewVerdict,
)
from personalscraper.app.library.listing import LibrarySort
from personalscraper.app.library.reads import (
    CategoryCount,
    IncompleteEntry,
    LibraryEntry,
    LibraryPage,
    LibraryReads,
    Membership,
)
from personalscraper.conf.models.api_config import TrackerEconomyConfig, TrackerProviderConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.identity import MediaRef
from personalscraper.http_v1.models.library import LibraryRow
from personalscraper.indexer.library_view import ListingIndex, ListingMark, UnidentifiedItem
from tests.fixtures.acquire_rows import file_journey
from tests.unit.app.library.world import FixtureIndex

_FILM = LibraryEntry(
    title="Heat",
    year=1995,
    kind="movie",
    category_id="movies",
    overview="A thief and a detective.",
    ids={"tmdb": 949, "imdb": "tt0113277"},
    poster_url="https://image.tmdb.org/t/p/w342/heat.jpg",
)

_SHOW = LibraryEntry(
    title="Outer Range",
    year=None,
    kind="show",
    category_id="tv_shows",
    overview=None,
    ids={"tvdb": 404040},
    poster_url=None,
    local_poster=True,
)

_BARE = LibraryEntry(
    title="Friends",
    year=1994,
    kind="show",
    category_id="tv_shows",
    overview=None,
    ids={"tvdb": 79168},
    poster_url=None,
)

_POSTERED = LibraryEntry(
    title="Silo",
    year=2023,
    kind="show",
    category_id="tv_shows",
    overview=None,
    ids={"tvdb": 403245},
    poster_url="https://artworks.thetvdb.com/banners/silo.jpg",
)

#: When a kept medium's seeding is met, in the fakes: epoch seconds.
_OWED_UNTIL = 1_791_835_200

_READ = frozenset({Right.LIBRARY_READ})
_DELETE = frozenset({Right.LIBRARY_DELETE})


@pytest.fixture(autouse=True)
def _production(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test starts on a production instance: no ceiling from the environment.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.
    """
    monkeypatch.delenv("PERSONALSCRAPER_WEB_ROLE", raising=False)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, Any]]:
    """Answer the service's six calls with fixed facts, recording each call.

    ``tmdb/404`` is an id no row holds, ``tmdb/409`` one two rows hold.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.

    Returns:
        The ``(method, arguments)`` of every call, in order.
    """
    calls: list[tuple[str, Any]] = []

    def read_items(
        self: LibraryReads,
        actor: object,
        *,
        category: Sequence[str] | None,
        sort: LibrarySort,
        reversed_: bool,
        query: str | None,
        page: int,
    ) -> LibraryPage:
        """One page holding the film and the show (the real service's refusal of a negative page is tested apart)."""
        calls.append(
            ("read_items", {"category": category, "sort": sort, "reversed": reversed_, "query": query, "page": page})
        )
        return LibraryPage(total=40, matching=2, loaded=38, items=(_FILM, _SHOW))

    def read_unidentified(self: LibraryReads, actor: object) -> tuple[UnidentifiedItem, ...]:
        """One folder no provider id names (not recorded in ``calls``: it rides beside every page)."""
        return (UnidentifiedItem(7, "movie", "Home Video", "/disk1/films/Home Video", "disk1", True),)

    def read_categories(self: LibraryReads, actor: object) -> list[CategoryCount]:
        """Two leaves."""
        calls.append(("read_categories", None))
        return [CategoryCount("movies", 12), CategoryCount("tv_shows_animation", 3)]

    def read_recent(self: LibraryReads, actor: object) -> list[LibraryEntry]:
        """The show, then the film."""
        calls.append(("read_recent", None))
        return [_SHOW, _FILM]

    def read_incomplete(self: LibraryReads, actor: object) -> list[IncompleteEntry]:
        """One show missing two episodes, one missing six with its provider poster."""
        calls.append(("read_incomplete", None))
        return [IncompleteEntry(entry=_BARE, owned=22, aired=24), IncompleteEntry(entry=_POSTERED, owned=4, aired=10)]

    def read_membership(self: LibraryReads, actor: object, ref: MediaRef) -> Membership:
        """The film held twice for TMDB 949, Silo held once and incomplete, nothing for any other id."""
        calls.append(("read_membership", ref))
        if ref.tmdb_id == 949:
            return Membership(in_library=True, rows=2, incomplete=False, ids=_FILM.ids, kind="movie")
        if ref.tvdb_id == 403245:
            return Membership(in_library=True, rows=1, incomplete=True, ids=_POSTERED.ids, kind="show")
        return Membership(in_library=False, rows=0, incomplete=False, ids=None, kind=None)

    def delete_media(
        self: LibraryDeletion,
        actor: object,
        refs: Sequence[MediaRef],
        *,
        known_folders: Mapping[tuple[str, str], int] | None = None,
        seen: Mapping[tuple[str, str], str] | None = None,
        wait_s: float | None = None,
    ) -> DeletionReport:
        """Every medium deleted, but the three refused ids and the four kept ones.

        ``tmdb/503`` is refused as unreadable seed obligations; ``tmdb/601`` is kept for a
        seeding owed until :data:`_OWED_UNTIL`, ``tmdb/602`` for an unplugged disk,
        ``tmdb/603`` for a folder that would not go, ``tmdb/604`` for a folder outside the
        sandbox's roots.
        """
        calls.append(("delete_media", list(refs)))
        if known_folders:
            calls.append(("known_folders", dict(known_folders)))
        for ref in refs:
            params = {"provider": "tmdb", "providerId": str(ref.tmdb_id)}
            if ref.tmdb_id == 404:
                raise AppNotFound("No row holds the id.", code=RefusalCode.MEDIA_NOT_FOUND, params=params)
            if ref.tmdb_id == 409:
                raise AppConflict("Two rows hold the id.", code=RefusalCode.MEDIA_AMBIGUOUS, params=params)
            if ref.tmdb_id == 503:
                raise AppUnavailable("Unreadable.", code=RefusalCode.LIBRARY_OBLIGATIONS_UNREADABLE)
        kept = {601: (1, 0, 0, _OWED_UNTIL), 602: (0, 0, 1, None), 603: (0, 1, 0, None), 604: (0, 0, 0, None)}
        done = tuple(
            MediaDeletion(
                ref=ref,
                folders_deleted=0 if ref.tmdb_id in kept else 1,
                folders_vetoed=kept.get(ref.tmdb_id or 0, (0, 0, 0, None))[0],
                folders_failed=kept.get(ref.tmdb_id or 0, (0, 0, 0, None))[1],
                folders_unreachable=kept.get(ref.tmdb_id or 0, (0, 0, 0, None))[2],
                rows_removed=0 if ref.tmdb_id in kept else 1,
                plex=PlexOutcome.NOT_CONFIGURED,
                owed_until=kept.get(ref.tmdb_id or 0, (0, 0, 0, None))[3],
                folders_refused=int(ref.tmdb_id == 604),
            )
            for ref in refs
        )
        return DeletionReport(deleted=sum(1 for one in done if one.deleted), media=done)

    for name, fake in (
        ("read_items", read_items),
        ("read_unidentified", read_unidentified),
        ("read_categories", read_categories),
        ("read_recent", read_recent),
        ("read_incomplete", read_incomplete),
        ("read_membership", read_membership),
    ):
        monkeypatch.setattr(LibraryReads, name, fake)

    def preview_deletion(self: LibraryDeletion, actor: object, refs: Sequence[MediaRef]) -> tuple[DeletionPreview, ...]:
        """``tmdb/601`` kept for a seeding owed, ``tmdb/409`` refused ambiguous, any other going from one folder."""
        calls.append(("preview_deletion", list(refs)))
        verdicts = {
            601: DeletionPreview(
                ref=MediaRef(tmdb_id=601),
                verdict=PreviewVerdict.KEEPS,
                reason="seed_owed",
                folders=("films/Owed (2021)",),
                owed_until=_OWED_UNTIL,
            ),
            409: DeletionPreview(ref=MediaRef(tmdb_id=409), verdict=PreviewVerdict.REFUSED, reason="media.ambiguous"),
        }
        return tuple(
            verdicts.get(ref.tmdb_id or 0)
            or DeletionPreview(ref=ref, verdict=PreviewVerdict.DELETES, reason=None, folders=("films/One", "films/Two"))
            for ref in refs
        )

    monkeypatch.setattr(LibraryDeletion, "delete_media", delete_media)
    monkeypatch.setattr(LibraryDeletion, "preview_deletion", preview_deletion)
    return calls


_FILM_ITEM = {
    "title": "Heat",
    "category": "movies",
    "overview": "A thief and a detective.",
    "ids": {"tmdb": 949, "imdb": "tt0113277"},
    "poster": "https://image.tmdb.org/t/p/w342/heat.jpg",
    "year": 1995,
    "kind": "movie",
}

_SHOW_ITEM = {
    "title": "Outer Range",
    "category": "tv_shows",
    "overview": None,
    "ids": {"tvdb": 404040},
    "poster": "/api/v1/media/tvdb/404040/poster?kind=show",
    "year": None,
    "kind": "show",
}


class TestReadLibraryIndex:
    """``GET /library/index``."""

    @pytest.fixture
    def marked(self, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
        """Answer two marks, none for « missing », recording each question.

        Args:
            monkeypatch: Pytest's monkeypatch fixture.

        Returns:
            The arguments of every call, in order.
        """
        calls: list[dict[str, Any]] = []

        def read_index(self: LibraryReads, actor: object, **asked: Any) -> ListingIndex | None:
            """Two marks over forty rows."""
            calls.append(asked)
            if asked["sort"] is LibrarySort.MISSING:
                return None
            return ListingIndex(matching=40, marks=(ListingMark("A", 0), ListingMark("K", 12)))

        monkeypatch.setattr(LibraryReads, "read_index", read_index)
        return calls

    def test_the_marks_of_the_question_the_listing_is_asked(
        self, v1_client: Callable[..., TestClient], marked: list[dict[str, Any]]
    ) -> None:
        """The listing's parameters, spelled the same, and its letters."""
        response = v1_client(rights=_READ).get(
            "/library/index?category=movies&category=anime&sort=az&reversed=1&query=heat"
        )

        assert response.status_code == 200
        assert response.json() == {
            "by": "letter",
            "matching": 40,
            "marks": [{"value": "A", "position": 0}, {"value": "K", "position": 12}],
        }
        assert marked == [{"category": ["movies", "anime"], "sort": LibrarySort.AZ, "reversed_": True, "query": "heat"}]

    def test_the_default_order_is_marked_by_month_and_missing_by_nothing(
        self, v1_client: Callable[..., TestClient], marked: list[dict[str, Any]]
    ) -> None:
        """No ``sort`` names the most recent first; « missing » has no landmark."""
        client = v1_client(rights=_READ)

        assert client.get("/library/index").json()["by"] == "month"
        assert client.get("/library/index?sort=missing").json() == {"by": None, "matching": None, "marks": []}

    def test_it_takes_the_right_the_listing_takes(self, v1_client: Callable[..., TestClient]) -> None:
        """Without ``library.read``: 403."""
        assert v1_client(rights=_DELETE).get("/library/index").status_code == 403


class TestReadLibraryItems:
    """``GET /library/items``."""

    def test_one_page_with_its_three_counts(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]]
    ) -> None:
        """No parameter: the most recent first, page 0; the items and the three counts."""
        response = v1_client(rights=_READ).get("/library/items")

        assert response.status_code == 200
        assert response.json() == {
            "total": 40,
            "matching": 2,
            "loaded": 38,
            "items": [_FILM_ITEM, _SHOW_ITEM],
            # The folders no id names ride beside the page: they are on no listing.
            "unidentified": [
                {
                    "title": "Home Video",
                    "kind": "movie",
                    "path": "/disk1/films/Home Video",
                    "disk": "disk1",
                    "diskAway": True,
                }
            ],
        }
        assert asked == [
            ("read_items", {"category": None, "sort": LibrarySort.RECENT, "reversed": False, "query": None, "page": 0})
        ]

    def test_the_query_parameters_reach_the_service(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]]
    ) -> None:
        """Repeated ``category``, ``sort``, ``reversed=1``, ``query`` and ``page``, spelled as in the contract."""
        response = v1_client(rights=_READ).get(
            "/library/items?category=movies_animation&category=tv_shows_animation&sort=missing&reversed=1"
            "&query=heat&page=2"
        )

        assert response.status_code == 200
        assert asked == [
            (
                "read_items",
                {
                    "category": ["movies_animation", "tv_shows_animation"],
                    "sort": LibrarySort.MISSING,
                    "reversed": True,
                    "query": "heat",
                    "page": 2,
                },
            )
        ]

    @pytest.mark.parametrize("query", ["page=abc", "sort=recent", "reversed=true"])
    def test_a_bad_parameter_is_a_bad_request(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]], query: str
    ) -> None:
        """A page that is no integer, a sort or a ``reversed`` outside the enum: 400 ``request.invalid``, no read."""
        response = v1_client(rights=_READ).get(f"/library/items?{query}")

        assert response.status_code == 400
        assert response.json()["code"] == "request.invalid"
        assert asked == []

    def test_a_negative_page_is_a_bad_request(self, v1_client: Callable[..., TestClient], test_config: Config) -> None:
        """The real service refuses a negative page: 400 ``request.invalid`` naming ``page``."""
        response = v1_client(rights=_READ).get("/library/items?page=-1")

        assert response.status_code == 400
        assert (response.json()["code"], response.json()["params"]) == ("request.invalid", {"fields": ["page"]})

    def test_no_session_is_unauthenticated(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]]
    ) -> None:
        """No session: 401, no read."""
        assert v1_client(role=None).get("/library/items").status_code == 401
        assert asked == []

    def test_without_library_read_it_is_forbidden(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]]
    ) -> None:
        """A role without ``library.read``: 403 ``right.missing`` naming it, no read."""
        response = v1_client(rights=_DELETE).get("/library/items")

        assert response.status_code == 403
        assert (response.json()["code"], response.json()["params"]) == ("right.missing", {"rights": ["library.read"]})
        assert asked == []


class TestReadLibraryCategories:
    """``GET /library/categories``."""

    def test_the_leaves_and_their_counts(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]]
    ) -> None:
        """Each engine leaf with its count."""
        response = v1_client(rights=_READ).get("/library/categories")

        assert response.status_code == 200
        assert response.json() == [{"id": "movies", "count": 12}, {"id": "tv_shows_animation", "count": 3}]
        assert asked == [("read_categories", None)]

    def test_no_session_is_unauthenticated(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]]
    ) -> None:
        """No session: 401."""
        assert v1_client(role=None).get("/library/categories").status_code == 401
        assert asked == []

    def test_without_library_read_it_is_forbidden(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]]
    ) -> None:
        """A role without ``library.read``: 403 ``right.missing``."""
        response = v1_client(rights=_DELETE).get("/library/categories")

        assert response.status_code == 403
        assert response.json()["code"] == "right.missing"
        assert asked == []


class TestReadLibraryRecent:
    """``GET /library/recent``."""

    def test_the_recent_rows_carry_no_category_nor_overview(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]]
    ) -> None:
        """Each row: title, ids, poster, year and kind — a folder poster through the poster route."""
        response = v1_client(rights=_READ).get("/library/recent")

        assert response.status_code == 200
        assert response.json() == [
            {
                "title": "Outer Range",
                "ids": {"tvdb": 404040},
                "poster": "/api/v1/media/tvdb/404040/poster?kind=show",
                "year": None,
                "kind": "show",
            },
            {
                "title": "Heat",
                "ids": {"tmdb": 949, "imdb": "tt0113277"},
                "poster": "https://image.tmdb.org/t/p/w342/heat.jpg",
                "year": 1995,
                "kind": "movie",
            },
        ]
        assert asked == [("read_recent", None)]

    def test_no_session_is_unauthenticated(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]]
    ) -> None:
        """No session: 401."""
        assert v1_client(role=None).get("/library/recent").status_code == 401
        assert asked == []

    def test_without_library_read_it_is_forbidden(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]]
    ) -> None:
        """A role without ``library.read``: 403 ``right.missing``."""
        response = v1_client(rights=_DELETE).get("/library/recent")

        assert response.status_code == 403
        assert response.json()["code"] == "right.missing"
        assert asked == []


class TestReadLibraryIncomplete:
    """``GET /library/incomplete``."""

    def test_each_show_with_its_held_and_aired_counts(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]]
    ) -> None:
        """A show: title, counts, year, ids, poster (null, or its provider's), its leaf category and ``kind`` show."""
        response = v1_client(rights=_READ).get("/library/incomplete")

        assert response.status_code == 200
        assert response.json() == [
            {
                "title": "Friends",
                "owned": 22,
                "aired": 24,
                "onItsWay": 0,
                "onlyAsked": 0,
                "year": 1994,
                "ids": {"tvdb": 79168},
                "poster": None,
                "category": "tv_shows",
                "kind": "show",
            },
            {
                "title": "Silo",
                "owned": 4,
                "aired": 10,
                "onItsWay": 0,
                "onlyAsked": 0,
                "year": 2023,
                "ids": {"tvdb": 403245},
                "poster": "https://artworks.thetvdb.com/banners/silo.jpg",
                "category": "tv_shows",
                "kind": "show",
            },
        ]
        assert asked == [("read_incomplete", None)]

    def test_a_show_whose_year_nothing_states_is_served_without_one(
        self, v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A year-less incomplete show answers ``year: null``, as the contract declares it (N1)."""

        def read_incomplete(self: LibraryReads, actor: object) -> list[IncompleteEntry]:
            """The year-less show, missing aired episodes."""
            return [IncompleteEntry(entry=_SHOW, owned=3, aired=8)]

        monkeypatch.setattr(LibraryReads, "read_incomplete", read_incomplete)

        response = v1_client(rights=_READ).get("/library/incomplete")

        assert response.status_code == 200
        assert [(show["title"], show["year"]) for show in response.json()] == [("Outer Range", None)]

    def test_no_session_is_unauthenticated(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]]
    ) -> None:
        """No session: 401."""
        assert v1_client(role=None).get("/library/incomplete").status_code == 401
        assert asked == []

    def test_without_library_read_it_is_forbidden(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]]
    ) -> None:
        """A role without ``library.read``: 403 ``right.missing``."""
        response = v1_client(rights=_DELETE).get("/library/incomplete")

        assert response.status_code == 403
        assert response.json()["code"] == "right.missing"
        assert asked == []


class TestReadLibraryMembership:
    """``GET /library/membership``."""

    def test_a_held_medium(self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]]) -> None:
        """Held by two rows: in the library, a duplicate, its ids and kind."""
        response = v1_client(rights=_READ).get("/library/membership?provider=tmdb&providerId=949")

        assert response.status_code == 200
        assert response.json() == {
            "inLibrary": True,
            "rows": 2,
            "incomplete": False,
            "ids": {"tmdb": 949, "imdb": "tt0113277"},
            "kind": "movie",
        }
        assert asked == [("read_membership", MediaRef(tmdb_id=949))]

    def test_a_held_show_missing_episodes(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]]
    ) -> None:
        """Held once with aired episodes missing: ``incomplete`` true, its ids and kind."""
        response = v1_client(rights=_READ).get("/library/membership?provider=tvdb&providerId=403245")

        assert response.status_code == 200
        assert response.json() == {
            "inLibrary": True,
            "rows": 1,
            "incomplete": True,
            "ids": {"tvdb": 403245},
            "kind": "show",
        }

    def test_a_medium_not_held(self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]]) -> None:
        """Not held: no rows, null ids and kind."""
        response = v1_client(rights=_READ).get("/library/membership?provider=tvdb&providerId=1")

        assert response.status_code == 200
        assert response.json() == {"inLibrary": False, "rows": 0, "incomplete": False, "ids": None, "kind": None}
        assert asked == [("read_membership", MediaRef(tvdb_id=1))]

    @pytest.mark.parametrize(
        "query", ["provider=tmdb&providerId=abc", "provider=plex&providerId=1", "provider=tmdb", "providerId=1"]
    )
    def test_a_bad_identity_is_a_bad_request(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]], query: str
    ) -> None:
        """A malformed id, a provider outside the enum, or either half missing: 400 ``request.invalid``, no read."""
        response = v1_client(rights=_READ).get(f"/library/membership?{query}")

        assert response.status_code == 400
        assert response.json()["code"] == "request.invalid"
        assert asked == []

    def test_no_session_is_unauthenticated(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]]
    ) -> None:
        """No session: 401."""
        assert v1_client(role=None).get("/library/membership?provider=tmdb&providerId=949").status_code == 401
        assert asked == []

    def test_without_library_read_it_is_forbidden(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]]
    ) -> None:
        """A role without ``library.read``: 403 ``right.missing``."""
        response = v1_client(rights=_DELETE).get("/library/membership?provider=tmdb&providerId=949")

        assert response.status_code == 403
        assert response.json()["code"] == "right.missing"
        assert asked == []


def _delete(client: TestClient, media: list[dict[str, str]]) -> Any:
    """Send ``deleteLibraryItems`` with a body (``TestClient.delete`` takes none).

    Args:
        client: The client.
        media: The body's ``media``.

    Returns:
        The response.
    """
    return client.request("DELETE", "/library/items", json={"media": media})


class TestDeleteLibraryItems:
    """``DELETE /library/items``."""

    def test_each_medium_is_answered(self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]]) -> None:
        """Two media named by their ids: both parsed, one service call, each answered deleted."""
        response = _delete(
            v1_client(rights=_DELETE),
            [{"provider": "tmdb", "providerId": "949"}, {"provider": "tvdb", "providerId": "79168"}],
        )

        assert response.status_code == 200
        assert response.json() == {
            "media": [
                {
                    "ref": {"provider": "tmdb", "providerId": "949"},
                    "outcome": "deleted",
                    "reason": None,
                    "owedUntil": None,
                    "tracker": None,
                    "foldersDeleted": 1,
                    "foldersPartlyDeleted": 0,
                    "foldersOfAnotherMedium": [],
                    "plexFollows": False,
                    "act": None,
                },
                {
                    "ref": {"provider": "tvdb", "providerId": "79168"},
                    "outcome": "deleted",
                    "reason": None,
                    "owedUntil": None,
                    "tracker": None,
                    "foldersDeleted": 1,
                    "foldersPartlyDeleted": 0,
                    "foldersOfAnotherMedium": [],
                    "plexFollows": False,
                    "act": None,
                },
            ]
        }
        assert asked == [("delete_media", [MediaRef(tmdb_id=949), MediaRef(tvdb_id=79168)])]

    def test_a_kept_medium_is_answered_with_its_reason(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]]
    ) -> None:
        """Kept for a seeding owed (with its date), an unplugged disk, a failed folder, a folder outside its roots.

        The fourth is the sandbox's refusal (row 718); the fifth went (R2).
        """
        response = _delete(
            v1_client(rights=_DELETE),
            [{"provider": "tmdb", "providerId": provider_id} for provider_id in ("601", "602", "603", "604", "949")],
        )

        assert response.status_code == 200
        assert [(one["outcome"], one["reason"], one["owedUntil"]) for one in response.json()["media"]] == [
            ("kept", "seed_owed", _OWED_UNTIL),
            ("kept", "disk_unreachable", None),
            ("kept", "failed", None),
            ("kept", "outside_sandbox", None),
            ("deleted", None, None),
        ]

    @pytest.mark.parametrize(
        ("provider_id", "status", "code"),
        [
            ("404", 404, "media.not_found"),
            ("409", 409, "media.ambiguous"),
            ("503", 503, "library.obligations_unreadable"),
        ],
    )
    def test_a_refusal_is_answered_as_a_problem(
        self,
        v1_client: Callable[..., TestClient],
        asked: list[tuple[str, Any]],
        provider_id: str,
        status: int,
        code: str,
    ) -> None:
        """An id no row holds, an id two rows hold, unreadable obligations: status and code."""
        response = _delete(v1_client(rights=_DELETE), [{"provider": "tmdb", "providerId": provider_id}])

        assert response.status_code == status
        assert response.json()["code"] == code
        assert response.json()["status"] == status

    @pytest.mark.parametrize(
        "body",
        [
            {"media": []},
            {},
            {"media": [{"provider": "tmdb", "providerId": "abc"}]},
            {"media": [{"provider": "plex", "providerId": "1"}]},
            {"titles": ["Heat"]},
        ],
    )
    def test_a_bad_body_is_a_bad_request(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]], body: dict[str, Any]
    ) -> None:
        """No medium, a malformed id, a provider outside the enum, an unknown field: 400, nothing deleted."""
        response = v1_client(rights=_DELETE).request("DELETE", "/library/items", json=body)

        assert response.status_code == 400
        assert response.json()["code"] == "request.invalid"
        assert asked == []

    def test_no_session_is_unauthenticated(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]]
    ) -> None:
        """No session: 401, nothing deleted."""
        assert _delete(v1_client(role=None), [{"provider": "tmdb", "providerId": "949"}]).status_code == 401
        assert asked == []

    def test_without_library_delete_it_is_forbidden(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]]
    ) -> None:
        """A role with ``library.read`` alone: 403 ``right.missing`` naming ``library.delete``, nothing deleted."""
        response = _delete(v1_client(rights=_READ), [{"provider": "tmdb", "providerId": "949"}])

        assert response.status_code == 403
        assert (response.json()["code"], response.json()["params"]) == ("right.missing", {"rights": ["library.delete"]})
        assert asked == []

    def test_a_ceiling_forbidding_it_refuses_it_even_to_an_admin(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]]
    ) -> None:
        """An instance ceiling forbidding ``library.delete``: 403, the Admin's ask too, nothing deleted."""
        ceiling = InstanceCeiling(forbidden=frozenset({Right.LIBRARY_DELETE}), read_only=False)

        response = _delete(v1_client(role="admin", ceiling=ceiling), [{"provider": "tmdb", "providerId": "949"}])

        assert response.status_code == 403
        assert response.json()["code"] == "instance.forbidden_write"
        assert asked == []

    def test_the_preprod_environment_lets_an_admin_delete(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Under ``PERSONALSCRAPER_ENV=staging``, no ceiling injected: the preprod deletes in its own library, 200."""
        monkeypatch.setenv("PERSONALSCRAPER_ENV", "staging")

        response = _delete(v1_client(role="admin"), [{"provider": "tmdb", "providerId": "949"}])

        assert response.status_code == 200
        assert [one["outcome"] for one in response.json()["media"]] == ["deleted"]
        assert asked != []


class TestPreviewLibraryDeletion:
    """``GET /library/deletion-preview``."""

    def test_each_medium_is_answered_with_its_verdict(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]]
    ) -> None:
        """Three media, one call: one kept with its date, one whose request would be refused, one going."""
        response = v1_client(rights=_DELETE).get(
            "/library/deletion-preview", params={"media": ["tmdb:601", "tmdb:409", "tvdb:79168"]}
        )

        assert response.status_code == 200
        assert [
            (one["verdict"], one["reason"], one["owedUntil"], one["folders"]) for one in response.json()["media"]
        ] == [
            ("keeps", "seed_owed", _OWED_UNTIL, ["films/Owed (2021)"]),
            ("refused", "media.ambiguous", None, []),
            ("deletes", None, None, ["films/One", "films/Two"]),
        ]
        assert asked == [("preview_deletion", [MediaRef(tmdb_id=601), MediaRef(tmdb_id=409), MediaRef(tvdb_id=79168)])]

    @pytest.mark.parametrize("media", ["tmdb", "nope:1", "tmdb:abc", "tmdb:"])
    def test_a_malformed_identity_is_a_bad_request(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]], media: str
    ) -> None:
        """An identity that is not ``<provider>:<providerId>`` is refused before anything is read."""
        response = v1_client(rights=_DELETE).get("/library/deletion-preview", params={"media": [media]})

        assert response.status_code == 400
        assert response.json()["code"] == "request.invalid"
        assert asked == []

    def test_without_library_delete_it_is_forbidden(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]]
    ) -> None:
        """The preview is the deletion's read: it asks the deletion's right."""
        response = v1_client(rights=_READ).get("/library/deletion-preview", params={"media": ["tmdb:949"]})

        assert response.status_code == 403
        assert asked == []


class TestTheFoldersADeletionKnows:
    """``deleteLibraryItems`` carries the folders its asker was told of."""

    def test_the_count_named_reaches_the_service(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, Any]]
    ) -> None:
        """``folders`` on a medium is handed to the deletion under that medium's identity."""
        response = _delete(
            v1_client(rights=_DELETE),
            [{"provider": "tmdb", "providerId": "949", "folders": 2}, {"provider": "tvdb", "providerId": "79168"}],  # type: ignore[dict-item]
        )

        assert response.status_code == 200
        assert asked == [
            ("delete_media", [MediaRef(tmdb_id=949), MediaRef(tvdb_id=79168)]),
            ("known_folders", {("tmdb", "949"): 2}),
        ]


class TestPosterOfARow:
    """A row's poster when only its folder holds one: ``readMediaPoster``'s URL at the id the interface names it by."""

    @staticmethod
    def _row(kind: str, ids: dict[str, int | str]) -> LibraryRow:
        """Map an entry whose poster only its folder holds.

        Args:
            kind: ``movie`` or ``show``.
            ids: Its provider ids.

        Returns:
            The row.
        """
        entry = LibraryEntry(
            title="Dune",
            year=2021,
            kind=kind,  # type: ignore[arg-type]
            category_id="movies",
            overview=None,
            ids=ids,
            poster_url=None,
            local_poster=True,
        )
        return LibraryRow.from_entry(entry)

    def test_a_film_is_named_by_its_tmdb_id_first(self) -> None:
        """A film with a TVDB and a TMDB id: the TMDB poster URL (the interface's MOVIE_ORDER)."""
        row = self._row("movie", {"tvdb": 1234, "tmdb": 438631})
        assert row.poster == "/api/v1/media/tmdb/438631/poster?kind=movie"

    def test_a_show_is_named_by_its_tvdb_id_first(self) -> None:
        """A show with both ids: the TVDB poster URL."""
        assert self._row("show", {"tmdb": 438631, "tvdb": 1234}).poster == "/api/v1/media/tvdb/1234/poster?kind=show"

    def test_a_medium_with_an_imdb_id_only(self) -> None:
        """An IMDb id alone: the IMDb poster URL."""
        assert self._row("movie", {"imdb": "tt1160419"}).poster == "/api/v1/media/imdb/tt1160419/poster?kind=movie"

    def test_a_folder_poster_wins_over_the_providers_url(self) -> None:
        """A held medium whose folder holds a poster is shown with it, whatever URL the NFO names."""
        entry = LibraryEntry(
            title="Dune",
            year=2021,
            kind="show",
            category_id="tv_shows",
            overview=None,
            ids={"tvdb": 1234},
            poster_url="https://www.thetvdb.com/banners/posters/1234-1.jpg",
            local_poster=True,
        )
        assert LibraryRow.from_entry(entry).poster == "/api/v1/media/tvdb/1234/poster?kind=show"


class TestDeleteLibraryItemsEndToEnd:
    """``DELETE /library/items`` through the composed service: its deletion authority reads ``acquire.db``."""

    @pytest.fixture
    def folder(self, test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        """One film held in the fixture index, its folder on a faked mounted disk.

        Args:
            test_config: The synthetic config; its ``library.db`` is the fixture index.
            tmp_path: Pytest's temporary directory.
            monkeypatch: Pytest's patcher, faking the mount points.

        Returns:
            The film's folder.
        """
        root = tmp_path / "Disk1" / "medias"
        mounts = {root.parent.resolve(), Path("/")}
        monkeypatch.setattr(os.path, "ismount", lambda path: Path(path) in mounts)
        library_db = Path(test_config.indexer.db_path)
        library_db.parent.mkdir(parents=True, exist_ok=True)
        index = FixtureIndex(library_db)
        index.mount(1, root)
        movie = index.item("Heat", tmdb="949")
        index.movie_file(movie, "films/Heat (1995)")
        index.conn.close()
        folder = root / "films" / "Heat (1995)"
        folder.mkdir(parents=True)
        (folder / "movie.mkv").write_bytes(b"x")
        return folder

    @staticmethod
    def _rows(test_config: Config) -> int:
        """How many index rows ``library.db`` holds.

        Args:
            test_config: The synthetic config.

        Returns:
            The ``media_item`` rows.
        """
        import sqlite3

        with sqlite3.connect(str(test_config.indexer.db_path)) as conn:
            return int(conn.execute("SELECT COUNT(*) FROM media_item").fetchone()[0])

    @staticmethod
    def _store_without_obligation(test_config: Config) -> None:
        """Create ``acquire.db``, migrated, holding no seed obligation (as the pipeline leaves it).

        Args:
            test_config: The synthetic config.
        """
        store = build_acquire_store(test_config.acquire)
        try:
            store.seed.list_unreleased()
        finally:
            store.close()

    def test_a_medium_no_tracker_is_owed_goes(
        self, v1_client: Callable[..., TestClient], test_config: Config, folder: Path
    ) -> None:
        """``acquire.db`` readable, no seed obligation: the folder goes, the medium answered deleted."""
        self._store_without_obligation(test_config)

        response = _delete(v1_client(role="admin"), [{"provider": "tmdb", "providerId": "949"}])

        assert response.status_code == 200
        assert response.json()["media"][0]["outcome"] == "deleted"
        assert not folder.exists()

    def test_absent_obligations_refuse_the_deletion_and_create_nothing(
        self, v1_client: Callable[..., TestClient], test_config: Config, folder: Path
    ) -> None:
        """No ``acquire.db``: 503 ``library.obligations_unreadable``, the folder intact, no ``acquire.db`` made (R1)."""
        acquire_db = Path(test_config.acquire.db_path)
        assert not acquire_db.exists()

        response = _delete(v1_client(role="admin"), [{"provider": "tmdb", "providerId": "949"}])

        assert response.status_code == 503
        assert response.json()["code"] == "library.obligations_unreadable"
        assert (folder / "movie.mkv").is_file()
        assert not acquire_db.exists()
        assert self._rows(test_config) == 1

    def test_corrupt_obligations_refuse_the_deletion_and_quarantine_nothing(
        self, v1_client: Callable[..., TestClient], test_config: Config, folder: Path
    ) -> None:
        """``acquire.db`` of corrupt bytes: 503, the folder intact, the file left as it was, nothing beside it (R1)."""
        acquire_db = Path(test_config.acquire.db_path)
        acquire_db.parent.mkdir(parents=True, exist_ok=True)
        acquire_db.write_bytes(b"not a database, corrupt bytes" * 64)

        response = _delete(v1_client(role="admin"), [{"provider": "tmdb", "providerId": "949"}])

        assert response.status_code == 503
        assert response.json()["code"] == "library.obligations_unreadable"
        assert (folder / "movie.mkv").is_file()
        assert acquire_db.read_bytes() == b"not a database, corrupt bytes" * 64
        assert sorted(path.name for path in acquire_db.parent.glob("acquire.db*")) == ["acquire.db"]

    def test_a_medium_still_owed_to_a_tracker_is_kept(
        self,
        v1_client: Callable[..., TestClient],
        test_config: Config,
        folder: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """An unmet seed obligation: kept, ``seed_owed`` with its date; the folder and the index row survive (N7).

        Its tracker declares its economy: a tracker that declares none keeps the medium undated (row 832).
        """
        economy = TrackerEconomyConfig(target_ratio=2.0, min_seed_time=86_400)
        monkeypatch.setitem(
            test_config.tracker.providers, "tracker-one", TrackerProviderConfig(enabled=True, economy=economy)
        )
        added_at = int(time.time())
        store = build_acquire_store(test_config.acquire)
        try:
            store.seed.add(
                SeedObligation(
                    info_hash="obligation-one",
                    source_tracker="tracker-one",
                    min_seed_time_s=86_400,
                    min_ratio=1.0,
                    added_at=added_at,
                    dispatched_path=str(folder / "movie.mkv"),
                )
            )
        finally:
            store.close()

        response = _delete(v1_client(role="admin"), [{"provider": "tmdb", "providerId": "949"}])

        assert response.status_code == 200
        assert response.json() == {
            "media": [
                {
                    "ref": {"provider": "tmdb", "providerId": "949"},
                    "outcome": "kept",
                    "reason": "seed_owed",
                    "owedUntil": added_at + 86_400,
                    "tracker": None,
                    "foldersDeleted": 0,
                    "foldersPartlyDeleted": 0,
                    "foldersOfAnotherMedium": [],
                    "plexFollows": False,
                    "act": None,
                }
            ]
        }
        assert (folder / "movie.mkv").is_file()
        assert self._rows(test_config) == 1
        # THE VERDICT BEFORE THE ACT IS THE SAME ONE: the preview reads the deletion's own authority.
        preview = v1_client(role="admin").get("/library/deletion-preview", params={"media": ["tmdb:949"]})
        assert preview.status_code == 200
        [previewed] = preview.json()["media"]
        assert (previewed["verdict"], previewed["reason"], previewed["owedUntil"]) == (
            "keeps",
            "seed_owed",
            added_at + 86_400,
        )
        assert previewed["folders"] == [f"{folder.parent.name}/{folder.name}"]

    def test_the_preview_of_a_medium_nothing_keeps_says_it_goes_and_deletes_nothing(
        self, v1_client: Callable[..., TestClient], test_config: Config, folder: Path
    ) -> None:
        """A medium no tracker is owed: the preview says it would go, lists its folder, and it is still there."""
        self._store_without_obligation(test_config)

        response = v1_client(role="admin").get("/library/deletion-preview", params={"media": ["tmdb:949"]})

        assert response.status_code == 200
        [previewed] = response.json()["media"]
        assert previewed.pop("state")  # what its folders hold, to hand back with the deletion
        assert previewed == {
            "ref": {"provider": "tmdb", "providerId": "949"},
            "verdict": "deletes",
            "reason": None,
            "owedUntil": None,
            "tracker": None,
            "folders": [f"{folder.parent.name}/{folder.name}"],
            "foldersGone": 0,
            "foldersOfAnotherMedium": [],
        }
        assert (folder / "movie.mkv").is_file()
        assert self._rows(test_config) == 1

    def test_an_accented_medium_still_owed_is_kept_whatever_the_unicode_form(
        self,
        v1_client: Callable[..., TestClient],
        test_config: Config,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Row 879: the index names the folder decomposed (an HFS+ listing), the row holds it composed: kept.

        Before the fix the permit compared bytes, found nothing under the folder and the medium was deleted.
        """
        title = unicodedata.normalize("NFC", "\u00c9t\u00e9 Br\u00fbl\u00e9 (2031)")
        root = tmp_path / "Disk1" / "medias"
        mounts = {root.parent.resolve(), Path("/")}
        monkeypatch.setattr(os.path, "ismount", lambda path: Path(path) in mounts)
        library_db = Path(test_config.indexer.db_path)
        library_db.parent.mkdir(parents=True, exist_ok=True)
        index = FixtureIndex(library_db)
        index.mount(1, root)
        movie = index.item("Invented", tmdb="949")
        index.movie_file(movie, unicodedata.normalize("NFD", f"films/{title}"))
        index.conn.close()
        # On the disk, as the index names it: decomposed. The row holds the dispatch's composed spelling.
        folder = root / "films" / unicodedata.normalize("NFD", title)
        folder.mkdir(parents=True)
        (folder / "movie.mkv").write_bytes(b"x")
        economy = TrackerEconomyConfig(target_ratio=2.0, min_seed_time=86_400)
        monkeypatch.setitem(
            test_config.tracker.providers, "tracker-one", TrackerProviderConfig(enabled=True, economy=economy)
        )
        added_at = int(time.time())
        store = build_acquire_store(test_config.acquire)
        try:
            store.seed.add(
                SeedObligation(
                    info_hash="obligation-accented",
                    source_tracker="tracker-one",
                    min_seed_time_s=86_400,
                    min_ratio=1.0,
                    added_at=added_at,
                    dispatched_path=str(root / "films" / title),
                )
            )
        finally:
            store.close()

        response = _delete(v1_client(role="admin"), [{"provider": "tmdb", "providerId": "949"}])

        assert response.status_code == 200
        assert [(one["outcome"], one["reason"], one["owedUntil"]) for one in response.json()["media"]] == [
            ("kept", "seed_owed", added_at + 86_400)
        ]
        assert (folder / "movie.mkv").is_file()
        assert self._rows(test_config) == 1

    def test_a_medium_seeded_for_a_tracker_whose_rules_are_not_written_is_kept_naming_it(
        self, v1_client: Callable[..., TestClient], test_config: Config, folder: Path
    ) -> None:
        """Row 832: its tracker declares no economy, so the permit refuses; the answer names the tracker, undated.

        Its obligation (written before migration 041, already met) frees nothing: its rules are not
        written. The folder and the index row survive.
        """
        store = build_acquire_store(test_config.acquire)
        try:
            store.seed.add(
                SeedObligation(
                    info_hash="obligation-two",
                    source_tracker="tracker-bare",
                    min_seed_time_s=0,
                    min_ratio=0.0,
                    added_at=int(time.time()) - 3_600,
                    dispatched_path=str(folder / "movie.mkv"),
                    satisfied_at=int(time.time()) - 60,
                )
            )
        finally:
            store.close()

        response = _delete(v1_client(role="admin"), [{"provider": "tmdb", "providerId": "949"}])

        assert response.status_code == 200
        assert response.json()["media"] == [
            {
                "ref": {"provider": "tmdb", "providerId": "949"},
                "outcome": "kept",
                "reason": "seed_rules_unwritten",
                "owedUntil": None,
                "tracker": "tracker-bare",
                "foldersDeleted": 0,
                "foldersPartlyDeleted": 0,
                "foldersOfAnotherMedium": [],
                "plexFollows": False,
                "act": None,
            }
        ]
        assert (folder / "movie.mkv").is_file()
        assert self._rows(test_config) == 1

    @pytest.mark.parametrize("change", ["one more", "one less"])
    def test_a_folder_that_no_longer_holds_what_was_shown_is_not_deleted(
        self, v1_client: Callable[..., TestClient], test_config: Config, folder: Path, change: str
    ) -> None:
        """The deletion hands back what the preview read: one file more, or one less, and nothing goes."""
        self._store_without_obligation(test_config)
        (folder / "extra.mkv").write_bytes(b"x")
        client = v1_client(role="admin")
        [shown] = client.get("/library/deletion-preview", params={"media": ["tmdb:949"]}).json()["media"]
        assert shown["verdict"] == "deletes"
        asked = [{"provider": "tmdb", "providerId": "949", "state": shown["state"]}]
        if change == "one more":
            (folder / "late.mkv").write_bytes(b"x")
        else:
            (folder / "extra.mkv").unlink()

        refused = _delete(client, asked)

        assert (refused.status_code, refused.json()["code"]) == (409, "library.folders_changed")
        assert (folder / "movie.mkv").is_file()
        assert self._rows(test_config) == 1

    def test_a_medium_whose_filed_torrent_has_no_recorded_seeding_state_is_kept(
        self, v1_client: Callable[..., TestClient], test_config: Config, folder: Path
    ) -> None:
        """Row 873: a torrent filed into the folder, no obligation row: kept, ``seed_state_unrecorded``, undated.

        Before the fix the permit found nothing under the folder and the medium was deleted.
        """
        store = build_acquire_store(test_config.acquire)
        try:
            store.provenance.upsert_grab(
                "unrecorded-one", followed_id=None, media_ref=MediaRef(tmdb_id=949), kind="movie", grabbed_at=1
            )
            file_journey(store, "unrecorded-one", dispatch_path=str(folder), dispatched_at=2)
        finally:
            store.close()

        response = _delete(v1_client(role="admin"), [{"provider": "tmdb", "providerId": "949"}])

        assert response.status_code == 200
        assert response.json()["media"] == [
            {
                "ref": {"provider": "tmdb", "providerId": "949"},
                "outcome": "kept",
                "reason": "seed_state_unrecorded",
                "owedUntil": None,
                "tracker": None,
                "foldersDeleted": 0,
                "foldersPartlyDeleted": 0,
                "foldersOfAnotherMedium": [],
                "plexFollows": False,
                "act": None,
            }
        ]
        assert (folder / "movie.mkv").is_file()
        assert self._rows(test_config) == 1


class TestLibraryUnavailable:
    """Every library operation over a ``library.db`` that cannot be opened: 503 ``library.unavailable``.

    The composed service reads the configured index; absent or corrupt, each operation
    answers the typed refusal the interface words, never an unhandled 500 ``internal``.
    """

    @pytest.fixture(params=["absent", "corrupt", "empty"])
    def unreadable_index(self, request: pytest.FixtureRequest, test_config: Config) -> Path:
        """The configured ``library.db``: absent, a file of corrupt bytes, or a 0-byte file.

        Args:
            request: Pytest's request, naming the case.
            test_config: The synthetic config.

        Returns:
            The index's path.
        """
        library_db = Path(test_config.indexer.db_path)
        if request.param == "corrupt":
            library_db.parent.mkdir(parents=True, exist_ok=True)
            library_db.write_bytes(b"not a database, corrupt bytes" * 64)
        elif request.param == "empty":
            library_db.parent.mkdir(parents=True, exist_ok=True)
            library_db.write_bytes(b"")
        else:
            assert not library_db.exists()
        return library_db

    @pytest.mark.parametrize(
        ("method", "path", "role", "rights", "body"),
        [
            ("GET", "/library/items", "household", _READ, None),
            ("GET", "/library/categories", "household", _READ, None),
            ("GET", "/library/recent", "household", _READ, None),
            ("GET", "/library/incomplete", "household", _READ, None),
            ("GET", "/library/membership?provider=tvdb&providerId=403245", "household", _READ, None),
            ("DELETE", "/library/items", "admin", None, {"media": [{"provider": "tvdb", "providerId": "403245"}]}),
        ],
    )
    def test_the_operation_is_refused_unavailable(
        self,
        v1_client: Callable[..., TestClient],
        unreadable_index: Path,
        method: str,
        path: str,
        role: str,
        rights: frozenset[Right] | None,
        body: dict[str, Any] | None,
    ) -> None:
        """503 ``library.unavailable``, its title the code's, no word of the failure on the wire."""
        response = v1_client(role=role, rights=rights).request(method, path, json=body)

        assert response.status_code == 503
        assert response.json()["code"] == "library.unavailable"
        assert response.json()["status"] == 503
        assert "sqlite" not in response.text.lower()
        assert str(unreadable_index) not in response.text
