"""The media routes: a medium's sheet, its seasons and its rescrape, by provider identity.

Each route parses the identity and makes ONE library service call; these tests hold
the wire: the bodies' shapes (the film sheet without its show-only block), the statuses
and ``Problem`` codes the contract declares, the rights each operation asks, and the
read-only clone refusing the rescrape. The facts themselves are proved in
``tests/unit/app/library``; here the service answers fixed facts, save one poster read
served end to end by the real service over a fixture index.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from datetime import date
from email.utils import formatdate
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from personalscraper.api.metadata._base import ArtworkItem, MediaDetails
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.rights import WRITE_RIGHTS, Right
from personalscraper.app.errors import AppForbidden, AppNotFound, AppUnavailable, RefusalCode
from personalscraper.app.library.catalogue import Completeness
from personalscraper.app.library.copies import AudioTrack, SubtitleTrack, VideoTracks
from personalscraper.app.library.facts import (
    CastFact,
    EpisodeFact,
    GenreId,
    MediaSheetFacts,
    MediaStatus,
    ProviderSheet,
    SeasonSummaryFact,
    refuse_not_found,
)
from personalscraper.app.library.files import MediumFiles, VideoFile
from personalscraper.app.library.identity import Provider
from personalscraper.app.library.reads import LibraryReads, SeasonFacts, SeasonsFacts
from personalscraper.app.library.rescrape import LibraryRescrape, RescrapeAccepted
from personalscraper.app.library.sheets import LocalPoster, MediaSheets
from personalscraper.app.owed.model import Cause
from personalscraper.app.owed.reads import OwedThing
from personalscraper.conf.models.config import Config
from personalscraper.core.identity import MediaRef
from personalscraper.owed import OwedKindId
from tests.unit.app.library.world import FixtureIndex

_FILM = MediaSheetFacts(
    title="Heat",
    kind="movie",
    year=1995,
    rating=7.9,
    genres=(GenreId.CRIME, GenreId.THRILLER),
    runtime=170,
    overview="A thief and a detective.",
    directors=("Michael Mann",),
    creators=(),
    cast=(CastFact(name="Al Pacino", role="Vincent Hanna"),),
    cast_portraits={"Al Pacino": "https://image.tmdb.org/t/p/w185/pacino.jpg"},
    trailer_key="abc123XYZ",
    trailer_name="Heat — bande-annonce",  # french-ok: a trailer title, provider data
    trailer_language="fr",
    ids={"tmdb": 949, "imdb": "tt0113277"},
    status=MediaStatus.RELEASED,
    owned=True,
    episodes=None,
    seasons=None,
    tmdb_television_id=None,
    poster_url="https://image.tmdb.org/t/p/w342/heat.jpg",
    local_poster=False,
    poster_high_definition_url="https://image.tmdb.org/t/p/original/heat.jpg",
    hero_url="https://image.tmdb.org/t/p/original/heat-wide.jpg",
    metadata_refreshed_at=date(2026, 10, 1),
)

_SHOW = MediaSheetFacts(
    title="Friends",
    kind="show",
    year=1994,
    rating=None,
    genres=(),
    runtime=None,
    overview=None,
    directors=(),
    creators=("David Crane", "Marta Kauffman"),
    cast=(),
    cast_portraits={},
    trailer_key=None,
    trailer_name=None,
    trailer_language=None,
    ids={"tvdb": 79168, "tmdb": 1668},
    status=MediaStatus.ENDED,
    owned=False,
    episodes={1: (EpisodeFact(1, "The Pilot", date(1994, 9, 22)), EpisodeFact(2, None, None))},
    seasons=(SeasonSummaryFact(number=1, episodes=24, air_date=date(1994, 9, 22)),),
    tmdb_television_id="1668",
    poster_url=None,
    local_poster=False,
    poster_high_definition_url=None,
    hero_url=None,
    metadata_refreshed_at=None,
)

_SEASONS = SeasonsFacts(
    seasons=(
        SeasonFacts(number=1, episodes=24, air_date=date(1994, 9, 22), off_catalogue=()),
        SeasonFacts(number=2, episodes=None, air_date=None, off_catalogue=(25,)),
    ),
    owned={1: (1, 2), 2: (25,)},
    aired={1: 24, 2: None},
    tally=Completeness(aired=24, owned=2),
    held_aired={1: 2, 2: None},
    missing={1: tuple(range(3, 25)), 2: ()},
)

_FILES = MediumFiles(
    unplaced_videos=("Vampyr.mkv",),
    videos=(
        VideoFile(
            name="Nosferatu.mkv",
            size_bytes=9_523_537_062,
            tracks=VideoTracks(
                resolution="1080p",
                codec="HEVC",
                audio=(AudioTrack(language="fr", codec="EAC3", channels=6, atmos=False),),
                subtitles=(SubtitleTrack(language="fr", forced=True, external=True),),
            ),
        ),
        VideoFile(name="Vampyr.mkv", size_bytes=1),
    ),
    trailer_files=1,
    trailer_bytes=165_000_000,
    side_files=4,
    side_bytes=1_024,
    unread=0,
    unplaced_subtitles=(SubtitleTrack(language=None, forced=False, external=True),),
)

_READ = frozenset({Right.LIBRARY_READ})
_RESCRAPE = frozenset({Right.LIBRARY_RESCRAPE})


@pytest.fixture(autouse=True)
def _production(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test starts on a production instance: no ceiling from the environment.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.
    """
    monkeypatch.delenv("PERSONALSCRAPER_WEB_ROLE", raising=False)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, MediaRef]]:
    """Answer the service's three calls with fixed facts, recording each call.

    ``tmdb/404`` is an id no provider knows, ``tmdb/503`` one whose provider does not answer.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.

    Returns:
        The ``(method, ref)`` of every call, in order.
    """
    calls: list[tuple[str, MediaRef]] = []

    def refuse(ref: MediaRef) -> None:
        """Raise the refusal the id stands for."""
        if ref.tmdb_id == 404:
            raise refuse_not_found("tmdb")
        if ref.tmdb_id == 451:
            raise AppForbidden(
                "The medium's folders lie outside this sandbox's roots.", code=RefusalCode.MEDIA_OUTSIDE_SANDBOX
            )
        if ref.tmdb_id == 503:
            raise AppUnavailable(
                "A metadata provider did not answer.",
                code=RefusalCode.PROVIDER_UNAVAILABLE,
                params={"provider": "tmdb"},
            )

    def read_sheet(
        self: MediaSheets, actor: object, ref: MediaRef, kind: str | None = None, *, ahead: bool = False
    ) -> MediaSheetFacts:
        """The film for a TMDB id, the show for a TVDB id."""
        calls.append(("read_sheet", ref))
        refuse(ref)
        return _SHOW if ref.tvdb_id is not None else _FILM

    def read_seasons(self: LibraryReads, actor: object, ref: MediaRef, kind: str | None = None) -> SeasonsFacts:
        """The show's seasons."""
        calls.append(("read_seasons", ref))
        refuse(ref)
        return _SEASONS

    def read_files(self: LibraryReads, actor: object, ref: MediaRef) -> MediumFiles:
        """The film's files."""
        calls.append(("read_files", ref))
        if ref.tmdb_id == 404:
            raise AppNotFound("No library row holds this id.", code=RefusalCode.MEDIA_NOT_FOUND)
        return _FILES

    def request_rescrape(
        self: LibraryRescrape, actor: object, ref: MediaRef, kind: str | None = None
    ) -> RescrapeAccepted:
        """An accepted rescrape, queued."""
        calls.append(("request_rescrape", ref))
        refuse(ref)
        return RescrapeAccepted(provider=Provider.TMDB, provider_id="949", queued=True, run_uid="run-1")

    monkeypatch.setattr(MediaSheets, "read_sheet", read_sheet)
    monkeypatch.setattr(LibraryReads, "read_seasons", read_seasons)
    monkeypatch.setattr(LibraryReads, "read_files", read_files)
    monkeypatch.setattr(LibraryRescrape, "request_rescrape", request_rescrape)
    return calls


