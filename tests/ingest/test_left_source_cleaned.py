"""A source a verified move left behind is cleaned once its copy is filed and no torrent holds it (row 725).

A move across volumes whose source could not be removed keeps the torrent in the client and says the
left path. The retry removed it only while the staged destination still covered it: once the sort had
consumed that destination nothing proved the source safe, and it was said left on every run until a
hand removed it. It now goes on two proofs, both read when it is removed: the library folder the
medium was filed in holds every file of the source byte for byte, whatever the filing renamed; and no
torrent of the client holds the files (the torrent itself does not seed and owes nothing, no other
entry's content is the same files). Any doubt keeps the source.

Every tree is real, under ``tmp_path``; the client is the suite's stand-in.
"""

from __future__ import annotations

import errno
import os
import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from personalscraper.core.delete_permit import ObligationState
from personalscraper.ingest.ingest import IngestContext, filed_reader, ingest_one
from tests.ingest.test_ingest_one import _torrent
from tests.ingest.test_ingest_partial_dest import (
    NAME,
    _moving_context,
    _reasons,
    _refuse_removal_of,
    _tree,
    cast_client,
)

HASH = "hash_left"
#: The release's files, each with its own content: a file is covered by its bytes, never by its name.
CONTENT = {"a.mkv": b"\x01" * 64, "b.mkv": b"\x02" * 64, "c.mkv": b"\x03" * 64}
#: What the filing names them.
FILED_NAMES = {"a.mkv": "Partial (2024) - part 1.mkv", "b.mkv": "Partial (2024) - part 2.mkv", "c.mkv": "extra.mkv"}
LEFT = ("step.ingest.source_left", {"name": NAME})


def _on_another_volume(monkeypatch: pytest.MonkeyPatch, source: Path) -> None:
    """Make the ingest directory another volume: the rename of *source* fails with ``EXDEV``.

    Args:
        monkeypatch: Pytest's patcher.
        source: The path whose rename crosses the boundary.
    """
    real_rename = os.rename

    def rename(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        if Path(src) == source:
            raise OSError(errno.EXDEV, os.strerror(errno.EXDEV))
        real_rename(src, dst)

    monkeypatch.setattr(os, "rename", rename)


def _left_and_filed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[IngestContext, Path, Path]:
    """Play a move that left its source, then the sort and the dispatch that filed the staged copy.

    Args:
        tmp_path: Root of the test tree.
        monkeypatch: Pytest's patcher.

    Returns:
        The context (reasons cleared, asked where the torrent was filed, the client listing the torrent
        alone), the left source and the library folder holding the filed copy under other names.
    """
    ctx, source = _moving_context(tmp_path)
    for name, content in CONTENT.items():
        (source / name).write_bytes(content)
    _on_another_volume(monkeypatch, source)
    with monkeypatch.context() as refusing:
        _refuse_removal_of(refusing, source)
        ingest_one(_torrent(NAME, HASH), ctx)
    staged = ctx.ingest_dir / NAME
    filed = tmp_path / "library" / "films" / NAME
    filed.mkdir(parents=True)
    for name, new_name in FILED_NAMES.items():
        shutil.move(str(staged / name), str(filed / new_name))
    (filed / "movie.nfo").write_text("<movie/>")
    staged.rmdir()
    ctx.tally.report.reasons.clear()
    client = cast_client(ctx)
    client.get_all_hashes.return_value = {HASH}
    client.get_by_hashes.return_value = [_torrent(NAME, HASH)]
    return replace(ctx, filed_at=lambda info_hash: filed if info_hash == HASH else None), source, filed


def _said_left(ctx: IngestContext, source: Path) -> bool:
    """Whether the run's report says the source was left.

    Args:
        ctx: The ingest context.
        source: The left source.

    Returns:
        True when the reason is in the report.
    """
    return ("step.ingest.source_left", {"name": NAME, "path": str(source)}) in _reasons(ctx)


def test_a_left_source_whose_copy_is_filed_and_that_no_torrent_holds_is_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both proofs hold: the source goes, then the torrent, and the run no longer says it left."""
    ctx, source, filed = _left_and_filed(tmp_path, monkeypatch)

    ingest_one(_torrent(NAME, HASH), ctx)

    assert not source.exists()
    assert sorted(_tree(filed)) == sorted([*FILED_NAMES.values(), "movie.nfo"])
    assert cast_client(ctx).delete.call_count == 1
    assert ctx.tracker.get_entry(HASH)["action"] == "moved"  # type: ignore[index]
    assert not _said_left(ctx, source)


def test_a_left_source_whose_copy_is_not_known_filed_is_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No record names where the medium was filed: nothing proves the source safe, and it is said left."""
    ctx, source, _filed = _left_and_filed(tmp_path, monkeypatch)
    ctx = replace(ctx, filed_at=lambda info_hash: None)

    ingest_one(_torrent(NAME, HASH), ctx)

    assert {name: (source / name).read_bytes() for name in CONTENT} == CONTENT
    assert cast_client(ctx).delete.called is False
    assert _said_left(ctx, source)


@pytest.mark.parametrize("damage", ["missing", "other_content", "short"])
def test_a_filed_copy_that_does_not_hold_every_file_keeps_the_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damage: str
) -> None:
    """One file missing from the library, of other bytes at the same size, or cut short: the source stays whole."""
    ctx, source, filed = _left_and_filed(tmp_path, monkeypatch)
    victim = filed / FILED_NAMES["b.mkv"]
    if damage == "missing":
        victim.unlink()
    elif damage == "other_content":
        victim.write_bytes(b"\x09" * 64)
    else:
        victim.write_bytes(CONTENT["b.mkv"][:32])

    ingest_one(_torrent(NAME, HASH), ctx)

    assert {name: (source / name).read_bytes() for name in CONTENT} == CONTENT
    assert cast_client(ctx).delete.called is False
    assert _said_left(ctx, source)


