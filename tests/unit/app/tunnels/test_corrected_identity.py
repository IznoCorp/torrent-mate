"""A staged medium corrected into another carries one identity, through the real chain and the real stores.

The scrape, the verification and the filing run for real over real folders; only the provider and its images are
invented. The sheet and the artwork of the medium it was first taken for used to stay beside the new ones, and
whatever read « the folder's sheet » took the first in the alphabet: the year typed for the former film dated the new
one, the folder went back to its former name, and the journey, the library and Plex named the former film.
"""

from __future__ import annotations

import itertools
import shutil
import sqlite3
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.metadata._base import EpisodeInfo, SeasonDetails
from personalscraper.api.metadata.registry._errors import UnknownProviderError
from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.blocks import RungBlocked, RungRefused
from personalscraper.app.tunnels.kernels import EngineKernels
from personalscraper.app.tunnels.model import BlockReason, Rung, Tunnel, TunnelId
from personalscraper.app.tunnels.plex import held_keys
from personalscraper.app.tunnels.steps import TunnelRunContext, TunnelRunOutcome, run_tunnel
from personalscraper.app.tunnels.typed_year import correct_year, typed_year, year_details
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.destruction_port import DestructionPort
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.indexer.destructive_journal import AppDestructionJournal
from personalscraper.scraper.decision_writer import DecisionWriter
from personalscraper.written_files import WrittenFiles
from tests._destruction_journal import RecordingJournal
from tests._images import comment_of, jpeg
from tests.dispatch.test_filing_precedence import config, disk

__all__ = ["config", "disk"]

_HASH = "a" * 40
_FORMER, _CHOSEN = 900001, 900002
#: The two titles, in the order that hides the defect and in the one that shows it.
_ORDERS = [("Autumn Quarry", "Winter Harbour"), ("Winter Harbour", "Autumn Quarry"), ("Quarry", "Quarry")]
_ORDER_IDS = ["former-first", "former-last", "same-title"]


class _Provider:
    """TMDB, knowing the media the test invents."""

    provider_name = "tmdb"

    def __init__(self, media: dict[int, dict[str, Any]]) -> None:
        """Know *media*.

        Args:
            media: What it answers, by id.
        """
        self.media = media

    def get_movie(self, provider_id: str) -> dict[str, Any]:
        """A film.

        Args:
            provider_id: Its id.

        Returns:
            Its sheet.
        """
        return dict(self.media[int(provider_id)])

    def get_tv(self, provider_id: int) -> dict[str, Any]:
        """A show.

        Args:
            provider_id: Its id.

        Returns:
            Its sheet.
        """
        return dict(self.media[int(provider_id)])

    def get_tv_season(self, provider_id: int, season: int, **_options: object) -> SeasonDetails:
        """A season of one episode, named the same in every show.

        Args:
            provider_id: The show.
            season: The season.

        Returns:
            Its episodes.
        """
        episode = EpisodeInfo(
            season_number=season,
            episode_number=1,
            title="Arrivals",
            still_url=f"https://image.invalid/{provider_id}-still.jpg",
            external_ids={"tmdb": str(provider_id * 10)},
        )
        return SeasonDetails(provider="tmdb", tv_id=str(provider_id), season_number=season, episodes=[episode])


class _Registry:
    """The provider registry, with one provider."""

    def __init__(self, provider: _Provider) -> None:
        """Hold *provider*.

        Args:
            provider: It.
        """
        self._provider = provider

    def get(self, name: str) -> _Provider:
        """The provider of that name.

        Args:
            name: The name.

        Returns:
            It.

        Raises:
            UnknownProviderError: Another name.
        """
        if name != "tmdb":
            raise UnknownProviderError(name)
        return self._provider

    def chain(self, _capability: object, **_options: object) -> list[_Provider]:
        """The providers in order.

        Returns:
            The one there is.
        """
        return [self._provider]

    def held_off(self, _capability: object) -> list[str]:
        """The providers whose circuit is open.

        Returns:
            None.
        """
        return []


