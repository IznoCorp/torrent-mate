"""The last chosen wins at filing: ``_dispatch_item`` handed a filing precedence (K4b P11, DESIGN § 2.8, BK4).

A real :class:`Dispatcher` over ``tmp_path`` disks and a DB-backed index; the precedence is the
app's rule (:class:`FilingPrecedence`) bound to the incoming release, over a fake of the records of
what is in place. A film whose release in place was chosen later is not filed and its folder stays
as it is; a pack files every episode but the ones a later choice holds, which it names. No record
is « older than anything ». ``precedence=None`` is today's path, which the rest of
``tests/dispatch`` pins unedited.
"""

from __future__ import annotations

import logging
import os
import shutil
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from personalscraper.app.tunnels.model import FiledRelease, FilingPrecedence, FilingUnit, ReleasePrecedence, TunnelId
from personalscraper.conf import ids as CID
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.config import Settings
from personalscraper.core.destruction_port import DestructionPort
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.dispatch import _item, _transfer, _tv
from personalscraper.dispatch._types import DispatchResult
from personalscraper.dispatch.dispatcher import Dispatcher
from personalscraper.dispatch.events import ItemDispatched
from personalscraper.dispatch.filing_signal import listening_for_complete_filing
from personalscraper.dispatch.media_index import IndexEntry, MediaIndex
from personalscraper.indexer.destructive_journal import FAILED_PREFIX, INTENT_PREFIX, OP_DELETE
from personalscraper.reports.reasons import StepReasonCode
from tests._provider_ids import seed_entry, write_id_nfo

_FILM = "tmdb:438631"
_SHOW = "tvdb:403245"
_SEASON = "Saison 01"


class _Records:
    """The records of what is in place, by unit."""

    def __init__(self, *records: FiledRelease) -> None:
        """Hold *records*.

        Args:
            *records: The releases in place.
        """
        self._by_unit = {record.unit: record for record in records}

    def add(self, record: FiledRelease) -> None:
        """Put *record* in place, as another tunnel's filing does.

        Args:
            record: The release now in place.
        """
        self._by_unit[record.unit] = record

    def filed(self, unit: FilingUnit) -> FiledRelease | None:
        """Read the release in place for a unit.

        Args:
            unit: The film or episode.

        Returns:
            Its record, or ``None``.
        """
        return self._by_unit.get(unit)


def _in_place(unit: FilingUnit, name: str, chosen_at: int) -> FiledRelease:
    """A release in place, filed by another tunnel.

    Args:
        unit: What it holds.
        name: Its release line.
        chosen_at: Its choice date.

    Returns:
        The record.
    """
    return FiledRelease(unit, TunnelId("t-in-place"), "b" * 40, name, chosen_at=chosen_at, filed_at=chosen_at + 1)


def _precedence(media_key: str, chosen_at: int, *records: FiledRelease) -> ReleasePrecedence:
    """The rule bound to the incoming release, over *records*.

    Args:
        media_key: The incoming medium's key.
        chosen_at: The incoming release's choice date.
        *records: The releases in place.

    Returns:
        The bound precedence.
    """
    return FilingPrecedence(_Records(*records)).for_release(media_key, chosen_at)


@pytest.fixture(autouse=True)
def _rsync_available() -> None:
    """Skip when rsync is absent: the dispatcher requires it."""
    if shutil.which("rsync") is None:
        pytest.skip("rsync not available on this system")


@pytest.fixture
def disk(tmp_path: Path) -> Path:
    """The one storage disk's root.

    Args:
        tmp_path: The test's directory.

    Returns:
        The root.
    """
    root = tmp_path / "Disk1"
    root.mkdir()
    return root


@pytest.fixture
def config(test_config: Config, disk: Path) -> Config:
    """A config filing movies and shows on one disk, no free-space threshold, the index under the data dir.

    Args:
        test_config: The synthetic config.
        disk: The disk root.

    Returns:
        The config.
    """
    indexer = test_config.indexer.model_copy(update={"db_path": test_config.paths.data_dir / "library.db"})
    thresholds = test_config.thresholds.model_copy(
        update={"min_free_space_staging_gb": 0, "min_free_space_disk_gb": 0.0}
    )
    config = test_config.model_copy(
        update={
            "disks": [DiskConfig(id="disk1", path=disk, categories=[CID.MOVIES, CID.TV_SHOWS])],
            "indexer": indexer,
            "thresholds": thresholds,
        }
    )
    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    return config


def _folder(parent: Path, name: str, files: dict[str, bytes]) -> Path:
    """Create ``parent/name`` holding *files*.

    Args:
        parent: Where.
        name: The folder's name.
        files: Relative path → bytes.

    Returns:
        The folder.
    """
    folder = parent / name
    for rel, data in files.items():
        target = folder / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return folder


def _on_disk(config: Config, disk: Path, category: str, name: str, files: dict[str, bytes]) -> Path:
    """Create and index a medium already in the library.

    Args:
        config: The config.
        disk: The disk root.
        category: Its category.
        name: Its folder's name.
        files: Its files.

    Returns:
        Its folder.
    """
    folder = _folder(disk / config.category(category).folder_name, name, files)
    media_type = "movie" if category == CID.MOVIES else "tvshow"
    db_path = config.indexer.db_path
    assert db_path is not None
    index = MediaIndex(db_path, event_bus=EventBus())
    try:
        seed_entry(
            index, IndexEntry(name=name, disk="disk1", category=category, path=str(folder), media_type=media_type)
        )
    finally:
        index.close()
    # The id the staged medium of the same name carries (``_dispatch``): the identity guard proves them one.
    write_id_nfo(folder, "movie" if media_type == "movie" else "show")
    return folder


def _dispatch(
    config: Config,
    source: Path,
    category: str,
    precedence: ReleasePrecedence | None,
    *,
    dry_run: bool = False,
    events: list[Event] | None = None,
    disk_lock: bool = False,
    destruction: DestructionPort | None = None,
) -> DispatchResult:
    """Dispatch *source* with *precedence* through the dispatcher's entry point for its family.

    Args:
        config: The config.
        source: The staged medium.
        category: Its category.
        precedence: The bound rule, or ``None`` for today's path.
        dry_run: Preview only.
        events: Where the bus's events are collected, if anywhere.
        disk_lock: Hold the destination disk's dispatch lock, as a tunnel's dispatch does.
        destruction: The destructive journal, if any.

    Returns:
        The dispatch result.
    """
    bus = EventBus()
    if events is not None:
        bus.subscribe(Event, events.append)
    if source.is_dir():
        # The id the medium in place of the same name carries (``_on_disk``): the identity guard proves them one.
        write_id_nfo(source, "movie" if category == CID.MOVIES else "show")
    db_path = config.indexer.db_path
    assert db_path is not None
    index = MediaIndex(db_path, event_bus=EventBus())
    dispatcher = Dispatcher(config, Settings(), index, event_bus=bus, dry_run=dry_run, destruction=destruction)
    try:
        if category == CID.MOVIES:
            return dispatcher.dispatch_movie(source, category, disk_lock=disk_lock, precedence=precedence)
        return dispatcher.dispatch_tvshow(source, category, disk_lock=disk_lock, precedence=precedence)
    finally:
        index.close()


# ---------------------------------------------------------------------------
# A film
# ---------------------------------------------------------------------------


def test_a_film_whose_release_in_place_was_chosen_later_is_not_filed(
    config: Config, disk: Path, tmp_path: Path
) -> None:
    """The release in place was chosen after the incoming one: superseded, its winner named, both folders intact."""
    name = "Dune (2021)"
    in_place = _on_disk(config, disk, CID.MOVIES, name, {"Dune (2021).mkv": b"in-place"})
    source = _folder(tmp_path / "staging", name, {"Dune (2021).mkv": b"incoming"})
    events: list[Event] = []

    result = _dispatch(
        config,
        source,
        CID.MOVIES,
        _precedence(_FILM, 100, _in_place(FilingUnit(_FILM), "Dune.2021.2160p.WEB", chosen_at=200)),
        events=events,
    )

    assert result.action == "superseded"
    assert result.winner == "Dune.2021.2160p.WEB"
    assert result.destination == in_place
    assert (in_place / "Dune (2021).mkv").read_bytes() == b"in-place"
    assert (source / "Dune (2021).mkv").read_bytes() == b"incoming"
    assert not [event for event in events if isinstance(event, ItemDispatched)]


