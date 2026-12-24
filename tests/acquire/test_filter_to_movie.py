"""acq-identity #28 — the movie grab must respect the added media's identity.

A bare movie title query (« Wicker ») pulls every « Wicker* » film from the
title-based trackers; with no provider-ID on a tracker result, ranking would
pick the highest-seeded one — a DIFFERENT film (the Wicker incident, §5/§7).
``filter_to_movie`` verifies each release's parsed title+year against the wanted
movie, and ``build_search_query`` narrows the query with the year.
"""

from __future__ import annotations

from personalscraper.acquire.domain import WantedItem
from personalscraper.acquire.orchestrator import build_search_query, filter_to_movie
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize


def _result(title: str, seeders: int = 10) -> TrackerResult:
    """A TrackerResult with only the fields the filter reads (title)."""
    return TrackerResult(
        provider="c411",
        tracker_id=title[:8],
        title=title,
        size=ByteSize(4_000_000_000),
        seeders=seeders,
        leechers=0,
    )


def _movie(tvdb: int | None = None, tmdb: int | None = 1195803) -> WantedItem:
    """A movie WantedItem."""
    return WantedItem(
        media_ref=MediaRef(tvdb_id=tvdb, tmdb_id=tmdb), kind="movie", status="searching", enqueued_at=0, followed_id=1
    )


class TestFilterToMovie:
    """filter_to_movie keeps the wanted film, drops the wrong ones (#28)."""

    def test_wrong_year_film_is_dropped(self) -> None:
        """« Wicker » (2026) query returns « The Wicker Man » (2006) — dropped on year."""
        right = _result("Wicker.2026.1080p.WEB-DL.x265-GRP", seeders=5)
        wrong = _result("The.Wicker.Man.2006.1080p.BluRay.x264-OLD", seeders=999)
        kept = filter_to_movie([right, wrong], ["Wicker"], 2026)
        assert right in kept
        assert wrong not in kept, "a different-year film must never survive the identity filter"

    def test_high_seeded_wrong_film_never_wins(self) -> None:
        """Even a massively-seeded wrong-year release is filtered BEFORE ranking."""
        wrong = _result("Wicker.Park.2004.1080p.BluRay-XX", seeders=100000)
        kept = filter_to_movie([wrong], ["Wicker"], 2026)
        assert kept == []

    def test_matching_year_within_tolerance_kept(self) -> None:
        """A ±1-year release (production vs release year drift) survives."""
        near = _result("Wicker.2025.2160p.WEB-DL", seeders=3)
        assert near in filter_to_movie([near], ["Wicker"], 2026)

    def test_release_without_year_is_kept(self) -> None:
        """A release with no parseable year can't be refuted on the year axis."""
        no_year = _result("Wicker.1080p.WEB-DL.x265-GRP")
        assert no_year in filter_to_movie([no_year], ["Wicker"], 2026)

    def test_unrelated_title_is_dropped(self) -> None:
        """A wholly-unrelated film is dropped by the (loose) title guard."""
        unrelated = _result("Batman.2026.1080p.WEB-DL", seeders=50)
        assert unrelated not in filter_to_movie([unrelated], ["Wicker"], 2026)

    def test_no_year_wanted_keeps_only_the_title_word_for_word(self) -> None:
        """When the follow has no year, the year check is off and the title must match word for word (row 851)."""
        a = _result("Wicker.2026.1080p")
        b = _result("The.Wicker.Man.2006.1080p")
        kept = filter_to_movie([a, b], ["Wicker"], None)
        # The year cannot tell them apart, so a title with words of its own is refused.
        assert a in kept
        assert b not in kept


class TestSequelIdentity:
    """A sequel and its first film are told apart, with or without a wanted year (row 851)."""

    def test_unreleased_sequel_never_takes_its_first_film_without_year(self) -> None:
        """Wanted « Invented Saga 5 » with no year: the first film's release is refused."""
        first_film = _result("Invented.Saga.2009.1080p.DDP.5.1.x264-GRP", seeders=999)
        assert filter_to_movie([first_film], ["Invented Saga 5", "Invented Saga 5"], None) == []

    def test_unreleased_sequel_never_takes_its_first_film_with_year(self) -> None:
        """Wanted « Invented Saga 5 » of a future year: the first film's release of another year is refused."""
        first_film = _result("Invented.Saga.2009.1080p.DDP.5.1.x264-GRP", seeders=999)
        sequel = _result("Invented.Saga.5.2031.1080p.WEB-DL.x264-GRP")
        assert filter_to_movie([first_film, sequel], ["Invented Saga 5", "Invented Saga 5"], 2031) == [sequel]

    def test_first_film_never_takes_its_sequel_without_year(self) -> None:
        """Wanted « Invented Saga » with no year: the sequel's release is refused."""
        sequel = _result("Invented.Saga.5.1080p.WEB-DL.x264-GRP", seeders=999)
        first_film = _result("Invented.Saga.2009.1080p.WEB-DL.x264-GRP")
        assert filter_to_movie([sequel, first_film], ["Invented Saga"], None) == [first_film]

    def test_dropped_subtitle_still_accepted_when_the_year_agrees(self) -> None:
        """With a wanted year that agrees, a release that drops the subtitle is still accepted."""
        release = _result("Invented.Saga.2031.1080p.WEB-DL.x264-GRP")
        assert filter_to_movie([release], ["Invented Saga: The Long Subtitle"], 2031) == [release]

    def test_a_part_number_is_not_dropped_without_year(self) -> None:
        """Guessit takes ``Part.5`` out of the parsed title: wanted « Invented Saga » with no year refuses it."""
        sequel = _result("Invented.Saga.Part.5.1080p.WEB-DL.x264-GRP")
        assert filter_to_movie([sequel], ["Invented Saga"], None) == []

    def test_a_part_number_spelled_out_still_matches_without_year(self) -> None:
        """« Invented Saga: Part Five » with no year accepts ``Invented.Saga.Part.5``."""
        release = _result("Invented.Saga.Part.5.1080p.WEB-DL.x264-GRP")
        assert filter_to_movie([release], ["Invented Saga: Part Five"], None) == [release]

    def test_an_article_may_be_left_out_and_a_year_only_when_stated_without_year(self) -> None:
        """« The Invented Saga (2031) » accepts ``Invented.Saga.2031`` but not ``Invented.Saga`` (row 861).

        An article tells no title apart; a year-like word does, and may be left out only when the release
        states that year apart from its title.
        """
        stated = _result("Invented.Saga.2031.1080p.WEB-DL.x264-GRP")
        unstated = _result("Invented.Saga.1080p.WEB-DL.x264-GRP")
        assert filter_to_movie([stated, unstated], ["The Invented Saga (2031)"], None) == [stated]

    def test_glued_word_still_matches_without_year(self) -> None:
        """Word for word reads a glued elision as the two words it spells (``DAller`` for « d'aller »)."""
        release = _result("Avant.DAller.Plus.Loin.1080p.WEB-DL.x264-GRP")
        assert filter_to_movie([release], ["Avant d'aller plus loin"], None) == [release]


