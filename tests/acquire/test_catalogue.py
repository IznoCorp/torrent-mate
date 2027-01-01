"""Tests for the library-wide aired catalogue (migration 026, store, refresh)."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pytest

from personalscraper.acquire import catalogue as catalogue_module
from personalscraper.acquire import store as acquire_store
from personalscraper.acquire.catalogue import (
    CatalogueEpisode,
    CatalogueReadOnlyError,
    CatalogueStore,
    ProviderClients,
    fill_missing_catalogue,
    refresh_catalogue,
)
from personalscraper.acquire.errors import AcquireCorruptError
from personalscraper.api._contracts import ApiError
from personalscraper.api.metadata._base import EpisodeInfo, MediaDetails, SeasonInfo
from personalscraper.api.metadata.tvdb import ProviderTitleUnreadableError
from personalscraper.core.sqlite import SqliteSchemaNewerError, apply_migrations
from tests._store_chains import ACQUIRE_CHAIN, chain_upto
from tests._tvdb_titles import SHOW_IDS, UNREADABLE_ID, scripted_tvdb_client

MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "acquire" / "migrations"
NOW = 1_800_000_000.0
DAY = 86400.0


def _ep(season: int, episode: int, air: str | None = "2020-01-01", title: str | None = None) -> CatalogueEpisode:
    return CatalogueEpisode(season, episode, date.fromisoformat(air) if air else None, title)


@pytest.fixture
def store(tmp_path: Path) -> CatalogueStore:
    """A store over a fresh, fully migrated acquire.db."""
    s = CatalogueStore(tmp_path / "acquire.db")
    yield s
    s.close()


class TestNewerThanTheCode:
    """An ``acquire.db`` migrated past the code is refused by the catalogue's opener."""

    def test_opening_a_newer_store_is_refused_untouched(self, tmp_path: Path) -> None:
        """The first use raises ``SqliteSchemaNewerError``; the store keeps its version and gets no table."""
        db_path = tmp_path / "acquire.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        newer = max(int(sql.name[:3]) for sql in MIGRATIONS_DIR.glob("*.sql")) + 1
        conn.execute(f"PRAGMA user_version = {newer}")
        conn.close()
        catalogue = CatalogueStore(db_path)

        with pytest.raises(SqliteSchemaNewerError):
            catalogue.episodes("tvdb", "1")

        catalogue.close()
        with sqlite3.connect(str(db_path)) as check:
            assert check.execute("PRAGMA user_version").fetchone()[0] == newer
        check.close()


class TestReplaceShow:
    """replace_show writes a show's rows atomically."""

    def test_round_trip(self, store: CatalogueStore) -> None:
        """What is written is read back, ordered by season then episode."""
        store.replace_show("tvdb", "1", "Continuing", [_ep(1, 2, "2020-01-08"), _ep(1, 1, None, "Pilot")], NOW)
        assert store.episodes("tvdb", "1") == [_ep(1, 1, None, "Pilot"), _ep(1, 2, "2020-01-08")]

    def test_never_fetched_reads_none(self, store: CatalogueStore) -> None:
        """A show with no row reads None, distinct from a fetched show with no episodes."""
        assert store.episodes("tvdb", "404") is None
        store.replace_show("tvdb", "404", None, [], NOW)
        assert store.episodes("tvdb", "404") == []

    def test_replaces_previous_rows(self, store: CatalogueStore) -> None:
        """A second write drops the episodes the provider no longer lists."""
        store.replace_show("tvdb", "1", "Continuing", [_ep(1, 1), _ep(1, 2)], NOW)
        store.replace_show("tvdb", "1", "Ended", [_ep(1, 1)], NOW + 1)
        assert store.episodes("tvdb", "1") == [_ep(1, 1)]

    def test_is_atomic(self, store: CatalogueStore) -> None:
        """A failure mid-write leaves the previous rows untouched."""
        store.replace_show("tvdb", "1", "Continuing", [_ep(1, 1)], NOW)
        duplicate = [_ep(1, 1), _ep(1, 1)]  # primary-key violation on the second insert
        with pytest.raises(sqlite3.IntegrityError):
            store.replace_show("tvdb", "1", "Ended", duplicate, NOW + 1)
        assert store.episodes("tvdb", "1") == [_ep(1, 1)]

    def test_providers_do_not_mix(self, store: CatalogueStore) -> None:
        """The same id under two providers is two shows."""
        store.replace_show("tvdb", "1", None, [_ep(1, 1)], NOW)
        store.replace_show("tmdb", "1", None, [_ep(2, 5)], NOW)
        assert store.episodes("tvdb", "1") == [_ep(1, 1)]
        assert store.episodes("tmdb", "1") == [_ep(2, 5)]


