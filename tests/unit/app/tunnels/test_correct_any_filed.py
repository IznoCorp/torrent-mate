"""A filed medium the application holds no record of is corrected whole, and nothing of a person's is lost.

A library an earlier version filed, or a person put there: no decision, no record of what was written. The scrape, the
moves, the stores and the disk are real; only the provider and its images are invented.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest
import requests

from personalscraper import former_files
from personalscraper.api.metadata._base import SeasonDetails
from personalscraper.api.metadata.registry import ProviderExhaustedEvent
from personalscraper.app.decisions.search import ProviderSearchError
from personalscraper.app.errors import AppConflict, AppNotFound, AppRefusal, AppUnavailable, RefusalCode
from personalscraper.app.library.folder_identity import (
    FolderIdentities,
    FolderStanding,
    IdentityShown,
    IdentityTarget,
)
from personalscraper.app.tunnels.corrected_index import refresh_corrected
from personalscraper.app.tunnels.decisions import DecisionService
from personalscraper.app.tunnels.filed_index import settle_owed
from personalscraper.app.tunnels.model import BlockReason, Rung, Tunnel, TunnelId, TunnelState
from personalscraper.app.tunnels.probes import EngineLiftProbes
from personalscraper.app.tunnels.quarantine import Quarantine
from personalscraper.app.tunnels.service import TunnelService
from personalscraper.app.tunnels.staging import LibraryJournal
from personalscraper.app.tunnels.steps import RungKernel, TunnelRunContext, TunnelRunOutcome, run_tunnel
from personalscraper.core._contracts import ApiError
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.media_types import find_trailer, is_trailer_filename
from personalscraper.former_files import KEPT_DIR, GivenBack, LeftKept
from personalscraper.indexer.destructive_journal import list_recent, read_page
from personalscraper.indexer.events import LibraryEpisodesCorrected
from personalscraper.indexer.library_view import LibraryIndex
from personalscraper.lock import library_folder_lock
from personalscraper.naming_patterns import CASE_RENAME_MARK, PATTERNS
from personalscraper.scraper.decision_candidate import DecisionCandidate
from personalscraper.scraper.found_poster import give_found_poster, give_found_season_posters
from tests._destruction_journal import RecordingJournal
from tests._images import jpeg, stand_in
from tests.unit.app.tunnels.test_corrected_identity import (
    _CHOSEN,
    _FORMER,
    _Chain,
    _drawn_for,
    _ids_said,
    _Registry,
    _sheet,
    chain,
    config,
    disk,
)
from tests.unit.app.tunnels.test_decisions import _SYSTEM

__all__ = ["chain", "config", "disk"]

_FILM_FILES = {
    "Autumn Quarry.nfo",
    "Autumn Quarry-poster.jpg",
    "fanart.jpg",
    "Autumn Quarry (2018)-trailer.mp4",
    ".plexmatch",
}
_SHOW_FILES = {
    "tvshow.nfo",
    "poster.jpg",
    "fanart.jpg",
    "season01-poster.jpg",
    ".plexmatch",
    "Saison 01/S01E01 - Arrivals.nfo",
    "Saison 01/S01E01 - Arrivals-thumb.jpg",
    "Trailers/Autumn Quarry (2018).mp4",
}


class _Unrecorded:
    """A medium of the library no record says anything of, and what a person does with it."""

    def __init__(self, medium: _Chain) -> None:
        """File the medium, then forget everything recorded of it.

        Args:
            medium: What stages and files it.
        """
        self.medium = medium
        self.config = medium.config
        medium.identify(_FORMER, "Autumn Quarry", "2018-01-01")
        assert medium.climb() is TunnelRunOutcome.DONE, medium.tunnel.block_details
        self.folder = medium.folder
        # Heavier than an image, as a video is: it is what proves the folder on the disk.
        [video] = self.folder.rglob("*.mkv")
        video.write_bytes(b"\x00" * 100_000)
        trailer = (
            self.folder / f"{self.folder.name}-trailer.mp4"
            if medium.kind == "movie"
            else self.folder / "Trailers" / f"{self.folder.name}.mp4"
        )
        trailer.parent.mkdir(exist_ok=True)
        trailer.write_bytes(b"trailer")
        if medium.kind == "tvshow":  # one TVDB names has it, and this one is TMDB's
            (self.folder / ".plexmatch").write_text("tvdbid: 900003\n")
        with closing(sqlite3.connect(self.config.app_db_path)) as conn, conn:
            conn.execute("DELETE FROM written_file")
            conn.execute("DELETE FROM scrape_decision")
        self.index(self.folder)
        medium.provider.media[_CHOSEN] = _sheet(medium.kind, _CHOSEN, "Winter Harbour", "2021-05-04")
        self.mounted = True
        self._opened = iter(range(1, 100))
        self._clock = iter(range(3000, 9000)).__next__
        tunnels = TunnelService(store=medium.store, event_bus=EventBus(), clock=lambda: float(self._clock()))
        self.decisions = DecisionService(
            db_path=self.config.app_db_path,
            store=medium.store,
            tunnels=tunnels,
            search=lambda *_asked: [],
            staging_root=self.config.paths.staging_dir,
            bus=EventBus(),
            clock=lambda: float(self._clock()),
            new_id=lambda: TunnelId(f"opened-{next(self._opened)}"),
        )
        self.identities = FolderIdentities(
            config=self.config,
            index=LibraryIndex(self.index_path),
            decisions=self.decisions,
            mounted=lambda _disk: self.mounted,
        )
        self.plex: list[Path] = []
        self.bus = EventBus()
        self.quarantine = Quarantine(
            config=self.config,
            store=medium.store,
            journal=LibraryJournal(self.config.app_db_path),
            torrents=None,
            bus=self.bus,
            folder_now=self.decisions.folder_now,
            mounted=lambda _disk: self.mounted,
            told_plex=self.plex.append,
        )

    def index(self, folder: Path) -> None:
        """Have the library list a folder, as a scan does.

        Args:
            folder: The folder.
        """
        refresh_corrected(self.config, folder, folder, self.medium.kind, event_bus=EventBus())

    @property
    def index_path(self) -> Path:
        """``library.db``."""
        path = self.config.indexer.db_path
        assert path is not None
        return path

    @property
    def disk(self) -> Path:
        """The library disk the medium is on."""
        return next(one.path for one in self.config.disks if self.folder.is_relative_to(one.path))

    @property
    def target(self) -> IdentityTarget:
        """The folder, as the list of those no id names sends it."""
        return IdentityTarget(folder=str(self.folder))

    def shown(self, target: IdentityTarget | None = None) -> IdentityShown:
        """What the screen says before a choice.

        Args:
            target: What is corrected; the folder when ``None``.

        Returns:
            It.
        """
        return self.identities.read(_SYSTEM, target or self.target, search=False)

    def listed(self) -> set[str]:
        """The files that would move, by the path the screen shows.

        Returns:
            Them.
        """
        return {file.path for one in self.shown().folders for file in one.files}

    def correct(
        self,
        provider_id: int = _CHOSEN,
        *,
        target: IdentityTarget | None = None,
        seen: str = "",
        provider: str = "tmdb",
    ) -> int:
        """A person says what it is.

        Args:
            provider_id: The medium.
            target: What is corrected; the folder when ``None``.
            seen: The state shown; what is there now when empty.
            provider: Whose id it is.

        Returns:
            How many folders are being corrected.
        """
        return self.identities.correct(
            _SYSTEM,
            target or self.target,
            provider,
            provider_id,
            via="search_override",
            title="Winter Harbour",
            seen=seen or self.shown(target).seen,
        )[0]

    @property
    def journey(self) -> Tunnel:
        """The latest correction, as the store holds it."""
        opened = [one for one in self.medium.store.tunnels.listed() if str(one.id).startswith("opened-")]
        return max(opened, key=lambda one: int(str(one.id).split("-")[1]))

    def run(self, *, writing: bool = False, plex: RungKernel | None = None) -> TunnelRunOutcome:
        """Run the latest correction's scrape, relaunched when it is blocked.

        Args:
            writing: Whether a run writes the library meanwhile.
            plex: What stands for the check that Plex shows the medium; the journey ends at its scrape when ``None``.

        Returns:
            How it ended.
        """
        journey = self.journey
        if journey.state is TunnelState.BLOCKED:
            journey.resume(float(self._clock()))
            self.medium.store.tunnels.save(journey)
        context = TunnelRunContext(
            tunnels=self.medium.store.tunnels,
            kernels={Rung.SCRAPE: self.medium.kernels().scrape} | ({} if plex is None else {Rung.PLEX: plex}),
            data_dir=self.config.paths.data_dir,
            event_bus=EventBus(),
            clock=lambda: float(self._clock()),
            writer_running=lambda: writing,
        )
        return run_tunnel(journey.id, context)

    @property
    def now(self) -> Path:
        """The folder of the latest correction."""
        filed = self.journey.filed_path
        assert filed is not None
        return Path(filed)

    def kept(self) -> dict[str, bytes]:
        """What the disk keeps apart, by the path each file had.

        Returns:
            The files and their contents, their record left out.
        """
        root = self.disk / KEPT_DIR
        return {
            "/".join(one.relative_to(root).parts[1:]): one.read_bytes()
            for one in root.rglob("*")
            if one.is_file() and not one.name.startswith(former_files.RECORD)
        }

    def give_back(self) -> GivenBack:
        """A person asks the files of the one place kept back.

        Returns:
            What became of them.
        """
        [entry] = self.quarantine.read(_SYSTEM)
        assert entry.former
        return self.quarantine.give_back(_SYSTEM, entry.id, seen=entry.state)


@pytest.fixture
def filed(chain: Callable[[str], _Chain]) -> Callable[[str], _Unrecorded]:
    """What files a medium of a kind and forgets what was recorded of it.

    Args:
        chain: What stages one.

    Returns:
        It.
    """
    return lambda kind: _Unrecorded(chain(kind))


def _accented(medium: _Unrecorded, chosen: str) -> _Unrecorded:
    """Give a filed film an accented name, without a poster, and name the film it really is.

    Args:
        medium: The film.
        chosen: The title of the one chosen.

    Returns:
        It.
    """
    (medium.folder / "Autumn Quarry-poster.jpg").unlink()
    (medium.folder / "Autumn Quarry.mkv").rename(medium.folder / "Autumn Qu\u00e9ry.mkv")
    medium.medium.provider.media[_CHOSEN] = _sheet("movie", _CHOSEN, chosen, "2021-05-04")
    return medium


def _content(folder: Path) -> dict[str, bytes]:
    """Every file of a folder.

    Args:
        folder: The folder.

    Returns:
        Their contents, by path.
    """
    return {one.relative_to(folder).as_posix(): one.read_bytes() for one in folder.rglob("*") if one.is_file()}


@pytest.mark.parametrize(("kind", "files"), [("movie", _FILM_FILES), ("tvshow", _SHOW_FILES)])
def test_the_files_are_named_before_the_choice_and_nothing_is_written(
    filed: Callable[[str], _Unrecorded], kind: str, files: set[str]
) -> None:
    """Opening the correction reads: no decision, no journey, not a byte on the disk.

    Args:
        filed: What files a medium.
        kind: ``movie`` or ``tvshow``.
        files: What the application names in its folder.
    """
    medium = filed(kind)
    before, journeys = _content(medium.disk), len(medium.medium.store.tunnels.listed())

    shown = medium.shown()

    assert {file.path for file in shown.folders[0].files} == files
    assert (shown.kind, shown.title, shown.year) == ("show" if kind == "tvshow" else "movie", "Autumn Quarry", 2018)
    # WHAT ITS SHEET NAMES IS IN FORCE, whoever chose it: nobody did here.
    assert shown.current
    assert {str(held) for _provider, held in shown.current} == _ids_said(medium.folder)
    assert _content(medium.disk) == before
    assert len(medium.medium.store.tunnels.listed()) == journeys
    with closing(sqlite3.connect(medium.config.app_db_path)) as conn:
        assert conn.execute("SELECT count(*) FROM scrape_decision").fetchone() == (0,)


@pytest.mark.parametrize("kind", ["movie", "tvshow"])
def test_the_medium_is_the_one_chosen_and_its_former_files_are_kept_apart(
    filed: Callable[[str], _Unrecorded], kind: str
) -> None:
    """Sheet, images, episodes' sheets and thumbnails: the new medium's, every one; the former's, whole, on the disk.

    Args:
        filed: What files a medium.
        kind: ``movie`` or ``tvshow``.
    """
    medium = filed(kind)
    listed, before = medium.listed(), _content(medium.folder)

    assert medium.correct() == 1
    assert medium.run() is TunnelRunOutcome.DONE, medium.journey.block_details

    after = medium.now
    assert after.name == "Winter Harbour (2021)" and not medium.folder.exists()
    assert _ids_said(after) == _drawn_for(after) == {str(_CHOSEN)}
    assert medium.kept() == {name: before[name] for name in listed}
    assert not list(after.rglob("*railer*.mp4")) + list(after.rglob("Autumn*"))
    moved = [row for row in list_recent(medium.config.app_db_path) if "kept apart" in str(row)]
    assert len(moved) >= len(listed)
    [entry] = medium.quarantine.read(_SYSTEM)
    assert (entry.title, entry.former, entry.files) == ("Autumn Quarry (2018)", True, len(listed))


def test_a_person_s_own_files_never_move(filed: Callable[[str], _Unrecorded]) -> None:
    """A video, a subtitle and a name the application does not give stay, whatever they look like.

    Args:
        filed: What files a medium.
    """
    medium = filed("movie")
    mine = {
        "Autumn Quarry.fr.srt": b"subtitle",
        "notes.nfo": b"my notes",
        "behind.jpg": b"my picture",
        "Extras/mine-trailer.mkv": b"my own cut",
        "Extras/Autumn Quarry-poster.jpg": b"my scan",
    }
    for name, content in mine.items():
        (medium.folder / name).parent.mkdir(exist_ok=True)
        (medium.folder / name).write_bytes(content)

    assert medium.listed() == _FILM_FILES
    medium.correct()
    assert medium.run() is TunnelRunOutcome.DONE

    left = _content(medium.now)
    assert left.pop("Winter Harbour.mkv") and left.pop("Winter Harbour.fr.srt") == b"subtitle"
    assert {name: left[name] for name in mine if name in left} == {
        name: content for name, content in mine.items() if not name.endswith(".srt")
    }


_OLDER_FILES = {
    "tvshow": {
        "theme.mp3",
        "Saison01-poster.jpg",
        "saison-specials-poster.jpg",
        "Saison01-landscape.jpg",
        "season01-banner.jpg",
        "fanart.jpg",
        "banner.jpg",
        "clearlogo.png",
        "Autumn Quarry (2018)-fanart.jpg",
        "Saison 01/saison01-poster.jpg",
    },
    "movie": {"folder.jpg", "Autumn Quarry (2018)-poster.png", "Autumn Quarry-fanart.jpg", "Autumn Quarry-logo.png"},
}


@pytest.mark.parametrize("kind", ["movie", "tvshow"])
def test_what_an_older_tool_left_of_the_former_medium_goes_too(filed: Callable[[str], _Unrecorded], kind: str) -> None:
    """Plex reads the tune and those images as the medium's own: a corrected show played the former one's music.

    Args:
        filed: What files a medium.
        kind: ``movie`` or ``tvshow``.
    """
    medium = filed(kind)
    older = _OLDER_FILES[kind]
    for name in older:
        (medium.folder / name).write_bytes(name.encode())
    mine = {"Autumn Quarry Saison 1 behind.jpg", "Another-fanart.jpg", "my tune.mp3"}
    for name in mine:
        (medium.folder / name).write_bytes(b"mine")

    assert older <= medium.listed() and not mine & medium.listed()
    medium.correct()
    assert medium.run() is TunnelRunOutcome.DONE, medium.journey.block_details

    now = _content(medium.now)
    assert not {name.encode() for name in older} & set(now.values()) and mine <= set(now)
    assert {name: medium.kept()[name] for name in older} == {name: name.encode() for name in older}


def test_a_corrected_show_keeps_neither_a_season_s_poster_nor_the_one_written_for_plex(
    filed: Callable[[str], _Unrecorded],
) -> None:
    """Else Plex would show the former show's season for ever.

    Args:
        filed: What files a medium.
    """
    medium = filed("tvshow")
    mine = jpeg(size=(60, 90), comment=b"mine")
    (medium.folder / "season01-poster.jpg").unlink(missing_ok=True)
    (medium.folder / "Saison01-poster.jpg").write_bytes(mine)
    assert give_found_season_posters(medium.folder) == [medium.folder / "season01-poster.jpg"]
    assert {"Saison01-poster.jpg", "season01-poster.jpg"} <= medium.listed()

    medium.correct()
    medium.run()

    assert not [name for name, content in _content(medium.now).items() if content == mine]
    assert mine in medium.kept().values()


@pytest.mark.parametrize("kind", ["movie", "tvshow"])
def test_every_trailer_of_the_former_medium_goes(filed: Callable[[str], _Unrecorded], kind: str) -> None:
    """Whoever wrote it: one left behind would be read as the new medium's, whose own would never come.

    They come back when asked, each under a name of its own.

    Design: docs/reference/trailers.md#which-trailers-a-medium-already-holds
    Contract: a folder corrected into another medium keeps none, and has them back when asked.

    Args:
        filed: What files a medium.
        kind: ``movie`` or ``tvshow``.
    """
    medium = filed(kind)
    held = (
        ["Autumn Quarry-trailer.mp4", *(f"Autumn Quarry (2018) - trailer #{one} -trailer.mp4" for one in (1, 2))]
        if kind == "movie"
        else ["Trailers/trailer #1", "Trailers/Autumn Quarry - Saison 1 - trailer.mp4"]
    )
    for name in held:
        (medium.folder / name).write_bytes(name.encode())
    listed = medium.listed()
    for name in (".DS_Store", "._Autumn Quarry-trailer.mp4"):
        (medium.folder / held[0]).with_name(name).write_bytes(b"macOS")

    assert medium.listed() == listed >= set(held), "what macOS writes beside them is no trailer"
    medium.correct()
    assert medium.run() is TunnelRunOutcome.DONE

    assert find_trailer(medium.now, is_show=kind == "tvshow") is None
    kept = medium.kept()
    assert {name: kept[name] for name in held} == {name: name.encode() for name in held}

    medium.give_back()

    trailers = medium.now if kind == "movie" else medium.now / "Trailers"
    back = {
        one.read_bytes()
        for one in trailers.iterdir()
        if not one.name.startswith(".") and (kind == "tvshow" or is_trailer_filename(one.name))
    }
    assert back == {b"trailer", *(name.encode() for name in held)}


def test_a_film_named_trailer_in_a_folder_of_another_name_never_moves(filed: Callable[[str], _Unrecorded]) -> None:
    """The very folder a correction is for: misnamed, the film in it is the only video, and is left where it is.

    Args:
        filed: What files a medium.
    """
    medium = filed("movie")
    (medium.folder / "Autumn Quarry.mkv").rename(medium.folder / "The Long-trailer.mkv")

    assert "Autumn Quarry (2018)-trailer.mp4" in medium.listed()
    assert "The Long-trailer.mkv" not in medium.listed()


def test_a_show_two_folders_hold_is_corrected_in_both(filed: Callable[[str], _Unrecorded]) -> None:
    """A sheet names a medium, and every folder that holds it is another: both are listed, and both corrected.

    Args:
        filed: What files a medium.
    """
    medium = filed("tvshow")
    second = medium.folder.with_name("Autumn Quarry (2018) [2]")
    (second / "Saison 01").mkdir(parents=True)
    for name in ("tvshow.nfo", "poster.jpg"):
        (second / name).write_bytes((medium.folder / name).read_bytes())
    video = second / "Saison 01" / "S01E02 - Tides.mkv"
    video.write_bytes(b"\x00" * 2048)
    medium.index(second)
    target = IdentityTarget(medium=(MediaRef(tmdb_id=_FORMER), "show"))

    shown = medium.shown(target)

    assert {one.path for one in shown.folders} == {medium.folder, second}
    assert {file.path for one in shown.folders if one.path == second for file in one.files} == {
        "tvshow.nfo",
        "poster.jpg",
    }
    assert medium.correct(target=target) == 2
    chosen = [one for one in medium.medium.store.tunnels.listed() if str(one.id).startswith("opened-")]
    assert {one.filed_path for one in chosen} == {str(medium.folder), str(second)}
    assert {one.state for one in chosen} == {TunnelState.QUEUED}


def test_a_show_filed_in_several_times_has_one_correction(filed: Callable[[str], _Unrecorded]) -> None:
    """Three releases merged into one folder, each with its journey and its decision: the folder is corrected once.

    Args:
        filed: What files a medium.
    """
    medium = filed("tvshow")
    staging = medium.config.paths.staging_dir / "002-TVSHOWS"
    season = medium.folder / "Saison 01"
    for number in (2, 3):
        (season / f"S01E0{number} - Later.mkv").write_bytes(b"\x00" * 2048)
        (season / f"S01E0{number} - Later.nfo").write_text("<episodedetails><title>Later</title></episodedetails>")
        staged = staging / f"Autumn Quarry {number}"
        decision = medium.medium.decisions.upsert(staged, "tvshow", staged.name, None, "mid_band", "[]", None)
        assert decision is not None and medium.medium.decisions.resolve(decision, "tmdb", _FORMER)
        journey = Tunnel(
            id=TunnelId(f"merged-{number}"),
            created_at=1000 + number,
            updated_at=1000,
            info_hash=str(number) * 40,
            staging_path=str(staged),
        )
        journey.advance(Rung.DISPATCH, 1100)
        journey.filing_complete(str(medium.folder), 1150)
        journey.advance(Rung.PLEX, 1200)
        journey.done(1300)
        medium.medium.store.tunnels.save(journey)
    listed, before = medium.listed(), _content(medium.folder)
    assert {"Saison 01/S01E02 - Later.nfo", "Saison 01/S01E03 - Later.nfo"} <= listed

    assert medium.correct() == 1
    assert medium.run() is TunnelRunOutcome.DONE, medium.journey.block_details

    assert medium.now.name == "Winter Harbour (2021)"
    assert _ids_said(medium.now) == {str(_CHOSEN)}
    assert medium.kept() == {name: before[name] for name in listed}
    assert len(list(medium.now.rglob("*.mkv"))) == 3


def test_a_folder_whose_sheet_names_no_medium_is_identified(filed: Callable[[str], _Unrecorded]) -> None:
    """The folder of the list « no identification »: its sheet says nothing, and it is one of those kept apart.

    Args:
        filed: What files a medium.
    """
    medium = filed("movie")
    (medium.folder / "Autumn Quarry.nfo").write_text("<movie><title>Autumn Quarry</title></movie>")

    assert medium.shown().current == ()
    assert "Autumn Quarry.nfo" in medium.listed()
    medium.correct()
    assert medium.run() is TunnelRunOutcome.DONE

    assert _ids_said(medium.now) == {str(_CHOSEN)}
    assert "Autumn Quarry.nfo" in medium.kept()


def test_the_medium_it_is_already_keeps_its_files(filed: Callable[[str], _Unrecorded]) -> None:
    """Said again to be what its sheet names, a folder loses nothing: these are that medium's own files.

    Args:
        filed: What files a medium.
    """
    medium = filed("movie")
    medium.correct(_FORMER)
    assert medium.run() is TunnelRunOutcome.DONE
    assert medium.kept() == {}


@pytest.mark.parametrize("fails", ["get_movie", "get_tv", "get_tv_season"])
def test_a_provider_that_fails_leaves_everything_in_place(
    filed: Callable[[str], _Unrecorded], monkeypatch: pytest.MonkeyPatch, fails: str
) -> None:
    """The new identity is read whole first: the details, and a show's episodes.

    Args:
        filed: What files a medium.
        monkeypatch: The test's monkeypatch.
        fails: What the provider does not answer.
    """
    medium = filed("movie" if fails == "get_movie" else "tvshow")
    before = _content(medium.disk)
    medium.correct()

    def refused(*_asked: object, **_options: object) -> None:
        """Answer nothing."""
        raise ConnectionError("no answer")

    with monkeypatch.context() as patched:
        patched.setattr(medium.medium.provider, fails, refused, raising=False)
        assert medium.run() is TunnelRunOutcome.BLOCKED

    assert _content(medium.disk) == before
    assert medium.run() is TunnelRunOutcome.DONE
    assert _ids_said(medium.now) == {str(_CHOSEN)}


class _Tvdb:
    """TVDB, which answers and knows no episode of any season."""

    provider_name = "tvdb"

    def get_series_episodes(self, provider_id: int, season: int, **_options: object) -> SeasonDetails:
        """A season without an episode.

        Args:
            provider_id: The show.
            season: The season.

        Returns:
            It.
        """
        return SeasonDetails(provider="tvdb", tv_id=str(provider_id), season_number=season, episodes=[])

    def search(self, _title: str) -> list[object]:
        """Answer the probe.

        Args:
            _title: The title it asks.

        Returns:
            Nothing found, which is an answer.
        """
        return []


class _Both(_Registry):
    """The registry, TVDB before the other."""

    bus: EventBus

    def get(self, name: str) -> Any:
        """The provider of that name.

        Args:
            name: The name.

        Returns:
            It.
        """
        return _Tvdb() if name == "tvdb" else super().get(name)

    def chain(self, _capability: object, **_options: object) -> list[Any]:
        """The providers in order.

        Args:
            _capability: What is asked.
            **_options: The rest.

        Returns:
            Both.
        """
        return [_Tvdb(), self.get("tmdb")]

    def emit_provider_exhausted(self, *, capability: str, attempted: list[Any], item: dict[str, Any]) -> None:
        """Tell the run that the providers ran out, as the real one does.

        Args:
            capability: What was asked.
            attempted: How each ended.
            item: What it was asked for.
        """
        self.bus.emit(ProviderExhaustedEvent(capability=capability, attempted=attempted, item=item))


def test_a_season_waits_for_the_provider_that_was_silent_never_the_one_that_answered(
    filed: Callable[[str], _Unrecorded], monkeypatch: pytest.MonkeyPatch
) -> None:
    """TVDB, which names the show, answers the season empty and TMDB is silent: the wait is for TMDB.

    Waiting for TVDB, which the probe sees up, the journey started again at once and came to the same end, round
    and round for as long as TMDB was down.

    Args:
        filed: What files a medium.
        monkeypatch: The test's monkeypatch.
    """
    medium = filed("tvshow")
    monkeypatch.setattr(medium.config.metadata.episode_scraping_policy, "lock_to_series_provider", False)
    provider = medium.medium.provider
    both = _Both(provider)
    kernels = replace(medium.medium.kernels(), registry=cast(Any, both))
    both.bus = kernels.event_bus
    monkeypatch.setattr(medium.medium, "kernels", lambda: kernels)
    monkeypatch.setattr(
        "personalscraper.scraper.tv_service_write.fetch_show_data",
        lambda *_asked, **_options: (provider.get_tv(_CHOSEN), _CHOSEN),
    )
    medium.correct(provider="tvdb")
    probes = EngineLiftProbes(medium.config, torrent_client=None, registry=cast(Any, both))

    def silent(*_asked: object, **_options: object) -> None:
        """Answer nothing."""
        raise requests.ReadTimeout("silent")

    with monkeypatch.context() as down:
        down.setattr(provider, "get_tv_season", silent)
        down.setattr(provider, "search", silent, raising=False)
        assert medium.run() is TunnelRunOutcome.BLOCKED
        blocked = medium.journey
        waited = str(blocked.block_details.get("provider"))
        assert (blocked.block_reason, waited) == (BlockReason.PROVIDER_UNREACHABLE, "tmdb"), blocked.block_details
        assert probes.answering(BlockReason.PROVIDER_UNREACHABLE, "tvdb")
        assert not probes.answering(BlockReason.PROVIDER_UNREACHABLE, waited)

    monkeypatch.setattr(provider, "search", lambda _title: [], raising=False)
    assert probes.answering(BlockReason.PROVIDER_UNREACHABLE, waited)
    assert medium.run() is TunnelRunOutcome.DONE, medium.journey.block_details


def test_a_season_the_provider_does_not_have_is_no_outage(
    filed: Callable[[str], _Unrecorded], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The show filed has a season the one chosen has not: said by a 404, it stopped the correction at every try.

    Args:
        filed: What files a medium.
        monkeypatch: The test's monkeypatch.
    """
    medium = filed("tvshow")
    medium.correct()

    def absent(*_asked: object, **_options: object) -> None:
        """Answer that there is no such season."""
        raise ApiError(provider="TMDB", http_status=404, message="not found")

    monkeypatch.setattr(medium.medium.provider, "get_tv_season", absent)

    assert medium.run() is TunnelRunOutcome.DONE, medium.journey.block_details

    assert _ids_said(medium.now) == {str(_CHOSEN)}
    assert len(list(medium.now.rglob("*.mkv"))) == 1


