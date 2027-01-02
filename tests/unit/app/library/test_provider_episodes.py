"""The sheet of a show the library does not hold lists its seasons' dates and episodes, read from the provider.

The aired catalogue is filled for the library's shows only: « The Dick Van Dyke Show », ended in 1966, said its airing
unknown of each season and listed no episode (read on the preprod, 2026-12-27).
"""

from __future__ import annotations

import threading
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date

import pytest

from personalscraper.api.metadata._base import EpisodeInfo, MediaDetails, SeasonInfo
from personalscraper.app.errors import AppUnavailable, RefusalCode
from personalscraper.app.library.provider_episodes import EPISODES_MAX, EPISODES_TTL_S, FAILED_TTL_S, ProviderEpisodes
from personalscraper.core.identity import MediaRef
from tests.unit.app.library.world import World, catalogued

_ENDED = MediaDetails(
    provider="tvdb",
    provider_id="393159",
    title="Ended Long Ago",
    year=1961,
    seasons=[SeasonInfo(season_number=1, episode_count=2), SeasonInfo(season_number=2, episode_count=1)],
)

_EPISODES = [
    EpisodeInfo(episode_number=1, title="Pilot", air_date="1961-10-03", season_number=1),
    EpisodeInfo(episode_number=2, title="Second", air_date="1961-10-10", season_number=1),
    EpisodeInfo(episode_number=1, title="Never Named One", air_date="1962-09-26", season_number=2),
]


@dataclass
class WholeShow:
    """A client that answers every episode of a show at once, or fails as told."""

    down: bool = False
    asked: list[tuple[str, tuple[int, ...]]] = field(default_factory=list)

    def get_every_episode(self, series_id: str | int, seasons: Sequence[int]) -> list[EpisodeInfo]:
        """Answer the show's episodes."""
        self.asked.append((str(series_id), tuple(seasons)))
        if self.down:
            raise ConnectionError("provider down")
        return _EPISODES


def _serving(world: World, *, down: bool = False) -> WholeShow:
    """Give the world's TVDB client the show, and its episodes at once."""
    world.tvdb.shows["393159"] = _ENDED
    whole = WholeShow(down=down)
    world.tvdb.get_every_episode = whole.get_every_episode  # type: ignore[attr-defined]
    return whole


def test_the_sheet_names_each_seasons_first_date_and_lists_its_episodes(world: World) -> None:
    """The seasons are dated and their episodes named, though no catalogue of the show is kept."""
    _serving(world)

    sheet = world.sheets.read_sheet(world.actor, MediaRef(tvdb_id=393159), "show")

    assert sheet.seasons is not None and sheet.episodes is not None
    assert [(one.number, one.air_date) for one in sheet.seasons] == [(1, date(1961, 10, 3)), (2, date(1962, 9, 26))]
    assert [one.title for one in sheet.episodes[1]] == ["Pilot", "Second"]


def test_the_seasons_read_counts_what_aired_and_the_provider_is_asked_once(world: World) -> None:
    """Both reads of one sheet stand on one question; nothing is said held."""
    whole = _serving(world)

    world.sheets.read_sheet(world.actor, MediaRef(tvdb_id=393159), "show")
    facts = world.library.read_seasons(world.actor, MediaRef(tvdb_id=393159), "show")

    assert dict(facts.aired) == {1: 2, 2: 1}
    assert dict(facts.owned) == {}
    assert whole.asked == [("393159", (1, 2))]


def test_a_provider_that_does_not_answer_leaves_the_dates_unknown_and_the_sheet_open(world: World) -> None:
    """The sheet still answers, as before; the read that failed is not made again at once."""
    whole = _serving(world, down=True)

    sheet = world.sheets.read_sheet(world.actor, MediaRef(tvdb_id=393159), "show")

    assert sheet.episodes is None and sheet.seasons is not None
    with pytest.raises(AppUnavailable) as refused:
        world.library.read_seasons(world.actor, MediaRef(tvdb_id=393159), "show")
    assert refused.value.code is RefusalCode.PROVIDER_UNAVAILABLE, "an empty list said the show had no season"
    assert len(whole.asked) == 1

    world.clock[0] += FAILED_TTL_S + 1
    whole.down = False
    assert len(world.library.read_seasons(world.actor, MediaRef(tvdb_id=393159), "show").seasons) == 2
    assert world.sheets.read_sheet(world.actor, MediaRef(tvdb_id=393159), "show").episodes is not None


