"""Golden set for the interactive search ranking.

Every case below is a REAL query against a REAL provider payload captured by
``scripts/capture_search_fixtures.py``. That is deliberate: the defect these tests
guard against (the acquisition search served obscure media and hid mainstream ones)
came from scoring rules that read as reasonable in isolation and collapsed on real
data. A hand-written mock would have passed the broken code.

The two headline cases are the ones the operator reported on 2026-08-05:
``monarch`` never surfaced *Monarch: Legacy of Monsters* and ``spiderman`` never
surfaced *Spider-Man: Brand New Day* — both scored exactly 0.000 and were truncated
away, while the providers returned them at rank #3 and #1 of the raw results.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from personalscraper.api._contracts import MediaType
from personalscraper.api.metadata._base import SearchResult
from personalscraper.api.metadata._tmdb_parsers import parse_search_result as parse_tmdb
from personalscraper.api.metadata._tvdb_parsers import parse_search_result as parse_tvdb
from personalscraper.api.metadata._tvdb_parsers import unwrap
from personalscraper.scraper._match_score import _score_result
from personalscraper.scraper.search_ranking import (
    TvProvidersFailed,
    gather_tv_candidates,
    merge_tv_results,
    rank_search_results,
)

FIXTURES = Path("tests/fixtures/search")

#: Year the golden set is scored against. Pinned so the recency component cannot
#: make these assertions drift as the wall clock moves.
NOW_YEAR = 2026


def _load(name: str) -> list[SearchResult]:
    """Parse a captured provider payload into SearchResult objects.

    Args:
        name: Fixture basename, e.g. ``tmdb-search-movie-monarch``.

    Returns:
        The parsed search results, in provider order.
    """
    raw: Any = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    if name.startswith("tvdb-"):
        return [parse_tvdb(item, "tvdb") for item in unwrap(raw)]
    return [parse_tmdb(item, "tmdb") for item in raw["results"]]


def _rank_of(ranked: list[Any], provider_id: str) -> int:
    """Return the 1-based rank of a provider id, or a large sentinel when absent.

    Args:
        ranked: The ranked results.
        provider_id: The provider id to locate.

    Returns:
        1-based rank, or 9999 when the id is not present at all.
    """
    for position, item in enumerate(ranked, start=1):
        if item.result.provider_id == str(provider_id):
            return position
    return 9999


# (fixture, query, kind, target provider_id, target label, max acceptable rank)
GOLDEN: tuple[tuple[str, str, str, str, str, int], ...] = (
    ("tvdb-search-monarch", "monarch", "tv", "422598", "Monarch: Legacy of Monsters", 3),
    ("tmdb-search-tv-monarch", "monarch", "tv", "202411", "Monarch: Legacy of Monsters", 3),
    ("tmdb-search-movie-spiderman", "spiderman", "movie", "969681", "Spider-Man: Brand New Day", 3),
    ("tmdb-search-movie-spider-man", "spider man", "movie", "969681", "Spider-Man: Brand New Day", 3),
    ("tmdb-search-movie-matrix", "matrix", "movie", "603", "Matrix (1999)", 3),
    ("tmdb-search-tv-top-chef", "top chef", "tv", "41822", "Top Chef (US)", 3),
    ("tmdb-search-movie-les-evades", "les evades", "movie", "278", "Les Évadés (1994)", 3),
    ("tmdb-search-movie-hangul-parasite", "기생충", "movie", "496243", "Parasite", 5),
    ("tmdb-search-tv-kanji-attack-on-titan", "進撃の巨人", "tv", "1429", "L'Attaque des Titans", 5),
)


class TestGoldenSet:
    """A real query surfaces the media a human meant."""

    @pytest.mark.parametrize(("fixture", "query", "kind", "target", "label", "max_rank"), GOLDEN)
    def test_target_is_near_the_top(
        self,
        fixture: str,
        query: str,
        kind: str,
        target: str,
        label: str,
        max_rank: int,
    ) -> None:
        """The media the query means ranks within the first few results."""
        ranked = rank_search_results(query, _load(fixture), kind=kind, now_year=NOW_YEAR)
        rank = _rank_of(ranked, target)
        assert rank <= max_rank, f"{label} ranked {rank} for {query!r} (max {max_rank})"


class TestReportedRegressions:
    """The two cases the operator reported — each has its own reproducing test."""

    def test_monarch_surfaces_legacy_of_monsters(self) -> None:
        """RC1: the target scored exactly 0.000 and sat at rank 27/50 on TVDB.

        On the TVDB payload ALONE the target reaches the top of the list but does
        not take first place: TVDB exposes no popularity, so the only separators
        left are title similarity and recency, and the exact-title homonym
        'Monarch' (2022) legitimately edges it. Ranking it FIRST needs TMDB's
        popularity signal — which is what the TVDB ∪ TMDB union delivers, and
        `TestUnionRanking` asserts there. Claiming first place here would be
        asking a provider without the data to produce the answer anyway.
        """
        ranked = rank_search_results("monarch", _load("tvdb-search-monarch"), kind="tv", now_year=NOW_YEAR)
        rank = _rank_of(ranked, "422598")
        assert rank <= 2, f"target ranked {rank} (was 27/50 with score 0.000 before the fix)"
        assert ranked[rank - 1].score > 0.0

    def test_monarch_takes_first_place_on_the_tmdb_payload(self) -> None:
        """The same query on TMDB, where the popularity signal exists."""
        ranked = rank_search_results("monarch", _load("tmdb-search-tv-monarch"), kind="tv", now_year=NOW_YEAR)
        assert ranked[0].result.provider_id == "202411"
        assert ranked[0].score > 0.0

    def test_spiderman_surfaces_brand_new_day(self) -> None:
        """RC1: the target scored exactly 0.000 and sat at rank 19/81.

        The film called « Spider-Man » (2002) goes before it, an exact title coming first (2026-12-29), and
        « No Way Home », that twenty times as many people voted for, may (2026-12-30).
        """
        ranked = rank_search_results("spiderman", _load("tmdb-search-movie-spiderman"), kind="movie", now_year=NOW_YEAR)
        first = [one.result.provider_id for one in ranked[:3]]
        assert first[0] == "557"
        assert "969681" in first

    def test_no_mass_zero_score_tie_block(self) -> None:
        """RC1's real damage: 63/81 candidates tied at exactly 0.000.

        A tie block that large makes the ordering inside it arbitrary provider
        order, so truncation discards the right answer for no reason. A ranking
        that separates its candidates has almost none.
        """
        ranked = rank_search_results("spiderman", _load("tmdb-search-movie-spiderman"), kind="movie", now_year=NOW_YEAR)
        zeros = sum(1 for item in ranked if item.score == 0.0)
        assert zeros <= len(ranked) // 10

    def test_punctuation_does_not_change_the_answer(self) -> None:
        """`spiderman` and `spider man` must agree — the hyphen was decisive before.

        With the length-ratio guard, 'spiderman' scored 0.360 (rejected) while
        'spider-man' scored exactly 0.400 (accepted). The search result depended
        on how the operator typed the title.
        """
        joined = rank_search_results("spiderman", _load("tmdb-search-movie-spiderman"), kind="movie", now_year=NOW_YEAR)
        spaced = rank_search_results(
            "spider man", _load("tmdb-search-movie-spider-man"), kind="movie", now_year=NOW_YEAR
        )
        assert _rank_of(joined, "969681") == _rank_of(spaced, "969681")


class TestPopularityDiscriminates:
    """Popularity is what separates same-title candidates (RC4)."""

    def test_famous_homonym_beats_the_obscure_one(self) -> None:
        """Two films are titled 'Les Évadés'; only one is The Shawshank Redemption.

        Title similarity alone scores them identically — 1.000 each. Without the
        popularity term the winner is decided by provider ordering, which is
        exactly how four unknown 'Monarch' films came to fill the results.
        """
        ranked = rank_search_results(
            "les evades", _load("tmdb-search-movie-les-evades"), kind="movie", now_year=NOW_YEAR
        )
        assert _rank_of(ranked, "278") < _rank_of(ranked, "202695")

    def test_original_title_carries_non_latin_queries(self) -> None:
        """A Hangul query matches through original_title, not the localised title."""
        ranked = rank_search_results(
            "기생충", _load("tmdb-search-movie-hangul-parasite"), kind="movie", now_year=NOW_YEAR
        )
        assert ranked[0].result.provider_id == "496243"


class TestEdgeCases:
    """Nothing here may raise — a search is an operator-facing surface."""

    def test_empty_result_set(self) -> None:
        """No candidates yields no ranking."""
        assert rank_search_results("anything", [], kind="movie", now_year=NOW_YEAR) == []

    def test_empty_query(self) -> None:
        """An empty query does not crash and does not invent an order."""
        ranked = rank_search_results("", _load("tmdb-search-movie-matrix"), kind="movie", now_year=NOW_YEAR)
        assert len(ranked) == len(_load("tmdb-search-movie-matrix"))

    def test_single_character_query(self) -> None:
        """A one-character query is degenerate but must still return."""
        ranked = rank_search_results("m", _load("tmdb-search-movie-matrix"), kind="movie", now_year=NOW_YEAR)
        assert len(ranked) > 0

    def test_candidate_without_year_or_popularity(self) -> None:
        """Missing signals degrade the score, they never raise."""
        bare = SearchResult(provider="tmdb", provider_id="1", title="Matrix", media_type="movie")
        ranked = rank_search_results("matrix", [bare], kind="movie", now_year=NOW_YEAR)
        assert len(ranked) == 1
        assert ranked[0].score > 0.0

    def test_all_candidates_without_popularity(self) -> None:
        """A TVDB-only lot has no popularity at all — normalisation must not divide by zero."""
        lot = [
            SearchResult(provider="tvdb", provider_id="1", title="Monarch", year=2022, media_type="tv"),
            SearchResult(
                provider="tvdb",
                provider_id="2",
                title="Monarch: Legacy of Monsters",
                year=2023,
                media_type="tv",
            ),
        ]
        ranked = rank_search_results("monarch", lot, kind="tv", now_year=NOW_YEAR)
        assert len(ranked) == 2
        assert all(item.score > 0.0 for item in ranked)

    def test_scores_are_sorted_descending(self) -> None:
        """The contract is a ranking, not a bag."""
        ranked = rank_search_results("spiderman", _load("tmdb-search-movie-spiderman"), kind="movie", now_year=NOW_YEAR)
        scores = [item.score for item in ranked]
        assert scores == sorted(scores, reverse=True)

    def test_every_candidate_survives_ranking(self) -> None:
        """Ranking reorders; it never drops. Truncation is the caller's decision."""
        lot = _load("tmdb-search-movie-spiderman")
        assert len(rank_search_results("spiderman", lot, kind="movie", now_year=NOW_YEAR)) == len(lot)


