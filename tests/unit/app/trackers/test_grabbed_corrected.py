"""A torrent TorrentMate grabbed, its filed folder corrected since: every read names the medium the library holds."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import personalscraper.app.store as app_store_package
from personalscraper.acquire.lost_files import Loss, LossMarks
from personalscraper.app.composition import _build_tracker_services, _build_tunnel_services
from personalscraper.app.library.one_title import OneTitle
from personalscraper.app.notifications.wiring import build_push_relay
from personalscraper.app.trackers.corrected import CorrectedMediaRead
from personalscraper.app.trackers.downloads import Download, DownloadsRead
from personalscraper.app.trackers.lost_seeds import AcquireLostSeeds
from personalscraper.app.trackers.media import say_library_titles
from personalscraper.app.trackers.media_cross_seed import MediaCrossSeedRead
from personalscraper.app.trackers.obligations import ObligationsRead
from personalscraper.app.trackers.pairs import PairsRead
from personalscraper.app.trackers.roster import TrackerRoster
from personalscraper.app.tunnels.model import Rung, Tunnel, TunnelId, TunnelKind
from personalscraper.app.tunnels.repository import TunnelRepository
from personalscraper.conf.models.config import Config
from personalscraper.core.identity import MediaRef
from personalscraper.core.sqlite import apply_migrations, open_db
from tests.unit.app.trackers.read_fixtures import HASH_A, HASH_B, NOW, FakeClient, Session, Stores, config_with, entry

_MIGRATIONS = Path(app_store_package.__file__).parent / "migrations"
_RELEASE = "Working.Title.1080p.WEB-GRP"
_ASKED = MediaRef(tmdb_id=603, imdb_id="tt603")
_HELD = MediaRef(tmdb_id=949)


class _Index:
    """The library's titles: the medium held since."""

    def __init__(self, tmdb: int = 949, poster: bool = False) -> None:
        """Say which medium it holds.

        Args:
            tmdb: Its number.
            poster: Whether its folder holds a poster file.
        """
        self.ids = {"tmdb": tmdb}
        self.poster = poster

    def reader(self) -> AbstractContextManager[_Index]:
        """Open a reader."""
        return nullcontext(self)

    def live_items(self) -> list[SimpleNamespace]:
        """Return its rows."""
        return [
            SimpleNamespace(
                kind="movie", title="Winter Harbour", ids=self.ids, has_local_poster=self.poster, year=None
            ),
            SimpleNamespace(kind="show", title="Harbour Lights", ids=self.ids, has_local_poster=self.poster, year=None),
        ]