def test_a_provider_that_lists_no_episode_is_not_said_silent(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """It answered: refused, the read would be asked again for ever."""
    _serving(world)
    monkeypatch.setitem(globals(), "_EPISODES", [])

    assert world.library.read_seasons(world.actor, MediaRef(tvdb_id=393159), "show").seasons == ()


@pytest.mark.parametrize(
    ("status", "aired", "missing"), [("Ended", {1: 3, 2: 1}, (1, 2, 3)), ("Continuing", {1: 2, 2: 1}, (1, 2))]
)
def test_an_undated_episode_of_a_show_not_held_is_counted_once_it_is_over(
    world: World, monkeypatch: pytest.MonkeyPatch, status: str, aired: dict[int, int], missing: tuple[int, ...]
) -> None:
    """No catalogue is kept of it: what its provider answers is counted by the same rule."""
    _serving(world)
    world.tvdb.shows["393159"] = replace(_ENDED, series_status=status)
    forgotten = replace(_EPISODES[0], episode_number=3, season_number=1, air_date="")
    monkeypatch.setitem(globals(), "_EPISODES", [*_EPISODES, forgotten])

    facts = world.library.read_seasons(world.actor, MediaRef(tvdb_id=393159), "show")

    assert dict(facts.aired) == aired
    assert dict(facts.missing)[1] == missing


def test_a_slow_provider_does_not_hold_the_sheet(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """The sheet opens without the episodes; its seasons' read waits for them, and the next sheet has them."""
    monkeypatch.setattr("personalscraper.app.library.sheets.SHEET_WAIT_S", 0.01)
    whole = _serving(world)
    answers = threading.Event()

    def slow(series_id: str | int, seasons: Sequence[int]) -> list[EpisodeInfo]:
        """Answer once told to."""
        answers.wait(5)
        return whole.get_every_episode(series_id, seasons)

    world.tvdb.get_every_episode = slow  # type: ignore[attr-defined]

    assert world.sheets.read_sheet(world.actor, MediaRef(tvdb_id=393159), "show").episodes is None
    answers.set()
    facts = world.library.read_seasons(world.actor, MediaRef(tvdb_id=393159), "show")

    assert dict(facts.aired) == {1: 2, 2: 1}
    assert world.sheets.read_sheet(world.actor, MediaRef(tvdb_id=393159), "show").episodes is not None
    assert len(whole.asked) == 1


def test_a_kept_catalogue_is_read_before_the_provider(world: World) -> None:
    """A show the library held once keeps its catalogue: the provider is asked nothing."""
    whole = _serving(world)
    catalogued(world.store, "tvdb", "393159", {1: [date(1961, 10, 3)]})

    facts = world.library.read_seasons(world.actor, MediaRef(tvdb_id=393159), "show")

    assert dict(facts.aired) == {1: 1}
    assert whole.asked == []


def test_a_held_show_is_never_read_this_way(world: World) -> None:
    """Its catalogue is the refresh's: a held show never catalogued stays « unknown », as its row in the list."""
    whole = _serving(world)
    show = world.index.item("Ended Long Ago", kind="show", tvdb="393159")
    world.index.episodes(show, 1, [1])

    assert world.sheets.read_sheet(world.actor, MediaRef(tvdb_id=393159), "show").episodes is None
    assert whole.asked == []


def test_what_is_kept_is_bounded_and_expires() -> None:
    """At most :data:`EPISODES_MAX` shows, for :data:`EPISODES_TTL_S`."""
    whole = WholeShow()
    now = [0.0]

    class One:
        """A lookup that answers one client."""

        def get(self, provider: str) -> object:
            """Answer the client."""
            return whole

    episodes = ProviderEpisodes(One(), lambda: now[0])  # type: ignore[arg-type]
    for show in range(EPISODES_MAX + 1):
        episodes.read("tvdb", str(show), [1])
    episodes.read("tvdb", str(EPISODES_MAX), [1])
    assert len(whole.asked) == EPISODES_MAX + 1
    episodes.read("tvdb", "0", [1])  # the oldest left
    assert len(whole.asked) == EPISODES_MAX + 2
    now[0] = EPISODES_TTL_S + 1
    episodes.read("tvdb", "0", [1])
    assert len(whole.asked) == EPISODES_MAX + 3


def test_an_undated_episode_is_kept_undated(world: World) -> None:
    """A provider that names no date says none: the episode is listed, and never counted aired."""
    whole = _serving(world)
    undated = [replace(_EPISODES[0], air_date="")]
    world.tvdb.get_every_episode = lambda series_id, seasons: undated  # type: ignore[attr-defined]

    facts = world.library.read_seasons(world.actor, MediaRef(tvdb_id=393159), "show")

    assert dict(facts.aired) == {1: None}
    assert whole.asked == []