class TestUnionRanking:
    """TV search merges TVDB and TMDB — TVDB alone cannot rank (RC5).

    ``match_tvshow_detailed`` returns as soon as TVDB yields anything, and the TVDB
    branch takes ``scored[0]`` with no threshold — so a single junk TVDB row blocked
    TMDB entirely. On 'monarch' that cost the operator the right answer: TMDB ranked
    *Monarch: Legacy of Monsters* first (popularity 34.4, 1368 votes) while TVDB,
    which publishes no popularity at all, could only offer title similarity.
    """

    def test_union_puts_the_target_first(self) -> None:
        """Merged, the target takes first place — neither provider does alone."""
        merged = merge_tv_results(_load("tvdb-search-monarch"), _load("tmdb-search-tv-monarch"))
        ranked = rank_search_results("monarch", merged, kind="tv", now_year=NOW_YEAR)
        assert ranked[0].result.title.startswith("Monarch: Legacy of Monsters")

    def test_merged_target_keeps_the_tvdb_identity(self) -> None:
        """The follow id must stay TVDB (§5: identity is the id chosen at add time)."""
        merged = merge_tv_results(_load("tvdb-search-monarch"), _load("tmdb-search-tv-monarch"))
        ranked = rank_search_results("monarch", merged, kind="tv", now_year=NOW_YEAR)
        assert ranked[0].result.provider == "tvdb"
        assert ranked[0].result.provider_id == "422598"

    def test_merged_target_carries_the_tmdb_popularity(self) -> None:
        """The TVDB row is grafted with TMDB's popularity — that is the whole point."""
        merged = merge_tv_results(_load("tvdb-search-monarch"), _load("tmdb-search-tv-monarch"))
        target = next(r for r in merged if r.provider_id == "422598")
        assert target.popularity is not None
        assert target.popularity > 0.0

    def test_dedup_by_external_id_yields_one_row(self) -> None:
        """remote_ids names the TMDB counterpart — one media, one row."""
        merged = merge_tv_results(_load("tvdb-search-monarch"), _load("tmdb-search-tv-monarch"))
        assert sum(1 for r in merged if "Legacy of Monsters" in r.title) == 1

    def test_dedup_by_title_and_year_when_external_id_absent(self) -> None:
        """10 of 50 live TVDB rows carry no remote_ids — fall back to title+year."""
        tvdb = [SearchResult(provider="tvdb", provider_id="9", title="Monarch", year=2022, media_type="tv")]
        tmdb = [
            SearchResult(
                provider="tmdb",
                provider_id="125713",
                title="Monarch",
                year=2022,
                media_type="tv",
                popularity=4.2,
            )
        ]
        merged = merge_tv_results(tvdb, tmdb)
        assert len(merged) == 1
        assert merged[0].provider == "tvdb"
        assert merged[0].popularity == 4.2

    def test_unmatched_rows_are_kept_not_dropped(self) -> None:
        """When nothing correlates, show both. Losing a row is worse than showing two.

        The operator can arbitrate between two candidates on screen; they cannot
        arbitrate one that silently vanished.
        """
        tvdb = [SearchResult(provider="tvdb", provider_id="9", title="Alpha", year=2001, media_type="tv")]
        tmdb = [SearchResult(provider="tmdb", provider_id="8", title="Beta", year=2015, media_type="tv")]
        merged = merge_tv_results(tvdb, tmdb)
        assert len(merged) == 2

    def test_tmdb_only_series_survives_with_tmdb_identity(self) -> None:
        """A show TVDB does not know is better followed by TMDB id than invisible."""
        tmdb = [SearchResult(provider="tmdb", provider_id="777", title="Gamma", year=2024, media_type="tv")]
        merged = merge_tv_results([], tmdb)
        assert len(merged) == 1
        assert merged[0].provider == "tmdb"

    def test_empty_both_sides(self) -> None:
        """No candidates anywhere yields no rows, not an exception."""
        assert merge_tv_results([], []) == []


