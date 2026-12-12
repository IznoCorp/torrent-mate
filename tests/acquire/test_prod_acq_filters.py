"""Regression tests for three acquisition defects found by the 2026-12-12 prod audit.

1. **Season year window.** ``filter_to_season`` took ``Les.Groos.2026.S01`` as
   season 1 of « Les Groos », a season that aired 2022-2023: the season marker
   matched and nothing checked the release year against the season's air years.
   The 2026 release is a different season (TVDB S02), so a pack (or an episode)
   whose year lies outside the window ``[show's first air year - 1, season's last
   air year + 1]`` is now dropped.
2. **Identity guard normalisation.** The identity guards compared the release's
   parsed title with the wanted title raw, so case and apostrophes counted:
   ``L Empire Lvmh`` vs ``L'empire LVMH`` scored 53 < 60 and the right release was
   rejected. The comparison now runs through rapidfuzz's ``default_process``.
3. **Apostrophe in the query.** ``Soixante 80's 2026`` returns nothing on C411
   while ``Soixante 80s 2026`` finds the release (measured 2026-12-12): the
   tracker query drops apostrophes.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from personalscraper.acquire._dedup import SearchOutcome
from personalscraper.acquire.desired import QualityProfile
from personalscraper.acquire.domain import AiredEpisodeRow, WantedItem
from personalscraper.acquire.orchestrator import (
    GrabOrchestrator,
    build_search_query,
    filter_to_episode,
    filter_to_movie,
    filter_to_season,
    season_year_window,
)
from personalscraper.api._units import ByteSize
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.conf.models.acquire import BandwidthConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef

#: The prod release that was grabbed as « Les Groos » season 1 (2026-08-28).
GROOS_2026_PACK = "Les.Groos.2026.S01.VFF.1080p.WEBRip.AAC.2.0.H265-LOLOPC"

#: « Les Groos » season 1 aired 2022-01-27 .. 2023-08-04 (prod aired catalog).
GROOS_S1_WINDOW = (2022, 2023)

#: The C411 release of « L'empire LVMH » the identity guard rejected.
LVMH_PACK = "L.Empire.Lvmh.2026.S01.DOC.MULTI.VFF.1080p.WEBRip.AAC.2.0.x265-LOLOPC"


def _result(title: str, info_hash: str = "aaaa1234") -> TrackerResult:
    """A TrackerResult that survives the hard filters (1080p, seeded, VF)."""
    return TrackerResult(
        provider="c411",
        tracker_id=title[:8],
        title=title,
        size=ByteSize(10_000_000_000),
        seeders=50,
        leechers=0,
        resolution="1080p",
        info_hash=info_hash,
        download_url="https://c411.test/torrent/1",
    )


def _item(kind: str, season: int | None = None, episode: int | None = None) -> WantedItem:
    """A claimed wanted item of a followed series."""
    return WantedItem(
        media_ref=MediaRef(tvdb_id=402542),
        kind=kind,  # type: ignore[arg-type]
        status="searching",
        enqueued_at=1_700_000_000,
        followed_id=37,
        season=season,
        episode=episode,
    )


def _aired(season: int, episode: int, air_date: str) -> AiredEpisodeRow:
    """One aired-catalog row of follow 37."""
    return AiredEpisodeRow(followed_id=37, season=season, episode=episode, title=None, air_date=air_date, updated_at=0)


def _titles(results: list[TrackerResult]) -> list[str]:
    """The titles of the kept results."""
    return [r.title for r in results]


class TestSeasonYearWindow:
    """``season_year_window`` reads the window from the aired catalog."""

    ROWS = [
        _aired(1, 1, "2022-01-27"),
        _aired(1, 13, "2023-08-04"),
        _aired(2, 1, "2026-05-25"),
        _aired(2, 12, "2026-06-05"),
    ]

    def test_first_season(self) -> None:
        """Season 1: from the show's first air year to the season's last."""
        assert season_year_window(self.ROWS, 1) == (2022, 2023)

    def test_later_season_starts_at_the_show(self) -> None:
        """Season 2 keeps the show's first year: release names often carry it."""
        assert season_year_window(self.ROWS, 2) == (2022, 2026)

    def test_unknown_season(self) -> None:
        """A season absent from the catalog has no window."""
        assert season_year_window(self.ROWS, 3) is None

    def test_empty_catalog(self) -> None:
        """No catalog, no window."""
        assert season_year_window([], 1) is None

    def test_undated_rows_are_ignored(self) -> None:
        """Rows with an empty or malformed air date never set the window."""
        rows = [_aired(1, 1, ""), _aired(1, 2, "TBA")]
        assert season_year_window(rows, 1) is None