def test_a_film_whose_release_in_place_was_chosen_earlier_is_replaced(
    config: Config, disk: Path, tmp_path: Path
) -> None:
    """The release in place was chosen before the incoming one: the film is replaced, as today."""
    name = "Dune (2021)"
    in_place = _on_disk(config, disk, CID.MOVIES, name, {"Dune (2021).mkv": b"in-place"})
    source = _folder(tmp_path / "staging", name, {"Dune (2021).mkv": b"incoming"})

    result = _dispatch(
        config,
        source,
        CID.MOVIES,
        _precedence(_FILM, 300, _in_place(FilingUnit(_FILM), "Dune.2021.1080p", chosen_at=200)),
    )

    assert result.action == "replaced"
    assert result.winner is None
    assert (in_place / "Dune (2021).mkv").read_bytes() == b"incoming"
    assert not source.exists()


def test_a_film_with_no_record_in_place_is_filed(config: Config, disk: Path, tmp_path: Path) -> None:
    """Nothing recorded for the film in place (filed before K4b): it is older than anything, so replaced."""
    name = "Dune (2021)"
    in_place = _on_disk(config, disk, CID.MOVIES, name, {"Dune (2021).mkv": b"in-place"})
    source = _folder(tmp_path / "staging", name, {"Dune (2021).mkv": b"incoming"})

    result = _dispatch(config, source, CID.MOVIES, _precedence(_FILM, 1))

    assert result.action == "replaced"
    assert (in_place / "Dune (2021).mkv").read_bytes() == b"incoming"


def test_a_film_superseded_in_a_dry_run_is_previewed_so(config: Config, disk: Path, tmp_path: Path) -> None:
    """The preview says what the filing would do: superseded, by its winner."""
    name = "Dune (2021)"
    _on_disk(config, disk, CID.MOVIES, name, {"Dune (2021).mkv": b"in-place"})
    source = _folder(tmp_path / "staging", name, {"Dune (2021).mkv": b"incoming"})

    result = _dispatch(
        config,
        source,
        CID.MOVIES,
        _precedence(_FILM, 100, _in_place(FilingUnit(_FILM), "Dune.2021.2160p.WEB", chosen_at=200)),
        dry_run=True,
    )

    assert result.action == "superseded"
    assert result.winner == "Dune.2021.2160p.WEB"


# ---------------------------------------------------------------------------
# A season pack
# ---------------------------------------------------------------------------


def _pack(tmp_path: Path) -> Path:
    """Stage a three-episode pack of season 1, each episode with its NFO.

    Args:
        tmp_path: The test's directory.

    Returns:
        The staged show folder.
    """
    files: dict[str, bytes] = {"tvshow.nfo": b"<tvshow/>"}
    for episode in (1, 2, 3):
        files[f"{_SEASON}/Silo S01E0{episode}.mkv"] = f"pack-e{episode}".encode()
        files[f"{_SEASON}/Silo S01E0{episode}.nfo"] = b"<episodedetails/>"
    return _folder(tmp_path / "staging", "Silo (2023)", files)


def _show_in_place(config: Config, disk: Path) -> Path:
    """The show in the library with its episode 2, filed by a release chosen later than the pack.

    Args:
        config: The config.
        disk: The disk root.

    Returns:
        Its folder.
    """
    return _on_disk(
        config,
        disk,
        CID.TV_SHOWS,
        "Silo (2023)",
        {
            "tvshow.nfo": b"<tvshow/>",
            f"{_SEASON}/Silo S01E02 - The Newer.mkv": b"newer-e2",
            f"{_SEASON}/Silo S01E02 - The Newer.nfo": b"<episodedetails/>",
        },
    )


_NEWER_E2 = _in_place(FilingUnit(_SHOW, 1, 2), "Silo.S01E02.2160p", chosen_at=200)


def test_a_pack_files_every_episode_but_the_one_a_later_choice_holds(
    config: Config, disk: Path, tmp_path: Path
) -> None:
    """The pack over a newer episode 2: episodes 1 and 3 merged, episode 2 left in place and named."""
    in_place = _show_in_place(config, disk)
    source = _pack(tmp_path)

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 100, _NEWER_E2))

    assert result.action == "merged"
    assert result.kept_newer == ((1, 2),)
    assert result.episodes_filed == ((1, 1), (1, 3))
    season = in_place / _SEASON
    assert (season / "Silo S01E01.mkv").read_bytes() == b"pack-e1"
    assert (season / "Silo S01E03.mkv").read_bytes() == b"pack-e3"
    assert (season / "Silo S01E02 - The Newer.mkv").read_bytes() == b"newer-e2"
    assert (season / "Silo S01E02 - The Newer.nfo").exists()
    assert not (season / "Silo S01E02.mkv").exists()
    assert not (season / "Silo S01E02.nfo").exists()
    # The staged pack is consumed by its filing, the episode set aside with it: nothing is left behind.
    assert not source.exists()
    assert [path.name for path in source.parent.iterdir()] == []


def test_a_pack_older_than_nothing_in_place_files_every_episode(config: Config, disk: Path, tmp_path: Path) -> None:
    """No later choice holds any episode: the whole pack is merged, every episode named as filed."""
    in_place = _show_in_place(config, disk)
    source = _pack(tmp_path)

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 300, _NEWER_E2))

    assert result.action == "merged"
    assert result.kept_newer == ()
    assert result.episodes_filed == ((1, 1), (1, 2), (1, 3))
    assert (in_place / _SEASON / "Silo S01E02.mkv").read_bytes() == b"pack-e2"
    assert not (in_place / _SEASON / "Silo S01E02 - The Newer.mkv").exists()


def test_a_pack_every_episode_of_which_is_held_is_superseded(config: Config, disk: Path, tmp_path: Path) -> None:
    """Every episode of the pack is held by a later choice: nothing filed, the pack left staged."""
    in_place = _show_in_place(config, disk)
    source = _pack(tmp_path)
    held = [_in_place(FilingUnit(_SHOW, 1, episode), f"Silo.S01E0{episode}.2160p", 200) for episode in (1, 2, 3)]

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 100, *held))

    assert result.action == "superseded"
    assert result.winner == "Silo.S01E01.2160p"
    assert result.kept_newer == ((1, 1), (1, 2), (1, 3))
    assert sorted(path.name for path in (in_place / _SEASON).iterdir()) == [
        "Silo S01E02 - The Newer.mkv",
        "Silo S01E02 - The Newer.nfo",
    ]
    assert (source / _SEASON / "Silo S01E02.mkv").read_bytes() == b"pack-e2"


def test_a_failed_merge_puts_the_held_episode_back_in_the_pack(
    config: Config, disk: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The merge fails: the staged pack is whole again, the held episode with it, the library unchanged."""
    in_place = _show_in_place(config, disk)
    source = _pack(tmp_path)
    monkeypatch.setattr("personalscraper.dispatch._transfer.rsync", lambda *args, **kwargs: False)

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 100, _NEWER_E2))

    assert result.action == "error"
    assert (source / _SEASON / "Silo S01E02.mkv").read_bytes() == b"pack-e2"
    assert (source / _SEASON / "Silo S01E02.nfo").exists()
    assert sorted(path.name for path in source.parent.iterdir()) == ["Silo (2023)"]
    assert (in_place / _SEASON / "Silo S01E02 - The Newer.mkv").read_bytes() == b"newer-e2"


def test_a_pack_previewed_in_a_dry_run_names_what_it_would_leave(config: Config, disk: Path, tmp_path: Path) -> None:
    """The preview names the episode a later choice holds, and touches neither the pack nor the library."""
    in_place = _show_in_place(config, disk)
    source = _pack(tmp_path)

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 100, _NEWER_E2), dry_run=True)

    assert result.action == "merged"
    assert result.kept_newer == ((1, 2),)
    assert (source / _SEASON / "Silo S01E02.mkv").exists()
    assert not (in_place / _SEASON / "Silo S01E01.mkv").exists()


def test_a_new_show_names_every_episode_it_files(config: Config, tmp_path: Path) -> None:
    """No copy in the library: the pack is moved whole, every episode named as filed."""
    source = _pack(tmp_path)

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 100))

    assert result.action == "moved"
    assert result.episodes_filed == ((1, 1), (1, 2), (1, 3))
    assert result.kept_newer == ()


# ---------------------------------------------------------------------------
# The aside folder: settled whatever the merge does, recovered whatever the dispatch does
# ---------------------------------------------------------------------------


def _aside(source: Path) -> Path:
    """The aside folder of a staged show.

    Args:
        source: The staged show.

    Returns:
        Its hidden sibling.
    """
    return source.parent / f".kept-newer-{source.name}"


def test_a_filed_merge_whose_aside_cannot_be_removed_stays_filed(
    config: Config, disk: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The merge filed, then removing the aside fails: the dispatch answers merged, the folder left and logged."""
    in_place = _show_in_place(config, disk)
    source = _pack(tmp_path)
    real_rmtree = _transfer.force_rmtree

    def _rmtree(path: Path) -> None:
        if path.name.startswith(".kept-newer-"):
            raise OSError("Directory not empty")
        real_rmtree(path)

    monkeypatch.setattr("personalscraper.dispatch._transfer.force_rmtree", _rmtree)

    with caplog.at_level(logging.ERROR, logger="dispatcher.item"):
        result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 100, _NEWER_E2))

    assert result.action == "merged"
    assert result.episodes_filed == ((1, 1), (1, 3))
    assert (in_place / _SEASON / "Silo S01E01.mkv").read_bytes() == b"pack-e1"
    assert (_aside(source) / _SEASON / "Silo S01E02.mkv").read_bytes() == b"pack-e2"
    assert "dispatch.kept_newer_aside_left" in [
        dict(record.msg)["event"] for record in caplog.records if isinstance(record.msg, dict)
    ]


