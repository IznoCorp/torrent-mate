"""Every text the sort step writes comes with its code, one test per code."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from personalscraper.models import StepReport
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.sorter.run import _record_sort_terminal, run_sort
from personalscraper.sorter.sorter import Sorter
from tests.fixtures.config import CANONICAL_STAGING_DIRS
from tests.sorter.test_sort_one import _ingested

_RELEASE = "Inception.2010.1080p.BluRay.x264"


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


def _run(config: Config, **kwargs: object) -> StepReport:
    """Run the sort step on the config's staging.

    Args:
        config: The test's config.
        kwargs: Passed to :func:`run_sort`.

    Returns:
        The step's report.
    """
    return run_sort(MagicMock(), config.paths.staging_dir, config, event_bus=EventBus(), **kwargs)  # type: ignore[arg-type]


def test_a_move_names_its_destination_inside_the_staging(config: Config) -> None:
    """The destination is the path under the staging root."""
    _ingested(config, _RELEASE)

    report = _run(config)

    destination = config.paths.staging_dir / "001-MOVIES" / "Inception (2010)"
    assert report.details == [f"{_RELEASE} -> {destination}"]
    assert report.reasons == [
        StepReason(StepReasonCode.SORT_MOVED, {"name": _RELEASE, "destination": "001-MOVIES/Inception (2010)"})
    ]


def test_a_preview_gives_its_code(config: Config) -> None:
    """A dry run says it would move."""
    _ingested(config, _RELEASE)

    report = _run(config, dry_run=True)

    assert report.reasons == [
        StepReason(StepReasonCode.SORT_WOULD_MOVE, {"name": _RELEASE, "destination": "001-MOVIES/Inception (2010)"})
    ]


@pytest.mark.parametrize(
    ("triage", "code"),
    [
        ("seed_pure", StepReasonCode.SORT_SEED_PURE),
        ("not_own", StepReasonCode.SORT_NOT_OWN),
        ("seed_only", StepReasonCode.SORT_SEED_ONLY),
    ],
)
def test_a_torrent_left_alone_gives_its_code(
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    triage: str,
    code: StepReasonCode,
) -> None:
    """The seed guard's three reasons."""
    _ingested(config, _RELEASE)
    config.sort.verify_seed_pure = True
    torrent = MagicMock()
    torrent.name = _RELEASE
    client = MagicMock()
    client.get_completed.return_value = [torrent]
    monkeypatch.setattr("personalscraper.sorter.run.triage_skip_reason", lambda *_a: triage)

    report = _run(config, torrent_client=client)

    assert report.warnings == [f"{_RELEASE}: {triage}"]
    assert report.reasons == [StepReason(code, {"name": _RELEASE})]


def test_a_refused_destination_gives_its_code(config: Config) -> None:
    """A tunnel's sort refuses another folder than the one it holds."""
    item = _ingested(config, _RELEASE)
    staging = config.paths.staging_dir
    result = Sorter(config=config).sort_item(item, staging, admit=lambda _path: False)
    report = StepReport(name="sort")

    _record_sort_terminal(report, EventBus(), result, staging)

    assert report.reasons == [StepReason(StepReasonCode.SORT_DESTINATION_REFUSED, {"name": _RELEASE})]


def test_an_existing_destination_gives_its_code(config: Config) -> None:
    """A file already stands where the movie would go."""
    ingest = config.paths.staging_dir / "097-TEMP"
    ingest.mkdir(parents=True)
    (ingest / "Heat.1995.mkv").write_bytes(b"\x00" * 100)
    existing = config.paths.staging_dir / "001-MOVIES" / "Heat (1995)"
    existing.mkdir(parents=True)
    (existing / "Heat.1995.mkv").write_bytes(b"\x00" * 100)

    report = _run(config)

    assert report.warnings == ["Heat.1995.mkv: Already exists at destination"]
    assert report.reasons == [StepReason(StepReasonCode.SORT_ALREADY_EXISTS, {"name": "Heat.1995.mkv"})]


def test_a_failed_item_gives_its_class(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """The exception's message stays in the text: the code carries its class."""
    _ingested(config, _RELEASE)
    monkeypatch.setattr(
        "personalscraper.sorter.sorter.detect_dir_type", MagicMock(side_effect=OSError("https://x.invalid/?key=y"))
    )

    report = _run(config)

    assert report.warnings == [f"ERROR {_RELEASE}: https://x.invalid/?key=y"]
    assert report.reasons == [StepReason(StepReasonCode.SORT_FAILED, {"name": _RELEASE, "errorClass": "OSError"})]


def test_a_failed_reclass_carries_its_class(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """The operator's reclass fails the same way: the result carries code and class."""
    item = _ingested(config, _RELEASE)
    monkeypatch.setattr(Sorter, "_place_item", MagicMock(side_effect=PermissionError("ro")))

    result = Sorter(config=config).reclass_item(item, config.paths.staging_dir, MagicMock())

    assert (result.code, result.error_class) == (StepReasonCode.SORT_FAILED, "PermissionError")
