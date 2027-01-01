"""The follow rules' matching and their store (migration 057)."""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.follow_rules import FollowRule, RuleMatch, RuleRequest, find_matches, stops_every_ask
from personalscraper.acquire.store import _MIGRATIONS_DIR, ConcreteAcquireStore, build_acquire_store
from personalscraper.api._contracts import ApiError, MediaType
from personalscraper.api.metadata._tmdb_catalogue import (
    CatalogueTitle,
    CatalogueTitles,
    FilmFacts,
    NamedSubject,
    ShowFacts,
)
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.identity import MediaRef
from personalscraper.core.sqlite import apply_migrations
from personalscraper.core.sqlite._migrate import _migration_version
from tests._aired import seed_aired

TODAY = date(2026, 12, 28)


class PosedCatalogue:
    """A provider whose answers the test poses, and which records its calls.

    Attributes:
        titles: What every criterion finds.
        facts: Each show's record; a show absent from it fails.
        ids: Each film's other ids.
        dates: Each film's release date on its own record, when it is no longer the one the lists gave.
        calls: What was asked, in order.
    """

    def __init__(self, *titles: CatalogueTitle, facts: dict[int, ShowFacts] | None = None) -> None:
        """Pose the answers.

        Args:
            *titles: What every criterion finds.
            facts: Each show's record.
        """
        self.titles = titles
        self.facts = facts or {}
        self.ids: dict[int, dict[str, str]] = {}
        self.dates: dict[int, str | None] = {}
        self.calls: list[tuple[object, ...]] = []

    def _of(self, media_type: MediaType) -> CatalogueTitles:
        """The titles of one type."""
        kept = tuple(one for one in self.titles if one.media_type == media_type)
        return CatalogueTitles(kept, len(kept))

    def studio_titles(
        self,
        company_id: int,
        media_type: MediaType,
        *,
        released_from: str | None = None,
        released_to: str | None = None,
        max_pages: int = 1,
    ) -> CatalogueTitles:
        """Answer the titles inside the window asked."""
        self.calls.append(("studio", company_id, str(media_type), released_from, released_to, max_pages))
        kept = tuple(
            one
            for one in self._of(media_type).titles
            if (released_from is None or (one.release_date or "") >= released_from)
            and (released_to is None or (one.release_date or "") <= released_to)
        )
        return CatalogueTitles(kept, len(kept))

    def named_titles(self, words: str, media_type: MediaType, *, max_pages: int = 1) -> CatalogueTitles:
        """Answer every title of the type, as a loose search does."""
        self.calls.append(("title", words, str(media_type), max_pages))
        return self._of(media_type)

    def directed_films(self, person_id: int) -> CatalogueTitles:
        """Answer the films."""
        self.calls.append(("director", person_id))
        return self._of(MediaType.MOVIE)

    def acted_titles(self, person_id: int, media_type: MediaType) -> CatalogueTitles:
        """Answer the titles of the type."""
        self.calls.append(("actor", person_id, str(media_type)))
        return self._of(media_type)

    def show_seasons(self, tv_id: int) -> list[tuple[str | None, int]]:
        """Two seasons out, one to come; or fail for a show with no record posed."""
        self.calls.append(("seasons", tv_id))
        if tv_id == 500:
            raise ApiError(provider="tmdb", http_status=500, message="down")
        return [("2020-01-01", 8), ("2021-01-01", 10), ("2999-01-01", 12), (None, 3)]

    def find_actors(self, name: str) -> list[NamedSubject]:
        """Answer one actor."""
        return [NamedSubject(4, name)]

    def collection_films(self, collection_id: int) -> CatalogueTitles:
        """Answer the films."""
        self.calls.append(("collection", collection_id))
        return self._of(MediaType.MOVIE)

    def titles_by_imdb(self, imdb_id: str) -> CatalogueTitles:
        """Answer every title."""
        self.calls.append(("imdb", imdb_id))
        return CatalogueTitles(self.titles, len(self.titles))

    def show_facts(self, tv_id: int) -> ShowFacts:
        """Answer a show's record, or fail."""
        self.calls.append(("show", tv_id))
        if tv_id not in self.facts:
            raise ApiError(provider="tmdb", http_status=500, message="down")
        return self.facts[tv_id]

    def film_facts(self, movie_id: int) -> FilmFacts:
        """Answer a film's record: its other ids, and the date the lists give unless the test poses another."""
        self.calls.append(("film", movie_id))
        listed = next((one.release_date for one in self.titles if one.tmdb_id == movie_id), None)
        return FilmFacts(self.ids.get(movie_id, {}), self.dates.get(movie_id, listed))

    def find_studios(self, name: str) -> list[NamedSubject]:
        """Answer one studio."""
        return [NamedSubject(1, name)]

    def find_directors(self, name: str) -> list[NamedSubject]:
        """Answer one director."""
        return [NamedSubject(2, name)]

    def find_collections(self, name: str) -> list[NamedSubject]:
        """Answer one collection."""
        return [NamedSubject(3, name)]


