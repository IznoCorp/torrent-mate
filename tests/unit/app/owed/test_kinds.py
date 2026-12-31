"""The two kinds known: the trailer through the download's own words, and the titles of a show through its rescrape."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from personalscraper.api.metadata._base import EpisodeInfo, SeasonDetails
from personalscraper.app.owed import trailer
from personalscraper.app.owed.episode_titles import EPISODE_TITLES
from personalscraper.app.owed.model import DAY_S, HOUR_S, Outcome, OwedContext, OwedMedium, medium_keys
from personalscraper.app.owed.trailer import TRAILER
from personalscraper.core.event_bus import EventBus
from personalscraper.indexer.library_view import LibraryIndex

from .conftest import Library


def _medium(library: Library, item_id: int, folder: Path) -> OwedMedium:
    """A medium as a pass hands it.

    Args:
        library: The library.
        item_id: Its row.
        folder: Its folder.

    Returns:
        It.
    """
    with LibraryIndex(library.index.path).reader() as reader:
        item = next(one for one in reader.live_items() if one.item_id == item_id)
    return OwedMedium(medium_keys(item.kind, dict(item.ids)), item, folder)


def _context(library: Library, registry: Any = None) -> OwedContext:
    """What a try may use.

    Args:
        library: The library.
        registry: The providers.

    Returns:
        It.
    """
    return OwedContext(library.config, registry, EventBus(), library.rescrapes.append, MagicMock())


@pytest.mark.parametrize(
    ("results", "failures", "outcome"),
    [
        ([("downloaded", "downloaded")], [], Outcome.OBTAINED),
        ([("already_present", "already_present_on_disk")], [], Outcome.OBTAINED),
        ([("no_trailer", "no_trailer")], [("no_trailer", "")], Outcome.NOTHING),
        ([("bot_detected", "bot_detected")], [("bot_detected", "sign in")], Outcome.REFUSED),
        ([("deferred", "youtube_paused")], [], Outcome.REFUSED),
        ([("error", "circuit_open")], [("circuit_open", "open")], Outcome.REFUSED),
        ([("error", "http_error")], [("http_error", "403")], Outcome.FAILED),
        ([("error", "ytdlp_error")], [("ytdlp_error", "gone")], Outcome.FAILED),
        ([("skipped", "skipped_by_filter")], [], Outcome.BLOCKED),
        ([], [("unanswered", "TMDB 503")], Outcome.UNANSWERED),
        ([], [("error", "TypeError: unexpected keyword")], Outcome.FAILED),
        ([], [], Outcome.FAILED),
    ],
)
def test_the_downloads_words_say_whether_a_try_was_spent(
    library: Library,
    monkeypatch: pytest.MonkeyPatch,
    results: list[tuple[str, str]],
    failures: list[tuple[str, str]],
    outcome: Outcome,
) -> None:
    """Asked for the filed folder alone, by every id the medium has."""
    item, folder = library.movie("Film", "1")
    asked: list[Any] = []

    class _Download:
        def __init__(self, *_args: object, **_options: object) -> None:
            self.item_results = [(str(folder), *result) for result in results]
            self.failed_items = [("key", *failure) for failure in failures]

        def run(self, items: list[Any]) -> None:
            asked.extend(items)

    monkeypatch.setattr(trailer, "TrailersOrchestrator", _Download)

    attempt = TRAILER.obtain(_context(library), _medium(library, item, folder))

    assert attempt.outcome is outcome
    [one] = asked
    assert (one.path, one.media_type, one.tmdb_id, one.nfo_path) == (folder, "movie", "1", folder / "Film.nfo")


def test_the_trailer_is_missing_until_the_placement_rule_finds_one(library: Library) -> None:
    """The one rule of the disk, for a film."""
    item, folder = library.movie("Film", "1")
    medium = _medium(library, item, folder)
    assert TRAILER.lacks is not None

    assert TRAILER.lacks(library.config, medium) is True
    (folder / "Film-trailer.mp4").write_bytes(b"x" * 200_000)
    assert TRAILER.lacks(library.config, medium) is False
    assert TRAILER.lacks(library.config, OwedMedium(medium.keys, medium.item, folder / "gone")) is None


def test_the_trailers_ladder_is_the_configured_days_after_two_tries_the_same_day(library: Library) -> None:
    """« None found » is never asked while the finder still remembers its answer.

    Design: docs/reference/trailers.md#after-the-filing
    Contract: « None found » is never asked while the finder still remembers its answer.
    """
    assert TRAILER.retries(library.config) == (3 * HOUR_S, 12 * HOUR_S, DAY_S, 7 * DAY_S, 30 * DAY_S)
    assert TRAILER.none_found(library.config) == (8 * DAY_S, 8 * DAY_S, 30 * DAY_S)


def _show(library: Library, *names: str) -> tuple[int, Path]:
    """File a show of one season.

    Args:
        library: The library.
        *names: Its episodes' files.

    Returns:
        Its row and its folder.
    """
    item = library.index.item("Orbit", kind="show", tvdb="501", created=int(library.now))
    library.index.episodes(item, 1, range(1, len(names) + 1), folder="series/Orbit/Saison 01")
    season = library.root / "series" / "Orbit" / "Saison 01"
    season.mkdir(parents=True)
    for name in names:
        (season / name).write_bytes(b"episode")
    return item, season.parent


def _tvdb(**facts: Any) -> Any:
    """A registry whose TVDB lists one episode, « Le Départ ».

    Args:
        **facts: What differs in it.

    Returns:
        The registry.
    """
    listed = EpisodeInfo(**{"season_number": 1, "episode_number": 1, "title": "Le Départ", **facts})
    details = SeasonDetails(provider="tvdb", tv_id="501", season_number=1, episodes=[listed])
    client = SimpleNamespace(get_series_episodes=lambda _series, _season: details)
    return SimpleNamespace(get=lambda _name: client)


def test_a_show_named_in_another_language_is_rescraped_then_owed_nothing(library: Library) -> None:
    """The rename is the rescrape's; the next try only looks."""
    item, folder = _show(library, "S01E01 - The Departure.mkv")
    medium = _medium(library, item, folder)

    first = EPISODE_TITLES.obtain(_context(library, _tvdb()), medium)
    season = folder / "Saison 01"
    (season / "S01E01 - The Departure.mkv").rename(season / "S01E01 - Le Départ.mkv")
    second = EPISODE_TITLES.obtain(_context(library, _tvdb()), medium)

    assert (first.outcome, second.outcome) == (Outcome.ASKED, Outcome.OBTAINED)
    assert library.rescrapes == [item]


