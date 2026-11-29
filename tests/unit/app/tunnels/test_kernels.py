"""Tests for the engine's rung kernels — each rung run by the engine's step on one medium (K4b P7).

Each kernel is checked on a staging under ``tmp_path``: the engine's one-medium step is run for
real where it needs no network, no torrent daemon and no provider (sort, clean, cleanup, verify),
and faked at its module where it does (ingest, scrape, enforce, trailers, dispatch). A step that
ran and did not pass raises :class:`RungRefused`, which the rung runner blocks ``step_error`` on.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from personalscraper.app.tunnels.kernels import EngineKernels, RungRefused, open_engine_kernels
from personalscraper.app.tunnels.model import FiledRelease, FilingUnit, ReleasePrecedence, Rung, Tunnel, TunnelId
from personalscraper.app.tunnels.steps import RungSuperseded
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.dispatch._types import DispatchResult
from personalscraper.ingest.outcome import DeferralReason, IngestOutcome, OutcomeKind
from personalscraper.models import StepReport
from personalscraper.scraper.scraper import ScrapeResult
from personalscraper.verify.verifier import VerifyResult
from tests.fixtures.config import CANONICAL_STAGING_DIRS

#: The tunnel's own torrent.
_HASH = "a" * 40


@pytest.fixture
def config(tmp_path: Path) -> Config:
    """A config whose staging is under ``tmp_path``.

    Args:
        tmp_path: The test's directory.

    Returns:
        The config.
    """
    return Config.model_validate(
        {
            "paths": {
                "torrent_complete_dir": str(tmp_path / "torrents"),
                "staging_dir": str(tmp_path / "staging"),
                "data_dir": str(tmp_path / ".data"),
            },
            "disks": [{"id": "disk_a", "path": str(tmp_path / "disk_a"), "categories": ["movies"]}],
            "staging_dirs": [s.model_dump() for s in CANONICAL_STAGING_DIRS],
        }
    )


def _kernels(config: Config, client: object | None = None) -> EngineKernels:
    """The engine's kernels over *config*, a mock registry and no acquire lobe.

    Args:
        config: The test's config.
        client: The torrent client, if any.

    Returns:
        The kernels.
    """
    return EngineKernels(
        config=config,
        settings=Settings(),
        event_bus=EventBus(),
        registry=MagicMock(),
        torrent_client=client,  # type: ignore[arg-type]  # a fake listing completed torrents
        acquire=None,
    )


def _tunnel(info_hash: str | None = _HASH) -> Tunnel:
    """A tunnel on its own release.

    Args:
        info_hash: Its torrent; ``None`` for a folder dropped by hand.

    Returns:
        The tunnel.
    """
    return Tunnel(id=TunnelId("tunnel-1"), created_at=900, updated_at=900, info_hash=info_hash)


def _folder(config: Config, category: str, name: str) -> Path:
    """Stage one folder holding a video.

    Args:
        config: The test's config.
        category: Its category folder.
        name: Its name.

    Returns:
        The folder.
    """
    folder = config.paths.staging_dir / category / name
    folder.mkdir(parents=True)
    (folder / f"{name}.mkv").write_bytes(b"\x00" * 1024)
    return folder


def _client(*hashes: str) -> MagicMock:
    """A torrent client whose completed torrents carry *hashes*.

    Args:
        *hashes: The completed torrents' hashes.

    Returns:
        The client.
    """
    client = MagicMock()
    client.get_completed.return_value = [
        SimpleNamespace(hash=h, name=f"release-{h[:4]}", category=None) for h in hashes
    ]
    return client


def test_every_rung_but_plex_has_a_kernel(config: Config) -> None:
    """The engine runs every rung but Plex's, which P14 brings."""
    assert set(_kernels(config).by_rung()) == set(Rung) - {Rung.PLEX}


# ---------------------------------------------------------------------------
# ingest
# ---------------------------------------------------------------------------


def test_a_folder_dropped_by_hand_passes_the_ingest(config: Config) -> None:
    """No torrent: the folder is the medium already."""
    assert _kernels(config).ingest(_tunnel(info_hash=None), None) is None


