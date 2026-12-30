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
   glued spelling is sent to a tracker the spaced one found nothing on.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import date
from types import SimpleNamespace

import pytest

from personalscraper.acquire._dedup import SearchOutcome
from personalscraper.acquire.catalogue import CatalogueEpisode
from personalscraper.acquire.desired import QualityProfile
from personalscraper.acquire.domain import WantedItem
from personalscraper.acquire.orchestrator import (
    GrabOrchestrator,
    build_glued_search_query,
    build_search_query,
    filter_to_episode,
    filter_to_movie,
    filter_to_season,
    season_year_window,
)
from personalscraper.acquire.other_series import ProviderOtherSeries
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.conf.models.acquire import BandwidthConfig
from personalscraper.core._contracts import ApiError
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize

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


def _aired(season: int, episode: int, air_date: str) -> CatalogueEpisode:
    """One aired-catalog row of follow 37."""
    return CatalogueEpisode(season, episode, date.fromisoformat(air_date) if air_date else None, None)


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
        """Episodes with no air date never set the window."""
        rows = [_aired(1, 1, ""), _aired(1, 2, "")]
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
        """Spellings of the wanted title pass, the wanted year unknown (row 851: word for word)."""
        assert filter_to_movie([_result(release)], [wanted], None) != []

    @pytest.mark.parametrize(
        ("release", "wanted", "year"),
        [
            ("The.Wicker.Man.2006.1080p.BluRay", "Wicker", 2006),
            ("The.Rookie.S08.MULTI.1080p.WEB", "The Rookie : Le Flic de Los Angeles", 2018),
        ],
    )
    def test_titles_one_of_which_contains_the_other_pass_when_the_year_agrees(
        self, release: str, wanted: str, year: int
    ) -> None:
        """A release that adds or drops words passes when a wanted year agrees, and only then (row 851)."""
        assert filter_to_movie([_result(release)], [wanted], year) != []
        assert filter_to_movie([_result(release)], [wanted], None) == []


