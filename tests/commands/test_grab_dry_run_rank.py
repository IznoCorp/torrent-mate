"""F4 regression: ``grab --dry-run`` must preview the REAL ranked candidate.

The ``--dry-run`` preview exists to let the operator validate a grab decision
BEFORE it is acted on (the dry-run-first rule). A preview that shows anything
other than the candidate the real grab would act on is a lie — and a lying
preview already caused a wrong-variant grab (a 3D SBS release previewed as the
top). DESIGN §10 ACC-07 / conformity fix F4: the preview must run the SAME
chain the orchestrator runs — search → filter → dedup → **rank** — and print
``rank(...)[0]``, NOT the unranked ``dedup(...)[0]``.

This test crafts two surviving candidates whose input order (``dedup`` keeps
first-seen order) puts the LOWER-ranked one first: ``deduped[0]`` and
``rank(...)[0]`` therefore differ. The dry-run must print the ranked winner.
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from typer.testing import CliRunner

from personalscraper.acquire._dedup import SearchOutcome, dedup
from personalscraper.acquire._filters import apply_hard_filters
from personalscraper.acquire.desired import QualityProfile
from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.store import build_acquire_store
from personalscraper.api._contracts import MediaType
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import (
    RankingConfig,
    RankingCriterion,
    ThresholdEntry,
    rank,
)
from personalscraper.cli import app
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize
from tests._aired import seed_aired
from tests._follows import seeded

runner = CliRunner()


def _make_mock_app_context(*, acquire):
    """Build a minimal AppContext wrapping the given acquire context."""
    from personalscraper.core.app_context import AppContext
    from personalscraper.core.event_bus import EventBus

    return AppContext(
        config=MagicMock(),
        settings=MagicMock(),
        event_bus=EventBus(),
        provider_registry=MagicMock(),
        acquire=acquire,
    )


# A ranking config that discriminates purely on seeders: the 800-seeder release
# scores 1000, the 5-seeder release scores 0. rank() therefore reorders the
# list so the high-seeder candidate wins — the whole point of ranking.
_SEEDER_RANKING = RankingConfig(
    criteria=[
        RankingCriterion(
            field="seeders",
            thresholds=[ThresholdEntry(at=100, score=1000)],
        )
    ],
    min_seeders=1,
)

# Candidate A — FIRST in the search results, so it is ``dedup(...)[0]``. Low
# seeders ⇒ rank() scores it 0. This is the release the OLD (lying) dry-run
# printed as "Top".
_CANDIDATE_A = TrackerResult(
    provider="c411",
    tracker_id="a1",
    title="Alpha 2024 MULTi 1080p WEB-DL x264-QTA",
    size=ByteSize(4_000_000_000),
    seeders=5,
    leechers=0,
    resolution="1080p",
    source="WEB-DL",
    info_hash="a1a1a1",
    download_url="https://c411.test/t/a",
)

# Candidate B — SECOND in the results, another quality (2160p: one quality would
# put the lighter first, whatever its seeders), a distinct release (different
# group ⇒ different fuzzy key ⇒ no merge with A). 800 seeders ⇒ rank() scores
# it 1000 and floats it to the top. This is the release the REAL grab acts on.
_CANDIDATE_B = TrackerResult(
    provider="c411",
    tracker_id="b2",
    title="Alpha 2024 MULTi 2160p BluRay x265-QTB",
    size=ByteSize(9_000_000_000),
    seeders=800,
    leechers=0,
    resolution="2160p",
    source="BluRay",
    info_hash="b2b2b2",
    download_url="https://c411.test/t/b",
)


def test_grab_dry_run_top_is_real_ranked_candidate(tmp_path: Path, monkeypatch) -> None:
    """F4: dry-run prints ``rank(...)[0]``, not the unranked ``dedup(...)[0]``.

    Ground truth — run the real chain tail (hard-filter → dedup → rank) with
    the SAME ranking config the preview must use, and confirm the ordering is
    discriminating: ``dedup(...)[0]`` (A, 5 seeders) is NOT ``rank(...)[0]``
    (B, 800 seeders). The dry-run output must show B, never A.
    """
    media_ref = MediaRef(tvdb_id=54321)
    results = [_CANDIDATE_A, _CANDIDATE_B]
    survivors = apply_hard_filters(results, QualityProfile(), media_ref)
    representatives = dedup(survivors)
    ranked = rank(representatives, _SEEDER_RANKING)

    # Pre-conditions that make this a *discriminating* fixture: both candidates
    # survive + dedup keeps them distinct, and ranking reorders them.
    assert len(representatives) == 2, f"expected both candidates to survive+dedup; got {representatives}"
    assert representatives[0] is _CANDIDATE_A, "dedup must keep first-seen order (A first)"
    expected_top = ranked[0][0]
    assert expected_top is _CANDIDATE_B, "ranking must float the 800-seeder release to the top"
    assert expected_top is not representatives[0], "fixture must make dedup[0] != rank[0]"

    # 1. Seed a pending movie item.
    db_path = tmp_path / "acquire.db"
    cfg = AcquireConfig(db_path=db_path)
    seed_store = seeded(build_acquire_store(cfg), "Alpha", 2024)
    seed_store.wanted.add(
        WantedItem(media_ref=media_ref, kind="movie", status="available", enqueued_at=int(time.time()), followed_id=1)
    )
    seed_store.close()

    # 2. Mock registry returns [A, B] and exposes the discriminating ranking
    #    (the real TrackerRegistry.ranking property in production).
    mock_registry = MagicMock()
    mock_registry.search_candidates.return_value = SearchOutcome(
        results=results, trackers_queried=1, trackers_errored=0
    )
    mock_registry.ranking = _SEEDER_RANKING

    test_store = build_acquire_store(cfg)
    from personalscraper.acquire.context import AcquireContext

    mock_acquire = AcquireContext(tracker_registry=mock_registry, store=test_store, grab=None)
    mock_app_ctx = _make_mock_app_context(acquire=mock_acquire)

    @contextmanager
    def _fake_boundary(config, settings, *, build_torrent_client=False, trial=False):
        yield mock_app_ctx

    monkeypatch.setattr("personalscraper.commands.grab.per_step_boundary", _fake_boundary)

    result = runner.invoke(app, ["grab", "--dry-run"])
    assert result.exit_code == 0, f"expected exit 0; got {result.exit_code}:\n{result.output}"

    # The printed Top must be the REAL ranked winner (B, 800 seeders) — the
    # unranked dedup[0] (A) must NOT be presented as the candidate.
    assert "x265-QTB" in result.output, f"F4: dry-run must preview the ranked winner (B); got:\n{result.output}"
    assert "800 seeders" in result.output, f"F4: expected B's seeder count; got:\n{result.output}"
    assert "x264-QTA" not in result.output, (
        f"F4: dry-run must NOT present the unranked dedup[0] (A) as Top; got:\n{result.output}"
    )

    test_store.close()


def test_grab_dry_run_season_previews_as_tv(tmp_path: Path, monkeypatch) -> None:
    """A ``season`` row must preview as TV — not as a movie.

    Regression guard for the Pan Am 103 incident. ``media_type`` is what tells
    the tracker client whether the year may be appended to ``q``: a season row
    classified as MOVIE gets « {title} S01 {year} », the exact query that
    returned 0 result on the live trackers. The orchestrator already said
    ``kind in ("episode", "season")``; this preview said ``== "episode"``, so
    the two disagreed on every season row — and a preview that queries
    differently from the real grab is the very lie F4 was about.
    """
    media_ref = MediaRef(tvdb_id=456595)

    db_path = tmp_path / "acquire.db"
    cfg = AcquireConfig(db_path=db_path)
    seed_store = seeded(build_acquire_store(cfg), "Alpha", 2024)
    seed_store.wanted.add(
        WantedItem(
            media_ref=media_ref,
            kind="season",
            season=1,
            status="available",
            enqueued_at=int(time.time()),
            followed_id=1,
        )
    )
    seed_store.close()

    mock_registry = MagicMock()
    mock_registry.search_candidates.return_value = SearchOutcome(results=[], trackers_queried=1, trackers_errored=0)
    mock_registry.ranking = _SEEDER_RANKING

    test_store = build_acquire_store(cfg)
    from personalscraper.acquire.context import AcquireContext

    mock_acquire = AcquireContext(tracker_registry=mock_registry, store=test_store, grab=None)
    mock_app_ctx = _make_mock_app_context(acquire=mock_acquire)

    @contextmanager
    def _fake_boundary(config, settings, *, build_torrent_client=False, trial=False):
        yield mock_app_ctx

    monkeypatch.setattr("personalscraper.commands.grab.per_step_boundary", _fake_boundary)

    result = runner.invoke(app, ["grab", "--dry-run"])
    assert result.exit_code == 0, f"expected exit 0; got {result.exit_code}:\n{result.output}"

    # media_type is the 2nd positional arg of search_candidates(query, media_type, year).
    assert mock_registry.search_candidates.called, "the preview must reach the search"
    assert mock_registry.search_candidates.call_args.args[1] == MediaType.TV, (
        "a season row must preview as TV, else the year is appended to q and the search returns nothing"
    )

    test_store.close()


def _seed_followed_episode(
    tmp_path: Path,
    *,
    media_ref: MediaRef,
    title: str,
    season: int,
    episode: int,
) -> None:
    """Seed a followed series row and one pending episode wanted row.

    The preview resolves the follow's title through ``store.follow`` — the
    same seam the real grab's factory resolves — so the seed must carry the
    follow row, not just the wanted item.
    """
    db_path = tmp_path / "acquire.db"
    cfg = AcquireConfig(db_path=db_path)
    seed_store = build_acquire_store(cfg)
    follow_id = seed_store.follow.add(
        FollowedSeries(
            media_ref=media_ref,
            title=title,
            added_at=int(time.time()),
            active=True,
            kind="show",
        )
    )
    seed_store.wanted.add(
        WantedItem(
            media_ref=media_ref,
            kind="episode",
            season=season,
            episode=episode,
            status="available",
            enqueued_at=int(time.time()),
            followed_id=follow_id,
        )
    )
    seed_store.close()


def test_grab_dry_run_episode_preview_drops_wrong_series(tmp_path: Path, monkeypatch) -> None:
    """2026-08-23 class: the preview must NOT green-light a wrong SERIES' episode.

    The preview mirrors the real grab's narrowing, so the fuzzy answer to
    ``Les Groos S02E01`` — a ``Je.S.Appelle.Groot.S02E01`` release — must be
    dropped there exactly as the run drops it. A preview showing it as Top
    would be the lie F4 is about, one level up (wrong SERIES, not wrong variant).
    """
    _seed_followed_episode(
        tmp_path,
        media_ref=MediaRef(tvdb_id=478476),
        title="Les Groos",
        season=2,
        episode=1,
    )

    wrong_show_episode = TrackerResult(
        provider="c411",
        tracker_id="g1",
        title="Je.S.Appelle.Groot.S02E01.VOSTFR.1080p.WEB.EAC3.5.1.H264-FW",
        size=ByteSize(1_500_000_000),
        seeders=50,
        leechers=0,
        resolution="1080p",
        info_hash="groot001",
        download_url="https://c411.test/t/groot",
    )
    mock_registry = MagicMock()
    mock_registry.search_candidates.return_value = SearchOutcome(
        results=[wrong_show_episode], trackers_queried=1, trackers_errored=0
    )
    mock_registry.ranking = _SEEDER_RANKING

    test_store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    from personalscraper.acquire.context import AcquireContext

    mock_acquire = AcquireContext(tracker_registry=mock_registry, store=test_store, grab=None)
    mock_app_ctx = _make_mock_app_context(acquire=mock_acquire)

    @contextmanager
    def _fake_boundary(config, settings, *, build_torrent_client=False, trial=False):
        yield mock_app_ctx

    monkeypatch.setattr("personalscraper.commands.grab.per_step_boundary", _fake_boundary)

    result = runner.invoke(app, ["grab", "--dry-run"])
    assert result.exit_code == 0, f"expected exit 0; got {result.exit_code}:\n{result.output}"

    assert "Je.S.Appelle.Groot" not in result.output, (
        f"the preview must drop the wrong series' episode; got:\n{result.output}"
    )
    assert "No result matches" in result.output, f"the wrong-show drop must read as no candidate; got:\n{result.output}"

    test_store.close()


def test_grab_dry_run_season_preview_drops_wrong_series(tmp_path: Path, monkeypatch) -> None:
    """The season preview mirrors #489's guard — a wrong SERIES' pack must not show.

    Sibling of the episode test on the season path: ``filter_to_season`` with
    the identity guard must drop the ``Je.S.Appelle.Groot.S02`` pack for a
    ``Les Groos`` season want, exactly as the real grab does since #489.
    """
    db_path = tmp_path / "acquire.db"
    cfg = AcquireConfig(db_path=db_path)
    seed_store = build_acquire_store(cfg)
    media_ref = MediaRef(tvdb_id=478476)
    follow_id = seed_store.follow.add(
        FollowedSeries(
            media_ref=media_ref,
            title="Les Groos",
            added_at=int(time.time()),
            active=True,
            kind="show",
        )
    )
    seed_store.wanted.add(
        WantedItem(
            media_ref=media_ref,
            kind="season",
            season=2,
            status="available",
            enqueued_at=int(time.time()),
            followed_id=follow_id,
        )
    )
    seed_store.close()

    wrong_show_pack = TrackerResult(
        provider="c411",
        tracker_id="g2",
        title="Je.S.Appelle.Groot.S02.VOSTFR.1080p.WEB.EAC3.5.1.H264-FW",
        size=ByteSize(6_000_000_000),
        seeders=50,
        leechers=0,
        resolution="1080p",
        info_hash="groot002",
        download_url="https://c411.test/t/groot2",
    )
    mock_registry = MagicMock()
    mock_registry.search_candidates.return_value = SearchOutcome(
        results=[wrong_show_pack], trackers_queried=1, trackers_errored=0
    )
    mock_registry.ranking = _SEEDER_RANKING

    test_store = build_acquire_store(cfg)
    from personalscraper.acquire.context import AcquireContext

    mock_acquire = AcquireContext(tracker_registry=mock_registry, store=test_store, grab=None)
    mock_app_ctx = _make_mock_app_context(acquire=mock_acquire)

    @contextmanager
    def _fake_boundary(config, settings, *, build_torrent_client=False, trial=False):
        yield mock_app_ctx

    monkeypatch.setattr("personalscraper.commands.grab.per_step_boundary", _fake_boundary)

    result = runner.invoke(app, ["grab", "--dry-run"])
    assert result.exit_code == 0, f"expected exit 0; got {result.exit_code}:\n{result.output}"

    assert "Je.S.Appelle.Groot" not in result.output, (
        f"the preview must drop the wrong series' season pack; got:\n{result.output}"
    )
    assert "No result matches" in result.output, f"the wrong-show drop must read as no candidate; got:\n{result.output}"

    test_store.close()


def test_grab_dry_run_season_preview_drops_other_season_year(tmp_path: Path, monkeypatch) -> None:
    """The season preview mirrors the real grab's season-year guard (prod audit 2026-12-12).

    « Les Groos » season 1 aired 2022-2023; ``Les.Groos.2026.S01`` is the 2026
    season and was grabbed as season 1. The preview must drop it exactly as
    the real grab now does, or it shows a release the run never takes.
    """
    db_path = tmp_path / "acquire.db"
    cfg = AcquireConfig(db_path=db_path)
    seed_store = build_acquire_store(cfg)
    media_ref = MediaRef(tvdb_id=402542)
    follow_id = seed_store.follow.add(
        FollowedSeries(
            media_ref=media_ref,
            title="Les Groos",
            added_at=int(time.time()),
            active=True,
            kind="show",
        )
    )
    seed_aired(
        seed_store,
        follow_id,
        [(1, 1, "E01", "2022-01-27"), (1, 13, "E13", "2023-08-04"), (2, 1, "E01", "2026-05-25")],
        now=int(time.time()),
    )
    seed_store.wanted.add(
        WantedItem(
            media_ref=media_ref,
            kind="season",
            season=1,
            status="available",
            enqueued_at=int(time.time()),
            followed_id=follow_id,
        )
    )
    seed_store.close()

    other_season_pack = TrackerResult(
        provider="c411",
        tracker_id="g26",
        title="Les.Groos.2026.S01.VFF.1080p.WEBRip.AAC.2.0.H265-LOLOPC",
        size=ByteSize(6_000_000_000),
        seeders=50,
        leechers=0,
        resolution="1080p",
        info_hash="groos2026",
        download_url="https://c411.test/t/groos2026",
    )
    mock_registry = MagicMock()
    mock_registry.search_candidates.return_value = SearchOutcome(
        results=[other_season_pack], trackers_queried=1, trackers_errored=0
    )
    mock_registry.ranking = _SEEDER_RANKING

    test_store = build_acquire_store(cfg)
    from personalscraper.acquire.context import AcquireContext

    mock_acquire = AcquireContext(tracker_registry=mock_registry, store=test_store, grab=None)
    mock_app_ctx = _make_mock_app_context(acquire=mock_acquire)

    @contextmanager
    def _fake_boundary(config, settings, *, build_torrent_client=False, trial=False):
        yield mock_app_ctx

    monkeypatch.setattr("personalscraper.commands.grab.per_step_boundary", _fake_boundary)

    result = runner.invoke(app, ["grab", "--dry-run"])
    assert result.exit_code == 0, f"expected exit 0; got {result.exit_code}:\n{result.output}"

    assert "Les.Groos.2026" not in result.output, (
        f"the preview must drop the other season's pack; got:\n{result.output}"
    )
    assert "No result matches" in result.output, f"the year drop must read as no candidate; got:\n{result.output}"

    test_store.close()


def test_grab_dry_run_episode_preview_drops_other_season_year(tmp_path: Path, monkeypatch) -> None:
    """The episode preview mirrors the real grab's season-year guard (review of #1252, finding 4).

    ``Les.Groos.2026.S01E03`` is an episode of the 2026 season, not of the
    season 1 that aired 2022-2023: the preview must drop it as the run does.
    """
    db_path = tmp_path / "acquire.db"
    cfg = AcquireConfig(db_path=db_path)
    seed_store = build_acquire_store(cfg)
    media_ref = MediaRef(tvdb_id=402542)
    follow_id = seed_store.follow.add(
        FollowedSeries(
            media_ref=media_ref,
            title="Les Groos",
            added_at=int(time.time()),
            active=True,
            kind="show",
        )
    )
    seed_aired(
        seed_store,
        follow_id,
        [(1, 1, "E01", "2022-01-27"), (1, 13, "E13", "2023-08-04"), (2, 1, "E01", "2026-05-25")],
        now=int(time.time()),
    )
    seed_store.wanted.add(
        WantedItem(
            media_ref=media_ref,
            kind="episode",
            season=1,
            episode=3,
            status="available",
            enqueued_at=int(time.time()),
            followed_id=follow_id,
        )
    )
    seed_store.close()

    other_season_episode = TrackerResult(
        provider="c411",
        tracker_id="g26",
        title="Les.Groos.2026.S01E03.VFF.1080p.WEBRip.AAC.2.0.H265-LOLOPC",
        size=ByteSize(6_000_000_000),
        seeders=50,
        leechers=0,
        resolution="1080p",
        info_hash="groos2026",
        download_url="https://c411.test/t/groos2026",
    )
    mock_registry = MagicMock()
    mock_registry.search_candidates.return_value = SearchOutcome(
        results=[other_season_episode], trackers_queried=1, trackers_errored=0
    )
    mock_registry.ranking = _SEEDER_RANKING

    test_store = build_acquire_store(cfg)
    from personalscraper.acquire.context import AcquireContext

    mock_acquire = AcquireContext(tracker_registry=mock_registry, store=test_store, grab=None)
    mock_app_ctx = _make_mock_app_context(acquire=mock_acquire)

    @contextmanager
    def _fake_boundary(config, settings, *, build_torrent_client=False, trial=False):
        yield mock_app_ctx

    monkeypatch.setattr("personalscraper.commands.grab.per_step_boundary", _fake_boundary)

    result = runner.invoke(app, ["grab", "--dry-run"])
    assert result.exit_code == 0, f"expected exit 0; got {result.exit_code}:\n{result.output}"

    assert "Les.Groos.2026" not in result.output, (
        f"the preview must drop the other season's pack; got:\n{result.output}"
    )
    assert "No result matches" in result.output, f"the year drop must read as no candidate; got:\n{result.output}"

    test_store.close()


def test_grab_dry_run_retries_original_title_after_a_book_only_query(tmp_path: Path, monkeypatch) -> None:
    """The preview mirrors the real grab's retry when the first query holds only a book.

    The identity guard reads ``Avant.DAller.Dormir…EPUB`` as « Avant d'aller
    dormir » since 2026-12-12; the hard filters drop it (Newznab class 7), and
    the original-title query must still run and show the film, as the real grab
    does.
    """
    db_path = tmp_path / "acquire.db"
    cfg = AcquireConfig(db_path=db_path)
    seed_store = build_acquire_store(cfg)
    media_ref = MediaRef(tmdb_id=204922)
    follow_id = seed_store.follow.add(
        FollowedSeries(
            media_ref=media_ref,
            title="Avant d'aller dormir",
            original_title="Before I Go to Sleep",
            year=2014,
            added_at=int(time.time()),
            active=True,
            kind="movie",
        )
    )
    seed_store.wanted.add(
        WantedItem(
            media_ref=media_ref,
            kind="movie",
            status="available",
            enqueued_at=int(time.time()),
            followed_id=follow_id,
        )
    )
    seed_store.close()

    book = TrackerResult(
        provider="c411",
        tracker_id="bk",
        title="Avant.DAller.Dormir.FR.EPUB-NOTAG",
        size=ByteSize(2_000_000),
        seeders=900,
        leechers=0,
        resolution="1080p",
        info_hash="b00k0001",
        download_url="https://c411.test/t/book",
        category="7010",
    )
    film = TrackerResult(
        provider="c411",
        tracker_id="fm",
        title="Before.I.Go.To.Sleep.2014.MULTI.VFI.1080p.BluRay.EAC3.5.1.x265-notag",
        size=ByteSize(6_000_000_000),
        seeders=200,
        leechers=0,
        resolution="1080p",
        info_hash="f1170001",
        download_url="https://c411.test/t/film",
    )
    by_query = {"Avant daller dormir 2014": [book], "Before I Go to Sleep 2014": [film]}
    mock_registry = MagicMock()
    mock_registry.search_candidates.side_effect = lambda q, _t, _y: SearchOutcome(
        results=by_query.get(q, []), trackers_queried=1, trackers_errored=0
    )
    mock_registry.ranking = _SEEDER_RANKING

    test_store = build_acquire_store(cfg)
    from personalscraper.acquire.context import AcquireContext

    mock_acquire = AcquireContext(tracker_registry=mock_registry, store=test_store, grab=None)
    mock_app_ctx = _make_mock_app_context(acquire=mock_acquire)

    @contextmanager
    def _fake_boundary(config, settings, *, build_torrent_client=False, trial=False):
        yield mock_app_ctx

    monkeypatch.setattr("personalscraper.commands.grab.per_step_boundary", _fake_boundary)

    result = runner.invoke(app, ["grab", "--dry-run"])
    assert result.exit_code == 0, f"expected exit 0; got {result.exit_code}:\n{result.output}"
    assert "Retry (original title)" in result.output, f"the preview must retry; got:\n{result.output}"
    assert "Before.I.Go.To.Sleep.2014" in result.output, f"the film must be the Top; got:\n{result.output}"

    test_store.close()


def test_grab_dry_run_retries_the_apostrophe_glued(tmp_path: Path, monkeypatch) -> None:
    """The preview mirrors the real grab's glued-apostrophe retry.

    « Soixante 80's » is first searched as ``Soixante 80 s 2026`` (nothing on C411);
    the release the wanted row needs, ``Soixante.80s…``, answers only ``Soixante 80s 2026``.
    """
    db_path = tmp_path / "acquire.db"
    cfg = AcquireConfig(db_path=db_path)
    seed_store = build_acquire_store(cfg)
    media_ref = MediaRef(tmdb_id=1)
    follow_id = seed_store.follow.add(
        FollowedSeries(
            media_ref=media_ref,
            title="Soixante 80's",
            year=2026,
            added_at=int(time.time()),
            active=True,
            kind="movie",
        )
    )
    seed_store.wanted.add(
        WantedItem(
            media_ref=media_ref,
            kind="movie",
            status="available",
            enqueued_at=int(time.time()),
            followed_id=follow_id,
        )
    )
    seed_store.close()

    film = TrackerResult(
        provider="c411",
        tracker_id="fm",
        title="Soixante.80s.2026.MULTi.VFF.1080p.WEB.EAC3.5.1.H265-GL0P",
        size=ByteSize(6_000_000_000),
        seeders=200,
        leechers=0,
        resolution="1080p",
        info_hash="d00d0004",
        download_url="https://c411.test/t/film",
    )
    by_query = {"Soixante 80s 2026": [film]}
    mock_registry = MagicMock()
    mock_registry.search_candidates.side_effect = lambda q, _t, _y: SearchOutcome(
        results=by_query.get(q, []), trackers_queried=1, trackers_errored=0
    )
    mock_registry.ranking = _SEEDER_RANKING

    test_store = build_acquire_store(cfg)
    from personalscraper.acquire.context import AcquireContext

    mock_acquire = AcquireContext(tracker_registry=mock_registry, store=test_store, grab=None)
    mock_app_ctx = _make_mock_app_context(acquire=mock_acquire)

    @contextmanager
    def _fake_boundary(config, settings, *, build_torrent_client=False, trial=False):
        yield mock_app_ctx

    monkeypatch.setattr("personalscraper.commands.grab.per_step_boundary", _fake_boundary)

    result = runner.invoke(app, ["grab", "--dry-run"])
    assert result.exit_code == 0, f"expected exit 0; got {result.exit_code}:\n{result.output}"
    assert "Retry (apostrophe dropped)" in result.output, f"the preview must retry; got:\n{result.output}"
    assert "Soixante.80s.2026" in result.output, f"the film must be the Top; got:\n{result.output}"

    test_store.close()


def test_grab_dry_run_asks_on_past_the_copy_in_place(tmp_path: Path, monkeypatch) -> None:
    """The preview asks the original title too where the display title finds the copy in place alone."""
    from personalscraper.acquire.desired import HeldCopy, SourceCriteria, source_criteria_to_json

    held = "Havre.Calme.2026.MULTi.1080p.WEB.H264-ONE"
    db_path = tmp_path / "acquire.db"
    cfg = AcquireConfig(db_path=db_path)
    seed_store = build_acquire_store(cfg)
    media_ref = MediaRef(tmdb_id=1)
    follow_id = seed_store.follow.add(
        FollowedSeries(
            media_ref=media_ref,
            title="Havre Calme",
            original_title="Quiet Harbour",
            year=2026,
            added_at=int(time.time()),
            active=True,
            kind="movie",
        )
    )
    seed_store.wanted.add(
        WantedItem(
            media_ref=media_ref,
            kind="movie",
            status="available",
            enqueued_at=int(time.time()),
            followed_id=follow_id,
            criteria_json=source_criteria_to_json(
                SourceCriteria(held_copy=HeldCopy(release=held, size_bytes=6_000_000_000))
            ),
        )
    )
    seed_store.close()

    in_place = TrackerResult(
        provider="c411",
        tracker_id="held",
        title=held,
        size=ByteSize(6_000_000_000),
        seeders=100,
        leechers=0,
        resolution="1080p",
        info_hash="d00d0005",
        download_url="https://c411.test/t/held",
    )
    film = TrackerResult(
        provider="c411",
        tracker_id="fm",
        title="Quiet.Harbour.2026.MULTi.VFF.2160p.WEB.H265-GL0P",
        size=ByteSize(6_000_000_000),
        seeders=200,
        leechers=0,
        resolution="1080p",
        info_hash="d00d0004",
        download_url="https://c411.test/t/film",
    )
    by_query = {"Havre Calme 2026": [in_place], "Quiet Harbour 2026": [film]}
    mock_registry = MagicMock()
    mock_registry.search_candidates.side_effect = lambda q, _t, _y, only=None: SearchOutcome(
        results=by_query.get(q, []), trackers_queried=1, trackers_errored=0
    )
    mock_registry.ranking = _SEEDER_RANKING

    test_store = build_acquire_store(cfg)
    from personalscraper.acquire.context import AcquireContext

    mock_acquire = AcquireContext(tracker_registry=mock_registry, store=test_store, grab=None)
    mock_app_ctx = _make_mock_app_context(acquire=mock_acquire)

    @contextmanager
    def _fake_boundary(config, settings, *, build_torrent_client=False, trial=False):
        yield mock_app_ctx

    monkeypatch.setattr("personalscraper.commands.grab.per_step_boundary", _fake_boundary)

    result = runner.invoke(app, ["grab", "--dry-run"])
    assert result.exit_code == 0, f"expected exit 0; got {result.exit_code}:\n{result.output}"
    assert "Quiet.Harbour.2026" in result.output, f"the better copy must be the Top; got:\n{result.output}"

    test_store.close()


@pytest.mark.parametrize(("removed", "said"), [(False, "already tried"), (True, "every candidate was removed")])
def test_grab_dry_run_says_what_became_of_a_release_taken_before(
    tmp_path: Path, monkeypatch, removed: bool, said: str
) -> None:
    """A hundred people share it: it failed, or somebody removed its download, and the preview says which."""
    name = "Havre.Calme.2026.MULTi.1080p.WEB.H264-ONE"
    db_path = tmp_path / "acquire.db"
    cfg = AcquireConfig(db_path=db_path)
    seed_store = build_acquire_store(cfg)
    media_ref = MediaRef(tmdb_id=1)
    follow_id = seed_store.follow.add(
        FollowedSeries(
            media_ref=media_ref,
            title="Havre Calme",
            original_title="Quiet Harbour",
            year=2026,
            added_at=int(time.time()),
            active=True,
            kind="movie",
        )
    )
    wanted_id = seed_store.wanted.add(
        WantedItem(
            media_ref=media_ref,
            kind="movie",
            status="available",
            enqueued_at=int(time.time()),
            followed_id=follow_id,
        )
    )
    seed_store.wanted.append_tried_hash(wanted_id, "d00d0005", removed=removed)
    seed_store.close()

    shared = TrackerResult(
        provider="c411",
        tracker_id="shared",
        title=name,
        size=ByteSize(6_000_000_000),
        seeders=100,
        leechers=0,
        resolution="1080p",
        info_hash="d00d0005",
        download_url="https://c411.test/t/shared",
    )
    mock_registry = MagicMock()
    mock_registry.search_candidates.side_effect = lambda q, _t, _y, only=None: SearchOutcome(
        results=[shared] if "Havre" in q else [], trackers_queried=1, trackers_errored=0
    )
    mock_registry.ranking = _SEEDER_RANKING

    test_store = build_acquire_store(cfg)
    from personalscraper.acquire.context import AcquireContext

    mock_acquire = AcquireContext(tracker_registry=mock_registry, store=test_store, grab=None)
    mock_app_ctx = _make_mock_app_context(acquire=mock_acquire)

    @contextmanager
    def _fake_boundary(config, settings, *, build_torrent_client=False, trial=False):
        yield mock_app_ctx

    monkeypatch.setattr("personalscraper.commands.grab.per_step_boundary", _fake_boundary)

    result = runner.invoke(app, ["grab", "--dry-run"])
    assert result.exit_code == 0, f"expected exit 0; got {result.exit_code}:\n{result.output}"
    assert said in " ".join(result.output.split()), result.output
    assert "seeders threshold" not in result.output, result.output

    test_store.close()


@pytest.mark.parametrize(
    ("minutes", "said"), [(45, "too light for its length"), (None, "the catalogue did not answer"), (3, "Top:")]
)
def test_grab_dry_run_judges_an_episode_by_its_length(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, minutes: int | None, said: str
) -> None:
    """The preview takes no episode the grab would leave to a person, and says why."""
    ref = MediaRef(tvdb_id=5)
    _seed_followed_episode(tmp_path, media_ref=ref, title="Quiet Quay", season=1, episode=5)
    sample = replace(
        _CANDIDATE_A, title="Quiet.Quay.S01E05.MULTi.1080p.WEB.H264-GRP", size=ByteSize(60_000_000), seeders=50
    )
    registry = MagicMock(ranking=_SEEDER_RANKING)
    registry.search_candidates.return_value = SearchOutcome(results=[sample], trackers_queried=1, trackers_errored=0)
    test_store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    from personalscraper.acquire.context import AcquireContext
    from personalscraper.acquire.show_length import SeasonLength

    read = MagicMock(return_value=None if minutes is None else SeasonLength(episodes={5: minutes}))
    context = _make_mock_app_context(
        acquire=AcquireContext(tracker_registry=registry, store=test_store, grab=None, show_length=read)
    )

    @contextmanager
    def _fake_boundary(config, settings, *, build_torrent_client=False, trial=False):
        yield context

    monkeypatch.setattr("personalscraper.commands.grab.per_step_boundary", _fake_boundary)

    result = runner.invoke(app, ["grab", "--dry-run"])

    assert said in result.output
    read.assert_called_once_with(ref, 1)
    test_store.close()
