"""A special is placed in the folder Plex reads for season 0, with its title and its image, and passes the checks."""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.api.metadata._base import ArtworkItem, EpisodeInfo, MediaDetails, SeasonDetails, SeasonInfo
from personalscraper.api.metadata._contracts import EpisodeFetcher
from personalscraper.conf.models.config import Config
from personalscraper.core._contracts import ApiError
from personalscraper.core.event_bus import EventBus
from personalscraper.core.filing_port import NoFiledRecords
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.reports.reasons import StepReasonCode
from personalscraper.scraper._match_tv import _candidate_has_any_season
from personalscraper.scraper.confidence import MatchResult
from personalscraper.scraper.episode_manager import (
    match_episode_files,
    may_be_another_special,
    released_as,
    words_of_release,
)
from personalscraper.scraper.existing_validator_drift import verify_tvshow_scrape_drift
from personalscraper.scraper.orchestrator import Scraper
from personalscraper.scraper.scraper import ScrapeResult
from personalscraper.verify.verifier import Verifier
from tests._destruction_journal import RecordingJournal
from tests._images import jpeg
from tests.dispatch.test_filing_precedence import CID, _dispatch, _folder, _on_disk, config, disk

__all__ = ["config", "disk"]

_TITLES = {0: {1: "Unaired Pilot", 2: "The Bride"}, 1: {1: "A Study in Pink", 2: "The Blind Banker"}}


def _show(specials_poster: str = "https://images.example/s0.jpg") -> MediaDetails:
    """The show, as TVDB describes it.

    Args:
        specials_poster: The poster of its specials.

    Returns:
        The details.
    """
    return MediaDetails(
        provider="tvdb",
        provider_id="176941",
        title="Sherlock",
        original_title="Sherlock",
        year=2010,
        genres=["Crime", "Drama"],
        genre_ids=[1, 12],
        external_ids={"imdb": "tt1475582"},
        origin_countries=["GB"],
        seasons=[
            SeasonInfo(season_number=0, poster_url=specials_poster),
            SeasonInfo(season_number=1, poster_url="https://images.example/s1.jpg"),
        ],
    )


@pytest.fixture
def scraper(test_config: Config, mock_registry: MagicMock) -> Scraper:
    """A scraper whose TVDB knows the show, its specials and its first season.

    Args:
        test_config: The synthetic configuration.
        mock_registry: The clients.

    Returns:
        The scraper.
    """
    tvdb = mock_registry.get("tvdb")
    tvdb.get_series.return_value = _show()
    tvdb.get_artwork_urls.return_value = [
        ArtworkItem("poster", "https://images.example/show.jpg"),
        ArtworkItem("backdrop", "https://images.example/wide.jpg"),
    ]
    tvdb.get_series_episodes.side_effect = lambda series, season, *_, **__: SeasonDetails(
        "tvdb",
        str(series),
        season,
        [
            EpisodeInfo(number, title, season_number=season, external_ids={"tvdb": f"{season}{number}"})
            for number, title in _TITLES.get(season, {}).items()
        ],
    )
    named = mock_registry.chain.side_effect
    mock_registry.chain.side_effect = lambda wanted: [tvdb] if wanted is EpisodeFetcher else named(wanted)
    return Scraper(
        MagicMock(),
        NamingPatterns(),
        event_bus=EventBus(),
        registry=mock_registry,
        config=test_config,
        journal=RecordingJournal(),
        filings=NoFiledRecords(),
    )


def _scrape(scraper: Scraper, folder: Path, *, by_hand: bool) -> tuple[ScrapeResult, dict[str, str]]:
    """Scrape the folder, its images written instead of downloaded.

    Args:
        scraper: The scraper.
        folder: The show's folder.
        by_hand: A person chose the show.

    Returns:
        The result, and the address each image came from, by its name.
    """
    images: dict[str, str] = {}

    def download(url: str, dest: Path, *, upright: bool | None = None) -> bool:
        """Write an image, and keep where it came from.

        Args:
            url: The image's address.
            dest: Its file.
            upright: Whether it is a poster, a wide picture, or of no asked shape.

        Returns:
            Whether it was written.
        """
        images[dest.name] = url
        dest.write_bytes(jpeg(size=(160, 90) if upright is False else (60, 90)))
        return True

    match = MatchResult(api_id=176941, api_title="Sherlock", api_year=2010, confidence=1.0, source="tvdb")
    with (
        patch.object(scraper._artwork, "download_image", side_effect=download),
        patch("personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed", return_value=(match, [])),
    ):
        if by_hand:
            result = scraper.scrape_tvshow_forced(folder, "tvdb", 176941)
        else:
            result = scraper.scrape_tvshow(folder)
    assert result.action in ("scraped", "repaired", "artwork_recovered"), result.error
    return result, images