class _Journal:
    """A destruction port keeping ``(op, path, detail, path existed)`` per row."""

    def __init__(self) -> None:
        """Start with no row."""
        self.rows: list[tuple[str, str, str | None, bool]] = []

    def record(
        self, *, op: str, path: Path | str, actor: str, detail: str | None = None, run_uid: str | None = None
    ) -> None:
        """Keep the row.

        Args:
            op: The operation kind.
            path: The path acted on.
            actor: What acted.
            detail: The row's sentence.
            run_uid: The run, unused.
        """
        self.rows.append((op, str(path), detail, Path(path).exists()))

    def reachable(self) -> bool:
        """Answer always.

        Returns:
            True.
        """
        return True


def test_a_filed_merge_journals_the_removal_of_its_aside(config: Config, disk: Path, tmp_path: Path) -> None:
    """The episodes set aside are a staged release's only copy: their removal is journaled, intent first (row 645)."""
    _show_in_place(config, disk)
    source = _pack(tmp_path)
    aside = _aside(source)
    journal = _Journal()

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 100, _NEWER_E2), destruction=journal)

    assert result.action == "merged"
    assert not aside.exists()
    aside_rows = [(op, detail, existed) for op, path, detail, existed in journal.rows if path == str(aside)]
    assert [(op, existed) for op, _detail, existed in aside_rows] == [(OP_DELETE, True), (OP_DELETE, False)]
    assert aside_rows[0][1] is not None and aside_rows[0][1].startswith(INTENT_PREFIX)
    assert aside_rows[1][1] is not None and not aside_rows[1][1].startswith((INTENT_PREFIX, FAILED_PREFIX))


def test_an_aside_whose_removal_fails_closes_its_intent_as_failed(
    config: Config, disk: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The aside cannot be removed: its intent is closed by a ``failed:`` row, the episodes still there."""
    _show_in_place(config, disk)
    source = _pack(tmp_path)
    aside = _aside(source)
    journal = _Journal()
    real_rmtree = _transfer.force_rmtree

    def _rmtree(path: Path) -> None:
        if path.name.startswith(".kept-newer-"):
            raise OSError("Directory not empty")
        real_rmtree(path)

    monkeypatch.setattr("personalscraper.dispatch._transfer.force_rmtree", _rmtree)

    _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 100, _NEWER_E2), destruction=journal)

    details = [detail or "" for op, path, detail, _existed in journal.rows if path == str(aside)]
    assert [d.split(":")[0] for d in details] == ["intent", "failed"]
    assert aside.exists()


def _rmtree_that_always_works(path: Path) -> None:
    """Remove a tree whatever its modes: a removal that never fails.

    Args:
        path: The tree.
    """
    os.chmod(path, 0o700)
    for folder, dirs, _files in os.walk(path):
        for name in dirs:
            os.chmod(os.path.join(folder, name), 0o700)
    shutil.rmtree(path)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a folder of mode 000")
def test_a_put_back_leaves_what_it_cannot_list_or_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """An aside episode behind an unreadable folder, and one whose place is taken, stay in the aside (row 659).

    The removal is made to succeed whatever it is handed, so nothing rests on it failing.
    """
    show = tmp_path / "staging" / "Silo (2023)"
    (show / _SEASON).mkdir(parents=True)
    (show / _SEASON / "Silo S01E02.mkv").write_bytes(b"staged-e2")
    aside = _aside(show)
    (aside / _SEASON).mkdir(parents=True)
    (aside / _SEASON / "Silo S01E02.mkv").write_bytes(b"aside-e2")
    hidden = aside / "Season 02"
    hidden.mkdir()
    (hidden / "Silo S02E01.mkv").write_bytes(b"aside-s2e1")
    journal = _Journal()
    monkeypatch.setattr("personalscraper.dispatch._transfer.force_rmtree", _rmtree_that_always_works)

    hidden.chmod(0)
    try:
        with caplog.at_level(logging.ERROR, logger="dispatcher.item"):
            _item._put_back(aside, show, journal)
    finally:
        if hidden.exists():
            hidden.chmod(0o700)

    assert (aside / _SEASON / "Silo S01E02.mkv").read_bytes() == b"aside-e2"
    assert (hidden / "Silo S02E01.mkv").read_bytes() == b"aside-s2e1"
    assert (show / _SEASON / "Silo S01E02.mkv").read_bytes() == b"staged-e2"
    assert "dispatch.kept_newer_aside_left" in [
        dict(record.msg).get("event") for record in caplog.records if isinstance(record.msg, dict)
    ]


def test_a_put_back_journals_the_removal_of_the_emptied_aside(tmp_path: Path) -> None:
    """Every episode goes back: the emptied aside is removed, an intent row first, then its act (row 659)."""
    show = tmp_path / "staging" / "Silo (2023)"
    (show / _SEASON).mkdir(parents=True)
    aside = _aside(show)
    (aside / _SEASON).mkdir(parents=True)
    (aside / _SEASON / "Silo S01E02.mkv").write_bytes(b"aside-e2")
    journal = _Journal()

    _item._put_back(aside, show, journal)

    assert (show / _SEASON / "Silo S01E02.mkv").read_bytes() == b"aside-e2"
    assert not aside.exists()
    rows = [(op, detail, existed) for op, path, detail, existed in journal.rows if path == str(aside)]
    assert [(op, existed) for op, _detail, existed in rows] == [(OP_DELETE, True), (OP_DELETE, False)]
    assert rows[0][1] is not None and rows[0][1].startswith(INTENT_PREFIX)


def test_a_raising_merge_keeps_its_error_and_leaves_its_aside_named(
    config: Config, disk: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The merge raises: its error surfaces, noted with the aside, which keeps the held episode; nothing goes back."""
    _show_in_place(config, disk)
    source = _pack(tmp_path)
    aside = _aside(source)

    def _merge(*args: object, **kwargs: object) -> bool:
        raise RuntimeError("rsync died")

    monkeypatch.setattr("personalscraper.dispatch._transfer.rsync", _merge)

    with pytest.raises(RuntimeError) as raised:
        _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 100, _NEWER_E2))

    assert raised.value.args == ("rsync died",)
    assert any(str(aside) in note for note in raised.value.__notes__)
    assert (aside / _SEASON / "Silo S01E02.mkv").read_bytes() == b"pack-e2"
    assert not (source / _SEASON / "Silo S01E02.mkv").exists()


def test_an_aside_a_stopped_worker_left_is_filed_with_its_pack(config: Config, disk: Path, tmp_path: Path) -> None:
    """A worker stopped with episode 2 set aside; nothing holds it any more: the pack files whole, the aside gone."""
    in_place = _show_in_place(config, disk)
    source = _pack(tmp_path)
    aside = _aside(source)
    (aside / _SEASON).mkdir(parents=True)
    (aside / _item._NOT_MERGED_MARK).touch()
    for suffix in (".mkv", ".nfo"):
        (source / _SEASON / f"Silo S01E02{suffix}").rename(aside / _SEASON / f"Silo S01E02{suffix}")

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 300, _NEWER_E2))

    assert result.action == "merged"
    assert result.episodes_filed == ((1, 1), (1, 2), (1, 3))
    assert (in_place / _SEASON / "Silo S01E02.mkv").read_bytes() == b"pack-e2"
    assert not aside.exists()