class TestDue:
    """due selects what the politeness rule allows to refresh."""

    def test_never_fetched_known_shows_are_due(self, store: CatalogueStore) -> None:
        """A show the index names and the store lacks is due."""
        assert store.due(NOW, known=[("tvdb", "9")]) == [("tvdb", "9")]

    def test_continuing_show_due_after_seven_days_only(self, store: CatalogueStore) -> None:
        """A continuing show is due once older than the window, not before."""
        store.replace_show("tvdb", "1", "Continuing", [], NOW - 6 * DAY)
        store.replace_show("tvdb", "2", "Returning Series", [], NOW - 8 * DAY)
        store.replace_show("tvdb", "3", None, [], NOW - 8 * DAY)  # no status = ignorance, not ended
        assert store.due(NOW) == [("tvdb", "2"), ("tvdb", "3")]

    def test_ended_show_is_read_again_after_thirty_days(self, store: CatalogueStore) -> None:
        """An ended show may come back: it is due once its reading is a month old, not before."""
        store.replace_show("tvdb", "1", "Ended", [_ep(1, 1)], NOW - 31 * DAY)
        store.replace_show("tmdb", "2", "Canceled", [_ep(1, 1)], NOW - 29 * DAY)
        assert store.due(NOW) == [("tvdb", "1")]

    def test_a_run_takes_a_thirtieth_of_the_ended_shows_stalest_first(self, store: CatalogueStore) -> None:
        """Ended shows all due at once are spread over the month, never asked in one run, and never starved."""
        for number in range(61):
            store.replace_show("tvdb", str(number), "Ended", [_ep(1, 1)], NOW - (100 - number) * DAY)
        store.replace_show("tvdb", "running", "Continuing", [_ep(1, 1)], NOW - 8 * DAY)
        assert store.due(NOW) == [("tvdb", "0"), ("tvdb", "1"), ("tvdb", "2"), ("tvdb", "running")]

    def test_ended_show_stored_with_no_episode_stays_due(self, store: CatalogueStore) -> None:
        """An empty answer for an ended show is doubt, not closure: it is retried after the period."""
        store.replace_show("tvdb", "1", "Ended", [], NOW - 8 * DAY)
        store.replace_show("tvdb", "2", "Ended", [], NOW - DAY)
        assert store.due(NOW) == [("tvdb", "1")]

    def test_a_failed_show_waits_the_period_and_comes_after_the_healthy_ones(self, store: CatalogueStore) -> None:
        """A failed attempt is recorded: no retry before the period, then last in the queue."""
        store.record_failure("tvdb", "bad", NOW - 8 * DAY)  # attempted long ago: due again
        store.record_failure("tvdb", "fresh", NOW - DAY)  # attempted yesterday: backed off
        store.replace_show("tvdb", "old", "Continuing", [_ep(1, 1)], NOW - 30 * DAY)
        known = [("tvdb", "bad"), ("tvdb", "fresh"), ("tvdb", "new")]
        assert store.due(NOW, known=known) == [("tvdb", "new"), ("tvdb", "old"), ("tvdb", "bad")]

    def test_a_failed_show_is_never_read_as_fetched(self, store: CatalogueStore) -> None:
        """Recording a failure does not make the show « fetched with no episode »."""
        store.record_failure("tvdb", "bad", NOW)
        assert store.episodes("tvdb", "bad") is None

    def test_a_failure_keeps_the_previous_rows(self, store: CatalogueStore) -> None:
        """A failure on a catalogued show leaves its rows readable."""
        store.replace_show("tvdb", "1", "Continuing", [_ep(1, 1)], NOW - 30 * DAY)
        store.record_failure("tvdb", "1", NOW)
        assert store.episodes("tvdb", "1") == [_ep(1, 1)]

    def test_oldest_first_and_never_fetched_first(self, store: CatalogueStore) -> None:
        """The order is: never fetched, then the stalest."""
        store.replace_show("tvdb", "1", "Continuing", [], NOW - 10 * DAY)
        store.replace_show("tvdb", "2", "Continuing", [], NOW - 30 * DAY)
        assert store.due(NOW, known=[("tvdb", "9")]) == [("tvdb", "9"), ("tvdb", "2"), ("tvdb", "1")]


