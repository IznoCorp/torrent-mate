"""What a follow rule asks for by itself: only once released, within the week, and never against a word since given.

Each case is one the independent reading of the first version broke: the rule of the start of the run acted on,
back catalogues asked for after a widening, eight films of one day in one week, a title held or refused under
another id, a run ended by one rule's fault.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from personalscraper.acquire.domain import FollowedSeries
from personalscraper.acquire.follow_rules import RuleKinds, RuleMatch, RuleRequest
from personalscraper.api._contracts import ApiError, CircuitOpenError
from personalscraper.api.metadata._tmdb_catalogue import CatalogueTitle, CatalogueTitles, ShowFacts
from personalscraper.app.acquisition.follow_rules import RuleChange, RuleDraft
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.acquisition.rejection_repository import AccountRejections
from personalscraper.app.errors import AppNotFound, AppUnavailable, RefusalCode
from personalscraper.core.identity import MediaRef
from tests.acquire.test_follow_rules import PosedCatalogue, film, show
from tests.unit.app.acquisition.follow_world import ALICE, BOB, actor
from tests.unit.app.acquisition.test_follow_rules import _DAY, RulesWorld, _id, _iso


@pytest.fixture
def world(tmp_path: Path) -> Iterator[RulesWorld]:
    """A world of the test's own."""
    built = RulesWorld(tmp_path)
    try:
        yield built
    finally:
        built.close()


def _run(world: RulesWorld, days: int = 1) -> int:
    """Let days go by, the job run on each.

    Args:
        world: The world.
        days: How many.

    Returns:
        How many titles the rules asked for.
    """
    asked = 0
    for _ in range(days):
        world.next_day()
        asked += world.rules.refresh().requested
    return asked


def _waiting(world: RulesWorld, rule_id: int) -> list[int]:
    """The TMDB ids of a rule's titles that wait for the next week."""
    return sorted(one.match.tmdb_id for one in world.rules.matches(actor(ALICE), rule_id).matches if one.waiting)


class TestTheRuleOfNow:
    """What the person changed since the run started is obeyed."""

    @pytest.mark.parametrize("how", ["off", "paused", "deleted", "narrowed"])
    def test_a_rule_changed_during_its_own_run_asks_for_nothing(self, world: RulesWorld, how: str) -> None:
        """Changed while the provider is read: the rule read at the start is no longer the one that stands."""
        world.catalogue = PosedCatalogue(film(1, released=_iso(3)))
        rule_id = world.made(auto_per_week=5)
        world.clock += 5 * _DAY
        real, told = world.catalogue.studio_titles, []

        def changed_meanwhile(*args: object, **more: object) -> CatalogueTitles:
            """Change the rule at the first page, then answer."""
            if not told:
                told.append(how)
                me = actor(ALICE)
                if how == "deleted":
                    world.rules.remove(me, rule_id)
                elif how == "off":
                    world.rules.update(me, rule_id, RuleChange({"auto_per_week"}, auto_per_week=None))
                elif how == "paused":
                    world.rules.update(me, rule_id, RuleChange({"paused"}, paused=True))
                else:
                    world.rules.update(me, rule_id, RuleChange({"since_year"}, since_year=2090))
            return real(*args, **more)  # type: ignore[arg-type]

        world.catalogue.studio_titles = changed_meanwhile  # type: ignore[method-assign]
        assert world.rules.refresh().requested == 0
        assert world.followed() == []

    @pytest.mark.parametrize("how", ["off", "paused", "deleted"])
    def test_a_rule_changed_at_the_very_request_asks_for_nothing(self, world: RulesWorld, how: str) -> None:
        """The rule is read again in the transaction that makes the follow: nothing is left half done."""
        world.catalogue = PosedCatalogue(film(1, released=_iso(3)))
        rule_id = world.made(auto_per_week=5)
        world.clock += 5 * _DAY
        real = world.follows._film_release

        def changed_meanwhile(key: AcquisitionKey) -> object:
            """Change the rule while the film's release is read, just before the follow's transaction."""
            with closing(sqlite3.connect(world.acquire_db)) as conn, conn:
                conn.execute(
                    {
                        "off": "UPDATE follow_rule SET auto_per_week = NULL, auto_since = NULL",
                        "paused": "UPDATE follow_rule SET paused = 1",
                        "deleted": "UPDATE follow_rule SET deleted_at = 1",
                    }[how]
                )
            return real(key)

        world.follows._film_release = changed_meanwhile  # type: ignore[method-assign, assignment]
        assert world.rules.refresh().requested == 0
        assert world.followed() == []
        assert rule_id

    def test_a_title_refused_at_the_very_request_is_not_asked_for(self, world: RulesWorld) -> None:
        """The person refuses it while its release is read."""
        world.catalogue = PosedCatalogue(film(1, released=_iso(3)))
        rule_id = world.made(auto_per_week=5)
        world.clock += 5 * _DAY
        real = world.follows._film_release

        def refused_meanwhile(key: AcquisitionKey) -> object:
            """Refuse the film just before the follow's transaction."""
            world.rules.refuse(actor(ALICE), rule_id, "movie:tmdb:1")
            return real(key)

        world.follows._film_release = refused_meanwhile  # type: ignore[method-assign, assignment]
        assert world.rules.refresh().requested == 0
        assert (world.followed(), world.states(rule_id)) == ([], {1: "refused"})

    def test_an_edit_never_undoes_a_pause_made_meanwhile(self, world: RulesWorld) -> None:
        """An edit writes what it names, over the rule as it stands when it is written."""
        rule_id = world.made()
        real, told = world.catalogue.studio_titles, []

        def paused_meanwhile(*args: object, **more: object) -> CatalogueTitles:
            """Pause the rule while the edit reads the provider."""
            if not told:
                told.append(1)
                world.rules.update(actor(ALICE), rule_id, RuleChange({"paused"}, paused=True))
            return real(*args, **more)  # type: ignore[arg-type]

        world.catalogue.studio_titles = paused_meanwhile  # type: ignore[method-assign]
        view = world.rules.update(actor(ALICE), rule_id, RuleChange({"since_year"}, since_year=1990))
        assert (view.rule.paused, view.rule.since_year) == (True, 1990)


