"""The follow rules' use cases: what is proposed, what is asked for, and what a rule may never do by itself."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import AbstractContextManager, closing, nullcontext
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest

from personalscraper.acquire.events import SuggestionsChanged
from personalscraper.api._contracts import ApiError
from personalscraper.api.metadata._tmdb_catalogue import ShowFacts
from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.acquisition.follow_rules import FollowRules, RuleChange, RuleDraft, RuleView
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.acquisition.rejection_repository import AccountRejections
from personalscraper.app.errors import AppBadRequest, AppConflict, AppForbidden, AppNotFound, AppUnavailable
from personalscraper.core.identity import MediaRef
from personalscraper.indexer.library_view import IndexUnavailable
from tests.acquire.test_follow_rules import PosedCatalogue, film, show
from tests.unit.app.acquisition.follow_world import ALICE, BOB, DAVE, NOW, OWNER, WATCHER, FollowWorld, actor

_DAY = 86_400


def _iso(shift: int) -> str:
    """The ISO date some days from the world's now."""
    return datetime.fromtimestamp(NOW + shift * _DAY).date().isoformat()


class _Sizes:
    """The library's typical sizes, as the test sets them."""

    sizes: tuple[int | None, int | None] | None = (4_000, 1_000)

    def typical_sizes(self) -> tuple[int | None, int | None]:
        """Answer the sizes, or that the index cannot be read."""
        if self.sizes is None:
            raise IndexUnavailable("closed")
        return self.sizes


class RulesWorld(FollowWorld):
    """The follow world, with the rules' service over a posed catalogue."""

    def __init__(self, tmp_path: Path) -> None:
        """Build the world and the service.

        Args:
            tmp_path: The test's directory.
        """
        super().__init__(tmp_path)
        self.catalogue = PosedCatalogue(film(1), film(2), film(3))
        self.sizes = _Sizes()
        #: The seasons out of a show, by TMDB id; one when it is absent, ``None`` when they cannot be read.
        self.seasons: dict[int, int | None] = {}
        self.actors: dict[AccountId, Actor | None] = {ALICE: actor(ALICE), BOB: actor(BOB)}
        self.told: list[tuple[str, ...]] = []
        self.bus.subscribe(SuggestionsChanged, lambda event: self.told.append(event.account_ids))
        self.rules = FollowRules(
            open_store=self.open_store,
            open_ownership=lambda: self.ownership,
            open_index=self._index,
            catalogue=lambda: self.catalogue,
            seasons_out=lambda ref, _title, _today: self.seasons.get(ref.tmdb_id or 0, 1),
            follows=self.follows,
            rejections=AccountRejections(self.app_store),
            actor_of=lambda account: self.actors.get(account),
            owner=lambda: OWNER,
            bus=self.bus,
            max_film_bytes=5_000,
            max_episode_bytes=800,
            clock=lambda: self.clock,
        )

    def _index(self) -> AbstractContextManager[_Sizes]:
        """Open the posed sizes."""
        return nullcontext(self.sizes)

    def made(self, **more: object) -> int:
        """Create a studio's rule of films, Alice's.

        Args:
            **more: The draft's other fields.

        Returns:
            Its id.
        """
        draft = replace(RuleDraft("studio", "41077", kinds="movie", label="A24"), **more)  # type: ignore[arg-type]
        return _id(self.rules.create(actor(ALICE), draft))

    def states(self, rule_id: int, account: AccountId = ALICE) -> dict[int, str]:
        """Read where each title of a rule stands, by TMDB id."""
        return {one.match.tmdb_id: one.state for one in self.rules.matches(actor(account), rule_id).matches}

    def next_day(self) -> None:
        """Let a day go by: the rules are due again."""
        self.clock += _DAY

    def followed(self) -> list[int]:
        """The TMDB ids of the standing follows, in the order made."""
        with closing(sqlite3.connect(self.acquire_db)) as conn:
            rows = conn.execute(
                "SELECT json_extract(media_ref_json, '$.tmdb_id') FROM followed_series WHERE removed_at IS NULL"
                " ORDER BY id"
            ).fetchall()
        return [int(row[0]) for row in rows]


def _id(view: RuleView) -> int:
    """A stored rule's id."""
    assert view.rule.id is not None
    return view.rule.id