def _sheet(kind: str, provider_id: int, title: str, date: str = "") -> dict[str, Any]:
    """What the provider says of a medium.

    Args:
        kind: ``movie`` or ``tvshow``.
        provider_id: Its id.
        title: Its title.
        date: Its release date; empty where no source dates it.

    Returns:
        Its sheet.
    """
    images = {
        name: [{"file_path": f"/{provider_id}-{name}.jpg", "vote_average": 5.0, "iso_639_1": None}]
        for name in ("posters", "backdrops")
    }
    named = {"title": title, "release_date": date} if kind == "movie" else {"name": title, "first_air_date": date}
    return {
        **named,
        "id": provider_id,
        "overview": f"The story of {provider_id}.",
        "genres": [{"id": 18, "name": "Drama"}],
        "images": images,
        "credits": {"cast": [], "crew": []},
        "external_ids": {},
        "seasons": [{"season_number": 1, "poster_path": f"/{provider_id}-season.jpg"}],
        "origin_country": ["FR"],
        "production_countries": [],
        "production_companies": [],
        "release_dates": {"results": []},
    }


class _Chain:
    """A staged medium, its journey and what a person decides of it, over the real stores."""

    def __init__(self, config: Config, store: AppStore, acquire: ConcreteAcquireStore, kind: str) -> None:
        """Stage a release and open its journey.

        Args:
            config: The config.
            store: ``app.db``.
            acquire: ``acquire.db``.
            kind: ``movie`` or ``tvshow``.
        """
        self.config, self.store, self.acquire, self.kind = config, store, acquire, kind
        self.provider = _Provider({})
        self.decisions = DecisionWriter(config.app_db_path)
        self.journal: DestructionPort = AppDestructionJournal(config.app_db_path)
        self._clock = itertools.count(1000).__next__
        movie = kind == "movie"
        folder = config.paths.staging_dir / ("001-MOVIES" if movie else "002-TVSHOWS") / "Working Title"
        folder.mkdir(parents=True)
        release = "Working.Title.1080p.WEB-GRP" if movie else "Working.Title.S01E01.1080p.WEB-GRP"
        (folder / f"{release}.mkv").write_bytes(b"\x00" * 1024)
        tunnel = Tunnel(id=TunnelId("a"), created_at=900, updated_at=900)
        tunnel.info_hash, tunnel.release_name, tunnel.chosen_at = _HASH, release, 100
        tunnel.advance(Rung.CLEAN, 950)
        tunnel.staging_path = str(folder)
        tunnel.pass_rung(951)
        store.tunnels.save(tunnel)
        acquire.provenance.upsert_grab(
            _HASH, followed_id=None, media_ref=MediaRef(tmdb_id=_FORMER), kind="movie", grabbed_at=7
        )
        acquire.provenance.set_ingest(_HASH, ingest_path=str(folder), ingested_at=8)

    @property
    def tunnel(self) -> Tunnel:
        """The journey, as the store holds it."""
        tunnel = self.store.tunnels.get(TunnelId("a"))
        assert tunnel is not None
        return tunnel

    @property
    def folder(self) -> Path:
        """Where the medium is: filed, or staged."""
        tunnel = self.tunnel
        where = tunnel.filed_path or tunnel.staging_path
        assert where is not None
        return Path(where)

    @property
    def known_as(self) -> int | None:
        """The medium its torrent's provenance gives the staged folder."""
        ref = self.acquire.provenance.path_ref_index().get(str(self.folder))
        return None if ref is None else ref.tmdb_id

    def identify(self, provider_id: int, title: str, date: str = "") -> None:
        """A person says which medium the folder is, first or again (« Corriger »).

        Args:
            provider_id: The medium.
            title: Its title.
            date: Its release date; empty for none.
        """
        self.provider.media[provider_id] = _sheet(self.kind, provider_id, title, date)
        folder = self.folder
        decision = self.decisions.upsert(folder, self.kind, folder.name, None, "mid_band", "[]", None)
        assert decision is not None
        if self.decisions.reopen(decision, "[]"):  # settled already: it is corrected
            tunnel = self.tunnel
            tunnel.rewind_to_identity(self._clock())
            self.store.tunnels.save(tunnel)
            self.resume()
        assert self.decisions.resolve(decision, "tmdb", provider_id)

    def resume(self, **details: object) -> None:
        """Send the journey on from what blocks it.

        Args:
            **details: What the block it leaves keeps.
        """
        tunnel = self.tunnel
        tunnel.block_details = {**tunnel.block_details, **cast(Any, details)}
        tunnel.resume(self._clock())
        self.store.tunnels.save(tunnel)

    def identify_filed(self, provider_id: int, title: str, date: str) -> None:
        """A person says the filed medium is another: its decision, moved to its library folder, is settled again.

        Args:
            provider_id: The medium.
            title: Its title.
            date: Its release date.
        """
        self.provider.media[provider_id] = _sheet(self.kind, provider_id, title, date)
        decision = self.decisions.upsert(self.folder, self.kind, self.folder.name, None, "mid_band", "[]", None)
        assert decision is not None and self.decisions.resolve(decision, "tmdb", provider_id)

    def kernels(self) -> EngineKernels:
        """The engine over the real stores and the invented provider.

        Returns:
            Its kernels.
        """
        return EngineKernels(
            config=self.config,
            settings=Settings(),
            event_bus=EventBus(),
            registry=cast(Any, _Registry(self.provider)),
            torrent_client=None,
            acquire=cast(Any, SimpleNamespace(store=self.acquire, delete_authority=None)),
            destruction=self.journal,
            decisions=self.decisions,
            filings=self.store.tunnels,
        )

    def climb(self, *, stopped: bool = False) -> TunnelRunOutcome:
        """Run the journey through the scrape, the clean-up, the enforcement, the verification and the filing.

        Args:
            stopped: Whether the filing has no room for it.

        Returns:
            How the run ended.
        """
        kernels = self.kernels()

        def held(_tunnel: Tunnel, _medium: Path | None) -> Path | None:
            """Stop the journey there, as a full library does."""
            raise RungBlocked(BlockReason.LIBRARY_FULL, {}, "held")

        rungs = {
            Rung.CLEAN: kernels.clean,
            Rung.SCRAPE: kernels.scrape,
            Rung.CLEANUP: kernels.cleanup,
            Rung.ENFORCE: kernels.enforce,
            Rung.VERIFY: kernels.verify,
            Rung.DISPATCH: held if stopped else kernels.dispatch,
        }
        context = TunnelRunContext(
            tunnels=self.store.tunnels,
            kernels=rungs,
            data_dir=self.config.paths.data_dir,
            event_bus=EventBus(),
            clock=self._clock,
            writer_running=lambda: False,
        )
        return run_tunnel(TunnelId("a"), context)

    def type_year(self, year: int) -> None:
        """A person types the year of the film the verification refused.

        Args:
            year: The year.
        """
        assert self.tunnel.block_reason is BlockReason.STEP_ERROR
        self.resume(**year_details(self.tunnel, year))


