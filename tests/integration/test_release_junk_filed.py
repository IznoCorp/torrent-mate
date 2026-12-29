"""What a real download carries beside its video never reaches the library; what a person put there does.

The chain itself, from the torrent to the disk: the ingest, the sort, the clean, the cleanup, the verify and the
dispatch are the engine's own, over real files, a real ``app.db`` and a real disk folder. The torrent client is faked,
and the scrape is played by what it leaves: the medium's folder and
video renamed, its sheet and its two images.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.app_store import connect_for_write
from personalscraper.core.event_bus import EventBus
from personalscraper.dispatch.run import dispatch_one
from personalscraper.indexer.destructive_journal import AppDestructionJournal
from personalscraper.ingest.ingest import IngestContext, ingest_one
from personalscraper.ingest.outcome import OutcomeKind
from personalscraper.ingest.tracker import IngestTracker
from personalscraper.process.run import clean_item, cleanup_item
from personalscraper.sorter.run import media_root_for, sort_one
from personalscraper.verify.run import verify_one
from personalscraper.written_files import WrittenFiles
from tests._images import jpeg
from tests.fixtures.config import CANONICAL_STAGING_DIRS

pytestmark = pytest.mark.skipif(shutil.which("rsync") is None, reason="the dispatch copies with rsync")

FILM = "Movie.Alpha.2024.1080p.BluRay.x264-GROUP"
SHOW = "Show.Beta.S01E01.1080p.WEB.x264-GROUP"
RELEASE_COVER = jpeg(size=(600, 900))

#: What the release holds beside its video and its subtitle, as seen in downloads.
JUNK = {
    "cover.jpg": RELEASE_COVER,
    "poster.jpg": jpeg(size=(601, 901)),
    "folder.jpg": jpeg(size=(602, 902)),
    "readme.txt": b"thanks for seeding",
    "Site.url": b"[InternetShortcut]\r\nURL=https://example.org",
    "GROUP.nfo": b"General / Matroska / 1080p",
    "sums.sfv": b"video.mkv 00000000",
    "Screens/screenshot-01.png": b"one",
    "Screens/screenshot-02.png": b"two",
    "Sample/clip.mkv": b"a short clip",
    "Proof/proof.jpg": b"proof",
}


@pytest.fixture
def config(tmp_path: Path) -> Config:
    """A config whose roots, disk and databases are under ``tmp_path``.

    Args:
        tmp_path: The test's directory.

    Returns:
        The config.
    """
    made = Config.model_validate(
        {
            "paths": {
                "torrent_complete_dir": str(tmp_path / "torrents"),
                "staging_dir": str(tmp_path / "staging"),
                "data_dir": str(tmp_path / ".data"),
            },
            "disks": [{"id": "disk_a", "path": str(tmp_path / "disk_a"), "categories": ["movies", "tv_shows"]}],
            "staging_dirs": [one.model_dump() for one in CANONICAL_STAGING_DIRS],
            "indexer": {"db_path": str(tmp_path / ".data" / "library.db")},
            "thresholds": {"min_free_space_staging_gb": 0, "min_free_space_disk_gb": 0.0},
        }
    )
    made.app_db_path.parent.mkdir(parents=True, exist_ok=True)
    connect_for_write(made.app_db_path).close()
    (tmp_path / "disk_a").mkdir()
    (made.paths.staging_dir / "097-TEMP").mkdir(parents=True)
    return made


def _write(root: Path, files: dict[str, bytes]) -> None:
    """Write files below a folder.

    Args:
        root: The folder.
        files: Each file's path below it, and its content.
    """
    for name, content in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(content)


def _download(config: Config, name: str, files: dict[str, bytes], *, seeds: bool) -> Path:
    """Have the ingest take a finished torrent.

    Args:
        config: The test's config.
        name: The release's name.
        files: What it holds.
        seeds: Whether it still seeds (the ingest copies it), or not (it moves it).

    Returns:
        The staged release, in the ingest's folder.
    """
    source = config.paths.torrent_complete_dir / name
    _write(source, files)
    torrent = MagicMock(ratio=2.0, tags=[])
    torrent.name, torrent.hash = name, "a" * 40
    client = MagicMock()
    client.get_content_path.return_value = source
    client.is_seeding.return_value = seeds
    ingest_dir = config.paths.staging_dir / "097-TEMP"
    outcome = ingest_one(
        torrent,
        IngestContext(
            config=config,
            client=client,
            tracker=IngestTracker(config.paths.data_dir / "ingested_torrents.json"),
            event_bus=EventBus(),
            scope=None,
            ingest_dir=ingest_dir,
            staging_dir=config.paths.staging_dir,
        ),
    )
    assert outcome.kind is OutcomeKind.TRANSFERRED
    return ingest_dir / name


def _sorted(config: Config, staged: Path) -> Path:
    """Sort a staged release.

    Args:
        config: The test's config.
        staged: The release.

    Returns:
        The medium's folder.
    """
    journal = AppDestructionJournal(config.app_db_path)
    placed = sort_one(staged, config, event_bus=EventBus(), destruction=journal)
    assert placed.status == "moved"
    return media_root_for(placed.destination, config.paths.staging_dir)


def _filed(config: Config, folder: Path, written: dict[str, bytes], title: str, video: str) -> set[str]:
    """Take a sorted medium from the clean to the disk.

    Args:
        config: The test's config.
        folder: The medium's folder.
        written: What the scrape writes in it.
        title: The folder's name once scraped.
        video: The video's path below it once scraped, without its extension; its subtitle follows it.

    Returns:
        The files on the disk, by path below the medium's folder.
    """
    bus, journal = EventBus(), AppDestructionJournal(config.app_db_path)
    cleaned = clean_item(folder, config, event_bus=bus, journal=journal).folder
    scraped = cleaned.with_name(title)
    if cleaned != scraped:
        cleaned.rename(scraped)
    release = FILM if list(scraped.rglob(f"{FILM}*")) else SHOW
    for path in [one for one in scraped.rglob(f"{release}*") if one.is_file()]:
        (scraped / video).parent.mkdir(exist_ok=True)
        path.rename(scraped / f"{video}{path.name.removeprefix(release)}")
    _write(scraped, written)
    for name in written:
        WrittenFiles(config.app_db_path).note(scraped / name)
    cleanup_item(scraped, config=config, event_bus=bus, journal=journal)
    verified = verify_one(scraped, Settings(), config, event_bus=bus)
    assert verified.status != "blocked", verified
    result = dispatch_one(verified, Settings(), config, event_bus=bus, disk_lock=True, destruction=journal)
    assert result.action == "moved", result
    assert result.destination is not None
    filed = Path(result.destination)
    assert filed.is_relative_to(config.disks[0].path)
    return {path.relative_to(filed).as_posix() for path in filed.rglob("*") if path.is_file()}


#: What the scrape leaves of the film.
_FILM_SHEET = {
    "Movie Alpha.nfo": b"<movie><title>Movie Alpha</title><year>2024</year>"
    b"<uniqueid type='tmdb'>603</uniqueid></movie>",
    "Movie Alpha-poster.jpg": jpeg(size=(1000, 1500)),
    "Movie Alpha-landscape.jpg": jpeg(size=(1920, 1080)),
}


@pytest.mark.parametrize("seeds", [True, False], ids=["copied while it seeds", "moved"])
def test_a_film_is_filed_with_nothing_its_release_carried_beside(config: Config, seeds: bool) -> None:
    """The cover, the texts, the links, the clip and the screenshots stay out: Plex took the cover for the poster."""
    medium = {f"{FILM}.mkv": b"feature", f"{FILM}.fr.srt": b"1\n00:00:01,000 --> 00:00:02,000\nline"}
    staged = _download(config, FILM, medium | JUNK, seeds=seeds)

    filed = _filed(config, _sorted(config, staged), _FILM_SHEET, "Movie Alpha (2024)", "Movie Alpha")

    assert filed == {"Movie Alpha.mkv", "Movie Alpha.fr.srt"} | set(_FILM_SHEET)


#: What the scrape leaves of the show.
_SHOW_SHEET = {
    "tvshow.nfo": b"<tvshow><title>Show Beta</title><year>2024</year><uniqueid type='tvdb'>7</uniqueid></tvshow>",
    "poster.jpg": jpeg(size=(1000, 1500)),
    "landscape.jpg": jpeg(size=(1920, 1080)),
}


@pytest.mark.parametrize("seeds", [True, False], ids=["copied while it seeds", "moved"])
def test_an_episode_is_filed_with_nothing_its_release_carried_beside(config: Config, seeds: bool) -> None:
    """The release's own ``poster.jpg`` leaves its name to the show's: what is filed is the one the scrape wrote."""
    staged = _download(config, SHOW, {f"{SHOW}.mkv": b"episode"} | JUNK, seeds=seeds)
    folder = _sorted(config, staged)

    filed = _filed(config, folder, _SHOW_SHEET, "Show Beta (2024)", "Saison 01/S01E01 - Pilot")

    assert filed == {"Saison 01/S01E01 - Pilot.mkv"} | set(_SHOW_SHEET)
    (poster,) = config.disks[0].path.rglob("poster.jpg")
    assert poster.read_bytes() == _SHOW_SHEET["poster.jpg"]


def test_what_a_person_drops_is_filed_as_it_is(config: Config) -> None:
    """A folder put in the staging by hand was brought by no release: its cover and its notes are the person's."""
    dropped = config.paths.staging_dir / "097-TEMP" / FILM
    own = {"cover.jpg": RELEASE_COVER, "notes.txt": b"my notes"}
    _write(dropped, {f"{FILM}.mkv": b"feature"} | own)

    filed = _filed(config, _sorted(config, dropped), _FILM_SHEET, "Movie Alpha (2024)", "Movie Alpha")

    assert filed == {"Movie Alpha.mkv"} | set(own) | set(_FILM_SHEET)


def test_a_persons_poster_beside_a_downloads_cover_is_the_one_filed(config: Config) -> None:
    """Of two images in one staged folder, only the release's goes."""
    folder = _sorted(
        config, _download(config, FILM, {f"{FILM}.mkv": b"feature", "cover.jpg": RELEASE_COVER}, seeds=True)
    )
    _write(folder, {"fanart.jpg": jpeg(size=(1280, 720))})

    filed = _filed(config, folder, _FILM_SHEET, "Movie Alpha (2024)", "Movie Alpha")

    assert filed == {"Movie Alpha.mkv", "fanart.jpg"} | set(_FILM_SHEET)