def _videos(folder: Path) -> set[str]:
    """List a folder's videos.

    Args:
        folder: The folder.

    Returns:
        Their paths below it.
    """
    return {str(one.relative_to(folder)) for one in folder.rglob("*.mkv")}


def _verified(config: Config, folder: Path) -> tuple[str, list[str]]:
    """Verify a show as the pipeline does.

    Args:
        config: The configuration.
        folder: Its folder.

    Returns:
        The verdict, and the checks it failed.
    """
    result = Verifier(MagicMock(), NamingPatterns(), config).verify_tvshow(folder)
    return result.status, [*result.errors, *result.warnings]


@pytest.mark.parametrize("by_hand", [False, True], ids=["found", "chosen"])
def test_a_special_alone_is_placed_named_and_verified(
    scraper: Scraper, test_config: Config, tmp_path: Path, by_hand: bool
) -> None:
    """``S00E01`` goes to ``Saison 00`` under its title, its season's poster beside, and may be filed."""
    folder = tmp_path / "Sherlock (2010)"
    folder.mkdir()
    (folder / "Sherlock.S00E01.1080p.BluRay.x264-GRP.mkv").write_bytes(b"video")

    result, images = _scrape(scraper, folder, by_hand=by_hand)

    assert _videos(result.media_path) == {"Saison 00/S00E01 - Unaired Pilot.mkv"}
    assert (result.media_path / "Saison 00" / "S00E01 - Unaired Pilot.nfo").exists()
    assert images["season-specials-poster.jpg"] == "https://images.example/s0.jpg"
    status, failed = _verified(test_config, result.media_path)
    assert status in ("valid", "fixed"), failed
    assert not [one for one in failed if "season" in one.lower() or "saison" in one.lower()]


def test_a_special_s_sheet_keeps_the_name_it_was_released_under(scraper: Scraper, tmp_path: Path) -> None:
    """Its number alone gave it its title: the filing needs the release's name to know it, a second scrape past."""
    folder = tmp_path / "Sherlock (2010)"
    folder.mkdir()
    released = "Sherlock.S00E01.1080p.BluRay.x264-GRP.mkv"
    (folder / released).write_bytes(b"video")
    (folder / "Sherlock.S01E01.mkv").write_bytes(b"video")

    first, _ = _scrape(scraper, folder, by_hand=True)
    sheet = first.media_path / "Saison 00" / "S00E01 - Unaired Pilot.nfo"
    assert f"<original_filename>{released}</original_filename>" in sheet.read_text()
    ordinary = first.media_path / "Saison 01" / "S01E01 - A Study in Pink.nfo"
    assert "original_filename" not in ordinary.read_text()

    again, _ = _scrape(scraper, first.media_path, by_hand=True)
    assert released_as(again.media_path / "Saison 00" / "S00E01 - Unaired Pilot.mkv") == released


_PILOT = "S00E01 - Unaired Pilot"