class _World:
    """The stores of a film grabbed as « Autumn Quarry » and filed, and what the screens read of them."""

    def __init__(self, tmp_path: Path, config: Config, conn: sqlite3.Connection) -> None:
        """Open the stores.

        Args:
            tmp_path: The test's directory.
            config: The configuration.
            conn: ``app.db``.
        """
        self.stores, self.tunnels, self.config = Stores(tmp_path), TunnelRepository(conn), config
        self.corrected = CorrectedMediaRead(self.tunnels, lambda _folder, key: key)
        self.session = Session(FakeClient([entry(HASH_A, name=_RELEASE, tags=["c411"])]))
        self.pairs = PairsRead(self.tunnels, lambda: (), corrected=self.corrected)
        self.obligation = 0

    def grab(
        self, *, kind: str = "movie", filed_as: str = "tmdb:603", journey: bool = True, title: str = "Autumn Quarry"
    ) -> None:
        """Grab the torrent for a follow with a poster, and file it.

        Args:
            kind: ``"movie"``, or a show's ``"season"``.
            filed_as: What its journey identified.
            journey: Whether it has one.
            title: The title its follow holds.
        """
        film = kind == "movie"
        followed = self.stores.follow(
            title, ref=_ASKED, kind="movie" if film else "show", poster="https://image/asked.jpg"
        )
        season = None if film else 2
        self.stores.grabbed(HASH_A, followed, kind=kind, season=season, episode=None, ref=_ASKED)
        self.stores.seeding.provenance.upsert_grab(
            HASH_A,
            followed_id=followed,
            media_ref=_ASKED,
            kind=kind,
            grabbed_at=1,
            season=season,
            release_name=_RELEASE,
        )
        self.obligation = self.stores.obligation(HASH_A, dispatched_path="/media/Winter Harbour (2021)")
        self.stores.obligation(HASH_B, "v3x", cross_seed_of=HASH_A)
        if journey:
            self._save("grab", filed_as, NOW, info_hash=HASH_A, kind=TunnelKind.MOVIE if film else TunnelKind.SEASON)

    def correct(self, media_key: str = "tmdb:949") -> None:
        """Correct its library folder.

        Args:
            media_key: The medium chosen.
        """
        folder = "/media/Winter Harbour (2021)"
        self._save("correction", media_key, NOW + 1, staging_path=folder, filed_path=folder, rung=Rung.PLEX)

    def _save(self, name: str, media_key: str, at: int, **facts: object) -> None:
        """Save a journey.

        Args:
            name: Its id.
            media_key: Its medium.
            at: When it was opened.
            **facts: Its other facts.
        """
        self.tunnels.save(
            Tunnel(id=TunnelId(name), media_key=media_key, created_at=at, updated_at=at, **facts)  # type: ignore[arg-type]
        )

    def card(self) -> Download:
        """Read the torrent's card, a held poster being named by the medium it is of.

        Returns:
            It.
        """
        [card] = (
            DownloadsRead(
                self.config,
                self.stores.open,
                self.tunnels,
                self.session,
                pairs=self.pairs,
                switches=lambda: self.config,
                held_posters=lambda: nullcontext(lambda ref, kind: (ref, kind)),  # type: ignore[arg-type,return-value]
                corrected=self.corrected,
            )
            .read()
            .downloads
        )
        return card

    def listed_under(self, ref: MediaRef, kind: str) -> bool:
        """Whether the torrent is among those of a medium's sheet.

        Args:
            ref: The medium.
            kind: A film or a show.

        Returns:
            Whether it is.
        """
        read = MediaCrossSeedRead(
            self.config,
            self.stores.open,
            self.tunnels,
            self.session,
            pairs=self.pairs,
            switches=lambda: self.config,
            corrected=self.corrected,
        )
        return bool(read.read(ref, kind))  # type: ignore[arg-type]

    def titles(self) -> set[str | None]:
        """Read what each screen that names a torrent owed calls it, over the test's own reads.

        Returns:
            The titles: one, where the screens agree.
        """
        return self.titles_of(
            ObligationsRead(self.stores.open, economies={}, corrected=self.corrected),
            AcquireLostSeeds(self.stores.open, self.corrected),
            TrackerRoster(
                self.config,
                self.stores.open,
                Session(FakeClient([])),
                pairs=self.pairs,
                switches=lambda: self.config,
                corrected=self.corrected,
            ),
        )

    def titles_of(
        self, obligations: ObligationsRead, lost_seeds: AcquireLostSeeds, roster: TrackerRoster
    ) -> set[str | None]:
        """Break the torrent's obligation and read what each of the three lists calls it.

        Args:
            obligations: Every obligation, the cross-seed's origin included.
            lost_seeds: The lost seeds of « À traiter ».
            roster: The trackers and their broken obligations.

        Returns:
            The titles: one, where the screens agree.
        """
        rows = {row.info_hash: row for row in obligations.read()}
        origin = rows[HASH_B].cross_seed_of
        assert origin is not None
        store = self.stores.seeding
        [row] = [one for one in store.seed.list_unreleased() if one.id == self.obligation]
        LossMarks(store).write(row, Loss.BROKEN, NOW)
        store.seed.mark_breached(self.obligation, NOW)
        [lost] = lost_seeds.lost_seeds()
        [broken] = next(one for one in roster.read() if one.name == "c411").broken_obligations
        return {rows[HASH_A].title, origin.title, lost.title, broken.title}


@pytest.fixture
def world(tmp_path: Path, test_config: Config) -> Iterator[_World]:
    """The stores, the library holding the medium chosen by the correction.

    Args:
        tmp_path: The test's directory.
        test_config: The synthetic configuration.

    Yields:
        The world.
    """
    conn = open_db(tmp_path / "app.db")
    apply_migrations(conn, _MIGRATIONS)
    built = _World(tmp_path, config_with(test_config), conn)
    say_library_titles(OneTitle(_Index(), kept_s=0))  # type: ignore[arg-type]
    try:
        yield built
    finally:
        say_library_titles(None)
        built.stores.close()
        conn.close()


