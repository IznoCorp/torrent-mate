"""A release titled as another series the provider knows is refused for the followed show (row 798)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, create_autospec

import pytest

from personalscraper.acquire._filters import filter_to_episode, filter_to_season
from personalscraper.acquire.other_series import CACHE_ENTRIES, CACHE_SECONDS, FAILURE_SECONDS, ProviderOtherSeries
from personalscraper.api.metadata.tmdb import TMDBClient
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.core._contracts import ApiError
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize

SHOW = MediaRef(tvdb_id=990153)


def _result(title: str) -> TrackerResult:
    """A tracker result named *title*."""
    return TrackerResult(
        provider="c411",
        tracker_id=title[:8],
        title=title,
        size=ByteSize(10_000_000_000),
        seeders=50,
        leechers=0,
        resolution="1080p",
        info_hash="aaaa1234",
        download_url="https://c411.test/torrent/1",
    )


def _series(provider_id: str, title: str, *, aliases: tuple[str, ...] = (), original_title: str = "") -> object:
    """A provider search result."""
    return SimpleNamespace(
        provider_id=provider_id, title=title, original_title=original_title, display_title="", aliases=aliases
    )


def _registry(*, tvdb: object = None, tmdb: object = None) -> MagicMock:
    """A metadata registry serving the two clients."""
    registry = MagicMock()
    registry.get.side_effect = lambda name: {"tvdb": tvdb, "tmdb": tmdb}[name]
    return registry


def _tvdb(*found: object, fail: Exception | None = None) -> MagicMock:
    """A TVDB client whose series search answers *found*, or raises *fail*."""
    client = MagicMock()
    if fail is not None:
        client.search_series.side_effect = fail
    else:
        client.search_series.return_value = list(found)
    return client


def _titles(results: list[TrackerResult]) -> list[str]:
    """The names of *results*."""
    return [r.title for r in results]


class TestTheFilterAsksTheCatalogue:
    """The identity filters refuse a release only when the catalogue names another series."""

    @pytest.mark.parametrize(
        ("release", "titles", "spin_off"),
        [
            (
                "Fear.The.Walking.Dead.S01E03.MULTi.1080p.WEB.H264",
                ["The Walking Dead", "The Walking Dead"],
                "Fear the Walking Dead",
            ),
            ("NCIS.Sydney.S01E03.MULTi.1080p.WEB.H264", ["NCIS", "NCIS"], "NCIS: Sydney"),
        ],
    )
    def test_a_spin_off_s_release_is_refused(self, release: str, titles: list[str], spin_off: str) -> None:
        """The episode and the pack titled exactly as another series are dropped."""
        tvdb = _tvdb(_series("990153", titles[0]), _series("990154", spin_off))
        catalogue = ProviderOtherSeries(_registry(tvdb=tvdb))
        pack = release.replace("S01E03", "S01")

        def ask(title: str) -> bool | None:
            return catalogue(SHOW, title)

        assert filter_to_episode([_result(release)], 1, 3, titles=titles, other_series=ask) == []
        assert filter_to_season([_result(pack)], 1, titles=titles, other_series=ask) == []

    @pytest.mark.parametrize("answer", [False, None])
    def test_a_title_the_catalogue_does_not_name_is_kept(self, answer: bool | None) -> None:
        """A season's subtitle, or an unreadable catalogue, refuses nothing."""
        release = "Koh.Lanta.Cambodge.S18E03.FRENCH.1080p.WEB.H264-GRP"
        kept = filter_to_episode(
            [_result(release)], 18, 3, titles=["Koh-Lanta", "Koh-Lanta"], other_series=lambda _title: answer
        )
        assert _titles(kept) == [release]

    def test_a_release_that_adds_no_word_asks_nothing(self) -> None:
        """The follow's own title, or its title cut short, never reads the catalogue."""
        asked: list[str] = []

        def ask(title: str) -> bool | None:
            asked.append(title)
            return True

        release = "The.Rookie.S01E03.VFF.1080p.WEB.H264"
        titles = ["The Rookie : le flic de Los Angeles", "The Rookie"]
        assert _titles(filter_to_episode([_result(release)], 1, 3, titles=titles, other_series=ask)) == [release]
        assert asked == []


