"""A library folder renamed takes with it its seeding records and every journey that filed into it, or neither."""

from __future__ import annotations

import sqlite3
import subprocess
import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.acquire.delete_authority import DeleteAuthority
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.model import Tunnel, TunnelId, TunnelState
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.delete_permit import ALLOW
from personalscraper.core.event_bus import EventBus
from personalscraper.core.filing_port import FiledRecords
from personalscraper.scraper import rename_service
from personalscraper.scraper.rename_service import rename_filed
from personalscraper.scraper.run import filed_records

HASH = "a" * 40


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """A fresh ``acquire.db``.

    Args:
        tmp_path: The test's directory.

    Yields:
        Its store.
    """
    built = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    yield built
    built.close()


@pytest.fixture
def journeys(tmp_path: Path) -> Iterator[AppStore]:
    """An ``app.db`` holding the journeys of one folder and one filed elsewhere.

    One filed the folder, one corrected it before, and one corrects it now, its folder's mark kept until it ends.

    Args:
        tmp_path: The test's directory.

    Yields:
        Its store.
    """
    built = AppStore(tmp_path / "app.db")
    folder = str(tmp_path / "Nebula (2021)")
    for name, staged, filed in (
        ("filed", "/staging/Nebula", folder),
        ("corrected", folder, folder),
        ("other", "/staging/Else", f"{folder} II"),
    ):
        built.tunnels.save(Tunnel(id=TunnelId(name), created_at=1, updated_at=1, staging_path=staged, filed_path=filed))
    running = Tunnel(id=TunnelId("correcting"), created_at=2, updated_at=2, staging_path=folder, filed_path=folder)
    running.state, running.folder_mark = TunnelState.RUNNING, "1:2"
    built.tunnels.save(running)
    yield built
    built.close()


def _paths(journeys: AppStore) -> dict[str, tuple[str | None, str | None]]:
    """Where each journey says its folder is.

    Args:
        journeys: The store.

    Returns:
        ``{journey: (staged path, filed path)}``.
    """
    found = {}
    for name in ("filed", "corrected", "other", "correcting"):
        tunnel = journeys.tunnels.get(TunnelId(name))
        assert tunnel is not None
        found[name] = (tunnel.staging_path, tunnel.filed_path)
    return found


def _records(tmp_path: Path, store: ConcreteAcquireStore) -> FiledRecords:
    """The records a scrape in place is handed, the folder's seeding obligation written.

    Args:
        tmp_path: The test's directory.
        store: The acquire store.

    Returns:
        Them.
    """
    (tmp_path / "Nebula (2021)").mkdir()
    store.seed.add(
        SeedObligation(info_hash=HASH, source_tracker="rivertrack", min_seed_time_s=9, min_ratio=1.0, added_at=1)
    )
    store.seed.set_dispatched_path(HASH, str(tmp_path / "Nebula (2021)"))
    config = SimpleNamespace(app_db_path=tmp_path / "app.db", acquire=SimpleNamespace(db_path=tmp_path / "acquire.db"))
    records = filed_records(config, store)  # type: ignore[arg-type]  # the two paths it reads
    assert records is not None
    return records


def test_every_journey_of_a_folder_follows_its_rename(
    tmp_path: Path, store: ConcreteAcquireStore, journeys: AppStore
) -> None:
    """The folder's other journeys kept a path where nothing is any more; the one that renames it keeps its own."""
    old, new = tmp_path / "Nebula (2021)", tmp_path / "Nebula (2022)"

    rename_filed(old, new, _records(tmp_path, store))

    assert new.is_dir()
    assert _paths(journeys) == {
        "filed": ("/staging/Nebula", str(new)),
        "corrected": (str(new), str(new)),
        "other": ("/staging/Else", f"{old} II"),
        "correcting": (str(old), str(old)),  # started again from the name it began on
    }
    assert store.seed.loosely_filed_at(new) == []  # known, no doubt is left
    assert store.seed.hashes_filed_under(new) == (HASH,)


@pytest.mark.parametrize("failing", ["the rename", "the journeys"])
def test_a_rename_that_fails_moves_no_record(
    failing: str,
    tmp_path: Path,
    store: ConcreteAcquireStore,
    journeys: AppStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A disk that refuses, or an ``app.db`` that cannot be written: the folder keeps its name and all its records."""
    old, new = tmp_path / "Nebula (2021)", tmp_path / "Nebula (2022)"
    records, before = _records(tmp_path, store), _paths(journeys)

    def refuse(*_args: object) -> None:
        raise OSError("refused") if failing == "the rename" else sqlite3.OperationalError("locked")

    if failing == "the rename":
        monkeypatch.setattr(rename_service, "_rename_dir_case_safe", refuse)
    else:
        monkeypatch.setattr("personalscraper.core.filing_port.connect_for_write", refuse)
    with pytest.raises(OSError, match=r"refused|could not follow"):
        rename_filed(old, new, records)

    assert old.is_dir() and not new.exists()
    assert _paths(journeys) == before
    assert store.seed.hashes_filed_under(old) == (HASH,)
    assert store.seed.loosely_filed_at(new) == []


#: Where a process that renames the folder is killed: the function that dies there, once it did its work or before it.
_CUTS = {
    "before the rename": ("rename_service._rename_dir_case_safe", "before"),
    "once renamed": ("rename_service._rename_dir_case_safe", "after"),
    "the journeys written, not the seeding records": ("_SeedSubStore.moving_filed", "commit"),
}


@pytest.mark.parametrize("cut", _CUTS)
def test_a_process_killed_at_any_instant_leaves_the_folder_owed_for(
    cut: str, tmp_path: Path, store: ConcreteAcquireStore, journeys: AppStore
) -> None:
    """Killed for real, whichever name the folder is left with is refused to a deletion, and it is named back whole."""
    old, new = tmp_path / "Nebula (2021)", tmp_path / "Nebula (2022)"
    records, before = _records(tmp_path, store), _paths(journeys)
    script = """
        import os, sys
        from contextlib import contextmanager
        from pathlib import Path
        from types import SimpleNamespace
        from personalscraper.acquire.store import _SeedSubStore, build_acquire_store
        from personalscraper.conf.models.acquire import AcquireConfig
        from personalscraper.scraper import rename_service
        from personalscraper.scraper.run import filed_records

        root, (place, name), when = Path(sys.argv[1]), sys.argv[2].split("."), sys.argv[3]
        owner = {"rename_service": rename_service, "_SeedSubStore": _SeedSubStore}[place]
        real = getattr(owner, name)

        def dies(*args):
            if when == "after":
                real(*args)
            os._exit(137)

        @contextmanager
        def dies_at_its_commit(*args):
            with real(*args):
                yield
                os._exit(137)

        setattr(owner, name, dies_at_its_commit if when == "commit" else dies)
        store = build_acquire_store(AcquireConfig(db_path=root / "acquire.db"))
        config = SimpleNamespace(app_db_path=root / "app.db", acquire=SimpleNamespace(db_path=root / "acquire.db"))
        rename_service.rename_filed(root / "Nebula (2021)", root / "Nebula (2022)", filed_records(config, store))
    """
    ended = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(script), str(tmp_path), *_CUTS[cut]],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert ended.returncode == 137, ended.stderr

    (left,) = [one for one in (old, new) if one.is_dir()]
    assert left == (old if cut == "before the rename" else new)
    assert DeleteAuthority(store, event_bus=EventBus()).may_delete(left) is not ALLOW

    if left == new:
        rename_filed(new, old, records)  # what the correction does first, started again
    assert _paths(journeys) == before
    assert [one.info_hash for one in store.seed.find_active_under(old)] == [HASH]