@pytest.mark.parametrize("journey", [True, False], ids=["its journey", "no journey"])
@pytest.mark.parametrize(
    ("kind", "medium", "title"), [("movie", "movie", "Winter Harbour"), ("season", "show", "Harbour Lights")]
)
def test_the_card_is_the_medium_held_and_says_what_was_asked(
    world: _World, kind: str, medium: str, title: str, journey: bool
) -> None:
    """Its ids, title and poster were the follow's, of a medium the library no longer has."""
    world.grab(kind=kind, journey=journey)
    before = world.card()
    assert (before.title, before.ids, before.poster, before.asked_for) == (
        "Autumn Quarry",
        _ASKED,
        "https://image/asked.jpg",
        None,
    )
    assert world.listed_under(_ASKED, medium)

    world.correct()

    after = world.card()
    assert (after.title, after.ids, after.poster, after.held_poster) == (title, _HELD, None, (_HELD, medium))
    assert (after.asked_for, after.kind, after.season) == ("Autumn Quarry", kind, before.season)
    assert world.listed_under(_HELD, medium)
    assert not world.listed_under(_ASKED, medium)


@pytest.mark.parametrize(("kind", "medium"), [("movie", "movie"), ("season", "show")])
def test_the_card_draws_the_poster_its_folder_holds(world: _World, kind: str, medium: str) -> None:
    """The folder's file goes before the address its follow kept, which it drew until the folder held one."""
    world.grab(kind=kind)
    assert world.card().poster == "https://image/asked.jpg"

    say_library_titles(OneTitle(_Index(603, poster=True), kept_s=0))  # type: ignore[arg-type]

    assert world.card().poster == f"/api/v1/media/tmdb/603/poster?kind={medium}"


def test_what_a_follow_with_no_title_asked_for_is_named_by_its_id(world: _World) -> None:
    """The card said nothing of the film first asked for, as if the one held had been."""
    world.grab(title="")
    world.correct()

    assert (world.card().title, world.card().asked_for) == ("Winter Harbour", _ASKED.name)


def test_a_correction_into_the_medium_asked_for_says_nothing_else_was(world: _World) -> None:
    """Filed as another film, then corrected into the one its follow asked: the follow says it whole."""
    world.grab(filed_as="tmdb:7")
    world.correct("tmdb:603")

    card = world.card()

    assert (card.title, card.ids, card.poster, card.asked_for) == (
        "Autumn Quarry",
        _ASKED,
        "https://image/asked.jpg",
        None,
    )
    assert world.listed_under(MediaRef(imdb_id="tt603"), "movie")
    assert world.titles() == {"Autumn Quarry"}


def test_a_release_of_another_film_corrected_since_is_the_film_held(world: _World) -> None:
    """A release that named another film had neither ids nor poster, even once a correction had named it."""
    world.grab()
    world.stores.seeding.follow.set_release(1, release_date="2031-12-17", unreleased=True, read_at=NOW)
    world.stores.seeding.provenance.upsert_grab(
        HASH_A,
        followed_id=1,
        media_ref=_ASKED,
        kind="movie",
        grabbed_at=1,
        release_name="Autumn.Quarry.2003.1080p.WEB-GRP",
    )
    assert world.card().ids is None

    world.correct()

    card = world.card()
    assert (card.title, card.ids, card.asked_for) == ("Winter Harbour", _HELD, "Autumn Quarry")


@pytest.mark.parametrize(
    ("kind", "former", "held"),
    [("movie", "Autumn Quarry", "Winter Harbour"), ("season", "Autumn Quarry S02", "Harbour Lights S02")],
)
@pytest.mark.parametrize("corrected", [False, True])
def test_what_is_owed_on_it_is_named_alike(world: _World, kind: str, former: str, held: str, corrected: bool) -> None:
    """An obligation, a lost seed and a tracker's broken share name it by what its folder holds."""
    world.grab(kind=kind)
    if corrected:
        world.correct()

    # A cross-seed's origin says no season, whoever names it.
    assert {(title or "").removesuffix(" S02") for title in world.titles()} == {
        (held if corrected else former).removesuffix(" S02")
    }
    assert (held if corrected else former) in world.titles()