@pytest.fixture
def chain(
    config: Config, disk: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Callable[[str], _Chain]]:
    """What stages a medium of a kind, the network and the library's maintenance left out.

    Args:
        config: The config.
        disk: The library's disk.
        tmp_path: The test's directory.
        monkeypatch: The test's monkeypatch.

    Yields:
        It.
    """
    config = config.model_copy(update={"acquire": AcquireConfig(db_path=tmp_path / "acquire.db")})
    monkeypatch.setattr(
        "personalscraper.dispatch.post_maintenance.maybe_run_post_dispatch_maintenance", lambda *_a, **_k: None
    )
    monkeypatch.setattr("personalscraper.app.jobs.catalogue.fill_after_dispatch", lambda *_a, **_k: None)
    monkeypatch.setattr("personalscraper.scraper.scraper.extract_stream_info", lambda *_a, **_k: None)
    monkeypatch.setattr(
        "requests.Session.get",
        lambda _self, url, **_k: SimpleNamespace(content=_image_of(url), raise_for_status=lambda: None),
    )
    store, acquire = AppStore(config.app_db_path), build_acquire_store(config.acquire)
    try:
        yield lambda kind: _Chain(config, store, acquire, kind)
    finally:
        acquire.close()
        store.close()


def _ids_said(folder: Path) -> set[str]:
    """The TMDB ids the sheets at a folder's root name.

    Args:
        folder: The folder.

    Returns:
        Them.
    """
    return {uid.text or "" for nfo in folder.glob("*.nfo") for uid in ET.parse(nfo).getroot().iter("uniqueid")}