class TestFutureOnly:
    """« Automatic » starts from now for all a rule covers, whenever it comes to cover more."""

    def test_a_kind_added_asks_for_none_of_its_released_titles(self, world: RulesWorld) -> None:
        """Shows out between the day it was allowed and the day they were added are proposed."""
        world.catalogue = PosedCatalogue(
            film(1), show(2, released=_iso(5)), show(3, released=_iso(9)), facts=_facts(2, 3)
        )
        rule_id = world.made(auto_per_week=5)
        world.clock += 200 * _DAY
        world.rules.update(actor(ALICE), rule_id, RuleChange({"kinds"}, kinds="both"))
        assert _run(world) == 0
        assert world.states(rule_id) == {1: "proposed", 2: "proposed", 3: "proposed"}

    def test_an_earlier_year_asks_for_none_of_its_released_titles(self, world: RulesWorld) -> None:
        """Lowered or taken away."""
        world.catalogue = PosedCatalogue(film(2, released=_iso(5)))
        rule_id = world.made(auto_per_week=5, since_year=2050)
        world.clock += 200 * _DAY
        for year in (2040, None):
            world.rules.update(actor(ALICE), rule_id, RuleChange({"since_year"}, since_year=year))
            assert _run(world) == 0
        assert world.states(rule_id) == {2: "proposed"}

    def test_narrowing_keeps_the_day_it_was_allowed(self, world: RulesWorld) -> None:
        """A title still covered, out since then, is still asked for."""
        world.catalogue = PosedCatalogue(film(2, released=_iso(5)))
        rule_id = world.made(auto_per_week=5, since_year=2000)
        world.clock += 6 * _DAY
        world.rules.update(actor(ALICE), rule_id, RuleChange({"since_year"}, since_year=2020))
        assert _run(world) == 1