def _pushed_title(world: _World) -> str | None:
    """Ask the title of a push about the torrent, as a process composes the relay.

    Args:
        world: The stores.

    Returns:
        It.
    """
    config = world.config.model_copy(update={"acquire": world.stores._config})
    relay = build_push_relay(config, SimpleNamespace(tunnels=world.tunnels), MagicMock())  # type: ignore[arg-type]
    return relay._title_of(HASH_A, None)


@pytest.mark.parametrize(("kind", "suffix"), [("movie", ""), ("season", " S02")])
def test_its_notification_names_the_folder_held(world: _World, kind: str, suffix: str) -> None:
    """A push about its share named the follow's medium."""
    world.grab(kind=kind)

    assert _pushed_title(world) == f"Autumn Quarry{suffix}"
    world.correct()
    assert _pushed_title(world) == f"Winter Harbour (2021){suffix}"


_POSTER = "https://image.tmdb.org/t/p/original/harbour.jpg"


def _wired_card(world: _World, monkeypatch: pytest.MonkeyPatch) -> Download:
    """Read the torrent's card as the application composes the read, over the test's stores and client.

    Args:
        world: The stores.
        monkeypatch: The patcher.

    Returns:
        The card.
    """
    monkeypatch.setattr("personalscraper.app.composition._AppTunnels", lambda _store: world.tunnels)
    services = _build_tracker_services(world.config, MagicMock(), MagicMock(), MagicMock(), MagicMock())
    read = services.downloads._downloads
    read._open_store, read._session, read._pairs = world.stores.open, world.session, world.pairs
    [card] = read.read().downloads
    return card


