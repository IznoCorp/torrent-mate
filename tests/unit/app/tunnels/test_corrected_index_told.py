"""However a correction ends once its new sheet is written, the library lists the medium its folder now is.

The scrape, the moves, the stores, the index and the disk are real; only the provider and its images are invented.
"""

from __future__ import annotations

import json
import sqlite3
import unicodedata
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Literal
from unittest.mock import MagicMock

import pytest

from personalscraper.app.library.arrivals import arrivals_of
from personalscraper.app.library.folder_identity import IdentityTarget
from personalscraper.app.tunnels import corrected_index
from personalscraper.app.tunnels.model import BlockReason, TunnelState
from personalscraper.app.tunnels.steps import TunnelRunOutcome
from personalscraper.core.event_bus import EventBus
from personalscraper.indexer.destructive_journal import OP_OVERWRITE, carry_destruction_row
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


def _refuses(*_asked: object, **_options: object) -> None:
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


#: When the medium entered the library, and when its file was last replaced there: both long before its correction.
_ENTERED, _REPLACED = 1_000_000, 1_500_000


def _dated(medium: _Unrecorded) -> dict[str, tuple[int, int]]:
    """When each medium of the library entered it, and when « Ajout récent » says it arrived.

    Args:
        medium: The medium.

    Returns:
        The two dates, by folder name.
    """
    arrived = arrivals_of(medium.config.app_db_path)()
    with closing(sqlite3.connect(medium.index_path)) as conn:
        rows = conn.execute(
            "SELECT a.value, i.date_created, i.kind, i.external_ids_json FROM media_item i"
            " JOIN item_attribute a ON a.item_id = i.id AND a.key = 'dispatch_path'"
        ).fetchall()
    return {Path(folder).name: (at, max(at, int(arrived(kind, folder, ids)))) for folder, at, kind, ids in rows}


@pytest.fixture
def warned(monkeypatch: pytest.MonkeyPatch) -> Callable[[], list[str]]:
    """What the telling of the index warns of.

    ITS OWN LOGGERS ARE REPLACED: ``capture_logs`` hears nothing of one another test has already used.

    Args:
        monkeypatch: The test's monkeypatch.

    Returns:
        The events warned of since the test began, read when called.
    """
    heard = MagicMock()
    for module in ("app.tunnels.corrected_index", "indexer.reidentify", "indexer.scanner._modes.enrich"):
        monkeypatch.setattr(f"personalscraper.{module}.log", heard)
    # The media of these tests hold no real video: that no track is read of them is said, and is not looked at here.
    return lambda: [
        call.args[0]
        for call in (*heard.warning.call_args_list, *heard.error.call_args_list)
        if call.args[0] != "indexer.enrich.tracks_unread"
    ]


@pytest.mark.parametrize("kind", ["movie", "tvshow"])
@pytest.mark.parametrize("chosen", ["Autumn Quarry", "Winter Harbour", "Cr\u00f3nica del Puerto"])
@pytest.mark.parametrize("form", ["NFC", "NFD"])
def test_a_medium_corrected_then_corrected_back_keeps_the_date_it_entered(
    filed: _Filed, warned: Callable[[], list[str]], kind: str, chosen: str, form: Literal["NFC", "NFD"]
) -> None:
    """It jumped to the top of « Ajout récent » though its video never moved, and the index failed on the way back.

    Args:
        filed: What files a medium.
        warned: What the telling of the index warns of.
        kind: ``movie`` or ``tvshow``.
        chosen: The title of the medium chosen: the former's own, another, or one with an accent.
        form: How the index spells an accent: as the scrape wrote it, or as the disk of a Mac lists it.
    """
    medium = filed(kind)
    year = 2018 if chosen == "Autumn Quarry" else 2021
    medium.medium.provider.media[_CHOSEN] = _sheet(kind, _CHOSEN, chosen, f"{year}-01-01")
    with closing(sqlite3.connect(medium.index_path)) as conn, conn:
        conn.execute("UPDATE media_item SET date_created = ?", (_ENTERED,))
    with closing(sqlite3.connect(medium.config.app_db_path)) as conn, conn:
        conn.execute("DELETE FROM filed_release")
    carry_destruction_row(
        medium.config.app_db_path,
        ts=_REPLACED,
        actor="dispatch",
        op=OP_OVERWRITE,
        path=str(medium.folder),
        detail=None,
        run_uid=None,
    )
    now = f"{chosen} ({year})"

    medium.correct()
    assert medium.run() is TunnelRunOutcome.DONE, medium.journey.block_details
    assert _listed(medium) == {now: str(_CHOSEN)}
    assert _dated(medium) == {now: (_ENTERED, _REPLACED)}
    with closing(sqlite3.connect(medium.index_path)) as conn, conn:
        for row, path in conn.execute("SELECT id, rel_path FROM path").fetchall():
            conn.execute("UPDATE path SET rel_path = ? WHERE id = ?", (unicodedata.normalize(form, path), row))

    medium.correct(_FORMER, target=IdentityTarget(folder=str(medium.now)))
    assert medium.run() is TunnelRunOutcome.DONE, medium.journey.block_details

    assert _listed(medium) == {"Autumn Quarry (2018)": str(_FORMER)}
    assert _dated(medium) == {"Autumn Quarry (2018)": (_ENTERED, _REPLACED)}
    assert warned() == []


def test_a_folder_the_index_cannot_read_is_still_said(
    filed: _Filed, warned: Callable[[], list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A true failure of the index keeps its line in the log, and the correction is told again.

    Args:
        filed: What files a medium.
        warned: What the telling of the index warns of.
        monkeypatch: The test's monkeypatch.
    """
    medium = filed("movie")
    medium.correct()
    with monkeypatch.context() as patched:
        patched.setattr("personalscraper.indexer.reidentify.scan_and_stage_dir", _refuses)
        medium.run()

    assert warned() == ["tunnel.correction_index_stage_failed"]
    monkeypatch.setattr(corrected_index, "is_mounted", lambda _path: True)
    assert corrected_index.tell_owed(medium.config, event_bus=EventBus()) == 1
    assert _listed(medium) == {"Winter Harbour (2021)": str(_CHOSEN)}