@pytest.fixture
def world(tmp_path: Path) -> Iterator[RulesWorld]:
    """A world of the test's own."""
    built = RulesWorld(tmp_path)
    try:
        yield built
    finally:
        built.close()


class TestStating:
    """Previewing, creating, editing and deleting a rule."""

    def test_a_preview_says_how_many_and_how_much_and_stores_nothing(self, world: RulesWorld) -> None:
        """The estimate is the library's own typical film, one per proposal."""
        read = world.rules.preview(actor(ALICE), RuleDraft("studio", "41077", kinds="movie"))
        assert len(read.matches) == 3
        assert (read.estimate.bytes, read.estimate.unknown) == (12_000, 0)
        assert read.existing is None
        assert world.rules.read(actor(ALICE)) == []
        assert world.followed() == []

    def test_a_show_weighs_its_episodes_and_no_size_passes_the_ceiling(self, world: RulesWorld) -> None:
        """A film and an episode are each held under their own; an unreadable index gives no figure, said as unknown."""
        world.catalogue = PosedCatalogue(
            film(1), show(2), show(3), facts={2: ShowFacts({}, 10), 3: ShowFacts({}, None)}
        )
        world.sizes.sizes = (9_000, 1_000)
        read = world.rules.preview(actor(ALICE), RuleDraft("studio", "1"))
        assert (read.estimate.bytes, read.estimate.unknown) == (5_000 + 10 * 800, 1)
        world.sizes.sizes = None
        read = world.rules.preview(actor(ALICE), RuleDraft("studio", "1"))
        assert (read.estimate.bytes, read.estimate.unknown) == (0, 3)

    def test_creating_asks_for_nothing_and_costs_no_second_ask(self, world: RulesWorld) -> None:
        """The preview's answer serves the creation, and no follow is made."""
        world.rules.preview(actor(ALICE), RuleDraft("studio", "41077", kinds="movie"))
        asked = len(world.catalogue.calls)
        view = world.rules.create(actor(ALICE), RuleDraft("studio", "41077", kinds="movie", label="A24"))
        assert len(world.catalogue.calls) == asked
        assert view.counts == {"proposed": 3, "requested": 0, "held": 0, "refused": 0}
        assert view.rule.auto_per_week is None
        assert world.followed() == []
        assert world.told == [(ALICE,)]

    def test_a_second_rule_on_the_same_thing_is_refused(self, world: RulesWorld) -> None:
        """However its words are typed; the preview names the standing one."""
        first = _id(world.rules.create(actor(ALICE), RuleDraft("title", "Alien  Film", kinds="movie")))
        with pytest.raises(AppConflict) as refused:
            world.rules.create(actor(ALICE), RuleDraft("title", "alien film", kinds="movie"))
        assert refused.value.params == {"label": "Alien Film"}
        assert world.rules.preview(actor(ALICE), RuleDraft("title", "ALIEN film")).existing == first
        assert world.rules.preview(actor(BOB), RuleDraft("title", "ALIEN film")).existing is None

    @pytest.mark.parametrize(
        ("draft", "field"),
        [
            (RuleDraft("studio", "A24"), "value"),
            (RuleDraft("imdb", "603"), "value"),
            (RuleDraft("title", "a !"), "value"),
            (RuleDraft("studio", "1", since_year=12), "sinceYear"),
            (RuleDraft("studio", "1", auto_per_week=11), "autoPerWeek"),
        ],
    )
    def test_what_cannot_be_read_is_named(self, world: RulesWorld, draft: RuleDraft, field: str) -> None:
        """Before any provider is asked."""
        with pytest.raises(AppBadRequest) as refused:
            world.rules.create(actor(ALICE), draft)
        assert refused.value.params == {"fields": [field]}
        assert world.catalogue.calls == []

    def test_an_outage_creates_nothing(self, world: RulesWorld, monkeypatch: pytest.MonkeyPatch) -> None:
        """A rule stored over an outage would say it matches nothing."""

        def down(*_args: object, **_more: object) -> None:
            """Fail as the provider does."""
            raise ApiError(provider="tmdb", http_status=503, message="down")

        monkeypatch.setattr(world.catalogue, "studio_titles", down)
        with pytest.raises(AppUnavailable):
            world.made()
        assert world.rules.read(actor(ALICE)) == []

    def test_an_edit_narrows_what_is_covered_and_widening_asks_the_new_kind(self, world: RulesWorld) -> None:
        """A field left out stays; a kind added is read at once."""
        world.catalogue = PosedCatalogue(
            film(1, released="1999-01-01"), film(2), film(3, released=None), show(4), facts={4: ShowFacts({}, 2)}
        )
        rule_id = world.made()
        world.rules.update(actor(ALICE), rule_id, RuleChange({"since_year"}, since_year=2010))
        assert world.states(rule_id) == {2: "proposed", 3: "proposed"}
        view = world.rules.update(actor(ALICE), rule_id, RuleChange({"kinds"}, kinds="both"))
        assert view.rule.since_year == 2010
        assert world.states(rule_id) == {2: "proposed", 3: "proposed", 4: "proposed"}

    def test_a_rule_is_its_account_s_alone(self, world: RulesWorld) -> None:
        """Another account neither reads it nor writes it."""
        rule_id = world.made()
        assert world.rules.read(actor(BOB)) == []
        for act in (
            lambda: world.rules.matches(actor(BOB), rule_id),
            lambda: world.rules.update(actor(BOB), rule_id, RuleChange({"paused"}, paused=True)),
            lambda: world.rules.remove(actor(BOB), rule_id),
            lambda: world.rules.request(actor(BOB), rule_id, ["movie:tmdb:1"]),
            lambda: world.rules.refuse(actor(BOB), rule_id, "movie:tmdb:1"),
        ):
            with pytest.raises(AppNotFound):
                act()

    def test_stating_a_rule_asks_the_follow_s_right(self, world: RulesWorld) -> None:
        """An account that may not ask for a medium reads no rule either."""
        with pytest.raises(AppForbidden):
            world.rules.read(actor(ALICE, role=WATCHER))