@dataclass
class FakeClient:
    """A provider client answering from a script; raises for ids in ``fail``."""

    shows: dict[str, tuple[str | None, dict[int, list[tuple[int, str, str]]]]]
    fail: set[str] = field(default_factory=set)
    fail_season: dict[str, int] = field(default_factory=dict)
    calls: list[str] = field(default_factory=list)

    def get_tv(self, provider_id: int | str) -> MediaDetails:
        """Answer the scripted show, or fail for ids in ``fail``."""
        pid = str(provider_id)
        self.calls.append(pid)
        if pid in self.fail:
            raise ApiError("TVDB", 500, message="boom")
        status, seasons = self.shows[pid]
        return MediaDetails(
            provider="tvdb",
            provider_id=pid,
            title="t",
            series_status=status,
            seasons=[SeasonInfo(season_number=n, episode_count=len(e)) for n, e in sorted(seasons.items())],
        )

    def get_episodes(self, series_id: str | int, season: int) -> list[EpisodeInfo]:
        """Answer the scripted episodes of one season."""
        _, seasons = self.shows[str(series_id)]
        if self.fail_season.get(str(series_id)) == season:
            raise ApiError("TVDB", 500, message="boom")
        return [EpisodeInfo(episode_number=n, title=t, air_date=d, season_number=season) for n, t, d in seasons[season]]


def _index(rows: list[tuple[str | None, dict[str, str]]]) -> sqlite3.Connection:
    """An in-memory index with the media_item columns the refresh reads."""
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE media_item (id INTEGER PRIMARY KEY, kind TEXT, canonical_provider TEXT, external_ids_json TEXT)"
    )
    for canonical, ids in rows:
        conn.execute(
            "INSERT INTO media_item (kind, canonical_provider, external_ids_json) VALUES ('show', ?, ?)",
            (canonical, json.dumps({p: {"series_id": i, "episode_id": None} for p, i in ids.items()})),
        )
    conn.execute(
        "INSERT INTO media_item (kind, canonical_provider, external_ids_json) "
        "VALUES ('movie', 'tmdb', '{\"tmdb\": {\"series_id\": \"5\"}}')"
    )
    return conn