class TestReadMediaSheet:
    """``GET /media/{provider}/{providerId}``."""

    def test_a_film_sheet_carries_no_show_block(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, MediaRef]]
    ) -> None:
        """A film's sheet: every required property, no episodes, seasons or TMDB television id."""
        response = v1_client(rights=_READ).get("/media/tmdb/949")

        assert response.status_code == 200
        assert response.json() == {
            "title": "Heat",
            "kind": "movie",
            "year": 1995,
            "rating": 7.9,
            "genres": ["crime", "thriller"],
            "runtime": 170,
            "overview": "A thief and a detective.",
            "directors": ["Michael Mann"],
            "creators": [],
            "cast": [{"name": "Al Pacino", "role": "Vincent Hanna"}],
            "castPortraits": {"Al Pacino": "https://image.tmdb.org/t/p/w185/pacino.jpg"},
            "trailer": "Heat — bande-annonce",  # french-ok: a trailer title, provider data
            "trailerVideo": {
                "key": "abc123XYZ",
                "name": "Heat — bande-annonce",  # french-ok: a trailer title, provider data
                "language": "fr",
            },
            "ids": {"tmdb": 949, "imdb": "tt0113277"},
            "status": "released",
            "owned": True,
            "poster": "https://image.tmdb.org/t/p/w342/heat.jpg",
            "posterHighDefinition": "https://image.tmdb.org/t/p/original/heat.jpg",
            "hero": "https://image.tmdb.org/t/p/original/heat-wide.jpg",
            "metadataRefreshedAt": "2026-10-01",
        }
        assert asked == [("read_sheet", MediaRef(tmdb_id=949))]

    def test_a_sheet_says_what_the_filed_medium_still_misses(
        self, v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Said only when something is missing: a complete film's sheet carries no such property."""
        missing = dataclasses.replace(_FILM, owed=(OwedThing(OwedKindId.TRAILER, Cause.FAILED, 1_798_974_000.0),))
        monkeypatch.setattr(MediaSheets, "read_sheet", lambda *_args, **_kwargs: missing)

        body = v1_client(rights=_READ).get("/media/tmdb/949").json()

        assert body["owed"] == [{"kind": "trailer", "cause": "failed", "nextTryAt": 1_798_974_000.0}]

    def test_a_sheet_says_its_folder_is_still_being_read(
        self, v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Said while it is, by the name the page asks again on; once read, the sheet carries no such property."""
        sheets = iter(dataclasses.replace(_FILM, folder_being_read=one) for one in (True, False))
        monkeypatch.setattr(MediaSheets, "read_sheet", lambda *_args, **_kwargs: next(sheets))
        client = v1_client(rights=_READ)

        first, then = (client.get("/media/tmdb/949").json() for _ in range(2))

        assert first["folderBeingRead"] is True
        assert "folderBeingRead" not in then

    def test_a_show_sheet_carries_its_episodes_and_seasons(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, MediaRef]]
    ) -> None:
        """A show's sheet: episodes keyed by season, the provider's seasons, its TMDB television id."""
        response = v1_client(rights=_READ).get("/media/tvdb/79168")

        assert response.status_code == 200
        body = response.json()
        assert body["episodes"] == {
            "1": [
                {"number": 1, "title": "The Pilot", "airDate": "1994-09-22"},
                {"number": 2, "title": None, "airDate": None},
            ]
        }
        assert body["seasons"] == [{"number": 1, "episodes": 24, "airDate": "1994-09-22"}]
        assert body["tmdbTelevisionId"] == "1668"
        assert body["creators"] == ["David Crane", "Marta Kauffman"]
        assert body["trailer"] is None
        assert body["trailerVideo"] is None
        assert body["castPortraits"] == {}
        assert body["metadataRefreshedAt"] is None
        assert asked == [("read_sheet", MediaRef(tvdb_id=79168))]

    def test_a_trailer_without_its_language_is_no_trailer_object(
        self, v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A key and a name without a language cannot fill the contract's ``Trailer``: null, the title stays."""
        unlanguaged = dataclasses.replace(_FILM, trailer_language=None)
        monkeypatch.setattr(MediaSheets, "read_sheet", lambda self, actor, ref, kind=None, *, ahead=False: unlanguaged)

        body = v1_client(rights=_READ).get("/media/tmdb/949").json()

        assert body["trailerVideo"] is None
        assert body["trailer"] == "Heat — bande-annonce"  # french-ok: a trailer title, provider data

    def test_an_unknown_id_is_not_found(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, MediaRef]]
    ) -> None:
        """The provider does not know the id: 404 ``media.not_found``."""
        response = v1_client(rights=_READ).get("/media/tmdb/404")

        assert response.status_code == 404
        assert response.json()["code"] == "media.not_found"

    def test_a_silent_provider_is_unavailable(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, MediaRef]]
    ) -> None:
        """The provider does not answer: 503 ``provider.unavailable``."""
        response = v1_client(rights=_READ).get("/media/tmdb/503")

        assert response.status_code == 503
        assert response.json()["code"] == "provider.unavailable"

    def test_a_malformed_id_is_a_bad_request(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, MediaRef]]
    ) -> None:
        """A TMDB id that is not a positive integer: 400 ``request.invalid``, the service never asked."""
        response = v1_client(rights=_READ).get("/media/tmdb/abc")

        assert response.status_code == 400
        assert response.json()["code"] == "request.invalid"
        assert asked == []

    def test_an_unknown_provider_is_a_bad_request(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, MediaRef]]
    ) -> None:
        """A provider outside the contract's enum: 400 ``request.invalid``, the service never asked."""
        response = v1_client(rights=_READ).get("/media/plex/949")

        assert response.status_code == 400
        assert response.json()["code"] == "request.invalid"
        assert asked == []

    def test_no_session_is_unauthenticated(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, MediaRef]]
    ) -> None:
        """No session: 401."""
        assert v1_client(role=None).get("/media/tmdb/949").status_code == 401
        assert asked == []

    def test_without_library_read_it_is_forbidden(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, MediaRef]]
    ) -> None:
        """A role without ``library.read``: 403 ``right.missing`` naming it, the service never asked."""
        response = v1_client(rights=_RESCRAPE).get("/media/tmdb/949")

        assert response.status_code == 403
        assert (response.json()["code"], response.json()["params"]) == ("right.missing", {"rights": ["library.read"]})
        assert asked == []

    def test_a_folder_poster_is_served_by_the_poster_route(
        self, v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No provider poster, one in the library folder: ``poster`` is the v1 poster route of that identity."""
        local = dataclasses.replace(_SHOW, owned=True, local_poster=True)
        monkeypatch.setattr(MediaSheets, "read_sheet", lambda self, actor, ref, kind=None, *, ahead=False: local)

        body = v1_client(rights=_READ).get("/media/tvdb/79168").json()

        assert body["poster"] == "/api/v1/media/tvdb/79168/poster?kind=show"
        assert body["posterHighDefinition"] is None

    def test_no_poster_anywhere_is_null(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, MediaRef]]
    ) -> None:
        """No provider poster and none in the folder: ``poster`` stays null."""
        assert v1_client(rights=_READ).get("/media/tvdb/79168").json()["poster"] is None


class TestOnePosterForOneMedium:
    """The library's tile and the media sheet of one held medium, read through their routes."""

    def test_the_sheet_and_the_tile_serve_one_source_for_one_medium(
        self, v1_client: Callable[..., TestClient], test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A show held with a poster file AND a provider poster: the tile and the sheet say the folder's address.

        The row holds a TMDB id only and the provider fills in a TVDB id, which sorts first for a show: the
        sheet asks the address at the row's id, as the tile does, never at the id the provider added.
        """
        provider_url = "https://www.thetvdb.com/banners/posters/79168-1.jpg"
        library_db = Path(test_config.indexer.db_path)
        library_db.parent.mkdir(parents=True, exist_ok=True)
        index = FixtureIndex(library_db)
        index.mount(1, tmp_path / "disk1")
        show = index.item("Outer Range", kind="show", tmdb="113985", poster_url=provider_url, poster_file=True)
        index.episodes(show, 1, [1], folder="series/Outer Range (2022)/Saison 01")
        index.conn.close()
        (tmp_path / "disk1" / "series" / "Outer Range (2022)" / "Saison 01").mkdir(parents=True)
        (tmp_path / "disk1" / "series" / "Outer Range (2022)" / "poster.jpg").write_bytes(b"\xff\xd8poster")
        details = MediaDetails(
            provider="tmdb",
            provider_id="113985",
            title="Outer Range",
            images=[ArtworkItem(type="poster", url="https://image.tmdb.org/poster.jpg")],
            external_ids={"tvdb": "79168"},
        )
        monkeypatch.setattr(
            MediaSheets,
            "provider_sheet",
            lambda self, provider, provider_id, kind: ProviderSheet(details, "show", ()),
        )
        client = v1_client(rights=_READ)

        (tile,) = client.get("/library/items").json()["items"]
        sheet = client.get("/media/tmdb/113985?kind=show").json()

        assert sheet["ids"]["tvdb"] == 79168
        assert tile["poster"] == "/api/v1/media/tmdb/113985/poster?kind=show"
        assert sheet["poster"] == tile["poster"]


class TestReadMediaPoster:
    """``GET /media/{provider}/{providerId}/poster``."""

    @pytest.fixture
    def posters(self, monkeypatch: pytest.MonkeyPatch) -> list[MediaRef]:
        """Answer the service's poster read: a PNG for ``tvdb/79168``, ``media.not_found`` otherwise.

        Args:
            monkeypatch: Pytest's monkeypatch fixture.

        Returns:
            The ref of every call, in order.
        """
        calls: list[MediaRef] = []

        def read_local_poster(self: MediaSheets, actor: object, ref: MediaRef, kind: str | None = None) -> LocalPoster:
            """The folder's PNG for the held show, a refusal for anything else."""
            calls.append(ref)
            if ref.tvdb_id != 79168:
                raise refuse_not_found("tvdb")
            return LocalPoster(content=b"\x89PNG\r\n\x1a\nposter", media_type="image/png")

        monkeypatch.setattr(MediaSheets, "read_local_poster", read_local_poster)
        return calls

    def test_the_folder_poster_is_answered_with_its_media_type(
        self, v1_client: Callable[..., TestClient], posters: list[MediaRef]
    ) -> None:
        """200: the file's bytes, under its media type."""
        response = v1_client(rights=_READ).get("/media/tvdb/79168/poster")

        assert response.status_code == 200
        assert response.headers["content-type"] == "image/png"
        assert response.content == b"\x89PNG\r\n\x1a\nposter"
        assert posters == [MediaRef(tvdb_id=79168)]

    def test_the_library_folder_poster_is_served_end_to_end(
        self, v1_client: Callable[..., TestClient], test_config: Config, tmp_path: Path
    ) -> None:
        """The real service over a fixture index: the folder's ``poster.png``, its bytes under ``image/png``."""
        library_db = Path(test_config.indexer.db_path)
        library_db.parent.mkdir(parents=True, exist_ok=True)
        index = FixtureIndex(library_db)
        index.mount(1, tmp_path / "disk1")
        movie = index.item("Heat", tmdb="949", poster_url=None, poster_file=True)
        index.movie_file(movie, "films/Heat (1995)")
        folder = tmp_path / "disk1" / "films" / "Heat (1995)"
        folder.mkdir(parents=True)
        (folder / "poster.png").write_bytes(b"\x89PNG\r\n\x1a\nposter")
        index.conn.close()

        response = v1_client(rights=_READ).get("/media/tmdb/949/poster")

        assert response.status_code == 200
        assert response.headers["content-type"] == "image/png"
        assert response.content == b"\x89PNG\r\n\x1a\nposter"

    @pytest.fixture
    def held_heat(self, test_config: Config, tmp_path: Path) -> Path:
        """« Heat », held on a mounted disk with its ``poster.png`` and an NFO poster URL; return the file.

        Args:
            test_config: The synthetic config; its ``library.db`` is the fixture index.
            tmp_path: Pytest's temporary directory.

        Returns:
            The poster file.
        """
        library_db = Path(test_config.indexer.db_path)
        library_db.parent.mkdir(parents=True, exist_ok=True)
        index = FixtureIndex(library_db)
        index.mount(1, tmp_path / "disk1")
        movie = index.item("Heat", tmdb="949", poster_url="https://image.tmdb.org/heat.jpg", poster_file=True)
        index.movie_file(movie, "films/Heat (1995)")
        folder = tmp_path / "disk1" / "films" / "Heat (1995)"
        folder.mkdir(parents=True)
        poster = folder / "poster.png"
        poster.write_bytes(b"\x89PNG\r\n\x1a\nposter")
        index.conn.close()
        return poster

    def test_the_poster_answers_with_its_validators_and_a_short_private_max_age(
        self, v1_client: Callable[..., TestClient], held_heat: Path
    ) -> None:
        """200 carries an ETag and a Last-Modified drawn from the file's stat, privately cached for minutes."""
        stat = held_heat.stat()

        response = v1_client(rights=_READ).get("/media/tmdb/949/poster")

        assert response.status_code == 200
        assert response.headers["etag"] == f'W/"{stat.st_mtime_ns:x}-{stat.st_size:x}"'
        assert response.headers["last-modified"] == formatdate(stat.st_mtime_ns / 1e9, usegmt=True)
        assert response.headers["cache-control"] == "private, max-age=300"

    def test_a_matching_etag_is_answered_304_and_the_file_is_not_read(
        self, v1_client: Callable[..., TestClient], held_heat: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A revalidation that still holds costs no body and no disk read."""
        client = v1_client(rights=_READ)
        etag = client.get("/media/tmdb/949/poster").headers["etag"]
        reads: list[Path] = []
        real_read_bytes = Path.read_bytes
        monkeypatch.setattr(Path, "read_bytes", lambda self: reads.append(self) or real_read_bytes(self))

        response = client.get("/media/tmdb/949/poster", headers={"If-None-Match": etag})

        assert response.status_code == 304
        assert response.content == b""
        assert response.headers["etag"] == etag
        assert response.headers["cache-control"] == "private, max-age=300"
        assert reads == []

    def test_an_unmodified_since_date_is_answered_304(
        self, v1_client: Callable[..., TestClient], held_heat: Path
    ) -> None:
        """Without an ETag, ``If-Modified-Since`` at the file's date: 304."""
        client = v1_client(rights=_READ)
        modified = client.get("/media/tmdb/949/poster").headers["last-modified"]

        response = client.get("/media/tmdb/949/poster", headers={"If-Modified-Since": modified})

        assert response.status_code == 304

    @pytest.mark.parametrize(
        "sent",
        [
            pytest.param("{etag}", id="the-tag-as-given"),
            pytest.param("{strong}", id="the-strong-form-of-a-weak-tag"),
            pytest.param("W/{strong}", id="the-weak-form-of-the-tag"),
            pytest.param("*", id="any-tag"),
            pytest.param('"other", W/"another", {strong}', id="a-list-holding-the-tag"),
        ],
    )
    def test_if_none_match_matches_by_weak_comparison_star_and_lists(
        self, v1_client: Callable[..., TestClient], held_heat: Path, sent: str
    ) -> None:
        """RFC 9110 § 13.1.2: ``W/`` is ignored when comparing, ``*`` matches any current file, a list is searched."""
        client = v1_client(rights=_READ)
        etag = client.get("/media/tmdb/949/poster").headers["etag"]

        response = client.get(
            "/media/tmdb/949/poster", headers={"If-None-Match": sent.format(etag=etag, strong=etag.removeprefix("W/"))}
        )

        assert response.status_code == 304

    def test_a_mismatching_etag_is_not_overruled_by_a_fresh_date(
        self, v1_client: Callable[..., TestClient], held_heat: Path
    ) -> None:
        """RFC 9110 § 13.1.3: ``If-Modified-Since`` is ignored when ``If-None-Match`` is sent: a stale tag is a 200."""
        client = v1_client(rights=_READ)
        modified = client.get("/media/tmdb/949/poster").headers["last-modified"]

        response = client.get(
            "/media/tmdb/949/poster", headers={"If-None-Match": 'W/"0-0"', "If-Modified-Since": modified}
        )

        assert response.status_code == 200
        assert response.content == b"\x89PNG\r\n\x1a\nposter"

    def test_an_unreadable_modified_since_date_is_answered_whole(
        self, v1_client: Callable[..., TestClient], held_heat: Path
    ) -> None:
        """A date that is no date is no validator: 200."""
        response = v1_client(rights=_READ).get("/media/tmdb/949/poster", headers={"If-Modified-Since": "yesterday"})

        assert response.status_code == 200

    def test_a_changed_file_is_answered_whole_again(
        self, v1_client: Callable[..., TestClient], held_heat: Path
    ) -> None:
        """The poster was replaced since the validator was given: 200, the new bytes, a new ETag."""
        client = v1_client(rights=_READ)
        etag = client.get("/media/tmdb/949/poster").headers["etag"]
        held_heat.write_bytes(b"\x89PNG\r\n\x1a\na longer, replaced poster")

        response = client.get("/media/tmdb/949/poster", headers={"If-None-Match": etag})

        assert response.status_code == 200
        assert response.content == b"\x89PNG\r\n\x1a\na longer, replaced poster"
        assert response.headers["etag"] != etag

    def test_a_file_that_cannot_be_read_redirects_to_the_providers_url(
        self, v1_client: Callable[..., TestClient], held_heat: Path
    ) -> None:
        """The disk answers no file (unmounted, vanished): the NFO's provider URL, which the browser follows."""
        held_heat.unlink()

        response = v1_client(rights=_READ).get("/media/tmdb/949/poster", follow_redirects=False)

        assert response.status_code == 302
        assert response.headers["location"] == "https://image.tmdb.org/heat.jpg"
        assert response.headers["cache-control"] == "no-store"

    def test_no_poster_is_not_found(self, v1_client: Callable[..., TestClient], posters: list[MediaRef]) -> None:
        """No medium, no mounted folder or no poster in it: 404 ``media.not_found``."""
        response = v1_client(rights=_READ).get("/media/tvdb/1/poster")

        assert response.status_code == 404
        assert response.json()["code"] == "media.not_found"

    def test_a_malformed_id_is_a_bad_request(
        self, v1_client: Callable[..., TestClient], posters: list[MediaRef]
    ) -> None:
        """A TVDB id that is not a positive integer: 400 ``request.invalid``, no disk read."""
        response = v1_client(rights=_READ).get("/media/tvdb/abc/poster")

        assert response.status_code == 400
        assert response.json()["code"] == "request.invalid"
        assert posters == []

    def test_no_session_is_unauthenticated(self, v1_client: Callable[..., TestClient], posters: list[MediaRef]) -> None:
        """No session: the perimeter's 401, no disk read."""
        response = v1_client(role=None).get("/media/tvdb/79168/poster")

        assert response.status_code == 401
        assert response.json()["code"] == "auth.required"
        assert posters == []

    def test_without_library_read_it_is_forbidden(
        self, v1_client: Callable[..., TestClient], posters: list[MediaRef]
    ) -> None:
        """A role without ``library.read``: 403 ``right.missing`` naming it, no disk read."""
        response = v1_client(rights=_RESCRAPE).get("/media/tvdb/79168/poster")

        assert response.status_code == 403
        assert (response.json()["code"], response.json()["params"]) == ("right.missing", {"rights": ["library.read"]})
        assert posters == []


class TestReadMediaSeasons:
    """``GET /media/{provider}/{providerId}/seasons``."""

    def test_the_seasons_and_the_holdings(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, MediaRef]]
    ) -> None:
        """Each season with its count, first air date and off-catalogue episodes; owned and aired by season."""
        response = v1_client(rights=_READ).get("/media/tvdb/79168/seasons")

        assert response.status_code == 200
        assert response.json() == {
            "seasons": [
                {"number": 1, "episodes": 24, "airDate": "1994-09-22", "offCatalogue": []},
                {"number": 2, "episodes": None, "airDate": None, "offCatalogue": [25]},
            ],
            "owned": {"1": [1, 2], "2": [25]},
            "aired": {"1": 24, "2": None},
            "tally": {"aired": 24, "owned": 2},
            "heldAired": {"1": 2, "2": None},
            "missing": {"1": list(range(3, 25)), "2": []},
            "onItsWay": {},
            "onlyAsked": {},
            "asked": [],
            "searching": [],
        }
        assert asked == [("read_seasons", MediaRef(tvdb_id=79168))]

    def test_an_unknown_id_is_not_found(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, MediaRef]]
    ) -> None:
        """The provider does not know the id: 404 ``media.not_found``."""
        response = v1_client(rights=_READ).get("/media/tmdb/404/seasons")

        assert response.status_code == 404
        assert response.json()["code"] == "media.not_found"

    def test_a_silent_provider_is_unavailable(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, MediaRef]]
    ) -> None:
        """The provider does not answer: 503 ``provider.unavailable``."""
        response = v1_client(rights=_READ).get("/media/tmdb/503/seasons")

        assert response.status_code == 503
        assert response.json()["code"] == "provider.unavailable"

    def test_no_session_is_unauthenticated(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, MediaRef]]
    ) -> None:
        """No session: 401."""
        assert v1_client(role=None).get("/media/tvdb/79168/seasons").status_code == 401

    def test_without_library_read_it_is_forbidden(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, MediaRef]]
    ) -> None:
        """A role without ``library.read``: 403 ``right.missing`` naming it, the service never asked."""
        response = v1_client(rights=_RESCRAPE).get("/media/tvdb/79168/seasons")

        assert response.status_code == 403
        assert (response.json()["code"], response.json()["params"]) == ("right.missing", {"rights": ["library.read"]})
        assert asked == []