class TestAnswering:
    """Accepting and refusing proposals, and that matching again proposes nothing twice."""

    def test_one_accepted_alone_is_searched_at_once_and_names_its_rule(self, world: RulesWorld) -> None:
        """It becomes the account's own follow."""
        rule_id = world.made()
        (outcome,) = world.rules.request(actor(ALICE), rule_id, ["movie:tmdb:1"])
        assert outcome.result == "requested"
        assert world.followed() == [1]
        assert len(world.primes()) == 1
        (follow,) = world.follows.read_follows(actor(ALICE))
        assert follow.rule is not None
        assert (follow.rule.label, follow.rule.automatic) == ("A24", False)
        assert world.states(rule_id)[1] == "requested"

    def test_several_accepted_together_wait_for_the_scheduled_passes(self, world: RulesWorld) -> None:
        """No prime is asked: the passes take them at their own pace."""
        rule_id = world.made()
        outcomes = world.rules.request(actor(ALICE), rule_id, ["movie:tmdb:1", "movie:tmdb:2"])
        assert [one.result for one in outcomes] == ["requested", "requested"]
        assert world.followed() == [1, 2]
        assert world.primes() == []

    def test_accepting_twice_asks_once(self, world: RulesWorld) -> None:
        """The second says it was already asked for."""
        rule_id = world.made()
        world.rules.request(actor(ALICE), rule_id, ["movie:tmdb:1"])
        (again,) = world.rules.request(actor(ALICE), rule_id, ["movie:tmdb:1"])
        assert again.result == "already_requested"
        assert world.followed() == [1]

    def test_a_title_the_rule_never_matched_is_not_asked_for(self, world: RulesWorld) -> None:
        """Nor any of the others in the same call."""
        rule_id = world.made()
        with pytest.raises(AppNotFound):
            world.rules.request(actor(ALICE), rule_id, ["movie:tmdb:1", "movie:tmdb:99"])
        assert world.followed() == []
        with pytest.raises(AppBadRequest):
            world.rules.request(actor(ALICE), rule_id, ["Film 1"])

    def test_matching_again_never_proposes_what_was_answered(self, world: RulesWorld) -> None:
        """Refused, asked for by hand, asked for then left, and held once: none comes back."""
        world.catalogue = PosedCatalogue(film(1), film(2), film(3), film(4))
        rule_id = world.made()
        me = actor(ALICE)
        world.rules.refuse(me, rule_id, "movie:tmdb:1")
        key = AcquisitionKey.of(MediaRef(tmdb_id=2), "movie")
        world.follows.create(me, key, title="Film 2", kind="movie", year=2020)
        world.rules.request(me, rule_id, ["movie:tmdb:3"])
        world.follows.remove(me, AcquisitionKey.of(MediaRef(tmdb_id=3), "movie"))
        world.next_day()
        world.rules.refresh()
        assert world.states(rule_id) == {1: "refused", 2: "requested", 3: "requested", 4: "proposed"}

    def test_what_the_library_held_once_is_not_proposed_after_a_deletion(self, world: RulesWorld) -> None:
        """A film deleted from the library was not left by mistake."""
        world.ownership.movies = True
        rule_id = world.made()
        assert set(world.states(rule_id).values()) == {"held"}
        world.ownership.movies = False
        assert set(world.states(rule_id).values()) == {"held"}
        (outcome,) = world.rules.request(actor(ALICE), rule_id, ["movie:tmdb:1"])
        assert outcome.result == "held"
        assert world.followed() == []

    def test_a_refusal_is_one_account_s_and_is_taken_back(self, world: RulesWorld) -> None:
        """Another account's rule on the same studio still proposes it."""
        rule_id = world.made()
        world.rules.refuse(actor(ALICE), rule_id, "movie:tmdb:1")
        other = _id(world.rules.create(actor(BOB), RuleDraft("studio", "41077", kinds="movie")))
        assert world.states(other, BOB)[1] == "proposed"
        world.rules.undo_refusal(actor(ALICE), rule_id, "movie:tmdb:1")
        assert world.states(rule_id)[1] == "proposed"
        with pytest.raises(AppNotFound):
            world.rules.undo_refusal(actor(ALICE), rule_id, "movie:tmdb:1")

    @pytest.mark.parametrize("who", [BOB, DAVE])
    def test_a_title_somebody_else_follows_is_joined(self, world: RulesWorld, who: AccountId) -> None:
        """Seen by the rule's account or not, it is proposed, then followed too, with no second search."""
        world.follows.create(
            actor(ALICE), AcquisitionKey.of(MediaRef(tmdb_id=1), "movie"), title="Film", kind="movie", year=2026
        )
        ((row,),) = [world.store.follow.find_all_by_refs([(MediaRef(tmdb_id=1), "movie")])[0]]
        before = (world.store.wanted.list_for_followed(row.id, kind="movie"), world.primes())
        rule_id = _id(world.rules.create(actor(who), RuleDraft("studio", "41077", kinds="movie")))
        assert world.states(rule_id, who)[1] == "proposed"

        (outcome,) = world.rules.request(actor(who), rule_id, ["movie:tmdb:1"])

        assert outcome.result == "requested"
        assert set(world.requesters(row.id)) == {ALICE, who}
        assert (world.store.wanted.list_for_followed(row.id, kind="movie"), world.primes()) == before

    def test_deleting_a_rule_leaves_what_it_asked_for(self, world: RulesWorld) -> None:
        """The follow stays and still says the rule; a new rule on the same thing does not propose it again."""
        rule_id = world.made()
        world.rules.request(actor(ALICE), rule_id, ["movie:tmdb:1"])
        world.rules.remove(actor(ALICE), rule_id)
        (follow,) = world.follows.read_follows(actor(ALICE))
        assert follow.rule is not None
        assert follow.rule.label == "A24"
        assert world.states(world.made())[1] == "requested"