class TestRefresh:
    """refresh_catalogue drives the providers, bounded and fail-soft."""

    def test_writes_each_show_with_specials_and_status(self, store: CatalogueStore) -> None:
        """Episodes of every season, specials included, land with the provider status."""
        tvdb = FakeClient(
            {"10": ("Continuing", {0: [(1, "Special", "2019-01-01")], 1: [(1, "Pilot", "2020-01-01"), (2, "Two", "")]})}
        )
        report = refresh_catalogue(
            store, _index([("tvdb", {"tvdb": "10"})]), ProviderClients(tvdb=tvdb, tmdb=None), now=NOW, max_shows=10
        )
        assert report.refreshed == 1 and report.failed == 0
        assert store.episodes("tvdb", "10") == [
            _ep(0, 1, "2019-01-01", "Special"),
            _ep(1, 1, "2020-01-01", "Pilot"),
            _ep(1, 2, None, "Two"),
        ]

    def test_movies_are_ignored_and_canonical_provider_wins(self, store: CatalogueStore) -> None:
        """Only shows are read; the canonical provider's id is the key, tvdb then tmdb otherwise."""
        tvdb = FakeClient(
            {"10": ("Ended", {1: [(1, "a", "2020-01-01")]}), "11": ("Ended", {1: [(1, "a", "2020-01-01")]})}
        )
        tmdb = FakeClient(
            {"20": ("Ended", {1: [(1, "a", "2020-01-01")]}), "21": ("Ended", {1: [(1, "a", "2020-01-01")]})}
        )
        index = _index(
            [
                ("tmdb", {"tvdb": "10", "tmdb": "20"}),  # canonical tmdb
                (None, {"tvdb": "11", "tmdb": "21"}),  # no canonical: tvdb first
                (None, {"tmdb": "21"}),  # duplicate of nothing already stored under tmdb 21? distinct provider key
            ]
        )
        report = refresh_catalogue(store, index, ProviderClients(tvdb=tvdb, tmdb=tmdb), now=NOW, max_shows=10)
        assert report.refreshed == 3
        assert store.episodes("tmdb", "20") is not None
        assert store.episodes("tvdb", "11") is not None
        assert store.episodes("tmdb", "21") is not None
        assert store.episodes("tvdb", "10") is None
        assert tmdb.calls == ["20", "21"] and tvdb.calls == ["11"]

    def test_max_bounds_the_run(self, store: CatalogueStore) -> None:
        """No more than max_shows providers are polled; the rest is reported."""
        shows = {str(i): ("Continuing", {1: [(1, "a", "2020-01-01")]}) for i in range(5)}
        tvdb = FakeClient(shows)
        index = _index([("tvdb", {"tvdb": str(i)}) for i in range(5)])
        report = refresh_catalogue(store, index, ProviderClients(tvdb=tvdb, tmdb=None), now=NOW, max_shows=2)
        assert len(tvdb.calls) == 2
        assert report.refreshed == 2 and report.remaining == 3

    def test_a_provider_failure_keeps_previous_rows_and_continues(self, store: CatalogueStore) -> None:
        """The failing show keeps what it had; the next show is still refreshed."""
        store.replace_show("tvdb", "1", "Continuing", [_ep(1, 1, "2020-01-01", "kept")], NOW - 30 * DAY)
        tvdb = FakeClient(
            {"1": ("Continuing", {}), "2": ("Continuing", {1: [(1, "new", "2020-01-01")]})},
            fail={"1"},
        )
        index = _index([("tvdb", {"tvdb": "1"}), ("tvdb", {"tvdb": "2"})])
        report = refresh_catalogue(store, index, ProviderClients(tvdb=tvdb, tmdb=None), now=NOW, max_shows=10)
        assert report.failed == 1 and report.refreshed == 1
        assert store.episodes("tvdb", "1") == [_ep(1, 1, "2020-01-01", "kept")]
        assert store.episodes("tvdb", "2") == [_ep(1, 1, "2020-01-01", "new")]

    def test_a_missing_client_is_skipped_not_failed(self, store: CatalogueStore) -> None:
        """A show whose provider has no client is reported skipped and never stored."""
        report = refresh_catalogue(
            store, _index([("tmdb", {"tmdb": "20"})]), ProviderClients(tvdb=None, tmdb=None), now=NOW, max_shows=10
        )
        assert report.skipped == 1 and report.refreshed == 0
        assert store.episodes("tmdb", "20") is None

    def test_fresh_and_ended_shows_are_not_polled(self, store: CatalogueStore) -> None:
        """The politeness rule is applied: nothing due, nothing polled."""
        store.replace_show("tvdb", "1", "Continuing", [], NOW - DAY)
        store.replace_show("tvdb", "2", "Ended", [_ep(1, 1)], NOW - 29 * DAY)
        tvdb = FakeClient({})
        index = _index([("tvdb", {"tvdb": "1"}), ("tvdb", {"tvdb": "2"})])
        report = refresh_catalogue(store, index, ProviderClients(tvdb=tvdb, tmdb=None), now=NOW, max_shows=10)
        assert tvdb.calls == [] and report.refreshed == 0

    def test_a_failure_on_a_later_season_keeps_every_previous_row(self, store: CatalogueStore) -> None:
        """Season 1 answers, season 2 fails: nothing of the new answer is written, the run goes on."""
        store.replace_show("tvdb", "1", "Continuing", [_ep(1, 1, "2020-01-01", "kept")], NOW - 30 * DAY)
        tvdb = FakeClient(
            {
                "1": ("Continuing", {1: [(1, "new", "2020-01-01")], 2: [(1, "new2", "2021-01-01")]}),
                "2": ("Continuing", {1: [(1, "ok", "2020-01-01")]}),
            },
            fail_season={"1": 2},
        )
        index = _index([("tvdb", {"tvdb": "1"}), ("tvdb", {"tvdb": "2"})])
        report = refresh_catalogue(store, index, ProviderClients(tvdb=tvdb, tmdb=None), now=NOW, max_shows=10)
        assert report.failed == 1 and report.refreshed == 1
        assert store.episodes("tvdb", "1") == [_ep(1, 1, "2020-01-01", "kept")]
        assert store.episodes("tvdb", "2") == [_ep(1, 1, "2020-01-01", "ok")]

    def test_a_show_failing_every_run_does_not_starve_the_others(self, store: CatalogueStore) -> None:
        """With --max 1, the permanently failing show is attempted once, then the next show gets the slot."""
        tvdb = FakeClient(
            {"bad": ("Continuing", {}), "good": ("Continuing", {1: [(1, "a", "2020-01-01")]})}, fail={"bad"}
        )
        clients = ProviderClients(tvdb=tvdb, tmdb=None)
        index = _index([("tvdb", {"tvdb": "bad"}), ("tvdb", {"tvdb": "good"})])
        first = refresh_catalogue(store, index, clients, now=NOW, max_shows=1)
        second = refresh_catalogue(store, index, clients, now=NOW + 60, max_shows=1)
        assert (first.failed, first.refreshed) == (1, 0)
        assert (second.failed, second.refreshed) == (0, 1)
        assert store.episodes("tvdb", "good") is not None
        assert store.episodes("tvdb", "bad") is None

    @pytest.mark.parametrize(
        "error",
        [sqlite3.OperationalError("database is locked"), sqlite3.DatabaseError("database disk image is malformed")],
        ids=["locked", "malformed"],
    )
    def test_a_store_write_error_ends_the_run_and_is_not_a_provider_failure(
        self, store: CatalogueStore, monkeypatch: pytest.MonkeyPatch, error: sqlite3.Error
    ) -> None:
        """A store error the show data does not cause is the store fault: the run raises it, the show stays due."""
        tvdb = FakeClient({"1": ("Continuing", {1: [(1, "a", "2020-01-01")]})})

        def broken(*_args: object, **_kwargs: object) -> None:
            raise error

        monkeypatch.setattr(store, "replace_show", broken)
        with pytest.raises(type(error)):
            refresh_catalogue(
                store, _index([("tvdb", {"tvdb": "1"})]), ProviderClients(tvdb=tvdb, tmdb=None), now=NOW, max_shows=10
            )
        assert store.due(NOW + 60, known=[("tvdb", "1")]) == [("tvdb", "1")]

    def test_a_show_whose_own_data_breaks_a_store_constraint_is_that_shows_failure(
        self, store: CatalogueStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An IntegrityError comes from one show's data: it is recorded as that show's failure and the run goes on.

        Were it to end the run, the show (never stored, so first in ``due``) would end every later run on itself
        and starve the catalogue of every other show.
        """
        ok = ("Continuing", {1: [(1, "a", "2020-01-01")]})
        tvdb = FakeClient({"bad": ok, "good1": ok, "good2": ok})
        real = store.replace_show

        def replace(provider: str, provider_id: str, *args: object, **kwargs: object) -> None:
            if provider_id == "bad":
                raise sqlite3.IntegrityError("UNIQUE constraint failed: catalogue_episode")
            real(provider, provider_id, *args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(store, "replace_show", replace)
        index = _index([("tvdb", {"tvdb": "bad"}), ("tvdb", {"tvdb": "good1"}), ("tvdb", {"tvdb": "good2"})])

        report = refresh_catalogue(store, index, ProviderClients(tvdb=tvdb, tmdb=None), now=NOW, max_shows=10)

        assert (report.failed, report.refreshed) == (1, 2)
        assert store.episodes("tvdb", "bad") is None
        assert ("tvdb", "bad") not in store.due(NOW + 60, known=[("tvdb", "bad")])  # it waits its period
        assert ("tvdb", "bad") in store.due(NOW + 8 * DAY, known=[("tvdb", "bad")])  # and is retried after it


class TestOpen:
    """The store opens ``acquire.db`` the way the acquire store does."""

    def test_a_corrupt_database_raises_the_acquire_error(self, tmp_path: Path) -> None:
        """A malformed file surfaces as AcquireCorruptError, as through the acquire store."""
        path = tmp_path / "acquire.db"
        path.write_bytes(b"this is not a sqlite database" * 100)
        with pytest.raises(AcquireCorruptError):
            CatalogueStore(path).episodes("tvdb", "1")

    def test_a_quarantined_database_raises_and_no_fresh_one_is_created(self, tmp_path: Path) -> None:
        """A quarantine file beside acquire.db: the catalogue's open raises and creates nothing (row 696)."""
        path = tmp_path / "acquire.db"
        (tmp_path / "acquire.db.corrupt-1700000000").write_bytes(b"the corrupt store, moved aside")
        with pytest.raises(AcquireCorruptError):
            CatalogueStore(path).episodes("tvdb", "1")
        assert not path.exists()

    @pytest.mark.skipif(os.geteuid() == 0, reason="root reads every directory")
    def test_a_folder_that_cannot_be_listed_raises_and_no_fresh_one_is_created(self, tmp_path: Path) -> None:
        """The folder of acquire.db cannot be listed: the catalogue's open raises, creates nothing (row 696, a1 #1)."""
        folder = tmp_path / "data"
        folder.mkdir()
        path = folder / "acquire.db"
        (folder / "acquire.db.corrupt-1700000000").write_bytes(b"the corrupt store, moved aside")
        folder.chmod(0o300)
        try:
            with pytest.raises(AcquireCorruptError, match="cannot be listed"):
                CatalogueStore(path).episodes("tvdb", "1")
        finally:
            folder.chmod(0o700)
        assert not path.exists()

    def test_the_opener_is_the_acquire_stores(self) -> None:
        """One opening of acquire.db for every store over it: one lock, one check, one quarantine refusal."""
        assert catalogue_module.open_acquire_db is acquire_store.open_acquire_db

    def test_a_show_without_client_does_not_consume_a_max_slot(self, store: CatalogueStore) -> None:
        """An unconfigured provider makes no call, so it cannot starve the registered one under --max 1."""
        tvdb = FakeClient({"1": ("Continuing", {1: [(1, "a", "2020-01-01")]})})
        index = _index([("tmdb", {"tmdb": "20"}), ("tvdb", {"tvdb": "1"})])
        report = refresh_catalogue(store, index, ProviderClients(tvdb=tvdb, tmdb=None), now=NOW, max_shows=1)
        assert (report.skipped, report.refreshed, report.remaining) == (1, 1, 0)
        assert store.episodes("tvdb", "1") is not None


class TestReadOnly:
    """A read-only store reads ``acquire.db`` as it finds it and never creates, migrates or writes it."""

    def test_an_absent_database_reads_as_an_empty_catalogue_and_stays_absent(self, tmp_path: Path) -> None:
        """No file: every show reads « never fetched », and nothing is left behind, not even a lock."""
        path = tmp_path / "data" / "acquire.db"
        reader = CatalogueStore.read_only(path)
        assert reader.episodes("tvdb", "1") is None
        reader.close()
        assert not path.parent.exists()

    def test_a_file_that_appears_later_is_read(self, tmp_path: Path) -> None:
        """Absence is not cached: the pipeline creating ``acquire.db`` after a first read is seen by the next."""
        path = tmp_path / "acquire.db"
        reader = CatalogueStore.read_only(path)
        assert reader.episodes("tvdb", "1") is None
        writer = CatalogueStore(path)
        writer.replace_show("tvdb", "1", "Continuing", [_ep(1, 1)], NOW)
        writer.close()
        assert reader.episodes("tvdb", "1") == [_ep(1, 1)]
        reader.close()

    def test_a_database_without_the_catalogue_tables_reads_empty_and_is_not_migrated(self, tmp_path: Path) -> None:
        """A store older than the catalogue (025, below the baseline) has none: read as empty, left at its version."""
        old = chain_upto(ACQUIRE_CHAIN, 25, tmp_path / "m025")
        path = tmp_path / "acquire.db"
        conn = sqlite3.connect(path)
        apply_migrations(conn, old)
        conn.close()
        reader = CatalogueStore.read_only(path)
        assert reader.episodes("tvdb", "1") is None
        reader.close()
        conn = sqlite3.connect(path)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        conn.close()
        assert "catalogue_show" not in tables

    def test_the_writers_refuse_with_a_typed_error(self, tmp_path: Path) -> None:
        """A write path through a read-only store is refused and creates nothing."""
        path = tmp_path / "acquire.db"
        reader = CatalogueStore.read_only(path)
        with pytest.raises(CatalogueReadOnlyError):
            reader.replace_show("tvdb", "1", None, [], NOW)
        with pytest.raises(CatalogueReadOnlyError):
            reader.record_failure("tvdb", "1", NOW)
        with pytest.raises(CatalogueReadOnlyError):
            reader.due(NOW)
        assert not path.exists()

    def test_a_populated_wal_store_reads_through_the_read_only_store(self, tmp_path: Path) -> None:
        """A store the writable path built (WAL) reads once closed; a never-fetched show still reads None."""
        path = tmp_path / "acquire.db"
        writer = CatalogueStore(path)
        writer.replace_show("tvdb", "1", "Continuing", [_ep(1, 1), _ep(1, 2)], NOW)
        writer.close()
        reader = CatalogueStore.read_only(path)
        assert reader.episodes("tvdb", "1") == [_ep(1, 1), _ep(1, 2)]
        assert reader.episodes("tvdb", "never") is None
        reader.close()

    def test_a_connection_opened_in_one_thread_reads_in_another(self, tmp_path: Path) -> None:
        """The web serves routes from a thread pool: the cached read connection is not thread-bound."""
        path = tmp_path / "acquire.db"
        writer = CatalogueStore(path)
        writer.replace_show("tvdb", "1", "Continuing", [_ep(1, 1)], NOW)
        writer.close()
        reader = CatalogueStore.read_only(path)
        assert reader.episodes("tvdb", "1") == [_ep(1, 1)]
        outcome: list[object] = []

        def read_again() -> None:
            try:
                outcome.append(reader.episodes("tvdb", "1"))
            except Exception as exc:  # noqa: BLE001 - the assertion below reports it
                outcome.append(exc)

        thread = threading.Thread(target=read_again)
        thread.start()
        thread.join()
        reader.close()
        assert outcome == [[_ep(1, 1)]]

    def test_a_malformed_file_raises_the_acquire_error_and_is_left_untouched(self, tmp_path: Path) -> None:
        """Read-only reports corruption as the writable path does, but never quarantines nor rewrites the file."""
        path = tmp_path / "acquire.db"
        garbage = b"this is not a sqlite database" * 100
        path.write_bytes(garbage)
        reader = CatalogueStore.read_only(path)
        with pytest.raises(AcquireCorruptError):
            reader.episodes("tvdb", "1")
        reader.close()
        assert path.read_bytes() == garbage
        assert [p.name for p in tmp_path.iterdir()] == ["acquire.db"]


class TestAnUnreadableTitleNeverStopsTheCatalogue:
    """The catalogue reads a show's status and seasons, never its title: it asks TVDB in the ``AS_SERVED`` mode.

    The client is a real ``TVDBClient`` over a scripted transport; the middle show's title is served corrupted
    with no clean translation, which the strict getters refuse.
    """

    def _library(self) -> sqlite3.Connection:
        """Three library shows, keyed by their TVDB ids."""
        return _index([("tvdb", {"tvdb": str(show)}) for show in SHOW_IDS])

    def test_a_refresh_over_three_shows_one_unreadable_completes_all_three(self, store: CatalogueStore) -> None:
        """Three refreshed, none failed, each show's episodes stored.

        # mutant: the ``AS_SERVED`` mode dropped around ``get_tv`` in ``_fetch_show`` (the show fails, 2 refreshed).
        """
        clients = ProviderClients(tvdb=scripted_tvdb_client(), tmdb=None)

        report = refresh_catalogue(store, self._library(), clients, now=NOW, max_shows=10)

        assert (report.refreshed, report.failed) == (3, 0)
        for show in SHOW_IDS:
            assert store.episodes("tvdb", str(show)) == [_ep(1, 1, "2020-01-06", "Pilot")]

    def test_the_filing_fill_completes_all_three(self, store: CatalogueStore) -> None:
        """The filing's fill shares the read: the unreadable show is stored too. # mutant: as above."""
        clients = ProviderClients(tvdb=scripted_tvdb_client(), tmdb=None)

        report = fill_missing_catalogue(store, self._library(), clients, now=NOW, max_shows=10)

        assert (report.refreshed, report.failed) == (3, 0)
        assert store.episodes("tvdb", str(UNREADABLE_ID)) == [_ep(1, 1, "2020-01-06", "Pilot")]

    def test_the_mode_ends_with_the_read_and_the_getter_stays_strict(self, store: CatalogueStore) -> None:
        """After the refresh, the same client asked outside a reader refuses the show with its reason.

        # mutant: the mode not restored after its block, or ``AS_SERVED`` made the default (no refusal).
        """
        client = scripted_tvdb_client()
        refresh_catalogue(store, self._library(), ProviderClients(tvdb=client, tmdb=None), now=NOW, max_shows=10)

        with pytest.raises(ProviderTitleUnreadableError, match=f"series/{UNREADABLE_ID}"):
            client.get_tv(UNREADABLE_ID)


def test_a_kept_reading_waits_and_leaves_the_next_run_to_another_show(store: CatalogueStore) -> None:
    """An ended show whose answer is refused is not asked again the next day, ahead of every other."""
    store.replace_show("tvdb", "1", "Ended", [_ep(1, 1, "2020-01-01")], NOW - 100 * DAY)
    store.replace_show("tvdb", "2", "Ended", [_ep(1, 1, "2020-01-01")], NOW - 90 * DAY)
    tvdb = FakeClient({"1": ("Ended", {}), "2": ("Ended", {1: [(1, "ok", "2020-01-01")]})})
    index = _index([("tvdb", {"tvdb": "1"}), ("tvdb", {"tvdb": "2"})])

    for day in (0, 1):
        refresh_catalogue(store, index, ProviderClients(tvdb=tvdb, tmdb=None), now=NOW + day * DAY, max_shows=10)

    assert tvdb.calls == ["1", "2"]
    assert store.fetched_at("tvdb", "1") == NOW - 100 * DAY
    assert store.due(NOW + 7 * DAY) == [("tvdb", "1")]
