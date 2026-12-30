"""A medium's images: whole or not written, asked to every provider, taken from the video at last, and said.

The network is never reached: the session and the video's frame are stubbed, the files are real.
"""

from __future__ import annotations

import errno
import subprocess
from collections.abc import Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import requests

from personalscraper.api._contracts import MediaType
from personalscraper.api.metadata._base import ArtworkItem, EpisodeInfo, MediaDetails, SeasonDetails, SeasonInfo
from personalscraper.api.metadata.registry._errors import UnknownProviderError
from personalscraper.conf.models.config import Config
from personalscraper.core import image_file
from personalscraper.core.artwork_naming import artwork_status
from personalscraper.core.event_bus import EventBus
from personalscraper.core.image_file import ImageState, UndecodableImage, fits, image_state, write_image
from personalscraper.lock import FolderBusy
from personalscraper.maintenance import rescraper
from personalscraper.maintenance.rescraper import _detect_needs, _rescrape_item, rescrape_library
from personalscraper.naming_patterns import PATTERNS
from personalscraper.reports.reasons import MissingPart, StepReason, StepReasonCode
from personalscraper.scraper import artwork as artwork_module
from personalscraper.scraper import missing_images
from personalscraper.scraper._shared import ScrapeResult
from personalscraper.scraper._tvdb_convert import fetch_show_data
from personalscraper.scraper._writeback import canonical_details, recover_artwork
from personalscraper.scraper.artwork import ArtworkDownloader
from personalscraper.scraper.episode_manager import match_episode_files
from personalscraper.scraper.lacks import lacks_of_folder
from personalscraper.scraper.nfo_generator import NFOGenerator
from personalscraper.scraper.orchestrator import Scraper
from personalscraper.scraper.tv_service_episodes import _episode_payload
from personalscraper.scraper.tv_service_nfo import TvServiceNfoMixin
from personalscraper.scraper.video_frame import frame_of
from tests._destruction_journal import RecordingJournal
from tests._images import SAMPLES, jpeg, stand_in
from tests.scraper.test_writeback_characterization import _MOVIE_DATA
from tests.scraper.test_writeback_characterization import _SHOW_DATA as SHOW

MOVIE = {**_MOVIE_DATA, "images": {}}
#: The decoder itself, which the tests stub elsewhere.
_REAL_DECODER = image_file._decoded
_MISSING = StepReasonCode.SCRAPE_IMAGE_MISSING
_STAND_IN = StepReasonCode.SCRAPE_IMAGE_STAND_IN
_FILM = {"id": 7, "title": "Film", "external_ids": {"imdb_id": "tt7"}}


class _Web:
    """The images' servers: what each address answers, and what was asked."""

    def __init__(self, answers: dict[str, bytes | Exception]) -> None:
        """Keep the answers.

        Args:
            answers: What an address ending so answers; any other is a 404.
        """
        self.answers = answers
        self.asked: list[str] = []

    def get(self, url: str, timeout: int) -> SimpleNamespace:
        """Answer one address.

        Args:
            url: The address.
            timeout: Ignored.

        Returns:
            The answer.
        """
        self.asked.append(url)
        answer = next((one for end, one in self.answers.items() if url.endswith(end)), None)
        if isinstance(answer, Exception):
            raise answer

        def check() -> None:
            """Refuse an address nobody serves."""
            if answer is None:
                raise requests.exceptions.HTTPError("404")

        return SimpleNamespace(content=answer, raise_for_status=check)


class _Provider:
    """A provider with its images."""

    def __init__(self, name: str, images: list[ArtworkItem] | Exception, movie_id: str | None = None) -> None:
        """Keep what it answers.

        Args:
            name: Its name.
            images: Its images, or what it raises.
            movie_id: The id a film is found under there.
        """
        self.provider_name, self.images, self.movie_id = name, images, movie_id
        self.asked: list[str] = []

    def find_movie_id(self, remote_ids: dict[str, str]) -> str | None:
        """Look a film up.

        Args:
            remote_ids: Its ids.

        Returns:
            Its id here.
        """
        return self.movie_id

    def get_artwork_urls(self, media_id: str, media_type: MediaType) -> list[ArtworkItem]:
        """Answer the images.

        Args:
            media_id: The medium.
            media_type: Its kind.

        Returns:
            Them.
        """
        self.asked.append(media_id)
        if isinstance(self.images, Exception):
            raise self.images
        return self.images


@pytest.fixture(autouse=True)
def _decoder(monkeypatch: pytest.MonkeyPatch) -> None:
    """Have every whole image decode, no cut one, where ``ffmpeg`` is not installed too.

    ``test_image_file.py`` asks the real one.

    Args:
        monkeypatch: Pytest's patcher.
    """
    monkeypatch.setattr("personalscraper.core.image_file._decoded", lambda *asked: asked[2:] != (True,))