class TestReadMediaFiles:
    """``GET /media/{provider}/{providerId}/files``."""

    def test_the_videos_and_the_files_beside_them(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, MediaRef]]
    ) -> None:
        """Each video by name and size, the other files counted and summed, the folders left unread counted."""
        response = v1_client(rights=_READ).get("/media/tmdb/653/files")

        assert response.status_code == 200
        assert response.json() == {
            "videos": [
                {
                    "name": "Nosferatu.mkv",
                    "sizeBytes": 9_523_537_062,
                    "tracks": {
                        "resolution": "1080p",
                        "codec": "HEVC",
                        "audio": [
                            {"language": "fr", "codec": "EAC3", "channels": 6, "atmos": False, "original": False}
                        ],
                        "subtitles": [{"language": "fr", "forced": True, "external": True, "original": False}],
                    },
                },
                {"name": "Vampyr.mkv", "sizeBytes": 1, "tracks": None},
            ],
            "trailerFiles": 1,
            "trailerBytes": 165_000_000,
            "sideFiles": 4,
            "sideBytes": 1_024,
            "unread": 0,
            "unplacedSubtitles": [{"language": None, "forced": False, "external": True, "original": False}],
            "unplacedVideos": ["Vampyr.mkv"],
        }
        assert asked == [("read_files", MediaRef(tmdb_id=653))]

    def test_a_medium_the_library_does_not_hold_is_not_found(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, MediaRef]]
    ) -> None:
        """No row holds the id: 404 ``media.not_found``."""
        response = v1_client(rights=_READ).get("/media/tmdb/404/files")

        assert response.status_code == 404
        assert response.json()["code"] == "media.not_found"

    def test_a_bad_identity_is_a_bad_request(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, MediaRef]]
    ) -> None:
        """An id its provider cannot hold: 400 ``request.invalid``, no disk read."""
        response = v1_client(rights=_READ).get("/media/tmdb/abc/files")

        assert response.status_code == 400
        assert response.json()["code"] == "request.invalid"
        assert asked == []

    def test_no_session_is_unauthenticated(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, MediaRef]]
    ) -> None:
        """No session: 401."""
        assert v1_client(role=None).get("/media/tmdb/653/files").status_code == 401

    def test_without_library_read_it_is_forbidden(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, MediaRef]]
    ) -> None:
        """A role without ``library.read``: 403 ``right.missing`` naming it, the service never asked."""
        response = v1_client(rights=_RESCRAPE).get("/media/tmdb/653/files")

        assert response.status_code == 403
        assert (response.json()["code"], response.json()["params"]) == ("right.missing", {"rights": ["library.read"]})
        assert asked == []


