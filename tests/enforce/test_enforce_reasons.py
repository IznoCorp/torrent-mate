"""Every text the enforce step writes comes with its code, one test per code.

The step runs on a real staging tree under ``tmp_path``.
"""

# ruff: noqa: F811 — an imported fixture is a test's parameter of the same name

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from personalscraper.core.event_bus import EventBus
from personalscraper.enforce.run import run_enforce
from personalscraper.models import StepReport
from personalscraper.pipeline_events import ItemProgressed
from personalscraper.reports.reasons import PROBLEM_CODES, StepReason, StepReasonCode
from tests._destruction_journal import RecordingJournal
from tests.enforce.test_run_enforce import enforce_config, settings  # noqa: F401 — fixtures

_COMPLETE_NFO = '<movie><uniqueid type="tmdb">1</uniqueid></movie>'


def _movie(staging: Path, name: str = "Film (2025)") -> Path:
    """Create an identified movie folder.

    Args:
        staging: The staging root.
        name: The folder's name.

    Returns:
        The folder, holding its canonical NFO and a video.
    """
    movie = staging / "001-MOVIES" / name
    movie.mkdir(parents=True)
    (movie / "Film.nfo").write_text(_COMPLETE_NFO)
    (movie / "Film.mkv").write_bytes(b"\x00")
    return movie


def _show(staging: Path) -> Path:
    """Create an identified show folder with one season.

    Args:
        staging: The staging root.

    Returns:
        The show folder.
    """
    show = staging / "002-TVSHOWS" / "Show (2025)"
    (show / "Saison 01").mkdir(parents=True)
    (show / "Saison 01" / "S01E01.mkv").write_bytes(b"\x00")
    (show / "tvshow.nfo").write_text('<tvshow><uniqueid type="tvdb">1</uniqueid></tvshow>')
    return show


def _run(config: Any) -> StepReport:
    """Run the enforce step, its coherence checks left out.

    Args:
        config: The test's config.

    Returns:
        The step's report.
    """
    return run_enforce(None, config, only=frozenset(), event_bus=EventBus(), destruction=RecordingJournal())  # type: ignore[arg-type]


def _of(report: StepReport, code: StepReasonCode) -> list[StepReason]:
    """Pick the report's reasons of one code.

    Args:
        report: The step's report.
        code: The code looked for.

    Returns:
        Its reasons, in order.
    """
    return [reason for reason in report.reasons if reason.code is code]


