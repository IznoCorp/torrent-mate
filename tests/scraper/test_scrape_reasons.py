"""Every reason the scrape step gives has its code, one test per code.

Each test drives the site that writes the text, then reads what the step report makes of the
result: the codes are what the interface words, the texts stay what the command line prints.
"""

# ruff: noqa: F811 — an imported fixture is a test's parameter of the same name

from __future__ import annotations

import errno
import os
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import requests

from personalscraper.api._contracts import CircuitOpenError
from personalscraper.api.metadata.title_mode import TitleMode, title_mode
from personalscraper.api.metadata.tvdb import ProviderTitleUnreadableError
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.scraper._shared import ScrapeResult, refuse_former_left, refuse_unwritten_sheet
from personalscraper.scraper._writeback import recover_artwork
from personalscraper.scraper.confidence import MatchResult
from personalscraper.scraper.run import _build_scrape_report
from personalscraper.scraper.scraper import Scraper
from tests._tvdb_titles import UNREADABLE_ID, UNREADABLE_TITLE, scripted_tvdb_client
from tests.scraper.test_movie_service_extra import (  # noqa: F401 — fixtures
    _match,
    _patch_transport,
    movie_data,
    scraper,
    settings,
)
from tests.scraper.test_tv_service_extra import _make_mixin
from tests.scraper.test_tv_service_write_collisions import _scrape, _show_with_a_taken_destination


def _reasons(result: ScrapeResult) -> list[StepReason]:
    """Give the codes the scrape report makes of one result.

    Args:
        result: One folder's scrape result.

    Returns:
        The report's reasons.
    """
    return _build_scrape_report([result]).reasons


def _result(action: str, **fields: Any) -> ScrapeResult:
    """Build a movie result of one action.

    Args:
        action: The result's action.
        fields: Other fields of :class:`ScrapeResult`.

    Returns:
        The result, for a folder named ``Film``.
    """
    return ScrapeResult(media_path=Path("Film"), media_type="movie", action=action, **fields)


# ---------------------------------------------------------------------------
# What an action says
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (
            _result("scraped", nfo_written=True, artwork_downloaded=["a.jpg", "b.jpg"], episodes_renamed=3),
            StepReason(StepReasonCode.SCRAPE_SCRAPED, {"name": "Film", "nfo": 1, "artwork": 2, "episodes": 3}),
        ),
        (
            _result("artwork_recovered", artwork_downloaded=["a.jpg"]),
            StepReason(StepReasonCode.SCRAPE_ARTWORK_RECOVERED, {"name": "Film", "artwork": 1}),
        ),
        (_result("repaired"), StepReason(StepReasonCode.SCRAPE_REPAIRED, {"name": "Film"})),
        (_result("skipped_low_confidence"), StepReason(StepReasonCode.SCRAPE_UNMATCHED, {"name": "Film"})),
        (_result("queued_for_decision"), StepReason(StepReasonCode.SCRAPE_QUEUED_FOR_DECISION, {"name": "Film"})),
        (_result("skipped_already_done"), StepReason(StepReasonCode.SCRAPE_ALREADY_DONE, {"name": "Film"})),
        (_result("skipped_no_category"), StepReason(StepReasonCode.SCRAPE_NO_CATEGORY, {"name": "Film"})),
        (
            _result("skipped_other"),
            StepReason(StepReasonCode.SCRAPE_SKIPPED, {"name": "Film", "action": "skipped_other"}),
        ),
    ],
)
def test_each_action_gives_its_code(result: ScrapeResult, expected: StepReason) -> None:
    """One result, one reason, no sentence."""
    report = _build_scrape_report([result])

    assert report.details == []
    assert report.reasons == [expected]


def test_an_error_nobody_coded_is_a_failure() -> None:
    """A result with a text alone still gets a code, and no message in it."""
    result = _result("error", error="boom with https://example.invalid?api_key=x")

    assert _reasons(result) == [StepReason(StepReasonCode.SCRAPE_FAILED, {"name": "Film"})]


# ---------------------------------------------------------------------------
# Why an item failed
# ---------------------------------------------------------------------------


def test_a_match_that_fails_names_the_class(scraper: Scraper, tmp_path: Path) -> None:
    """The provider's message stays in the text; the code carries its class."""
    movie_dir = tmp_path / "The Matrix (1999)"
    movie_dir.mkdir()

    with patch("personalscraper.scraper.confidence.match_movie_detailed", side_effect=RuntimeError("secret url")):
        result = scraper.scrape_movie(movie_dir)

    assert _reasons(result) == [
        StepReason(StepReasonCode.SCRAPE_MATCH_FAILED, {"name": movie_dir.name, "errorClass": "RuntimeError"})
    ]


