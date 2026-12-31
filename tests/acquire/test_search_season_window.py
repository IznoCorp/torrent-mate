"""The search pass checks a release against the season's year window, as the grab does (row 769).

The search pass built its :class:`GrabOrchestrator` with no ``season_years_resolver``: the
season-year window read ``None`` in every scheduled search while the grab, built by the factory,
held it. Three consequences, one test class each, every one on the real store, the real
orchestrator and the real filters (the tracker registry alone is a fake, the network boundary):

* the D1 season probe read a pack of another season (a wrong year) as « available »;
* the D1 escalation then minted a season wanted and absorbed the starved episode and its live
  siblings, which nobody searched again until the R6 cutoff;
* the spin-off guard (``_names_wanted_title``) stays off without a window, so a yearless release
  of the PARENT show passed for the spin-off, an episode as well as a season pack.

The last class pins the cure: one builder of the orchestrator's resolvers, so the two passes
cannot differ on any resolver again.
"""

from __future__ import annotations

import inspect
from collections.abc import Iterator, Sequence
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire._dedup import SearchOutcome
from personalscraper.acquire._factory import build_acquire_context, build_search_service
from personalscraper.acquire.context import AcquireContext
from personalscraper.acquire.desired import QualityProfile
from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.orchestrator import GrabOrchestrator
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.conf.models.acquire import AcquireConfig, BandwidthConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize
from tests._aired import seed_aired

_PINNED_NOW = 1_800_000_000
# One hour before the pass: no cadence cutoff (R6) touches a row this young.
_ENQUEUED_AT = _PINNED_NOW - 3600
_TVDB = 4242
_FOLLOWED_ID = 1
_SEASON = 3
_EPISODES = 5
# Season 1 airs in 2022, season 3 in 2023 to 2024: the window of season 3 is (2022, 2024), one
# year of tolerance either side admits 2021 to 2025. A pack naming 2027 is another season.
_IN_WINDOW_YEAR = 2023
_OUT_OF_WINDOW_YEAR = 2027


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real store on a temp acquire.db and close it afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


def _result(title: str, info_hash: str) -> TrackerResult:
    """A tracker result named *title*, seeded enough for any ranking."""
    return TrackerResult(
        provider="c411",
        tracker_id=info_hash[:8],
        title=title,
        size=ByteSize(2_000_000_000),
        seeders=80,
        leechers=0,
        resolution="1080p",
        info_hash=info_hash,
        download_url=f"https://c411.test/torrent/{info_hash[:8]}",
    )


def _seed(store: ConcreteAcquireStore, *, title: str, original_title: str | None = None) -> None:
    """Create the follow and its aired catalog: season 1 in 2022, season 3 from 2023 to 2024.

    Args:
        store: The store under test.
        title: The follow's display title.
        original_title: The follow's original title, ``None`` when unresolved.
    """
    store.follow.add(
        FollowedSeries(media_ref=MediaRef(tvdb_id=_TVDB), title=title, original_title=original_title, added_at=1)
    )
    rows = [(1, 1, "S01E01", "2022-03-01")]
    rows += [(_SEASON, ep, f"E{ep:02d}", "2023-10-01") for ep in range(1, _EPISODES)]
    rows.append((_SEASON, _EPISODES, f"E{_EPISODES:02d}", "2024-01-15"))
    seed_aired(store, _FOLLOWED_ID, rows, now=1_700_000_000)


def _episode(episode: int, *, attempts: int = 0) -> WantedItem:
    """A pending episode wanted of season 3."""
    return WantedItem(
        media_ref=MediaRef(tvdb_id=_TVDB),
        kind="episode",
        status="pending",
        enqueued_at=_ENQUEUED_AT,
        followed_id=_FOLLOWED_ID,
        season=_SEASON,
        episode=episode,
        attempts=attempts,
    )


def _season() -> WantedItem:
    """A pending season wanted of season 3."""
    return WantedItem(
        media_ref=MediaRef(tvdb_id=_TVDB),
        kind="season",
        status="pending",
        enqueued_at=_ENQUEUED_AT,
        followed_id=_FOLLOWED_ID,
        season=_SEASON,
        episode=None,
    )