class TestProviderFailSoft:
    """One provider failing degrades the search; it never kills it — and it is logged."""

    class _Boom:
        """A client whose search always raises."""

        def search_series(self, query: str, year: int | None) -> list[SearchResult]:
            raise RuntimeError("tvdb down")

        def search_tv(self, query: str, year: int | None) -> list[SearchResult]:
            raise RuntimeError("tmdb down")

    class _Ok:
        """A client returning one canned row."""

        def __init__(self, row: SearchResult) -> None:
            self.row = row

        def search_series(self, query: str, year: int | None) -> list[SearchResult]:
            return [self.row]

        def search_tv(self, query: str, year: int | None) -> list[SearchResult]:
            return [self.row]

    def test_tvdb_failure_still_serves_tmdb(self, caplog: pytest.LogCaptureFixture) -> None:
        """TVDB down: the TMDB rows are still served, and the failure is logged."""
        row = SearchResult(provider="tmdb", provider_id="1", title="Monarch", year=2023, media_type="tv")
        with caplog.at_level("WARNING"):
            out = gather_tv_candidates(self._Boom(), self._Ok(row), "monarch")
        assert [r.provider for r in out] == ["tmdb"]
        assert "search_tv_provider_degraded" in caplog.text

    def test_tmdb_failure_still_serves_tvdb(self, caplog: pytest.LogCaptureFixture) -> None:
        """TMDB down: the TVDB rows are still served, and the failure is logged."""
        row = SearchResult(provider="tvdb", provider_id="2", title="Monarch", year=2023, media_type="tv")
        with caplog.at_level("WARNING"):
            out = gather_tv_candidates(self._Ok(row), self._Boom(), "monarch")
        assert [r.provider for r in out] == ["tvdb"]
        assert "search_tv_provider_degraded" in caplog.text

    def test_both_down_returns_empty_without_raising(self) -> None:
        """Total provider outage yields no candidates — never an exception."""
        assert gather_tv_candidates(self._Boom(), self._Boom(), "monarch") == []

    def test_both_down_raises_when_the_caller_asks_to_tell_it_from_no_match(self) -> None:
        """With ``raise_when_all_fail`` a total outage is a failure, not « nothing found »."""
        with pytest.raises(TvProvidersFailed):
            gather_tv_candidates(self._Boom(), self._Boom(), "monarch", raise_when_all_fail=True)

    def test_one_down_still_serves_the_other_when_the_caller_asks_to_raise(self) -> None:
        """Only BOTH providers failing raises: one answering is a degraded answer, served."""
        row = SearchResult(provider="tmdb", provider_id="1", title="Monarch", year=2023, media_type="tv")
        out = gather_tv_candidates(self._Boom(), self._Ok(row), "monarch", raise_when_all_fail=True)
        assert [r.provider for r in out] == ["tmdb"]

    def test_both_empty_is_no_match_not_a_failure_when_the_caller_asks_to_raise(self) -> None:
        """Two providers that answer with nothing are « no match »: no exception."""

        class _Empty:
            def search_series(self, query: str, year: int | None) -> list[SearchResult]:
                return []

            def search_tv(self, query: str, year: int | None) -> list[SearchResult]:
                return []

        assert gather_tv_candidates(_Empty(), _Empty(), "monarch", raise_when_all_fail=True) == []


