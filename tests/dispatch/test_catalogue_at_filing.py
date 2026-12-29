"""A show filed by the dispatch step has its aired catalogue at once, not at the next daily refresh."""

from __future__ import annotations

import json
import sqlite3
import unicodedata
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from personalscraper.acquire.catalogue import (
    CatalogueRefreshReport,
    CatalogueStore,
    ProviderClients,
    fill_missing_catalogue,
)
from personalscraper.api._contracts import ApiError
from personalscraper.api.metadata._base import EpisodeInfo, MediaDetails, SeasonInfo
from personalscraper.api.metadata.registry import UnknownProviderError
from personalscraper.app.jobs.catalogue import FILING_MAX_SHOWS, fill_after_dispatch
from personalscraper.core.event_bus import EventBus
from personalscraper.dispatch._types import DispatchResult
from personalscraper.models import StepReport
from personalscraper.pipeline_steps import DispatchStep, StepContext


class _Tvdb:
    """A TVDB client that knows one show of one season of two episodes."""

    def get_tv(self, provider_id: int | str) -> MediaDetails:
        """Answer the show's details."""
        return MediaDetails(
            provider="tvdb",
            provider_id=str(provider_id),
            title="Filed Show",
            series_status="Continuing",
            seasons=[SeasonInfo(season_number=1, episode_count=2)],
        )

    def get_episodes(self, series_id: str | int, season: int) -> list[EpisodeInfo]:
        """Answer the season's two aired episodes."""
        return [
            EpisodeInfo(episode_number=n, title=f"E{n}", air_date="2020-01-0%d" % n, season_number=season)
            for n in (1, 2)
        ]


def _only_tvdb(name: str) -> _Tvdb:
    """Look a provider up as the registry does: TVDB is configured, TMDB is not."""
    if name != "tvdb":
        raise UnknownProviderError(name)
    return _Tvdb()


def _file_show(tmp_path: Path, test_config, *, never_seen: int) -> tuple[str, CatalogueStore]:
    """Run the dispatch step over a library of ``never_seen`` shows, the LAST of which it has just filed.

    Args:
        tmp_path: The test's scratch folder.
        test_config: The test configuration, pointed at the scratch stores.
        never_seen: How many library shows the catalogue has never seen; the newest is the filed one.

    Returns:
        The filed show's TVDB id and a read-only store over the catalogue after the step.
    """
    index = tmp_path / "library.db"
    conn = sqlite3.connect(str(index))
    conn.execute(
        "CREATE TABLE media_item (id INTEGER PRIMARY KEY, kind TEXT, canonical_provider TEXT, external_ids_json TEXT)"
    )
    conn.execute("CREATE TABLE item_attribute (item_id INTEGER, key TEXT, value TEXT)")
    for n in range(never_seen):
        series_id = str(333801 + n)
        conn.execute(
            "INSERT INTO media_item (kind, canonical_provider, external_ids_json) VALUES ('show', 'tvdb', ?)",
            (json.dumps({"tvdb": {"series_id": series_id, "episode_id": None}}),),
        )
        conn.execute(
            "INSERT INTO item_attribute (item_id, key, value) VALUES (?, 'dispatch_path', ?)",
            (n + 1, f"/d1/Show {series_id}"),
        )
    conn.commit()
    conn.close()
    filed_id = str(333801 + never_seen - 1)
    test_config.acquire.db_path = tmp_path / "acquire.db"
    test_config.indexer.db_path = index
    registry = MagicMock()
    registry.get.side_effect = _only_tvdb
    app = SimpleNamespace(
        settings=MagicMock(name="settings"),
        config=test_config,
        event_bus=EventBus(),
        acquire=None,
        destruction=None,
        provider_registry=registry,
    )
    ctx = StepContext(
        app=app,  # type: ignore[arg-type]
        run_id=uuid4(),
        dry_run=False,
        interactive=False,
        verbose=False,
        upstream={},
        extras={},
    )
    filed = DispatchResult(
        source=Path(f"/staging/Show {filed_id}"),
        destination=Path(f"/d1/Show {filed_id}"),
        disk="disk_1",
        action="moved",
    )

    with (
        patch("personalscraper.dispatch.run.run_dispatch", return_value=(StepReport(name="dispatch"), [filed])),
        patch("personalscraper.dispatch.post_maintenance.maybe_run_post_dispatch_maintenance"),
    ):
        DispatchStep()(ctx)

    return filed_id, CatalogueStore.read_only(tmp_path / "acquire.db")


