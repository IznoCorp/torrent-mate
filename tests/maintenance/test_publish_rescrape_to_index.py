"""The fail-soft branches of :func:`personalscraper.maintenance.rescraper.publish_rescrape_to_index`.

A rescrape ends by draining the outbox and restaging each rescraped folder in the index. Its files are
already written, so every failure there is a warning and never an error: a drain that raises, a folder on
no configured disk, a path that is no directory and a stage that raises each leave the other items
restaged. The two seams the function loads when it runs are replaced by recorders, so what is read is
which folders were restaged and that nothing escaped.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from personalscraper.maintenance.rescraper import LibraryRescrapeResult, RescrapeAction, publish_rescrape_to_index

_DRAIN = "personalscraper.indexer.outbox._drain.drain_if_present"
_STAGE = "personalscraper.indexer.scanner._modes._item_stage.scan_and_stage_dir"


def _action(path: Path, disk: str = "Disk1") -> RescrapeAction:
    """One rescraped movie folder.

    Args:
        path: The folder.
        disk: The disk the item is said to live on.

    Returns:
        The action.
    """
    return RescrapeAction(
        path=str(path),
        title=path.name,
        media_type="movie",
        disk=disk,
        category="movies",
        actions_taken=["nfo_regenerated"],
        actions_skipped=[],
        errors=[],
        tmdb_id=None,
        id_source="nfo",
        match_confidence=None,
    )


def _result(*actions: RescrapeAction) -> LibraryRescrapeResult:
    """A live rescrape's result holding *actions*.

    Args:
        *actions: The items it rescraped.

    Returns:
        The result.
    """
    return LibraryRescrapeResult(
        rescraped_at="2026",
        disk_filter=None,
        category_filter=None,
        only_filter=None,
        dry_run=False,
        fixed_count=len(actions),
        skipped_count=0,
        error_count=0,
        items=list(actions),
        candidate_count=len(actions),
    )


@pytest.fixture
def config() -> SimpleNamespace:
    """A configuration naming one disk, ``Disk1``, and the indexer's settings."""
    return SimpleNamespace(disks=[SimpleNamespace(id="Disk1")], indexer=SimpleNamespace())


@pytest.fixture
def folders(tmp_path: Path) -> tuple[Path, Path]:
    """Two real media folders."""
    first, second = tmp_path / "First (2001)", tmp_path / "Second (2002)"
    first.mkdir()
    second.mkdir()
    return first, second


def test_a_drain_that_raises_leaves_the_folders_restaged(
    config: SimpleNamespace, folders: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The outbox drain failing is a warning: the next drain applies the rows, and the folders are restaged now."""
    staged: list[str] = []

    def drain(*args: object) -> None:
        raise RuntimeError("outbox locked")

    monkeypatch.setattr(_DRAIN, drain)
    monkeypatch.setattr(_STAGE, lambda conn, folder, *rest, **named: staged.append(folder.name))
    conn = MagicMock()

    publish_rescrape_to_index(conn, config, _result(*(_action(folder) for folder in folders)))

    assert staged == ["First (2001)", "Second (2002)"]
    assert conn.commit.call_count == 2


def test_an_unknown_disk_and_a_path_that_is_no_directory_are_skipped(
    config: SimpleNamespace, folders: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An item on no configured disk and one whose folder is gone are passed over; the next one is restaged."""
    staged: list[str] = []
    monkeypatch.setattr(_DRAIN, lambda *args: None)
    monkeypatch.setattr(_STAGE, lambda conn, folder, *rest, **named: staged.append(folder.name))
    gone = tmp_path / "Gone (1999)"
    conn = MagicMock()

    publish_rescrape_to_index(
        conn,
        config,
        _result(_action(folders[0], disk="Unplugged"), _action(gone), _action(folders[1])),
    )

    assert staged == ["Second (2002)"]
    assert conn.commit.call_count == 1


def test_a_stage_that_raises_leaves_the_other_folders_restaged(
    config: SimpleNamespace, folders: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """One folder failing to stage is a warning, and the next folder is still staged and committed."""
    staged: list[str] = []

    def stage(conn: object, folder: Path, *rest: object, **named: object) -> None:
        if folder.name == "First (2001)":
            raise RuntimeError("unreadable sidecar")
        staged.append(folder.name)

    monkeypatch.setattr(_DRAIN, lambda *args: None)
    monkeypatch.setattr(_STAGE, stage)
    conn = MagicMock()

    publish_rescrape_to_index(conn, config, _result(*(_action(folder) for folder in folders)))

    assert staged == ["Second (2002)"]
    assert conn.commit.call_count == 1