def test_an_aside_a_stopped_worker_left_goes_back_into_a_superseded_pack(
    config: Config, disk: Path, tmp_path: Path
) -> None:
    """A worker stopped with episode 2 set aside; every episode is now held: superseded, the pack whole again."""
    _show_in_place(config, disk)
    source = _pack(tmp_path)
    aside = _aside(source)
    (aside / _SEASON).mkdir(parents=True)
    (aside / _item._NOT_MERGED_MARK).touch()
    (source / _SEASON / "Silo S01E02.mkv").rename(aside / _SEASON / "Silo S01E02.mkv")
    held = [_in_place(FilingUnit(_SHOW, 1, episode), f"Silo.S01E0{episode}.2160p", 200) for episode in (1, 2, 3)]

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 100, *held))

    assert result.action == "superseded"
    assert (source / _SEASON / "Silo S01E02.mkv").read_bytes() == b"pack-e2"
    assert not aside.exists()


# ---------------------------------------------------------------------------
# An aside a put-back left holds its show (row 677)
# ---------------------------------------------------------------------------


def _leftover(source: Path, episode: int) -> Path:
    """Leave in the aside a copy of an episode whose place in the staged show is taken, as a put-back leaves it.

    Args:
        source: The staged show.
        episode: The episode of season 1.

    Returns:
        The aside folder.
    """
    aside = _aside(source)
    (aside / _SEASON).mkdir(parents=True)
    (aside / _SEASON / f"Silo S01E0{episode}.mkv").write_bytes(f"aside-e{episode}".encode())
    return aside


def _assert_waits_on(result: DispatchResult, aside: Path) -> None:
    """The show was not filed: it waits in staging, its reason naming the aside folder.

    Args:
        result: The dispatch result.
        aside: The aside folder.
    """
    assert result.action == "skipped"
    assert result.step_reason is not None
    assert result.step_reason.code.value == "step.dispatch.aside_left"
    assert result.step_reason.params == {"name": "Silo (2023)", "aside": aside.name}


def test_a_leftover_whose_episode_is_held_again_is_never_set_aside_over(
    config: Config, disk: Path, tmp_path: Path
) -> None:
    """The leftover of episode 2 and the pack's episode 2, held again: both stay, bytes intact, the show waits."""
    in_place = _show_in_place(config, disk)
    source = _pack(tmp_path)
    aside = _leftover(source, 2)

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 100, _NEWER_E2))

    _assert_waits_on(result, aside)
    assert (aside / _SEASON / "Silo S01E02.mkv").read_bytes() == b"aside-e2"
    assert (source / _SEASON / "Silo S01E02.mkv").read_bytes() == b"pack-e2"
    assert not (in_place / _SEASON / "Silo S01E01.mkv").exists()


def test_a_leftover_survives_a_merge_that_would_file_beside_a_held_episode(
    config: Config, disk: Path, tmp_path: Path
) -> None:
    """The leftover of episode 1, episode 2 held: the merge would file and remove the aside; the aside stays."""
    in_place = _show_in_place(config, disk)
    source = _pack(tmp_path)
    aside = _leftover(source, 1)

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 100, _NEWER_E2))

    _assert_waits_on(result, aside)
    assert (aside / _SEASON / "Silo S01E01.mkv").read_bytes() == b"aside-e1"
    assert (source / _SEASON / "Silo S01E02.mkv").read_bytes() == b"pack-e2"
    assert not (in_place / _SEASON / "Silo S01E01.mkv").exists()


@pytest.mark.parametrize("tunnel", [True, False], ids=["tunnel", "batch"])
def test_a_leftover_no_episode_holds_keeps_its_show_staged_and_told(
    config: Config, disk: Path, tmp_path: Path, tunnel: bool
) -> None:
    """The leftover of episode 1, nothing held: the show would be filed and the aside hidden for good; it waits."""
    in_place = _show_in_place(config, disk)
    source = _pack(tmp_path)
    aside = _leftover(source, 1)

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 300, _NEWER_E2) if tunnel else None)

    _assert_waits_on(result, aside)
    assert (aside / _SEASON / "Silo S01E01.mkv").read_bytes() == b"aside-e1"
    assert (source / _SEASON / "Silo S01E01.mkv").read_bytes() == b"pack-e1"
    assert not (in_place / _SEASON / "Silo S01E01.mkv").exists()


def test_the_superseded_aside_of_a_filed_merge_is_never_merged_by_the_next_release(
    config: Config, disk: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A filed, its aside (A's superseded episode 2) not removed; B, chosen last, comes: held, the later choice kept."""
    in_place = _show_in_place(config, disk)
    source = _pack(tmp_path)
    real_rmtree = _transfer.force_rmtree

    def _rmtree(path: Path) -> None:
        if path.name.startswith(".kept-newer-"):
            raise OSError("Directory not empty")
        real_rmtree(path)

    monkeypatch.setattr("personalscraper.dispatch._transfer.force_rmtree", _rmtree)
    assert _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 100, _NEWER_E2)).action == "merged"
    monkeypatch.setattr("personalscraper.dispatch._transfer.force_rmtree", real_rmtree)
    aside = _aside(source)
    later = _folder(
        tmp_path / "staging",
        "Silo (2023)",
        {"tvshow.nfo": b"<tvshow/>", f"{_SEASON}/Silo S01E04.mkv": b"b-e4", f"{_SEASON}/Silo S01E04.nfo": b"<e/>"},
    )

    result = _dispatch(config, later, CID.TV_SHOWS, _precedence(_SHOW, 300, _NEWER_E2))

    _assert_waits_on(result, aside)
    assert (aside / _SEASON / "Silo S01E02.mkv").read_bytes() == b"pack-e2"
    assert not (later / _SEASON / "Silo S01E02.mkv").exists()
    assert (in_place / _SEASON / "Silo S01E02 - The Newer.mkv").read_bytes() == b"newer-e2"
    assert not (in_place / _SEASON / "Silo S01E02.mkv").exists()


@pytest.mark.parametrize("tunnel", [True, False], ids=["tunnel", "batch"])
def test_the_aside_of_a_merge_that_never_began_is_put_back_and_filed(
    config: Config, disk: Path, tmp_path: Path, tunnel: bool
) -> None:
    """A worker stopped once episode 2 was set aside, before its merge began: put back, the show whole, then filed."""
    in_place = _show_in_place(config, disk)
    source = _pack(tmp_path)
    aside = _item._set_aside(source, source, frozenset({(1, 2)}))
    assert not (source / _SEASON / "Silo S01E02.mkv").exists()

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 300, _NEWER_E2) if tunnel else None)

    assert result.action == "merged"
    assert (in_place / _SEASON / "Silo S01E02.mkv").read_bytes() == b"pack-e2"
    assert (in_place / _SEASON / "Silo S01E02.nfo").exists()
    assert not aside.exists()
    assert not (in_place / _item._NOT_MERGED_MARK).exists()


class _Stop(BaseException):
    """A stop raised as an exception (SystemExit, KeyboardInterrupt, a cancellation)."""


@pytest.mark.parametrize("dropped", [False, True], ids=["relaunched", "a folder dropped later"])
def test_a_stop_after_the_merge_filed_is_taken_up_and_its_aside_never_goes_back(
    config: Config, disk: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dropped: bool
) -> None:
    """A's merge files, a stop is raised while its staged copy is removed: the next pass says it filed, once.

    The record of the merge proves it: the superseded episode set aside goes with the staged show, never back in it.
    A folder of the show dropped there later is no part of that filing: it waits, and the episode stays out of it.
    """
    in_place = _show_in_place(config, disk)
    source = _pack(tmp_path)
    aside = _aside(source)
    real_rmtree = _transfer.force_rmtree

    def _rmtree(path: Path) -> None:
        real_rmtree(path)
        if path == source:
            raise _Stop("stopped while the filed merge cleaned its staged copy")

    monkeypatch.setattr("personalscraper.dispatch._transfer.force_rmtree", _rmtree)
    with pytest.raises(_Stop) as raised:
        _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 100, _NEWER_E2))
    monkeypatch.setattr("personalscraper.dispatch._transfer.force_rmtree", real_rmtree)
    assert (aside / _SEASON / "Silo S01E02.mkv").read_bytes() == b"pack-e2"
    assert any(str(aside) in note for note in getattr(raised.value, "__notes__", []))
    if dropped:
        episode = f"{_SEASON}/Silo S01E04.mkv"
        later = _folder(tmp_path / "staging", "Silo (2023)", {"tvshow.nfo": b"<tvshow/>", episode: b"e4"})
        _assert_waits_on(_dispatch(config, later, CID.TV_SHOWS, None), aside)
        assert (aside / _SEASON / "Silo S01E02.mkv").read_bytes() == b"pack-e2"
        assert [one.name for one in (later / _SEASON).iterdir()] == ["Silo S01E04.mkv"]
        assert not (in_place / _SEASON / "Silo S01E02.mkv").exists()
        return

    result = _dispatch(config, source, CID.TV_SHOWS, None)

    assert (result.action, result.kept_newer) == ("merged", ((1, 2),))
    assert not aside.exists() and not (source / _SEASON).exists()
    assert (in_place / _SEASON / "Silo S01E02 - The Newer.mkv").read_bytes() == b"newer-e2"
    assert not (in_place / _SEASON / "Silo S01E02.mkv").exists()