class TestSeasonYearGuard:
    """``filter_to_season`` drops a pack whose year lies outside the window."""

    def test_groos_2026_pack_is_not_season_one(self) -> None:
        """The prod case: the 2026 pack never passes as the 2022-2023 season."""
        kept = filter_to_season([_result(GROOS_2026_PACK)], 1, titles=["Les Groos"], year_window=GROOS_S1_WINDOW)
        assert kept == []

    def test_in_window_and_yearless_packs_are_kept(self) -> None:
        """A pack of a year inside the window, or with no year, still passes."""
        results = [
            _result("Les.Groos.2022.S01.VFF.1080p.WEB"),
            _result("Les.Groos.2023.S01.VFF.1080p.WEB"),
            _result("Les.Groos.S01.VFF.1080p.WEB"),
        ]
        kept = filter_to_season(results, 1, titles=["Les Groos"], year_window=GROOS_S1_WINDOW)
        assert _titles(kept) == _titles(results)

    def test_one_year_tolerance(self) -> None:
        """One year either side is tolerated (broadcast vs release drift)."""
        results = [_result("Show.2021.S01.1080p"), _result("Show.2024.S01.1080p")]
        kept = filter_to_season(results, 1, titles=["Show"], year_window=(2022, 2023))
        assert len(kept) == 2

    def test_show_year_on_a_later_season_is_kept(self) -> None:
        """``Show.2010.S03`` names the show's year, not the season's: kept."""
        kept = filter_to_season([_result("Show.2010.S03.1080p")], 3, titles=["Show"], year_window=(2010, 2014))
        assert len(kept) == 1

    def test_older_remake_is_dropped(self) -> None:
        """A release older than the show itself is another show (a remake)."""
        kept = filter_to_season(
            [_result("Shogun.1980.S01.MULTI.1080p")], 1, titles=["Shogun"], year_window=(2024, 2024)
        )
        assert kept == []

    def test_year_that_is_the_title_is_not_a_year(self) -> None:
        """« 1923 »: the number guessit reads as a year is the show's title."""
        kept = filter_to_season(
            [_result("1923.S02.MULTi.1080p.WEB.x264-GRP")], 2, titles=["1923"], year_window=(2022, 2025)
        )
        assert len(kept) == 1

    def test_no_window_keeps_legacy_behaviour(self) -> None:
        """Without a window (no catalog) the year is not checked."""
        kept = filter_to_season([_result(GROOS_2026_PACK)], 1, titles=["Les Groos"])
        assert len(kept) == 1


class TestEpisodeYearGuard:
    """``filter_to_episode`` applies the same window to single episodes."""

    def test_groos_2026_episode_is_not_season_one(self) -> None:
        """``Les.Groos.2026.S01E03`` is an episode of the 2026 season, not of S01."""
        kept = filter_to_episode(
            [_result("Les.Groos.2026.S01E03.VFF.1080p.WEB")],
            1,
            3,
            titles=["Les Groos"],
            year_window=GROOS_S1_WINDOW,
        )
        assert kept == []

    def test_yearless_episode_is_kept(self) -> None:
        """An episode with no year in its name is not refuted by the window."""
        kept = filter_to_episode(
            [_result("Les.Groos.S01E03.VFF.1080p.WEB")], 1, 3, titles=["Les Groos"], year_window=GROOS_S1_WINDOW
        )
        assert len(kept) == 1


