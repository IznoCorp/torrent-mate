"""What a follow rule says of what it could not read or ask for, and what its account's rules share.

A show whose record failed is counted and read again; a title that could not be asked for by itself says why on its
own card; the wait for a place of the week is one over all the rules of the account; the rules of an account that is
gone or cut hold no other's turn.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest

from personalscraper.acquire.follow_rules import FollowRule
from personalscraper.api._contracts import ApiError, CircuitOpenError
from personalscraper.api.metadata._tmdb_catalogue import FilmFacts, ShowFacts
from personalscraper.app.acquisition import follow_rules
from personalscraper.app.acquisition.follow_rules import MatchView, RuleChange, RuleDraft
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.errors import AppConflict, AppUnavailable, RefusalCode
from personalscraper.core.identity import MediaRef
from tests.acquire.test_follow_rules import PosedCatalogue, film, show
from tests.unit.app.acquisition.follow_world import ALICE, ASKER, BOB, DAVE, actor
from tests.unit.app.acquisition.test_follow_rules import _DAY, RulesWorld, _id, _iso
from tests.unit.app.acquisition.test_follow_rules_automatic import _facts, _films_out, _run, _shows, _titles, _waiting

_STOPS = [
    ApiError(provider="tmdb", http_status=401, message="key"),
    ApiError(provider="tmdb", http_status=429, message="slow"),
    CircuitOpenError("tmdb", 60),
]


@pytest.fixture
def world(tmp_path: Path) -> Iterator[RulesWorld]:
    """A world of the test's own."""
    built = RulesWorld(tmp_path)
    try:
        yield built
    finally:
        built.close()


def _title(world: RulesWorld, rule_id: int, tmdb_id: int) -> MatchView:
    """Read one title of a rule of Alice's."""
    found = world.rules.matches(actor(ALICE), rule_id).matches
    return next(one for one in found if one.match.tmdb_id == tmdb_id)


class TestUnread:
    """A show whose record could not be read is said, and read again."""

    def test_a_widening_read_in_part_is_read_again_whole(self, world: RulesWorld) -> None:
        """An older show whose record failed when the shows were added is found the next day."""
        world.catalogue = PosedCatalogue(film(1), show(4), show(5), facts=_facts(5))
        rule_id = world.made()
        world.next_day()
        world.rules.update(actor(ALICE), rule_id, RuleChange({"kinds"}, kinds="both"))
        assert set(world.states(rule_id)) == {1, 5}
        world.catalogue.facts.update(_facts(4))
        _run(world)
        assert set(world.states(rule_id)) == {1, 4, 5}

    def test_a_run_begun_before_the_widening_does_not_close_it(self, world: RulesWorld) -> None:
        """What it read is what the rule covered before: the whole of what it covers now is still to read."""
        world.catalogue = PosedCatalogue(film(1), show(4))
        rule_id = world.made()
        world.next_day()
        real, told = world.catalogue.studio_titles, []

        def widened_meanwhile(*args: object, **more: object) -> object:
            """Add the shows while the job reads the films."""
            if not told:
                told.append(1)
                world.rules.update(actor(ALICE), rule_id, RuleChange({"kinds"}, kinds="both"))
            return real(*args, **more)  # type: ignore[arg-type]

        world.catalogue.studio_titles = widened_meanwhile  # type: ignore[method-assign, assignment]
        world.rules.refresh()
        world.catalogue.facts.update(_facts(4))
        _run(world)
        assert set(world.states(rule_id)) == {1, 4}

    def test_a_kind_added_and_read_whole_leaves_the_day_of_the_last_read(self, world: RulesWorld) -> None:
        """The films need no second whole read."""
        world.catalogue = PosedCatalogue(film(1), show(4), facts=_facts(4))
        rule_id = world.made()
        view = world.rules.update(actor(ALICE), rule_id, RuleChange({"kinds"}, kinds="both"))
        assert view.rule.matched_at is not None

    def test_every_sheet_failed_is_not_no_title(self, world: RulesWorld) -> None:
        """The preview, the rule and the job each say how many could not be read."""
        world.catalogue = PosedCatalogue(show(1), show(2))
        read = world.rules.preview(actor(ALICE), RuleDraft("studio", "1", kinds="show"))
        assert (read.matches, read.unread) == ((), 2)
        rule_id = _shows(world, auto_per_week=2)
        assert world.rules.read(actor(ALICE))[0].rule.unread == 2
        world.catalogue.facts.update(_facts(1))
        world.next_day()
        assert world.rules.refresh().unread == 1
        world.catalogue.facts.update(_facts(2))
        world.next_day()
        assert world.rules.refresh().unread == 0
        assert (world.rules.read(actor(ALICE))[0].rule.unread, set(world.states(rule_id))) == (0, {1, 2})

    def test_a_rule_brought_back_to_films_counts_no_show_unread(self, world: RulesWorld) -> None:
        """What it no longer covers is not said of it."""
        world.catalogue = PosedCatalogue(film(1), show(2))
        rule_id = world.made(kinds="both")
        assert world.rules.update(actor(ALICE), rule_id, RuleChange({"kinds"}, kinds="movie")).rule.unread == 0

    @pytest.mark.parametrize("failure", _STOPS)
    def test_a_sheet_refused_for_every_ask_stops_the_run(self, world: RulesWorld, failure: Exception) -> None:
        """A refused key, a rate limit or an open circuit on a show's record is no missing show."""
        world.catalogue = PosedCatalogue(film(1), show(2, released=_iso(1)), facts={2: ShowFacts({}, None)})
        world.made(kinds="both")
        world.made(value="2", kinds="both")

        def stopped(_tv_id: int) -> ShowFacts:
            """Fail as the provider does for every ask."""
            raise failure

        world.catalogue.show_facts = stopped  # type: ignore[method-assign]
        with pytest.raises(AppUnavailable):
            world.rules.preview(actor(ALICE), RuleDraft("studio", "3"))
        world.next_day()
        done = world.rules.refresh()
        assert (done.matched, done.failed) == (0, 1)


