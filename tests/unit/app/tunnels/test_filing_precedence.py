"""Unit tests for :class:`FilingPrecedence` — the last chosen wins at filing (K4b P3, DESIGN § 2.8, BK4).

A record newer than the incoming release keeps its place; an older one, an equal one (the later
filing wins a tie) or none lets the incoming file.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.app.store.store import _MIGRATIONS_DIR
from personalscraper.app.tunnels.model import FiledRelease, FilingPrecedence, FilingUnit, Tunnel, TunnelId
from personalscraper.app.tunnels.repository import TunnelRepository
from personalscraper.core.sqlite import apply_migrations, open_db

_EPISODE = FilingUnit("show:tvdb:2", season=1, episode=3)
_FILM = FilingUnit("movie:tmdb:1")


@pytest.fixture
def repository(tmp_path: Path) -> Iterator[TunnelRepository]:
    """A repository over a migrated store, the film and the episode in place, chosen at 100.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The repository.
    """
    conn: sqlite3.Connection = open_db(tmp_path / "app.db")
    apply_migrations(conn, _MIGRATIONS_DIR)
    repository = TunnelRepository(conn)
    repository.save(Tunnel(id=TunnelId("t-in-place"), created_at=50, updated_at=50))
    for unit in (_FILM, _EPISODE):
        repository.record_filed(
            FiledRelease(unit, TunnelId("t-in-place"), None, "In place", chosen_at=100, filed_at=110)
        )
    try:
        yield repository
    finally:
        conn.close()


@pytest.mark.parametrize("unit", [_FILM, _EPISODE], ids=["film", "episode"])
def test_a_newer_choice_in_place_is_not_replaced(repository: TunnelRepository, unit: FilingUnit) -> None:
    """The incoming release was chosen before the one in place: not filed.

    Args:
        repository: The store.
        unit: The unit filed.
    """
    assert FilingPrecedence(repository).files(unit, incoming_chosen_at=99) is False


@pytest.mark.parametrize("unit", [_FILM, _EPISODE], ids=["film", "episode"])
def test_an_older_choice_in_place_is_replaced(repository: TunnelRepository, unit: FilingUnit) -> None:
    """The incoming release was chosen after the one in place: filed.

    Args:
        repository: The store.
        unit: The unit filed.
    """
    assert FilingPrecedence(repository).files(unit, incoming_chosen_at=101) is True


def test_equal_choice_dates_file_the_incoming(repository: TunnelRepository) -> None:
    """A tie: the later filing wins."""
    assert FilingPrecedence(repository).files(_FILM, incoming_chosen_at=100) is True


def test_a_unit_with_no_record_is_filed(repository: TunnelRepository) -> None:
    """Absent = older than anything: another episode, another film, a season with no episode."""
    precedence = FilingPrecedence(repository)
    assert precedence.files(FilingUnit("show:tvdb:2", season=1, episode=4), incoming_chosen_at=0) is True
    assert precedence.files(FilingUnit("movie:tmdb:9"), incoming_chosen_at=0) is True
    assert precedence.files(FilingUnit("show:tvdb:2", season=1), incoming_chosen_at=0) is True


def test_a_release_bound_rule_names_the_newer_release_holding_a_unit(repository: TunnelRepository) -> None:
    """Bound to one incoming release, the rule names the release line a later choice holds a unit with, else none."""
    older = FilingPrecedence(repository).for_release("show:tvdb:2", chosen_at=99)
    newer = FilingPrecedence(repository).for_release("show:tvdb:2", chosen_at=100)
    film = FilingPrecedence(repository).for_release("movie:tmdb:1", chosen_at=99)

    assert older.held_by(1, 3) == "In place"
    assert older.held_by(1, 4) is None
    assert newer.held_by(1, 3) is None
    assert film.held_by(None, None) == "In place"