class TestIdentityGuardNormalisation:
    """Case and apostrophes no longer reject the right release."""

    def test_season_pack(self) -> None:
        """The prod case: the L'empire LVMH pack passes the season guard."""
        kept = filter_to_season([_result(LVMH_PACK)], 1, titles=["L'empire LVMH"])
        assert _titles(kept) == [LVMH_PACK]

    def test_episode(self) -> None:
        """The episode guard normalises too."""
        title = "L.Empire.Lvmh.S01E01.DOC.VFF.1080p.WEB"
        kept = filter_to_episode([_result(title)], 1, 1, titles=["L'empire LVMH"])
        assert _titles(kept) == [title]

    def test_movie(self) -> None:
        """The movie guard normalises too."""
        title = "L.Empire.Lvmh.2026.DOC.VFF.1080p.WEB"
        kept = filter_to_movie([_result(title)], ["L'empire LVMH"], 2026)
        assert _titles(kept) == [title]

    def test_unrelated_show_still_rejected(self) -> None:
        """Normalising does not open the guard to the wrong show (2026-08-23 class)."""
        kept = filter_to_season([_result("Je.S.Appelle.Groot.S02.MULTI.1080p.WEB")], 2, titles=["Les Groos"])
        assert kept == []


class TestIdentityGuardTitleCoverage:
    """A release must carry the wanted title, not a title that merely looks like it.

    ``Les.Gros.Poissons.2024.S01`` scored 69 against « Les Groos » (token set,
    threshold 60) and passed for Les Groos season 1, its year inside the
    season's window (E2E replay on prod's catalog, 2026-12-12). One title must
    cover the other, word for word, case, accents and punctuation aside.
    """

    def test_ligature_title_season_pack(self) -> None:
        """Review of #1252: « Le C\u0153ur des hommes » is released as ``Le.Coeur.Des.Hommes``."""
        release = "Le.Coeur.Des.Hommes.S01.FRENCH.1080p.WEB"
        kept = filter_to_season([_result(release)], 1, titles=["Le C\u0153ur des hommes"])
        assert _titles(kept) == [release]

    def test_number_written_differently_still_needs_the_title(self) -> None:
        """Reading « II » as « 2 » does not open the guard to another title."""
        assert filter_to_movie([_result("Rocky.Balboa.2006.1080p")], ["Rocky II"], None) == []
        assert filter_to_movie([_result("Creed.II.2018.1080p")], ["Rocky II"], None) == []

    def test_lookalike_show_rejected_for_season(self) -> None:
        """The prod case: Les Gros Poissons is not Les Groos."""
        kept = filter_to_season(
            [_result("Les.Gros.Poissons.2024.S01.MULTI.VFF.1080p.WEBRip.EAC3.5.1.x264-LOLOPC")],
            1,
            titles=["Les Groos"],
            year_window=GROOS_S1_WINDOW,
        )
        assert kept == []

    def test_lookalike_show_rejected_for_episode(self) -> None:
        """The episode guard applies the same rule."""
        kept = filter_to_episode([_result("Les.Gros.Poissons.S01E03.VFF.1080p.WEB")], 1, 3, titles=["Les Groos"])
        assert kept == []

    def test_lookalike_movie_rejected(self) -> None:
        """The movie guard applies the same rule."""
        kept = filter_to_movie([_result("Les.Gros.Poissons.2024.VFF.1080p.WEB")], ["Les Groos"], 2024)
        assert kept == []

    def test_release_with_more_words_than_title_rejected(self) -> None:
        """Audit A: « Please Excuse My Younger Brothers » was grabbed for « Brothers ».

        Every word of the wanted title is in the release (token set 100), but
        the release's own words are mostly others: another title.
        """
        release = "Please.Excuse.My.Younger.Brothers.S01.MULTI.1080p.WEB"
        assert filter_to_season([_result(release)], 1, titles=["Brothers"]) == []
        assert (
            filter_to_episode([_result("Please.Excuse.My.Younger.Brothers.S01E01.1080p")], 1, 1, titles=["Brothers"])
            == []
        )
        assert filter_to_movie([_result("Please.Excuse.My.Younger.Brothers.2026.1080p")], ["Brothers"], None) == []

    @pytest.mark.parametrize(
        ("release", "wanted"),
        [
            (LVMH_PACK, "L'empire LVMH"),
            ("Soixante.80s.2026.VFF.540p.WEB.EAC3.5.1.x264-NOTAG", "Soixante 80's"),
            ("Avant.D.aller.Dormir.2014.MULTI.VFI.1080p.BluRay", "Avant d'aller dormir"),
            ("Avant.DAller.Dormir.2014.MULTI.VFI.1080p.BluRay", "Avant d'aller dormir"),
            ("Je.Sappelle.Groot.S01.MULTI.1080p.WEB", "Je s'appelle Groot"),
            ("The.Wicker.Man.2006.1080p.BluRay", "Wicker"),
            ("The.Rookie.S08.MULTI.1080p.WEB", "The Rookie : Le Flic de Los Angeles"),
            ("Tombe.Du.Ciel.S01.MULTI.1080p.WEB", "Tombé du ciel"),
            ("Dexter.Resurrection.S01.MULTI.1080p.WEB", "Dexter : Resurrection"),
            ("One.Punch.Man.S03.VOSTFR.1080p.WEB", "One-Punch Man"),
            ("Scrubs.2026.S01.MULTI.1080p.WEB", "Scrubs (2026)"),
            ("L.Amour.Na.Pas.De.Prix.2003.MULTI.1080p.WEB", "L'amour n'a pa$ de prix"),
            ("Le.Coeur.Des.Hommes.2003.FRENCH.1080p.WEB", "Le C\u0153ur des hommes"),
            ("Aeon.Flux.2005.MULTI.1080p.BluRay", "\u00c6on Flux"),
            ("Strasse.2026.1080p.WEB", "Stra\u00dfe"),
            ("Rocky.2.1979.MULTI.1080p.BluRay", "Rocky II"),
            ("Oceans.11.2001.MULTI.1080p.BluRay", "Ocean's Eleven"),
            ("Oceans.Eleven.2001.MULTI.1080p.BluRay", "Ocean's 11"),
            ("Les.Onze.Commandements.2004.FRENCH.1080p.WEB", "Les 11 commandements"),
            ("Thirteen.Lives.2022.MULTI.1080p.WEB", "13 Lives"),
            ("Le.17.2026.1080p.WEB", "Le Dix-Sept"),
            ("Rocky.II.1979.MULTI.1080p.BluRay", "Rocky 2"),
            ("Dune.Part.2.2024.MULTI.2160p.WEB", "Dune: Part Two"),
            ("Dune.Partie.2.2024.MULTI.2160p.WEB", "Dune : Deuxi\u00e8me partie"),
            ("Mission.Impossible.Dead.Reckoning.Part.1.2023.1080p", "Mission: Impossible - Dead Reckoning Part One"),
            ("Dune.1ere.Partie.2021.MULTI.1080p.BluRay", "Dune : Partie 1"),
            ("Love.Dont.Cost.A.Thing.2003.MULTI.1080p.WEB", "Love Don't Co$t a Thing"),
        ],
    )
    def test_right_releases_still_pass(self, release: str, wanted: str) -> None:
        """Spellings of the wanted title, and titles one of which contains the other, pass."""
        assert filter_to_movie([_result(release)], [wanted], None) != []