def test_a_list_that_still_does_not_answer_spends_no_try(library: Library) -> None:
    """TVDB down is down for every show."""
    item, folder = _show(library, "S01E01 - The Departure.mkv")
    medium = _medium(library, item, folder)

    attempt = EPISODE_TITLES.obtain(_context(library, _tvdb(title_fallback=True, title_unread=True)), medium)

    assert attempt.outcome is Outcome.REFUSED
    assert library.rescrapes == []


def test_a_language_that_has_no_title_leaves_the_filed_one(library: Library) -> None:
    """The list answered and does not name it: nothing more will come."""
    item, folder = _show(library, "S01E01 - The Departure.mkv")

    attempt = EPISODE_TITLES.obtain(
        _context(library, _tvdb(title="Other", title_fallback=True)), _medium(library, item, folder)
    )

    assert attempt.outcome is Outcome.OBTAINED
    assert library.rescrapes == []


def test_a_season_whose_trailers_folder_is_empty_is_owed_its_trailer(library: Library) -> None:
    """``trailers remove-vertical`` leaves the folder behind: the season lacks it, the show's own being there."""
    item, _folder = library.movie("Film", "1")
    show = library.root / "series" / "Tin Roof"
    medium = _show_medium(library, item, show)
    (show / "Trailers").mkdir(parents=True)
    (show / "Trailers" / "Tin Roof.mp4").write_bytes(b"v")
    season = show / "Saison 01"
    season.mkdir()
    assert TRAILER.lacks is not None
    assert TRAILER.lacks(library.config, medium) is False
    (season / "Trailers").mkdir()
    assert TRAILER.lacks(library.config, medium) is True
    (season / "Trailers" / "Tin Roof - Saison 01.webm").write_bytes(b"v")
    assert TRAILER.lacks(library.config, medium) is False
    # A season's folder spelled otherwise is not where a trailer would be written: it is not owed for ever.
    (show / "Season 02" / "Trailers").mkdir(parents=True)
    assert TRAILER.lacks(library.config, medium) is False


def test_seasons_that_cannot_be_read_spend_no_try(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    """A disk that answers badly blocks the medium."""
    item, _folder = library.movie("Film", "1")
    medium = _show_medium(library, item, library.root / "series" / "Gone")

    assert TRAILER.obtain(_context(library), medium).outcome is Outcome.BLOCKED


@pytest.mark.parametrize(
    ("show_there", "said", "asked_seasons", "outcome"),
    [
        (True, ["downloaded"], [1], Outcome.OBTAINED),
        (False, ["downloaded", "downloaded"], [None, 1], Outcome.OBTAINED),
        (False, ["no_trailer", "downloaded"], [None, 1], Outcome.NOTHING),
        (False, ["downloaded", "no_trailer"], [None, 1], Outcome.NOTHING),
        # A refusal ends the try: the rest waits with it.
        (False, ["bot_detected", "downloaded"], [None], Outcome.REFUSED),
    ],
)
def test_each_season_owed_is_asked_beside_the_show(
    library: Library,
    monkeypatch: pytest.MonkeyPatch,
    show_there: bool,
    said: list[str],
    asked_seasons: list[int | None],
    outcome: Outcome,
) -> None:
    """One download for each trailer missing; the try ends with the first that did not come."""
    item, _folder = library.movie("Film", "1")
    show = library.root / "series" / "Tin Roof"
    medium = _show_medium(library, item, show)
    (show / "Saison 01" / "Trailers").mkdir(parents=True)
    if show_there:
        (show / "Trailers").mkdir()
        (show / "Trailers" / "Tin Roof.mp4").write_bytes(b"v")
    asked: list[int | None] = []
    answers = iter(said)

    class _Download:
        def __init__(self, *_args: object, **_options: object) -> None:
            self.item_results: list[tuple[str, str, str | None]] = []
            self.failed_items: list[tuple[str, str, str]] = []

        def run(self, items: list[Any]) -> None:
            asked.extend(one.season_number for one in items)
            word = next(answers)
            self.item_results = [("key", word, word)]

    monkeypatch.setattr(trailer, "TrailersOrchestrator", _Download)

    attempt = TRAILER.obtain(_context(library), medium)

    assert attempt.outcome is outcome
    assert attempt.came is ("downloaded" in said[: len(asked_seasons)])
    assert asked == asked_seasons


def _show_medium(library: Library, item_id: int, folder: Path) -> OwedMedium:
    """A show at *folder*, its ids those of the film row given.

    Args:
        library: The library.
        item_id: The row.
        folder: The show's folder.

    Returns:
        It.
    """
    from dataclasses import replace

    medium = _medium(library, item_id, folder)
    return replace(medium, item=replace(medium.item, kind="show"))