def _image_of(url: str) -> bytes:
    """An image that says the address it came from, of its place's shape.

    Args:
        url: The address.

    Returns:
        Its bytes.
    """
    size = (60, 90) if url.endswith(("-posters.jpg", "-season.jpg")) else (160, 90)
    return jpeg(size=size, comment=url.encode())


def _drawn_for(folder: Path) -> set[str]:
    """The media the images of a folder were fetched for.

    Args:
        folder: The folder.

    Returns:
        Their ids.
    """
    comments = [comment_of(image.read_bytes()).decode() for image in folder.rglob("*.jpg")]
    return {url.rsplit("/", 1)[1].split("-")[0] for url in comments}


@pytest.mark.parametrize(("former", "chosen"), _ORDERS, ids=_ORDER_IDS)
@pytest.mark.parametrize("dated", [False, True], ids=["undated", "dated"])
def test_a_film_corrected_after_its_year_was_typed_is_the_film_chosen_everywhere(
    chain: Callable[[str], _Chain], former: str, chosen: str, dated: bool
) -> None:
    """The year typed for the former film dates no other, and nothing of the former one is filed.

    Args:
        chain: What stages the film.
        former: The title it was first taken for.
        chosen: The title of the film it is.
        dated: Whether a source dates that film.
    """
    film = chain("movie")
    film.identify(_FORMER, former)
    assert film.climb() is TunnelRunOutcome.BLOCKED
    film.type_year(2018)
    film.climb(stopped=True)
    assert film.folder.name == f"{former} (2018)"

    film.identify(_CHOSEN, chosen, "2021-05-04" if dated else "")
    outcome = film.climb()

    assert film.tunnel.media_key == f"tmdb:{_CHOSEN}"
    assert _ids_said(film.folder) == {str(_CHOSEN)}
    assert _drawn_for(film.folder) == {str(_CHOSEN)}
    if not dated:  # it asks its own year
        assert film.known_as == _CHOSEN
        assert outcome is TunnelRunOutcome.BLOCKED
        assert film.folder.name == chosen
        film.type_year(1999)
        outcome = film.climb()
    assert outcome is TunnelRunOutcome.DONE, film.tunnel.block_details
    assert film.folder.name == f"{chosen} ({2021 if dated else 1999})"
    assert held_keys(film.folder) == {f"tmdb:{_CHOSEN}"}
    assert _ids_said(film.folder) == {str(_CHOSEN)}


@pytest.mark.parametrize(("former", "chosen"), _ORDERS, ids=_ORDER_IDS)
@pytest.mark.parametrize("verified", [True, False], ids=["dated-again", "not-yet"])
def test_a_film_whose_typed_year_was_corrected_then_its_identity_is_the_film_chosen_everywhere(
    chain: Callable[[str], _Chain], former: str, chosen: str, verified: bool
) -> None:
    """The year corrected is written in the former film's sheet, which goes with it; neither year dates the new one.

    Args:
        chain: What stages the film.
        former: The title it was first taken for.
        chosen: The title of the film it is.
        verified: Whether the film was dated again before its identity was corrected.
    """
    film = chain("movie")
    film.identify(_FORMER, former)
    film.climb()
    film.type_year(2091)
    film.climb(stopped=True)
    tunnel = film.tunnel
    correct_year(tunnel, 2018, film._clock())
    film.store.tunnels.save(tunnel)
    if verified:
        film.climb(stopped=True)
        assert film.folder.name == f"{former} (2018)"

    film.identify(_CHOSEN, chosen)
    assert film.climb() is TunnelRunOutcome.BLOCKED, "it asks its own year"

    assert film.tunnel.media_key == f"tmdb:{_CHOSEN}"
    assert typed_year(film.tunnel) is None
    assert film.folder.name == chosen
    assert (_ids_said(film.folder), _drawn_for(film.folder)) == ({str(_CHOSEN)}, {str(_CHOSEN)})
    film.type_year(1998)
    film.climb(stopped=True)
    tunnel = film.tunnel
    correct_year(tunnel, 1999, film._clock())
    film.store.tunnels.save(tunnel)
    assert film.climb() is TunnelRunOutcome.DONE, film.tunnel.block_details
    assert film.folder.name == f"{chosen} (1999)"
    [sheet] = film.folder.glob("*.nfo")
    assert ET.parse(sheet).getroot().findtext("year") == "1999"
    assert _ids_said(film.folder) == {str(_CHOSEN)}