class TestQueryApostrophe:
    """The tracker query carries no apostrophe."""

    def test_movie_query(self) -> None:
        """The prod case: « Soixante 80's » is searched as ``Soixante 80s 2026``."""
        assert build_search_query(_item("movie"), "Soixante 80's", 2026) == "Soixante 80s 2026"

    @pytest.mark.parametrize("apostrophe", ["'", "’", "‘", "ʼ", "`", "´"])
    def test_every_apostrophe_form(self, apostrophe: str) -> None:
        """Every apostrophe form is dropped: straight, curly, spacing letter, grave, acute."""
        query = build_search_query(_item("season", season=1), f"L{apostrophe}empire LVMH")
        assert query == "Lempire LVMH S01"

    def test_episode_query(self) -> None:
        """Episode queries drop it too."""
        assert build_search_query(_item("episode", 2, 1), "Grey's Anatomy") == "Greys Anatomy S02E01"


class TestOrchestratorWiring:
    """The search chain hands the season window to the identity filters."""

    def _orchestrator(self, results: list[TrackerResult], window: tuple[int, int] | None) -> GrabOrchestrator:
        registry = _Registry(results)
        return GrabOrchestrator(
            tracker_registry=registry,  # type: ignore[arg-type]
            torrent_client=None,
            event_bus=EventBus(),
            ranking=RankingConfig(min_seeders=0),
            title_resolver=lambda _item: "Les Groos",
            episode_count_resolver=lambda _item: 13,
            season_years_resolver=lambda _item: window,
            bandwidth=BandwidthConfig(),
        )

    def test_season_search_drops_out_of_window_pack(self) -> None:
        """The season probe no longer finds the 2026 pack for season 1."""
        orch = self._orchestrator([_result(GROOS_2026_PACK)], GROOS_S1_WINDOW)
        verdict = orch.search(_item("season", season=1), QualityProfile())
        assert verdict.outcome == "no_matching_season"

    def test_season_search_keeps_in_window_pack(self) -> None:
        """A pack of the right years is still available."""
        orch = self._orchestrator([_result("Les.Groos.2022.S01.VFF.1080p.WEB")], GROOS_S1_WINDOW)
        verdict = orch.search(_item("season", season=1), QualityProfile())
        assert verdict.outcome == "available"

    def test_episode_search_drops_out_of_window_episode(self) -> None:
        """The episode search no longer takes the 2026 season's episode."""
        orch = self._orchestrator([_result("Les.Groos.2026.S01E03.VFF.1080p.WEB")], GROOS_S1_WINDOW)
        verdict = orch.search(_item("episode", season=1, episode=3), QualityProfile())
        assert verdict.outcome == "no_matching_episode"


