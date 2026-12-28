"""The episodes the catalogue does not know, over the wire: read, said right, taken back."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from personalscraper.acquire.catalogue import CatalogueStore
from personalscraper.app.accounts.rights import Right
from personalscraper.conf.models.config import Config
from tests.unit.app.library.world import FixtureIndex, catalogued

_RIGHTS = frozenset({Right.LIBRARY_RESCRAPE, Right.LIBRARY_READ})
_REF = {"provider": "tvdb", "providerId": "501"}
_QUEUE = "/library/off-catalogue"


class _Orbit:
    """A show of ten catalogued episodes, and the file of a twelfth.

    Attributes:
        config: The configuration.
        folder: The show's folder.
        season: The season's folder.
        file_id: The file's row.
    """

    def __init__(self, config: Config, root: Path) -> None:
        """Lay it on the disk, in the index and in the catalogue.

        Args:
            config: The configuration.
            root: The disk's media root.
        """
        self.config = config
        self.folder = root / "series" / "Orbit (2020)"
        self.season = self.folder / "Saison 01"
        self.season.mkdir(parents=True)
        library_db = Path(config.indexer.db_path)
        library_db.parent.mkdir(parents=True, exist_ok=True)
        self.index = FixtureIndex(library_db)
        self.index.mount(1, root)
        item = self.index.item("Orbit", kind="show", year=2020, tvdb="501")
        self.index.attribute(item, "dispatch_path", str(self.folder))
        self.index.episodes(item, 1, [12], folder="series/Orbit (2020)/Saison 01")
        [self.file_id] = self.index.conn.execute("SELECT MAX(id) FROM media_file").fetchone()
        self.index.conn.execute("UPDATE media_file SET filename = 'S01E12 - Wrong.mkv' WHERE id = ?", (self.file_id,))
        (self.season / "S01E12 - Wrong.mkv").write_bytes(b"x")
        (self.season / "S01E12 - Wrong.fr.srt").write_text("subtitle")

    def names(self) -> list[str]:
        """The files of the season.

        Returns:
            Their names, sorted.
        """
        return sorted(one.name for one in self.season.iterdir())


@pytest.fixture
def orbit(test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Orbit]:
    """The show, on a faked mounted disk of a production instance, no seeding record held.

    Args:
        test_config: The synthetic config.
        tmp_path: Pytest's temporary directory.
        monkeypatch: Pytest's patcher.

    Yields:
        It.
    """
    monkeypatch.delenv("PERSONALSCRAPER_WEB_ROLE", raising=False)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    root = tmp_path / "Disk1" / "medias"
    mounts = {root.parent.resolve(), Path("/")}
    monkeypatch.setattr(os.path, "ismount", lambda path: Path(path) in mounts)
    catalogue = CatalogueStore(Path(test_config.acquire.db_path))
    catalogued(catalogue, "tvdb", "501", {1: [date(2020, 1, 1)] * 10})
    catalogue.close()
    laid = _Orbit(test_config, root)
    yield laid
    laid.index.conn.close()


def test_a_file_said_right_leaves_the_queue_and_comes_back(v1_client: Callable[..., TestClient], orbit: _Orbit) -> None:
    """No file is touched, whichever way it is answered."""
    client = v1_client(rights=_RIGHTS)
    [show] = client.get(_QUEUE).json()["shows"]
    [file] = show["files"]
    assert (show["ref"], file["id"], file["name"], file["episode"]) == (_REF, orbit.file_id, "S01E12 - Wrong.mkv", 12)

    episode = {"ref": _REF, "season": 1, "episode": 12, "lastEpisode": 12}
    episode |= {"name": file["name"], "sizeBytes": file["sizeBytes"]}
    other = client.post(f"{_QUEUE}/accept", json={"episodes": [episode | {"name": "S01E12.mkv"}], "accepted": True})
    assert (other.status_code, other.json()["code"]) == (409, "library.folders_changed")
    said = client.post(f"{_QUEUE}/accept", json={"episodes": [episode], "accepted": True})
    assert said.json() == {"episodes": 1}
    answered = client.get(_QUEUE).json()
    assert (answered["shows"], answered["uncompared"]) == ([], 0)
    assert [(one["ref"], one["files"][0]["episode"]) for one in answered["accepted"]] == [(_REF, 12)]
    client.post(f"{_QUEUE}/accept", json={"episodes": [episode], "accepted": False})

    assert len(client.get(_QUEUE).json()["shows"]) == 1
    assert orbit.names() == ["S01E12 - Wrong.fr.srt", "S01E12 - Wrong.mkv"]


def test_the_queue_asks_the_rescrape_right(v1_client: Callable[..., TestClient], orbit: _Orbit) -> None:
    """An account that only reads the library is refused the queue and its answer."""
    client = v1_client(rights=frozenset({Right.LIBRARY_READ}))
    episode = {"ref": _REF, "season": 1, "episode": 12, "lastEpisode": 12, "name": "S01E12.mkv", "sizeBytes": 1}

    assert client.get(_QUEUE).status_code == 403
    assert client.post(f"{_QUEUE}/accept", json={"episodes": [episode], "accepted": True}).status_code == 403