def test_an_aside_nothing_proves_unmerged_is_held_untouched(config: Config, disk: Path, tmp_path: Path) -> None:
    """An aside whose episode could go back, but no proof its merge did not complete: held, nothing put back."""
    in_place = _show_in_place(config, disk)
    source = _pack(tmp_path)
    aside = _aside(source)
    (aside / _SEASON).mkdir(parents=True)
    (source / _SEASON / "Silo S01E02.mkv").rename(aside / _SEASON / "Silo S01E02.mkv")

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 300, _NEWER_E2))

    _assert_waits_on(result, aside)
    assert (aside / _SEASON / "Silo S01E02.mkv").read_bytes() == b"pack-e2"
    assert not (source / _SEASON / "Silo S01E02.mkv").exists()
    assert not (in_place / _SEASON / "Silo S01E01.mkv").exists()


# ---------------------------------------------------------------------------
# The precedence asked again under the disk lock
# ---------------------------------------------------------------------------


def test_a_later_choice_filed_while_the_dispatch_waited_for_the_disk_wins(
    config: Config, disk: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B, chosen later, files and records under the real disk lock while A, chosen earlier, waits: A is superseded.

    A asks the precedence before the lock (nothing recorded yet), then waits; B's record trails its
    filing by a moment, so a lock released before the record lets A in first and A files over B.
    """
    name = "Dune (2021)"
    in_place = _on_disk(config, disk, CID.MOVIES, name, {"Dune (2021).mkv": b"before-both"})
    staged_b = _folder(tmp_path / "staging-b", name, {"Dune (2021).mkv": b"newer"})
    staged_a = _folder(tmp_path / "staging-a", name, {"Dune (2021).mkv": b"older"})
    records = _Records()
    b_holds, a_waits = threading.Event(), threading.Event()

    def _record_b(result: object) -> None:
        time.sleep(0.3)
        records.add(
            FiledRelease(FilingUnit(_FILM), TunnelId("t-b"), "b" * 40, "Dune.2021.2160p.WEB", chosen_at=200, filed_at=1)
        )

    real_lock = _item.dispatch_disk_lock

    @contextmanager
    def _lock(disk_id: str, data_dir: Path, **told: Any) -> Iterator[None]:
        if threading.current_thread().name == "tunnel-a":
            a_waits.set()
        with real_lock(disk_id, data_dir, **told):
            if threading.current_thread().name == "tunnel-b":
                b_holds.set()
                assert a_waits.wait(5)
            yield

    monkeypatch.setattr("personalscraper.dispatch._item.dispatch_disk_lock", _lock)
    results: dict[str, DispatchResult] = {}

    def _tunnel(label: str, source: Path, precedence: ReleasePrecedence) -> threading.Thread:
        def _run() -> None:
            results[label] = _dispatch(config, source, CID.MOVIES, precedence, disk_lock=True)

        return threading.Thread(target=_run, name=f"tunnel-{label}")

    tunnel_b = _tunnel("b", staged_b, replace(FilingPrecedence(records).for_release(_FILM, 200), on_filed=_record_b))
    tunnel_a = _tunnel("a", staged_a, FilingPrecedence(records).for_release(_FILM, 100))
    tunnel_b.start()
    assert b_holds.wait(5)
    tunnel_a.start()
    tunnel_b.join(10)
    tunnel_a.join(10)

    assert results["b"].action == "replaced"
    assert results["a"].action == "superseded"
    assert results["a"].winner == "Dune.2021.2160p.WEB"
    assert (in_place / "Dune (2021).mkv").read_bytes() == b"newer"
    assert (staged_a / "Dune (2021).mkv").read_bytes() == b"older"


# ---------------------------------------------------------------------------
# A superseded medium files nothing, so it needs no room
# ---------------------------------------------------------------------------


def test_a_superseded_film_on_a_disk_short_of_room_is_superseded(
    config: Config, disk: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A later choice in place on a full disk: superseded with its winner, not skipped for lack of room."""
    name = "Dune (2021)"
    in_place = _on_disk(config, disk, CID.MOVIES, name, {"Dune (2021).mkv": b"in-place"})
    source = _folder(tmp_path / "staging", name, {"Dune (2021).mkv": b"incoming"})
    real_status = _item.get_disk_status
    monkeypatch.setattr(
        _item, "get_disk_status", lambda disk_config: replace(real_status(disk_config), free_space_gb=0.0)
    )
    monkeypatch.setattr(_item._transfer, "dir_size_gb", lambda path, leave: 0.001)

    result = _dispatch(
        config,
        source,
        CID.MOVIES,
        _precedence(_FILM, 100, _in_place(FilingUnit(_FILM), "Dune.2021.2160p.WEB", chosen_at=200)),
        disk_lock=True,
    )

    assert result.action == "superseded"
    assert result.winner == "Dune.2021.2160p.WEB"
    assert result.needed_gb is None
    assert (in_place / "Dune (2021).mkv").read_bytes() == b"in-place"
    assert (source / "Dune (2021).mkv").read_bytes() == b"incoming"


def test_a_later_choice_that_filled_the_disk_while_the_dispatch_waited_supersedes_it(
    config: Config, disk: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Under the lock the winner is recorded and the disk is full: superseded with its winner, no room asked."""
    name = "Dune (2021)"
    in_place = _on_disk(config, disk, CID.MOVIES, name, {"Dune (2021).mkv": b"newer"})
    source = _folder(tmp_path / "staging", name, {"Dune (2021).mkv": b"older"})
    records = _Records()
    locked: list[str] = []
    real_lock = _item.dispatch_disk_lock

    @contextmanager
    def _lock(disk_id: str, data_dir: Path, **told: Any) -> Iterator[None]:
        with real_lock(disk_id, data_dir, **told):
            # B, chosen later, filed onto this disk and recorded while this dispatch waited.
            records.add(
                FiledRelease(
                    FilingUnit(_FILM), TunnelId("t-b"), "b" * 40, "Dune.2021.2160p.WEB", chosen_at=200, filed_at=1
                )
            )
            locked.append(disk_id)
            yield

    monkeypatch.setattr(_item, "dispatch_disk_lock", _lock)
    monkeypatch.setattr(_item, "_free_space_gb_now", lambda dispatcher, disk_id: 0.0 if locked else 100.0)
    monkeypatch.setattr(_item._transfer, "dir_size_gb", lambda path, leave: 0.001)

    result = _dispatch(config, source, CID.MOVIES, FilingPrecedence(records).for_release(_FILM, 100), disk_lock=True)

    assert locked == ["disk1"]
    assert result.action == "superseded"
    assert result.winner == "Dune.2021.2160p.WEB"
    assert result.needed_gb is None
    assert (in_place / "Dune (2021).mkv").read_bytes() == b"newer"
    assert (source / "Dune (2021).mkv").read_bytes() == b"older"


# ---------------------------------------------------------------------------
# A file covering several episodes
# ---------------------------------------------------------------------------


def _staged_show(tmp_path: Path, *videos: str) -> Path:
    """Stage a show whose season folder holds *videos*, each with its NFO.

    Args:
        tmp_path: The test's directory.
        *videos: The video stems.

    Returns:
        The staged show folder.
    """
    files: dict[str, bytes] = {"tvshow.nfo": b"<tvshow/>"}
    for stem in videos:
        files[f"{_SEASON}/{stem}.mkv"] = stem.encode()
        files[f"{_SEASON}/{stem}.nfo"] = b"<episodedetails/>"
    return _folder(tmp_path / "staging", "Silo (2023)", files)


def test_a_range_pack_over_one_newer_episode_it_covers_is_superseded(
    config: Config, disk: Path, tmp_path: Path
) -> None:
    """One file covers episodes 1 to 3 and a later choice holds 2: the file is left whole, superseded by 2's."""
    in_place = _show_in_place(config, disk)
    source = _staged_show(tmp_path, "Silo S01E01-E03 - Saison 1")

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 100, _NEWER_E2))

    assert result.action == "superseded"
    assert result.winner == "Silo.S01E02.2160p"
    assert result.kept_newer == ((1, 1), (1, 2), (1, 3))
    assert not (in_place / _SEASON / "Silo S01E01-E03 - Saison 1.mkv").exists()