def film(tmdb_id: int, title: str = "", released: str | None = "2020-01-01", original: str = "") -> CatalogueTitle:
    """A film of the catalogue."""
    return CatalogueTitle(tmdb_id, MediaType.MOVIE, title or f"Film {tmdb_id}", original, released, None, 1.0)


def show(tmdb_id: int, title: str = "", released: str | None = "2020-01-01") -> CatalogueTitle:
    """A show of the catalogue."""
    return CatalogueTitle(tmdb_id, MediaType.TV, title or f"Show {tmdb_id}", "", released, None, 1.0)


class TestMatching:
    """What each criterion keeps, and what it costs."""

    def test_a_studio_gives_what_is_out_and_what_is_ahead(self) -> None:
        """Two asks: the popular ones released, then the ones ahead."""
        catalogue = PosedCatalogue(film(1), film(2, released="2027-05-01"))
        found = find_matches(catalogue, "studio", "9", "movie", today=TODAY)
        assert sorted(one.tmdb_id for one in found.matches) == [1, 2]
        assert found.total == 2
        assert [call[3:5] for call in catalogue.calls] == [("2026-12-29", None), (None, "2026-12-28")]

    def test_a_studio_read_before_is_asked_what_is_recent_or_ahead(self) -> None:
        """Its whole catalogue is not read again every day."""
        catalogue = PosedCatalogue(film(1), film(2, released="2026-12-20"))
        found = find_matches(catalogue, "studio", "9", "movie", today=TODAY, read_on=TODAY)
        assert [one.tmdb_id for one in found.matches] == [2]
        assert len(catalogue.calls) == 1

    def test_a_studio_read_long_ago_is_read_from_then(self) -> None:
        """A pause leaves no hole: sixty days before the last whole read, whatever today is; never before its year."""
        catalogue = PosedCatalogue(film(1))
        find_matches(catalogue, "studio", "9", "movie", today=TODAY, read_on=date(2026, 6, 1))
        find_matches(catalogue, "studio", "9", "movie", today=TODAY, read_on=date(2026, 6, 1), since_year=2027)
        assert [call[3] for call in catalogue.calls] == ["2026-04-02", "2027-01-01"]

    def test_a_studio_is_asked_from_the_rule_s_first_year(self) -> None:
        """A year still ahead asks for nothing already out."""
        catalogue = PosedCatalogue(film(1), film(2, released="2027-05-01"))
        find_matches(catalogue, "studio", "9", "movie", today=TODAY, since_year=2024)
        assert [call[3:5] for call in catalogue.calls] == [("2026-12-29", None), ("2024-01-01", "2026-12-28")]
        catalogue.calls.clear()
        find_matches(catalogue, "studio", "9", "movie", today=TODAY, since_year=2028)
        assert [call[3:5] for call in catalogue.calls] == [("2028-01-01", None)]

    def test_a_title_s_words_are_whole_words_however_written(self) -> None:
        """No accent, no case; « alien » is not « aliens »; the original title counts too."""
        catalogue = PosedCatalogue(
            film(1, "Alien, a voyage in Bogota"),
            film(2, "Aliens"),
            film(3, "Voyage in Bogota", original="Alien"),
            film(4, "A\u030aLIEN"),
        )
        found = find_matches(catalogue, "title", "alien", "movie", today=TODAY)
        assert [one.tmdb_id for one in found.matches] == [1, 3, 4]
        assert found.total == 3

    def test_an_actor_s_films_and_shows_are_read_as_the_pages_read_them(self) -> None:
        """One call a kind, of the main parts."""
        catalogue = PosedCatalogue(film(1))
        found = find_matches(catalogue, "actor", "9", "movie", today=TODAY)
        assert [one.tmdb_id for one in found.matches] == [1]
        assert find_matches(catalogue, "actor", "9", "show", today=TODAY).matches == ()
        assert catalogue.calls == [("actor", 9, "movie"), ("actor", 9, "tv")]

    def test_a_director_has_no_shows(self) -> None:
        """The provider lists a person's films only: nothing is asked for a show."""
        catalogue = PosedCatalogue(show(1))
        assert find_matches(catalogue, "director", "9", "show", today=TODAY).matches == ()
        assert catalogue.calls == []

    def test_a_show_carries_the_id_the_library_knows_it_by(self) -> None:
        """Its record is read once: a show already matched is not asked again."""
        catalogue = PosedCatalogue(show(1), facts={1: ShowFacts({"tvdb": "81189", "imdb": "tt1"}, 62)})
        (match,) = find_matches(catalogue, "imdb", "tt1", "show", today=TODAY).matches
        assert (match.tvdb_id, match.imdb_id, match.episodes) == (81189, "tt1", 62)
        catalogue.calls.clear()
        (again,) = find_matches(catalogue, "imdb", "tt1", "show", today=TODAY, known={match.key: match}).matches
        assert again.tvdb_id == 81189
        assert ("show", 1) not in catalogue.calls

    def test_a_show_known_in_part_is_read_again(self) -> None:
        """Its TVDB id came later; the provider silent, what was known stays."""
        catalogue = PosedCatalogue(show(1), facts={1: ShowFacts({"imdb": "tt1"}, 62)})
        (match,) = find_matches(catalogue, "imdb", "tt1", "show", today=TODAY).matches
        catalogue.facts.clear()
        still = find_matches(catalogue, "imdb", "tt1", "show", today=TODAY, known={match.key: match})
        assert (still.matches, still.unread) == ((match,), 0)
        catalogue.facts[1] = ShowFacts({"tvdb": "81189"}, 62)
        (again,) = find_matches(catalogue, "imdb", "tt1", "show", today=TODAY, known={match.key: match}).matches
        assert again.tvdb_id == 81189

    def test_a_show_whose_record_is_not_read_is_left_out(self) -> None:
        """Proposed with no TVDB id, a show the library holds would read « not held »."""
        catalogue = PosedCatalogue(show(1), show(2), facts={2: ShowFacts({"tvdb": "5"}, 3)})
        found = find_matches(catalogue, "imdb", "tt1", "show", today=TODAY)
        assert [one.tmdb_id for one in found.matches] == [2]
        assert found.unread == 1