class TestSpinOffIdentity:
    """A spin-off's wanted year must be found in a release that drops its subtitle (row 454).

    ``The.Walking.Dead.S01`` was kept for « The Walking Dead: Daryl Dixon » and
    ``La.Casa.De.Papel.S01`` for the Korean remake of the show (review of #1252):
    a release may drop words of the wanted title, and the parent show is the
    wanted title minus its subtitle. A release that drops a word that matters
    now proves its year when the wanted year is known and the follow's original
    title is known too; a release that names the whole title, or whose dropped
    words are only an article or a year, is unaffected, and so is a follow whose
    only title is the localized one (#1252's « The Rookie »).
    """

    DARYL = "The Walking Dead: Daryl Dixon"
    DARYL_WINDOW = (2023, 2023)
    #: A follow resolved with its original title: ``[title, original_title]``, both known.
    DARYL_TITLES = [DARYL, DARYL]
    HEIST_KOREA = "Money Heist: Korea - Joint Economic Area"
    HEIST_KOREA_WINDOW = (2022, 2022)

    def test_parent_season_pack_is_not_the_spin_off(self) -> None:
        """The parent's yearless pack is refused for the spin-off's season 1."""
        parent = "The.Walking.Dead.S01.MULTI.1080p.BluRay.x265-GRP"
        assert filter_to_season([_result(parent)], 1, titles=self.DARYL_TITLES, year_window=self.DARYL_WINDOW) == []

    def test_parent_episode_is_not_the_spin_off(self) -> None:
        """The episode guard applies the same rule."""
        parent = "The.Walking.Dead.S01E03.MULTI.1080p.WEB"
        assert filter_to_episode([_result(parent)], 1, 3, titles=self.DARYL_TITLES, year_window=self.DARYL_WINDOW) == []

    def test_original_show_is_not_its_korean_remake(self) -> None:
        """The second review case: the original show is not its Korean remake."""
        parent = "Money.Heist.S01.MULTI.1080p.WEB"
        window = self.HEIST_KOREA_WINDOW
        assert (
            filter_to_season([_result(parent)], 1, titles=[self.HEIST_KOREA, self.HEIST_KOREA], year_window=window)
            == []
        )

    def test_spin_off_pack_with_its_full_title_is_kept(self) -> None:
        """The spin-off's own release, subtitle included, passes as before."""
        own = "The.Walking.Dead.Daryl.Dixon.S01.MULTI.1080p.WEB"
        kept = filter_to_season([_result(own)], 1, titles=self.DARYL_TITLES, year_window=self.DARYL_WINDOW)
        assert _titles(kept) == [own]

    def test_dropped_subtitle_with_the_right_year_is_kept(self) -> None:
        """A release that drops the subtitle but names the season's year is not refuted."""
        release = "The.Walking.Dead.2023.S01.MULTI.1080p.WEB"
        kept = filter_to_season([_result(release)], 1, titles=self.DARYL_TITLES, year_window=self.DARYL_WINDOW)
        assert _titles(kept) == [release]

    def test_original_title_equal_to_the_release_keeps_it(self) -> None:
        """« The Rookie » is the original title: the localized subtitle is not dropped from IT."""
        release = "The.Rookie.S08.MULTI.1080p.WEB"
        titles = ["The Rookie : Le Flic de Los Angeles", "The Rookie"]
        kept = filter_to_season([_result(release)], 8, titles=titles, year_window=(2018, 2026))
        assert _titles(kept) == [release]

    def test_dropped_article_is_not_a_distinct_word(self) -> None:
        """``Odyssey.S01`` for « The Odyssey »: an article is no subtitle."""
        release = "Odyssey.S01.MULTI.1080p.WEB"
        kept = filter_to_season([_result(release)], 1, titles=["The Odyssey"], year_window=(2026, 2026))
        assert _titles(kept) == [release]

    def test_dropped_parenthesised_year_is_not_a_distinct_word(self) -> None:
        """``Scrubs.S01`` for « Scrubs (2026) »: the year is the follow's, not a subtitle."""
        release = "Scrubs.S01.MULTI.1080p.WEB"
        kept = filter_to_season([_result(release)], 1, titles=["Scrubs (2026)"], year_window=(2026, 2026))
        assert _titles(kept) == [release]

    def test_dropped_leading_words_are_not_a_subtitle(self) -> None:
        """``Show.S01`` for « Test Show »: no parent show is the end of a title."""
        release = "Show.S01.MULTI.1080p.WEB"
        kept = filter_to_season([_result(release)], 1, titles=["Test Show"], year_window=(2024, 2024))
        assert _titles(kept) == [release]

    def test_movie_without_a_wanted_year_needs_the_whole_title(self) -> None:
        """No wanted year: a release that drops the subtitle is refused, nothing else can tell them apart (row 851)."""
        release = "The.Rookie.1080p.WEB"
        assert filter_to_movie([_result(release)], ["The Rookie : Le Flic de Los Angeles"], None) == []

    def test_movie_spin_off_title_needs_its_year(self) -> None:
        """A yearless release naming the franchise is not the wanted film of that franchise."""
        release = "Mission.Impossible.1080p.BluRay"
        wanted = "Mission: Impossible - Dead Reckoning Part One"
        assert filter_to_movie([_result(release)], [wanted, wanted], 2023) == []

    def test_movie_dropped_subtitle_with_the_right_year_is_kept(self) -> None:
        """The same release naming the film's year passes the title guard."""
        release = "Mission.Impossible.2023.1080p.BluRay"
        wanted = "Mission: Impossible - Dead Reckoning Part One"
        assert filter_to_movie([_result(release)], [wanted, wanted], 2023) != []

    def test_spin_off_episode_with_its_full_title_is_kept(self) -> None:
        """The episode guard keeps the spin-off's own release while a window is set."""
        own = "The.Walking.Dead.Daryl.Dixon.S01E03.MULTI.1080p.WEB"
        kept = filter_to_episode([_result(own)], 1, 3, titles=self.DARYL_TITLES, year_window=self.DARYL_WINDOW)
        assert _titles(kept) == [own]

    def test_dropped_subtitle_episode_with_the_right_year_is_kept(self) -> None:
        """An episode that drops the subtitle but names a year of the window is kept."""
        release = "The.Walking.Dead.2023.S01E03.MULTI.1080p.WEB"
        kept = filter_to_episode([_result(release)], 1, 3, titles=self.DARYL_TITLES, year_window=self.DARYL_WINDOW)
        assert _titles(kept) == [release]

    def test_dropped_subtitle_episode_with_the_parent_year_is_refused(self) -> None:
        """The parent's own year (2010) is outside the spin-off's window: the year check drops it."""
        release = "The.Walking.Dead.2010.S01E03.MULTI.1080p.WEB"
        kept = filter_to_episode([_result(release)], 1, 3, titles=self.DARYL_TITLES, year_window=self.DARYL_WINDOW)
        assert kept == []

    def test_localized_only_follow_keeps_its_yearless_episode(self) -> None:
        """#1252's « The Rookie » case: the original title is unknown, so a shorter release is not a parent."""
        release = "The.Rookie.S08E03.MULTI.1080p.WEB"
        titles = ["The Rookie : Le Flic de Los Angeles", None]
        kept = filter_to_episode([_result(release)], 8, 3, titles=titles, year_window=(2018, 2026))
        assert _titles(kept) == [release]

    def test_localized_only_follow_keeps_its_yearless_season_pack(self) -> None:
        """The season guard fails open the same way when the original title is unknown."""
        release = "The.Rookie.S08.MULTI.1080p.WEB"
        titles = ["The Rookie : Le Flic de Los Angeles", None]
        kept = filter_to_season([_result(release)], 8, titles=titles, year_window=(2018, 2026))
        assert _titles(kept) == [release]

    def test_localized_only_movie_keeps_its_yearless_release(self) -> None:
        """The movie guard fails open the same way when the original title is unknown."""
        release = "The.Rookie.1080p.WEB"
        titles = ["The Rookie : Le Flic de Los Angeles", None]
        assert filter_to_movie([_result(release)], titles, 2018) != []

    def test_no_window_leaves_the_guard_as_before(self) -> None:
        """Without an aired catalog there is no year to ask for (fail open, as the year guard)."""
        parent = "The.Walking.Dead.S01.MULTI.1080p.BluRay.x265-GRP"
        assert len(filter_to_season([_result(parent)], 1, titles=self.DARYL_TITLES)) == 1