def test_the_ingest_is_refused_without_a_torrent_client(config: Config) -> None:
    """A tunnel's torrent cannot be ingested with no client configured."""
    with pytest.raises(RungRefused, match="no torrent client"):
        _kernels(config).ingest(_tunnel(), None)


def test_the_ingest_is_refused_when_the_torrent_is_not_completed(config: Config) -> None:
    """The tunnel's torrent missing from the client's completed ones refuses the ingest."""
    with pytest.raises(RungRefused, match="not completed"):
        _kernels(config, _client("b" * 40)).ingest(_tunnel(), None)


def test_the_ingest_runs_on_the_tunnels_own_torrent(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """Of the completed torrents, the tunnel's alone is ingested; the kernel returns where it landed."""
    landed = config.paths.staging_dir / "097-TEMP" / "release-aaaa"
    ingested: list[str] = []

    def _ingest_one(torrent: Any, ctx: Any) -> IngestOutcome:
        ingested.append(torrent.hash)
        return IngestOutcome(OutcomeKind.TRANSFERRED, dest=landed, action="copied")

    monkeypatch.setattr("personalscraper.ingest.ingest.ingest_one", _ingest_one)

    assert _kernels(config, _client("b" * 40, _HASH)).ingest(_tunnel(), None) == landed
    assert ingested == [_HASH]


def test_a_deferred_ingest_is_refused_with_its_cause(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A deferral is not a pass: the refusal names its cause."""
    deferred = IngestOutcome(OutcomeKind.DEFERRED, reason=DeferralReason.INSUFFICIENT_SPACE)
    monkeypatch.setattr("personalscraper.ingest.ingest.ingest_one", lambda torrent, ctx: deferred)

    with pytest.raises(RungRefused, match="insufficient_space"):
        _kernels(config, _client(_HASH)).ingest(_tunnel(), None)


def test_a_torrent_ingested_before_the_interruption_keeps_its_medium(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An execution resumed on the ingest finds its torrent ingested: the medium stays where it was."""
    skipped = IngestOutcome(OutcomeKind.SKIPPED, reason="already_ingested")
    monkeypatch.setattr("personalscraper.ingest.ingest.ingest_one", lambda torrent, ctx: skipped)
    medium = _folder(config, "097-TEMP", "release-aaaa")

    assert _kernels(config, _client(_HASH)).ingest(_tunnel(), medium) is None


# ---------------------------------------------------------------------------
# sort, clean, cleanup — the engine's steps run for real
# ---------------------------------------------------------------------------


def test_the_sort_files_the_ingested_medium_under_its_category(config: Config) -> None:
    """The medium leaves the ingest directory for its category's folder."""
    medium = _folder(config, "097-TEMP", "Inception.2010.1080p.BluRay.x264")

    sorted_to = _kernels(config).sort(_tunnel(), medium)

    assert sorted_to is not None
    assert sorted_to.parent == config.paths.staging_dir / "001-MOVIES"
    assert sorted_to.is_dir()
    assert not medium.exists()


def test_a_medium_already_in_its_category_passes_the_sort(config: Config) -> None:
    """A folder dropped in its category by hand is not sorted again."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")

    assert _kernels(config).sort(_tunnel(), medium) is None
    assert medium.is_dir()


def test_the_sort_is_refused_on_a_medium_it_cannot_place(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A sort that does not move the medium refuses the rung."""
    medium = _folder(config, "097-TEMP", "Inception.2010.1080p.BluRay.x264")
    failed = MagicMock(status="error", message="disk read failed", source=medium)
    monkeypatch.setattr("personalscraper.sorter.run.sort_one", lambda *args, **kwargs: failed)

    with pytest.raises(RungRefused, match="sort error: disk read failed"):
        _kernels(config).sort(_tunnel(), medium)


def test_the_clean_keeps_a_clean_named_medium_where_it_is(config: Config) -> None:
    """A folder with a clean name and nothing to extract is left where it is."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")

    assert _kernels(config).clean(_tunnel(), medium) == medium


def test_the_cleanup_removes_the_empty_directories_under_the_medium(config: Config) -> None:
    """The empty directories under the medium go; the medium stays."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    (medium / "Sample").mkdir()

    assert _kernels(config).cleanup(_tunnel(), medium) is None
    assert not (medium / "Sample").exists()
    assert medium.is_dir()


def test_a_rung_past_the_ingest_is_refused_with_no_medium(config: Config) -> None:
    """A tunnel with no medium in the staging cannot climb past the ingest."""
    with pytest.raises(RungRefused, match="no medium"):
        _kernels(config).clean(_tunnel(), None)


# ---------------------------------------------------------------------------
# scrape
# ---------------------------------------------------------------------------


@contextmanager
def _scrape_context(*args: object, **kwargs: object) -> Iterator[MagicMock]:
    """Stand in for ``open_scrape_context``: no store, no provider.

    Args:
        *args: Ignored.
        **kwargs: Ignored.

    Yields:
        A scrape context.
    """
    yield MagicMock()


def _scraped(monkeypatch: pytest.MonkeyPatch, result: ScrapeResult) -> None:
    """Make the scrape kernel's step return *result*.

    Args:
        monkeypatch: The test's monkeypatch.
        result: What ``scrape_item`` returns.
    """
    monkeypatch.setattr("personalscraper.scraper.run.open_scrape_context", _scrape_context)
    monkeypatch.setattr("personalscraper.scraper.run.scrape_item", lambda path, ctx: result)


def test_the_scrape_returns_the_renamed_medium(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A scrape that renamed the folder hands the next rungs its new path."""
    medium = _folder(config, "001-MOVIES", "Inception 2010")
    renamed = medium.with_name("Inception (2010)")
    _scraped(monkeypatch, ScrapeResult(media_path=renamed, media_type="movie", action="scraped"))

    assert _kernels(config).scrape(_tunnel(), medium) == renamed


def test_a_failed_scrape_is_refused(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A scrape error refuses the rung with the error."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    _scraped(monkeypatch, ScrapeResult(media_path=medium, media_type="movie", action="error", error="TMDB down"))

    with pytest.raises(RungRefused, match="TMDB down"):
        _kernels(config).scrape(_tunnel(), medium)


def test_a_scrape_awaiting_a_decision_is_refused(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A medium whose identity a decision must settle does not climb past the scrape."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    awaiting = ScrapeResult(
        media_path=medium, media_type="movie", action="queued_for_decision", decision_trigger="ambiguous"
    )
    _scraped(monkeypatch, awaiting)

    with pytest.raises(RungRefused, match="awaits a decision: ambiguous"):
        _kernels(config).scrape(_tunnel(), medium)


# ---------------------------------------------------------------------------
# enforce, verify, trailers
# ---------------------------------------------------------------------------


def test_the_enforce_runs_on_the_medium_alone(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """The enforce is handed the medium as its one item."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    items: list[Path | None] = []

    def _run_enforce(settings: Settings, cfg: Config, *, event_bus: EventBus, item: Path | None) -> StepReport:
        items.append(item)
        return StepReport(name="enforce")

    monkeypatch.setattr("personalscraper.enforce.run.run_enforce", _run_enforce)

    assert _kernels(config).enforce(_tunnel(), medium) is None
    assert items == [medium]


def test_a_failed_enforce_is_refused(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """An enforce that failed on the medium refuses the rung."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    failed = StepReport(name="enforce", error_count=1, warnings=["rename refused"])
    monkeypatch.setattr("personalscraper.enforce.run.run_enforce", lambda *args, **kwargs: failed)

    with pytest.raises(RungRefused, match="rename refused"):
        _kernels(config).enforce(_tunnel(), medium)


def test_a_blocked_medium_is_refused_at_the_verify(config: Config) -> None:
    """An unscraped movie (no NFO) does not verify: the rung is refused with its errors."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")

    with pytest.raises(RungRefused, match="verify blocked"):
        _kernels(config).verify(_tunnel(), medium)


def test_the_trailers_step_is_restricted_to_the_medium(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """The trailers step is handed the medium alone, as the one item it keeps."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    handed: list[list[Any]] = []

    def _run_trailers(cfg: Config, staging_dir: Path, verified: list[Any], **kwargs: object) -> StepReport:
        handed.append(verified)
        return StepReport(name="trailers")

    monkeypatch.setattr("personalscraper.trailers.step.run_trailers", _run_trailers)

    assert _kernels(config).trailers(_tunnel(), medium) is None
    assert [(item.path, item.status) for item in handed[0]] == [(medium, "success")]


# ---------------------------------------------------------------------------
# dispatch
# ---------------------------------------------------------------------------


class _Dispatched:
    """What the dispatch kernel's fakes saw."""

    def __init__(self) -> None:
        """Start empty."""
        self.verified_fix: list[bool] = []
        self.disk_lock: list[bool] = []
        self.maintained: list[list[DispatchResult]] = []


def _dispatching(
    monkeypatch: pytest.MonkeyPatch, medium: Path, *, status: str = "valid", action: str = "moved"
) -> _Dispatched:
    """Fake the verify, the dispatch and the post-dispatch maintenance the dispatch kernel runs.

    Args:
        monkeypatch: The test's monkeypatch.
        medium: The medium.
        status: The verify status at dispatch.
        action: The dispatch's action.

    Returns:
        What the fakes saw.
    """
    seen = _Dispatched()

    def _verify_one(path: Path, settings: Settings, cfg: Config, *, fix: bool, event_bus: EventBus) -> VerifyResult:
        seen.verified_fix.append(fix)
        return VerifyResult(media_path=path, media_type="movie", category="movies", status=status)

    def _dispatch_one(verified: VerifyResult, *args: object, disk_lock: bool, **kwargs: object) -> DispatchResult:
        seen.disk_lock.append(disk_lock)
        return DispatchResult(source=verified.media_path, action=action, disk="disk_a", reason="disk full")

    def _maintain(cfg: Config, results: list[DispatchResult], **kwargs: object) -> None:
        seen.maintained.append(results)

    monkeypatch.setattr("personalscraper.verify.run.verify_one", _verify_one)
    monkeypatch.setattr("personalscraper.dispatch.run.dispatch_one", _dispatch_one)
    monkeypatch.setattr("personalscraper.dispatch.post_maintenance.maybe_run_post_dispatch_maintenance", _maintain)
    return seen


def test_the_dispatch_files_the_medium_under_its_disk_lock(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """The medium is verified again without fixes, filed under its disk's lock, then maintained after."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    seen = _dispatching(monkeypatch, medium)

    assert _kernels(config).dispatch(_tunnel(), medium) is None
    assert seen.verified_fix == [False]
    assert seen.disk_lock == [True]
    assert [[r.action for r in results] for results in seen.maintained] == [["moved"]]


def test_a_medium_that_no_longer_verifies_is_not_dispatched(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A medium blocked at the moment it would be filed is refused before any dispatch."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    seen = _dispatching(monkeypatch, medium, status="blocked")

    with pytest.raises(RungRefused, match="verify blocked at dispatch"):
        _kernels(config).dispatch(_tunnel(), medium)
    assert seen.disk_lock == []


def test_a_skipped_dispatch_is_refused_with_its_reason(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A dispatch that filed nothing refuses the rung, and nothing is maintained after."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    seen = _dispatching(monkeypatch, medium, action="skipped")

    with pytest.raises(RungRefused, match="dispatch skipped: disk full"):
        _kernels(config).dispatch(_tunnel(), medium)
    assert seen.maintained == []


def test_a_filed_medium_passes_the_dispatch_when_its_maintenance_raises(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Filed, then the maintenance after raises: the rung still passes, so no resume re-dispatches it."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    seen = _dispatching(monkeypatch, medium)

    def _maintain(cfg: Config, results: list[DispatchResult], **kwargs: object) -> None:
        raise OSError("the library index is unreachable")

    monkeypatch.setattr("personalscraper.dispatch.post_maintenance.maybe_run_post_dispatch_maintenance", _maintain)

    assert _kernels(config).dispatch(_tunnel(), medium) is None
    assert seen.disk_lock == [True]


class _Filings:
    """The records of what is in place, in memory: read by the precedence, written per filed unit."""

    def __init__(self, *records: FiledRelease) -> None:
        """Hold *records*.

        Args:
            *records: The releases in place.
        """
        self.by_unit = {record.unit: record for record in records}
        self.recorded: list[FiledRelease] = []

    def filed(self, unit: FilingUnit) -> FiledRelease | None:
        """Read the release in place for a unit.

        Args:
            unit: The film or episode.

        Returns:
            Its record, or ``None``.
        """
        return self.by_unit.get(unit)

    def record_filed(self, release: FiledRelease) -> None:
        """Record a filing.

        Args:
            release: The record.
        """
        self.recorded.append(release)
        self.by_unit[release.unit] = release


def _filing(
    monkeypatch: pytest.MonkeyPatch, result: DispatchResult, *, media_type: str = "movie"
) -> tuple[list[object], _Dispatched]:
    """Fake the dispatch kernel's steps, the dispatch answering *result*, its precedence kept.

    A filed result is handed to the precedence, as the real dispatch hands it under the disk lock.

    Args:
        monkeypatch: The test's monkeypatch.
        result: What the dispatch answers.
        media_type: The medium's type as the verify reads it.

    Returns:
        The precedences the dispatch was handed, and what the other fakes saw.
    """
    seen = _dispatching(monkeypatch, result.source)
    handed: list[object] = []

    def _verify_one(path: Path, settings: Settings, cfg: Config, *, fix: bool, event_bus: EventBus) -> VerifyResult:
        return VerifyResult(media_path=path, media_type=media_type, category="movies", status="valid")

    def _dispatch_one(
        verified: VerifyResult, *args: object, precedence: object = None, **kwargs: object
    ) -> DispatchResult:
        handed.append(precedence)
        if isinstance(precedence, ReleasePrecedence) and result.action in {"moved", "replaced", "merged"}:
            precedence.filed(result)  # as the dispatch does, under the disk lock
        return result

    monkeypatch.setattr("personalscraper.verify.run.verify_one", _verify_one)
    monkeypatch.setattr("personalscraper.dispatch.run.dispatch_one", _dispatch_one)
    return handed, seen


def _chosen(**fields: object) -> Tunnel:
    """A tunnel identified, its release chosen at 100.

    Args:
        **fields: The fields that differ.

    Returns:
        The tunnel.
    """
    values: dict[str, object] = {
        "id": TunnelId("tunnel-1"),
        "created_at": 900,
        "updated_at": 900,
        "info_hash": _HASH,
        "media_key": "movie:tmdb:438631",
        "release_name": "Dune.2021.1080p",
        "chosen_at": 100,
    }
    values.update(fields)
    return Tunnel(**values)  # type: ignore[arg-type]


def test_the_dispatch_hands_the_rule_bound_to_the_tunnels_release_and_records_the_film(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The dispatch gets the rule bound to the tunnel's key and choice date; the film filed is recorded."""
    medium = _folder(config, "001-MOVIES", "Dune (2021)")
    filings = _Filings(
        FiledRelease(FilingUnit("show:tvdb:1", 1, 1), TunnelId("t-other"), None, "Other.S01E01", 200, 210)
    )
    handed, _ = _filing(monkeypatch, DispatchResult(source=medium, action="replaced", disk="disk_a"))
    kernels = replace(_kernels(config), filings=filings)

    assert kernels.dispatch(_chosen(), medium) is None

    (precedence,) = handed
    assert isinstance(precedence, ReleasePrecedence)
    assert (precedence.media_key, precedence.chosen_at) == ("movie:tmdb:438631", 100)
    assert [
        (record.unit, record.tunnel_id, record.info_hash, record.release_name, record.chosen_at)
        for record in filings.recorded
    ] == [(FilingUnit("movie:tmdb:438631"), TunnelId("tunnel-1"), _HASH, "Dune.2021.1080p", 100)]


def test_a_pack_records_every_episode_it_filed_and_none_it_left(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A show's filing is recorded per episode filed; the episode a later choice holds keeps its record."""
    medium = _folder(config, "001-MOVIES", "Silo (2023)")
    result = DispatchResult(
        source=medium, action="merged", disk="disk_a", episodes_filed=((1, 1), (1, 3)), kept_newer=((1, 2),)
    )
    filings = _Filings()
    _filing(monkeypatch, result, media_type="tvshow")
    tunnel = _chosen(media_key="show:tvdb:403245", release_name="Silo.S01.1080p")

    replace(_kernels(config), filings=filings).dispatch(tunnel, medium)

    assert [record.unit for record in filings.recorded] == [
        FilingUnit("show:tvdb:403245", 1, 1),
        FilingUnit("show:tvdb:403245", 1, 3),
    ]


def test_a_superseded_dispatch_ends_the_rung_with_its_winner_and_records_nothing(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A later choice holds the place: the rung is superseded by its winner, nothing recorded, nothing maintained."""
    medium = _folder(config, "001-MOVIES", "Dune (2021)")
    filings = _Filings()
    _, seen = _filing(monkeypatch, DispatchResult(source=medium, action="superseded", winner="Dune.2021.2160p.WEB"))

    with pytest.raises(RungSuperseded) as superseded:
        replace(_kernels(config), filings=filings).dispatch(_chosen(), medium)

    assert superseded.value.winner == "Dune.2021.2160p.WEB"
    assert filings.recorded == []
    assert seen.maintained == []


class _FailingFilings(_Filings):
    """Records that cannot be written: ``app.db`` busy or its disk full."""

    def record_filed(self, release: FiledRelease) -> None:
        """Refuse the write.

        Args:
            release: The record.

        Raises:
            sqlite3.OperationalError: Always.
        """
        raise sqlite3.OperationalError("database is locked")


def test_a_filed_medium_passes_the_dispatch_when_its_record_cannot_be_written(
    config: Config, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Filed, then the record write fails: the rung passes, the failure logged, the maintenance still runs."""
    medium = _folder(config, "001-MOVIES", "Dune (2021)")
    _, seen = _filing(monkeypatch, DispatchResult(source=medium, action="replaced", disk="disk_a"))

    with caplog.at_level(logging.ERROR, logger="app.tunnels.kernels"):
        assert replace(_kernels(config), filings=_FailingFilings()).dispatch(_chosen(), medium) is None

    assert [
        dict(record.msg)["event"]
        for record in caplog.records
        if record.name == "app.tunnels.kernels" and isinstance(record.msg, dict)
    ] == ["tunnel.filed_record_failed"]
    assert [[result.action for result in results] for results in seen.maintained] == [["replaced"]]


@pytest.mark.parametrize(
    ("tunnel", "with_filings"),
    [(_chosen(), False), (_chosen(media_key=None), True), (_chosen(chosen_at=None), True)],
    ids=["no-records", "not-identified", "no-choice-date"],
)
def test_without_its_records_key_or_date_the_dispatch_files_as_today(
    config: Config, monkeypatch: pytest.MonkeyPatch, tunnel: Tunnel, with_filings: bool
) -> None:
    """No records, or a tunnel with no key or no choice date: no precedence handed, nothing recorded.

    Args:
        config: The test's config.
        monkeypatch: The test's monkeypatch.
        tunnel: The tunnel.
        with_filings: Whether the kernels hold the records.
    """
    medium = _folder(config, "001-MOVIES", "Dune (2021)")
    filings = _Filings()
    handed, _ = _filing(monkeypatch, DispatchResult(source=medium, action="moved", disk="disk_a"))
    kernels = replace(_kernels(config), filings=filings if with_filings else None)

    kernels.dispatch(tunnel, medium)

    assert handed == [None]
    assert filings.recorded == []


# ---------------------------------------------------------------------------
# open_engine_kernels
# ---------------------------------------------------------------------------


def test_the_kernels_open_over_the_step_boundary_and_close_with_it(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The boundary is opened with the torrent client and the live feed, and closed once the block ends."""
    opened: list[dict[str, object]] = []
    closed: list[bool] = []
    app = SimpleNamespace(
        config=config,
        settings=Settings(),
        event_bus=EventBus(),
        provider_registry=MagicMock(),
        torrent_client=None,
        acquire=None,
    )

    @contextmanager
    def _boundary(cfg: Config, settings: Settings, **kwargs: object) -> Iterator[SimpleNamespace]:
        opened.append(kwargs)
        yield app
        closed.append(True)

    monkeypatch.setattr("personalscraper.cli_helpers.per_step_boundary", _boundary)

    with open_engine_kernels(config, Settings()) as kernels:
        assert set(kernels) == set(Rung) - {Rung.PLEX}
        assert closed == []

    assert opened == [{"build_torrent_client": True, "stream_events": True}]
    assert closed == [True]