@pytest.mark.parametrize(
    ("raised", "cause"),
    [
        (PermissionError(errno.EACCES, "denied"), "denied"),
        (OSError(errno.EROFS, "read-only"), "denied"),
        (OSError(errno.ENOSPC, "full"), "full"),
        (FileNotFoundError(errno.ENOENT, "gone"), "gone"),
        (OSError(errno.EIO, "i/o"), "disk"),
        (ValueError("no title"), "content"),
    ],
)
def test_a_sheet_not_written_says_what_kept_it_from_being(
    raised: Exception, cause: str, scraper: Scraper, tmp_path: Path
) -> None:
    """The result's own refusal carries the cause a card words, beside the error's class."""
    movie_dir = tmp_path / "The Matrix (1999)"
    movie_dir.mkdir()
    result = ScrapeResult(media_path=movie_dir, media_type="movie")

    refuse_unwritten_sheet(result, raised)

    assert result.refusal == StepReason(
        StepReasonCode.SCRAPE_NFO_FAILED,
        {"name": movie_dir.name, "errorClass": type(raised).__name__, "cause": cause},
    )


@pytest.mark.parametrize(
    ("raised", "cause"),
    [
        (PermissionError(errno.EACCES, "denied"), "denied"),
        (FileNotFoundError(errno.ENOENT, "gone"), "gone"),
        (OSError(errno.EIO, "i/o"), "disk"),
        (OSError("the record of the files written cannot be read"), "unknown"),
    ],
)
def test_a_former_file_left_says_what_kept_it(raised: OSError, cause: str, tmp_path: Path) -> None:
    """An error the system gave no number for is not said to be the disk's."""
    result = ScrapeResult(media_path=tmp_path, media_type="movie")

    refuse_former_left(result, raised)

    assert result.refusal == StepReason(
        StepReasonCode.SCRAPE_FORMER_LEFT,
        {"name": tmp_path.name, "errorClass": type(raised).__name__, "cause": cause},
    )


def test_a_show_match_that_fails_names_the_class(tmp_path: Path) -> None:
    """The TV lookup gives the same code."""
    mixin = _make_mixin()
    result = ScrapeResult(media_path=tmp_path, media_type="tvshow")

    with patch(
        "personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed",
        side_effect=RuntimeError("boom"),
    ):
        mixin._lookup_series("X", None, set(), result)

    assert _reasons(result) == [
        StepReason(StepReasonCode.SCRAPE_MATCH_FAILED, {"name": tmp_path.name, "errorClass": "RuntimeError"})
    ]


def test_details_that_fail_name_the_class(scraper: Scraper, tmp_path: Path) -> None:
    """A match was found; fetching it failed."""
    movie_dir = tmp_path / "The Matrix (1999)"
    movie_dir.mkdir()

    with (
        patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(_match(), [])),
        patch.object(scraper._registry.get("tmdb"), "get_movie", side_effect=ConnectionError("down")),
    ):
        result = scraper.scrape_movie(movie_dir)

    assert _reasons(result) == [
        StepReason(StepReasonCode.SCRAPE_DETAILS_FAILED, {"name": movie_dir.name, "errorClass": "ConnectionError"})
    ]


def test_details_refused_for_a_corrupted_title_name_that_cause(scraper: Scraper, tmp_path: Path) -> None:
    """A refusal reaches the reason as its own class, whatever the path (the words are keyed on it)."""
    movie_dir = tmp_path / "The Matrix (1999)"
    movie_dir.mkdir()
    refusal = ProviderTitleUnreadableError(provider="tvdb", http_status=0, message="corrupted")

    with (
        patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(_match(), [])),
        patch.object(scraper._registry.get("tmdb"), "get_movie", side_effect=refusal),
    ):
        result = scraper.scrape_movie(movie_dir)

    assert _reasons(result) == [
        StepReason(
            StepReasonCode.SCRAPE_DETAILS_FAILED,
            {"name": movie_dir.name, "errorClass": "ProviderTitleUnreadableError"},
        )
    ]