@pytest.mark.parametrize(
    ("placed", "theirs", "filed"),
    [
        (False, None, {f"{_PILOT}.mkv": b"arrived"}),
        (False, f"{_PILOT}.mkv", {f"{_PILOT}.mkv": b"arrived"}),
        (False, "Sherlock.S00E01.Unaired.Pilot.1080p.WEB.x264-GRP.mkv", {f"{_PILOT}.mkv": b"arrived"}),
        (False, "Sherlock.S00E01.1080p.WEB.x264-GRP.mkv", {f"{_PILOT}.mkv": b"held", f"{_PILOT} (2).mkv": b"arrived"}),
        (False, "Sherlock.S00E01.The.Making.Of.1080p.mkv", {f"{_PILOT}.mkv": b"held", f"{_PILOT} (2).mkv": b"arrived"}),
        (True, None, {f"{_PILOT}.mkv": b"held", f"{_PILOT} (2).mkv": b"arrived"}),
    ],
    ids=["name-not-kept", "same-name", "same-words", "number-alone", "other-words", "named-by-the-application"],
)
def test_a_special_released_under_its_own_title(
    scraper: Scraper,
    config: Config,
    disk: Path,
    tmp_path: Path,
    placed: bool,
    theirs: str | None,
    filed: dict[str, bytes],
) -> None:
    """A second arrival of one name was filed as « (2) »: its new sheet did not say the name was the release's.

    One already in its season's folder with no sheet may bear the name the application gave it: a doubt.
    """
    show = "Sherlock (2010)"
    said = "" if theirs is None else f"<original_filename>{theirs}</original_filename>"
    held = {"tvshow.nfo": b"<tvshow/>", f"Saison 00/{_PILOT}.mkv": b"held"}
    held[f"Saison 00/{_PILOT}.nfo"] = f"<episodedetails><title>Unaired Pilot</title>{said}</episodedetails>".encode()
    in_place = _on_disk(config, disk, CID.TV_SHOWS, show, held)
    at = f"Saison 00/{_PILOT}.mkv" if placed else f"{_PILOT}.mkv"
    folder = _folder(tmp_path / "arrived", show, {at: b"arrived"})

    result, _ = _scrape(scraper, folder, by_hand=True)
    outcome = _dispatch(config, result.media_path, CID.TV_SHOWS, None)

    assert outcome.action == "merged", outcome.reason
    assert {one.name: one.read_bytes() for one in (in_place / "Saison 00").glob("*.mkv")} == filed


def test_a_sheet_nobody_can_read_leaves_a_doubt_in_the_one_written_anew(scraper: Scraper, tmp_path: Path) -> None:
    """Written anew without a word of it, the sheet read as one from before: the filing would have replaced on it."""
    folder = tmp_path / "Sherlock (2010)"
    folder.mkdir()
    (folder / "Sherlock.S00E01.1080p.BluRay.x264-GRP.mkv").write_bytes(b"video")
    (folder / "Sherlock.S01E01.mkv").write_bytes(b"video")
    first, _ = _scrape(scraper, folder, by_hand=True)
    special = first.media_path / "Saison 00" / "S00E01 - Unaired Pilot.mkv"
    special.with_suffix(".nfo").write_text("<episodedetails><title>Unai")

    again, _ = _scrape(scraper, first.media_path, by_hand=True)

    assert released_as(again.media_path / "Saison 00" / special.name) == "S00E01.mkv"


@pytest.mark.parametrize(
    ("released", "words"),
    [
        ("Silo.S00E02.1080p.WEB.H264-GRP.mkv", None),
        ("Silo.S00E02.FRENCH.VOF.1080p.WEB.x264-GRP.mkv", None),
        ("Silo.S00E02.Episode.2.1080p.mkv", None),
        ("S00E02.mkv", None),
        ("Silo.S00E02.The.Making.Of.MULTi.1080p.WEB-DL.DDP5.1.H264-GRP.mkv", "The Making Of"),
        ("Silo.S00E02.La.Mariée.MULTi.VF2.1080p.WEB.x265-GRP.mkv", "La Mariée"),
        ("Silo S00E02 - The Bride.mkv", "The Bride"),
        ("Silo.S00E02-E03.Two.Parts.1080p.mkv", "Two Parts"),
        ("S00E02 - The Bride.mkv", "The Bride"),
    ],
)
def test_the_title_a_release_gives_its_special(released: str, words: str | None) -> None:
    """Read apart from the languages and tags that follow it; a number again is no title."""
    assert words_of_release(released) == words