def _refusing(method: str, name: str) -> Any:
    """Patch a ``Path`` method so it fails for one file name only.

    Args:
        method: ``unlink`` or ``rename``.
        name: The file name it refuses.

    Returns:
        The patcher.
    """
    real = getattr(Path, method)

    def _call(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self.name == name:
            raise PermissionError("denied")
        return real(self, *args, **kwargs)

    return patch.object(Path, method, _call)


@pytest.mark.parametrize(
    ("file", "code", "params"),
    [
        ("bad?name.srt", StepReasonCode.ENFORCE_NAME_SANITIZED, {"name": "bad?name.srt", "newName": "badname.srt"}),
        (".DS_Store", StepReasonCode.ENFORCE_DS_STORE_REMOVED, {"name": ".DS_Store"}),
        ("._Film.mkv", StepReasonCode.ENFORCE_RESOURCE_FORK_REMOVED, {"name": "._Film.mkv"}),
    ],
)
def test_a_sanitized_file_gives_its_code(
    tmp_path: Path,
    enforce_config: Any,
    file: str,
    code: StepReasonCode,
    params: dict[str, str],
) -> None:
    """One reason, no sentence."""
    (_movie(tmp_path) / file).write_bytes(b"\x00")

    report = _run(enforce_config)

    assert report.details == []
    assert report.reasons == [StepReason(code, params)]


def test_a_name_collision_gives_its_code(tmp_path: Path, enforce_config: Any) -> None:
    """The sanitized name already exists: both files stay, and the code names both names."""
    movie = _movie(tmp_path)
    (movie / "a?.srt").write_bytes(b"legacy")
    (movie / "a.srt").write_bytes(b"good")

    report = _run(enforce_config)

    assert report.reasons == [StepReason(StepReasonCode.ENFORCE_NAME_COLLISION, {"name": "a?.srt", "newName": "a.srt"})]
    assert (movie / "a?.srt").read_bytes() == b"legacy"
    assert (movie / "a.srt").read_bytes() == b"good"


def test_a_name_collision_is_counted_skipped_told_by_its_event_and_a_problem(
    tmp_path: Path, enforce_config: Any
) -> None:
    """The collision is a skip, not a success; its event says skipped with its action; its code is a problem."""
    movie = _movie(tmp_path)
    (movie / "a?.srt").write_bytes(b"legacy")
    (movie / "a.srt").write_bytes(b"good")
    bus = EventBus()
    events: list[ItemProgressed] = []
    bus.subscribe(ItemProgressed, events.append)

    report = run_enforce(None, enforce_config, only=frozenset(), event_bus=bus, destruction=RecordingJournal())  # type: ignore[arg-type]

    validated = 1  # the movie folder's structure pass, the one other skip of this tree
    assert (report.success_count, report.skip_count) == (0, validated + 1)
    told = [event for event in events if event.item == "a?.srt" and event.status != "started"]
    assert [(event.status, event.details) for event in told] == [
        ("skipped", {"action": "name_collision", "new_name": "a.srt"})
    ]
    assert StepReasonCode.ENFORCE_NAME_COLLISION in PROBLEM_CODES


def test_a_sanitize_failure_gives_its_code(tmp_path: Path, enforce_config: Any) -> None:
    """A file that cannot be removed."""
    (_movie(tmp_path) / ".DS_Store").write_bytes(b"\x00")

    with _refusing("unlink", ".DS_Store"):
        report = _run(enforce_config)

    assert report.reasons == [StepReason(StepReasonCode.ENFORCE_SANITIZE_FAILED, {"name": ".DS_Store"})]


def test_a_renamed_nfo_names_both(tmp_path: Path, enforce_config: Any) -> None:
    """An identification under another name is renamed, not removed."""
    movie = _movie(tmp_path)
    (movie / "Film.nfo").rename(movie / "Film (2025).nfo")

    report = _run(enforce_config)

    assert report.reasons == [
        StepReason(
            StepReasonCode.ENFORCE_NFO_RENAMED,
            {"name": movie.name, "file": "Film (2025).nfo", "newName": "Film.nfo"},
        )
    ]


@pytest.mark.parametrize(
    ("file", "code", "extra"),
    [
        ("junk.nfo", StepReasonCode.ENFORCE_EXTRA_NFO_REMOVED, {}),
        ("other-poster.jpg", StepReasonCode.ENFORCE_DUPLICATE_ARTWORK_REMOVED, {"kept": "Film-poster.jpg"}),
    ],
)
@pytest.mark.usefixtures("all_ours")
def test_a_removed_residual_names_the_file(
    tmp_path: Path,
    enforce_config: Any,
    file: str,
    code: StepReasonCode,
    extra: dict[str, str],
) -> None:
    """An NFO with no identification, a second poster; the poster's removal also names the one kept (wave 3)."""
    movie = _movie(tmp_path)
    (movie / "Film-poster.jpg").write_bytes(b"\x00")
    (movie / file).write_text("<movie/>")

    report = _run(enforce_config)

    assert report.reasons == [StepReason(code, {"name": movie.name, "file": file, **extra})]


def test_a_moved_episode_names_its_folder(tmp_path: Path, enforce_config: Any) -> None:
    """A root episode of a show not scraped yet goes into its season."""
    show = _show(tmp_path)
    (show / "tvshow.nfo").unlink()
    (show / "S02E01.mkv").write_bytes(b"\x00")

    report = _run(enforce_config)

    assert report.reasons == [
        StepReason(
            StepReasonCode.ENFORCE_ORPHAN_EPISODE_MOVED,
            {"name": show.name, "file": "S02E01.mkv", "folder": "Saison 02"},
        ),
        StepReason(StepReasonCode.ENFORCE_TVSHOW_NFO_MISSING, {"name": show.name}),
    ]


def test_a_scraped_show_keeps_its_root_episode_where_it_is(tmp_path: Path, enforce_config: Any) -> None:
    """The scrape placed what it knows: the one left would stop the whole show, raw in its season folder."""
    show = _show(tmp_path)
    (show / "S02E01.mkv").write_bytes(b"\x00")

    assert _run(enforce_config).reasons == []
    assert (show / "S02E01.mkv").is_file()
    assert not (show / "Saison 02").exists()


def test_an_episode_that_cannot_move_names_the_class(tmp_path: Path, enforce_config: Any) -> None:
    """The warning text keeps the message; the code keeps the class."""
    show = _show(tmp_path)
    (show / "tvshow.nfo").unlink()
    (show / "S01E02.mkv").write_bytes(b"\x00")

    with _refusing("rename", "S01E02.mkv"):
        report = _run(enforce_config)

    assert report.reasons == [
        StepReason(
            StepReasonCode.ENFORCE_EPISODE_MOVE_FAILED,
            {"name": show.name, "file": "S01E02.mkv", "errorClass": "PermissionError"},
        ),
        StepReason(StepReasonCode.ENFORCE_TVSHOW_NFO_MISSING, {"name": show.name}),
    ]
    assert report.warnings == []


def test_a_removed_empty_folder_is_named(tmp_path: Path, enforce_config: Any) -> None:
    """A torrent's empty extraction folder."""
    show = _show(tmp_path)
    (show / "extracted").mkdir()

    report = _run(enforce_config)

    assert report.reasons == [
        StepReason(StepReasonCode.ENFORCE_EMPTY_DIR_REMOVED, {"name": show.name, "folder": "extracted"})
    ]


@pytest.mark.usefixtures("all_ours")
def test_a_removed_season_poster_is_named(tmp_path: Path, enforce_config: Any) -> None:
    """A poster of a season the show does not hold."""
    show = _show(tmp_path)
    (show / "season07-poster.jpg").write_bytes(b"\x00")

    report = _run(enforce_config)

    assert report.reasons == [
        StepReason(StepReasonCode.ENFORCE_ORPHAN_POSTER_REMOVED, {"name": show.name, "file": "season07-poster.jpg"})
    ]


def test_a_missing_show_nfo_gives_its_code(tmp_path: Path, enforce_config: Any) -> None:
    """A warning without a fix."""
    show = _show(tmp_path)
    (show / "tvshow.nfo").unlink()

    report = _run(enforce_config)

    assert report.warnings == []
    assert report.reasons == [StepReason(StepReasonCode.ENFORCE_TVSHOW_NFO_MISSING, {"name": show.name})]


def test_an_incoherence_names_its_check(tmp_path: Path, enforce_config: Any) -> None:
    """One reason per coherence warning, the check's name with it."""
    movie = tmp_path / "001-MOVIES" / "Film (2025)"
    movie.mkdir(parents=True)
    (movie / "Film.nfo").write_text("<movie><title>Film</title></movie>")
    (movie / "Film.mkv").write_bytes(b"\x00")

    report = run_enforce(None, enforce_config, event_bus=EventBus(), destruction=RecordingJournal())  # type: ignore[arg-type]

    incoherent = _of(report, StepReasonCode.ENFORCE_INCOHERENT)
    assert incoherent == [StepReason(StepReasonCode.ENFORCE_INCOHERENT, {"name": movie.name, "check": "nfo_ids"})]
    assert report.warnings == []