class TestWhyNot:
    """A title a rule could not ask for by itself says why on its own card (product-intent, section 8)."""

    def _failing(self, world: RulesWorld, how: str) -> int:
        """Pose one title a rule may ask for, and what keeps it from it.

        Args:
            world: The world.
            how: The reason expected.

        Returns:
            The rule.
        """
        world.catalogue = PosedCatalogue(show(1, released=_iso(1)), facts=_facts(1))
        if how == "no_tvdb_id":
            world.catalogue.facts[1] = ShowFacts({}, None)
        rule_id = _shows(world, auto_per_week=2)
        if how == "seasons_unread":
            world.seasons[1] = None
        elif how == "not_allowed":
            world.actors[ALICE] = actor(ALICE, role=ASKER)
        elif how == "request_failed":
            real = world.follows.create

            def down(*_args: object, **_more: object) -> object:
                """Refuse the follow once."""
                world.follows.create = real  # type: ignore[method-assign]
                raise AppUnavailable("down", code=RefusalCode.LIBRARY_UNAVAILABLE)

            world.follows.create = down  # type: ignore[method-assign, assignment]
        return rule_id

    @pytest.mark.parametrize("how", ["no_tvdb_id", "seasons_unread", "request_failed"])
    def test_what_failed_is_said_until_it_is_asked_for(self, world: RulesWorld, how: str) -> None:
        """Then the card says the request."""
        rule_id = self._failing(world, how)
        assert _title(world, rule_id, 1).auto_failure is None
        assert _run(world) == 0
        assert _title(world, rule_id, 1).auto_failure == how
        world.catalogue.facts.update(_facts(1))
        world.seasons[1] = 1
        assert _run(world) == 1
        read = _title(world, rule_id, 1)
        assert (read.state, read.auto_failure) == ("requested", None)

    def test_ids_the_provider_did_not_give_are_said(self, world: RulesWorld) -> None:
        """A film's other ids are read before it is asked for."""
        world.catalogue = PosedCatalogue(film(1, released=_iso(1)))
        rule_id = world.made(auto_per_week=2)

        def down(_movie_id: int) -> FilmFacts:
            """Fail this once."""
            raise ApiError(provider="tmdb", http_status=503, message="down")

        world.catalogue.film_facts = down  # type: ignore[method-assign]
        assert _run(world) == 0
        assert _title(world, rule_id, 1).auto_failure == "ids_unread"

    def test_a_right_lost_is_said_on_the_titles_it_holds_back(self, world: RulesWorld) -> None:
        """An account that may still ask for a medium, and no longer have a rule do so."""
        rule_id = self._failing(world, "not_allowed")
        assert _run(world) == 0
        assert world.followed() == []
        asker = actor(ALICE, role=ASKER)
        (read,) = world.rules.matches(asker, rule_id).matches
        assert (read.state, read.auto_failure, read.waiting) == ("proposed", "not_allowed", False)
        (outcome,) = world.rules.request(asker, rule_id, ["show:tmdb:1"])
        assert outcome.result == "requested"

    def test_a_show_that_waits_no_longer_says_what_was_read_since(self, world: RulesWorld) -> None:
        """Its seasons read, more than the place left: it waits, and nothing failed."""
        world.catalogue = PosedCatalogue(show(1, released=_iso(1)), film(2, released=_iso(1)), facts=_facts(1))
        rule_id = _shows(world, auto_per_week=2, kinds="both")
        world.seasons[1] = None
        assert _run(world) == 1
        world.seasons[1] = 2
        assert _run(world) == 0
        read = _title(world, rule_id, 1)
        assert (read.waiting, read.auto_failure) == (True, None)

    def test_a_rule_that_no_longer_asks_by_itself_says_nothing_of_it(self, world: RulesWorld) -> None:
        """What it failed to do is no longer to be done."""
        rule_id = self._failing(world, "seasons_unread")
        _run(world)
        world.rules.update(actor(ALICE), rule_id, RuleChange({"auto_per_week"}, auto_per_week=None))
        assert _title(world, rule_id, 1).auto_failure is None

    @pytest.mark.parametrize("failure", _STOPS)
    def test_what_stops_every_ask_stops_the_titles_too(self, world: RulesWorld, failure: Exception) -> None:
        """One call, not one a title."""
        world.catalogue = PosedCatalogue(*_films_out(1, 6, day=1))
        world.made(auto_per_week=5)
        calls: list[int] = []

        def stopped(movie_id: int) -> FilmFacts:
            """Fail as the provider does for every ask."""
            calls.append(movie_id)
            raise failure

        world.catalogue.film_facts = stopped  # type: ignore[method-assign]
        assert _run(world) == 0
        assert len(calls) == 1