class TestByItself:
    """What a rule allowed to ask by itself does, and does not."""

    def test_a_rule_never_asks_by_itself_unless_it_was_allowed_to(self, world: RulesWorld) -> None:
        """The default: a new release is proposed, and waits."""
        rule_id = world.made()
        world.catalogue.titles += (film(9, released=_iso(5)),)
        world.next_day()
        done = world.rules.refresh()
        assert (done.matched, done.requested) == (1, 0)
        assert world.states(rule_id)[9] == "proposed"
        assert world.followed() == []

    def test_only_what_is_released_after_the_day_it_was_allowed(self, world: RulesWorld) -> None:
        """Never the back catalogue, never today's, never an undated title; the soonest first, within the week's."""
        world.catalogue = PosedCatalogue(
            film(1),
            film(2, released=_iso(0)),
            film(3, released=None),
            film(4, released=_iso(30)),
            film(5, released=_iso(10)),
            film(6, released=_iso(20)),
        )
        rule_id = world.made(auto_per_week=2)
        assert world.followed() == []
        world.clock += 40 * _DAY
        assert world.rules.refresh().requested == 2
        assert world.followed() == [5, 6]
        assert world.primes() == []
        view = world.rules.matches(actor(ALICE), rule_id).view
        assert view is not None
        assert view.automatic_this_week == 2
        follow = next(one for one in world.follows.read_follows(actor(ALICE)) if one.ids.tmdb_id == 5)
        assert follow.rule is not None
        assert follow.rule.automatic

    def test_the_week_s_bound_holds_across_the_days(self, world: RulesWorld) -> None:
        """Two a week is two in any seven days, whatever is released."""
        world.catalogue = PosedCatalogue(*(film(n, released=_iso(1)) for n in range(1, 6)))
        world.made(auto_per_week=2)
        for _ in range(6):
            world.next_day()
            world.rules.refresh()
        assert world.followed() == [1, 2]
        world.next_day()
        world.next_day()
        world.rules.refresh()
        assert world.followed() == [1, 2, 3, 4]

    def test_a_paused_rule_does_nothing_and_a_resumed_one_starts_from_now(self, world: RulesWorld) -> None:
        """What came out during the pause is proposed, never asked for by itself."""
        world.catalogue = PosedCatalogue(film(1, released=_iso(2)), film(2, released=_iso(40)))
        rule_id = world.made(auto_per_week=5)
        world.rules.update(actor(ALICE), rule_id, RuleChange({"paused"}, paused=True))
        for _ in range(4):
            world.next_day()
            assert world.rules.refresh().matched == 0
        assert world.followed() == []
        world.rules.update(actor(ALICE), rule_id, RuleChange({"paused"}, paused=False))
        world.rules.refresh()
        assert world.followed() == []
        world.clock += 40 * _DAY
        world.rules.refresh()
        assert world.followed() == [2]

    def test_it_asks_with_its_account_s_rights(self, world: RulesWorld) -> None:
        """An account deleted, or which may no longer ask, asks for nothing."""
        world.catalogue = PosedCatalogue(film(1, released=_iso(1)))
        world.made(auto_per_week=5)
        for one in (None, actor(ALICE, role=WATCHER)):
            world.actors[ALICE] = one
            world.next_day()
            assert world.rules.refresh().requested == 0
        assert world.followed() == []

    def test_a_refused_release_is_not_asked_for(self, world: RulesWorld) -> None:
        """The rule obeys its person's answer."""
        world.catalogue = PosedCatalogue(film(1, released=_iso(1)))
        rule_id = world.made(auto_per_week=5)
        world.rules.refuse(actor(ALICE), rule_id, "movie:tmdb:1")
        world.next_day()
        assert world.rules.refresh().requested == 0