class TestYearAgreement:
    """The resolution deck knows a year; the acquisition search does not (DESIGN §8)."""

    @staticmethod
    def _pair() -> list[SearchResult]:
        """Two same-title films a decade apart."""
        return [
            SearchResult(provider="tmdb", provider_id="1", title="Alpha", year=1999, media_type="movie"),
            SearchResult(provider="tmdb", provider_id="2", title="Alpha", year=2011, media_type="movie"),
        ]

    def test_matching_year_wins(self) -> None:
        """With a year in hand, the matching release comes first."""
        ranked = rank_search_results("Alpha", self._pair(), kind="movie", now_year=NOW_YEAR, query_year=1999)
        assert ranked[0].result.provider_id == "1"

    def test_without_a_year_recency_decides(self) -> None:
        """No year supplied: the term vanishes and the newer release leads."""
        ranked = rank_search_results("Alpha", self._pair(), kind="movie", now_year=NOW_YEAR)
        assert ranked[0].result.provider_id == "2"

    def test_year_mismatch_demotes_but_never_rejects(self) -> None:
        """A wrong year must not delete a candidate — a remake stays findable.

        This is the deliberate difference from the scrape matcher, where a year
        mismatch is grounds for rejection because identity is the question.
        """
        ranked = rank_search_results("Alpha", self._pair(), kind="movie", now_year=NOW_YEAR, query_year=1999)
        assert len(ranked) == 2
        assert all(item.score > 0.0 for item in ranked)

    def test_off_by_one_year_is_neutral(self) -> None:
        """Regional release dates straddle year boundaries; ±1 must not penalise."""
        lot = [SearchResult(provider="tmdb", provider_id="1", title="Alpha", year=2000, media_type="movie")]
        exact = rank_search_results("Alpha", lot, kind="movie", now_year=NOW_YEAR, query_year=2001)
        far = rank_search_results("Alpha", lot, kind="movie", now_year=NOW_YEAR, query_year=2010)
        assert exact[0].score > far[0].score