class TestQuerySpelling:
    """The first query spells a title as release names do: plain letters, one space between words."""

    @pytest.mark.parametrize(
        ("title", "query"),
        [
            ("Short Cuts : Rebecca d'Alfred Hitchcock", "Short Cuts Rebecca d Alfred Hitchcock 2026"),
            (
                "Ast\u00e9rix & Ob\u00e9lix : Mission Cl\u00e9op\u00e2tre",
                "Asterix Obelix Mission Cleopatre 2026",
            ),
            ("Spider-Man: No Way Home", "Spider Man No Way Home 2026"),
            ("Le Cœur a ses raisons", "Le Coeur a ses raisons 2026"),
            ("Qu'est-ce qu'il dit ?", "Qu est ce qu il dit 2026"),
            ("進撃の巨人", "進撃の巨人 2026"),
            ("\u30ac\u30f3\u30c0\u30e0", "\u30ac\u30f3\u30c0\u30e0 2026"),
            ("???", "??? 2026"),
        ],
    )
    def test_punctuation_is_a_space_and_letters_are_plain(self, title: str, query: str) -> None:
        """Signs become spaces, accents and ligatures plain letters; another script is left alone."""
        assert build_search_query(_item("movie"), title, 2026) == query

    @pytest.mark.parametrize("apostrophe", ["'", "’", "‘", "ʼ", "`", "´"])
    def test_every_apostrophe_form(self, apostrophe: str) -> None:
        """Every apostrophe form is a space first, then nothing: straight, curly, spacing letter, grave, acute."""
        item = _item("season", season=1)
        assert build_search_query(item, f"L{apostrophe}empire LVMH") == "L empire LVMH S01"
        assert build_glued_search_query(item, f"L{apostrophe}empire LVMH") == "Lempire LVMH S01"

    def test_episode_query(self) -> None:
        """Both spellings keep the episode's marker."""
        item = _item("episode", 2, 1)
        assert build_search_query(item, "Grey's Anatomy") == "Grey s Anatomy S02E01"
        assert build_glued_search_query(item, "Grey's Anatomy") == "Greys Anatomy S02E01"