def test_forced_show_details_refused_for_a_corrupted_title_name_that_cause(scraper: Scraper, tmp_path: Path) -> None:
    """The operator's chosen TVDB id whose title is corrupted is refused with the same cause.

    Movies are TMDB-only in the forced path, so a show is where the refusal can reach an operator's choice.
    """
    show_dir = tmp_path / "Some Show (2020)"
    show_dir.mkdir()
    refusal = ProviderTitleUnreadableError(provider="tvdb", http_status=0, message="corrupted")

    with patch.object(scraper._registry.get("tvdb"), "get_series", side_effect=refusal):
        result = scraper.scrape_tvshow_forced(show_dir, "tvdb", 4242)

    assert result.action == "error"
    assert _reasons(result) == [
        StepReason(
            StepReasonCode.SCRAPE_DETAILS_FAILED,
            {"name": show_dir.name, "errorClass": "ProviderTitleUnreadableError"},
        )
    ]


def test_a_show_whose_title_is_served_corrupted_is_refused_after_a_reader_read_it(
    scraper: Scraper, tmp_path: Path
) -> None:
    """The scraper asks TVDB strict, even right after a reader read the same show in the ``AS_SERVED`` mode.

    A real ``TVDBClient`` over a scripted transport serves the show's title corrupted with no clean translation.

    # mutant: ``AS_SERVED`` made the default mode, or left set after the reader's block (the show is scraped).
    """
    show_dir = tmp_path / "Some Show (2020)"
    show_dir.mkdir()
    client = scripted_tvdb_client()
    with title_mode(TitleMode.AS_SERVED):
        assert client.get_tv(UNREADABLE_ID).title == UNREADABLE_TITLE

    with patch.object(scraper._registry.get("tvdb"), "get_series", side_effect=client.get_series):
        result = scraper.scrape_tvshow_forced(show_dir, "tvdb", UNREADABLE_ID)

    assert result.action == "error"
    assert _reasons(result) == [
        StepReason(
            StepReasonCode.SCRAPE_DETAILS_FAILED,
            {"name": show_dir.name, "errorClass": "ProviderTitleUnreadableError"},
        )
    ]


def test_the_other_providers_id_chosen_by_hand_is_not_refused(scraper: Scraper, tmp_path: Path) -> None:
    """The way out the words promise: the same show chosen by its TMDB id is fetched, TVDB is never asked.

    # mutant: the forced lookup asks TVDB whatever the source (the show stays refused).
    """
    show_dir = tmp_path / "Some Show (2020)"
    show_dir.mkdir()
    tvdb, tmdb = scraper._registry.get("tvdb"), scraper._registry.get("tmdb")
    tvdb.get_series.side_effect = ProviderTitleUnreadableError(provider="tvdb", http_status=0, message="corrupted")
    tmdb.get_tv.return_value = {"id": 77, "name": "Some Show", "first_air_date": "2020-01-01", "seasons": []}
    result = ScrapeResult(media_path=show_dir, media_type="tvshow")

    looked = scraper._forced_series_lookup(show_dir, "tmdb", 77, result)

    assert looked is not None, result.error
    assert looked[3] == "Some Show"
    tvdb.get_series.assert_not_called()
    assert result.error is None


def test_forced_details_that_fail_name_the_class(scraper: Scraper, tmp_path: Path) -> None:
    """An operator's chosen id that cannot be fetched gives the same code."""
    movie_dir = tmp_path / "The Matrix (1999)"
    movie_dir.mkdir()

    with patch.object(scraper._registry.get("tmdb"), "get_movie", side_effect=ValueError("bad id")):
        result = scraper.scrape_movie_forced(movie_dir, 603)

    assert _reasons(result) == [
        StepReason(StepReasonCode.SCRAPE_DETAILS_FAILED, {"name": movie_dir.name, "errorClass": "ValueError"})
    ]


def test_no_provider_for_the_match_is_unavailability(scraper: Scraper, tmp_path: Path) -> None:
    """Every provider filtered out of the details chain: none is available."""
    movie_dir = tmp_path / "The Matrix (1999)"
    movie_dir.mkdir()
    elsewhere = MatchResult(api_id=1, api_title="The Matrix", api_year=1999, confidence=0.95, source="nowhere")

    with patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(elsewhere, [])):
        result = scraper.scrape_movie(movie_dir)

    assert _reasons(result) == [StepReason(StepReasonCode.SCRAPE_PROVIDERS_UNAVAILABLE, {"name": movie_dir.name})]