class TestProviderOtherSeries:
    """The catalogue's answer: another id's exact title, the follow's own alias, a failed read."""

    def test_another_series_of_exactly_that_title_is_other(self) -> None:
        """A series under another id whose title is the release's, word for word."""
        tvdb = _tvdb(_series("990153", "The Walking Dead"), _series("990154", "Fear the Walking Dead"))
        assert ProviderOtherSeries(_registry(tvdb=tvdb))(SHOW, "Fear The Walking Dead") is True

    def test_a_longer_title_of_another_series_is_not_exact(self) -> None:
        """A series whose title only holds the release's is not that release's show."""
        tvdb = _tvdb(_series("990154", "Koh-Lanta Cambodge Extra"))
        assert ProviderOtherSeries(_registry(tvdb=tvdb))(SHOW, "Koh Lanta Cambodge") is False

    def test_the_follow_s_own_alias_is_never_other(self) -> None:
        """The follow known by that title (an alias) keeps its release, whatever else holds it."""
        tvdb = _tvdb(_series("990153", "Top Chef", aliases=("Top Chef France",)), _series("990154", "Top Chef France"))
        assert ProviderOtherSeries(_registry(tvdb=tvdb))(SHOW, "Top Chef France") is False

    def test_a_failed_read_is_unknown(self) -> None:
        """A provider that cannot be read answers nothing, never « no other series »."""
        tvdb = _tvdb(fail=ApiError(provider="tvdb", http_status=503, message="unavailable"))
        assert ProviderOtherSeries(_registry(tvdb=tvdb))(SHOW, "NCIS Sydney") is None

    def test_a_follow_with_no_id_of_a_provider_asks_nothing(self) -> None:
        """Only the providers the follow holds an id of can tell its own entry from another."""
        tvdb = _tvdb(_series("990154", "NCIS Sydney"))
        assert ProviderOtherSeries(_registry(tvdb=tvdb))(MediaRef(imdb_id="tt9900153"), "NCIS Sydney") is None
        tvdb.search_series.assert_not_called()

    def test_tmdb_is_asked_by_the_follow_s_tmdb_id(self) -> None:
        """A follow held by its TMDB id is read in TMDB's series search, one page."""
        tmdb = create_autospec(TMDBClient, instance=True)
        tmdb.search_tv.return_value = [_series("990200", "NCIS : Sydney", original_title="NCIS: Sydney")]
        assert ProviderOtherSeries(_registry(tmdb=tmdb))(MediaRef(tmdb_id=990199), "NCIS Sydney") is True
        tmdb.search_tv.assert_called_once_with("NCIS Sydney", max_pages=1)

    def test_one_title_is_searched_once_until_its_answer_ages(self) -> None:
        """The answer is cached a day; a failed read is asked again after five minutes."""
        now = [0.0]
        tvdb = _tvdb(_series("990154", "NCIS Sydney"))
        catalogue = ProviderOtherSeries(_registry(tvdb=tvdb), clock=lambda: now[0])
        assert catalogue(SHOW, "NCIS Sydney") is True
        assert catalogue(SHOW, "NCIS.Sydney") is True
        assert tvdb.search_series.call_count == 1
        now[0] = CACHE_SECONDS + 1
        catalogue(SHOW, "NCIS Sydney")
        assert tvdb.search_series.call_count == 2

        failing = _tvdb(fail=RuntimeError("down"))
        catalogue = ProviderOtherSeries(_registry(tvdb=failing), clock=lambda: now[0])
        assert catalogue(SHOW, "NCIS Sydney") is None
        assert catalogue(SHOW, "NCIS Sydney") is None
        assert failing.search_series.call_count == 1
        now[0] += FAILURE_SECONDS + 1
        catalogue(SHOW, "NCIS Sydney")
        assert failing.search_series.call_count == 2

    def test_the_cache_is_bounded(self) -> None:
        """The oldest answers leave once the cache holds its ceiling."""
        catalogue = ProviderOtherSeries(_registry(tvdb=_tvdb()))
        for n in range(CACHE_ENTRIES + 5):
            catalogue(SHOW, f"Invented Show Number{n}x")
        assert len(catalogue._catalogue._cache) == CACHE_ENTRIES


class TestTheSearchChainAsksTheCatalogue:
    """The orchestrator hands the follow's catalogue answer to the identity filters."""

    def _verdict(self, kind: str, release: str, answer: bool | None) -> str:
        from personalscraper.acquire._dedup import SearchOutcome
        from personalscraper.acquire.desired import QualityProfile
        from personalscraper.acquire.domain import WantedItem
        from personalscraper.acquire.orchestrator import GrabOrchestrator
        from personalscraper.api.tracker._ranking import RankingConfig
        from personalscraper.conf.models.acquire import BandwidthConfig
        from personalscraper.core.event_bus import EventBus

        registry = MagicMock()
        registry.search_candidates.return_value = SearchOutcome(
            results=[_result(release)], trackers_queried=1, trackers_errored=0
        )
        asked: list[tuple[int, str]] = []

        def other_series(item: WantedItem, title: str) -> bool | None:
            asked.append((item.followed_id, title))
            return answer

        orchestrator = GrabOrchestrator(
            tracker_registry=registry,
            torrent_client=None,
            event_bus=EventBus(),
            ranking=RankingConfig(min_seeders=0),
            title_resolver=lambda _item: "NCIS",
            original_title_resolver=lambda _item: "NCIS",
            episode_count_resolver=lambda _item: 13,
            bandwidth=BandwidthConfig(),
            other_series_resolver=other_series,
        )
        item = WantedItem(
            media_ref=SHOW,
            kind=kind,  # type: ignore[arg-type]
            status="searching",
            enqueued_at=1_700_000_000,
            followed_id=37,
            season=1,
            episode=3 if kind == "episode" else None,
        )
        verdict = orchestrator.search(item, QualityProfile())
        assert asked == [(37, "NCIS Sydney")]
        return verdict.outcome

    def test_an_episode_of_the_spin_off_is_not_the_show_s(self) -> None:
        """The spin-off's episode leaves the search: nothing matches the followed episode."""
        assert self._verdict("episode", "NCIS.Sydney.S01E03.MULTi.1080p.WEB.H264", True) == "no_matching_episode"

    def test_a_pack_of_the_spin_off_is_not_the_show_s(self) -> None:
        """The spin-off's pack leaves the search too."""
        assert self._verdict("season", "NCIS.Sydney.S01.MULTi.1080p.WEB.H264", True) == "no_matching_season"

    def test_an_unreadable_catalogue_keeps_the_release(self) -> None:
        """The catalogue unread, the release goes through as it did."""
        assert self._verdict("episode", "NCIS.Sydney.S01E03.MULTi.1080p.WEB.H264", None) == "available"