def _registry(*, season_results: Sequence[TrackerResult], episode_results: Sequence[TrackerResult]) -> MagicMock:
    """A fake tracker registry: the episode query answers *episode_results*, any other *season_results*.

    Args:
        season_results: What a season query (no ``E`` marker) returns.
        episode_results: What an episode query (``SxxEyy``) returns.

    Returns:
        The registry, the only fake of the chain.
    """

    def _search(query: str, _media_type: object, _year: object) -> SearchOutcome:
        is_episode = f"S{_SEASON:02d}E" in query
        results = list(episode_results if is_episode else season_results)
        return SearchOutcome(results=results, trackers_queried=1, trackers_errored=0)

    registry = MagicMock()
    registry.search_candidates.side_effect = _search
    return registry


def _config(tmp_path: Path) -> MagicMock:
    """The configuration the search pass and the factory read."""
    config = MagicMock()
    config.acquire = AcquireConfig(db_path=tmp_path / "acquire.db")
    config.acquire.bandwidth = BandwidthConfig()
    config.ranking = RankingConfig(min_seeders=0)
    config.tracker.providers = {}
    config.torrent.active_scope.return_value = None
    config.torrent.active_sandbox_categories.return_value = ()
    return config


def _search_service(store: ConcreteAcquireStore, registry: MagicMock, tmp_path: Path) -> AcquisitionService:
    """The search pass's service, built by the production builder over the real store."""
    return build_search_service(AcquireContext(tracker_registry=registry, store=store), _config(tmp_path), EventBus())


def _run_search(service: AcquisitionService) -> None:
    """Run one search pass at the pinned clock."""
    with patch("personalscraper.acquire.service.time.time", return_value=_PINNED_NOW):
        service.run_search()