@pytest.mark.parametrize("by_hand", [False, True], ids=["found", "chosen"])
def test_a_special_left_by_an_earlier_scrape_is_placed_by_the_next(
    scraper: Scraper, test_config: Config, tmp_path: Path, by_hand: bool
) -> None:
    """A folder whose sheet is already written, its special left loose, is whole after a relaunch."""
    folder = tmp_path / "Sherlock (2010)"
    folder.mkdir()
    (folder / "Sherlock.S01E01.mkv").write_bytes(b"video")
    first, _ = _scrape(scraper, folder, by_hand=True)
    (first.media_path / "Sherlock.S00E01.mkv").write_bytes(b"video")

    again, _ = _scrape(scraper, first.media_path, by_hand=by_hand)

    assert _videos(again.media_path) == {
        "Saison 00/S00E01 - Unaired Pilot.mkv",
        "Saison 01/S01E01 - A Study in Pink.mkv",
    }
    status, failed = _verified(test_config, again.media_path)
    assert status in ("valid", "fixed"), failed


@pytest.mark.parametrize(
    "special",
    ["Sherlock.S00E02.1080p.mkv", "Specials/Sherlock.S00E02.1080p.mkv", "Season 0/Sherlock.S00E02.1080p.mkv"],
)
def test_a_pack_places_its_specials_beside_its_season(
    scraper: Scraper, test_config: Config, tmp_path: Path, special: str
) -> None:
    """A pack that holds specials, loose or in a folder of their own, has each file placed in its season."""
    folder = tmp_path / "Sherlock (2010)"
    for name in ("Sherlock.S01E01.1080p.mkv", "Sherlock.S01E02.1080p.mkv", special):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(b"video")

    result, images = _scrape(scraper, folder, by_hand=True)

    assert _videos(result.media_path) == {
        "Saison 00/S00E02 - The Bride.mkv",
        "Saison 01/S01E01 - A Study in Pink.mkv",
        "Saison 01/S01E02 - The Blind Banker.mkv",
    }
    assert {"season-specials-poster.jpg", "season01-poster.jpg"} <= set(images)
    status, failed = _verified(test_config, result.media_path)
    assert status in ("valid", "fixed"), failed


@pytest.mark.parametrize(
    ("name", "listed", "placed"),
    [
        ("Show.S00E01.mkv", (1, 1), (0, 1)),
        ("Show.S17E01.mkv", (0, 1), (17, 1)),
    ],
    ids=["a-special-is-no-episode-of-a-season", "an-episode-is-no-special"],
)
def test_no_file_crosses_between_the_specials_and_the_seasons(
    tmp_path: Path, name: str, listed: tuple[int, int], placed: tuple[int, int]
) -> None:
    """Where the setting renames what no provider lists, a file keeps the season its name says."""
    video = tmp_path / name
    video.touch()

    matched = match_episode_files([video], {listed: {"title": "Another"}}, allow_synthetic_rename=True)

    assert (matched[video]["season"], matched[video]["episode"], matched[video]["fallback"]) == (*placed, True)


def test_the_specials_poster_another_tool_wrote_is_the_seasons_own(
    scraper: Scraper, test_config: Config, tmp_path: Path
) -> None:
    """``season00-poster.jpg`` is read by Plex too: no second one is fetched nor asked for."""
    folder = tmp_path / "Sherlock (2010)"
    folder.mkdir()
    (folder / "Sherlock.S00E01.mkv").write_bytes(b"video")
    (folder / "season00-poster.jpg").write_bytes(jpeg())

    result, images = _scrape(scraper, folder, by_hand=True)

    assert _videos(result.media_path) == {"Saison 00/S00E01 - Unaired Pilot.mkv"}
    assert not {"season00-poster.jpg", "season-specials-poster.jpg"} & set(images)
    assert not [one for one in _verified(test_config, result.media_path)[1] if "season" in one]
    assert scraper._check_missing_tvshow_artwork(result.media_path) == []


def test_a_specials_folder_stops_no_check(scraper: Scraper, test_config: Config, tmp_path: Path) -> None:
    """A folder named « Specials » holds season 0: its number is not read out of its name."""
    folder = tmp_path / "Sherlock (2010)"
    (folder / "Specials").mkdir(parents=True)

    assert "season-specials-poster.jpg" in scraper._check_missing_tvshow_artwork(folder)
    _verified(test_config, folder)