class TestGluedQuery:
    """The second-chance query glues the apostrophe and keeps the hyphen."""

    def test_the_prod_row(self) -> None:
        """« Soixante 80's »: C411 finds it as ``80s`` only."""
        assert build_glued_search_query(_item("movie"), "Soixante 80's", 2026) == "Soixante 80s 2026"

    def test_a_hyphen_is_kept(self) -> None:
        """A tracker that reads « Spider-Man » as one word is asked it as written."""
        assert build_glued_search_query(_item("movie"), "Spider-Man : Homecoming", 2017) == "Spider-Man Homecoming 2017"

    @pytest.mark.parametrize("title", ["Inception", "Ast\u00e9rix & Ob\u00e9lix", "Les Années 80 '", None])
    def test_no_second_query_where_it_repeats_the_first(self, title: str | None) -> None:
        """Neither an apostrophe inside a word nor a hyphen: a second call would be wasted."""
        assert build_glued_search_query(_item("movie"), title, 2010) is None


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
        registry = _Registry([], by_query={"Avant d aller dormir 2014": [book], "Before I Go to Sleep 2014": [film]})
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
        assert registry.queries == ["Avant d aller dormir 2014", "Before I Go to Sleep 2014"]
        assert verdict.outcome == "available"
        assert verdict.chosen is not None and verdict.chosen.title == self.FILM

    def test_filtered_retry_keeps_the_first_verdict(self) -> None:
        """Both queries leave nothing to take → all_filtered, as before."""
        book = replace(_result(self.BOOK, info_hash="b00k0001"), category="7010")
        registry = _Registry([], by_query={"Avant d aller dormir 2014": [book]})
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

    def __init__(self, results: list[TrackerResult], by_query: dict[str, list[TrackerResult]] | None = None) -> None:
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


class TestAddedWordsNeverRefuseTheShow:
    """Words a release adds to the followed show's title never refuse it (row 798).

    A French programme's releases carry the season's place, its subtitle, its number or the country
    beside the show's title; no spelling rule tells those words from a spin-off's name, so none refuses.
    """

    @pytest.mark.parametrize(
        ("release", "season", "episode", "titles"),
        [
            ("Koh.Lanta.Cambodge.S18E03.FRENCH.1080p.WEB.H264-GRP", 18, 3, ["Koh-Lanta", "Koh-Lanta"]),
            ("Koh.Lanta.Fidji.S18E03.FRENCH.1080p.WEB.H264-GRP", 18, 3, ["Koh-Lanta", "Koh-Lanta"]),
            ("Koh.Lanta.Le.Totem.Maudit.S23E03.FRENCH.1080p.WEB.H264-GRP", 23, 3, ["Koh-Lanta", "Koh-Lanta"]),
            (
                "Pekin.Express.Duos.De.Choc.S14E03.FRENCH.1080p.WEB.H264-GRP",
                14,
                3,
                ["Pekin Express", "Pekin Express"],
            ),
            (
                "Pekin.Express.La.Route.Des.Tribus.S19E03.FRENCH.1080p.WEB.H264-GRP",
                19,
                3,
                ["Pekin Express", "Pekin Express"],
            ),
            ("Top.Chef.Saison.15.S15E03.FRENCH.1080p.WEB.H264-GRP", 15, 3, ["Top Chef", "Top Chef"]),
            ("Top.Chef.FRA.S15E03.FRENCH.1080p.WEB.H264-GRP", 15, 3, ["Top Chef", "Top Chef"]),
            ("Top.Chef.France.S15E01.FRENCH.1080p.WEB.H264-GRP", 15, 1, ["Top Chef", "Top Chef"]),
            (
                "Star.Academy.Saison.12.S12E03.FRENCH.1080p.WEB.H264-GRP",
                12,
                3,
                ["Star Academy", "Star Academy"],
            ),
            ("Mask.Singer.France.S01E03.FRENCH.1080p.WEB.H264-GRP", 1, 3, ["Mask Singer", "Mask Singer"]),
            ("Lego.Masters.France.S01E03.FRENCH.1080p.WEB.H264-GRP", 1, 3, ["Lego Masters", "LEGO Masters"]),
        ],
    )
    def test_a_release_naming_its_season_or_country_is_kept(
        self, release: str, season: int, episode: int, titles: list[str]
    ) -> None:
        """The episode and the season pack of the followed show are kept, both titles known."""
        pack = release.replace(f"S{season:02d}E{episode:02d}", f"S{season:02d}")

        assert _titles(filter_to_episode([_result(release)], season, episode, titles=titles)) == [release]
        assert _titles(filter_to_season([_result(pack)], season, titles=titles)) == [pack]

    @pytest.mark.parametrize(
        ("release", "titles"),
        [
            ("NCIS.S01E03.MULTi.1080p.WEB.H264", ["NCIS", "NCIS"]),
            ("The.Office.US.S01E03.MULTi.1080p.WEB.H264", ["The Office", "The Office"]),
            ("Doctor.Who.2005.S01E03.MULTi.1080p.WEB.H264", ["Doctor Who", "Doctor Who"]),
            ("Marvels.Daredevil.S01E03.MULTi.1080p.WEB.H264", ["Daredevil", "Daredevil"]),
            (
                "The.Rookie.Le.Flic.De.Los.Angeles.S01E03.VFF.1080p.WEB.H264",
                ["The Rookie : le flic de Los Angeles", "The Rookie"],
            ),
            ("Suits.LA.S01E03.VFF.1080p.WEB.H264", ["Suits", None]),
        ],
    )
    def test_a_country_a_year_a_prefix_or_the_own_subtitle_is_kept(
        self, release: str, titles: list[str | None]
    ) -> None:
        """A country, a year, a studio's prefix or the follow's own subtitle name the same show."""
        assert _titles(filter_to_episode([_result(release)], 1, 3, titles=titles)) == [release]