@pytest.mark.parametrize(("former", "chosen"), _ORDERS, ids=_ORDER_IDS)
def test_a_show_corrected_is_the_show_chosen_everywhere(
    chain: Callable[[str], _Chain], former: str, chosen: str
) -> None:
    """Its images have fixed names, and its episodes the same: the former ones are replaced, never kept.

    Args:
        chain: What stages the show.
        former: The title it was first taken for.
        chosen: The title of the show it is.
    """
    show = chain("tvshow")
    show.identify(_FORMER, former, "2018-01-01")
    show.climb(stopped=True)

    show.identify(_CHOSEN, chosen, "2021-05-04")
    show.climb(stopped=True)

    assert show.known_as == _CHOSEN
    show.resume()
    outcome = show.climb()

    assert outcome is TunnelRunOutcome.DONE, show.tunnel.block_details
    assert show.tunnel.media_key == f"tmdb:{_CHOSEN}"
    assert show.folder.name == f"{chosen} (2021)"
    assert _ids_said(show.folder) == {str(_CHOSEN)}
    assert _drawn_for(show.folder) == {str(_CHOSEN)}
    [episode] = (show.folder / "Saison 01").glob("*.nfo")
    assert ET.parse(episode).getroot().findtext("uniqueid") == str(_CHOSEN * 10)


def _identified(chain: Callable[[str], _Chain], kind: str = "movie") -> _Chain:
    """A medium first taken for « Autumn Quarry », held before its filing.

    Args:
        chain: What stages it.
        kind: ``movie`` or ``tvshow``.

    Returns:
        It.
    """
    medium = chain(kind)
    medium.identify(_FORMER, "Autumn Quarry", "2018-01-01")
    medium.climb(stopped=True)
    return medium


def test_what_a_person_put_or_edited_is_kept(chain: Callable[[str], _Chain]) -> None:
    """A person's file bears the very names the application gives its own: its content says whose it is.

    Args:
        chain: What stages the film.

    Design: docs/reference/scraping.md#corrected-identity
    Contract: Only what the application is proved to have written for the former medium is removed.
    """
    film = _identified(chain)
    sheet = film.folder / "Autumn Quarry.nfo"
    sheet.write_text(sheet.read_text().replace("The story of", "What I thought of"))
    kept = {"Autumn Quarry-poster.jpg": jpeg(), "notes.nfo": b"my notes", "behind.jpg": b"my picture"}
    for name, content in kept.items():
        (film.folder / name).write_bytes(content)
    (film.folder / "Extras").mkdir()
    shutil.copy(film.folder / "fanart.jpg", film.folder / "Extras" / "kept.jpg")

    film.identify(_CHOSEN, "Winter Harbour", "2021-05-04")
    kernels = film.kernels()
    tunnel = film.tunnel
    tunnel.staging_path = str(kernels.scrape(tunnel, film.folder))

    after = Path(tunnel.staging_path)
    assert {name: (after / name).read_bytes() for name in kept} == kept
    assert "What I thought of" in (after / "Autumn Quarry.nfo").read_text()
    assert (after / "Extras" / "kept.jpg").exists()
    assert not (after / "Autumn Quarry-landscape.jpg").exists()
    # The former film's sheet a person edited stays, and names nothing any more.
    assert tunnel.media_key == f"tmdb:{_CHOSEN}"
    assert held_keys(after) == {f"tmdb:{_CHOSEN}"}


def test_the_video_is_never_taken_for_a_file_of_the_former_film(chain: Callable[[str], _Chain]) -> None:
    """Even were its content on the record: only a sheet, an image, a hint or a trailer is looked at.

    Args:
        chain: What stages the film.
    """
    film = _identified(chain)
    [video] = film.folder.glob("*.mkv")
    WrittenFiles(film.config.app_db_path).note(video)

    film.identify(_CHOSEN, "Winter Harbour", "2021-05-04")
    film.climb(stopped=True)

    assert (film.folder / "Winter Harbour.mkv").stat().st_size == 1024