def test_a_double_episode_over_a_newer_second_half_is_left_and_the_rest_filed(
    config: Config, disk: Path, tmp_path: Path
) -> None:
    """``S01E02E03`` and a later choice holds 3: the double is left, both its episodes named, episode 1 filed."""
    in_place = _show_in_place(config, disk)
    source = _staged_show(tmp_path, "Silo S01E01", "Silo S01E02E03")
    newer_e3 = _in_place(FilingUnit(_SHOW, 1, 3), "Silo.S01E03.2160p", chosen_at=200)

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 100, newer_e3))

    assert result.action == "merged"
    assert result.kept_newer == ((1, 2), (1, 3))
    assert result.episodes_filed == ((1, 1),)
    assert (in_place / _SEASON / "Silo S01E01.mkv").exists()
    assert not (in_place / _SEASON / "Silo S01E02E03.mkv").exists()


def test_a_range_pack_names_every_episode_it_covers_as_filed(config: Config, tmp_path: Path) -> None:
    """A new show filed from one file covering 1 to 3, and a bare span 4-5: every covered episode named."""
    source = _staged_show(tmp_path, "Silo S01E01-E03 - Saison 1", "Silo S01E04-05")

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 100))

    assert result.action == "moved"
    assert result.episodes_filed == ((1, 1), (1, 2), (1, 3), (1, 4), (1, 5))


# ---------------------------------------------------------------------------
# The complete filing's signal
# ---------------------------------------------------------------------------


class _RecordingPrecedence:
    """A precedence holding nothing that notes when the filing is recorded."""

    def __init__(self, seen: list[str]) -> None:
        """Note into *seen*.

        Args:
            seen: Where the steps are noted, in order.
        """
        self._seen = seen

    @property
    def brought_by(self) -> dict[str, frozenset[tuple[int, int]]]:
        """Know nothing of what the releases brought.

        Returns:
            Nothing.
        """
        return {}

    def held_by(self, season: int | None, episode: int | None) -> str | None:
        """Hold nothing.

        Args:
            season: Unused.
            episode: Unused.

        Returns:
            ``None``.
        """
        return None

    def filed(self, result: object) -> None:
        """Note the record.

        Args:
            result: Unused.
        """
        self._seen.append("recorded")


def test_a_filing_is_announced_complete_once_moved_and_recorded(config: Config, disk: Path, tmp_path: Path) -> None:
    """The signal comes after the staged folder is gone and the record is made, naming the folder filed into."""
    name = "Dune (2021)"
    in_place = _on_disk(config, disk, CID.MOVIES, name, {"Dune (2021).mkv": b"in-place"})
    source = _folder(tmp_path / "staging", name, {"Dune (2021).mkv": b"incoming"})
    seen: list[str] = []

    def completed(folder: Path) -> None:
        seen.append(f"complete {folder} staged={source.exists()}")

    with listening_for_complete_filing(completed):
        _dispatch(config, source, CID.MOVIES, _RecordingPrecedence(seen))

    assert seen == ["recorded", f"complete {in_place} staged=False"]


@pytest.mark.parametrize("case", ["superseded", "dry_run", "failed_move"])
def test_a_medium_not_filed_is_never_announced_complete(
    config: Config, disk: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    """Outranked, previewed or its move failed: the staging may still be filed, so nothing is announced."""
    name = "Dune (2021)"
    _on_disk(config, disk, CID.MOVIES, name, {"Dune (2021).mkv": b"in-place"})
    source = _folder(tmp_path / "staging", name, {"Dune (2021).mkv": b"incoming"})
    held = [_in_place(FilingUnit(_FILM), "Dune.2021.2160p.WEB", chosen_at=200)] if case == "superseded" else []
    if case == "failed_move":
        monkeypatch.setattr("personalscraper.dispatch._transfer.rsync", lambda *args, **kwargs: False)
    announced: list[Path] = []

    with listening_for_complete_filing(announced.append):
        result = _dispatch(config, source, CID.MOVIES, _precedence(_FILM, 100, *held), dry_run=case == "dry_run")

    assert result.action == {"superseded": "superseded", "dry_run": "replaced", "failed_move": "error"}[case]
    assert announced == []


_SPECIALS = "Saison 00"
_BRIDE, _OPENING = "S00E02 - The Bride", "S00E02 - Opening"


def _specials_in(show: Path) -> dict[str, bytes]:
    """The videos of a show's specials.

    Args:
        show: Its folder.

    Returns:
        Their contents, by name.
    """
    return {one.name: one.read_bytes() for one in sorted((show / _SPECIALS).glob("*.mkv"))}


@pytest.mark.parametrize("precedence", [False, True], ids=["by-hand", "by-a-journey"])
def test_a_special_of_other_words_is_filed_beside_the_one_of_its_number(
    config: Config, disk: Path, tmp_path: Path, precedence: bool
) -> None:
    """The opening song replaced the TV film of its number at the filing: nobody numbers the specials alike."""
    beside = {f"{_SPECIALS}/{_BRIDE}{end}": end.encode() for end in (".mkv", ".nfo", ".fr.srt", "-thumb.jpg")}
    in_place = _on_disk(config, disk, CID.TV_SHOWS, "Silo (2023)", {"tvshow.nfo": b"<tvshow/>", **beside})
    files = {"tvshow.nfo": b"<tvshow/>", f"{_SPECIALS}/{_OPENING}.mkv": b"opening"}
    journal = _Journal()

    result = _dispatch(
        config,
        _folder(tmp_path / "staging", "Silo (2023)", files),
        CID.TV_SHOWS,
        _precedence(_SHOW, 100) if precedence else None,
        destruction=journal,
    )

    assert result.action == "merged"
    assert _specials_in(in_place) == {f"{_BRIDE}.mkv": b".mkv", f"{_OPENING}.mkv": b"opening"}
    assert all((in_place / name).read_bytes() == content for name, content in beside.items())
    assert not [path for _, path, *_ in journal.rows if "The Bride" in path], "nothing is said replaced"
    [said] = result.remarks()
    assert said.code is StepReasonCode.DISPATCH_SPECIAL_KEPT
    assert (said.params["file"], said.params["files"]) == (f"{_OPENING}.mkv", [f"{_BRIDE}.mkv"])


def test_a_special_of_the_same_words_is_replaced_by_the_last_arrival(
    config: Config, disk: Path, tmp_path: Path
) -> None:
    """« Last arrival replaces » stays: the same special, whatever its spelling, is filed once."""
    names = {f"{_SPECIALS}/S00E02 - the bride{end}": b"old" for end in (".mkv", ".nfo")}
    in_place = _on_disk(config, disk, CID.TV_SHOWS, "Silo (2023)", {"tvshow.nfo": b"<tvshow/>", **names})
    source = _folder(tmp_path / "staging", "Silo (2023)", {f"{_SPECIALS}/S00E02 - The Bride !.mkv": b"new"})

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 100))

    assert result.action == "merged"
    assert _specials_in(in_place) == {"S00E02 - The Bride !.mkv": b"new"}
    assert not (in_place / _SPECIALS / "S00E02 - the bride.nfo").exists()
    assert result.remarks() == []