class TestRefresh:
    """The daily matching's cost and its failures."""

    def test_a_rule_is_asked_once_a_day(self, world: RulesWorld) -> None:
        """A job run again the same day asks the provider nothing."""
        world.made()
        asked = len(world.catalogue.calls)
        world.clock += 60
        assert world.rules.refresh().matched == 0
        assert len(world.catalogue.calls) == asked

    def test_an_outage_ends_the_run_and_is_said_on_the_rule(
        self, world: RulesWorld, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """What was proposed stays, and the next day's success clears the reason."""
        rule_id = world.made()
        world.made(value="2")
        world.next_day()

        def refused(*_args: object, **_more: object) -> None:
            """Fail as a refused key does."""
            raise ApiError(provider="tmdb", http_status=401, message="key")

        with monkeypatch.context() as posed:
            posed.setattr(world.catalogue, "studio_titles", refused)
            done = world.rules.refresh()
        assert (done.matched, done.failed) == (0, 1)
        read = next(one for one in world.rules.read(actor(ALICE)) if one.rule.id == rule_id)
        assert read.rule.failure == "refused"
        assert read.counts["proposed"] == 3
        world.next_day()
        assert world.rules.refresh().matched == 2
        assert all(one.rule.failure is None for one in world.rules.read(actor(ALICE)))
