"""Tests for ``scripts/way_back_check.py``: what must hold before the previous version searches again."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from scripts import way_back_check
from tests.unit.app.library.world import FixtureIndex

_SHOW = json.dumps({"tvdb_id": 20001, "tmdb_id": None, "imdb_id": None})
_FILM = json.dumps({"tvdb_id": None, "tmdb_id": 501, "imdb_id": None})


class Versions:
    """The stores of the two versions: a followed show of one episode, held by both."""

    def __init__(self, tmp_path: Path) -> None:
        """Build the four stores.

        Args:
            tmp_path: The test's directory.
        """
        self.v0, self.v1 = tmp_path / "v0", tmp_path / "v1"
        self.libraries: dict[Path, FixtureIndex] = {}
        self.shows: dict[Path, int] = {}
        for data in (self.v0, self.v1):
            data.mkdir()
            index = FixtureIndex(data / "library.db")
            self.libraries[data] = index
            self.shows[data] = index.item("Nebula", kind="show", tvdb="20001")
            index.episodes(self.shows[data], 1, (1,), folder="series/Nebula/Saison 01")
            # The previous version's own columns, the ones both schemas have.
            with sqlite3.connect(data / "acquire.db") as conn:
                conn.executescript(
                    "CREATE TABLE followed_series (id INTEGER PRIMARY KEY, media_ref_json TEXT, title TEXT,"
                    " active INTEGER, kind TEXT);"
                    "CREATE TABLE wanted (id INTEGER PRIMARY KEY, followed_id INTEGER, media_ref_json TEXT, kind TEXT,"
                    " season INTEGER, episode INTEGER, status TEXT);"
                )
                conn.execute("INSERT INTO followed_series VALUES (1, ?, 'Nebula', 1, 'show')", (_SHOW,))
            conn.close()

    def ask(self, data: Path, status: str, *, kind: str = "episode", episode: int | None = 2, ref: str = _SHOW) -> None:
        """Write one request.

        Args:
            data: The version's data folder.
            status: The request's status.
            kind: What it asks.
            episode: Its episode, of season 1.
            ref: Its medium; the followed show's is attached to the follow.
        """
        season = None if kind == "movie" else 1
        with sqlite3.connect(data / "acquire.db") as conn:
            conn.execute(
                "INSERT INTO wanted (followed_id, media_ref_json, kind, season, episode, status) VALUES (?,?,?,?,?,?)",
                (1 if ref == _SHOW else None, ref, kind, season, episode, status),
            )
        conn.close()

    def file(self, data: Path, episode: int = 2, *, deleted: bool = False) -> None:
        """Hold one more episode of season 1.

        Args:
            data: The version's data folder.
            episode: Its number.
            deleted: Whether its file is gone.
        """
        index = self.libraries[data]
        index.episodes(self.shows[data], 1, (episode,), folder="series/Nebula/Saison 01", deleted=deleted)

    def check(self, capsys: pytest.CaptureFixture[str]) -> tuple[int, list[str]]:
        """Run the script.

        Args:
            capsys: Pytest capture fixture.

        Returns:
            Its status and its lines.
        """
        status = way_back_check.main(["--v0-data", str(self.v0), "--v1-data", str(self.v1)])
        return status, capsys.readouterr().out.splitlines()


@pytest.fixture
def versions(tmp_path: Path) -> Versions:
    """The two versions' stores.

    Args:
        tmp_path: The test's directory.

    Returns:
        Them.
    """
    return Versions(tmp_path)


def test_v0_starts_when_its_index_holds_what_v1_filed(versions: Versions, capsys: pytest.CaptureFixture[str]) -> None:
    """The count is said, so that a comparison of nothing is seen."""
    versions.ask(versions.v0, "pending")
    versions.file(versions.v1)
    versions.file(versions.v0)
    status, lines = versions.check(capsys)
    assert status == 0
    assert lines == ["✓ v0 follows or asks for 1 media; its index holds the 2 films and episodes v1 has of them"]


@pytest.mark.parametrize("known", [False, True])
def test_an_episode_v1_filed_stops_v0_until_its_index_ran(
    versions: Versions, capsys: pytest.CaptureFixture[str], known: bool
) -> None:
    """v0's request is open and its index without the file: its next search would download it again."""
    versions.ask(versions.v0, "pending")
    versions.file(versions.v1)
    if known:
        versions.file(versions.v0, deleted=True)
    status, lines = versions.check(capsys)
    assert status == 1
    assert len(lines) == 1
    assert lines[0].startswith("✗ Nebula: v1's library holds S01E02, v0's index does not")
    assert "relink" in lines[0]


def test_a_file_v0_knows_but_ties_to_nothing_stops_it(versions: Versions, capsys: pytest.CaptureFixture[str]) -> None:
    """What v0's full index leaves until its relink: the file is live and its episode is not owned."""
    versions.ask(versions.v0, "pending")
    versions.file(versions.v1)
    versions.file(versions.v0)
    conn = versions.libraries[versions.v0].conn
    conn.execute("UPDATE media_file SET release_id = NULL WHERE id = (SELECT MAX(id) FROM media_file)")
    conn.commit()
    assert versions.check(capsys)[0] == 1


def test_a_film_v1_filed_stops_v0(versions: Versions, capsys: pytest.CaptureFixture[str]) -> None:
    """A film asked alone, without a follow; a request v0 has closed is not searched again."""
    film = versions.libraries[versions.v1].item("Comet", tmdb="501")
    versions.libraries[versions.v1].movie_file(film)
    versions.ask(versions.v0, "done", kind="movie", episode=None, ref=_FILM)
    assert versions.check(capsys)[0] == 0
    versions.ask(versions.v0, "available", kind="movie", episode=None, ref=_FILM)
    status, lines = versions.check(capsys)
    assert status == 1 and len(lines) == 1 and "v0's index does not hold it" in lines[0]


def test_a_release_on_its_way_stops_v0(versions: Versions, capsys: pytest.CaptureFixture[str]) -> None:
    """v0 has no request of that torrent: no index can tell it, v1 files it first."""
    versions.ask(versions.v1, "grabbed")
    status, lines = versions.check(capsys)
    assert status == 1
    assert lines == ["✗ Nebula S01E02 is on its way for v1: v0 would ask for it again: let v1 file it first"]

    versions.file(versions.v1)
    versions.file(versions.v0)
    assert versions.check(capsys)[0] == 0, "filed, the request not closed yet: nothing is on its way"


def test_a_season_on_its_way_stops_v0(versions: Versions, capsys: pytest.CaptureFixture[str]) -> None:
    """A season's release is waited for whole."""
    versions.ask(versions.v1, "grabbed", kind="season", episode=None)
    status, lines = versions.check(capsys)
    assert status == 1 and "Nebula S01 is on its way" in lines[0]


@pytest.mark.parametrize("store", ["v0/library.db", "v1/library.db", "v0/acquire.db", "v1/acquire.db"])
def test_a_store_not_read_proves_nothing(versions: Versions, capsys: pytest.CaptureFixture[str], store: str) -> None:
    """A missing store never reads as « nothing to fear »."""
    path = versions.v0.parent / store
    for index in versions.libraries.values():
        index.conn.close()
    path.rename(path.with_name("elsewhere"))
    status, lines = versions.check(capsys)
    assert status == 1
    assert "nothing is proved" in lines[0]