@pytest.mark.parametrize("with_an_episode", [False, True])
def test_a_later_choice_of_a_number_never_costs_another_special(
    config: Config, disk: Path, tmp_path: Path, with_an_episode: bool
) -> None:
    """The later choice held the number: the special staged, another one, was set aside, then deleted with the rest."""
    bride = {f"{_SPECIALS}/{_BRIDE}.mkv": b"bride"}
    in_place = _on_disk(config, disk, CID.TV_SHOWS, "Silo (2023)", {"tvshow.nfo": b"<tvshow/>", **bride})
    files = {
        f"{_SPECIALS}/{_OPENING}.mkv": b"opening",
        f"{_SPECIALS}/{_OPENING}.fr.srt": b"text",
        f"{_SPECIALS}/S00E02 - the bride.mkv": b"older bride",
        f"{_SPECIALS}/S00E02 - the bride.fr.srt": b"older text",
    }
    if with_an_episode:
        files[f"{_SEASON}/S01E01.mkv"] = b"one"
    source = _folder(tmp_path / "staging", "Silo (2023)", files)
    newer = _in_place(FilingUnit(_SHOW, 0, 2), "Silo.S00E02.2160p", chosen_at=200)

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 100, newer))

    assert result.action == "merged"
    assert _specials_in(in_place) == {f"{_BRIDE}.mkv": b"bride", f"{_OPENING}.mkv": b"opening"}
    assert {one.name for one in (in_place / _SPECIALS).glob("*.srt")} == {f"{_OPENING}.fr.srt"}
    assert (0, 2) in result.episodes_filed


def test_a_special_of_other_words_is_news_for_the_library(config: Config, disk: Path, tmp_path: Path) -> None:
    """A filing asks whether it brings anything: by its number alone, another special brought nothing."""
    names = {f"{_SPECIALS}/{_BRIDE}.mkv": b"bride"}
    spec = cast(Any, SimpleNamespace(existing_action="merged"))
    in_place = _folder(disk, "Silo (2023)", names)

    assert _item._what_arrives(spec, _folder(tmp_path / "a", "Silo", {f"{_SPECIALS}/{_OPENING}.mkv": b""}), in_place)[0]
    assert not _item._what_arrives(spec, _folder(tmp_path / "b", "Silo", names), in_place)[0]


@pytest.mark.parametrize(("chosen_at", "after"), [(100, b"newer"), (300, b"staged")])
def test_a_special_without_a_title_is_the_one_of_its_very_name(
    config: Config, disk: Path, tmp_path: Path, chosen_at: int, after: bytes
) -> None:
    """A folder holds one file of a name: the later choice in place is not written over by an older one."""
    name = f"{_SPECIALS}/S00E02.mkv"
    in_place = _on_disk(config, disk, CID.TV_SHOWS, "Silo (2023)", {"tvshow.nfo": b"<tvshow/>", name: b"newer"})
    source = _folder(tmp_path / "staging", "Silo (2023)", {name: b"staged"})
    newer = _in_place(FilingUnit(_SHOW, 0, 2), "Silo.S00E02.2160p", chosen_at=200)

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, chosen_at, newer))

    assert _specials_in(in_place) == {"S00E02.mkv": after}
    assert result.action == ("superseded" if after == b"newer" else "merged")
    assert result.remarks() == []


def _released(name: str) -> bytes:
    """A special's sheet as the scrape writes it, with the name it was released under.

    Args:
        name: The release's name.

    Returns:
        The sheet.
    """
    said = f"<title>The Bride</title><original_filename>{name}</original_filename>"
    return f"<episodedetails>{said}</episodedetails>".encode()


@pytest.mark.parametrize("precedence", [False, True], ids=["by-hand", "by-a-journey"])
@pytest.mark.parametrize(
    ("released", "filed_as"),
    [
        ("Silo.S00E02.1080p.WEB.H264-GRP.mkv", "S00E02 - The Bride (2)"),
        ("Silo.S00E02.The.Making.Of.MULTi.1080p.WEB.H264-GRP.mkv", "S00E02 - The Making Of"),
    ],
    ids=["number-alone", "other-words"],
)
def test_a_special_named_after_its_number_alone_never_replaces_the_one_of_that_title(
    config: Config, disk: Path, tmp_path: Path, precedence: bool, released: str, filed_as: str
) -> None:
    """The provider's title of a number was given to a release that never said it: it replaced the special in place."""
    beside = {f"{_SPECIALS}/{_BRIDE}{end}": end.encode() for end in (".mkv", ".nfo", ".fr.srt", "-thumb.jpg")}
    in_place = _on_disk(config, disk, CID.TV_SHOWS, "Silo (2023)", {"tvshow.nfo": b"<tvshow/>", **beside})
    staged = {".mkv": b"staged", ".nfo": _released(released), ".fr.srt": b"text", "-thumb.jpg": b"image"}
    files = {f"{_SPECIALS}/{_BRIDE}{end}": content for end, content in staged.items()}

    result = _dispatch(
        config,
        _folder(tmp_path / "staging", "Silo (2023)", files),
        CID.TV_SHOWS,
        _precedence(_SHOW, 100) if precedence else None,
    )

    assert result.action == "merged"
    assert all((in_place / name).read_bytes() == content for name, content in beside.items())
    assert {end: (in_place / _SPECIALS / f"{filed_as}{end}").read_bytes() for end in staged} == staged
    [said] = result.remarks()
    assert said.code is StepReasonCode.DISPATCH_SPECIAL_KEPT
    assert (said.params["file"], said.params["files"]) == (f"{filed_as}.mkv", [f"{_BRIDE}.mkv"])


@pytest.mark.parametrize(
    ("released", "in_place_as"),
    [
        ("Silo.S00E02.The.Bride.MULTi.2160p.WEB.H265-GRP.mkv", None),
        ("Silo.S00E02.1080p.WEB.H264-GRP.mkv", "Silo.S00E02.1080p.WEB.H264-GRP.mkv"),
    ],
    ids=["its-release-says-the-title", "the-same-release"],
)
def test_a_special_proved_to_be_the_one_in_place_replaces_it(
    config: Config, disk: Path, tmp_path: Path, released: str, in_place_as: str | None
) -> None:
    """« Last arrival replaces » stays for a special known to be the same one."""
    sheet = _released(in_place_as) if in_place_as else b"<episodedetails/>"
    held = {f"{_SPECIALS}/{_BRIDE}.mkv": b"old", f"{_SPECIALS}/{_BRIDE}.nfo": sheet}
    in_place = _on_disk(config, disk, CID.TV_SHOWS, "Silo (2023)", {"tvshow.nfo": b"<tvshow/>", **held})
    files = {f"{_SPECIALS}/{_BRIDE}.mkv": b"arrived", f"{_SPECIALS}/{_BRIDE}.nfo": _released(released)}

    result = _dispatch(config, _folder(tmp_path / "staging", "Silo (2023)", files), CID.TV_SHOWS, None)

    assert result.action == "merged"
    assert _specials_in(in_place) == {f"{_BRIDE}.mkv": b"arrived"}
    assert result.remarks() == []


def test_a_release_come_again_replaces_its_own_special_not_the_other(
    config: Config, disk: Path, tmp_path: Path
) -> None:
    """Kept beside under a number of its own, it is found again by the name it was released under: no third copy."""
    released = "Silo.S00E02.1080p.WEB.H264-GRP.mkv"
    held = {
        f"{_SPECIALS}/{_BRIDE}.mkv": b"bride",
        f"{_SPECIALS}/{_BRIDE} (2).mkv": b"doubt",
        f"{_SPECIALS}/{_BRIDE} (2).nfo": _released(released),
    }
    in_place = _on_disk(config, disk, CID.TV_SHOWS, "Silo (2023)", {"tvshow.nfo": b"<tvshow/>", **held})
    files = {f"{_SPECIALS}/{_BRIDE}.mkv": b"come again", f"{_SPECIALS}/{_BRIDE}.nfo": _released(released)}

    _dispatch(config, _folder(tmp_path / "staging", "Silo (2023)", files), CID.TV_SHOWS, None)

    assert _specials_in(in_place) == {f"{_BRIDE}.mkv": b"bride", f"{_BRIDE} (2).mkv": b"come again"}