def test_specials_rule_no_candidate_out(mock_registry: MagicMock) -> None:
    """A folder of specials alone says nothing of which show it is."""
    tvdb = mock_registry.get("tvdb")
    tvdb.get_series.return_value = _show()

    assert _candidate_has_any_season(tvdb, 176941, {0})
    assert not _candidate_has_any_season(tvdb, 176941, {0, 9})


@pytest.mark.parametrize("provider", ["tvdb", "tmdb"])
@pytest.mark.parametrize("nested", [False, True], ids=["at-the-root", "in-its-release"])
@pytest.mark.parametrize("status", [404, 503], ids=["no-such-season", "an-outage"])
def test_a_season_that_does_not_answer_costs_itself_alone(
    scraper: Scraper, tmp_path: Path, provider: str, nested: bool, status: int
) -> None:
    """The repair of a show goes on without its specials: no such season is an answer, an outage is said."""
    assert scraper.config is not None
    scraper.config.metadata.episode_scraping_policy.allow_synthetic_rename_on_unmatched = status == 503
    folder = tmp_path / "Sherlock (2010)"
    where = folder / "Sherlock.PACK-GRP" if nested else folder
    where.mkdir(parents=True)
    for name in ("Sherlock.S00E01.mkv", "Sherlock.S01E01.mkv"):
        (where / name).write_bytes(b"video")
    (folder / "tvshow.nfo").write_text(
        f'<tvshow><title>Sherlock</title><uniqueid type="{provider}">1</uniqueid></tvshow>'
    )
    client = scraper._registry.get(provider)

    def season(_show: int, number: int) -> SeasonDetails:
        """Answer the first season, and refuse the specials.

        Args:
            _show: The show.
            number: The season asked.

        Returns:
            The first season.

        Raises:
            ApiError: The specials are asked.
        """
        if number == 0:
            raise ApiError(provider=provider, http_status=status, message="refused")
        return SeasonDetails(provider, "1", 1, [EpisodeInfo(1, "A Study in Pink", season_number=1)])

    if provider == "tvdb":
        client.get_series_episodes.side_effect = season
    else:
        client.get_tv.return_value = replace(_show(), provider="tmdb")
        client.get_tv_season.side_effect = season
    result = ScrapeResult(media_path=folder, media_type="tvshow")

    assert scraper._repair_tvshow_dir(folder, result)

    left = "Sherlock.PACK-GRP/Sherlock.S00E01.mkv" if nested else "Sherlock.S00E01.mkv"
    assert _videos(folder) == {"Saison 01/S01E01 - A Study in Pink.mkv", left}
    # The provider has no image of the episode it knows: said too, and not asked here.
    said = [(str(one.code), one.params["season"]) for one in result.reasons if "part" not in one.params]
    assert said == ([] if status == 404 else [("step.scrape.season_unread", 0)])


@pytest.mark.parametrize("nested", [None, False, True], ids=["scraped", "repaired-root", "repaired-release"])
def test_the_specials_are_not_asked_of_a_show_that_has_none(
    scraper: Scraper, tmp_path: Path, nested: bool | None
) -> None:
    """A show without a special costs no call for season 0, though its provider lists one."""
    folder = tmp_path / "Sherlock (2010)"
    where = folder / "Sherlock.S01-GRP" if nested else folder
    where.mkdir(parents=True)
    (where / "Sherlock.S01E01.mkv").write_bytes(b"video")
    client = scraper._registry.get("tvdb")
    if nested is None:
        _scrape(scraper, folder, by_hand=True)
    else:
        named = '<uniqueid type="tvdb">1</uniqueid>'
        (folder / "tvshow.nfo").write_text(f"<tvshow><title>Sherlock</title>{named}</tvshow>")
        assert scraper._repair_tvshow_dir(folder)

    asked = {call.args[1] for call in client.get_series_episodes.call_args_list}
    assert asked == {1}