#: The followed shows' own releases that carry a season's subtitle, a country or a season's number.
_OWN_RELEASES = [
    ("Koh.Lanta.Cambodge.S18E03.FRENCH.1080p.WEB.H264-GRP", 18, 3, "Koh-Lanta"),
    ("Koh.Lanta.Fidji.S18E03.FRENCH.1080p.WEB.H264-GRP", 18, 3, "Koh-Lanta"),
    ("Pekin.Express.Duos.De.Choc.S14E03.FRENCH.1080p.WEB.H264-GRP", 14, 3, "Pekin Express"),
    ("Top.Chef.France.S15E01.FRENCH.1080p.WEB.H264-GRP", 15, 1, "Top Chef"),
    ("Top.Chef.FRA.S15E03.FRENCH.1080p.WEB.H264-GRP", 15, 3, "Top Chef"),
    ("Star.Academy.Saison.12.S12E03.FRENCH.1080p.WEB.H264-GRP", 12, 3, "Star Academy"),
]

#: The follow's ids at both providers, and another series' at each.
_OWN_TVDB, _OWN_TMDB, _OTHER_TVDB, _OTHER_TMDB = "990153", "990199", "990154", "990200"

#: What one provider's series search answers for the title searched.
_Search = Callable[[str], list[SimpleNamespace]]


def _catalogue_entry(provider_id: str, title: str) -> SimpleNamespace:
    """One series of a provider's search answer."""
    return SimpleNamespace(provider_id=provider_id, title=title, original_title="", display_title="", aliases=())


class _CatalogueClient:
    """One provider's series search, answering from the title searched, or failing."""

    def __init__(self, name: str, answer: _Search | Exception, searched: list[tuple[str, str]]) -> None:
        self._name = name
        self._answer = answer
        self._searched = searched

    def _search(self, title: str) -> list[SimpleNamespace]:
        """Record the search, then answer or raise."""
        self._searched.append((self._name, title))
        if isinstance(self._answer, Exception):
            raise self._answer
        return self._answer(title)

    def search_series(self, title: str) -> list[SimpleNamespace]:
        """TVDB's series search."""
        return self._search(title)

    def search_tv(self, title: str, *, max_pages: int) -> list[SimpleNamespace]:
        """TMDB's series search."""
        return self._search(title)


class _Catalogue:
    """A metadata registry serving the two providers' series searches."""

    def __init__(self, tvdb: _Search | Exception, tmdb: _Search | Exception) -> None:
        self.searched: list[tuple[str, str]] = []
        self._clients = {
            "tvdb": _CatalogueClient("tvdb", tvdb, self.searched),
            "tmdb": _CatalogueClient("tmdb", tmdb, self.searched),
        }

    def get(self, provider_name: str) -> _CatalogueClient:
        """Return the named provider's client."""
        return self._clients[provider_name]


