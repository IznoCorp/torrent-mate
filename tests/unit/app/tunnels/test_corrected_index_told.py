"""However a correction ends once its new sheet is written, the library lists the medium its folder now is.

The scrape, the moves, the stores, the index and the disk are real; only the provider and its images are invented.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import pytest

from personalscraper.app.tunnels import corrected_index
from personalscraper.app.tunnels.model import BlockReason, TunnelState
from personalscraper.app.tunnels.steps import TunnelRunOutcome
from personalscraper.core.event_bus import EventBus
from personalscraper.written_files import WrittenFiles
from tests.unit.app.tunnels.test_correct_any_filed import _dies, _Unrecorded, chain, config, disk, filed
from tests.unit.app.tunnels.test_corrected_identity import _CHOSEN, _FORMER, _ids_said, _sheet

__all__ = ["chain", "config", "disk", "filed"]

type _Filed = Callable[[str], _Unrecorded]


def _listed(medium: _Unrecorded) -> dict[str, str]:
    """What the library lists on the disk.

    Args:
        medium: The medium.

    Returns:
        The folders it lists, each with the TMDB id it says they are.
    """
    with closing(sqlite3.connect(medium.index_path)) as conn:
        rows = conn.execute(
            "SELECT a.value, i.external_ids_json FROM media_item i"
            " JOIN item_attribute a ON a.item_id = i.id AND a.key = 'dispatch_path'"
        ).fetchall()
    return {Path(folder).name: json.loads(ids)["tmdb"]["series_id"] for folder, ids in rows}


def _same_name(medium: _Unrecorded) -> None:
    """Have the medium chosen bear the former's title and year, so that its folder keeps its name.

    Args:
        medium: The medium.
    """
    medium.medium.provider.media[_CHOSEN] = _sheet(medium.medium.kind, _CHOSEN, "Autumn Quarry", "2018-01-01")


def _refuses(*_asked: object) -> None:
    """Fail as a disk does."""
    raise OSError("input/output error")


def _breaks(*_asked: object) -> None:
    """Fail as nothing foresaw."""
    raise RuntimeError("unforeseen")


@pytest.mark.parametrize("kind", ["movie", "tvshow"])
@pytest.mark.parametrize("renamed", [False, True], ids=["same-name", "renamed"])
@pytest.mark.parametrize("end", [_refuses, _breaks])
def test_a_correction_stopped_past_its_new_sheet_is_listed_as_what_it_is(
    filed: _Filed, monkeypatch: pytest.MonkeyPatch, kind: str, renamed: bool, end: Callable[..., None]
) -> None:
    """The library went on listing the former medium until the correction was relaunched; the relaunch still ends it.

    Args:
        filed: What files a medium.
        monkeypatch: The test's monkeypatch.
        kind: ``movie`` or ``tvshow``.
        renamed: Whether the folder takes another name.
        end: How the scrape stops, its new sheet written.
    """
    medium = filed(kind)
    if not renamed:
        _same_name(medium)
    assert _listed(medium) == {"Autumn Quarry (2018)": str(_FORMER)}
    medium.correct()

    with monkeypatch.context() as patched:
        patched.setattr(WrittenFiles, "remove_former", end)
        assert medium.run() is TunnelRunOutcome.BLOCKED

    now = "Winter Harbour (2021)" if renamed else "Autumn Quarry (2018)"
    assert _ids_said(medium.folder.with_name(now)) == {str(_CHOSEN)}
    assert _listed(medium) == {now: str(_CHOSEN)}

    assert medium.run() is TunnelRunOutcome.DONE, medium.journey.block_details
    assert _listed(medium) == {now: str(_CHOSEN)}
    assert medium.now.name == now


@pytest.mark.parametrize("kind", ["movie", "tvshow"])
def test_a_correction_killed_past_its_new_sheet_is_told_by_the_next_pass_whatever_it_comes_to(
    filed: _Filed, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """The process dies with the sheet written, then the provider does not answer: the library is told all the same.

    Args:
        filed: What files a medium.
        monkeypatch: The test's monkeypatch.
        kind: ``movie`` or ``tvshow``.
    """
    medium = filed(kind)
    _same_name(medium)
    medium.correct()
    with monkeypatch.context() as patched:
        patched.setattr(WrittenFiles, "remove_former", _dies)
        with pytest.raises(SystemExit):
            medium.run()
    journey = medium.journey
    if journey.state is not TunnelState.BLOCKED:
        journey.block(BlockReason.STEP_ERROR, {}, 9000)
        medium.medium.store.tunnels.save(journey)
    answer = medium.medium.provider.media.pop(_CHOSEN)

    assert medium.run() is TunnelRunOutcome.BLOCKED
    assert _listed(medium) == {"Autumn Quarry (2018)": str(_CHOSEN)}

    medium.medium.provider.media[_CHOSEN] = answer
    assert medium.run() is TunnelRunOutcome.DONE, medium.journey.block_details


@pytest.mark.parametrize("renamed", [False, True], ids=["same-name", "renamed"])
@pytest.mark.parametrize("where", ["scrape", "telling"])
def test_a_correction_a_person_stops_is_told_by_the_supervisor(
    filed: _Filed, monkeypatch: pytest.MonkeyPatch, renamed: bool, where: str
) -> None:
    """Stopped past its new sheet, or while the library was told: nobody may relaunch it, and it is told all the same.

    Args:
        filed: What files a medium.
        monkeypatch: The test's monkeypatch.
        renamed: Whether the folder takes another name.
        where: What the stop landed in.
    """
    medium = filed("movie")
    if not renamed:
        _same_name(medium)
    medium.correct()
    with monkeypatch.context() as patched:
        if where == "scrape":
            patched.setattr(WrittenFiles, "remove_former", _dies)
        else:
            patched.setattr("personalscraper.dispatch.post_maintenance.run_scoped_refresh", _dies)
        with pytest.raises(SystemExit):
            medium.run()

    monkeypatch.setattr(corrected_index, "is_mounted", lambda _path: True)
    assert corrected_index.tell_owed(medium.config, event_bus=EventBus()) == 1

    now = "Winter Harbour (2021)" if renamed else "Autumn Quarry (2018)"
    assert _listed(medium) == {now: str(_CHOSEN)}


@pytest.mark.parametrize("kind", ["movie", "tvshow"])
def test_one_broken_off_before_its_new_sheet_has_its_name_back(
    filed: _Filed, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """The folder renamed and its sheet not written: the library lists it where it is, as what it still is.

    Args:
        filed: What files a medium.
        monkeypatch: The test's monkeypatch.
        kind: ``movie`` or ``tvshow``.
    """
    medium = filed(kind)
    medium.correct()
    with monkeypatch.context() as patched:
        patched.setattr("personalscraper.former_files.FormerAside.carry_out", _breaks)
        assert medium.run() is TunnelRunOutcome.BLOCKED

    assert medium.folder.is_dir() and _ids_said(medium.folder) == {str(_FORMER)}
    assert _listed(medium) == {"Autumn Quarry (2018)": str(_FORMER)}
    assert medium.run() is TunnelRunOutcome.DONE, medium.journey.block_details
    assert _listed(medium) == {"Winter Harbour (2021)": str(_CHOSEN)}


@pytest.mark.parametrize("kind", ["movie", "tvshow"])
def test_a_correction_that_wrote_nothing_leaves_the_library_as_it_was(filed: _Filed, kind: str) -> None:
    """The provider does not answer: the folder is still the former medium, and so is it listed.

    Args:
        filed: What files a medium.
        kind: ``movie`` or ``tvshow``.
    """
    medium = filed(kind)
    medium.correct()
    del medium.medium.provider.media[_CHOSEN]

    assert medium.run() is TunnelRunOutcome.BLOCKED

    assert _listed(medium) == {"Autumn Quarry (2018)": str(_FORMER)}