def test_a_special_that_says_something_else_keeps_its_words(
    scraper: Scraper, test_config: Config, tmp_path: Path
) -> None:
    """The opening song filed as ``S00E02`` is not the TV film the provider numbers so: only the numbers agree."""
    folder = tmp_path / "Sherlock (2010)"
    for name in (
        "Saison 00/S00E01 - unaired pilot!.mkv",
        "Saison 00/S00E02 - Opening Francais.mkv",
        "Saison 01/S01E01 - Another Name.mkv",
    ):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(b"video")
    (folder / "Saison 00" / "S00E02 - Opening Francais.fr.srt").write_text("text")

    result, _ = _scrape(scraper, folder, by_hand=True)

    assert _videos(result.media_path) == {
        "Saison 00/S00E01 - Unaired Pilot.mkv",
        "Saison 00/S00E02 - Opening Francais.mkv",
        "Saison 01/S01E01 - A Study in Pink.mkv",
    }
    specials = {one.name for one in (result.media_path / "Saison 00").iterdir()}
    assert "S00E02 - Opening Francais.fr.srt" in specials
    assert "S00E01 - Unaired Pilot.nfo" in specials
    assert not [one for one in specials if one.startswith("S00E02") and one.endswith((".nfo", "-thumb.jpg"))]
    status, failed = _verified(test_config, result.media_path)
    assert status in ("valid", "fixed"), failed


@pytest.mark.parametrize("nested", [False, True], ids=["root", "release"])
def test_a_repair_keeps_the_words_of_a_special_too(scraper: Scraper, tmp_path: Path, nested: bool) -> None:
    """A special left loose in a show already scraped goes to its folder under its own words, with no other's sheet."""
    folder = tmp_path / "Sherlock (2010)"
    where = folder / "Sherlock.PACK-GRP" if nested else folder
    where.mkdir(parents=True)
    named = '<uniqueid type="tvdb">1</uniqueid>'
    (folder / "tvshow.nfo").write_text(f"<tvshow><title>Sherlock</title>{named}</tvshow>")
    (where / "S00E02 - Opening Francais.mkv").write_bytes(b"video")

    assert scraper._repair_tvshow_dir(folder)

    assert _videos(folder) == {"Saison 00/S00E02 - Opening Francais.mkv"}
    assert not list((folder / "Saison 00").glob("*.nfo"))


@pytest.mark.parametrize(
    ("name", "listed", "title"),
    [
        ("S00E03 - Opening Francais.mkv", "A TV Film", "Opening Francais"),
        ("S00E05- TeleFilm 02.mkv", "Another", "TeleFilm 02"),
        ("S00E02 - OAV - pt1.mkv", "Another", "OAV - pt1"),
        ("S00E04 - 24 heures.mkv", "Another", "24 heures"),
        ("S00E03 - L'Ete, a Paris.mkv", "L'\u00c9t\u00e9 \u00e0 Paris !", "L'\u00c9t\u00e9 \u00e0 Paris !"),
        ("S00E03 - FireIce.mkv", "Fire/Ice", "Fire/Ice"),
        ("S00E03 - Episode 3.mkv", "A TV Film", "A TV Film"),
        ("S00E03 - Ep 3.mkv", "A TV Film", "A TV Film"),
        ("S00E03.mkv", "A TV Film", "A TV Film"),
        ("Show.S00E03.1080p.WEB-GRP.mkv", "A TV Film", "A TV Film"),
        ("S01E03 - Opening Francais.mkv", "The Third", "The Third"),
    ],
)
def test_only_a_special_with_other_words_keeps_them(tmp_path: Path, name: str, listed: str, title: str) -> None:
    """The same title spelled otherwise, a number alone, a release and an ordinary episode are named as before."""
    video = tmp_path / name
    key = (int(name[name.index("S0") + 1 :][:2]), int(name[name.index("E0") + 1 :][:2]))

    matched = match_episode_files([video], {key: {"title": listed, "still_path": "/still.jpg"}})

    assert matched[video]["api_title"] == title
    assert matched[video]["fallback"] is (title != listed), "nothing of the other episode is written beside it"
    assert bool(matched[video]["still_path"]) is (title == listed)