def test_a_doubtful_special_that_cannot_be_renamed_is_not_filed(
    config: Config, disk: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its name kept, it would replace the one in place: the show waits, whole, under its former names."""
    held = {f"{_SPECIALS}/{_BRIDE}.mkv": b"bride"}
    in_place = _on_disk(config, disk, CID.TV_SHOWS, "Silo (2023)", {"tvshow.nfo": b"<tvshow/>", **held})
    files = {f"{_SPECIALS}/{_BRIDE}.mkv": b"staged", f"{_SPECIALS}/{_BRIDE}.nfo": _released("Silo.S00E02.1080p.mkv")}
    source = _folder(tmp_path / "staging", "Silo (2023)", files)
    real = Path.rename

    def refuse(self: Path, target: Path) -> Path:
        """Refuse the sheet's new name.

        Args:
            self: The file.
            target: Its new name.

        Returns:
            The new path.

        Raises:
            OSError: For the sheet given a number.
        """
        if str(target).endswith("(2).nfo"):
            raise OSError("refused")
        return real(self, target)

    monkeypatch.setattr(Path, "rename", refuse)

    result = _dispatch(config, source, CID.TV_SHOWS, None)

    assert (result.action, result.step_reason and result.step_reason.code) == (
        "skipped",
        StepReasonCode.DISPATCH_SPECIAL_NOT_RENAMED,
    )
    assert _specials_in(in_place) == {f"{_BRIDE}.mkv": b"bride"}
    assert {str(one.relative_to(source)) for one in (source / _SPECIALS).iterdir()} == set(files)


def _met(config: Config, disk: Path, tmp_path: Path, held: dict[str, bytes], staged: dict[str, bytes]) -> Path:
    """File specials over a show that holds some.

    Args:
        config: The config.
        disk: The disk.
        tmp_path: The test's directory.
        held: The files of the library's specials, by name.
        staged: Those of the staging's.

    Returns:
        The show's library folder.
    """
    place = {f"{_SPECIALS}/{name}": content for name, content in held.items()}
    in_place = _on_disk(config, disk, CID.TV_SHOWS, "Silo (2023)", {"tvshow.nfo": b"<tvshow/>", **place})
    files = {f"{_SPECIALS}/{name}": content for name, content in staged.items()}
    result = _dispatch(config, _folder(tmp_path / "staging", "Silo (2023)", files), CID.TV_SHOWS, None)
    assert result.action == "merged", result.reason
    return in_place


@pytest.mark.parametrize(
    "sheet",
    [b"<episodedetails><title>The Bri", b"", b"\x00\x01", b"<episodedetails><title>The Bride</title></episodedetails>"],
    ids=["cut", "empty", "binary", "written-before-the-release-was-kept"],
)
def test_a_special_whose_sheet_does_not_say_its_release_replaces_nothing(
    config: Config, disk: Path, tmp_path: Path, sheet: bytes
) -> None:
    """Read as one that says nothing, the sheet let the merge write over the special in place."""
    held = {f"{_BRIDE}.mkv": b"bride", f"{_BRIDE}.nfo": b"<episodedetails/>"}

    in_place = _met(config, disk, tmp_path, held, {f"{_BRIDE}.mkv": b"staged", f"{_BRIDE}.nfo": sheet})

    assert _specials_in(in_place) == {f"{_BRIDE}.mkv": b"bride", f"{_BRIDE} (2).mkv": b"staged"}


@pytest.mark.parametrize(
    "sheet",
    [b"<episodedetails><tit", _released("Silo.S00E02.The.Making.Of.1080p.mkv"), _released("Silo.S00E02.1080p.mkv")],
    ids=["unreadable", "another-title", "a-number-alone"],
)
def test_the_special_in_place_must_be_known_too(config: Config, disk: Path, tmp_path: Path, sheet: bytes) -> None:
    """The staged release says the title both bear; what the one in place was released as does not."""
    held = {f"{_BRIDE}.mkv": b"bride", f"{_BRIDE}.nfo": sheet}
    staged = {f"{_BRIDE}.mkv": b"staged", f"{_BRIDE}.nfo": _released("Silo.S00E02.The.Bride.1080p.mkv")}

    in_place = _met(config, disk, tmp_path, held, staged)

    assert _specials_in(in_place) == {f"{_BRIDE}.mkv": b"bride", f"{_BRIDE} (2).mkv": b"staged"}


def test_a_new_version_of_the_same_special_replaces_it(config: Config, disk: Path, tmp_path: Path) -> None:
    """Two releases, one title in the same words: the last arrival replaces, whatever the provider's title is."""
    filed_as = "S00E02 - Les coulisses"
    held = {f"{filed_as}.mkv": b"old", f"{filed_as}.nfo": _released("Silo.S00E02.The.Making.Of.1080p.WEB-GRP.mkv")}
    again = _released("Silo.S00E02.the.making.of.MULTi.2160p.WEB.H265-OTHER.mkv")

    in_place = _met(config, disk, tmp_path, held, {f"{filed_as}.mkv": b"arrived", f"{filed_as}.nfo": again})

    assert _specials_in(in_place) == {f"{filed_as}.mkv": b"arrived"}


@pytest.mark.parametrize("released", ["Silo.S00E02.2160p.WEB-OTHER.mkv", "S00E02.mkv"], ids=["release", "number"])
def test_two_releases_that_give_no_title_stay_a_doubt(
    config: Config, disk: Path, tmp_path: Path, released: str
) -> None:
    """Neither says which special it is, even under one bare name « S00E02 »: both are kept."""
    theirs = "S00E02.mkv" if released == "S00E02.mkv" else "Silo.S00E02.1080p.WEB-GRP.mkv"
    held = {f"{_BRIDE}.mkv": b"bride", f"{_BRIDE}.nfo": _released(theirs)}

    in_place = _met(config, disk, tmp_path, held, {f"{_BRIDE}.mkv": b"staged", f"{_BRIDE}.nfo": _released(released)})

    assert _specials_in(in_place) == {f"{_BRIDE}.mkv": b"bride", f"{_BRIDE} (2).mkv": b"staged"}


@pytest.mark.parametrize(
    ("released", "taken", "filed_as"),
    [
        ("Silo.S00E02.The.Making.Of.1080p.mkv", "S00E02 - The Making Of.fr.srt", "S00E02 - The Bride (2)"),
        ("Silo.S00E02.1080p.mkv", "S00E02 - The Bride (2).fr.srt", "S00E02 - The Bride (3)"),
    ],
)
def test_a_name_taken_in_the_staging_does_not_hold_the_show(
    config: Config, disk: Path, tmp_path: Path, released: str, taken: str, filed_as: str
) -> None:
    """A file left there held it at every pass, under the reason of a folder nobody could read: the next name serves."""
    staged = {f"{_BRIDE}.mkv": b"staged", f"{_BRIDE}.fr.srt": b"text", f"{_BRIDE}.nfo": _released(released)}

    in_place = _met(config, disk, tmp_path, {f"{_BRIDE}.mkv": b"bride"}, {**staged, taken: b"left there"})

    assert _specials_in(in_place) == {f"{_BRIDE}.mkv": b"bride", f"{filed_as}.mkv": b"staged"}
    assert (in_place / _SPECIALS / f"{filed_as}.fr.srt").read_bytes() == b"text"
    assert (in_place / _SPECIALS / taken).read_bytes() == b"left there"


def test_a_special_is_filed_where_its_show_s_folder_is_gone(config: Config, disk: Path, tmp_path: Path) -> None:
    """A later choice held its number in a folder nobody finds any more: the staged one is the only copy."""
    source = _folder(tmp_path / "staging", "Silo (2023)", {f"{_SPECIALS}/{_OPENING}.mkv": b"opening"})
    in_place = _on_disk(config, disk, CID.TV_SHOWS, "Silo (2023)", {f"{_SPECIALS}/{_BRIDE}.mkv": b"bride"})
    shutil.rmtree(in_place)
    newer = _in_place(FilingUnit(_SHOW, 0, 2), "Silo.S00E02.2160p", chosen_at=200)

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 100, newer))

    assert result.action in ("moved", "merged"), result.reason
    assert result.destination is not None
    assert _specials_in(result.destination) == {f"{_OPENING}.mkv": b"opening"}


def test_a_library_special_stays_when_the_staged_one_of_its_words_is_not_filed(tmp_path: Path) -> None:
    """The release kept back in the staging sent the library's special away, and nothing took its place."""
    source = _folder(
        tmp_path / "staging",
        "Silo (2023)",
        {f"{_SPECIALS}/S00E02 - the bride.mkv": b"left", f"{_SPECIALS}/{_OPENING}.mkv": b"opening"},
    )
    library = _folder(tmp_path / "library", "Silo (2023)", {f"{_SPECIALS}/{_BRIDE}.mkv": b"bride"})
    leave = frozenset({Path(_SPECIALS) / "S00E02 - the bride.mkv"})

    impact = _item._merge_impact(source, library, leave)
    _tv.purge_episode_conflicts(source, library, tmp_path / "backup", leave)

    assert impact == ([], frozenset())
    assert _specials_in(library) == {f"{_BRIDE}.mkv": b"bride"}