def test_a_left_source_another_torrent_of_the_client_holds_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cross-seed whose content is the same folder, whoever's it is, keeps the files it seeds."""
    ctx, source, _filed = _left_and_filed(tmp_path, monkeypatch)
    client = cast_client(ctx)
    other = _torrent(NAME, "hash_cross_seed")
    client.get_all_hashes.return_value = {HASH, other.hash}
    client.get_by_hashes.return_value = [_torrent(NAME, HASH), other]

    ingest_one(_torrent(NAME, HASH), ctx)

    assert {name: (source / name).read_bytes() for name in CONTENT} == CONTENT
    assert client.delete.called is False
    assert _said_left(ctx, source)


def test_a_left_source_whose_torrent_seeds_again_is_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The torrent was resumed since the move: its files are in use."""
    ctx, source, _filed = _left_and_filed(tmp_path, monkeypatch)
    cast_client(ctx).is_seeding.return_value = True

    ingest_one(_torrent(NAME, HASH), ctx)

    assert {name: (source / name).read_bytes() for name in CONTENT} == CONTENT
    assert _said_left(ctx, source)


@pytest.mark.parametrize("state", [ObligationState.OWED, ObligationState.UNKNOWN])
def test_a_left_source_whose_torrent_does_not_positively_owe_nothing_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: ObligationState
) -> None:
    """What the torrent owes is read again at the removal: owed or unknown keeps the files."""
    ctx, source, _filed = _left_and_filed(tmp_path, monkeypatch)
    ctx.seed_checker.obligation_state.return_value = state  # type: ignore[union-attr]

    ingest_one(_torrent(NAME, HASH), ctx)

    assert {name: (source / name).read_bytes() for name in CONTENT} == CONTENT
    assert _said_left(ctx, source)


def test_a_client_that_cannot_be_listed_keeps_the_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Whether another entry holds the files is unknown: unknown keeps."""
    ctx, source, _filed = _left_and_filed(tmp_path, monkeypatch)
    cast_client(ctx).get_all_hashes.side_effect = ConnectionError("client down")

    ingest_one(_torrent(NAME, HASH), ctx)

    assert {name: (source / name).read_bytes() for name in CONTENT} == CONTENT
    assert _said_left(ctx, source)


def test_a_record_that_cannot_be_read_keeps_the_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The journey record raising is no proof of a filing."""
    ctx, source, _filed = _left_and_filed(tmp_path, monkeypatch)

    def broken(info_hash: str) -> Path | None:
        raise RuntimeError("store locked")

    ingest_one(_torrent(NAME, HASH), replace(ctx, filed_at=broken))

    assert {name: (source / name).read_bytes() for name in CONTENT} == CONTENT
    assert _said_left(ctx, source)


def test_a_torrent_relocated_onto_the_filed_medium_is_never_removed_against_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The record names the source itself as the filed folder: the tree covers itself and is the only copy."""
    ctx, source, _filed = _left_and_filed(tmp_path, monkeypatch)

    ingest_one(_torrent(NAME, HASH), replace(ctx, filed_at=lambda info_hash: source))

    assert {name: (source / name).read_bytes() for name in CONTENT} == CONTENT
    assert _said_left(ctx, source)