class TestNotOut:
    """What the lists dated and is not out after all is not asked for by itself."""

    def test_a_show_nothing_of_which_is_out_waits_and_says_so(self, world: RulesWorld) -> None:
        """Followed ahead, it would download the day it starts, whatever the week holds; it holds nothing back."""
        world.catalogue = PosedCatalogue(show(1, released=_iso(1)), film(2, released=_iso(2)), facts=_facts(1))
        world.seasons[1] = 0
        rule_id = _shows(world, auto_per_week=1, kinds="both")
        assert _run(world, 2) == 1
        assert _titles(world) == ["Film 2"]
        read = _title(world, rule_id, 1)
        assert (read.state, read.waiting, read.auto_failure) == ("proposed", False, "not_out")
        world.seasons[1] = 1
        assert _run(world, 8) == 1
        assert _titles(world) == ["Film 2", "Show 1"]

    def test_a_film_whose_date_was_withdrawn_is_not_asked_for_at_the_former_one(self, world: RulesWorld) -> None:
        """A studio's late reading leaves out a film with no date: its own record is read before it is asked for."""
        world.catalogue = PosedCatalogue(film(1, released=_iso(3)))
        rule_id = world.made(auto_per_week=2)
        world.catalogue.titles = (film(1, released=None),)
        assert _run(world, 6) == 0
        assert world.followed() == []
        read = _title(world, rule_id, 1)
        assert (read.state, read.match.release_date, read.auto_failure) == ("proposed", None, None)
        world.catalogue.titles = (film(1, released=_iso(9)),)
        assert (_run(world, 2), _run(world)) == (0, 1)

    def test_a_film_put_off_since_is_asked_for_on_its_new_date(self, world: RulesWorld) -> None:
        """Its ids known already, its record is read all the same."""
        world.catalogue = PosedCatalogue(film(1, released=_iso(3)))
        world.catalogue.ids[1] = {"imdb": "tt42"}
        world.catalogue.dates[1] = _iso(6)
        rule_id = world.made(auto_per_week=2)
        assert _run(world, 3) == 0
        assert _title(world, rule_id, 1).match.release_date == _iso(6)