def rule(**more: object) -> FollowRule:
    """A studio's rule of one account."""
    base: dict[str, object] = {
        "account_id": "alice",
        "criterion": "studio",
        "value": "41077",
        "label": "A24",
        "kinds": "both",
        "created_at": 100,
    }
    return FollowRule(**{**base, **more})  # type: ignore[arg-type]


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """An acquire store on the test's directory."""
    opened = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield opened
    finally:
        opened.close()


class TestStore:
    """The three tables' reads and writes."""

    def test_every_date_ahead_of_now_is_brought_back(self, store: ConcreteAcquireStore) -> None:
        """The clock was set back: a request, a title's failure, the day a rule was allowed and its last whole read."""
        rule_id = store.rules.add(rule(auto_per_week=2, auto_since=9_000))
        store.rules.record_matches(
            rule_id, [RuleMatch("movie", 1, "A"), RuleMatch("movie", 2, "B")], at=9_000, counts={}, whole=True
        )
        store.rules.mark_failed(rule_id, ("movie", 1), "request_failed", at=9_000)
        store.rules.mark_failed(rule_id, ("movie", 2), "request_failed", at=400)
        followed = store.follow.add(FollowedSeries(media_ref=MediaRef(tmdb_id=1), title="A", added_at=1, kind="movie"))
        store.rules.record_request(RuleRequest(rule_id, "movie", 1, True, 9_000), followed)
        store.rules.bring_back(1_000)
        read = store.rules.get(rule_id)
        assert read is not None
        assert (read.auto_since, read.matched_at) == (1_000, 1_000)
        assert {one.tmdb_id: one.failed_at for one in store.rules.matches(rule_id)} == {1: 1_000, 2: 400}
        assert [one.requested_at for one in store.rules.requests_of("alice")] == [1_000]

    def test_a_rule_is_read_as_it_was_written(self, store: ConcreteAcquireStore) -> None:
        """Every column comes back."""
        stated = rule(since_year=2000, auto_per_week=2, auto_since=100)
        rule_id = store.rules.add(stated)
        read = store.rules.get(rule_id)
        assert read is not None
        assert read == FollowRule(**{**stated.__dict__, "id": rule_id})

    def test_one_standing_rule_per_account_and_thing(self, store: ConcreteAcquireStore) -> None:
        """A second one is refused, another account's is not, and a deleted one leaves the place."""
        first = store.rules.add(rule())
        with pytest.raises(sqlite3.IntegrityError):
            store.rules.add(rule(label="again"))
        store.rules.add(rule(account_id="bob"))
        assert store.rules.delete(first, 200)
        assert store.rules.get(first) is None
        assert store.rules.add(rule()) != first

    def test_what_is_found_again_keeps_when_it_was_held(self, store: ConcreteAcquireStore) -> None:
        """New facts replace the old, an absent one keeps the old, and « held » stays."""
        rule_id = store.rules.add(rule())
        store.rules.record_matches(
            rule_id, [RuleMatch("movie", 1, "Old", poster="p")], at=10, counts={"movie": (5, 5)}, whole=True
        )
        store.rules.mark_held(rule_id, [("movie", 1)], at=11)
        store.rules.record_matches(
            rule_id, [RuleMatch("movie", 1, "New", release_date="2027-01-01")], at=20, counts={}, whole=False
        )
        (match,) = store.rules.matches(rule_id)
        assert (match.title, match.poster, match.release_date, match.held_at) == ("New", "p", "2027-01-01", 11)
        read = store.rules.get(rule_id)
        assert read is not None
        assert (read.tried_at, read.matched_at, read.catalogue_total) == (20, 10, 5)

    def test_the_rules_due_leave_out_the_paused_the_deleted_and_the_ones_just_tried(
        self, store: ConcreteAcquireStore
    ) -> None:
        """The longest untried comes first."""
        paused = store.rules.add(rule(value="1", paused=True))
        gone = store.rules.add(rule(value="2"))
        store.rules.delete(gone, 5)
        tried = store.rules.add(rule(value="3"))
        store.rules.record_failure(tried, "unreachable", at=50)
        late = store.rules.add(rule(value="4"))
        store.rules.record_failure(late, "refused", at=990)
        never = store.rules.add(rule(value="5"))
        assert [one.id for one in store.rules.due(900, 9, now=1_000)] == [never, tried]
        assert store.rules.any_due(900, now=1_000)
        assert paused not in [one.id for one in store.rules.due(900, 9, now=1_000)]

    def test_a_rule_tried_under_a_clock_set_back_since_is_due(self, store: ConcreteAcquireStore) -> None:
        """Far ahead of now it is due and may be taken; a moment ahead, another run has it."""
        rule_id = store.rules.add(rule())
        store.rules.record_failure(rule_id, "unreachable", at=90_000)
        assert store.rules.any_due(900, now=1_000)
        assert store.rules.claim(rule_id, 900, at=1_000)
        store.rules.record_failure(rule_id, "unreachable", at=1_005)
        assert not store.rules.any_due(900, now=1_000)
        assert not store.rules.claim(rule_id, 900, at=1_000)

    def test_a_rule_is_taken_by_one_run_alone(self, store: ConcreteAcquireStore) -> None:
        """Taken again, paused or deleted, it is no longer due."""
        rule_id = store.rules.add(rule())
        assert store.rules.claim(rule_id, 900, at=1_000)
        assert not store.rules.claim(rule_id, 900, at=1_001)
        paused = store.rules.add(rule(value="1", paused=True))
        assert not store.rules.claim(paused, 900, at=1_000)

    def test_the_places_taken_are_the_account_s_films_and_seasons_started(self, store: ConcreteAcquireStore) -> None:
        """A person's own answer takes none; a deleted rule's asks still count; another account's never do."""
        rules = [store.rules.add(rule(value="1")), store.rules.add(rule(value="2", account_id="bob"))]
        for number, automatic, at in ((1, True, 100), (2, True, 40), (3, False, 100)):
            followed = store.follow.add(
                FollowedSeries(media_ref=MediaRef(tmdb_id=number), title="F", added_at=1, kind="movie")
            )
            for one in rules:
                store.rules.record_request(RuleRequest(one, "movie", number, automatic, at), followed)
        store.rules.delete(rules[0], 110)
        assert store.rules.used_since("alice", 50, now=200) == 1
        assert store.rules.used_since("alice", 30, now=200) == 2
        assert store.rules.used_since("alice", 100, now=200) == 0

    def test_an_undated_episode_hides_no_season_started(self, store: ConcreteAcquireStore) -> None:
        """A season starts the day of its first DATED episode, whatever its provider forgot to date."""
        ref = MediaRef(tvdb_id=9)
        followed = store.follow.add(FollowedSeries(media_ref=ref, title="S", added_at=1, kind="show"))
        store.rules.record_request(RuleRequest(store.rules.add(rule()), "show", 9, True, 40), followed)
        seed_aired(store, followed, [(1, 1, None, "2026-06-01"), (1, 2, None, "")], now=1)
        store.wanted.add(
            WantedItem(media_ref=ref, kind="season", status="pending", enqueued_at=1, followed_id=followed, season=1)
        )
        june = int(datetime(2026, 6, 1, tzinfo=UTC).timestamp())
        assert store.rules.used_since("alice", june - 7 * 86_400, now=june + 2 * 86_400) == 1

    def test_a_deleted_rule_still_names_what_it_asked_for(self, store: ConcreteAcquireStore) -> None:
        """The follow says which rule asked, after the rule is gone."""
        rule_id = store.rules.add(rule())
        store.rules.record_matches(rule_id, [RuleMatch("movie", 1, "A")], at=10, counts={}, whole=True)
        follow_id = store.follow.add(FollowedSeries(media_ref=MediaRef(tmdb_id=1), title="A", added_at=1, kind="movie"))
        store.rules.record_request(RuleRequest(rule_id, "movie", 1, True, 12), follow_id)
        store.rules.delete(rule_id, 20)
        assert store.rules.matches(rule_id) == []
        asked = store.rules.asker_of(follow_id)
        assert asked is not None
        assert (asked[0].label, asked[1].automatic) == ("A24", True)
        assert [one.tmdb_id for one in store.rules.requests_of("alice")] == [1]
        assert store.rules.asker_of(follow_id + 1) is None