class TestRescrapeMedia:
    """``POST /media/{provider}/{providerId}/rescrape``."""

    def test_an_accepted_rescrape_is_202(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, MediaRef]]
    ) -> None:
        """The ask is accepted: 202 with the medium echoed, its queue state and its run."""
        response = v1_client(rights=_RESCRAPE).post("/media/tmdb/949/rescrape")

        assert response.status_code == 202
        assert response.json() == {"provider": "tmdb", "providerId": "949", "queued": True, "runUid": "run-1"}
        assert asked == [("request_rescrape", MediaRef(tmdb_id=949))]

    def test_an_id_no_row_holds_is_not_found(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, MediaRef]]
    ) -> None:
        """No library row holds the id: 404 ``media.not_found``."""
        response = v1_client(rights=_RESCRAPE).post("/media/tmdb/404/rescrape")

        assert response.status_code == 404
        assert response.json()["code"] == "media.not_found"

    def test_a_medium_outside_the_sandbox_roots_is_refused_with_its_reason(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, MediaRef]]
    ) -> None:
        """The medium's folders lie outside the sandbox's roots: 403 ``media.outside_sandbox`` (row 718)."""
        response = v1_client(rights=_RESCRAPE).post("/media/tmdb/451/rescrape")

        assert response.status_code == 403
        assert response.json()["code"] == "media.outside_sandbox"

    def test_no_session_is_unauthenticated(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, MediaRef]]
    ) -> None:
        """No session: 401."""
        assert v1_client(role=None).post("/media/tmdb/949/rescrape").status_code == 401
        assert asked == []

    def test_without_library_rescrape_it_is_forbidden(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, MediaRef]]
    ) -> None:
        """A role with ``library.read`` alone: 403 ``right.missing`` naming ``library.rescrape``, nothing launched."""
        response = v1_client(rights=_READ).post("/media/tmdb/949/rescrape")

        assert response.status_code == 403
        assert (response.json()["code"], response.json()["params"]) == (
            "right.missing",
            {"rights": ["library.rescrape"]},
        )
        assert asked == []

    def test_the_read_only_clone_refuses_it_even_to_an_admin(
        self, v1_client: Callable[..., TestClient], asked: list[tuple[str, MediaRef]]
    ) -> None:
        """Under the read-only ceiling every write is refused, the Admin's too: 403 ``instance.forbidden_write``."""
        ceiling = InstanceCeiling(forbidden=WRITE_RIGHTS, read_only=True)

        response = v1_client(role="admin", ceiling=ceiling).post("/media/tmdb/949/rescrape")

        assert response.status_code == 403
        assert response.json()["code"] == "instance.forbidden_write"
        assert response.json()["params"]["right"] == "library.rescrape"
        assert asked == []