class TestSeasonProbeRefusesAnOutOfWindowPack:
    """(a) The D1 probe reads a pack of another season as absent."""

    def test_wrong_year_pack_is_not_available(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """A 2027 pack of season 3 (aired 2023-2024) does not make the probe answer « available »."""
        _seed(store, title="Test Show")
        pack = _result(f"Test Show {_OUT_OF_WINDOW_YEAR} S03 COMPLETE 1080p WEB x264-GRP", "a" * 40)
        service = _search_service(store, _registry(season_results=[pack], episode_results=[]), tmp_path)

        assert service._probe_season_pack(_episode(_EPISODES), QualityProfile()) is False

    def test_in_window_pack_stays_available(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """The window refuses the wrong year only: a 2023 pack of season 3 still answers « available »."""
        _seed(store, title="Test Show")
        pack = _result(f"Test Show {_IN_WINDOW_YEAR} S03 COMPLETE MULTi 1080p WEB x264-GRP", "b" * 40)
        service = _search_service(store, _registry(season_results=[pack], episode_results=[]), tmp_path)

        assert service._probe_season_pack(_episode(_EPISODES), QualityProfile()) is True


class TestStarvationEscalationAbsorbsNothingOnAnOutOfWindowPack:
    """(b) The D1 escalation mints no season and closes no episode when the only pack is another season."""

    def test_no_season_minted_and_episodes_stay_live(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """A starved episode whose only pack names a wrong year keeps itself and its siblings live."""
        _seed(store, title="Test Show")
        starved_id = store.wanted.add(_episode(_EPISODES, attempts=1))
        sibling_id = store.wanted.add(_episode(_EPISODES - 1, attempts=0))
        pack = _result(f"Test Show {_OUT_OF_WINDOW_YEAR} S03 COMPLETE 1080p WEB x264-GRP", "c" * 40)
        service = _search_service(store, _registry(season_results=[pack], episode_results=[]), tmp_path)

        _run_search(service)

        assert store.wanted.find(followed_id=_FOLLOWED_ID, kind="season", season=_SEASON, episode=None) is None
        starved, sibling = store.wanted.get(starved_id), store.wanted.get(sibling_id)
        assert starved is not None and sibling is not None
        assert starved.status != "absorbed" and starved.absorbed_by is None
        assert sibling.status != "absorbed" and sibling.absorbed_by is None

    def test_in_window_pack_still_escalates(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """The same starvation with a pack of the right years still mints the season and absorbs."""
        _seed(store, title="Test Show")
        starved_id = store.wanted.add(_episode(_EPISODES, attempts=1))
        pack = _result(f"Test Show {_IN_WINDOW_YEAR} S03 COMPLETE MULTi 1080p WEB x264-GRP", "d" * 40)
        service = _search_service(store, _registry(season_results=[pack], episode_results=[]), tmp_path)

        _run_search(service)

        season_row = store.wanted.find(followed_id=_FOLLOWED_ID, kind="season", season=_SEASON, episode=None)
        assert season_row is not None
        starved = store.wanted.get(starved_id)
        assert starved is not None and starved.status == "absorbed"


_SPIN_OFF = "The Walking Dead: Daryl Dixon"


class TestSpinOffGuardHoldsInTheSearchPass:
    """(c) A yearless release of the parent show does not pass for the spin-off (row 454)."""

    def test_parent_episode_release_is_refused(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """The episode search of the spin-off refuses ``The.Walking.Dead.S03E05``."""
        _seed(store, title=_SPIN_OFF, original_title=_SPIN_OFF)
        episode_id = store.wanted.add(_episode(_EPISODES))
        parent = _result("The.Walking.Dead.S03E05.1080p.WEB.x264-GRP", "e" * 40)
        service = _search_service(store, _registry(season_results=[], episode_results=[parent]), tmp_path)

        _run_search(service)

        row = store.wanted.get(episode_id)
        assert row is not None
        assert row.status != "available"
        assert row.last_search_outcome == "no_matching_episode"

    def test_parent_season_pack_is_refused(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """The season search of the spin-off refuses ``The.Walking.Dead.S03.COMPLETE``."""
        _seed(store, title=_SPIN_OFF, original_title=_SPIN_OFF)
        season_id = store.wanted.add(_season())
        parent = _result("The.Walking.Dead.S03.COMPLETE.1080p.WEB.x264-GRP", "f" * 40)
        service = _search_service(store, _registry(season_results=[parent], episode_results=[]), tmp_path)

        _run_search(service)

        row = store.wanted.get(season_id)
        assert row is not None
        assert row.status != "available"
        assert row.last_search_outcome == "no_matching_season"

    def test_spin_off_release_is_kept(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """The guard refuses the parent only: the spin-off's own episode release is available."""
        _seed(store, title=_SPIN_OFF, original_title=_SPIN_OFF)
        episode_id = store.wanted.add(_episode(_EPISODES))
        own = _result("The.Walking.Dead.Daryl.Dixon.S03E05.MULTi.1080p.WEB.x264-GRP", "0" * 40)
        service = _search_service(store, _registry(season_results=[], episode_results=[own]), tmp_path)

        _run_search(service)

        row = store.wanted.get(episode_id)
        assert row is not None
        assert row.status == "available"


class TestOneBuilderOfTheResolvers:
    """The search pass and the grab hold the same resolvers: no resolver can be left out of one again."""

    def test_every_resolver_is_wired_in_both_passes(self, store: ConcreteAcquireStore, tmp_path: Path) -> None:
        """Every ``*_resolver`` parameter of the orchestrator is set in the search and the grab orchestrators."""
        config = _config(tmp_path)
        registry = _registry(season_results=[], episode_results=[])
        with patch("personalscraper.acquire._factory.build_tracker_registry", return_value=registry):
            grab_ctx = build_acquire_context(
                config,
                MagicMock(),
                event_bus=EventBus(),
                cb_policy=MagicMock(),
                torrent_client=MagicMock(),
                store=store,
            )
        assert grab_ctx.grab is not None
        search_orch = build_search_service(grab_ctx, config, EventBus())._orchestrator
        grab_orch = grab_ctx.grab.orchestrator

        resolvers = [
            name for name in inspect.signature(GrabOrchestrator.__init__).parameters if name.endswith("_resolver")
        ]
        assert "season_years_resolver" in resolvers
        missing = {
            name: [
                label
                for label, orch in (("search", search_orch), ("grab", grab_orch))
                if getattr(orch, f"_{name}") is None
            ]
            for name in resolvers
        }
        assert {name: where for name, where in missing.items() if where} == {}