def test_each_removal_is_journaled_and_none_is_made_without_its_journal(chain: Callable[[str], _Chain]) -> None:
    """The scrape is refused, the new sheet in place; relaunched with a journal that answers, it ends its work.

    Args:
        chain: What stages the film.
    """
    film = _identified(chain)
    film.identify(_CHOSEN, "Winter Harbour", "2021-05-04")
    film.journal = RecordingJournal(reachable=False)

    assert film.climb(stopped=True) is TunnelRunOutcome.BLOCKED
    assert film.tunnel.rung is Rung.SCRAPE
    assert (film.folder / "Autumn Quarry-poster.jpg").exists()

    film.journal = journal = RecordingJournal()
    film.resume()
    film.climb(stopped=True)

    assert _ids_said(film.folder) == _drawn_for(film.folder) == {str(_CHOSEN)}
    removed = {Path(str(row["path"])).name for row in journal.rows if "written for" in str(row["detail"])}
    assert removed == {"Autumn Quarry.nfo", "Autumn Quarry-poster.jpg", "fanart.jpg"}


@pytest.mark.parametrize("kind", ["movie", "tvshow"])
def test_the_trailer_fetched_for_the_former_medium_goes_with_it(chain: Callable[[str], _Chain], kind: str) -> None:
    """A trailer the application fetched is the former medium's; one a person put there stays.

    Args:
        chain: What stages the medium.
        kind: ``movie`` or ``tvshow``.
    """
    medium = _identified(chain, kind)
    folder = medium.folder
    fetched = folder / f"{folder.name}-trailer.mp4" if kind == "movie" else folder / "Trailers" / f"{folder.name}.mp4"
    fetched.parent.mkdir(exist_ok=True)
    fetched.write_bytes(b"fetched")
    WrittenFiles(medium.config.app_db_path).note(fetched)
    mine = fetched.with_name("mine-trailer.mkv")
    mine.write_bytes(b"mine")

    medium.identify(_CHOSEN, "Winter Harbour", "2021-05-04")
    medium.climb(stopped=True)

    after = medium.folder / mine.parent.relative_to(folder)
    assert [one.name for one in after.glob("*railer*.m*")] == ["mine-trailer.mkv"]


def test_a_film_corrected_once_filed_is_the_film_chosen_in_the_library(chain: Callable[[str], _Chain]) -> None:
    """« Corriger » on a filed film scrapes its library folder in place: the same holds there, its index included.

    Args:
        chain: What stages the film.
    """
    film = _identified(chain)
    film.resume()
    assert film.climb() is TunnelRunOutcome.DONE
    former = film.folder
    film.identify_filed(_CHOSEN, "Winter Harbour", "2021-05-04")

    tunnel = film.tunnel
    after = film.kernels().scrape(tunnel, former)

    assert after == former.with_name("Winter Harbour (2021)") and not former.exists()
    assert tunnel.media_key == f"tmdb:{_CHOSEN}"
    assert _ids_said(after) == _drawn_for(after) == {str(_CHOSEN)}
    assert held_keys(after) == {f"tmdb:{_CHOSEN}"}
    index = film.config.indexer.db_path
    assert index is not None
    with closing(sqlite3.connect(index)) as conn:
        [(named,)] = conn.execute(
            "SELECT i.external_ids_json FROM media_item i JOIN item_attribute a ON a.item_id = i.id "
            "WHERE a.key = 'dispatch_path' AND a.value = ?",
            (str(after),),
        ).fetchall()
    assert str(_CHOSEN) in named