class TestSharedWeek:
    """The places are the account's: a title that waits for one waits over all its rules."""

    def test_a_show_waiting_in_one_rule_holds_the_films_of_another(self, world: RulesWorld) -> None:
        """The place it waits for would otherwise go, every week, to the other rule's films."""
        world.catalogue = PosedCatalogue(
            show(1, released=_iso(2)), film(2, released=_iso(1)), *_films_out(3, 6, day=3), facts=_facts(1)
        )
        world.seasons[1] = 2
        films = world.made(auto_per_week=2, value="2")
        shows = _shows(world, auto_per_week=2)
        assert _run(world, 4) == 1
        assert (_waiting(world, shows), _waiting(world, films)) == ([1], [3, 4, 5])
        assert _run(world, 4) == 1
        assert _title(world, shows, 1).state == "requested"

    def test_a_smaller_number_does_not_hold_back_a_larger_one(self, world: RulesWorld) -> None:
        """A rule allowed five a week is not brought down to another's one."""
        world.catalogue = PosedCatalogue(*_films_out(1, 9, day=1))
        world.made(auto_per_week=1, value="2")
        world.made(auto_per_week=4)
        assert _run(world) == 4


class TestWhoseRules:
    """The rules of an account that is gone hold nothing back; an account has only so many."""

    def test_fifty_rules_of_a_deleted_account_leave_the_others_their_turn(self, world: RulesWorld) -> None:
        """They stay the longest untried, and are never read."""
        with closing(world.open_store()) as store:
            for number in range(60):
                store.rules.add(
                    FollowRule("account-gone", "studio", str(number + 1), "Gone", "movie", int(world.clock) - _DAY)
                )
        world.made()
        world.next_day()
        assert world.rules.refresh().matched == 1

    def test_an_account_states_only_so_many_rules(self, world: RulesWorld) -> None:
        """One more is refused with the number; deleting one leaves its place; another account has its own."""
        with closing(world.open_store()) as store:
            for number in range(follow_rules.MAX_RULES):
                store.rules.add(FollowRule(ALICE, "studio", str(number + 1), "One", "movie", int(world.clock)))
        with pytest.raises(AppConflict) as refused:
            world.made(value="9999")
        assert (refused.value.code, refused.value.params) == (
            RefusalCode.RULE_TOO_MANY,
            {"count": follow_rules.MAX_RULES},
        )
        assert world.catalogue.calls == []
        with pytest.raises(AppConflict) as twice:
            world.made(value="1")
        assert twice.value.code == RefusalCode.RULE_ALREADY_EXISTS
        _id(world.rules.create(actor(BOB), RuleDraft("studio", "9999", kinds="movie")))
        world.rules.remove(actor(ALICE), world.rules.read(actor(ALICE))[0].rule.id or 0)
        assert world.made(value="9999")