class TestTheWeek:
    """The number bounds what is downloaded in a week, not the day it is asked."""

    def test_nothing_is_asked_before_its_release(self, world: RulesWorld) -> None:
        """A film followed ahead would download the day it comes out, whatever the week holds."""
        world.catalogue = PosedCatalogue(film(1, released=_iso(4)))
        world.made(auto_per_week=2)
        assert _run(world, 3) == 0
        assert _run(world) == 1

    def test_eight_films_of_one_day_are_spread_over_four_weeks(self, world: RulesWorld) -> None:
        """Two a week whatever comes out the same day; the others say they wait."""
        world.catalogue = PosedCatalogue(*(film(n, released=_iso(5)) for n in range(1, 9)))
        rule_id = world.made(auto_per_week=2)
        by_day: list[int] = []
        for _ in range(35):
            by_day.append(_run(world))
            if len(world.followed()) == 2:
                assert _waiting(world, rule_id) == [3, 4, 5, 6, 7, 8]
        assert sorted(world.followed()) == list(range(1, 9))
        assert max(sum(by_day[start : start + 7]) for start in range(len(by_day))) == 2
        assert _waiting(world, rule_id) == []

    def test_the_week_is_the_account_s_over_all_its_rules(self, world: RulesWorld) -> None:
        """Deleting a rule and stating it again, or a second rule, gives no second week."""
        world.catalogue = PosedCatalogue(*(film(n, released=_iso(3)) for n in range(1, 9)))
        rule_id = world.made(auto_per_week=2)
        assert _run(world, 3) == 2
        world.rules.remove(actor(ALICE), rule_id)
        world.catalogue.titles += tuple(film(n, released=_iso(5)) for n in range(20, 25))
        world.made(auto_per_week=2)
        world.made(value="2", auto_per_week=2)
        assert _run(world, 3) == 0

    def test_a_show_counts_one_for_each_season_that_starts(self, world: RulesWorld) -> None:
        """A season of a show it asked for takes a place of the week it starts in."""
        world.catalogue = PosedCatalogue(show(1, released=_iso(2)), facts=_facts(1))
        rule_id = _id(world.rules.create(actor(ALICE), RuleDraft("studio", "1", kinds="show", auto_per_week=2)))
        assert _run(world, 2) == 1
        world.clock += 60 * _DAY
        assert _used(world, rule_id) == 0
        (followed_id,) = _follow_ids(world)
        world.aired(followed_id, [(1, 1, _iso(2)), *((2, number, _iso(62)) for number in (1, 2, 3))])
        assert _used(world, rule_id) == 0  # none of it is asked for yet
        for number in (1, 2, 3):
            world.episode(followed_id, 2, number, "pending")
        assert _used(world, rule_id) == 1

    def test_a_season_searched_again_takes_no_place_again(self, world: RulesWorld) -> None:
        """A copy rejected, or a search taken up again, dates its row anew: the season started long before."""
        world.catalogue = PosedCatalogue(show(1, released=_iso(1)), facts=_facts(1))
        rule_id = _shows(world, auto_per_week=2)
        assert _run(world) == 1
        (followed_id,) = _follow_ids(world)
        world.aired(followed_id, [(1, 1, _iso(1)), (2, 1, _iso(20))])
        again = world.episode(followed_id, 1, 1, "grabbed")
        left = world.episode(followed_id, 2, 1, "abandoned")
        world.clock += 40 * _DAY
        assert world.store.wanted.requeue_for_reswitch(again, f"{again:040x}", int(world.clock))
        assert world.store.wanted.resurrect(left, int(world.clock))
        assert _used(world, rule_id) == 0

    def test_a_show_counts_the_seasons_out_before_it_is_asked_for(self, world: RulesWorld) -> None:
        """Two of two leave no place for the film out after it; both places are freed together."""
        world.catalogue = PosedCatalogue(show(1, released=_iso(2)), film(2, released=_iso(3)), facts=_facts(1))
        world.seasons[1] = 2
        rule_id = _shows(world, auto_per_week=2, kinds="both")
        assert _run(world, 2) == 1
        assert _used(world, rule_id) == 2
        assert _run(world, 6) == 0
        assert _waiting(world, rule_id) == [2]
        assert _run(world, 2) == 1

    def test_a_show_that_does_not_fit_keeps_its_turn(self, world: RulesWorld) -> None:
        """A film out after it does not take the place it waits for; what is taken never passes the number."""
        world.catalogue = PosedCatalogue(
            film(1, released=_iso(1)), show(2, released=_iso(2)), *_films_out(3, 9, day=3), facts=_facts(2)
        )
        world.seasons[2] = 2
        rule_id = _shows(world, auto_per_week=2, kinds="both")
        used = []
        for _ in range(12):
            _run(world)
            used.append(_used(world, rule_id))
            if _titles(world) == ["Film 1"] and len(used) > 3:
                assert _waiting(world, rule_id) == [2, *range(3, 9)]
        assert _titles(world)[:2] == ["Film 1", "Show 2"]
        assert max(used) == 2

    def test_a_show_of_more_seasons_than_the_number_is_left_to_the_person(self, world: RulesWorld) -> None:
        """It is never asked for by itself, says why, holds nothing back, and costs one read."""
        world.catalogue = PosedCatalogue(show(1, released=_iso(1)), film(2, released=_iso(1)), facts=_facts(1))
        read: list[int] = []
        real = world.rules._seasons_out

        def counted(ref: MediaRef, title: str, today: date) -> int | None:
            """Record the read."""
            read.append(ref.tmdb_id or 0)
            return real(ref, title, today)

        world.rules._seasons_out = counted  # type: ignore[method-assign]
        world.seasons[1] = 6
        rule_id = _shows(world, auto_per_week=2, kinds="both")
        assert (_run(world), _run(world, 4)) == (1, 0)
        assert (world.followed(), read) == ([2], [1])
        by_id = {one.match.tmdb_id: one for one in world.rules.matches(actor(ALICE), rule_id).matches}
        assert (by_id[1].state, by_id[1].waiting, by_id[1].seasons_beyond) == ("proposed", False, 6)
        (outcome,) = world.rules.request(actor(ALICE), rule_id, ["show:tmdb:1"])
        assert (outcome.result, _used(world, rule_id)) == ("requested", 1)
        assert world.rules.matches(actor(ALICE), rule_id).matches[0].seasons_beyond is None

    def test_a_season_out_since_the_last_read_is_counted(self, world: RulesWorld) -> None:
        """A show that waited is read again when its turn comes."""
        world.catalogue = PosedCatalogue(
            *_films_out(1, 2, day=1), show(2, released=_iso(2)), film(3, released=_iso(3)), facts=_facts(2)
        )
        world.seasons[2] = 2
        rule_id = _shows(world, auto_per_week=2, kinds="both")
        assert _run(world, 4) == 1
        world.seasons[2] = 3
        assert _run(world, 5) == 1
        assert world.followed() == [1, 3]
        assert {one.seasons_beyond for one in world.rules.matches(actor(ALICE), rule_id).matches} == {None, 3}

    def test_a_show_whose_seasons_cannot_be_read_is_not_asked_for(self, world: RulesWorld) -> None:
        """How much it would take is unknown; the film after it goes first."""
        world.catalogue = PosedCatalogue(show(1, released=_iso(1)), film(2, released=_iso(2)), facts=_facts(1))
        world.seasons[1] = None
        _shows(world, auto_per_week=2, kinds="both")
        assert _run(world, 4) == 1
        assert world.followed() == [2]
        world.seasons[1] = 1
        assert _run(world) == 1

    def test_seasons_out_and_those_that_start_are_not_counted_twice(self, world: RulesWorld) -> None:
        """What the follow then asks for is what was counted; a later season adds one and never waits."""
        world.catalogue = PosedCatalogue(show(1, released=_iso(1)), *_films_out(5, 7, day=4), facts=_facts(1))
        world.seasons[1] = 2
        rule_id = _shows(world, auto_per_week=3, kinds="both")
        assert _run(world, 1) == 1
        (followed_id,) = _follow_ids(world)
        for season in (1, 2):
            world.episode(followed_id, season, 1, "pending")
        world.aired(followed_id, [(1, 1, _iso(-400)), (2, 1, _iso(1))])
        world.clock += 120
        assert _used(world, rule_id) == 2
        world.next_day()
        world.episode(followed_id, 3, 1, "pending")
        world.aired(followed_id, [(1, 1, _iso(-400)), (2, 1, _iso(1)), (3, 1, _iso(2))])
        assert _used(world, rule_id) == 3
        assert _run(world, 4) == 0
        assert _waiting(world, rule_id) == [5, 6]

    def test_a_clock_set_forward_then_back_neither_adds_nor_silences(self, world: RulesWorld) -> None:
        """What was asked under it counts from the day it was put back, then leaves the week as anything does."""
        world.catalogue = PosedCatalogue(*_films_out(1, 9, day=1))
        rule_id = world.made(auto_per_week=2)
        assert _run(world) == 2
        world.clock += 40 * _DAY
        assert world.rules.refresh().requested == 2
        world.clock -= 40 * _DAY
        for _ in range(7):
            assert _run(world) == 0
        assert _used(world, rule_id) == 2
        assert _run(world) == 2

    def test_a_season_started_under_a_clock_set_forward_holds_no_place_until_then(self, world: RulesWorld) -> None:
        """Asked for under it, it takes its place the day it comes out."""
        world.catalogue = PosedCatalogue(show(1, released=_iso(1)), facts=_facts(1))
        rule_id = _shows(world, auto_per_week=2)
        assert _run(world) == 1
        (followed_id,) = _follow_ids(world)
        for season in (1, 2):
            world.episode(followed_id, season, 1, "pending")
        world.aired(followed_id, [(1, 1, _iso(1)), (2, 1, _iso(300))])
        assert _used(world, rule_id) == 1
        world.clock += 8 * _DAY
        assert _used(world, rule_id) == 0
        world.clock += 291 * _DAY
        assert _used(world, rule_id) == 1

    def test_titles_that_always_fail_block_none_of_the_newer(self, world: RulesWorld) -> None:
        """Forty that cannot be told held or not are tried in one run; the next begins with the others."""
        failing = [show(n, released=_iso(1)) for n in range(1, 46)]
        facts = _facts(*range(1, 46), 99)
        world.catalogue = PosedCatalogue(*failing, show(99, released=_iso(2)), facts=facts)
        world.seasons.update(dict.fromkeys(range(1, 46)))
        _shows(world, auto_per_week=2)
        assert _run(world) == 0
        assert _run(world) == 1
        assert _titles(world) == ["Show 99"]

    def test_two_runs_at_once_keep_the_week(self, world: RulesWorld) -> None:
        """The scheduled one and one by hand: the week is counted where the follow is made."""
        world.catalogue = PosedCatalogue(*(film(n, released=_iso(3)) for n in range(1, 9)))
        world.made(auto_per_week=2)
        world.clock += 4 * _DAY
        real, told = world.follows._film_release, []

        def other_run(key: AcquisitionKey) -> object:
            """Ask again from inside the first ask."""
            if not told:
                told.append(1)
                world.rules._ask_by_itself(ALICE, int(world.clock))
            return real(key)

        world.follows._film_release = other_run  # type: ignore[method-assign, assignment]
        world.rules.refresh()
        assert len(world.followed()) == 2

    def test_a_show_s_places_are_counted_where_its_follow_is_made(self, world: RulesWorld) -> None:
        """A place taken by another run meanwhile leaves too few for its two seasons: it is not asked for."""
        world.catalogue = PosedCatalogue(show(1, released=_iso(1)), film(2, released=_iso(1)), facts=_facts(1))
        world.seasons[1] = 2
        rule_id = _shows(world, auto_per_week=2, kinds="both")
        real = world.follows.create

        def other_run(*args: object, **more: object) -> object:
            """Take a place just before the show's own transaction."""
            with closing(world.open_store()) as store:
                store.rules.record_request(RuleRequest(rule_id, "movie", 2, True, int(world.clock)), _any_follow(world))
            return real(*args, **more)  # type: ignore[arg-type]

        world.follows.create = other_run  # type: ignore[method-assign, assignment]
        assert _run(world) == 0
        assert _used(world, rule_id) == 1
        assert world.states(rule_id)[1] == "proposed"

    def test_a_rule_taken_by_one_run_is_left_by_the_other(self, world: RulesWorld) -> None:
        """The provider is read once for it."""
        world.made()
        world.next_day()
        real, told = world.catalogue.studio_titles, []

        def other_run(*args: object, **more: object) -> CatalogueTitles:
            """Run the job from inside the first run."""
            if not told:
                told.append(1)
                assert world.rules.refresh().matched == 0
            return real(*args, **more)  # type: ignore[arg-type]

        world.catalogue.studio_titles = other_run  # type: ignore[method-assign]
        assert world.rules.refresh().matched == 1

    def test_a_run_killed_after_the_follow_has_counted_it(
        self, world: RulesWorld, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The follow and its request are one transaction."""
        world.catalogue = PosedCatalogue(*(film(n, released=_iso(1)) for n in range(1, 9)))
        rule_id = world.made(auto_per_week=2)
        world.next_day()

        def killed(*_args: object, **_more: object) -> None:
            """Fail once the follow is committed."""
            raise sqlite3.OperationalError("database is locked")

        with monkeypatch.context() as posed:
            posed.setattr(world.follows, "_read_one", killed)
            _run(world, 3)
        _run(world)
        assert len(world.followed()) == 2
        assert _used(world, rule_id) == 2


class TestEveryId:
    """Held, asked for or refused under another id is held, asked for or refused."""

    def test_a_show_followed_under_the_id_the_provider_had_not(self, world: RulesWorld) -> None:
        """Its TVDB id is read again until it is known."""
        world.catalogue = PosedCatalogue(show(4, released=_iso(3)), facts={4: ShowFacts({}, None)})
        rule_id = _id(world.rules.create(actor(ALICE), RuleDraft("studio", "1", kinds="show", auto_per_week=2)))
        world.catalogue.facts[4] = ShowFacts({"tvdb": "777", "imdb": "tt0000777"}, 8)
        key = AcquisitionKey.of(MediaRef(tvdb_id=777), "show")
        world.follows.create(actor(ALICE), key, title="Show 4", kind="show", year=None)
        assert _run(world, 4) == 0
        assert world.states(rule_id) == {4: "requested"}
        assert len(_follow_ids(world)) == 1

    def test_a_show_with_no_id_of_the_library_s_is_not_asked_for(self, world: RulesWorld) -> None:
        """Nothing tells whether it is held: it stays proposed, for the person."""
        world.catalogue = PosedCatalogue(show(4, released=_iso(3)), facts={4: ShowFacts({}, None)})
        rule_id = _id(world.rules.create(actor(ALICE), RuleDraft("studio", "1", kinds="show", auto_per_week=2)))
        assert _run(world, 5) == 0
        assert world.states(rule_id) == {4: "proposed"}

    def test_a_film_held_under_its_imdb_id_alone(self, world: RulesWorld) -> None:
        """Its other ids are read before it is asked for."""
        world.catalogue = PosedCatalogue(film(1, released=_iso(3)))
        world.catalogue.ids[1] = {"imdb": "tt42"}
        world.ownership.held_ids = {("movie", "imdb", "tt42")}
        rule_id = world.made(auto_per_week=2)
        assert _run(world, 4) == 0
        assert world.states(rule_id) == {1: "held"}

    def test_a_film_refused_in_the_deck_under_a_slug(self, world: RulesWorld) -> None:
        """A Trakt card's own id, with the ids the card carried, or by its title and year alone."""
        world.catalogue = PosedCatalogue(film(1, released=_iso(3)), film(2, released=_iso(3)))
        store = AccountRejections(world.app_store)
        store.reject(actor(ALICE), ("trakt", "another-name-2027", "movie"), (("tmdb", "1", "movie"),))
        store.reject(actor(ALICE), ("trakt", "film-2-2027", "movie"))
        rule_id = world.made(auto_per_week=2)
        assert world.states(rule_id) == {1: "refused", 2: "refused"}
        assert _run(world, 4) == 0
        world.rules.undo_refusal(actor(ALICE), rule_id, "movie:tmdb:1")
        world.rules.undo_refusal(actor(ALICE), rule_id, "movie:tmdb:2")
        assert world.states(rule_id) == {1: "proposed", 2: "proposed"}

    def test_a_namesake_of_a_refused_show_is_not_refused(self, world: RulesWorld) -> None:
        """An id that differs settles it: the slug without a year is the British show's, refused under its number."""
        world.catalogue = PosedCatalogue(show(1, "Shameless"), show(2, "Shameless"), facts=_facts(1, 2))
        store = AccountRejections(world.app_store)
        store.reject(actor(ALICE), ("trakt", "shameless", "show"), (("tmdb", "1", "show"),))
        rule_id = _shows(world, auto_per_week=2)
        assert world.states(rule_id) == {1: "refused", 2: "proposed"}
        world.rules.refuse(actor(ALICE), rule_id, "show:tmdb:2")
        world.rules.undo_refusal(actor(ALICE), rule_id, "show:tmdb:2")
        assert world.states(rule_id) == {1: "refused", 2: "proposed"}
        with pytest.raises(AppNotFound):
            world.rules.undo_refusal(actor(ALICE), rule_id, "show:tmdb:2")

    def test_a_namesake_of_a_refused_show_is_asked_for(self, world: RulesWorld) -> None:
        """The refusal is read again in the transaction of the follow: it is still the other's."""
        world.catalogue = PosedCatalogue(show(2, "Shameless", released=_iso(1)), facts=_facts(2))
        AccountRejections(world.app_store).reject(
            actor(ALICE), ("trakt", "shameless", "show"), (("tvdb", "100", "show"),)
        )
        _shows(world, auto_per_week=2)
        assert _run(world) == 1

    def test_a_show_refused_by_its_slug_alone_is_refused(self, world: RulesWorld) -> None:
        """No id is known of the refusal: the slug is all there is."""
        world.catalogue = PosedCatalogue(show(1, "Shameless"), facts=_facts(1))
        AccountRejections(world.app_store).reject(actor(ALICE), ("trakt", "shameless", "show"))
        rule_id = _shows(world, auto_per_week=2)
        assert world.states(rule_id) == {1: "refused"}
        world.rules.undo_refusal(actor(ALICE), rule_id, "show:tmdb:1")
        assert world.states(rule_id) == {1: "proposed"}

    def test_a_library_that_cannot_be_read_asks_for_nothing(self, world: RulesWorld) -> None:
        """What is held is unknown, and said so."""
        world.catalogue = PosedCatalogue(film(1, released=_iso(3)))
        rule_id = world.made(auto_per_week=2)
        world.ownership.unknown = "index_missing"
        assert _run(world, 4) == 0
        assert world.rules.read(actor(ALICE))[0].possession_unknown
        assert world.rules.preview(actor(ALICE), RuleDraft("studio", "5")).possession_unknown
        world.ownership.unknown = None
        assert _run(world) == 1
        assert world.states(rule_id) == {1: "requested"}


class TestReading:
    """What is read of the provider, and what is said of it."""

    def test_the_first_year_is_asked_of_the_provider(self, world: RulesWorld) -> None:
        """Five recent films behind a hundred and fifty old popular ones are found, and the count says so."""
        old = [replace(film(n, released="1990-01-01"), popularity=100.0) for n in range(1, 151)]
        new = [replace(film(1000 + n, released="2025-05-01"), popularity=1.0) for n in range(5)]
        world.catalogue = PosedCatalogue(*old, *new)
        real = world.catalogue.studio_titles

        def paged(*args: object, max_pages: int = 1, **more: object) -> CatalogueTitles:
            """Answer the first pages only."""
            read = real(*args, max_pages=max_pages, **more)  # type: ignore[arg-type]
            return CatalogueTitles(read.titles[: 20 * max_pages], read.total)

        world.catalogue.studio_titles = paged  # type: ignore[method-assign]
        recent = world.rules.preview(actor(ALICE), RuleDraft("studio", "1", kinds="movie", since_year=2024))
        assert (len(recent.matches), recent.read, recent.total) == (5, 5, 5)
        whole = world.rules.preview(actor(ALICE), RuleDraft("studio", "1", kinds="movie"))
        assert (len(whole.matches), whole.read, whole.total) == (100, 100, 155)
        rule_id = world.made(since_year=2024)
        view = world.rules.update(actor(ALICE), rule_id, RuleChange({"since_year"}, since_year=1980))
        assert (view.rule.catalogue_read, view.rule.catalogue_total) == (100, 155)

    def test_a_long_pause_loses_no_title(self, world: RulesWorld) -> None:
        """What is read again starts sixty days before the last whole read, not before today."""
        world.catalogue = PosedCatalogue(film(1))
        rule_id = world.made()
        world.rules.update(actor(ALICE), rule_id, RuleChange({"paused"}, paused=True))
        world.catalogue.titles += (film(7, released=_iso(10)),)
        world.clock += 120 * _DAY
        world.rules.update(actor(ALICE), rule_id, RuleChange({"paused"}, paused=False))
        world.rules.refresh()
        assert 7 in world.states(rule_id)

    def test_a_subject_gone_ends_only_its_own_rule(self, world: RulesWorld) -> None:
        """It says what is wrong with it, and the others are read every day."""
        rule_id = world.made()
        world.made(value="2")
        real = world.catalogue.studio_titles

        def gone(company_id: int, *args: object, **more: object) -> CatalogueTitles:
            """Know the first studio no more."""
            if company_id == 41077:
                raise ApiError(provider="tmdb", http_status=404, message="gone")
            return real(company_id, *args, **more)  # type: ignore[arg-type]

        world.catalogue.studio_titles = gone  # type: ignore[method-assign]
        for _ in range(3):
            world.next_day()
            done = world.rules.refresh()
            assert (done.matched, done.failed) == (1, 1)
        failures = {one.rule.id: one.rule.failure for one in world.rules.read(actor(ALICE))}
        assert failures.pop(rule_id) == "gone"
        assert list(failures.values()) == [None]

    @pytest.mark.parametrize(
        ("failure", "failed"),
        [
            (ApiError(provider="tmdb", http_status=401, message="key"), 1),
            (ApiError(provider="tmdb", http_status=429, message="slow"), 1),
            (CircuitOpenError("tmdb", 60), 1),
            (ApiError(provider="tmdb", http_status=503, message="down"), 2),
        ],
    )
    def test_only_what_stops_every_ask_ends_the_run(self, world: RulesWorld, failure: Exception, failed: int) -> None:
        """A refused key, a rate limit, an open circuit; one answer that failed is the rule's own."""
        world.made()
        world.made(value="2")
        world.next_day()

        def down(*_args: object, **_more: object) -> CatalogueTitles:
            """Fail."""
            raise failure

        world.catalogue.studio_titles = down  # type: ignore[method-assign]
        assert world.rules.refresh().failed == failed

    def test_a_kind_taken_away_and_given_back_counts_once(self, world: RulesWorld) -> None:
        """The provider's count is each kind's own."""
        world.catalogue = PosedCatalogue(film(1), film(2), show(3), facts=_facts(3))
        rule_id = _id(world.rules.create(actor(ALICE), RuleDraft("studio", "1")))
        totals = [
            world.rules.update(actor(ALICE), rule_id, RuleChange({"kinds"}, kinds=kinds)).rule.catalogue_total
            for kinds in ("movie", "both", "movie", "both")
        ]
        assert totals == [2, 3, 2, 3]

    def test_a_title_s_words_found_too_often_say_how_many_were_read(self, world: RulesWorld) -> None:
        """Sixty read of four thousand, even when none of them holds the words."""
        many = tuple(film(n, title=f"Love {n}") for n in range(1, 61))
        world.catalogue.named_titles = lambda *_a, **_k: CatalogueTitles(many, 4_000)  # type: ignore[method-assign]
        read = world.rules.preview(actor(ALICE), RuleDraft("title", "love", kinds="movie"))
        assert (len(read.matches), read.read, read.total) == (60, 60, 4_000)
        none = world.rules.preview(actor(ALICE), RuleDraft("title", "loveless", kinds="movie"))
        assert (len(none.matches), none.read, none.total) == (0, 60, 4_000)

    def test_a_deleted_account_s_rules_ask_the_provider_nothing(self, world: RulesWorld) -> None:
        """Nobody reads what they would find."""
        world.made()
        world.actors[ALICE] = None
        asked = len(world.catalogue.calls)
        world.next_day()
        assert world.rules.refresh().matched == 0
        assert len(world.catalogue.calls) == asked


class TestAnswers:
    """What a person's own ask says of itself."""

    def test_a_batch_cut_by_a_defect_says_what_was_asked_for(
        self, world: RulesWorld, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The titles before and after it are told as they are."""
        rule_id = world.made()
        real, told = world.follows.create, []

        def broken(*args: object, **more: object) -> object:
            """Fail at the second title."""
            told.append(1)
            if len(told) == 2:
                raise sqlite3.OperationalError("database is locked")
            return real(*args, **more)  # type: ignore[arg-type]

        monkeypatch.setattr(world.follows, "create", broken)
        outcomes = world.rules.request(actor(ALICE), rule_id, [f"movie:tmdb:{n}" for n in (1, 2, 3)])
        assert [one.result for one in outcomes] == ["requested", "failed", "requested"]
        assert world.followed() == [1, 3]

    def test_a_title_followed_is_said_so_though_reading_it_back_failed(
        self, world: RulesWorld, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The follow stands: « failed » would be false."""
        rule_id = world.made()

        def broken(*_args: object, **_more: object) -> None:
            """Fail once the follow is committed."""
            raise sqlite3.OperationalError("database is locked")

        monkeypatch.setattr(world.follows, "_read_one", broken)
        (outcome,) = world.rules.request(actor(ALICE), rule_id, ["movie:tmdb:1"])
        assert (outcome.result, world.followed()) == ("requested", [1])

    def test_a_refused_title_that_could_not_be_asked_for_stays_refused(
        self, world: RulesWorld, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The refusal is taken back with the follow, never before it."""
        rule_id = world.made()
        world.rules.refuse(actor(ALICE), rule_id, "movie:tmdb:1")

        def down(*_args: object, **_more: object) -> None:
            """Refuse the follow."""
            raise AppUnavailable("down", code=RefusalCode.LIBRARY_UNAVAILABLE)

        with monkeypatch.context() as posed:
            posed.setattr(world.follows, "create", down)
            (outcome,) = world.rules.request(actor(ALICE), rule_id, ["movie:tmdb:1"])
        assert (outcome.result, world.states(rule_id)[1]) == ("failed", "refused")
        world.rules.request(actor(ALICE), rule_id, ["movie:tmdb:1"])
        assert world.states(rule_id)[1] == "requested"

    def test_twenty_rules_are_read_at_once(self, world: RulesWorld) -> None:
        """One read of each store for all of them, however many rules: twenty of a hundred and forty titles."""
        for number in range(20):
            world.made(value=str(number + 1))
        with closing(world.open_store()) as store:
            for one in store.rules.list_for(ALICE):
                assert one.id is not None
                found = [RuleMatch("movie", n, f"Film {n}", release_date="2020-01-01") for n in range(1, 141)]
                store.rules.record_matches(one.id, found, at=1, counts={}, whole=True)
        opened: list[str] = []
        real = world.rules._open_store

        def counted() -> object:
            """Open the store with its statements recorded."""
            store = real()
            store._ensure_open().set_trace_callback(opened.append)
            return store

        world.rules._open_store = counted  # type: ignore[assignment]
        started = time.perf_counter()
        views = world.rules.read(actor(ALICE))
        spent = time.perf_counter() - started
        assert [sum(one.counts.values()) for one in views] == [140] * 20
        assert len(opened) < 15
        assert spent < 1.0  # 1.4 s before; the statements above are the bound, a busy machine is slower


def _facts(*tmdb_ids: int) -> dict[int, ShowFacts]:
    """Give each show a record with a TVDB id."""
    return {one: ShowFacts({"tvdb": str(one * 100)}, 3) for one in tmdb_ids}


def _films_out(first: int, last: int, *, day: int) -> list[CatalogueTitle]:
    """Make the films numbered from ``first``, ``last`` left out, out the same day."""
    return [film(n, released=_iso(day)) for n in range(first, last)]


def _shows(world: RulesWorld, *, auto_per_week: int, kinds: RuleKinds = "show") -> int:
    """State a studio's rule of Alice's that asks for shows by itself."""
    draft = RuleDraft("studio", "1", kinds=kinds, auto_per_week=auto_per_week)
    return _id(world.rules.create(actor(ALICE), draft))


def _used(world: RulesWorld, rule_id: int) -> int:
    """How many places of the week are taken."""
    view = world.rules.matches(actor(ALICE), rule_id).view
    assert view is not None
    return view.automatic_this_week


def _titles(world: RulesWorld) -> list[str]:
    """The standing follows' titles, in the order made."""
    with closing(sqlite3.connect(world.acquire_db)) as conn:
        return [row[0] for row in conn.execute("SELECT title FROM followed_series WHERE removed_at IS NULL")]


def _any_follow(world: RulesWorld) -> int:
    """Make a follow of nobody's, for a request to name."""
    with closing(world.open_store()) as store:
        return store.follow.add(
            FollowedSeries(media_ref=MediaRef(tmdb_id=900), title="Other", added_at=1, active=False, kind="movie")
        )


def _follow_ids(world: RulesWorld) -> list[int]:
    """The standing follows' rows."""
    with closing(sqlite3.connect(world.acquire_db)) as conn:
        return [row[0] for row in conn.execute("SELECT id FROM followed_series WHERE removed_at IS NULL")]


def test_another_account_s_week_is_its_own(world: RulesWorld) -> None:
    """Bob's rule asks though Alice's week is full."""
    world.catalogue = PosedCatalogue(*(film(n, released=_iso(2)) for n in range(1, 4)))
    world.made(auto_per_week=1)
    _id(world.rules.create(actor(BOB), RuleDraft("studio", "41077", kinds="movie", auto_per_week=1)))
    assert _run(world, 3) == 2