def test_a_name_made_up_never_takes_the_words_of_a_special(tmp_path: Path) -> None:
    """Where the setting names what no provider lists, a special that says what it is keeps it."""
    video = tmp_path / "S00E09 - Opening Francais.mkv"

    matched = match_episode_files([video], {(1, 1): {"title": "First"}}, allow_synthetic_rename=True)

    assert matched[video]["api_title"] == "Opening Francais"
    assert match_episode_files([video], {(1, 1): {"title": "First"}}) == {}, "off the catalogue: left as it is"


def _known_show(tmp_path: Path, *videos: str) -> Path:
    """A show scraped before, its videos each holding their own name, oldest first.

    Args:
        tmp_path: The test's directory.
        *videos: Their paths below it.

    Returns:
        Its folder.
    """
    folder = tmp_path / "Sherlock (2010)"
    folder.mkdir()
    named = '<uniqueid type="tvdb">1</uniqueid>'
    (folder / "tvshow.nfo").write_text(f"<tvshow><title>Sherlock</title>{named}</tvshow>")
    for at, name in enumerate(videos):
        (folder / name).parent.mkdir(exist_ok=True)
        (folder / name).write_text(name)
        os.utime(folder / name, (1_000_000 + at, 1_000_000 + at))
    return folder


def _contents(folder: Path) -> dict[str, str]:
    """What each video of a show is, whatever it is named now.

    Args:
        folder: The show's folder.

    Returns:
        The name it had, by its path.
    """
    return {name: (folder / name).read_text() for name in _videos(folder)}


@pytest.mark.parametrize(
    ("videos", "after"),
    [
        (
            ("S00E02 - The Bride.mkv", "S00E02 - Opening Francais.mkv"),
            {
                "Saison 00/S00E02 - The Bride.mkv": "S00E02 - The Bride.mkv",
                "Saison 00/S00E02 - Opening Francais.mkv": "S00E02 - Opening Francais.mkv",
            },
        ),
        (
            ("Saison 00/S00E02 - The Bride.mkv", "S00E02 - Opening Francais.mkv"),
            {
                "Saison 00/S00E02 - The Bride.mkv": "Saison 00/S00E02 - The Bride.mkv",
                "Saison 00/S00E02 - Opening Francais.mkv": "S00E02 - Opening Francais.mkv",
            },
        ),
        (
            ("Saison 00/S00E02 - The Bride.mkv", "Sherlock.S00E02.1080p.mkv"),
            {
                "Saison 00/S00E02 - The Bride.mkv": "Saison 00/S00E02 - The Bride.mkv",
                "Sherlock.S00E02.1080p.mkv": "Sherlock.S00E02.1080p.mkv",
            },
        ),
        (
            ("Saison 00/S00E02 - The Bride.mkv", "S00E02 - the bride!.mkv"),
            {"Saison 00/S00E02 - The Bride.mkv": "S00E02 - the bride!.mkv"},
        ),
        (
            ("Saison 00/S00E02.mkv", "S00E02.mkv"),
            {"Saison 00/S00E02.mkv": "Saison 00/S00E02.mkv", "Saison 00/S00E02 - The Bride.mkv": "S00E02.mkv"},
        ),
        (
            ("S00E02 - The Bride.mkv", "S00E02 - the bride!.mkv"),
            {"Saison 00/S00E02 - The Bride.mkv": "S00E02 - the bride!.mkv"},
        ),
        (
            ("Saison 01/S01E01 - A Study in Pink.mkv", "S01E01 - Another.mkv"),
            {"Saison 01/S01E01 - A Study in Pink.mkv": "S01E01 - Another.mkv"},
        ),
    ],
    ids=[
        "two-at-the-root",
        "one-filed",
        "a-doubt",
        "one-filed-again",
        "one-name-two-sizes",
        "twice-at-the-root",
        "an-ordinary-episode",
    ],
)
def test_a_special_is_replaced_only_by_one_of_its_words(
    scraper: Scraper, tmp_path: Path, videos: tuple[str, ...], after: dict[str, str]
) -> None:
    """One number of season 0 is not one episode: the opening song never deletes the TV film, nor takes its name.

    An ordinary episode, and a special of the same words, are replaced by the last arrival.
    """
    folder = _known_show(tmp_path, *videos)
    result = ScrapeResult(media_path=folder, media_type="tvshow")

    scraper._repair_tvshow_dir(folder, result)

    assert _contents(folder) == after
    kept = [one for one in result.reasons if one.code is StepReasonCode.SCRAPE_SPECIAL_KEPT]
    assert bool(kept) is (len(after) > 1), "what stays beside another is said, and nothing else is"