class TestOwnReleasesPassTheCatalogueRefusal:
    """The followed show's own releases are kept with the catalogue's spin-off refusal active (row 798).

    The refusal reads the provider's catalogue for a release that adds words to the followed title, and
    refuses only another series' exact title. A season's subtitle, a country or a season's number is none:
    whatever the catalogue lists around it, and whenever the catalogue cannot be read, the release goes
    through.
    """

    FOLLOW = MediaRef(tvdb_id=int(_OWN_TVDB), tmdb_id=int(_OWN_TMDB))

    def _kept(self, catalogue: _Catalogue, release: str, season: int, episode: int, followed: str) -> None:
        """Assert the episode and the season pack named *release* pass both filters."""
        other_series = ProviderOtherSeries(catalogue)

        def ask(title: str) -> bool | None:
            return other_series(self.FOLLOW, title)

        titles = [followed, followed]
        pack = release.replace(f"S{season:02d}E{episode:02d}", f"S{season:02d}")
        kept = filter_to_episode([_result(release)], season, episode, titles=titles, other_series=ask)
        assert _titles(kept) == [release]
        assert _titles(filter_to_season([_result(pack)], season, titles=titles, other_series=ask)) == [pack]

    @pytest.mark.parametrize(("release", "season", "episode", "followed"), _OWN_RELEASES)
    def test_kept_when_the_catalogue_knows_the_follow_alone(
        self, release: str, season: int, episode: int, followed: str
    ) -> None:
        """Both providers read, each naming the follow under its own id: nothing is another series'."""
        catalogue = _Catalogue(
            tvdb=lambda _title: [_catalogue_entry(_OWN_TVDB, followed)],
            tmdb=lambda _title: [_catalogue_entry(_OWN_TMDB, followed)],
        )
        self._kept(catalogue, release, season, episode, followed)

    @pytest.mark.parametrize(("release", "season", "episode", "followed"), _OWN_RELEASES)
    def test_kept_when_another_series_title_only_contains_the_followed_title(
        self, release: str, season: int, episode: int, followed: str
    ) -> None:
        """Other series whose titles hold the followed title, or the release's whole title, are not its show."""

        def around(other_id: str) -> _Search:
            return lambda searched: [
                _catalogue_entry(other_id, f"{followed} All Stars"),
                _catalogue_entry(other_id, f"Inside {followed}"),
                _catalogue_entry(other_id, f"{searched} Reunion"),
                _catalogue_entry(other_id, f"Fear {searched}"),
            ]

        self._kept(_Catalogue(tvdb=around(_OTHER_TVDB), tmdb=around(_OTHER_TMDB)), release, season, episode, followed)

    @pytest.mark.parametrize(("release", "season", "episode", "followed"), _OWN_RELEASES)
    @pytest.mark.parametrize(
        "failure",
        [ApiError(provider="tvdb", http_status=503, message="unavailable"), RuntimeError("circuit open")],
    )
    def test_kept_when_the_catalogue_cannot_be_read(
        self, failure: Exception, release: str, season: int, episode: int, followed: str
    ) -> None:
        """Neither provider answers: the catalogue says nothing, and nothing is refused."""
        self._kept(_Catalogue(tvdb=failure, tmdb=failure), release, season, episode, followed)

    @pytest.mark.parametrize(("release", "season", "episode", "followed"), _OWN_RELEASES)
    @pytest.mark.parametrize("unread", ["tvdb", "tmdb"])
    def test_kept_when_one_provider_is_unread_and_the_other_names_another_series(
        self, unread: str, release: str, season: int, episode: int, followed: str
    ) -> None:
        """IN DOUBT THE RELEASE GOES THROUGH: the unread provider may know the follow by that very title.

        One provider lists another series under exactly the title searched and the other cannot be read:
        whether that title is also the follow's own (an alias, a translation the unread provider holds)
        is not known, so the release is not refused on half a reading.
        """

        def exact(other_id: str) -> _Search:
            return lambda searched: [_catalogue_entry(other_id, searched)]

        down = ApiError(provider=unread, http_status=503, message="unavailable")
        catalogue = _Catalogue(
            tvdb=down if unread == "tvdb" else exact(_OTHER_TVDB),
            tmdb=down if unread == "tmdb" else exact(_OTHER_TMDB),
        )
        self._kept(catalogue, release, season, episode, followed)

    def test_the_refusal_is_active_in_these_tests(self) -> None:
        """The same catalogue, both providers read, refuses a spin-off: the cases above are not vacuous."""
        catalogue = _Catalogue(
            tvdb=lambda searched: [_catalogue_entry(_OWN_TVDB, "NCIS"), _catalogue_entry(_OTHER_TVDB, searched)],
            tmdb=lambda searched: [_catalogue_entry(_OWN_TMDB, "NCIS"), _catalogue_entry(_OTHER_TMDB, searched)],
        )
        other_series = ProviderOtherSeries(catalogue)
        release = "NCIS.Sydney.S01E03.MULTi.1080p.WEB.H264"

        def ask(title: str) -> bool | None:
            return other_series(self.FOLLOW, title)

        assert filter_to_episode([_result(release)], 1, 3, titles=["NCIS", "NCIS"], other_series=ask) == []
        assert ("tvdb", "NCIS Sydney") in catalogue.searched