def test_plex_s_hint_that_could_not_be_rewritten_is_the_former_medium_s(
    chain: Callable[[str], _Chain], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hint left as it was says the former medium: it goes with it, and is never taken for the new one's.

    Args:
        chain: What stages the medium.
        monkeypatch: The test's monkeypatch.
    """
    film = _identified(chain)
    hint = film.folder / ".plexmatch"
    assert str(_FORMER) in hint.read_text()
    write = Path.write_text

    def refused(self: Path, *args: Any, **options: Any) -> int:
        """Refuse Plex's hint alone."""
        if self.name == ".plexmatch":
            raise OSError("no")
        return write(self, *args, **options)

    film.identify(_CHOSEN, "Winter Harbour", "2021-05-04")
    with monkeypatch.context() as patched:
        patched.setattr(Path, "write_text", refused)
        film.climb(stopped=True)

    assert film.tunnel.media_key == f"tmdb:{_CHOSEN}"
    assert not (film.folder / ".plexmatch").exists()


def _blinded(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the record of what the application wrote unreadable.

    Args:
        monkeypatch: The test's monkeypatch.
    """

    def unread(_path: Path) -> sqlite3.Connection:
        """Answer nothing."""
        raise sqlite3.OperationalError("unable to open database file")

    monkeypatch.setattr("personalscraper.written_files.connect_for_write", unread)


def test_a_record_that_cannot_be_read_is_not_nothing_to_remove(
    chain: Callable[[str], _Chain], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The scrape stops, everything in place; relaunched once the record answers, it ends its work.

    Args:
        chain: What stages the film.
        monkeypatch: The test's monkeypatch.
    """
    film = _identified(chain)
    film.identify(_CHOSEN, "Winter Harbour", "2021-05-04")
    with monkeypatch.context() as patched:
        _blinded(patched)
        assert film.climb(stopped=True) is TunnelRunOutcome.BLOCKED

    assert film.tunnel.rung is Rung.SCRAPE
    assert (film.folder / "Autumn Quarry-poster.jpg").exists()
    film.resume()
    film.climb(stopped=True)
    assert _ids_said(film.folder) == _drawn_for(film.folder) == {str(_CHOSEN)}


def test_a_filed_medium_renamed_by_a_scrape_that_fails_after_is_found_again(
    chain: Callable[[str], _Chain], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its folder bears the new name already: the journey and the index follow, and the relaunch ends the removal.

    Args:
        chain: What stages the film.
        monkeypatch: The test's monkeypatch.
    """
    film = _identified(chain)
    film.resume()
    assert film.climb() is TunnelRunOutcome.DONE
    former = film.folder
    film.identify_filed(_CHOSEN, "Winter Harbour", "2021-05-04")
    tunnel = film.tunnel

    def unread(*_asked: object) -> None:
        """Fail once the new sheet is written: read before it, the record stops the scrape with nothing renamed."""
        raise OSError("unable to open database file")

    with monkeypatch.context() as patched:
        patched.setattr("personalscraper.written_files.WrittenFiles.remove_former", unread)
        with pytest.raises(RungRefused):
            film.kernels().scrape(tunnel, former)

    renamed = former.with_name("Winter Harbour (2021)")
    assert tunnel.filed_path == str(renamed) and renamed.is_dir()
    assert _drawn_for(renamed) == {str(_FORMER)}
    index = film.config.indexer.db_path
    assert index is not None
    with closing(sqlite3.connect(index)) as conn:
        placed = [row[0] for row in conn.execute("SELECT value FROM item_attribute WHERE key = 'dispatch_path'")]
    assert str(renamed) in placed

    assert film.kernels().scrape(tunnel, renamed) == renamed
    assert _ids_said(renamed) == _drawn_for(renamed) == {str(_CHOSEN)}


@pytest.mark.parametrize("kind", ["movie", "tvshow"])
def test_the_category_the_former_medium_s_sheet_says_is_not_the_new_one_s(
    chain: Callable[[str], _Chain], monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """A category is kept through a rescrape by the sheet; the sheet of another medium has no say in this one's.

    Args:
        chain: What stages the medium.
        monkeypatch: The test's monkeypatch.
        kind: ``movie`` or ``tvshow``.
    """
    from personalscraper.scraper.classifier import ClassifierMixin

    asked: list[Path | None] = []
    classify = ClassifierMixin._classify_item

    def spied(self: Any, **options: Any) -> Any:
        """Note the sheet given."""
        asked.append(options["nfo_path"])
        return classify(self, **options)

    monkeypatch.setattr(ClassifierMixin, "_classify_item", spied)
    # One title: the sheet bears the same name for both media.
    medium = chain(kind)
    medium.identify(_FORMER, "Quarry", "2018-01-01")
    medium.climb(stopped=True)
    asked.clear()
    medium.identify(_CHOSEN, "Quarry", "2018-01-01")
    medium.climb(stopped=True)

    assert asked[0] is None