@pytest.mark.parametrize("folder_scrape", ["scrape_movie_folder", "scrape_tvshow_folder"])
def test_an_open_circuit_is_unavailability(scraper: Scraper, tmp_path: Path, folder_scrape: str) -> None:
    """No eligible provider before the folder is touched."""
    folder = tmp_path / "Film (2020)"
    folder.mkdir()

    with patch.object(scraper._registry, "chain", return_value=[]):
        result = getattr(scraper, folder_scrape)(folder)

    assert _reasons(result) == [StepReason(StepReasonCode.SCRAPE_PROVIDERS_UNAVAILABLE, {"name": folder.name})]


@pytest.mark.parametrize(
    ("folder_scrape", "scrape"), [("scrape_movie_folder", "scrape_movie"), ("scrape_tvshow_folder", "scrape_tvshow")]
)
@pytest.mark.parametrize(
    ("raised", "code", "params"),
    [
        (CircuitOpenError("tmdb", 30.0), StepReasonCode.SCRAPE_PROVIDERS_UNAVAILABLE, {}),
        (KeyError("missing"), StepReasonCode.SCRAPE_FAILED, {"errorClass": "KeyError"}),
    ],
)
def test_what_a_folder_scrape_raises_gives_its_code(
    scraper: Scraper,
    tmp_path: Path,
    folder_scrape: str,
    scrape: str,
    raised: Exception,
    code: StepReasonCode,
    params: dict[str, str],
) -> None:
    """A circuit opening mid-item is unavailability; anything else is a failure."""
    folder = tmp_path / "Film (2020)"
    folder.mkdir()

    with (
        patch.object(scraper._registry, "chain", return_value=[MagicMock()]),
        patch.object(scraper, "_follow_movie_resolver", None),
        patch.object(scraper, "_follow_tvdb_resolver", None),
        patch.object(scraper, scrape, side_effect=raised),
    ):
        result = getattr(scraper, folder_scrape)(folder)

    assert _reasons(result) == [StepReason(code, {"name": folder.name, **params})]


def test_a_folder_that_cannot_be_renamed_names_the_class(
    scraper: Scraper,
    tmp_path: Path,
    movie_data: dict[str, Any],
) -> None:
    """The canonical rename failed."""
    movie_dir = tmp_path / "The Matrix"
    movie_dir.mkdir()

    with (
        patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(_match(), [])),
        patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=movie_data),
        patch("pathlib.Path.rename", side_effect=PermissionError("denied")),
    ):
        result = scraper.scrape_movie(movie_dir)

    assert _reasons(result) == [
        StepReason(StepReasonCode.SCRAPE_RENAME_FAILED, {"name": movie_dir.name, "errorClass": "PermissionError"})
    ]


def test_a_movie_nfo_that_fails_names_the_class(
    scraper: Scraper,
    tmp_path: Path,
    movie_data: dict[str, Any],
) -> None:
    """The NFO generation raised."""
    movie_dir = tmp_path / "The Matrix (1999)"
    movie_dir.mkdir()

    with (
        patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(_match(), [])),
        patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=movie_data),
        patch.object(scraper._nfo, "generate_movie_nfo", side_effect=TypeError("field")),
    ):
        result = scraper.scrape_movie(movie_dir)

    assert _reasons(result) == [
        StepReason(
            StepReasonCode.SCRAPE_NFO_FAILED, {"name": movie_dir.name, "errorClass": "TypeError", "cause": "content"}
        )
    ]


# ---------------------------------------------------------------------------
# What went wrong beside a result (``ScrapeResult.warnings``)
# ---------------------------------------------------------------------------


def _movie_scraped(
    scraper: Scraper,
    movie_dir: Path,
    data: dict[str, Any],
    *extra: Any,
) -> ScrapeResult:
    """Scrape a movie with a confident match and no artwork to fetch.

    Args:
        scraper: The orchestrator.
        movie_dir: The movie folder.
        data: The provider's details.
        extra: Further patchers, entered after the base ones.

    Returns:
        The folder's result.
    """
    patchers = [
        patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(_match(), [])),
        patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=data),
        patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
        patch.object(scraper._artwork, "download_movie_artwork", return_value=[]),
        *extra,
    ]
    for patcher in patchers:
        patcher.start()
    try:
        return scraper.scrape_movie(movie_dir)
    finally:
        for patcher in reversed(patchers):
            patcher.stop()