class TestCrossKindComparability:
    """Movies and shows are ranked together — their scores must be comparable.

    Popularity is normalised against the most popular candidate in the lot. When
    each kind was ranked in its own call, the normalisation ran twice on two
    different maxima and produced two incomparable 1.000s, which were then sorted
    against each other. Measured in production on 2026-08-05: 'monarch' in « Tout »
    put *Monarch City* (popularity 2.19, top of a weak movie lot) ahead of
    *Monarch: Legacy of Monsters* (popularity 34.45) — a 16× popularity gap
    erased, and recency broke the tie the wrong way.
    """

    @staticmethod
    def _mixed() -> list[SearchResult]:
        """A weak-but-recent film alongside a genuinely popular show."""
        return [
            SearchResult(
                provider="tmdb",
                provider_id="1469143",
                title="Monarch City",
                year=2025,
                media_type="movie",
                popularity=2.19,
            ),
            SearchResult(
                provider="tvdb",
                provider_id="422598",
                title="Monarch: Legacy of Monsters",
                year=2023,
                media_type="tv",
                popularity=34.45,
            ),
        ]

    def test_popular_show_outranks_obscure_recent_film(self) -> None:
        """One ranking pass over the union — the 16× popularity gap must survive."""
        ranked = rank_search_results("monarch", self._mixed(), kind="all", now_year=NOW_YEAR)
        assert ranked[0].result.provider_id == "422598"

    def test_normalisation_uses_the_whole_lot(self) -> None:
        """The weak candidate must NOT normalise to 1.0 just for topping its kind."""
        ranked = rank_search_results("monarch", self._mixed(), kind="all", now_year=NOW_YEAR)
        city = next(r for r in ranked if r.result.provider_id == "1469143")
        show = next(r for r in ranked if r.result.provider_id == "422598")
        assert show.score > city.score