class TestAnothersFollow:
    """What another account asked for says nothing to one that does not read it."""

    def test_a_title_another_follows_is_still_proposed(self, world: RulesWorld) -> None:
        """Title by title: Bob's follow says nothing to Alice, nor to Dave, who reads every follow and may join it."""
        for number in (1, 2):
            key = AcquisitionKey.of(MediaRef(tmdb_id=number), "movie")
            world.follows.create(actor(BOB), key, title=f"Film {number}", kind="movie", year=2020)
        world.follows.create(
            actor(ALICE), AcquisitionKey.of(MediaRef(tmdb_id=2), "movie"), title="Film 2", kind="movie", year=2020
        )
        rule_id = world.made()
        assert world.states(rule_id) == {1: "proposed", 2: "requested", 3: "proposed"}
        seen = _id(world.rules.create(actor(DAVE), RuleDraft("studio", "1", kinds="movie")))
        assert world.states(seen, DAVE) == {1: "proposed", 2: "proposed", 3: "proposed"}

    def test_a_follow_another_left_says_nothing_either(self, world: RulesWorld) -> None:
        """Nor does the one its last reader left."""
        key = AcquisitionKey.of(MediaRef(tmdb_id=1), "movie")
        world.follows.create(actor(BOB), key, title="Film 1", kind="movie", year=2020)
        world.follows.remove(actor(BOB), key)
        rule_id = world.made()
        assert world.states(rule_id)[1] == "proposed"
        seen = _id(world.rules.create(actor(DAVE), RuleDraft("studio", "1", kinds="movie")))
        assert world.states(seen, DAVE)[1] == "requested"

    def test_the_rule_s_name_is_told_to_its_account_and_to_who_reads_every_follow(self, world: RulesWorld) -> None:
        """Bob asks for the same film: he is told of no rule."""
        world.rules.request(actor(ALICE), world.made(), ["movie:tmdb:1"])
        key = AcquisitionKey.of(MediaRef(tmdb_id=1), "movie")
        world.follows.create(actor(BOB), key, title="Film 1", kind="movie", year=2020)

        def told(account: object) -> str | None:
            """The rule's name as an account reads it on the follow."""
            (follow,) = world.follows.read_follows(actor(account))  # type: ignore[arg-type]
            return None if follow.rule is None else follow.rule.label

        assert (told(ALICE), told(BOB), told(DAVE)) == ("A24", None, "A24")

    def test_a_film_left_then_asked_for_by_hand_is_no_longer_the_rule_s(self, world: RulesWorld) -> None:
        """Nor is it for the others, once the rule's account left it."""
        world.rules.request(actor(ALICE), world.made(), ["movie:tmdb:1"])
        key = AcquisitionKey.of(MediaRef(tmdb_id=1), "movie")
        world.follows.create(actor(BOB), key, title="Film 1", kind="movie", year=2020)
        world.follows.remove(actor(ALICE), key)
        (follow,) = world.follows.read_follows(actor(DAVE))
        assert follow.rule is None
        world.clock += 60
        world.follows.create(actor(ALICE), key, title="Film 1", kind="movie", year=2020)
        (follow,) = world.follows.read_follows(actor(ALICE))
        assert follow.rule is None


def test_a_check_that_the_ask_was_written_failing_is_not_silent(
    world: RulesWorld, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The store unreadable twice: « failed » is said, and the log holds why it could not be told."""
    rule_id = world.made()

    def broken(*_args: object, **_more: object) -> None:
        """Fail once the follow is committed, then again when its request is looked for."""
        monkeypatch.setattr(world.rules, "_open_store", lambda: (_ for _ in ()).throw(sqlite3.OperationalError("io")))
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(world.follows, "_read_one", broken)
    (outcome,) = world.rules.request(actor(ALICE), rule_id, ["movie:tmdb:1"])
    assert outcome.result == "failed"
    assert "app.follow_rules.request_unverified" in caplog.text


def test_a_season_read_dates_from_today(world: RulesWorld) -> None:
    """The seasons counted are those out on the day the rule asks."""
    asked: list[date] = []
    world.catalogue = PosedCatalogue(show(1, released=_iso(1)), facts=_facts(1))
    world.rules._seasons_out = lambda _ref, _title, day: asked.append(day) or 1  # type: ignore[func-returns-value]
    _shows(world, auto_per_week=2)
    assert _run(world) == 1
    assert [one.isoformat() for one in asked] == [_iso(1)]