def _warning_reasons(result: ScrapeResult) -> list[StepReason]:
    """Give the report's codes beyond the result's own action.

    Args:
        result: A scraped result carrying warnings.

    Returns:
        The reasons after the action's.
    """
    reasons = _reasons(result)
    assert reasons[0].code is StepReasonCode.SCRAPE_SCRAPED
    # The images have their own tests (``test_reliable_images.py``): none is served here.
    return [one for one in reasons[1:] if one.code is not StepReasonCode.SCRAPE_IMAGE_MISSING]


def test_a_partial_merge_is_counted(
    scraper: Scraper,
    tmp_path: Path,
    movie_data: dict[str, Any],
) -> None:
    """Two items stayed behind; the name is the folder the item now has."""
    movie_dir = tmp_path / "The Matrix"
    movie_dir.mkdir()
    (tmp_path / "The Matrix (1999)").mkdir()
    # R-2: the merge runs only once both folders' ids are read and equal.
    (movie_dir / "movie.nfo").write_text('<movie><uniqueid type="tmdb">603</uniqueid></movie>')
    (tmp_path / "The Matrix (1999)" / "movie.nfo").write_text('<movie><uniqueid type="tmdb">603</uniqueid></movie>')

    result = _movie_scraped(
        scraper,
        movie_dir,
        movie_data,
        patch("personalscraper.scraper.rename_service._merge_dirs", return_value=(1, 2)),
    )

    assert _warning_reasons(result) == [
        StepReason(StepReasonCode.SCRAPE_MERGE_INCOMPLETE, {"name": "The Matrix (1999)", "count": 2})
    ]


def test_a_video_not_renamed_names_the_file(
    scraper: Scraper,
    tmp_path: Path,
    movie_data: dict[str, Any],
) -> None:
    """The report's text stays as it was; the warning reaches it as a code."""
    movie_dir = tmp_path / "The Matrix (1999)"
    movie_dir.mkdir()
    (movie_dir / "raw.mkv").write_text("x")

    result = _movie_scraped(
        scraper, movie_dir, movie_data, patch("pathlib.Path.rename", side_effect=PermissionError("EACCES"))
    )

    assert _warning_reasons(result) == [
        StepReason(
            StepReasonCode.SCRAPE_VIDEO_RENAME_FAILED,
            {"name": movie_dir.name, "file": "raw.mkv", "errorClass": "PermissionError"},
        )
    ]
    assert _build_scrape_report([result]).warnings == []


def test_an_orphan_video_kept_names_the_file(
    scraper: Scraper,
    tmp_path: Path,
    movie_data: dict[str, Any],
) -> None:
    """A second video at the root, brought by a proven merge (R-1, R-2), that cannot be removed."""
    movie_dir = tmp_path / "The Matrix (1999)"
    movie_dir.mkdir()
    source = tmp_path / "The Matrix"
    source.mkdir()
    (movie_dir / "movie.nfo").write_text('<movie><uniqueid type="tmdb">603</uniqueid></movie>')
    (source / "source.nfo").write_text('<movie><uniqueid type="tmdb">603</uniqueid></movie>')
    canonical = movie_dir / "The Matrix.mkv"
    orphan = source / "old.mkv"
    orphan.write_text("old")
    os.utime(orphan, (1_000_000, 1_000_000))
    canonical.write_text("new, written last")

    with patch("personalscraper.scraper.movie_service._find_video_file", return_value=canonical):
        result = _movie_scraped(
            scraper, source, movie_data, patch("pathlib.Path.unlink", side_effect=PermissionError("EACCES"))
        )

    assert _warning_reasons(result) == [
        StepReason(
            StepReasonCode.SCRAPE_ORPHAN_VIDEO_KEPT,
            {"name": movie_dir.name, "file": "old.mkv", "errorClass": "PermissionError"},
        )
    ]


def test_artwork_that_fails_names_the_class(
    scraper: Scraper,
    tmp_path: Path,
    movie_data: dict[str, Any],
) -> None:
    """The download raised after the NFO was written."""
    movie_dir = tmp_path / "The Matrix (1999)"
    movie_dir.mkdir()

    with (
        patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(_match(), [])),
        patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=movie_data),
        patch.object(scraper._artwork, "download_movie_artwork", side_effect=requests.ConnectionError("url?key=x")),
    ):
        result = scraper.scrape_movie(movie_dir)

    assert _warning_reasons(result) == [
        StepReason(StepReasonCode.SCRAPE_ARTWORK_FAILED, {"name": movie_dir.name, "errorClass": "ConnectionError"})
    ]