class TestOriginalTitleRetryOnFilteredOnly:
    """The original-title retry runs when the first query leaves nothing to take.

    Reading titles case- and punctuation-blind lets a same-title book through
    the identity guard (``Avant.DAller.Dormir…EPUB`` for « Avant d'aller
    dormir »); the hard filters drop it, and the retry in the original language
    must still run, or the film named in English is never found.
    """

    #: Passes the identity guard (its words are the wanted title's) and fails
    #: only the hard filters (Newznab class 7, books).
    BOOK = "Avant.DAller.Dormir.FR.EPUB-NOTAG"
    FILM = "Before.I.Go.To.Sleep.2014.MULTI.VFI.1080p.BluRay.EAC3.5.1.x265-notag"

    def test_book_only_first_query_retries(self) -> None:
        """A first query whose only release is a book → retry → the film."""
        book = replace(_result(self.BOOK, info_hash="b00k0001"), category="7010")
        film = _result(self.FILM, info_hash="f1170001")
        registry = _Registry([], by_query={"Avant daller dormir 2014": [book], "Before I Go to Sleep 2014": [film]})
        orch = GrabOrchestrator(
            tracker_registry=registry,  # type: ignore[arg-type]
            torrent_client=None,
            event_bus=EventBus(),
            ranking=RankingConfig(min_seeders=0),
            title_resolver=lambda _item: "Avant d'aller dormir",
            year_resolver=lambda _item: 2014,
            original_title_resolver=lambda _item: "Before I Go to Sleep",
            bandwidth=BandwidthConfig(),
        )
        verdict = orch.search(_item("movie"), QualityProfile())
        assert registry.queries == ["Avant daller dormir 2014", "Before I Go to Sleep 2014"]
        assert verdict.outcome == "available"
        assert verdict.chosen is not None and verdict.chosen.title == self.FILM

    def test_filtered_retry_keeps_the_first_verdict(self) -> None:
        """Both queries leave nothing to take → all_filtered, as before."""
        book = replace(_result(self.BOOK, info_hash="b00k0001"), category="7010")
        registry = _Registry([], by_query={"Avant daller dormir 2014": [book]})
        orch = GrabOrchestrator(
            tracker_registry=registry,  # type: ignore[arg-type]
            torrent_client=None,
            event_bus=EventBus(),
            ranking=RankingConfig(min_seeders=0),
            title_resolver=lambda _item: "Avant d'aller dormir",
            year_resolver=lambda _item: 2014,
            original_title_resolver=lambda _item: "Before I Go to Sleep",
            bandwidth=BandwidthConfig(),
        )
        verdict = orch.search(_item("movie"), QualityProfile())
        assert verdict.outcome == "all_filtered"


class _Registry:
    """Tracker registry stub: the same results for every query, or per query."""

    def __init__(self, results: list[TrackerResult], by_query: "dict[str, list[TrackerResult]] | None" = None) -> None:
        self._results = results
        self._by_query = by_query
        self.queries: list[str] = []

    def search_candidates(self, query: str, media_type: object, year: int | None) -> SearchOutcome:
        """Record the query and return the canned results."""
        self.queries.append(query)
        results = self._by_query.get(query, []) if self._by_query is not None else self._results
        return SearchOutcome(results=list(results), trackers_queried=1, trackers_errored=0)

    def transports(self) -> dict[str, object]:
        """No transport: the search pass never grabs."""
        return {}
