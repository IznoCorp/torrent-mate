"""A library folder renamed takes with it its seeding records and every journey that filed into it, or neither."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.model import Tunnel, TunnelId
from personalscraper.conf.models.acquire import AcquireConfig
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
    """An ``app.db`` holding two journeys filed in one folder, one of them its correction, and one filed elsewhere.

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
    for name in ("filed", "corrected", "other"):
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
    """The correction's own journey followed alone: the filing's kept a path where nothing is any more."""
    old, new = tmp_path / "Nebula (2021)", tmp_path / "Nebula (2022)"

    rename_filed(old, new, _records(tmp_path, store))

    assert new.is_dir()
    assert _paths(journeys) == {
        "filed": ("/staging/Nebula", str(new)),
        "corrected": (str(new), str(new)),
        "other": ("/staging/Else", f"{old} II"),
    }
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