class TestAnExactTitleComesFirst:
    """What is called exactly what was typed comes first, then the most known (the operator's screen, 2026-12-29)."""

    @staticmethod
    def _one(
        title: str,
        year: int,
        popularity: float,
        original: str = "",
        aliases: tuple[str, ...] = (),
        votes: int | None = None,
    ) -> SearchResult:
        """One candidate, its popularity as TMDB gave it that day."""
        return SearchResult(
            provider="tmdb",
            provider_id=f"{title}-{year}",
            title=title,
            original_title=original,
            year=year,
            media_type="movie",
            popularity=popularity,
            aliases=aliases,
            vote_count=votes,
        )

    def _order(self, query: str, *lot: SearchResult) -> list[str]:
        """The ids, best first."""
        return [one.result.provider_id for one in rank_search_results(query, list(lot), kind="all", now_year=NOW_YEAR)]

    def test_a_film_of_that_name_beats_a_show_an_alias_names(self) -> None:
        """« El embarcadero » is « La jetée » in France only by an alias, and was first."""
        order = self._order(
            "La Jetée",
            self._one("El embarcadero", 2019, 9.74, "The Pier", ("La jetée",)),
            self._one("La Jetée", 1962, 4.02),
            self._one("La Jetée 2", 2023, 0.12),
        )
        assert order[0] == "La Jetée-1962"

    def test_the_film_of_that_name_beats_its_sequel(self) -> None:
        """« dune » listed the third part, not released yet, before the film of 2021."""
        order = self._order(
            "dune",
            self._one("Dune : Troisième partie", 2026, 305.4, "Dune: Part Three"),
            self._one("Dune : Deuxième partie", 2024, 137.6, "Dune: Part Two"),
            self._one("Dune", 2021, 117.8),
        )
        assert order[0] == "Dune-2021"

    def test_among_exact_titles_the_known_one_is_first_whatever_tells_them_apart(self) -> None:
        """« The Office (US) » is called « The Office » as the British one is."""
        order = self._order(
            "the office",
            self._one("The Office", 2001, 14.9),
            self._one("The Office (US)", 2005, 140.9),
            self._one("Office Worker", 2026, 60.0),
        )
        assert order[0] == "The Office (US)-2005"

    def test_an_obscure_namesake_does_not_lead(self) -> None:
        """A film nobody knows does not pass before the one meant for being called by the word typed."""
        order = self._order("monarch", self._one("Monarch", 2022, 7.1), self._one("Monarch: Legacy", 2023, 28.3))
        assert order[0] == "Monarch: Legacy-2023"

    def test_heat_is_the_film_of_1995_whatever_series_is_the_talk_of_the_month(self) -> None:
        """The dev replay's own list, in its order: « Heat » came third. Its figures are set to give that order."""
        lot = (
            self._one("WWE Heat", 1998, 9.0, "Sunday Night Heat", ("Heat",), votes=20),
            self._one("Heated Rivalry", 2025, 160.0, votes=900),
            self._one("Heat", 1995, 21.0, votes=7600),
            self._one("Heathers", 2018, 12.0, votes=130),
            self._one("HEAT", 2023, 3.0, votes=4),
        )
        assert self._order("Heat", *lot)[0] == "Heat-1995"

    @pytest.mark.parametrize("query", ["Mission Impossible", "mission: impossible", "MISSION IMPOSSIBLE"])
    def test_mission_impossible_is_found_with_or_without_its_colon(self, query: str) -> None:
        """A colon became a second space, and the title typed without it was no longer the film's."""
        sequels = [
            self._one(f"Mission : Impossible - {part}", year, popularity, f"Mission: Impossible - {part}", votes=9000)
            for part, year, popularity in (
                ("The Final Reckoning", 2025, 140.0),
                ("Dead Reckoning", 2023, 60.0),
                ("Fallout", 2018, 45.0),
                ("Rogue Nation", 2015, 40.0),
                ("Ghost Protocol", 2011, 38.0),
            )
        ]
        film = self._one("Mission : Impossible", 1996, 30.0, "Mission: Impossible", votes=9100)
        series = self._one("Mission : Impossible", 1966, 15.0, "Mission: Impossible", votes=310)
        assert self._order(query, *sequels, series, film)[:2] == [film.provider_id, series.provider_id]

    def test_accents_are_set_aside(self) -> None:
        """« amelie » is « Amélie »."""
        order = self._order(
            "amelie", self._one("Amelie rennt", 2026, 90.0, votes=50), self._one("Amélie", 2001, 20.0, votes=11500)
        )
        assert order[0] == "Amélie-2001"

    def test_an_exact_title_comes_first_however_close_the_others_score(self) -> None:
        """An alias, today's popularity and this year's date together do not pass before the title itself."""
        order = self._order(
            "heat",
            self._one("Hot Stuff", NOW_YEAR, 900.0, aliases=("Heat",), votes=9000),
            self._one("Heat", 1960, 0.4, votes=301),
        )
        assert order[0] == "Heat-1960"

    def test_among_exact_titles_the_best_known_is_first_not_the_most_recent(self) -> None:
        """Two films of one name: this year's obscurer one stays second."""
        order = self._order(
            "heat", self._one("Heat", NOW_YEAR, 18.0, votes=400), self._one("Heat", 1986, 21.0, votes=7600)
        )
        assert order == ["Heat-1986", f"Heat-{NOW_YEAR}"]