def test_a_show_filed_with_no_catalogue_row_has_one_after_the_dispatch_step(tmp_path: Path, test_config) -> None:
    """Filing a library show that the daily refresh never saw fills its catalogue_show / catalogue_episode rows.

    Without the fill the sheet reads its aired total as unknown until the next ``library-catalogue-refresh``
    (up to 24 h): the show is in ``library.db`` after the post-dispatch scan and nothing asks the providers for it.
    """
    filed_id, catalogue = _file_show(tmp_path, test_config, never_seen=1)
    try:
        episodes = catalogue.episodes("tvdb", filed_id)
    finally:
        catalogue.close()
    assert episodes is not None, "the filed show has no catalogue row: its aired total reads unknown until tomorrow"
    assert [(e.season, e.episode) for e in episodes] == [(1, 1), (1, 2)]


def test_the_show_just_filed_is_filled_first_among_more_never_seen_shows_than_the_cap(
    tmp_path: Path, test_config
) -> None:
    """Six never-seen library shows, the filed one the newest: the cap of five never leaves it behind."""
    filed_id, catalogue = _file_show(tmp_path, test_config, never_seen=6)
    try:
        episodes = catalogue.episodes("tvdb", filed_id)
    finally:
        catalogue.close()
    assert episodes is not None, "the show just filed was left behind five other never-seen shows"


NOW = 1_800_000_000.0
DAY = 86400.0


class _Counting(_Tvdb):
    """A TVDB client that records the shows it is asked for, and fails for those in ``fail``."""

    def __init__(self, fail: frozenset[str] = frozenset(), fail_season: frozenset[str] = frozenset()) -> None:
        """Script the failures.

        Args:
            fail: Ids whose ``get_tv`` raises.
            fail_season: Ids whose ``get_episodes`` raises.
        """
        self.asked: list[str] = []
        self.fail = fail
        self.fail_season = fail_season

    def get_tv(self, provider_id: int | str) -> MediaDetails:
        """Record the ask, then answer or fail."""
        self.asked.append(str(provider_id))
        if str(provider_id) in self.fail:
            raise ApiError("TVDB", 500, message="boom")
        return super().get_tv(provider_id)

    def get_episodes(self, series_id: str | int, season: int) -> list[EpisodeInfo]:
        """Answer the season, or fail."""
        if str(series_id) in self.fail_season:
            raise ApiError("TVDB", 500, message="boom")
        return super().get_episodes(series_id, season)


def _library(path: Path, folders: list[str]) -> sqlite3.Connection:
    """An index of one show per folder: show ``i`` has TVDB id ``str(i + 1)`` and the folder as ``dispatch_path``.

    Args:
        path: Where the index is written.
        folders: The folder each show is stored under, as the indexer spells it.

    Returns:
        An open connection to it.
    """
    conn = sqlite3.connect(str(path))
    conn.execute(
        "CREATE TABLE media_item (id INTEGER PRIMARY KEY, kind TEXT, canonical_provider TEXT, external_ids_json TEXT)"
    )
    conn.execute("CREATE TABLE item_attribute (item_id INTEGER, key TEXT, value TEXT)")
    for n, folder in enumerate(folders, start=1):
        conn.execute(
            "INSERT INTO media_item (kind, canonical_provider, external_ids_json) VALUES ('show', 'tvdb', ?)",
            (json.dumps({"tvdb": {"series_id": str(n), "episode_id": None}}),),
        )
        conn.execute("INSERT INTO item_attribute (item_id, key, value) VALUES (?, 'dispatch_path', ?)", (n, folder))
    conn.commit()
    return conn


def _filed(destination: str) -> DispatchResult:
    """A result that filed ``destination`` on a disk."""
    return DispatchResult(source=Path("/staging/x"), destination=Path(destination), disk="disk_1", action="moved")