class TestMovieQueryYear:
    """build_search_query narrows a movie query with the year (#28)."""

    def test_movie_query_appends_year(self) -> None:
        """A movie query with a known year becomes « {title} {year} »."""
        assert build_search_query(_movie(), "Wicker", 2026) == "Wicker 2026"

    def test_movie_query_without_year_is_title_only(self) -> None:
        """A movie query with no year stays « {title} » (legacy)."""
        assert build_search_query(_movie(), "Wicker", None) == "Wicker"

    def test_episode_query_ignores_year(self) -> None:
        """An episode query is « {title} SxxEyy » — the year is not appended."""
        ep = WantedItem(
            media_ref=MediaRef(tvdb_id=382389),
            kind="episode",
            status="searching",
            enqueued_at=0,
            season=3,
            episode=9,
            followed_id=1,
        )
        assert build_search_query(ep, "Star Trek", 2022) == "Star Trek S03E09"


class TestFilterToMovieCrossLanguage:
    """#435 — a release named in the ORIGINAL language must match the follow.

    The prod incident, verbatim: « Avant d'aller dormir » (tmdb 204922, 2014)
    is released as `Before.I.Go.To.Sleep.2014.MULTI.VFI...` on C411. With only
    the French display title, the guard scored 25 < 60 and dropped the correct
    film before the year — the real discriminator — was even consulted.
    """

    PROD_RELEASE = "Before.I.Go.To.Sleep.2014.MULTI.VFI.1080p.BluRay.EAC3.5.1.x265-notag"

    def test_prod_release_kept_with_both_titles(self) -> None:
        """The exact prod pair: display + original title → the release survives."""
        release = _result(self.PROD_RELEASE, seeders=7)
        kept = filter_to_movie([release], ["Avant d'aller dormir", "Before I Go to Sleep"], 2014)
        assert release in kept, "#435 regression: the original-title release must survive the identity filter"

    def test_prod_release_dropped_with_display_title_only(self) -> None:
        """Documents the pre-#435 hole: the French title alone rejects the film."""
        release = _result(self.PROD_RELEASE, seeders=7)
        assert filter_to_movie([release], ["Avant d'aller dormir"], 2014) == []

    def test_unrelated_release_still_dropped_with_both_titles(self) -> None:
        """The loose guard still drops the wholly-unrelated against EVERY title."""
        unrelated = _result("Batman.2014.1080p.WEB-DL", seeders=50)
        kept = filter_to_movie([unrelated], ["Avant d'aller dormir", "Before I Go to Sleep"], 2014)
        assert kept == []

    def test_wrong_year_still_dropped_despite_original_title_match(self) -> None:
        """The year discriminator survives the multi-title change intact."""
        remake = _result("Before.I.Go.To.Sleep.1998.1080p.BluRay-OLD", seeders=9)
        kept = filter_to_movie([remake], ["Avant d'aller dormir", "Before I Go to Sleep"], 2014)
        assert kept == []

    def test_a_bare_string_is_rejected(self) -> None:
        """A str is a Sequence[str] of CHARACTERS — the filter must refuse it loudly."""
        import pytest

        with pytest.raises(TypeError):
            filter_to_movie([_result(self.PROD_RELEASE)], "Avant d'aller dormir", 2014)  # type: ignore[arg-type]

    def test_empty_and_none_titles_are_ignored(self) -> None:
        """None/empty entries (no original title stored) degrade to the single-title behavior."""
        release = _result(self.PROD_RELEASE, seeders=7)
        kept = filter_to_movie([release], ["Avant d'aller dormir", ""], 2014)
        assert kept == []

    def test_all_empty_titles_fail_closed(self) -> None:
        """A nameless follow (every title empty/None) drops every parseable release.

        Review finding on the first cut of #435: filtering out empty entries
        and then short-circuiting on an empty list DISABLED the title guard for
        exactly the rows carrying the least identity — a nameless follow with
        no year would have grabbed the highest-seeded unrelated release (the
        Wicker class of incident). The guard must stay fail-closed, matching
        the pre-#435 behavior of a nameless row (score vs "" was 0 → drop all).
        """
        release = _result(self.PROD_RELEASE, seeders=7)
        assert filter_to_movie([release], ["", None], 2014) == []
        assert filter_to_movie([release], ["", None], None) == [], "no year AND no title must never fail open"