class TestDisplayTitleIsAName:
    """The title the screen shows is one of the names of a row: what is read there is what is typed (2026-12-30)."""

    @staticmethod
    def _pair() -> tuple[SearchResult, SearchResult]:
        """The same TVDB row without and with a display title (invented names)."""
        plain = SearchResult(
            provider="tvdb",
            provider_id="7",
            title="Quillon Reach",
            year=2020,
            media_type="tv",
            aliases=("Quillon Landing",),
        )
        return plain, SearchResult(**{**plain.__dict__, "display_title": "Quillon Landing"})

    @pytest.mark.parametrize("query", ["Quillon Reach", "Quillon Landing"])
    def test_the_scrape_scoring_does_not_read_it(self, query: str) -> None:
        """A query in either name scores the same with and without the display title, and matches."""
        plain, shown = self._pair()
        assert _score_result(query, 2020, shown) == _score_result(query, 2020, plain)
        assert _score_result(query, 2020, shown) > 0.9

    def test_the_title_shown_ranks_before_an_alias(self) -> None:
        """The person reads « Quillon Landing » and types it: that row is called so, the other only elsewhere."""
        plain, shown = self._pair()
        alone, named = (
            rank_search_results("Quillon Landing", [row], kind="tv", now_year=NOW_YEAR)[0].score
            for row in (plain, shown)
        )
        assert named > alone

    def test_two_providers_are_joined_by_the_title_shown(self) -> None:
        """TVDB titles in English where TMDB answers in French: the show was listed twice."""
        _plain, shown = self._pair()
        at_tmdb = SearchResult(
            provider="tmdb", provider_id="9", title="Quillon Landing", year=2020, media_type="tv", popularity=4.0
        )
        merged = merge_tv_results([shown], [at_tmdb])
        assert [(one.provider, one.popularity) for one in merged] == [("tvdb", 4.0)]


class TestNamesJoinOneShowOnly:
    """A name and a year join two rows only when nothing else is called so."""

    @staticmethod
    def _row(provider: str, provider_id: str, title: str, year: int, **more: Any) -> SearchResult:
        """A show row."""
        more = {"overview": "x", **more}
        return SearchResult(provider=provider, provider_id=provider_id, title=title, year=year, media_type="tv", **more)

    def test_an_id_is_read_before_any_name(self) -> None:
        """TVDB names the second TMDB row: the first, called the same, is another show and stays."""
        merged = merge_tv_results(
            [self._row("tvdb", "1", "Split", 2023, external_ids={"tmdb": "20"})],
            [self._row("tmdb", "10", "Split", 2023), self._row("tmdb", "20", "Split", 2023)],
        )
        assert [(one.provider, one.external_ids.get("tmdb", one.provider_id)) for one in merged] == [
            ("tvdb", "20"),
            ("tmdb", "10"),
        ]

    def test_two_of_that_name_that_year_are_left_apart(self) -> None:
        """Which is which cannot be told."""
        merged = merge_tv_results(
            [self._row("tvdb", "1", "Split", 2023), self._row("tvdb", "2", "Split (2023)", 2023)],
            [self._row("tmdb", "10", "SPLIT", 2023)],
        )
        assert len(merged) == 3

    @pytest.mark.parametrize(
        ("title", "votes", "overview", "left"),
        [("Heist", 2, "", 1), ("Heist", 2, "x", 2), ("Heist", 40, "", 2), ("Heist II", 2, "", 2)],
    )
    def test_an_empty_entry_of_a_show_already_joined_is_its_double(
        self, title: str, votes: int, overview: str, left: int
    ) -> None:
        """« La casa de papel » (2017) is twice at TMDB; one with a text, voted for or called otherwise is a show."""
        merged = merge_tv_results(
            [self._row("tvdb", "1", "Heist", 2017, external_ids={"tmdb": "10"})],
            [
                self._row("tmdb", "10", "Heist", 2017),
                self._row("tmdb", "11", title, 2017, vote_count=votes, overview=overview),
            ],
        )
        assert len(merged) == left