def test_a_store_at_056_gains_the_rules(tmp_path: Path) -> None:
    """The migration adds its tables and touches no other row."""
    before = tmp_path / "before"
    before.mkdir()
    for script in _MIGRATIONS_DIR.glob("*.sql"):
        if _migration_version(script) < 57:
            shutil.copy(script, before / script.name)
    conn = sqlite3.connect(tmp_path / "acquire.db", isolation_level=None)
    apply_migrations(conn, before)
    conn.execute("INSERT INTO followed_series (media_ref_json, title, active, added_at) VALUES ('{}', 'Silo', 1, 10)")
    apply_migrations(conn, _MIGRATIONS_DIR)
    assert conn.execute("PRAGMA user_version").fetchone()[0] >= 57
    assert conn.execute("SELECT COUNT(*) FROM follow_rule").fetchone()[0] == 0
    assert conn.execute("SELECT title FROM followed_series").fetchone()[0] == "Silo"
    conn.close()


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_key_stops_every_ask_however_its_client_wraps_it(status: int) -> None:
    """A client that raises its own error from the refusal hides no refused key. Before, the key was asked on."""
    wrapped = ApiError(provider="tmdb", http_status=0, message="wrapped")
    wrapped.__cause__ = ApiError(provider="tmdb", http_status=status, message="no")

    assert stops_every_ask(wrapped)
    assert not stops_every_ask(ApiError(provider="tmdb", http_status=500, message="down"))