def _wired_lists(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> tuple[ObligationsRead, AcquireLostSeeds, TrackerRoster]:
    """Give the lists that name a torrent owed as the application composes them, over the test's stores.

    Args:
        world: The stores.
        monkeypatch: The patcher.

    Returns:
        The obligations, the lost seeds and the trackers.
    """
    monkeypatch.setattr("personalscraper.app.composition._AppTunnels", lambda _store: world.tunnels)
    app_store = MagicMock(tunnels=world.tunnels)
    trackers = _build_tracker_services(world.config, app_store, MagicMock(), MagicMock(), MagicMock())
    obligations, roster = trackers.downloads._obligations, trackers.roster._roster
    obligations._open_store = roster._open_store = world.stores.open
    obligations._session = roster._session = Session(FakeClient([]))
    roster._pairs = world.pairs
    parts = (MagicMock(), MagicMock(), app_store, MagicMock(), MagicMock(), None)
    cards = _build_tunnel_services(world.config, *parts).cards()
    lost = cards._lost
    assert isinstance(lost, AcquireLostSeeds)
    lost._open_store = world.stores.open
    return obligations, lost, roster


def _staged_as(world: _World, *ids: tuple[str, str], title: str = "Harbour Lights, the film") -> None:
    """Stage the grabbed torrent, scraped and not filed yet, its folder's sheet naming a medium.

    Args:
        world: The stores.
        *ids: The sheet's ids, by provider; the first is the journey's.
        title: The sheet's title.
    """
    relative = "001-MOVIES/Harbour Lights (2020)"
    folder = Path(world.config.paths.staging_dir) / relative
    folder.mkdir(parents=True)
    said = "".join(f"<uniqueid type='{provider}'>{value}</uniqueid>" for provider, value in ids)
    (folder / "Harbour Lights.nfo").write_text(
        f"<movie><title>{title}</title>{said}<thumb aspect='poster'>{_POSTER}</thumb></movie>", encoding="utf-8"
    )
    provider, value = ids[0]
    world._save(
        "grab",
        f"{provider}:{value}",
        NOW,
        info_hash=HASH_A,
        kind=TunnelKind.MOVIE,
        staging_path=relative,
        rung=Rung.DISPATCH,
    )


def test_a_medium_identified_otherwise_before_filing_is_the_one_named_and_drawn(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """En cours named the film identified while Trackers still named, drew and linked the one asked for."""
    world.grab(journey=False)
    _staged_as(world, ("tmdb", "7000002"), ("imdb", "tt7000002"))

    card = _wired_card(world, monkeypatch)

    assert (card.title, card.poster, card.asked_for) == ("Harbour Lights, the film", _POSTER, "Autumn Quarry")
    assert card.ids == MediaRef(tmdb_id=7000002, imdb_id="tt7000002")
    assert (card.kind, card.season, card.held_poster) == ("movie", None, None)


def test_what_is_owed_on_it_before_filing_is_named_as_what_it_is(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its obligation, its copy's origin, its lost seed, its broken share and its push still named the request."""
    world.grab(journey=False)
    _staged_as(world, ("tmdb", "7000002"))

    assert _pushed_title(world) == "Harbour Lights, the film"
    [origin] = [row.cross_seed_of for row in _wired_lists(world, monkeypatch)[0].read() if row.cross_seed_of]
    assert origin.media == MediaRef(tmdb_id=7000002)
    assert world.titles_of(*_wired_lists(world, monkeypatch)) == {"Harbour Lights, the film"}


def test_a_season_identified_otherwise_keeps_its_season(world: _World, monkeypatch: pytest.MonkeyPatch) -> None:
    """With no sheet that reads, its folder names it; the season asked for is the one it holds."""
    world.grab(kind="season", journey=False)
    folder = "002-TVSHOWS/Harbour Lights (2020)"
    world._save("grab", "tmdb:7000002", NOW, info_hash=HASH_A, kind=TunnelKind.SEASON, staging_path=folder)

    assert _pushed_title(world) == "Harbour Lights S02"
    # A cross-seed's origin says no season, whoever names it.
    assert world.titles_of(*_wired_lists(world, monkeypatch)) == {"Harbour Lights S02", "Harbour Lights"}


def test_what_is_owed_on_a_medium_identified_as_asked_keeps_the_requests_name(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The film asked for, its sheet titled otherwise: nothing tells them apart."""
    world.grab(journey=False)
    _staged_as(world, ("tmdb", "603"))

    assert _pushed_title(world) == "Autumn Quarry"
    assert world.titles_of(*_wired_lists(world, monkeypatch)) == {"Autumn Quarry"}


@pytest.mark.parametrize("ids", [[("tmdb", "603")], [("tvdb", "90"), ("imdb", "tt603")], [("tvdb", "90")]])
def test_a_medium_identified_as_asked_or_told_apart_by_nothing_stays_the_requests(
    world: _World, monkeypatch: pytest.MonkeyPatch, ids: list[tuple[str, str]]
) -> None:
    """Two media are told apart by a provider that names both, as En cours reads it."""
    world.grab(journey=False)
    _staged_as(world, *ids)

    card = _wired_card(world, monkeypatch)

    assert (card.title, card.ids, card.poster, card.asked_for) == (
        "Autumn Quarry",
        _ASKED,
        "https://image/asked.jpg",
        None,
    )


def test_a_release_of_another_film_is_named_by_what_it_was_identified_as(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its release named another film, with neither ids nor poster: its identification says more."""
    world.grab(journey=False)
    world.stores.seeding.follow.set_release(1, release_date="2031-12-17", unreleased=True, read_at=NOW)
    world.stores.seeding.provenance.upsert_grab(
        HASH_A,
        followed_id=1,
        media_ref=_ASKED,
        kind="movie",
        grabbed_at=1,
        release_name="Autumn.Quarry.2003.1080p.WEB-GRP",
    )
    assert _wired_card(world, monkeypatch).ids is None

    _staged_as(world, ("tmdb", "7000002"))

    card = _wired_card(world, monkeypatch)
    assert (card.title, card.ids) == ("Harbour Lights, the film", MediaRef(tmdb_id=7000002))


def test_a_folder_corrected_back_into_the_medium_asked_for_is_the_requests(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Identified otherwise, filed, then corrected into the film asked for: the correction has the last word."""
    world.grab(filed_as="tmdb:7000002")
    world.correct("tmdb:603")

    card = _wired_card(world, monkeypatch)

    assert (card.title, card.ids, card.asked_for) == ("Autumn Quarry", _ASKED, None)