class TestOneProviderListsAShowTwice:
    """TVDB and TMDB hold some shows twice, each entry with a text: a person is offered one."""

    TEXT = "Le Xe siècle marque un véritable tournant dans l'histoire de la Scandinavie, et de ses rois."

    @staticmethod
    def _tvdb(provider_id: str, title: str, year: int | None = 2025, **more: Any) -> SearchResult:
        """A TVDB row."""
        return SearchResult(
            provider="tvdb", provider_id=provider_id, title=title, year=year, media_type=MediaType.TV, **more
        )

    def test_the_same_text_is_the_same_show(self) -> None:
        """« Vikings : La saga des Bluetooth », a letter apart: the entry TMDB knows is kept."""
        merged = merge_tv_results(
            [
                self._tvdb("1", "Bluetooth", overview=self.TEXT[1:]),
                self._tvdb("2", "Bluetooth", overview=self.TEXT, external_ids={"tmdb": "10"}),
            ],
            [
                SearchResult(
                    provider="tmdb", provider_id="10", title="x", year=2025, media_type=MediaType.TV, popularity=1.0
                )
            ],
        )
        assert [one.provider_id for one in merged] == ["2"]

    def test_the_same_first_day_is_the_same_show(self) -> None:
        """« The Brave of Gold Goldran », 4 February 1995, under two texts."""
        rows = [
            self._tvdb("1", "Goldran", overview="One text of it.", released="1995-02-04"),
            self._tvdb("2", "Goldran", overview="Another text.", released="1995-02-04"),
        ]
        assert [one.provider_id for one in merge_tv_results(rows, [])] == ["1"]

    def test_two_shows_of_one_name_and_one_year_are_two(self) -> None:
        """Two « Sherlock Holmes » began in 1984: the one of Granada, and the one of the dogs."""
        rows = [
            self._tvdb("77728", "Sherlock Holmes (1984)", 1984, overview=self.TEXT, released="1984-04-24"),
            self._tvdb("73082", "Sherlock Holmes", 1984, overview="Des chiens. " * 6, released="1984-11-06"),
        ]
        assert len(merge_tv_results(rows, [])) == 2

    @pytest.mark.parametrize(("overview", "left"), [("", 1), ("A prison.", 2)])
    def test_a_show_announced_without_a_date(self, overview: str, left: int) -> None:
        """No year joins the two entries: the empty one says nothing more."""
        merged = merge_tv_results(
            [self._tvdb("1", "Black Creek", None, overview="An ex-soldier.")],
            [
                SearchResult(
                    provider="tmdb",
                    provider_id="10",
                    title="Black Creek",
                    media_type=MediaType.TV,
                    vote_count=0,
                    overview=overview,
                )
            ],
        )
        assert len(merged) == left


class TestWholeWords:
    """A word typed is a word of the title, not some of its letters."""

    def test_the_letters_of_a_longer_word_come_after_the_word(self) -> None:
        """« flow » listed « The Nokdu Flower » before the film of that name."""
        lot = [
            SearchResult(
                provider="tmdb",
                provider_id="flower",
                title="The Nokdu Flower",
                year=2019,
                popularity=26.5,
                vote_count=8,
            ),
            SearchResult(
                provider="tmdb",
                provider_id="flow",
                title="Flow, le chat qui n'avait plus peur de l'eau",
                year=2024,
                popularity=6.0,
                vote_count=1100,
            ),
        ]
        ranked = rank_search_results("flow", lot, kind="all", now_year=NOW_YEAR)
        assert [one.result.provider_id for one in ranked] == ["flow", "flower"]

    def test_a_title_with_another_number_is_another_film(self) -> None:
        """« shrek 3 » listed « Shrek 2 » first: the third one carries no number in French."""
        lot = [
            SearchResult(
                provider="tmdb", provider_id="2", title="Shrek 2", year=2004, popularity=20.0, vote_count=14000
            ),
            SearchResult(
                provider="tmdb",
                provider_id="3",
                title="Shrek le troisième",
                year=2007,
                popularity=15.0,
                vote_count=10000,
            ),
        ]
        ranked = rank_search_results("shrek 3", lot, kind="all", now_year=NOW_YEAR)
        assert [one.result.provider_id for one in ranked] == ["3", "2"]