def test_a_sheet_that_cannot_be_written_gives_the_files_back(
    filed: Callable[[str], _Unrecorded], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The folder has its files and its name again, and nothing is kept; relaunched, the correction ends.

    Args:
        filed: What files a medium.
        monkeypatch: The test's monkeypatch.
    """
    medium = filed("movie")
    before = _content(medium.disk)
    medium.correct()
    with monkeypatch.context() as patched:

        def refused(*_asked: object, **_options: object) -> None:
            """Refuse the sheet."""
            raise OSError("no")

        patched.setattr("personalscraper.scraper.nfo_generator.NFOGenerator.write_nfo", refused)
        assert medium.run() is TunnelRunOutcome.BLOCKED

    assert _content(medium.disk) == before
    assert medium.run() is TunnelRunOutcome.DONE
    assert _ids_said(medium.now) == _drawn_for(medium.now) == {str(_CHOSEN)}


def _dies(*_asked: object, **_options: object) -> None:
    """End the process.

    Raises:
        SystemExit: Always.
    """
    raise SystemExit(137)


@pytest.mark.parametrize("kind", ["movie", "tvshow"])
@pytest.mark.parametrize("moves", [0, 1, 3, 99])
def test_a_process_killed_while_they_move_is_finished_by_the_next(
    filed: Callable[[str], _Unrecorded], monkeypatch: pytest.MonkeyPatch, kind: str, moves: int
) -> None:
    """Before the first, between two, and after the last: no file is lost, and the next pass ends the work.

    Args:
        filed: What files a medium.
        monkeypatch: The test's monkeypatch.
        kind: ``movie`` or ``tvshow``.
        moves: How many files had moved.
    """
    medium = filed(kind)
    listed, before = medium.listed(), _content(medium.folder)
    medium.correct()
    done = iter(range(moves))
    move, write = former_files._move, former_files.atomic_write_text

    def moved(source: Path, target: Path) -> None:
        """Move until the process dies."""
        if next(done, None) is None:
            _dies()
        move(source, target)

    def told(path: Path, text: str) -> None:
        """Write the record, dying before it says the work done."""
        if moves == 99 and '"done"' in text:
            _dies()
        write(path, text)

    with monkeypatch.context() as patched:
        patched.setattr(former_files, "_move", moved)
        patched.setattr(former_files, "atomic_write_text", told)
        patched.setattr("personalscraper.scraper._film_subtitles.NamesGiven.give_back", lambda _self: None)
        with pytest.raises(SystemExit):
            medium.run()
    held = _content(medium.disk)
    assert sorted(held.values(), key=len)[-1]  # the video
    assert set(before.values()) <= set(held.values())

    journey = medium.journey
    journey.block(BlockReason.STEP_ERROR, {}, 9000)
    medium.medium.store.tunnels.save(journey)
    assert medium.run() is TunnelRunOutcome.DONE, medium.journey.block_details

    assert medium.kept() == {name: before[name] for name in listed}
    assert _ids_said(medium.now) == _drawn_for(medium.now) == {str(_CHOSEN)}


def test_a_process_killed_before_the_new_sheet_moves_nothing_twice(
    filed: Callable[[str], _Unrecorded], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The place is whole: what bears such a name by the next pass is not of the former medium, and stays.

    Args:
        filed: What files a medium.
        monkeypatch: The test's monkeypatch.
    """
    medium = filed("movie")
    listed, before = medium.listed(), _content(medium.folder)
    medium.correct()
    with monkeypatch.context() as patched:
        patched.setattr("personalscraper.scraper.nfo_generator.NFOGenerator.generate_movie_nfo", _dies)
        with pytest.raises(SystemExit):
            medium.run()
    assert medium.kept() == {name: before[name] for name in listed}
    [renamed] = medium.folder.parent.iterdir()
    (renamed / "Autumn Quarry-poster.jpg").write_bytes(b"put there since")

    assert medium.run() is TunnelRunOutcome.DONE, medium.journey.block_details

    assert (medium.now / "Autumn Quarry-poster.jpg").read_bytes() == b"put there since"
    assert medium.kept() == {name: before[name] for name in listed}


class TestTheWayBack:
    """What was kept apart returns, under the medium's name of today."""

    def test_a_person_s_images_return_and_the_sheet_stays(self, filed: Callable[[str], _Unrecorded]) -> None:
        """The poster takes the place of the one fetched; the former sheet, which would undo all, is still kept.

        Args:
            filed: What files a medium.
        """
        medium = filed("movie")
        poster = jpeg(size=(60, 90), comment=b"mine")
        (medium.folder / "Autumn Quarry-poster.jpg").write_bytes(poster)
        medium.correct()
        medium.run()
        shown: list[bytes] = []
        medium.bus.subscribe(
            LibraryEpisodesCorrected, lambda _: shown.append((medium.now / "Winter Harbour-poster.jpg").read_bytes())
        )

        done = medium.give_back()

        assert shown == [poster], "the open pages of the medium are told, once its files are back"
        assert set(done.back) == {
            "Winter Harbour-poster.jpg",
            "fanart.jpg",
            "Winter Harbour (2021)-trailer.mp4",
        }
        assert dict(done.kept) == {
            "Autumn Quarry.nfo": LeftKept.NAMES_ANOTHER,
            ".plexmatch": LeftKept.NAMES_ANOTHER,
        }
        assert (medium.now / "Winter Harbour-poster.jpg").read_bytes() == poster
        assert _ids_said(medium.now) == {str(_CHOSEN)}
        assert set(medium.kept()) == {"Autumn Quarry.nfo", ".plexmatch"}, "the images fetched were the application's"
        assert medium.plex == [medium.now], "Plex keeps the poster it read until it is told"

    def test_the_index_holds_what_went_back_at_the_supervisor_s_next_cycle(
        self, filed: Callable[[str], _Unrecorded], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No provider had an image of the film: the list drew no poster until the weekly scan, the folder holding one.

        Args:
            filed: What files a medium.
            monkeypatch: Pytest's patcher.
        """
        monkeypatch.setattr("personalscraper.app.tunnels.filed_index.is_mounted", lambda _path: True)
        monkeypatch.setattr("personalscraper.dispatch.post_maintenance.is_mounted", lambda _path: True)
        medium = filed("movie")
        medium.correct()
        medium.run()
        (medium.now / "Winter Harbour-poster.jpg").unlink()
        with closing(sqlite3.connect(medium.index_path)) as conn, conn:
            conn.execute("UPDATE media_item SET artwork_json = json_set(artwork_json, '$.poster', json('false'))")

        def drawn() -> tuple[list[bool], set[str]]:
            """Whether the list draws the folder's poster, and the files the index counts.

            Returns:
                Both.
            """
            with LibraryIndex(medium.index_path).reader() as reader:
                posters = [item.has_local_poster for item in reader.live_items()]
            with closing(sqlite3.connect(medium.index_path)) as conn:
                files = conn.execute("SELECT filename FROM media_file WHERE deleted_at IS NULL").fetchall()
            return posters, {name for (name,) in files}

        assert drawn()[0] == [False]

        back = medium.give_back().back
        settle_owed(medium.config, event_bus=EventBus(), registry=None, reconcile=None)

        assert "Winter Harbour-poster.jpg" in back
        assert (drawn()[0], set(back) - drawn()[1]) == ([True], set())

    def test_the_poster_of_an_accented_film_goes_and_returns_too(self, filed: Callable[[str], _Unrecorded]) -> None:
        """It is named ``poster.jpg``: left there, the former film's would be shown for the new one.

        Args:
            filed: What files a medium.
        """
        medium = filed("movie")
        mine = jpeg(size=(60, 90), comment=b"mine")
        (medium.folder / "Autumn Quarry-poster.jpg").unlink()
        (medium.folder / "Autumn Quarry.mkv").rename(medium.folder / "Autumn Qu\u00e9ry.mkv")
        (medium.folder / "poster.jpg").write_bytes(mine)
        medium.correct()
        medium.run()
        assert medium.kept()["poster.jpg"] == mine
        assert not (medium.now / "poster.jpg").exists()

        medium.give_back()

        assert (medium.now / "Winter Harbour-poster.jpg").read_bytes() == mine

    @pytest.mark.parametrize("chosen", ["Winter Harbour", "Winter Harb\u00f4ur"])
    def test_a_poster_and_its_copy_both_return(self, filed: Callable[[str], _Unrecorded], chosen: str) -> None:
        """Both took the one name of the poster: each return changed one for the other, and one always stayed kept.

        Args:
            filed: What files a medium.
            chosen: The title of the film it is, with an accent or without.
        """
        medium = _accented(filed("movie"), chosen)
        titled, copy = (jpeg(size=(60, 90), comment=one) for one in (b"titled", b"copy"))
        (medium.folder / "Autumn Qu\u00e9ry-poster.jpg").write_bytes(titled)
        (medium.folder / "poster.jpg").write_bytes(copy)
        medium.correct()
        assert medium.run() is TunnelRunOutcome.DONE, medium.journey.block_details
        assert {titled, copy} <= set(medium.kept().values())

        done = medium.give_back()

        assert set(medium.kept()) == {"Autumn Quarry.nfo", ".plexmatch"}
        assert {one for _, one in done.kept} == {LeftKept.NAMES_ANOTHER}
        after = {name: content for name, content in _content(medium.now).items() if name.endswith("poster.jpg")}
        shown = PATTERNS.format("movie_poster", Title=chosen)
        assert after == {shown: copy, ({"poster.jpg", f"{chosen}-poster.jpg"} - {shown}).pop(): titled}
        assert medium.give_back().back == ()

    def test_one_of_the_two_the_disk_refused_returns_next_time(
        self, filed: Callable[[str], _Unrecorded], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Alone at the next return, the second would take the place of the first, which would be kept again.

        Args:
            filed: What files a medium.
            monkeypatch: The test's monkeypatch.
        """
        medium = _accented(filed("movie"), "Winter Harbour")
        contents = [jpeg(size=(60, 90), comment=one) for one in (b"titled", b"copy")]
        (medium.folder / "Autumn Qu\u00e9ry-poster.jpg").write_bytes(contents[0])
        (medium.folder / "poster.jpg").write_bytes(contents[1])
        medium.correct()
        medium.run()
        move, refused = former_files._move, []

        def refuse_once(source: Path, target: Path) -> None:
            """Refuse the first poster to go back."""
            if not refused and source.name.endswith("poster.jpg") and KEPT_DIR in source.parts:
                refused.append(source)
                raise OSError(5, "Input/output error")
            move(source, target)

        monkeypatch.setattr(former_files, "_move", refuse_once)
        medium.give_back()
        medium.give_back()

        assert refused
        assert set(medium.kept()) == {"Autumn Quarry.nfo", ".plexmatch"}
        assert set(contents) <= set(_content(medium.now).values())

    def test_a_poster_returns_into_an_accented_film_under_the_name_plex_finds(
        self, filed: Callable[[str], _Unrecorded]
    ) -> None:
        """Under the film's title, Plex would never show it, and the one fetched would stay.

        Args:
            filed: What files a medium.
        """
        medium = filed("movie")
        chosen = "Winter Harb\u00f4ur"
        medium.medium.provider.media[_CHOSEN] = _sheet("movie", _CHOSEN, chosen, "2021-05-04")
        mine = jpeg(size=(60, 90), comment=b"mine")
        (medium.folder / "Autumn Quarry-poster.jpg").write_bytes(mine)
        medium.correct()
        medium.run()
        assert (medium.now / "poster.jpg").read_bytes() != mine

        assert "poster.jpg" in medium.give_back().back

        assert (medium.now / "poster.jpg").read_bytes() == mine
        assert not list(medium.now.glob("*-poster.jpg"))
        assert mine not in medium.kept().values()

    def test_a_png_poster_s_copy_leaves_the_corrected_folder(self, filed: Callable[[str], _Unrecorded]) -> None:
        """Named ``poster.png``, it was neither listed nor moved: Plex went on showing the former film's poster.

        Args:
            filed: What files a medium.
        """
        medium = _accented(filed("movie"), "Winter Harbour")
        mine = jpeg(size=(60, 90), comment=b"mine")
        (medium.folder / "Autumn Qu\u00e9ry-poster.png").write_bytes(mine)
        copy = give_found_poster(medium.folder)
        assert copy is not None and copy.name in medium.listed()

        medium.correct()
        medium.run()

        assert not [one for one in medium.now.iterdir() if one.stem == "poster"]
        assert mine in medium.kept().values()

    def test_plex_is_told_nothing_when_nothing_went_back(self, filed: Callable[[str], _Unrecorded]) -> None:
        """A sheet that stays kept changes no image.

        Args:
            filed: What files a medium.
        """
        medium = filed("movie")
        for one in ("Autumn Quarry-poster.jpg", "fanart.jpg", "Autumn Quarry (2018)-trailer.mp4"):
            (medium.folder / one).unlink()
        medium.correct()
        medium.run()

        assert medium.give_back().back == ()
        assert medium.plex == []

    @pytest.mark.parametrize("kind", ["movie", "tvshow"])
    def test_corrected_back_the_folder_has_everything_again(
        self, filed: Callable[[str], _Unrecorded], kind: str
    ) -> None:
        """A choice made by mistake: the folder is said to be what it was, and takes its files back, sheet included.

        Args:
            filed: What files a medium.
            kind: ``movie`` or ``tvshow``.
        """
        medium = filed(kind)
        before = _content(medium.folder)
        medium.correct()
        assert medium.run() is TunnelRunOutcome.DONE
        corrected = medium.now
        medium.correct(_FORMER, target=IdentityTarget(folder=str(corrected)))
        assert medium.run() is TunnelRunOutcome.DONE

        done = medium.give_back()

        assert done.kept == ()
        assert medium.now == medium.folder
        assert _content(medium.now) == before
        assert medium.quarantine.read(_SYSTEM) == ()
        assert not (medium.disk / KEPT_DIR).exists()

    def test_an_episode_s_image_returns_under_its_number_s_new_spelling(
        self, filed: Callable[[str], _Unrecorded]
    ) -> None:
        """« S01E001 » is « S01E01 »: 52 images came back as strays beside the renamed episodes (2026-12-30).

        Args:
            filed: What files a medium.
        """
        medium = filed("tvshow")
        season = medium.folder / "Saison 01"
        mine = jpeg(size=(90, 60), comment=b"mine")
        for one in list(season.iterdir()):
            one.rename(one.with_name(one.name.replace("S01E01 - Arrivals", "S01E001")))
        (season / "S01E001-thumb.jpg").write_bytes(mine)
        medium.index(medium.folder)
        medium.correct()
        assert medium.run() is TunnelRunOutcome.DONE, medium.journey.block_details
        [video] = (medium.now / "Saison 01").glob("*.mkv")
        assert not video.name.startswith("S01E001"), "the episode bears its new number"

        done = medium.give_back()

        assert f"Saison 01/{video.stem}-thumb.jpg" in done.back
        assert video.with_name(f"{video.stem}-thumb.jpg").read_bytes() == mine
        assert not list((medium.now / "Saison 01").glob("S01E001*"))

    @pytest.mark.parametrize("folder_too", [False, True])
    def test_the_image_of_an_episode_gone_since_stays_kept_and_is_said(
        self, filed: Callable[[str], _Unrecorded], folder_too: bool
    ) -> None:
        """Beside no video, it would be a stray nothing reads: it stays where it is, and the person is told.

        Args:
            filed: What files a medium.
            folder_too: Whether its season's folder went as well.
        """
        medium = filed("tvshow")
        medium.correct()
        assert medium.run() is TunnelRunOutcome.DONE, medium.journey.block_details
        season = medium.now / "Saison 01"
        for one in list(season.iterdir()):
            one.unlink()
        if folder_too:
            season.rmdir()

        done = medium.give_back()

        assert dict(done.kept)["Saison 01/S01E01 - Arrivals-thumb.jpg"] == LeftKept.EPISODE_GONE
        assert "poster.jpg" in done.back
        assert not list(medium.now.glob("Saison 01/*"))
        assert "Saison 01/S01E01 - Arrivals-thumb.jpg" in medium.kept()

    def test_an_episode_s_image_follows_its_video_into_a_season_s_folder_renamed(
        self, filed: Callable[[str], _Unrecorded]
    ) -> None:
        """« Saison 01 » became « Season 1 »: the image came back alone in a folder of the former name.

        Args:
            filed: What files a medium.
        """
        medium = filed("tvshow")
        medium.correct()
        assert medium.run() is TunnelRunOutcome.DONE, medium.journey.block_details
        (medium.now / "Saison 01").rename(medium.now / "Season 1")
        mine = medium.kept()["Saison 01/S01E01 - Arrivals-thumb.jpg"]

        done = medium.give_back()

        assert "Season 1/S01E01 - Arrivals-thumb.jpg" in done.back
        assert (medium.now / "Season 1/S01E01 - Arrivals-thumb.jpg").read_bytes() == mine
        assert not (medium.now / "Saison 01").exists()

    @pytest.mark.parametrize("beside", [("The Bride", "Opening"), ("The Bride",), ("The Bride", "Opening", "Arrivals")])
    def test_a_special_s_image_never_goes_beside_another_of_its_number(
        self, filed: Callable[[str], _Unrecorded], beside: tuple[str, ...]
    ) -> None:
        """It took the first video of its number, whose own image gave way: it returns beside its own words, or stays.

        Args:
            filed: What files a medium.
            beside: The words of the specials of that number the folder holds now.
        """
        medium = filed("tvshow")
        specials = medium.folder / "Saison 00"
        specials.mkdir()
        mine, theirs = (jpeg(size=(90, 60), comment=one) for one in (b"mine", b"theirs"))
        (specials / "S00E02 - Arrivals.mkv").write_bytes(b"special")
        (specials / "S00E02 - Arrivals-thumb.jpg").write_bytes(mine)
        (specials / "S00E02 - Arrivals.nfo").write_text("<episodedetails><title>Arrivals</title></episodedetails>")
        medium.index(medium.folder)
        medium.correct()
        assert medium.run() is TunnelRunOutcome.DONE, medium.journey.block_details
        kept = "Saison 00/S00E02 - Arrivals-thumb.jpg"
        assert medium.kept()[kept] == mine
        now = medium.now / "Saison 00"
        for one in list(now.iterdir()):
            one.unlink()
        for words in beside:
            (now / f"S00E02 - {words}.mkv").write_bytes(words.encode())
            (now / f"S00E02 - {words}-thumb.jpg").write_bytes(theirs)

        done = medium.give_back()

        others = [one for one in beside if one != "Arrivals"]
        assert all((now / f"S00E02 - {one}-thumb.jpg").read_bytes() == theirs for one in others)
        if "Arrivals" in beside:
            assert kept in done.back
            assert (now / "S00E02 - Arrivals-thumb.jpg").read_bytes() == mine
        else:
            assert dict(done.kept)[kept] == LeftKept.EPISODE_UNSURE
            assert medium.kept()[kept] == mine
            assert len(list(now.glob("*-thumb.jpg"))) == len(beside)

    @pytest.mark.parametrize(
        ("kept", "today", "goes_to"),
        [
            ("Show.S01E01.1080p-thumb.jpg", "S01E01 - Arrivals.mkv", "S01E01 - Arrivals-thumb.jpg"),
            ("S01E01 - Arrivals-thumb.jpg", "S01E01-E02 - Arrivals.mkv", "S01E01 - Arrivals-thumb.jpg"),
            ("S01E02 - Second-thumb.jpg", "S01E01-E03 - Arrivals.mkv", "S01E02 - Second-thumb.jpg"),
            ("S01E01 - Arrivals-thumb.jpg", "Trailers/S01E01 - Arrivals-trailer.mkv", None),
            ("S01E01 - Arrivals-thumb.jpg", "Saison 01/S01E01 - Arrivals-trailer.mkv", None),
            ("Show.1080p-thumb.jpg", "S01E01 - Arrivals.mkv", "Show.1080p-thumb.jpg"),
        ],
        ids=["a-release-name", "a-double", "in-a-span", "a-trailer-folder", "a-trailer", "no-number"],
    )
    def test_an_episode_is_said_gone_only_when_no_video_holds_it(
        self, tmp_path: Path, kept: str, today: str, goes_to: str | None
    ) -> None:
        """A release's name, and an episode a video of several holds, were said gone; a trailer is no episode.

        Args:
            tmp_path: The test's directory.
            kept: The kept file's name.
            today: The one video of the show.
            goes_to: The name it returns under, ``None`` for an episode gone.
        """
        video = tmp_path / (today if "/" in today else f"Saison 01/{today}")
        video.parent.mkdir()
        video.write_bytes(b"video")
        videos, name = former_files._episode_videos(tmp_path), f"Saison 01/{kept}"

        assert former_files._episode_gone(name, videos) is (goes_to is None)
        if goes_to is not None:
            place = former_files._video_today(former_files.PurePosixPath(name), videos)
            found = name if place is None else f"Saison 01/{place.stem}-thumb.jpg"
            assert found == f"Saison 01/{goes_to}"

    def test_what_a_person_put_since_is_kept_in_exchange(self, filed: Callable[[str], _Unrecorded]) -> None:
        """A name a person's own file bears by now: the two change places, and neither is lost.

        Args:
            filed: What files a medium.
        """
        medium = filed("movie")
        medium.correct()
        medium.run()
        (medium.now / "Winter Harbour-poster.jpg").write_bytes(b"chosen since")

        medium.give_back()

        assert b"chosen since" in medium.kept().values()

    def test_the_journal_names_the_medium_and_what_became_of_each_file(
        self, filed: Callable[[str], _Unrecorded]
    ) -> None:
        """Kept apart, given back, exchanged, deleted: the replay of 2026-12-29 read « .replaced » and a key.

        Args:
            filed: What files a medium.
        """
        medium = filed("movie")
        medium.correct()
        medium.run()
        (medium.now / "Winter Harbour-poster.jpg").write_bytes(b"chosen since")
        medium.give_back()
        [entry] = medium.quarantine.read(_SYSTEM)
        medium.quarantine.delete(_SYSTEM, entry.id, seen=entry.state)

        _total, lines = read_page(medium.config.app_db_path, limit=100, offset=0)

        said = {(line.kept, line.op, Path(line.path).name) for line in lines if line.kept}
        assert {
            ("kept-apart", "move", "Autumn Quarry.nfo"),
            ("given-back", "move", "Autumn Quarry-poster.jpg"),
            ("exchanged", "delete", "fanart.jpg"),
            ("exchanged", "move", "Winter Harbour-poster.jpg"),
        } <= {(kept and kept[0], op, name) for kept, op, name in said}
        assert ("discarded", "delete") in {(kept and kept[0], op) for kept, op, _name in said}
        # WHAT WAS EXCHANGED IS OF THE FOLDER'S MEDIUM NOW, all the rest of the one it was.
        named = {(kept and kept[0] == "exchanged", kept and kept[1]) for kept, _op, _name in said}
        assert named == {(True, medium.now.name), (False, medium.folder.name)}

    @pytest.mark.parametrize("step", [1, 2, 3])
    def test_an_exchange_cut_short_loses_neither_file(
        self, filed: Callable[[str], _Unrecorded], monkeypatch: pytest.MonkeyPatch, step: int
    ) -> None:
        """Killed before each of its renames: asked again, the exchange ends.

        Args:
            filed: What files a medium.
            monkeypatch: The test's monkeypatch.
            step: The rename it dies at.
        """
        medium = filed("movie")
        medium.correct()
        medium.run()
        (medium.now / "fanart.jpg").write_bytes(b"chosen since")
        former = medium.kept()["fanart.jpg"]
        done = iter(range(step - 1))
        move = former_files._move

        def moved(source: Path, target: Path) -> None:
            """Move until the process dies."""
            if next(done, None) is None:
                _dies()
            move(source, target)

        with monkeypatch.context() as patched:
            patched.setattr(former_files, "_move", moved)
            with pytest.raises(SystemExit):
                medium.give_back()
        assert {b"chosen since", former} <= set(_content(medium.disk).values())

        medium.give_back()

        assert (medium.now / "fanart.jpg").read_bytes() == former
        assert b"chosen since" in medium.kept().values()

    def test_nothing_moves_while_something_works_on_the_folder(self, filed: Callable[[str], _Unrecorded]) -> None:
        """Held, gone, or on a disk that is not there: said, and still kept.

        Args:
            filed: What files a medium.
        """
        medium = filed("movie")
        medium.correct()
        medium.run()
        kept = medium.kept()

        with library_folder_lock(medium.now, medium.config.paths.data_dir, timeout=0):
            with pytest.raises(AppConflict) as held:
                medium.give_back()
        assert held.value.code is RefusalCode.LIBRARY_LOCKED

        away = medium.now.rename(medium.now.with_name("Away"))
        with pytest.raises(AppConflict) as gone:
            medium.give_back()
        assert gone.value.code is RefusalCode.QUARANTINE_FOLDER_GONE
        away.rename(medium.now)

        with pytest.raises(AppNotFound):
            medium.quarantine.give_back(_SYSTEM, "nothing", seen="")
        assert medium.kept() == kept

    def test_a_kept_place_is_deleted_like_the_rest(self, filed: Callable[[str], _Unrecorded]) -> None:
        """The person who wants none of it empties it where the staging's are.

        Args:
            filed: What files a medium.
        """
        medium = filed("movie")
        medium.correct()
        medium.run()
        [entry] = medium.quarantine.read(_SYSTEM)

        medium.quarantine.delete(_SYSTEM, entry.id, seen=entry.state)

        assert medium.kept() == {} and medium.quarantine.read(_SYSTEM) == ()
        assert _ids_said(medium.now) == {str(_CHOSEN)}


class TestRefusedBeforeAnythingMoves:
    """Each obstacle is said, and the disk and the stores are as they were."""

    def _refused(self, medium: _Unrecorded, code: RefusalCode, **asked: Any) -> AppRefusal:
        """Ask a correction that must be refused.

        Args:
            medium: The medium.
            code: Its refusal.
            **asked: What :meth:`_Unrecorded.correct` takes.

        Returns:
            The refusal.
        """
        before, journeys = _content(medium.disk), len(medium.medium.store.tunnels.listed())
        with pytest.raises(AppRefusal) as refused:
            medium.correct(**asked)
        assert refused.value.code is code
        assert _content(medium.disk) == before
        assert len(medium.medium.store.tunnels.listed()) == journeys
        return refused.value

    def test_a_journey_at_work_on_it(self, filed: Callable[[str], _Unrecorded]) -> None:
        """Another correction runs.

        Args:
            filed: What files a medium.
        """
        medium = filed("movie")
        running = Tunnel(
            id=TunnelId("r"), created_at=1, updated_at=1, staging_path=str(medium.folder), filed_path=str(medium.folder)
        )
        running.advance(Rung.SCRAPE, 1)
        running.state = TunnelState.RUNNING
        medium.medium.store.tunnels.save(running)
        self._refused(medium, RefusalCode.DECISION_STARTED)

    def test_a_disk_away(self, filed: Callable[[str], _Unrecorded]) -> None:
        """The disk is not there: the screen says so before the choice too.

        Args:
            filed: What files a medium.
        """
        medium = filed("movie")
        seen = medium.shown().seen
        medium.mounted = False
        assert medium.shown().folders[0].standing is FolderStanding.DISK_AWAY
        refused = self._refused(medium, RefusalCode.LIBRARY_DISK_AWAY, seen=seen)
        assert isinstance(refused, AppUnavailable)

    def test_the_same_id_held_elsewhere(self, filed: Callable[[str], _Unrecorded]) -> None:
        """Another folder is the medium chosen: it is named.

        Args:
            filed: What files a medium.
        """
        medium = filed("movie")
        other = medium.folder.with_name("Harbour in Winter (2021)")
        other.mkdir()
        (other / "Harbour in Winter.mkv").write_bytes(b"\x00" * 2048)
        sheet = (medium.folder / "Autumn Quarry.nfo").read_text().replace(str(_FORMER), str(_CHOSEN))
        (other / "Harbour in Winter.nfo").write_text(sheet)
        medium.index(other)

        refused = self._refused(medium, RefusalCode.LIBRARY_ID_ELSEWHERE)

        assert refused.params["folder"] == other.name

    def test_files_that_changed_since_they_were_shown(self, filed: Callable[[str], _Unrecorded]) -> None:
        """A file put there meanwhile was not confirmed.

        Args:
            filed: What files a medium.
        """
        medium = filed("movie")
        seen = medium.shown().seen
        (medium.folder / "Autumn Quarry-poster.jpg").write_bytes(b"another one")
        self._refused(medium, RefusalCode.LIBRARY_FOLDERS_CHANGED, seen=seen)

    def test_a_name_another_folder_bears(self, filed: Callable[[str], _Unrecorded]) -> None:
        """Known once the provider is read: the journey says it, and the folder is as it was.

        Args:
            filed: What files a medium.
        """
        medium = filed("movie")
        medium.folder.with_name("Winter Harbour (2021)").mkdir()
        before = _content(medium.disk)
        medium.correct()

        assert medium.run() is TunnelRunOutcome.BLOCKED

        assert "library_folder_taken" in str(medium.journey.block_details)
        assert _content(medium.disk) == before and medium.folder.is_dir()

    def test_a_journal_that_does_not_answer(self, filed: Callable[[str], _Unrecorded]) -> None:
        """No file moves that is not journaled.

        Args:
            filed: What files a medium.
        """
        medium = filed("movie")
        medium.correct()
        before = _content(medium.disk)

        medium.medium.journal = RecordingJournal(reachable=False)
        assert medium.run() is TunnelRunOutcome.BLOCKED

        assert _content(medium.disk) == before


@pytest.mark.parametrize("held", ["writer", "folder"])
def test_a_choice_made_while_something_works_waits_its_turn(
    filed: Callable[[str], _Unrecorded], monkeypatch: pytest.MonkeyPatch, held: str
) -> None:
    """A run at work, or a filing in the folder: the choice is taken, and its journey goes behind it (DOIT-4).

    Args:
        filed: What files a medium.
        monkeypatch: The test's monkeypatch.
        held: What is at work.
    """
    medium = filed("movie")
    before = _content(medium.disk)
    monkeypatch.setattr("personalscraper.app.tunnels.kernels.CORRECTION_WAIT_S", 0.0)

    with library_folder_lock(medium.folder, medium.config.paths.data_dir, timeout=0):
        assert medium.correct() == 1
        assert medium.journey.state is TunnelState.QUEUED
        assert medium.run(writing=held == "writer") is TunnelRunOutcome.LOCKED
        assert _content(medium.disk) == before

    assert medium.run() is TunnelRunOutcome.DONE, medium.journey.block_details
    assert _ids_said(medium.now) == {str(_CHOSEN)}


@pytest.mark.parametrize(
    ("ended", "held"),
    [("killed", "former"), ("killed", "new"), ("broken", "former"), ("broken", "new"), ("half-way", "former")],
)
def test_a_folder_takes_its_former_name_back_under_the_library_s_lock(
    filed: Callable[[str], _Unrecorded], monkeypatch: pytest.MonkeyPatch, ended: str, held: str
) -> None:
    """A deletion, or a filing, at work on the folder by either name: the folder keeps the one it has until it ends.

    Args:
        filed: What files a medium.
        monkeypatch: The test's monkeypatch.
        ended: How the correction stopped, its folder renamed and its new sheet not written.
        held: The name the other act holds it by.
    """
    medium = filed("movie")
    renamed = medium.folder.with_name("Winter Harbour (2021)")
    medium.correct()
    monkeypatch.setattr("personalscraper.app.tunnels.kernels.CORRECTION_WAIT_S", 0.0)
    data_dir = medium.config.paths.data_dir
    given = "personalscraper.scraper._film_subtitles.NamesGiven.give_back"  # the scrape's own way back never ran
    if ended == "broken":

        def breaks(*_asked: object, **_options: object) -> None:
            """Fail as nothing foresaw."""
            raise RuntimeError("unforeseen")

        # The correction holds the former name itself until it ends: the other act has the new one.
        with library_folder_lock(renamed, data_dir, timeout=0), monkeypatch.context() as patched:
            patched.setattr(given, lambda _self: None)
            patched.setattr("personalscraper.former_files.FormerAside.carry_out", breaks)
            assert medium.run() is TunnelRunOutcome.BLOCKED
        assert "unforeseen" in json.dumps(medium.journey.block_details)
    else:
        with monkeypatch.context() as patched:
            patched.setattr(given, lambda _self: None)
            patched.setattr("personalscraper.former_files.FormerAside.carry_out", _dies)
            with pytest.raises(SystemExit):
                medium.run()
    if ended == "half-way":
        renamed = renamed.rename(medium.folder.with_name(f"{medium.folder.name}{CASE_RENAME_MARK}"))
    [left] = medium.folder.parent.iterdir()
    assert left == renamed
    before = _content(medium.disk)

    with library_folder_lock(medium.folder if held == "former" else renamed, data_dir, timeout=0):
        assert medium.run() is TunnelRunOutcome.LOCKED
        assert _content(medium.disk) == before

    assert medium.run() is TunnelRunOutcome.DONE, medium.journey.block_details
    assert _ids_said(medium.now) == {str(_CHOSEN)}


def test_a_choice_of_the_decisions_screen_that_showed_no_file_is_refused(
    filed: Callable[[str], _Unrecorded],
) -> None:
    """Whatever screen it comes from, a filed medium's choice says the files it moves.

    Args:
        filed: What files a medium.
    """
    medium = filed("movie")
    opened = medium.decisions.identify_anew(_SYSTEM, medium.folder, "movie", "Autumn Quarry", 2018, ("tmdb", "1"))

    with pytest.raises(AppConflict) as refused:
        medium.decisions.resolve(_SYSTEM, str(opened.decision_id), "tmdb", _CHOSEN)

    assert refused.value.code is RefusalCode.LIBRARY_FOLDERS_CHANGED
    assert medium.correct(target=IdentityTarget(decision=str(opened.decision_id))) == 1
    assert medium.run() is TunnelRunOutcome.DONE
    with closing(sqlite3.connect(medium.config.app_db_path)) as conn:
        [(choice,)] = conn.execute("SELECT resolution_json FROM scrape_decision").fetchall()
    assert "former" not in json.loads(choice), "done once: a later rescrape moves nothing"


@pytest.mark.parametrize("answered", [True, False])
def test_providers_not_heard_are_not_providers_with_nothing(
    filed: Callable[[str], _Unrecorded], monkeypatch: pytest.MonkeyPatch, answered: bool
) -> None:
    """What is shown before a choice tells « they have none » from « nobody answered ».

    Args:
        filed: What files a medium.
        monkeypatch: The test's patcher.
        answered: Whether the providers answer.
    """

    def search(*_asked: object) -> list[DecisionCandidate]:
        """Find nothing, or fail."""
        if not answered:
            raise ProviderSearchError("down")
        return []

    medium = filed("movie")
    monkeypatch.setattr(medium.decisions, "_search", search)

    shown = medium.identities.read(_SYSTEM, medium.target, search=True)

    assert (shown.candidates, shown.answered) == ((), answered)


@pytest.mark.parametrize(
    ("name", "sheet", "after"),
    [
        ("S00E01 - Wrong Special", "Wrong Special", "S00E01 - Right Special"),
        ("S00E01 - Opening", None, "S00E01 - Opening"),
        ("S00E01 - Opening", "Wrong Special", "S00E01 - Opening"),
        ("S00E01-E02 - Wrong Special", "Wrong Special", "S00E01-E02 - Right Special"),
    ],
    ids=["named-by-the-application", "no-sheet", "a-sheet-of-another-title", "several-numbers"],
)
def test_a_special_loses_the_wrong_show_s_title_only_when_its_sheet_proves_it(
    filed: Callable[[str], _Unrecorded], monkeypatch: pytest.MonkeyPatch, name: str, sheet: str | None, after: str
) -> None:
    """The application had named it after the wrong show's: corrected, it kept that title as if a person had chosen it.

    Args:
        filed: What files a medium.
        monkeypatch: The test's monkeypatch.
        name: The special's name, without its extension.
        sheet: The title its sheet says; none when it has no sheet.
        after: Its name once its show is corrected.
    """
    medium = filed("tvshow")
    provider = medium.medium.provider
    season_of = provider.get_tv_season

    def season(provider_id: int, number: int, **options: object) -> SeasonDetails:
        """The specials of the right show bear a title of their own."""
        listed = season_of(provider_id, number, **options)
        if number != 0:
            return listed
        return replace(listed, episodes=[replace(listed.episodes[0], title="Right Special")])

    monkeypatch.setattr(provider, "get_tv_season", season)
    specials = medium.folder / "Saison 00"
    specials.mkdir()
    (specials / f"{name}.mkv").write_bytes(b"special" * 1000)
    if sheet is not None:
        said = f'<title>{sheet}</title><uniqueid type="tmdb" default="true">9000010</uniqueid>'
        (specials / f"{name}.nfo").write_text(f"<episodedetails>{said}</episodedetails>")
    medium.index(medium.folder)

    medium.correct()
    assert medium.run() is TunnelRunOutcome.DONE, medium.journey.block_details

    assert [one.name for one in (medium.now / "Saison 00").glob("*.mkv")] == [f"{after}.mkv"]
    assert (medium.now / "Saison 00" / f"{after}.mkv").read_bytes() == b"special" * 1000


@pytest.mark.parametrize("named", ["fanart.jpg", "Autumn Quarry-fanart.jpg"])
@pytest.mark.parametrize("kind", ["movie", "tvshow"])
def test_the_former_medium_s_fanart_is_not_the_new_one_s_background(
    filed: Callable[[str], _Unrecorded], kind: str, named: str
) -> None:
    """A ``fanart`` counts as the background held: the former's was kept, and the new medium's never fetched.

    Args:
        filed: What files a medium.
        kind: ``movie`` or ``tvshow``.
        named: The name of the former's.
    """
    medium = filed(kind)
    former = jpeg(size=(160, 90), comment=b"former")
    for one in medium.folder.glob("*landscape.jpg"):
        one.unlink()
    (medium.folder / named).write_bytes(former)

    medium.correct()
    assert medium.run() is TunnelRunOutcome.DONE, medium.journey.block_details

    assert former in medium.kept().values()
    assert former not in _content(medium.now).values()
    assert [one for one in medium.now.iterdir() if one.name.endswith(("landscape.jpg", "fanart.jpg"))]


@pytest.mark.parametrize("mine", [False, True], ids=["alone", "beside a fanart"])
@pytest.mark.parametrize("kind", ["movie", "tvshow"])
def test_a_former_landscape_goes_and_returns_under_the_name_plex_reads(
    filed: Callable[[str], _Unrecorded], kind: str, mine: bool
) -> None:
    """A medium filed by an earlier version holds one: left there it would pass for the new medium's background.

    Args:
        filed: What files a medium.
        kind: ``movie`` or ``tvshow``.
        mine: Whether a fanart was beside it, which takes back its own name.
    """
    medium = filed(kind)
    name = "Autumn Quarry-landscape.jpg" if kind == "movie" else "landscape.jpg"
    former, fanart = (jpeg(size=(160, 90), comment=one) for one in (b"former", b"mine"))
    (medium.folder / "fanart.jpg").unlink()
    (medium.folder / name).write_bytes(former)
    if mine:
        (medium.folder / "fanart.jpg").write_bytes(fanart)
    medium.correct()
    assert medium.run() is TunnelRunOutcome.DONE, medium.journey.block_details
    assert medium.kept()[name] == former
    assert not {former, fanart} & set(_content(medium.now).values())

    medium.give_back()

    now = _content(medium.now)
    beside = "Winter Harbour-landscape.jpg" if kind == "movie" else "landscape.jpg"
    assert now["fanart.jpg"] == (fanart if mine else former)
    assert now.get(beside) == (former if mine else None)
    assert not {former, fanart} & set(medium.kept().values())


@pytest.mark.parametrize("kind", ["movie", "tvshow"])
def test_a_former_frame_does_not_return_as_the_background_plex_reads(
    filed: Callable[[str], _Unrecorded], kind: str
) -> None:
    """A frame of the video stands in for a background: Plex's own is better, and stays the one shown.

    Args:
        filed: What files a medium.
        kind: ``movie`` or ``tvshow``.
    """
    medium = filed(kind)
    (medium.folder / "fanart.jpg").unlink()
    (medium.folder / ("Autumn Quarry-landscape.jpg" if kind == "movie" else "landscape.jpg")).write_bytes(stand_in())
    medium.correct()
    assert medium.run() is TunnelRunOutcome.DONE, medium.journey.block_details

    medium.give_back()

    now = _content(medium.now)
    assert now["Winter Harbour-landscape.jpg" if kind == "movie" else "landscape.jpg"] == stand_in()
    assert now.get("fanart.jpg") != stand_in()