def test_an_artwork_recovery_that_fails_names_the_class(tmp_path: Path) -> None:
    """A valid NFO whose missing artwork cannot be fetched again."""
    nfo = tmp_path / "Film.nfo"
    nfo.write_text('<movie><uniqueid type="tmdb">603</uniqueid></movie>')
    registry = MagicMock()
    registry.get.return_value.get_movie.side_effect = ConnectionError("down")
    result = ScrapeResult(media_path=tmp_path, media_type="movie", action="skipped_already_done")

    recover_artwork(nfo, tmp_path, result, kind="movie", registry=registry, artwork=MagicMock(), patterns=MagicMock())

    assert _reasons(result)[1:] == [
        StepReason(
            StepReasonCode.SCRAPE_ARTWORK_RECOVERY_FAILED, {"name": tmp_path.name, "errorClass": "ConnectionError"}
        )
    ]


@pytest.mark.parametrize("action", ["scraped", "artwork_recovered", "skipped_already_done"])
@pytest.mark.parametrize(
    "code",
    [
        StepReasonCode.SCRAPE_IMAGE_MISSING,
        StepReasonCode.SCRAPE_IMAGE_STAND_IN,
        StepReasonCode.SCRAPE_ARTWORK_RECOVERY_FAILED,
    ],
)
def test_a_poster_to_come_is_no_item_in_error(tmp_path: Path, action: str, code: StepReasonCode) -> None:
    """The medium is filed without it, it is said, and it is asked again by itself: the run ended well.

    Contract: a run whose only lack is a poster to come is not said to have ended with an item in error.
    """
    result = ScrapeResult(media_path=tmp_path, media_type="movie", action=action)
    result.reasons.append(StepReason(code, {"part": "poster"}))

    report = _build_scrape_report([result])

    assert (report.error_count, [one.code for one in report.reasons if one.code is code]) == (0, [code])


@pytest.mark.parametrize("season_pack", [False, True])
def test_an_episode_nfo_that_fails_names_the_episode(tmp_path: Path, season_pack: bool) -> None:
    """One code per episode NFO that could not be written, a season pack's included."""
    show = tmp_path / "Show"
    show.mkdir()
    video = show / "v.mkv"
    video.write_bytes(b"x")
    mixin = _make_mixin()
    mixin._nfo.generate_episode_nfo.side_effect = ValueError("xml")  # type: ignore[union-attr]
    info: dict[str, Any] = {"season": 2, "episode": 3, "api_title": "T", "still_path": ""}
    if season_pack:
        info |= {"is_season_pack": True, "episode_end": 9}
    reasons: list[StepReason] = []

    warnings = mixin._generate_episode_nfos({video: info}, show, {"name": "Show"}, reasons=reasons)

    assert len(warnings) == 1
    assert reasons == [
        StepReason(
            StepReasonCode.SCRAPE_EPISODE_NFO_FAILED,
            {"part": "episode_nfo", "season": 2, "episode": 3, "errorClass": "ValueError"},
        )
    ]


def test_a_taken_destination_names_both_paths_and_the_count(scraper: Scraper, tmp_path: Path) -> None:
    """One code per skipped episode, then the count, as the two text lines say."""
    result = _scrape(scraper, _show_with_a_taken_destination(tmp_path))

    name = result.media_path.name
    assert _warning_reasons(result) == [
        StepReason(
            StepReasonCode.SCRAPE_EPISODE_EXISTS,
            {
                "name": name,
                "file": "Fallout.S01.REPACK/Fallout.S01E01.REPACK.mkv",
                "destination": "Saison 01/S01E01 - The End.mkv",
            },
        ),
        StepReason(StepReasonCode.SCRAPE_EPISODES_NOT_RENAMED, {"name": name, "count": 1}),
    ]


def test_unmatched_episodes_are_listed(scraper: Scraper, tmp_path: Path) -> None:
    """No video moved into a season folder: the files are named."""
    show = tmp_path / "Fallout (2024)"
    show.mkdir()
    (show / "loose.mkv").write_text("x")

    result = _scrape(scraper, show)

    assert _warning_reasons(result) == [
        StepReason(StepReasonCode.SCRAPE_EPISODES_UNMATCHED, {"name": result.media_path.name, "files": ["loose.mkv"]})
    ]