@pytest.fixture
def frames(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Stub the frame of a video.

    Args:
        monkeypatch: Pytest's patcher.

    Returns:
        The videos a frame was taken from.
    """
    taken: list[Path] = []

    def frame(video: Path, *, upright: bool) -> bytes:
        """Give a marked frame."""
        taken.append(video)
        return stand_in()

    monkeypatch.setattr(artwork_module, "frame_of", frame)
    return taken


@pytest.fixture
def film(tmp_path: Path) -> Path:
    """A film's folder, with its video.

    Args:
        tmp_path: Pytest's temporary directory.

    Returns:
        It.
    """
    folder = tmp_path / "Film (2020)"
    folder.mkdir()
    (folder / "Film.mkv").write_bytes(b"video")
    return folder


def _downloader(web: _Web, *providers: _Provider) -> ArtworkDownloader:
    """A downloader over a stubbed network.

    Args:
        web: The servers.
        *providers: The settings' providers, in order.

    Returns:
        It.
    """
    registry = MagicMock()
    registry.providers_for.return_value = list(providers)
    downloader = ArtworkDownloader(artwork_language="fr", registry=registry, journal=RecordingJournal())
    downloader._session = web  # type: ignore[assignment]
    return downloader


def _poster(url: str, language: str | None = "fr") -> ArtworkItem:
    """A poster of a provider.

    Args:
        url: Its address.
        language: Its language.

    Returns:
        It.
    """
    return ArtworkItem(url=url, type="poster", language=language)


def _film_poster(downloader: ArtworkDownloader, folder: Path, details: dict[str, Any]) -> list[StepReason]:
    """Put a film's poster in place.

    Args:
        downloader: What does it.
        folder: The film's.
        details: Its details.

    Returns:
        What was said.
    """
    said: list[StepReason] = []
    downloader.download_movie_artwork(details, folder, PATTERNS, reasons=said, only=MissingPart.POSTER)
    return said


# ── written whole or not at all ──────────────────────────────────────────────


@pytest.mark.parametrize("broken", [jpeg()[:-30], b"<html>not found</html>"], ids=["cut-short", "a-page"])
def test_what_does_not_decode_is_never_written(tmp_path: Path, broken: bytes) -> None:
    """A download cut short leaves no file: what was there stays."""
    downloader = _downloader(_Web({"p.jpg": broken}))

    with pytest.raises(UndecodableImage):
        downloader.download_image("https://img.test/p.jpg", tmp_path / "poster.jpg")

    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("held", [jpeg()[:-30], b"", stand_in()], ids=["cut-short", "empty", "of-the-video"])
def test_an_image_that_is_none_is_replaced(tmp_path: Path, held: bytes) -> None:
    """A truncated file, or one that stands in, was kept for ever: a real one takes its place."""
    dest = tmp_path / "poster.jpg"
    dest.write_bytes(held)

    assert _downloader(_Web({"p.jpg": jpeg()})).download_image("https://img.test/p.jpg", dest)

    assert dest.read_bytes() == jpeg()


def test_a_real_image_is_never_replaced(tmp_path: Path) -> None:
    """A poster that decodes stays, and nothing is asked.

    Design: docs/reference/scraping.md#images-where-they-come-from
    Contract: a real image in place is never replaced.
    """
    dest, web = tmp_path / "poster.jpg", _Web({"p.jpg": jpeg(200)})
    dest.write_bytes(jpeg(10))

    assert not _downloader(web).download_image("https://img.test/p.jpg", dest)

    assert (dest.read_bytes(), web.asked) == (jpeg(10), [])


def test_an_image_that_cannot_be_read_is_not_replaced(tmp_path: Path) -> None:
    """A place holding something else than a file says nothing: it is left alone."""
    dest = tmp_path / "poster.jpg"
    dest.mkdir()

    assert image_state(dest) is ImageState.UNREAD
    assert not _downloader(_Web({"p.jpg": jpeg()})).download_image("https://img.test/p.jpg", dest)


def test_a_refused_write_leaves_what_was_there(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The disk fills up while the new image is written beside: the old one is untouched, nothing is left over."""
    dest = tmp_path / "poster.jpg"
    dest.write_bytes(stand_in())

    def full(*_: object, **__: object) -> None:
        """Refuse the rename."""
        raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr("personalscraper.io_utils.os.replace", full)

    with pytest.raises(OSError, match="full"):
        write_image(dest, jpeg())

    assert (dest.read_bytes(), [one.name for one in tmp_path.iterdir()]) == (stand_in(), ["poster.jpg"])


# ── every provider, in the settings' order ───────────────────────────────────


def test_a_film_without_a_poster_at_the_first_provider_asks_the_next(film: Path, frames: list[Path]) -> None:
    """Films never asked TVDB: the film is found there by its other ids, and its poster taken.

    Design: docs/reference/scraping.md#images-where-they-come-from
    Contract: the providers are asked in the settings' order.
    """
    tmdb, tvdb = _Provider("tmdb", []), _Provider("tvdb", [_poster("https://tvdb.test/p.jpg")], movie_id="99")

    said = _film_poster(_downloader(_Web({"tvdb.test/p.jpg": jpeg()}), tmdb, tvdb), film, _FILM)

    assert (said, tmdb.asked, tvdb.asked, frames) == ([], ["7"], ["99"], [])
    assert image_state(film / "Film-poster.jpg") is ImageState.REAL


def test_the_settings_languages_come_before_any_other(film: Path) -> None:
    """A poster in the settings' language at the second provider beats another language's at the first."""
    tmdb = _Provider("tmdb", [_poster("https://tmdb.test/ja.jpg", "ja")])
    tvdb = _Provider("tvdb", [_poster("https://tvdb.test/fr.jpg", "fra")], movie_id="99")
    web = _Web({"ja.jpg": jpeg(), "fr.jpg": jpeg()})

    _film_poster(_downloader(web, tmdb, tvdb), film, _FILM)

    assert web.asked == ["https://tvdb.test/fr.jpg"]


def test_an_address_that_fails_leads_to_the_next(film: Path, frames: list[Path]) -> None:
    """One dead address, one cut short, then a whole image: it is the one filed, and nothing is said."""
    carried = [{"file_path": f"/{name}.jpg", "iso_639_1": "fr", "vote_average": v} for name, v in (("a", 9), ("b", 8))]
    tvdb = _Provider("tvdb", [_poster("https://tvdb.test/c.jpg")], movie_id="99")
    web = _Web({"/b.jpg": jpeg()[:-30], "/c.jpg": jpeg()})

    said = _film_poster(_downloader(web, tvdb), film, {**_FILM, "images": {"posters": carried}})

    assert (said, frames, len(web.asked)) == ([], [], 3)


def test_a_banner_is_no_poster(film: Path, frames: list[Path]) -> None:
    """A provider lists a 758 by 140 banner among the posters: the next one, a poster's shape, is taken.

    Design: docs/reference/scraping.md#images-where-they-come-from
    Contract: an image is of its place's shape.
    """
    posters = [_poster("https://t.test/banner.jpg"), _poster("https://t.test/p.jpg")]
    web = _Web({"banner.jpg": jpeg(size=(758, 140)), "/p.jpg": jpeg()})

    assert _film_poster(_downloader(web, _Provider("tmdb", posters)), film, _FILM) == []
    assert (film / "Film-poster.jpg").read_bytes() == jpeg()


@pytest.mark.parametrize("ours", [True, False], ids=["written-by-the-application", "put-by-a-person"])
def test_a_banner_filed_as_a_poster_is_replaced_when_it_is_ours(film: Path, ours: bool) -> None:
    """The one the application filed goes for a real poster; a person's image stays, whatever its shape."""
    banner = jpeg(size=(758, 140))
    (film / "Film-poster.jpg").write_bytes(banner)
    downloader = _downloader(_Web({"/p.jpg": jpeg()}), _Provider("tmdb", [_poster("https://t.test/p.jpg")]))
    downloader._written = MagicMock(wrote=lambda path: ours)

    _film_poster(downloader, film, _FILM)

    assert (film / "Film-poster.jpg").read_bytes() == (jpeg() if ours else banner)


def test_a_server_that_does_not_answer_is_asked_once(film: Path, frames: list[Path]) -> None:
    """The images' server is down: its other images are not tried one by one, and the cause is said."""
    carried = [{"file_path": f"/{n}.jpg", "iso_639_1": "fr", "vote_average": n} for n in range(6)]
    web = _Web({".jpg": requests.exceptions.ReadTimeout("slow")})

    said = _film_poster(_downloader(web), film, {**_FILM, "images": {"posters": carried}})

    assert set(web.asked) == {"https://image.tmdb.org/t/p/original/5.jpg"}, "retried, and no other tried"
    assert said == [StepReason(_STAND_IN, {"part": "poster", "cause": "failed", "errorClass": "ReadTimeout"})]


# ── the video at last, and what is said ──────────────────────────────────────


def test_a_film_nobody_has_a_poster_for_gets_one_of_its_video(film: Path, frames: list[Path]) -> None:
    """« Les singes en Bretagne »: no poster anywhere; the video's stands in, marked, and it is said.

    Design: docs/reference/scraping.md#images-where-they-come-from
    Contract: a frame of the video is the last resort, and it is said.
    """
    said = _film_poster(_downloader(_Web({}), _Provider("tmdb", [])), film, _FILM)

    assert said == [StepReason(_STAND_IN, {"part": "poster", "cause": "none"})]
    assert (image_state(film / "Film-poster.jpg"), frames) == (ImageState.STAND_IN, [film / "Film.mkv"])


def test_a_real_poster_takes_the_place_of_the_video_s(film: Path, frames: list[Path]) -> None:
    """The next scrape finds a poster: it replaces the one of the video, which is not taken again meanwhile.

    Design: docs/reference/scraping.md#images-where-they-come-from
    Contract: a real image replaces the one of the video.
    """
    _film_poster(_downloader(_Web({}), _Provider("tmdb", [])), film, _FILM)
    again = _film_poster(_downloader(_Web({}), _Provider("tmdb", [])), film, _FILM)
    assert (len(frames), again[0].code) == (1, _STAND_IN)

    said = _film_poster(
        _downloader(_Web({"p.jpg": jpeg()}), _Provider("tmdb", [_poster("https://t.test/p.jpg")])), film, _FILM
    )

    assert (said, image_state(film / "Film-poster.jpg")) == ([], ImageState.REAL)


def test_a_video_that_gives_no_image_leaves_the_poster_missing(film: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No provider answered and no frame: missing, with the class that kept the provider from answering."""
    monkeypatch.setattr(artwork_module, "frame_of", lambda video, *, upright: None)

    said = _film_poster(_downloader(_Web({}), _Provider("tmdb", RuntimeError("down"))), film, _FILM)

    assert said == [StepReason(_MISSING, {"part": "poster", "cause": "failed", "errorClass": "RuntimeError"})]
    assert not (film / "Film-poster.jpg").exists()


@pytest.mark.usefixtures("ffmpeg")
@pytest.mark.parametrize("upright", [True, False], ids=["poster", "landscape"])
def test_the_frame_of_a_real_video_has_its_place_s_shape(tmp_path: Path, upright: bool) -> None:
    """A whole JPEG, marked, a poster upright and a landscape wide; a file that is no video gives none."""
    video = tmp_path / "v.mkv"
    source = ["-f", "lavfi", "-i", "testsrc=duration=2:size=320x180:rate=10"]
    subprocess.run(["ffmpeg", "-v", "error", *source, str(video)], check=True)

    frame = frame_of(video, upright=upright)

    assert frame is not None
    (tmp_path / "p.jpg").write_bytes(frame)
    assert image_state(tmp_path / "p.jpg") is ImageState.STAND_IN
    assert fits(frame, upright=upright)
    (tmp_path / "none.mkv").write_bytes(b"no video")
    assert frame_of(tmp_path / "none.mkv", upright=upright) is None


@pytest.mark.parametrize(("poster", "asked"), [(jpeg(), False), (stand_in(), True), (b"", True)])
def test_a_rescrape_of_the_library_asks_again_for_a_poster_of_the_video(film: Path, poster: bytes, asked: bool) -> None:
    """« --only artwork » skipped a film whose poster is the video's: nobody would have looked for a real one."""
    (film / "Film-poster.jpg").write_bytes(poster)
    (film / "Film-landscape.jpg").write_bytes(jpeg())

    assert _detect_needs(film, "movie", "artwork")[1] is asked


def test_a_full_disk_is_said_as_such(film: Path, monkeypatch: pytest.MonkeyPatch, frames: list[Path]) -> None:
    """The image came and could not be written: the disk is the cause, and no frame is tried on it."""

    def full(*_: object, **__: object) -> None:
        """Refuse the write."""
        raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr(artwork_module, "place_image", full)
    provider = _Provider("tmdb", [_poster("https://t.test/p.jpg")])

    said = _film_poster(_downloader(_Web({"p.jpg": jpeg()}), provider), film, _FILM)

    assert (said, frames) == ([StepReason(_MISSING, {"part": "poster", "cause": "full", "errorClass": "OSError"})], [])


def test_a_poster_under_another_name_is_no_missing_one(film: Path, frames: list[Path]) -> None:
    """A ``folder.jpg`` a person put there is the film's poster: none is made beside it, nothing is said."""
    (film / "folder.jpg").write_bytes(jpeg())

    assert _film_poster(_downloader(_Web({}), _Provider("tmdb", [])), film, _FILM) == []
    assert (frames, sorted(one.name for one in film.iterdir())) == ([], ["Film.mkv", "folder.jpg"])


def _backdrop(url: str) -> ArtworkItem:
    """A background of a provider.

    Args:
        url: Its address.

    Returns:
        It.
    """
    return ArtworkItem(url=url, type="backdrop", language=None)


@pytest.mark.parametrize("name", ["fanart.jpg", "Film-fanart.jpg", "fanart.png"])
def test_a_fanart_is_the_background(film: Path, frames: list[Path], name: str) -> None:
    """The background Plex reads is held: nothing says it lacks, and no second one is fetched beside it.

    Args:
        film: The film's folder.
        frames: The videos a frame was taken from.
        name: The name it bears.
    """
    (film / name).write_bytes(jpeg(size=(160, 90)))
    (film / "Film-poster.jpg").write_bytes(jpeg())
    provider = _Provider("tmdb", [_backdrop("https://t.test/b.jpg")])
    web = _Web({"b.jpg": jpeg(size=(160, 90))})
    said: list[StepReason] = []
    assert lacks_of_folder(film, show=False) == ()

    written = _downloader(web, provider).download_movie_artwork(_FILM, film, PATTERNS, reasons=said)

    assert (said, written) == ([], [])
    assert (provider.asked, web.asked, frames) == ([], [], []), "nobody is asked for what is there"
    assert artwork_status(film).background


def test_a_show_with_a_fanart_is_left_too(tmp_path: Path, frames: list[Path]) -> None:
    """Its background is held; a season's is not the show's."""
    show = tmp_path / "Show (2020)"
    show.mkdir()
    (show / "poster.jpg").write_bytes(jpeg())
    (show / "season01-fanart.jpg").write_bytes(jpeg(size=(160, 90)))
    assert [one.params["part"] for one in lacks_of_folder(show, show=True)] == ["landscape"]
    (show / "fanart.jpg").write_bytes(jpeg(size=(160, 90)))
    said: list[StepReason] = []

    _downloader(_Web({})).download_tvshow_artwork({"name": "Show"}, show, PATTERNS, reasons=said)

    assert (lacks_of_folder(show, show=True), said, frames) == ((), [], [])


def test_a_broken_fanart_is_no_background(film: Path) -> None:
    """One that shows nothing leaves the place to fill."""
    (film / "Film-fanart.jpg").write_bytes(b"<html>")
    provider = _Provider("tmdb", [_backdrop("https://t.test/b.jpg")])

    written = _downloader(_Web({"b.jpg": jpeg(size=(160, 90))}), provider).download_movie_artwork(
        _FILM, film, PATTERNS, only=MissingPart.LANDSCAPE
    )

    assert written == [film / "Film-landscape.jpg"]
    assert lacks_of_folder(film, show=False)[0].params["part"] == "poster"


def test_a_show_says_each_image_it_lacks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """One reason an image: the show's two, then each season's own, the specials' among them."""
    monkeypatch.setattr(artwork_module, "frame_of", lambda video, *, upright: None)
    show = tmp_path / "Show (2020)"
    for season in ("Saison 00", "Saison 02"):
        (show / season).mkdir(parents=True)
        (show / season / "S02E01 - T.mkv").write_bytes(b"video")
    said: list[StepReason] = []

    _downloader(_Web({})).download_tvshow_artwork({"name": "Show"}, show, PATTERNS, reasons=said)

    assert [one.params for one in said] == [
        {"part": "poster", "cause": "none"},
        {"part": "landscape", "cause": "none"},
        {"part": "season_poster", "cause": "none", "season": 0},
        {"part": "season_poster", "cause": "none", "season": 2},
    ]


def test_an_episode_s_image_comes_whole_from_its_provider() -> None:
    """Every episode's address was dropped, so no image was ever asked for; TMDB's thumbnail is asked whole."""
    episode = EpisodeInfo(episode_number=1, title="Pilot", still_url="https://image.tmdb.org/t/p/w300/a.jpg")

    assert _episode_payload(episode, "Episode")["still_path"] == "https://image.tmdb.org/t/p/original/a.jpg"


def test_an_episode_s_sheet_tells_its_plot_and_its_date(tmp_path: Path) -> None:
    """The provider gives both and the sheet was written without: they go from its answer to the file."""
    video = tmp_path / "Show.S01E01.mkv"
    video.write_bytes(b"video")
    episode = EpisodeInfo(episode_number=1, title="Pilot", overview="It begins.", air_date="2020-01-02")
    matched = match_episode_files([video], {(1, 1): _episode_payload(episode, "Episode")})
    writer = TvServiceNfoMixin()
    writer.patterns, writer.dry_run = PATTERNS, False
    writer._nfo, writer._artwork = NFOGenerator(), MagicMock()
    writer._artwork.download_episode_image.return_value = (True, [])
    said: list[StepReason] = []

    assert writer._generate_episode_nfos(matched, tmp_path, {"name": "Show"}, reasons=said) == []

    sheet = (tmp_path / "Saison 01" / "S01E01 - Pilot.nfo").read_text(encoding="utf-8")
    assert "<plot>It begins.</plot>" in sheet
    assert "<aired>2020-01-02</aired>" in sheet


def test_an_episode_without_an_image_gets_one_of_its_video(tmp_path: Path, frames: list[Path]) -> None:
    """The provider has none: the episode's own video gives it, and the reason names the episode."""
    video = tmp_path / "S01E03 - T.mkv"
    video.write_bytes(b"video")

    done, said = _downloader(_Web({})).download_episode_image("", tmp_path / "S01E03 - T-thumb.jpg", video, 1, 3)

    assert (done, frames) == (False, [video])
    assert said == [StepReason(_STAND_IN, {"part": "episode_image", "cause": "none", "season": 1, "episode": 3})]


# ── one image of a filed medium, tried again ─────────────────────────────────


@pytest.fixture
def repairs(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Web]:
    """The repair over a stubbed network, its folder allowed.

    Args:
        monkeypatch: Pytest's patcher.

    Yields:
        The servers.
    """
    web = _Web({})

    class _Stubbed(ArtworkDownloader):
        """The downloader, over the stub."""

        def __init__(self, **kwargs: Any) -> None:
            """Build it, its session replaced."""
            super().__init__(**kwargs)
            self._session = web  # type: ignore[assignment]

    monkeypatch.setattr(missing_images, "ArtworkDownloader", _Stubbed)
    monkeypatch.setattr(missing_images, "assert_all_within_sandbox", lambda config, *paths: None)
    yield web


def _again(folder: Path, part: MissingPart, **facts: Any) -> StepReason | None:
    """Try an image again, with a journal that answers unless the test gives another.

    Args:
        folder: The medium's folder.
        part: Which image.
        **facts: What else the repair takes.

    Returns:
        What it answers.
    """
    return missing_images.repair_missing_image(folder, part, **{"journal": RecordingJournal(), **facts})


def test_a_missing_poster_is_repaired(film: Path, test_config: Config, repairs: _Web, frames: list[Path]) -> None:
    """Its sheet names it: its provider is asked again, and the real poster replaces the video's.

    Design: docs/reference/scraping.md#images-where-they-come-from
    Contract: one image of a filed medium can be tried again.
    """
    (film / "Film.nfo").write_text(
        '<movie><title>Film</title><uniqueid type="tmdb" default="true">7</uniqueid></movie>', encoding="utf-8"
    )
    (film / "Film-poster.jpg").write_bytes(stand_in())
    registry = MagicMock()
    registry.providers_for.return_value = [_Provider("tmdb", [_poster("https://t.test/p.jpg")])]
    registry.get.return_value.get_movie.return_value = dict(_FILM)
    facts: dict[str, Any] = {"config": test_config, "registry": registry, "journal": RecordingJournal()}

    still = _again(film, MissingPart.POSTER, **facts)
    assert still == StepReason(
        _STAND_IN, {"name": "Film (2020)", "part": "poster", "cause": "failed", "errorClass": "HTTPError"}
    )

    repairs.answers["p.jpg"] = jpeg()
    assert _again(film, MissingPart.POSTER, **facts) is None
    assert image_state(film / "Film-poster.jpg") is ImageState.REAL
    assert not (film / "Film-landscape.jpg").exists(), "the one image asked, no other"


def test_a_repair_writes_over_nothing_when_the_journal_is_away(
    film: Path, test_config: Config, repairs: _Web, frames: list[Path]
) -> None:
    """The journal has no store: the image of the video stays."""
    (film / "Film.nfo").write_text(
        '<movie><title>Film</title><uniqueid type="tmdb" default="true">7</uniqueid></movie>', encoding="utf-8"
    )
    (film / "Film-poster.jpg").write_bytes(stand_in())
    repairs.answers["p.jpg"] = jpeg()
    registry = MagicMock()
    registry.providers_for.return_value = [_Provider("tmdb", [_poster("https://t.test/p.jpg")])]
    registry.get.return_value.get_movie.return_value = dict(_FILM)

    said = _again(
        film, MissingPart.POSTER, config=test_config, registry=registry, journal=RecordingJournal(reachable=False)
    )
    assert said is not None and said.params["cause"] == "untraced"
    assert (film / "Film-poster.jpg").read_bytes() == stand_in()


def test_a_provider_down_keeps_the_image_missing(film: Path, test_config: Config, repairs: _Web) -> None:
    """The details cannot be read: the reason says so, with the facts to try again with."""
    (film / "Film.nfo").write_text(
        '<movie><title>Film</title><uniqueid type="tmdb" default="true">7</uniqueid></movie>', encoding="utf-8"
    )
    registry = MagicMock()
    registry.get.return_value.get_movie.side_effect = RuntimeError("down")

    said = _again(film, MissingPart.POSTER, config=test_config, registry=registry)

    facts = {"name": "Film (2020)", "part": "poster", "cause": "failed", "errorClass": "RuntimeError"}
    assert said == StepReason(_MISSING, facts)


def test_an_episode_s_image_is_repaired(
    tmp_path: Path, test_config: Config, repairs: _Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The season is read again at the show's provider, and the image put beside the episode's file."""
    season = tmp_path / "Show (2020)" / "Saison 01"
    season.mkdir(parents=True)
    (season / "S01E03 - T.mkv").write_bytes(b"video")
    (season.parent / "tvshow.nfo").write_text(
        '<tvshow><title>Show</title><uniqueid type="tvdb" default="true">5</uniqueid></tvshow>', encoding="utf-8"
    )
    listed = {(1, 3): {"still_path": "https://t.test/e.jpg"}}
    monkeypatch.setattr(missing_images, "_fetch_season_episodes_tvdb", lambda client, show, seasons, failed: listed)
    repairs.answers["e.jpg"] = jpeg(size=(160, 90))
    facts: dict[str, Any] = {"config": test_config, "registry": MagicMock(), "season": 1}

    said = _again(season.parent, MissingPart.EPISODE_IMAGE, episode=3, **facts)
    gone = _again(season.parent, MissingPart.EPISODE_IMAGE, episode=4, **facts)

    assert (said, image_state(season / "S01E03 - T-thumb.jpg")) == (None, ImageState.REAL)
    assert gone is not None
    assert gone.params["cause"] == "gone"


@pytest.mark.parametrize(
    ("filed", "listed", "cause"),
    [
        ("S00E03 - Le jour des parents", "Le Jour des parents", None),
        ("S00E06 - Bonus 5 saison 4 - Final", "Le Visiteur du Futur, le Film", "none"),
        ("S00E03 - Le jour des parents", None, "none"),
        ("S00E01-E02 - Le jour des parents", "Le Jour des parents", None),
        ("S00E03 - Le jour des parents part1", "Le Jour des parents", None),
        ("S00E03 - Le jour des parents - pt2", "Le Jour des parents", None),
        ("S00E03 - Message - Part 2", "Message : Part 2", None),
    ],
    ids=["its own", "another special's number", "not listed", "a double one", "a part", "another part", "a title so"],
)
def test_a_special_s_image_is_asked_of_the_provider_that_numbers_it(
    tmp_path: Path,
    test_config: Config,
    repairs: _Web,
    frames: list[Path],
    filed: str,
    listed: str | None,
    cause: str | None,
) -> None:
    """TVDB lists the specials, and nobody was asked: 17 shows were tried again four times, then given up."""
    show, number = tmp_path / "Show (2020)", int(filed[4:6])
    (show / "Saison 00").mkdir(parents=True)
    (show / "Saison 00" / f"{filed}.mkv").write_bytes(b"video")
    (show / "tvshow.nfo").write_text(
        '<tvshow><title>Show</title><uniqueid type="tvdb" default="true">5</uniqueid></tvshow>', encoding="utf-8"
    )
    registry = MagicMock()
    registry.get.return_value.get_series_episodes.return_value = SeasonDetails(
        provider="tvdb",
        tv_id="5",
        season_number=0,
        episodes=[]
        if listed is None
        else [EpisodeInfo(season_number=0, episode_number=number, title=listed, still_url="https://t.test/s.jpg")],
    )
    repairs.answers["s.jpg"] = jpeg(size=(160, 90))

    said = _again(show, MissingPart.EPISODE_IMAGE, config=test_config, registry=registry, season=0, episode=number)

    assert registry.get.return_value.get_series_episodes.call_args.args == (5, 0)
    assert (said and said.params["cause"]) == cause
    held = image_state(show / "Saison 00" / f"{filed}-thumb.jpg")
    assert held is (ImageState.REAL if cause is None else ImageState.STAND_IN)


@pytest.mark.parametrize(("listed", "cause"), [("Parents' Day", "failed"), ("Le jour des parents", None)])
def test_a_special_whose_title_was_not_read_is_asked_again(
    tmp_path: Path, test_config: Config, repairs: _Web, frames: list[Path], listed: str, cause: str | None
) -> None:
    """The French list did not answer, and « nobody has one » put the next try eight days away."""
    show = tmp_path / "Show (2020)"
    (show / "Saison 00").mkdir(parents=True)
    (show / "Saison 00" / "S00E03 - Le jour des parents.mkv").write_bytes(b"video")
    (show / "tvshow.nfo").write_text(
        '<tvshow><title>Show</title><uniqueid type="tvdb" default="true">5</uniqueid></tvshow>', encoding="utf-8"
    )
    registry = MagicMock()
    unread = EpisodeInfo(
        season_number=0,
        episode_number=3,
        title=listed,
        title_fallback=True,
        title_unread=True,
        still_url="https://t.test/s.jpg",
    )
    registry.get.return_value.get_series_episodes.return_value = SeasonDetails("tvdb", "5", 0, [unread])
    repairs.answers["s.jpg"] = jpeg(size=(160, 90))

    said = _again(show, MissingPart.EPISODE_IMAGE, config=test_config, registry=registry, season=0, episode=3)

    assert (said and said.params["cause"]) == cause


def test_a_part_that_is_no_image_is_refused(film: Path, test_config: Config) -> None:
    """An episode's sheet is no image, and a season's poster needs its season."""
    for part in (MissingPart.EPISODE_NFO, MissingPart.SEASON_POSTER):
        with pytest.raises(ValueError, match="no image to repair"):
            _again(film, part, config=test_config, registry=MagicMock())


@pytest.mark.parametrize(
    ("part", "facts"),
    [(MissingPart.SEASON_POSTER, {"season": 4}), (MissingPart.EPISODE_IMAGE, {"season": 1, "episode": 9})],
    ids=["no-such-season", "no-such-episode"],
)
def test_a_repair_with_nothing_to_illustrate_is_no_success(
    tmp_path: Path, test_config: Config, repairs: _Web, part: MissingPart, facts: dict[str, int]
) -> None:
    """The season's folder is gone: « repaired » was answered, and nothing had been looked for."""
    show = tmp_path / "Show (2020)"
    show.mkdir()
    (show / "tvshow.nfo").write_text("<tvshow><title>Show</title></tvshow>", encoding="utf-8")

    said = _again(show, part, config=test_config, registry=_nobody(), **facts)

    assert said is not None
    assert (said.code, said.params["cause"]) == (_MISSING, "gone")


def _nobody() -> MagicMock:
    """A registry with no provider.

    Returns:
        It.
    """
    registry = MagicMock()
    registry.providers_for.return_value = []
    registry.get.side_effect = UnknownProviderError("tmdb")
    return registry


@pytest.mark.parametrize("sheet", ["<movie><title>Film</title></movie>", None], ids=["no-id", "no-sheet"])
def test_a_repair_that_could_ask_nobody_does_not_say_nobody_has_it(
    film: Path, test_config: Config, repairs: _Web, frames: list[Path], sheet: str | None
) -> None:
    """« No provider has one » is false when none was asked: the cause is its own, and the video's image is there."""
    if sheet is not None:
        (film / "Film.nfo").write_text(sheet, encoding="utf-8")

    said = _again(film, MissingPart.POSTER, config=test_config, registry=_nobody())

    assert said is not None
    assert (said.code, said.params["cause"]) == (_STAND_IN, "unasked")


def test_a_repair_whose_season_was_not_answered_says_so(
    tmp_path: Path, test_config: Config, repairs: _Web, frames: list[Path]
) -> None:
    """The provider is down: the listing swallowed it, and « no provider has one » was said."""
    season = tmp_path / "Show (2020)" / "Saison 01"
    season.mkdir(parents=True)
    (season / "S01E03 - T.mkv").write_bytes(b"video")
    (season.parent / "tvshow.nfo").write_text(
        '<tvshow><title>Show</title><uniqueid type="tvdb" default="true">5</uniqueid></tvshow>', encoding="utf-8"
    )
    registry = MagicMock()
    registry.get.return_value.get_series_episodes.side_effect = ConnectionError("down")

    said = _again(
        season.parent,
        MissingPart.EPISODE_IMAGE,
        config=test_config,
        journal=RecordingJournal(),
        registry=registry,
        season=1,
        episode=3,
    )

    assert said is not None
    assert (said.code, said.params["cause"]) == (_STAND_IN, "failed")


def test_a_repair_never_calls_an_unjudged_image_a_success(
    film: Path, test_config: Config, repairs: _Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An image nothing could judge is there: it is left alone, and said."""
    monkeypatch.setattr("personalscraper.core.image_file._decoded", lambda *_: None)
    for name in ("Film-poster.jpg", "poster.jpg"):
        (film / name).write_bytes(jpeg())

        said = _again(film, MissingPart.POSTER, config=test_config, registry=_nobody())

        assert said is not None
        assert said.code.value == "step.scrape.image_unread"
        (film / name).unlink()


# ── a film named by its IMDb id alone ────────────────────────────────────────


def _imdb_film(film: Path) -> Path:
    """Give a film a sheet with an IMDb id alone.

    Args:
        film: Its folder.

    Returns:
        The sheet.
    """
    sheet = film / "Film.nfo"
    sheet.write_text('<movie><title>Film</title><uniqueid type="imdb">tt7</uniqueid></movie>', encoding="utf-8")
    return sheet


def test_a_film_with_an_imdb_id_alone_gets_its_poster(film: Path) -> None:
    """TMDB finds it by that id: it had no image, in silence."""
    tmdb = _Provider("tmdb", [_poster("https://t.test/p.jpg")])
    downloader = _downloader(_Web({"p.jpg": jpeg()}), tmdb)
    registry = MagicMock()
    registry.get.return_value.find_ids_by_imdb.return_value = {"movie": 7}
    registry.get.return_value.get_movie.return_value = dict(_FILM)
    result = ScrapeResult(media_path=film, media_type="movie")

    recover_artwork(
        _imdb_film(film), film, result, kind="movie", registry=registry, artwork=downloader, patterns=PATTERNS
    )

    registry.get.return_value.get_movie.assert_called_once_with(7)
    assert (result.action, image_state(film / "Film-poster.jpg")) == ("artwork_recovered", ImageState.REAL)


def test_a_film_no_provider_can_find_says_what_it_lacks(film: Path, frames: list[Path]) -> None:
    """Its id leads nowhere: its images are the video's, and the scrape's reasons say it."""
    registry = MagicMock()
    registry.get.return_value.find_ids_by_imdb.return_value = {}
    result = ScrapeResult(media_path=film, media_type="movie")

    recover_artwork(
        _imdb_film(film),
        film,
        result,
        kind="movie",
        registry=registry,
        artwork=_downloader(_Web({})),
        patterns=PATTERNS,
    )

    assert [(one.code, one.params["part"], one.params["cause"]) for one in result.reasons] == [
        (_STAND_IN, "poster", "unasked"),
        (_STAND_IN, "landscape", "unasked"),
    ]


# ── what is written over leaves its trace ────────────────────────────────────


def _over(film: Path, journal: RecordingJournal | None) -> list[StepReason]:
    """Replace a film's image of the video by a real one.

    Args:
        film: Its folder.
        journal: The destructive journal.

    Returns:
        What was said.
    """
    (film / "Film-poster.jpg").write_bytes(stand_in())
    downloader = ArtworkDownloader(registry=_downloader(_Web({}))._registry, journal=journal)
    downloader._session = _Web({"p.jpg": jpeg()})  # type: ignore[assignment]
    images = {"posters": [{"file_path": "https://t.test/p.jpg"}]}
    return _film_poster(downloader, film, {**_FILM, "images": images})


def test_an_image_written_over_is_in_the_destructive_journal(film: Path) -> None:
    """Its intent, then the act; a free place destroys nothing, and writes no row."""
    journal = RecordingJournal()

    assert _over(film, journal) == []

    poster = str(film / "Film-poster.jpg")
    assert [(row["op"], row["path"], row["actor"]) for row in journal.rows] == [("overwrite", poster, "scrape")] * 2


@pytest.mark.parametrize("journal", [None, RecordingJournal(reachable=False)], ids=["none", "silent"])
def test_an_image_is_not_written_over_without_a_trace(film: Path, journal: RecordingJournal | None) -> None:
    """The journal does not answer: what was there stays, and the reason names no other cause."""
    [said] = _over(film, journal)

    assert (said.code, said.params["cause"]) == (_STAND_IN, "untraced")
    assert (film / "Film-poster.jpg").read_bytes() == stand_in()


# ── no header stops a scrape ─────────────────────────────────────────────────


def _huge(kind: str) -> bytes:
    """An image whose header announces a size no memory holds, whole otherwise.

    Args:
        kind: Its format.

    Returns:
        Its bytes.
    """
    if kind == "jpeg":
        content = jpeg()
        size = content.index(b"\xff\xc0") + 5
        return content[:size] + b"\xff\xff\xff\xfe" + content[size + 4 :]
    if kind == "png":
        content = SAMPLES["poster.png"]
        return content[:16] + b"\x7f\xff\xff\xff" * 2 + content[24:]
    content = SAMPLES["lossy.webp"]
    size = content.index(b"\x9d\x01\x2a") + 3
    return content[:size] + b"\xff\x3f\xff\x3f" + content[size + 4 :]


@pytest.mark.parametrize("held", [True, False], ids=["in-place", "received"])
@pytest.mark.parametrize("kind", ["jpeg", "png", "webp"])
def test_no_announced_size_stops_a_scrape(
    film: Path, monkeypatch: pytest.MonkeyPatch, frames: list[Path], kind: str, held: bool
) -> None:
    """A 179-megapixel poster stopped the whole scrape: whatever a header says, the next address is asked, or none.

    The real judge runs, ``ffmpeg`` where it is installed.
    """
    monkeypatch.setattr("personalscraper.core.image_file._decoded", _REAL_DECODER)
    posters = [{"file_path": "https://t.test/huge.jpg"}, {"file_path": "https://t.test/p.jpg"}]
    if held:
        (film / "Film-poster.jpg").write_bytes(_huge(kind))
    web = _Web({"huge.jpg": _huge(kind), "/p.jpg": jpeg()})

    said = _film_poster(_downloader(web), film, {**_FILM, "images": {"posters": posters}})

    assert (film / "Film-poster.jpg").read_bytes() == (_huge(kind) if held else jpeg())
    assert [one.code.value for one in said] == (["step.scrape.image_unread"] if held else [])


# ── the wirings: each falls when its line goes ───────────────────────────────


@pytest.fixture
def scraper(mock_registry: Any) -> Scraper:
    """A scraper with no provider for the images, and no network.

    Args:
        mock_registry: The stubbed registry.

    Returns:
        It.
    """
    built = Scraper(MagicMock(), PATTERNS, event_bus=EventBus(), registry=mock_registry, journal=RecordingJournal())
    built._artwork._session = _Web({})  # type: ignore[assignment]
    return built


def test_a_film_s_scrape_carries_up_what_it_lacks(scraper: Scraper, film: Path, frames: list[Path]) -> None:
    """``MovieService`` hands its reasons to the artwork."""
    with (
        patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=dict(MOVIE)),
        patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
    ):
        result = scraper.scrape_movie_forced(film, 603)

    assert {"poster", "landscape"} <= {one.params.get("part") for one in result.reasons}, result.error


def test_a_show_s_scrape_carries_up_what_it_lacks(scraper: Scraper, tmp_path: Path, frames: list[Path]) -> None:
    """``TvServiceWrite`` does too: the show's images, its season's and its episode's."""
    show = tmp_path / "Fallout.S01"
    show.mkdir()
    (show / "Fallout.S01E01.mkv").write_bytes(b"video")
    data = {**SHOW, "images": {}, "seasons": []}
    with (
        patch("personalscraper.scraper.tv_service_write.fetch_show_data", return_value=(data, 66732)),
        patch.object(scraper, "_build_episode_map", return_value={(1, 1): {"title": "The End", "still_path": ""}}),
        patch.object(scraper, "_xref_enrichment", return_value=None),
        patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
    ):
        result = scraper.scrape_tvshow_forced(show, "tvdb", 420001)

    parts = {one.params.get("part") for one in result.reasons}
    assert {"poster", "landscape", "season_poster", "episode_image"} <= parts, result.error


def test_the_scrape_s_images_are_asked_to_every_provider(scraper: Scraper, mock_registry: Any) -> None:
    """The orchestrator gives the downloader the providers and the journal."""
    assert (scraper._artwork._registry, scraper._artwork._journal) == (mock_registry, scraper._journal)


def test_the_library_rescrape_s_images_are_too(test_config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """The library's rescrape builds its own downloader."""
    built: list[dict[str, Any]] = []

    def build(**facts: Any) -> MagicMock:
        """Keep what it is built with."""
        built.append(facts)
        return MagicMock()

    monkeypatch.setattr(artwork_module, "ArtworkDownloader", build)
    registry, journal = MagicMock(), RecordingJournal()

    rescrape_library(test_config, event_bus=EventBus(), registry=registry, journal=journal)

    assert [(one["registry"], one["journal"]) for one in built] == [(registry, journal)]


@pytest.mark.parametrize(
    ("held", "written"),
    [
        pytest.param(None, ["season-specials-poster.jpg"], id="none there"),
        pytest.param("season00-poster.jpg", [], id="one under the other name"),
    ],
)
def test_the_specials_poster_is_written_under_the_name_plex_documents(
    tmp_path: Path, held: str | None, written: list[str]
) -> None:
    """Plex's article on local TV assets asks « season-specials-poster »; one a person named otherwise is kept."""
    show = tmp_path / "Show (2020)"
    (show / "Specials").mkdir(parents=True)
    if held is not None:
        (show / held).write_bytes(jpeg())
    details = {"name": "Show", "seasons": [{"season_number": 0, "poster_path": "http://img/s0.jpg"}]}

    _downloader(_Web({"http://img/s0.jpg": jpeg()})).download_tvshow_artwork(
        details, show, PATTERNS, only=MissingPart.SEASON_POSTER
    )

    assert [one.name for one in show.glob("*.jpg") if one.name != held] == written


# ── the place, judged again right before the write ───────────────────────────


@pytest.mark.parametrize("was", [None, stand_in()], ids=["free", "of-the-video"])
def test_a_poster_dropped_during_the_download_stays(film: Path, frames: list[Path], was: bytes | None) -> None:
    """A person puts one there while the provider's comes: it stays, and nothing is said to lack."""
    place = film / "Film-poster.jpg"
    if was is not None:
        place.write_bytes(was)
    web = _Web({"p.jpg": jpeg(200)})
    ask = web.get

    def slow(url: str, timeout: int) -> SimpleNamespace:
        """Answer after the person came."""
        place.write_bytes(jpeg(10))
        return ask(url, timeout)

    web.get = slow  # type: ignore[method-assign]

    said = _film_poster(_downloader(web, _Provider("tmdb", [_poster("https://t.test/p.jpg")])), film, _FILM)

    assert (place.read_bytes(), said, frames) == (jpeg(10), [], [])


@pytest.mark.parametrize("name", ["Film-poster.jpg", "folder.jpg"])
def test_a_poster_dropped_while_the_video_is_read_stays_alone(
    film: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """The worst case: an image of the video over a person's, or beside it."""

    def frame(video: Path, *, upright: bool) -> bytes:
        """Give a frame after the person came."""
        (film / name).write_bytes(jpeg(10))
        return stand_in()

    monkeypatch.setattr(artwork_module, "frame_of", frame)

    assert _film_poster(_downloader(_Web({}), _Provider("tmdb", [])), film, _FILM) == []
    assert {one.name: one.read_bytes() for one in film.glob("*.jpg")} == {name: jpeg(10)}


def test_a_link_whose_target_is_away_is_left_and_said(film: Path, frames: list[Path]) -> None:
    """Its disk may be unplugged: the link stays, and the reason says the image could not be judged."""
    (film / "Film-poster.jpg").symlink_to(film.parent / "away.jpg")
    downloader = _downloader(_Web({"p.jpg": jpeg()}), _Provider("tmdb", [_poster("https://t.test/p.jpg")]))

    said = _film_poster(downloader, film, _FILM)

    assert (film / "Film-poster.jpg").is_symlink()
    assert ([one.code for one in said], frames) == ([StepReasonCode.SCRAPE_IMAGE_UNREAD], [])


def test_the_folder_is_held_for_the_write_alone(film: Path) -> None:
    """No download goes on while a filing waits for the folder; the write is done while it is held."""
    web = _Web({"p.jpg": jpeg()})
    seen: list[tuple[int, bool]] = []

    @contextmanager
    def holding() -> Iterator[None]:
        """Note what was asked, and what is written, on both sides."""
        seen.append((len(web.asked), (film / "Film-poster.jpg").exists()))
        yield
        seen.append((len(web.asked), (film / "Film-poster.jpg").exists()))

    downloader = _downloader(web, _Provider("tmdb", [_poster("https://t.test/p.jpg")]))
    downloader._holding = holding

    assert _film_poster(downloader, film, _FILM) == []
    assert seen == [(1, False), (1, True)]


def test_a_busy_folder_ends_the_try(film: Path, frames: list[Path]) -> None:
    """Nothing here takes it for a failed download: it reaches the caller, nothing written nor taken from the video."""

    def holding() -> AbstractContextManager[None]:
        """Refuse."""
        raise FolderBusy("Film")

    downloader = _downloader(_Web({"p.jpg": jpeg()}), _Provider("tmdb", [_poster("https://t.test/p.jpg")]))
    downloader._holding = holding

    with pytest.raises(FolderBusy):
        _film_poster(downloader, film, _FILM)

    assert ([one.name for one in film.iterdir()], frames) == (["Film.mkv"], [])


def test_a_film_s_recovered_images_bear_its_folder_s_title(film: Path) -> None:
    """The provider renamed it since: its images go by the name its video bears.

    Contract: an image is named after the folder's title, which Plex pairs with the video.
    """
    sheet = film / "Film.nfo"
    sheet.write_text('<movie><title>Film</title><uniqueid type="tmdb">7</uniqueid></movie>', encoding="utf-8")
    registry = MagicMock()
    registry.get.return_value.get_movie.return_value = {**MOVIE, "title": "Renamed"}

    details = canonical_details(sheet, film, kind="movie", registry=registry)

    assert details["title"] == "Film"


def test_a_show_whose_first_provider_has_no_poster_gets_the_other_s(tmp_path: Path, frames: list[Path]) -> None:
    """TVDB 390226, TMDB 233039: read at TVDB, which has a landscape alone; TMDB has one poster, in French.

    The show takes it, and so does its season, neither provider having one of its own for it: no image of the video.

    Design: docs/reference/scraping.md#images-where-they-come-from
    Contract: a poster one provider lacks is asked to every other before any image is taken from the video.
    """
    wide = jpeg(10, (1920, 1080))
    tvdb = _Provider("tvdb", [ArtworkItem(url="https://v.test/back.jpg", type="backdrop", language=None)])
    tvdb.get_series = lambda _id: MediaDetails(  # type: ignore[attr-defined]
        provider="tvdb",
        provider_id="390226",
        title="Show",
        year=1982,
        external_ids={"tmdb": "233039", "imdb": "tt0354266"},
        seasons=[SeasonInfo(season_number=1)],
    )
    tmdb = _Provider("tmdb", [_poster("https://t.test/only.jpg")])
    details, tmdb_id = fetch_show_data("tvdb", 390226, tvdb, preferred_language="fr-FR", fallback_language="en-US")
    show = tmp_path / "Show (1982)"
    (show / "Saison 01").mkdir(parents=True)
    (show / "Saison 01" / "S01E01 - T.mkv").write_bytes(b"video")
    said: list[StepReason] = []

    web = _Web({"only.jpg": jpeg(200), "back.jpg": wide})
    _downloader(web, tmdb, tvdb).download_tvshow_artwork(details, show, PATTERNS, reasons=said)

    assert (tmdb_id, tmdb.asked) == (233039, ["233039"])
    assert {one.name: one.read_bytes() for one in show.glob("*.jpg")} == {
        "poster.jpg": jpeg(200),
        "landscape.jpg": wide,
        "season01-poster.jpg": jpeg(200),
    }
    assert (said, frames) == ([], [])


# ── the rescrape repairs every image of the medium ───────────────────────────


@pytest.fixture
def show(tmp_path: Path) -> Path:
    """A show with a real poster and landscape, a broken season poster and an episode without its image.

    Args:
        tmp_path: Pytest's temporary directory.

    Returns:
        Its folder.
    """
    folder = tmp_path / "Show (2020)"
    season = folder / "Saison 01"
    season.mkdir(parents=True)
    (season / "S01E03 - T.mkv").write_bytes(b"video")
    (folder / "tvshow.nfo").write_text(
        '<tvshow><title>Show</title><uniqueid type="tvdb" default="true">5</uniqueid></tvshow>', encoding="utf-8"
    )
    (folder / "poster.jpg").write_bytes(jpeg())
    (folder / "landscape.jpg").write_bytes(jpeg())
    (folder / "season01-poster.jpg").write_bytes(jpeg()[:-30])
    return folder


def _rescrape(
    folder: Path,
    episode: StepReason | None,
    monkeypatch: pytest.MonkeyPatch,
    downloaded: Sequence[str] = ("season01-poster.jpg",),
) -> tuple[Any, list[Any]]:
    """Rescrape a show's images, its season's poster coming, its episode's as asked.

    Args:
        folder: The show's.
        episode: Why the episode's image did not come; ``None`` once it did.
        monkeypatch: Pytest's patcher.
        downloaded: The show's own images that come.

    Returns:
        What the rescrape did, and the episodes it asked for.
    """
    asked: list[Any] = []
    monkeypatch.setattr("personalscraper.scraper._tvdb_convert.fetch_show_data", lambda *_a, **_k: (dict(SHOW), None))
    artwork = MagicMock()
    artwork.download_tvshow_artwork.return_value = [folder / name for name in downloaded]

    def repair(media: Path, season: int, number: int) -> StepReason | None:
        """Note the episode asked."""
        asked.append((season, number))
        return episode

    action = _rescrape_item(
        media_dir=folder,
        media_type="tvshow",
        disk="Disk1",
        category="series",
        title=SHOW["name"],
        year=2024,
        registry=MagicMock(),
        nfo_gen=MagicMock(),
        artwork_dl=artwork,
        patterns=PATTERNS,
        only="artwork",
        interactive=False,
        dry_run=False,
        repair_episode=repair,
    )
    return action, asked


def test_a_broken_season_poster_needs_a_rescrape_though_the_poster_is_there(show: Path) -> None:
    """The main poster alone was looked at: « ré-scrapé », and the season's was still broken (dev, 2026-12-29).

    Design: docs/reference/scraping.md#images-where-they-come-from
    Contract: a rescrape repairs every image the medium lacks, by the rule its sheet reads.
    """
    assert _detect_needs(show, "tvshow", "artwork")[1]

    (show / "season01-poster.jpg").write_bytes(jpeg())
    (show / "Saison 01" / "S01E03 - T-thumb.jpg").write_bytes(jpeg(size=(160, 90)))
    assert not _detect_needs(show, "tvshow", "artwork")[1], "nothing broken, nothing missing"


def test_a_rescrape_asks_for_the_episodes_images_too(show: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every image it judges missing is asked for."""
    action, asked = _rescrape(show, None, monkeypatch)

    assert (asked, action.errors, action.failures) == ([(1, 3)], [], [])
    assert action.actions_taken == ["artwork_downloaded"]


def test_a_rescrape_that_leaves_an_image_missing_is_no_success(show: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The season's poster came, an episode's image did not: it says which, and is no success."""
    still = StepReason(
        _MISSING, {"name": "Show", "part": "episode_image", "season": 1, "episode": 3, "cause": "failed"}
    )

    action, _asked = _rescrape(show, still, monkeypatch)

    assert still in action.failures
    assert action.errors


def test_an_image_nobody_has_fails_no_rescrape(show: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """It was asked for, and exists nowhere: said, not a failure to try again."""
    none = StepReason(_MISSING, {"name": "Show", "part": "episode_image", "season": 1, "episode": 3, "cause": "none"})

    action, _asked = _rescrape(show, none, monkeypatch)

    assert (action.failures, action.errors) == ([none], [])


def test_the_library_rescrape_asks_for_the_episodes_images(
    show: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The repair of an episode's image is the rescraper's to give: without it, none was asked for."""
    monkeypatch.setattr("personalscraper.scraper._tvdb_convert.fetch_show_data", lambda *_a, **_k: (dict(SHOW), None))
    monkeypatch.setattr(artwork_module, "ArtworkDownloader", MagicMock())
    show = show.rename(show.with_name(f"{SHOW['name']} (2024)"))
    monkeypatch.setattr(
        rescraper, "_collect_rescrape_candidates", lambda *_a, **_k: [(show, "tvshow", "Disk1", "series", None)]
    )
    asked: list[tuple[Path, Any, Any, Any]] = []

    def repair(folder: Path, part: MissingPart, **facts: Any) -> None:
        """Note what is asked."""
        asked.append((folder, part, facts["season"], facts["episode"]))

    monkeypatch.setattr("personalscraper.scraper.missing_images.repair_missing_image", repair)

    rescrape_library(
        test_config, event_bus=EventBus(), registry=MagicMock(), only="artwork", dry_run=False, journal=MagicMock()
    )

    assert asked == [(show, MissingPart.EPISODE_IMAGE, 1, 3)]


# ── 7: an image of the video alone ───────────────────────────────────────────


@pytest.mark.parametrize("held", [False, True], ids=["taken now", "there before"])
def test_an_image_taken_from_the_video_is_something_written(
    show: Path, monkeypatch: pytest.MonkeyPatch, held: bool
) -> None:
    """Plex is told of the media a rescrape wrote in; that image counted for none (review of 2026-12-29).

    Design: docs/reference/scraping.md#images-where-they-come-from
    Contract: a rescrape that only took an image from the video wrote in the medium; one that found it there did not.
    """
    (show / "season01-poster.jpg").write_bytes(jpeg())
    if held:
        (show / "Saison 01" / "S01E03 - T-thumb.jpg").write_bytes(stand_in())
    taken = StepReason(
        StepReasonCode.SCRAPE_IMAGE_STAND_IN,
        {"name": "Show", "part": "episode_image", "season": 1, "episode": 3, "cause": "none"},
    )

    action, _asked = _rescrape(show, taken, monkeypatch, downloaded=[])

    assert action.actions_taken == ([] if held else ["image_taken_from_video"])
    assert (action.actions_skipped, action.errors) == (["no_image_anywhere"] if held else [], [])