class TestLibraryUnavailable:
    """Every media operation over a ``library.db`` that cannot be opened: 503 ``library.unavailable``.

    Operator bugs B-697, B-698, B-699 (the Kyma and Silo sheets): the dev server's index was absent and each
    read crashed into a 500 the sheet printed in English. The composed service reads the
    configured index; absent or corrupt, each operation answers the typed refusal the
    interface words.
    """

    @pytest.fixture(params=["absent", "corrupt"])
    def unreadable_index(self, request: pytest.FixtureRequest, test_config: Config) -> Path:
        """The configured ``library.db``: absent, or a file of corrupt bytes.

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
        else:
            assert not library_db.exists()
        return library_db

    @pytest.mark.parametrize(
        ("method", "path", "rights"),
        [
            ("GET", "/media/tvdb/403245", _READ),
            ("GET", "/media/tmdb/1365362", _READ),
            ("GET", "/media/tvdb/403245/seasons", _READ),
            ("GET", "/media/tvdb/403245/poster", _READ),
            ("GET", "/media/tmdb/653/files", _READ),
            ("POST", "/media/tvdb/403245/rescrape", _RESCRAPE),
        ],
    )
    def test_the_operation_is_refused_unavailable(
        self,
        v1_client: Callable[..., TestClient],
        unreadable_index: Path,
        method: str,
        path: str,
        rights: frozenset[Right],
    ) -> None:
        """503 ``library.unavailable``, never the 500 ``internal``, no word of the failure on the wire."""
        response = v1_client(rights=rights).request(method, path)

        assert response.status_code == 503
        assert response.json()["code"] == "library.unavailable"
        assert response.json()["status"] == 503
        assert "sqlite" not in response.text.lower()
        assert str(unreadable_index) not in response.text