@pytest.mark.parametrize(
    ("one", "other", "another"),
    [
        ("S00E02 - The Bride.mkv", "S00E02 - Opening.mkv", True),
        ("S00E02 - The Bride.mkv", "S00E02 - the  bride !.avi", False),
        ("S00E02 - The Bride.mkv", "Show.S00E02.1080p.mkv", True),
        ("Show.S00E02.1080p.mkv", "Show.S00E02.720p.mkv", True),
        ("S00E02.mkv", "S00E02.mkv", False),
        ("S00E02.mkv", "S00E02.mp4", True),
        ("S00E02 - Episode 2.mkv", "s00e02 - episode 2.mkv", False),
        ("S00E01-E02 - Opening.mkv", "S00E01E02 - opening.mkv", False),
        ("S00E01-E02 - Opening.mkv", "S00E01-E02 - Ending.mkv", True),
        ("S00E01 - \u6700\u7d42\u56de.mkv", "S00E01 - \u524d\u7de8.mkv", True),
        ("S01E02 - One.mkv", "Show.S01E02.1080p.mkv", False),
    ],
)
def test_two_specials_are_copies_only_when_both_say_the_same(one: str, other: str, another: bool) -> None:
    """A name that says no title is a doubt, and a doubt never deletes a video."""
    assert may_be_another_special(one, other) is another
    assert may_be_another_special(other, one) is another


@pytest.mark.parametrize("spelled", ["S00E01-E02", "S00E01E02", "S00E01-02"])
@pytest.mark.parametrize("words", ["Opening", "Unaired Pilot"])
def test_a_special_of_several_numbers_keeps_its_words_too(tmp_path: Path, spelled: str, words: str) -> None:
    """« S00E01-E02 - Opening » took the title, the sheet and the image of the first of its numbers."""
    video = tmp_path / f"{spelled} - {words}.mkv"
    listed = {(0, one): {"title": title, "still_path": "/still.jpg"} for one, title in _TITLES[0].items()}

    matched = match_episode_files([video], listed)[video]

    assert (matched["api_title"], matched["episode_end"]) == (words, 2)
    assert matched["fallback"] is (words == "Opening")


def _unchanged(show: Path) -> tuple[bool, str]:
    """Judge a scraped show, as each pass does before it scrapes again.

    Args:
        show: Its folder.

    Returns:
        Whether it is whole, and what is wrong with it.
    """
    return verify_tvshow_scrape_drift(show, show / "tvshow.nfo", NamingPatterns())


def test_a_special_under_its_own_words_does_not_make_its_show_incomplete(scraper: Scraper, tmp_path: Path) -> None:
    """It has no sheet, so its show was judged incomplete at every pass, and scraped again from nothing each time."""
    folder = tmp_path / "Sherlock (2010)"
    for name in ("Saison 00/S00E02 - Opening Francais.mkv", "Saison 01/S01E01 - Another Name.mkv"):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(b"video")
    show = _scrape(scraper, folder, by_hand=True)[0].media_path
    (show / "tvshow.nfo").write_text((show / "tvshow.nfo").read_text() + "<!-- first -->")

    assert _unchanged(show)[0], _unchanged(show)[1]
    with patch("personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed") as searched:
        scraper.scrape_tvshow(show)

    searched.assert_not_called()
    assert (show / "tvshow.nfo").read_text().endswith("<!-- first -->")


def test_an_ordinary_episode_without_its_sheet_makes_its_show_incomplete(scraper: Scraper, tmp_path: Path) -> None:
    """Only a special is judged on its name alone."""
    folder = tmp_path / "Sherlock (2010)"
    folder.mkdir()
    (folder / "Sherlock.S01E01.mkv").write_bytes(b"video")
    show = _scrape(scraper, folder, by_hand=True)[0].media_path
    [sheet] = (show / "Saison 01").glob("*.nfo")
    sheet.unlink()

    assert not _unchanged(show)[0]