def test_a_removal_that_fails_is_said_and_raises_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Both proofs hold and the removal is refused again: the torrent stays, the path is said."""
    ctx, source, _filed = _left_and_filed(tmp_path, monkeypatch)
    _refuse_removal_of(monkeypatch, source)

    ingest_one(_torrent(NAME, HASH), ctx)

    assert {name: (source / name).read_bytes() for name in CONTENT} == CONTENT
    assert cast_client(ctx).delete.called is False
    assert _said_left(ctx, source)


def test_a_preview_removes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A dry run reads and says, and leaves the source."""
    ctx, source, _filed = _left_and_filed(tmp_path, monkeypatch)

    ingest_one(_torrent(NAME, HASH), replace(ctx, dry_run=True))

    assert {name: (source / name).read_bytes() for name in CONTENT} == CONTENT
    assert cast_client(ctx).delete.called is False


class _Row:
    """A journey record's row, as far as the filing read goes."""

    def __init__(self, dispatch_path: str | None, dispatched_at: int | None) -> None:
        """Hold the two columns the read looks at.

        Args:
            dispatch_path: Where the medium was filed.
            dispatched_at: When.
        """
        self.dispatch_path = dispatch_path
        self.dispatched_at = dispatched_at


class _Record:
    """A journey record answering ``by_hash``."""

    def __init__(self, rows: dict[str, _Row]) -> None:
        """Hold the rows.

        Args:
            rows: Row by info-hash.
        """
        self._rows = rows

    def by_hash(self, info_hash: str) -> _Row | None:
        """Return the row of a torrent.

        Args:
            info_hash: The torrent.

        Returns:
            Its row, or ``None``.
        """
        return self._rows.get(info_hash)


def test_the_filing_is_read_from_the_journey_record_only_once_the_dispatch_wrote_it() -> None:
    """A row with no dispatch date, no dispatch path, or no row at all names no filed folder."""
    record = _Record(
        {
            "filed": _Row("/library/films/Partial (2024)", 1_700_000_000),
            "staged": _Row(None, None),
            "undated": _Row("/library/films/Partial (2024)", None),
        }
    )
    read = filed_reader(record)

    assert read is not None
    assert read("filed") == Path("/library/films/Partial (2024)")
    assert read("staged") is None
    assert read("undated") is None
    assert read("unknown") is None
    assert filed_reader(None) is None
    assert filed_reader(object()) is None


def _with_another_torrent_at(ctx: IngestContext, source: Path, elsewhere: Path) -> None:
    """List a second torrent in the client, whose content path is *elsewhere*.

    Args:
        ctx: The ingest context.
        source: The left source, the first torrent's content path.
        elsewhere: The second torrent's content path.
    """
    client = cast_client(ctx)
    other = _torrent("Another.Release.2023.1080p-GRP", "hash_other")
    client.get_all_hashes.return_value = {HASH, other.hash}
    client.get_by_hashes.return_value = [_torrent(NAME, HASH), other]
    client.get_content_path.side_effect = lambda torrent: source if torrent.hash == HASH else elsewhere


def test_a_torrent_whose_files_are_not_there_yet_holds_nothing_of_the_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unrelated entry of the client queued before its files exist does not keep every left source.

    Its content path is read missing; a path that is not there was answered as overlapping, so on a
    shared client one such torrent withheld the cleanup of every left source, on every run.
    """
    ctx, source, _filed = _left_and_filed(tmp_path, monkeypatch)
    _with_another_torrent_at(ctx, source, tmp_path / "downloads" / "Another.Release.2023.1080p-GRP")

    ingest_one(_torrent(NAME, HASH), ctx)

    assert not source.exists()
    assert not _said_left(ctx, source)


def test_a_torrent_whose_missing_files_lie_in_the_source_still_holds_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A content path that is not there but lies inside the source is a torrent of these files: kept."""
    ctx, source, _filed = _left_and_filed(tmp_path, monkeypatch)
    _with_another_torrent_at(ctx, source, source / "not-written-yet.mkv")

    ingest_one(_torrent(NAME, HASH), ctx)

    assert {name: (source / name).read_bytes() for name in CONTENT} == CONTENT
    assert _said_left(ctx, source)


def test_a_content_path_that_cannot_be_read_still_holds_the_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only a path read missing is cleared: one that answers an error holds the source, as any doubt does."""
    ctx, source, _filed = _left_and_filed(tmp_path, monkeypatch)
    elsewhere = tmp_path / "downloads" / "unreadable"
    _with_another_torrent_at(ctx, source, elsewhere)
    real_samefile = os.path.samefile

    def samefile(first: str | os.PathLike[str], second: str | os.PathLike[str]) -> bool:
        if Path(second) == elsewhere or Path(first) == elsewhere:
            raise OSError(errno.EIO, os.strerror(errno.EIO))
        return real_samefile(first, second)

    monkeypatch.setattr(os.path, "samefile", samefile)

    ingest_one(_torrent(NAME, HASH), ctx)

    assert {name: (source / name).read_bytes() for name in CONTENT} == CONTENT
    assert _said_left(ctx, source)