class TestTheFillIsBoundedAndSoft:
    """What the fill takes, and what it leaves to the daily refresh."""

    def test_a_filing_fills_at_most_five_never_seen_shows(self, tmp_path: Path, test_config) -> None:
        """Seven never-seen shows, one filed: five providers calls, the filed one among them, the rest remain."""
        test_config.acquire.db_path = tmp_path / "acquire.db"
        test_config.indexer.db_path = tmp_path / "library.db"
        _library(tmp_path / "library.db", [f"/d1/Show {n}" for n in range(1, 8)]).close()
        tvdb = _Counting()
        registry = MagicMock()
        registry.get.side_effect = lambda name: (
            tvdb if name == "tvdb" else (_ for _ in ()).throw(UnknownProviderError(name))
        )

        report = fill_after_dispatch(test_config, registry, [_filed("/d1/Show 7")], dry_run=False)

        assert FILING_MAX_SHOWS == 5
        assert report is not None and (report.refreshed, report.remaining) == (5, 2)
        assert len(tvdb.asked) == 5 and tvdb.asked[0] == "7"

    def test_only_the_never_seen_shows_are_taken_not_the_stale_nor_the_failed(self, tmp_path: Path) -> None:
        """A stale continuing show and a show whose attempt failed are left to the daily refresh."""
        store = CatalogueStore(tmp_path / "acquire.db")
        store.replace_show("tvdb", "1", "Continuing", [], NOW - 30 * DAY)  # stale: due to the daily refresh
        store.record_failure("tvdb", "2", NOW - 30 * DAY)  # failed long ago: due to the daily refresh
        index = _library(tmp_path / "library.db", [f"/d1/Show {n}" for n in (1, 2, 3)])
        tvdb = _Counting()
        try:
            report = fill_missing_catalogue(
                store, index, ProviderClients(tvdb=tvdb, tmdb=None), now=NOW, max_shows=5, filed=["/d1/Show 1"]
            )
            stale_rows = store.episodes("tvdb", "1")
            failed_rows = store.episodes("tvdb", "2")
        finally:
            index.close()
            store.close()
        assert tvdb.asked == ["3"]
        assert (report.refreshed, report.failed, report.remaining) == (1, 0, 0)
        assert stale_rows == [] and failed_rows is None

    def test_a_provider_failure_writes_nothing_and_the_next_show_is_still_filled(self, tmp_path: Path) -> None:
        """Failing at the show, or at a later season, leaves it never seen: no row, no recorded failure."""
        store = CatalogueStore(tmp_path / "acquire.db")
        index = _library(tmp_path / "library.db", [f"/d1/Show {n}" for n in (1, 2, 3)])
        tvdb = _Counting(fail=frozenset({"1"}), fail_season=frozenset({"2"}))
        try:
            report = fill_missing_catalogue(store, index, ProviderClients(tvdb=tvdb, tmdb=None), now=NOW, max_shows=5)
            still_missing = store.due(NOW + 60, known=[("tvdb", "1"), ("tvdb", "2")], missing_only=True)
            filled = store.episodes("tvdb", "3")
        finally:
            index.close()
            store.close()
        assert (report.refreshed, report.failed) == (1, 2)
        assert still_missing == [("tvdb", "1"), ("tvdb", "2")], (
            "a failure was recorded: the daily refresh would wait a week"
        )
        assert filled is not None

    @staticmethod
    def _wired(tmp_path: Path, test_config) -> None:
        """Point the configuration at a stored acquire.db and a library.db that holds one show."""
        test_config.acquire.db_path = tmp_path / "acquire.db"
        test_config.indexer.db_path = tmp_path / "library.db"
        _library(tmp_path / "library.db", ["/d1/Show 1"]).close()

    def test_a_dry_run_asks_nothing_and_opens_nothing(self, tmp_path: Path, test_config) -> None:
        """A preview returns before any store, index or provider is touched."""
        self._wired(tmp_path, test_config)
        fill = MagicMock(name="fill")

        assert fill_after_dispatch(test_config, MagicMock(), [_filed("/d1/Show 1")], dry_run=True, fill=fill) is None
        fill.assert_not_called()

    @pytest.mark.parametrize(
        "results",
        [[], [DispatchResult(source=Path("/staging/x"), action="skipped", reason="no disk")]],
        ids=["no result", "nothing filed"],
    )
    def test_nothing_is_filled_when_the_dispatch_filed_nothing(self, tmp_path: Path, test_config, results) -> None:
        """A dispatch without a filed destination does not wake the providers."""
        self._wired(tmp_path, test_config)
        fill = MagicMock(name="fill")

        assert fill_after_dispatch(test_config, MagicMock(), results, dry_run=False, fill=fill) is None
        fill.assert_not_called()

    @pytest.mark.parametrize("unset", ["acquire", "indexer"])
    def test_nothing_is_filled_without_its_databases(self, tmp_path: Path, test_config, unset: str) -> None:
        """A configuration with no ``acquire.db`` or no ``library.db`` path returns quietly, as a no-op.

        The refusal is the guard's, not the fail-soft catch's: nothing is logged as a failure.
        """
        self._wired(tmp_path, test_config)
        getattr(test_config, unset).db_path = None
        fill = MagicMock(name="fill")

        with patch("personalscraper.app.jobs.catalogue.log") as log:
            assert (
                fill_after_dispatch(test_config, MagicMock(), [_filed("/d1/Show 1")], dry_run=False, fill=fill) is None
            )
        fill.assert_not_called()
        log.warning.assert_not_called()

    def test_a_failing_fill_never_fails_the_filing(self, tmp_path: Path, test_config) -> None:
        """Whatever the fill raises is logged and swallowed; the result counts one failure, tried again later."""
        self._wired(tmp_path, test_config)
        fill = MagicMock(name="fill", side_effect=RuntimeError("the providers are down"))

        with patch("personalscraper.app.jobs.catalogue.log") as log:
            report = fill_after_dispatch(test_config, MagicMock(), [_filed("/d1/Show 1")], dry_run=False, fill=fill)
        assert report == CatalogueRefreshReport(failed=1)
        fill.assert_called_once()
        log.warning.assert_called_once()

    def test_an_unreachable_index_never_fails_the_filing(self, tmp_path: Path, test_config) -> None:
        """A ``library.db`` that cannot be opened is logged and swallowed as well: the fill is never reached."""
        self._wired(tmp_path, test_config)
        test_config.indexer.db_path = tmp_path / "absent" / "library.db"
        fill = MagicMock(name="fill")

        with patch("personalscraper.app.jobs.catalogue.log") as log:
            report = fill_after_dispatch(test_config, MagicMock(), [_filed("/d1/Show 1")], dry_run=False, fill=fill)
        assert report == CatalogueRefreshReport(failed=1)
        fill.assert_not_called()
        log.warning.assert_called_once()


class TestTheFiledShowIsFoundInEveryStoredSpelling:
    """macFUSE stores a folder NFD, the dispatch names it NFC: the filed show is still the first filled."""

    @pytest.mark.parametrize(
        ("stored", "named"),
        [("NFD", "NFC"), ("NFC", "NFD")],
        ids=["indexed NFD, filed NFC", "indexed NFC, filed NFD"],
    )
    def test_the_filed_show_comes_first_whatever_the_normalisation(
        self, tmp_path: Path, stored: str, named: str
    ) -> None:
        """Six never-seen shows with an accent in their folder, one filed and the last: it takes the single slot."""
        store = CatalogueStore(tmp_path / "acquire.db")
        folders = [f"/d1/Les Misérables {n}" for n in range(1, 7)]
        index = _library(tmp_path / "library.db", [unicodedata.normalize(stored, f) for f in folders])
        tvdb = _Counting()
        try:
            fill_missing_catalogue(
                store,
                index,
                ProviderClients(tvdb=tvdb, tmdb=None),
                now=NOW,
                max_shows=1,
                filed=[unicodedata.normalize(named, folders[-1])],
            )
        finally:
            index.close()
            store.close()
        assert tvdb.asked == ["6"]
