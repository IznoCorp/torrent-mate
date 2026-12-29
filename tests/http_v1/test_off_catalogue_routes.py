"""The episodes the catalogue does not know, over the wire: read, said right, renamed, queued while held, undone."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from personalscraper.acquire.catalogue import CatalogueStore
from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acts import service as acts_module
from personalscraper.app.supervisor.worker import FAILED_EXIT
from personalscraper.conf.models.config import Config
from personalscraper.indexer.db import indexer_lock
from personalscraper.lock import library_folder_lock
from tests.http_v1.test_acts_routes import _acts, _run
from tests.unit.app.library.world import FixtureIndex, catalogued

_RIGHTS = frozenset({Right.LIBRARY_RESCRAPE, Right.LIBRARY_READ})
_REF = {"provider": "tvdb", "providerId": "501"}
_QUEUE = "/library/off-catalogue"
_TARGET = {"season": 1, "episode": 5, "lastEpisode": 5}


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

    def held(self) -> AbstractContextManager[None]:
        """Hold the show's folder, as a dispatch filing into it does.

        Returns:
            The hold.
        """
        return library_folder_lock(self.folder, self.config.paths.data_dir, timeout=0)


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
    monkeypatch.setattr(acts_module, "DIRECT_WAIT_S", 0.0)
    root = tmp_path / "Disk1" / "medias"
    mounts = {root.parent.resolve(), Path("/")}
    monkeypatch.setattr(os.path, "ismount", lambda path: Path(path) in mounts)
    store = build_acquire_store(test_config.acquire)
    try:
        store.seed.list_unreleased()
    finally:
        store.close()
    catalogue = CatalogueStore(Path(test_config.acquire.db_path))
    catalogued(catalogue, "tvdb", "501", {1: [date(2020, 1, 1)] * 10})
    catalogue.close()
    laid = _Orbit(test_config, root)
    yield laid
    laid.index.conn.close()


def _seen(client: TestClient, file_id: int) -> str:
    """The preview of the correction, and what its confirmation gives back.

    Args:
        client: The client.
        file_id: The file.

    Returns:
        Its ``seen``.
    """
    answer = client.get(f"{_QUEUE}/{file_id}/correction", params=_TARGET)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["block"] is None, body
    assert [one["before"] for one in body["renames"]] == ["S01E12 - Wrong.mkv", "S01E12 - Wrong.fr.srt"]
    return str(body["seen"])


def _shown(client: TestClient) -> dict[str, str]:
    """What the page gives back of the one correction it lists.

    Args:
        client: The client.

    Returns:
        The request's body.
    """
    [correction] = client.get(_QUEUE).json()["corrections"]
    return {"seen": str(correction["seen"])}


def _correct(client: TestClient, file_id: int, seen: str) -> Any:
    """Confirm it.

    Args:
        client: The client.
        file_id: The file.
        seen: The preview's.

    Returns:
        The response.
    """
    return client.post(f"{_QUEUE}/{file_id}/correct", json={**_TARGET, "seen": seen})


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
    assert (answered["shows"], answered["compared"], answered["uncompared"]) == ([], 1, 0)
    assert [(one["ref"], one["files"][0]["episode"]) for one in answered["accepted"]] == [(_REF, 12)]
    client.post(f"{_QUEUE}/accept", json={"episodes": [episode], "accepted": False})

    assert len(client.get(_QUEUE).json()["shows"]) == 1
    assert orbit.names() == ["S01E12 - Wrong.fr.srt", "S01E12 - Wrong.mkv"]


def test_a_correction_is_done_at_once_and_undone(v1_client: Callable[..., TestClient], orbit: _Orbit) -> None:
    """The video and its subtitle take the new name, then their old one."""
    client = v1_client(rights=_RIGHTS)
    answer = _correct(client, orbit.file_id, _seen(client, orbit.file_id))

    assert answer.status_code == 200, answer.text
    assert (answer.json()["status"], answer.json()["files"]) == ("done", 2)
    assert all(name.startswith("S01E05") for name in orbit.names())
    [correction] = client.get(_QUEUE).json()["corrections"]
    assert (correction["state"], correction["block"], correction["ref"]) == ("corrected", None, _REF)

    undone = client.post(f"{_QUEUE}/corrections/{correction['id']}/undo", json={"seen": correction["seen"]})
    assert undone.json()["status"] == "done", undone.text
    assert orbit.names() == ["S01E12 - Wrong.fr.srt", "S01E12 - Wrong.mkv"]


def test_a_held_folder_queues_the_correction_then_its_undo(
    v1_client: Callable[..., TestClient], test_config: Config, orbit: _Orbit
) -> None:
    """Never « busy »: nothing moves while the folder is held, and each act is done at its turn."""
    client = v1_client(rights=_RIGHTS)
    seen = _seen(client, orbit.file_id)
    with orbit.held():
        first, second = _correct(client, orbit.file_id, seen).json(), _correct(client, orbit.file_id, seen).json()
    assert (first["status"], first["act"]) == ("queued", second["act"])
    assert orbit.names() == ["S01E12 - Wrong.fr.srt", "S01E12 - Wrong.mkv"]
    [act] = _acts(client)
    assert (act["verb"], act["title"], act["state"]) == ("correct_episode", "Orbit", "queued")

    assert _run(client, test_config, act["uid"]) == 0
    assert all(name.startswith("S01E05") for name in orbit.names())

    [correction] = client.get(_QUEUE).json()["corrections"]
    with orbit.held():
        undo = client.post(f"{_QUEUE}/corrections/{correction['id']}/undo", json={"seen": correction["seen"]}).json()
    assert undo["status"] == "queued"
    assert _run(client, test_config, undo["act"]) == 0
    assert orbit.names() == ["S01E12 - Wrong.fr.srt", "S01E12 - Wrong.mkv"]


def test_a_file_changed_while_it_waited_is_refused(
    v1_client: Callable[..., TestClient], test_config: Config, orbit: _Orbit
) -> None:
    """What was confirmed is no longer what is there: nothing is renamed, and the act says it was refused."""
    client = v1_client(rights=_RIGHTS)
    seen = _seen(client, orbit.file_id)
    with orbit.held():
        queued = _correct(client, orbit.file_id, seen).json()
    (orbit.season / "S01E12 - Wrong.en.srt").write_text("filed meanwhile")

    assert _run(client, test_config, queued["act"]) == FAILED_EXIT

    assert all(name.startswith("S01E12") for name in orbit.names())
    [act] = _acts(client)
    assert act["outcome"] == "refused"


def test_an_act_refused_at_its_turn_says_why(
    v1_client: Callable[..., TestClient], test_config: Config, orbit: _Orbit
) -> None:
    """The reason the act would have been refused with at once is the one it carries."""
    client = v1_client(rights=_RIGHTS)
    [correction] = [_correct(client, orbit.file_id, _seen(client, orbit.file_id)).json()["correction"]]
    with orbit.held():
        undo = client.post(f"{_QUEUE}/corrections/{correction}/undo", json=_shown(client)).json()
    (orbit.season / "S01E12 - Wrong.mkv").write_bytes(b"came meanwhile")

    assert _run(client, test_config, undo["act"]) == FAILED_EXIT

    [act] = _acts(client)
    assert (act["outcome"], act["reason"], act["correctionBlock"]) == (
        "refused",
        "library.correction_refused",
        "name_taken",
    )


def test_a_correction_that_cannot_be_undone_is_closed_where_it_stands(
    v1_client: Callable[..., TestClient], orbit: _Orbit
) -> None:
    """One that can still be undone is refused, one whose old name was taken is closed, an unknown one is not found."""
    client = v1_client(rights=_RIGHTS)
    done = _correct(client, orbit.file_id, _seen(client, orbit.file_id)).json()["correction"]
    address = f"{_QUEUE}/corrections/{done}/dismiss"
    body = _shown(client)
    refused = client.post(address, json=body)
    assert (refused.status_code, refused.json()["code"]) == (409, "library.folders_changed")
    (orbit.season / "S01E12 - Wrong.mkv").write_bytes(b"came since")
    [blocked] = client.get(_QUEUE).json()["corrections"]
    assert (blocked["state"], blocked["block"], blocked["closable"]) == ("corrected", "name_taken", True)
    before = orbit.names()

    assert client.post(address, json=body).json() == {"status": "done", "act": None, "correction": done}

    assert client.get(_QUEUE).json()["corrections"] == []
    assert orbit.names() == before


def test_a_correction_undone_elsewhere_is_said_gone_never_the_medium_unknown(
    v1_client: Callable[..., TestClient], orbit: _Orbit
) -> None:
    """Another page undid it: the show is held still, and what is refused is the correction, under its own code."""
    client = v1_client(rights=_RIGHTS)
    done = _correct(client, orbit.file_id, _seen(client, orbit.file_id)).json()["correction"]
    address, body = f"{_QUEUE}/corrections/{done}", _shown(client)
    assert client.post(f"{address}/undo", json=body).status_code == 200
    before = orbit.names()

    for verb in ("undo", "dismiss"):
        late = client.post(f"{address}/{verb}", json=body)
        assert (late.status_code, late.json()["code"]) == (404, "library.correction_gone")
    assert orbit.names() == before


def test_a_queued_closing_or_undo_of_a_correction_gone_meanwhile_ends_truthfully(
    v1_client: Callable[..., TestClient], test_config: Config, orbit: _Orbit
) -> None:
    """There is nothing left to close, which is done; an undo that did not take place is never said done."""
    client = v1_client(rights=_RIGHTS)
    done = _correct(client, orbit.file_id, _seen(client, orbit.file_id)).json()["correction"]
    address, body = f"{_QUEUE}/corrections/{done}", _shown(client)
    with orbit.held():
        undoing = client.post(f"{address}/undo", json=body).json()["act"]
    (orbit.season / "S01E12 - Wrong.mkv").write_bytes(b"came since")
    with indexer_lock(Path(test_config.indexer.db_path)):
        closing = client.post(f"{address}/dismiss", json=body).json()["act"]
    assert client.post(f"{address}/dismiss", json=body).status_code == 200

    assert (_run(client, test_config, closing), _run(client, test_config, undoing)) == (0, FAILED_EXIT)

    ends = {act["uid"]: (act["outcome"], act["reason"]) for act in _acts(client)}
    assert ends == {
        closing: ("done", "library.correction_gone"),
        undoing: ("refused", "library.correction_gone"),
    }


def test_closing_during_a_scan_waits_its_turn(
    v1_client: Callable[..., TestClient], test_config: Config, orbit: _Orbit
) -> None:
    """The scan writes the index: the closing is queued like every act, listed until then, and done after it."""
    client = v1_client(rights=_RIGHTS)
    done = _correct(client, orbit.file_id, _seen(client, orbit.file_id)).json()["correction"]
    (orbit.season / "S01E12 - Wrong.mkv").write_bytes(b"came since")
    before = orbit.names()

    with indexer_lock(Path(test_config.indexer.db_path)):
        closing = client.post(f"{_QUEUE}/corrections/{done}/dismiss", json=_shown(client)).json()
        assert (closing["status"], closing["correction"]) == ("queued", done)
        [act] = _acts(client)
        assert (act["uid"], act["verb"], act["title"]) == (closing["act"], "close_correction", "Orbit")
        assert len(client.get(_QUEUE).json()["corrections"]) == 1

    assert _run(client, test_config, closing["act"]) == 0
    assert client.get(_QUEUE).json()["corrections"] == []
    assert orbit.names() == before


def test_a_file_that_waits_no_more_is_said_so_never_an_unknown_medium(
    v1_client: Callable[..., TestClient], orbit: _Orbit
) -> None:
    """A preview, then a rename, asked from a page read before the file was corrected elsewhere: both say it."""
    client = v1_client(rights=_RIGHTS)
    seen = _seen(client, orbit.file_id)
    assert _correct(client, orbit.file_id, seen).status_code == 200
    names = orbit.names()

    preview = client.get(f"{_QUEUE}/{orbit.file_id}/correction", params=_TARGET)
    rename = _correct(client, orbit.file_id, seen)

    for late in (preview, rename):
        assert (late.status_code, late.json()["code"]) == (404, "library.file_not_waiting")
    assert orbit.names() == names


def test_an_act_whose_file_is_gone_at_its_turn_is_refused_never_said_done(
    v1_client: Callable[..., TestClient], test_config: Config, orbit: _Orbit
) -> None:
    """The file left the queue meanwhile: nothing was renamed, and the act does not say it was."""
    client = v1_client(rights=_RIGHTS)
    seen = _seen(client, orbit.file_id)
    with orbit.held():
        queued = _correct(client, orbit.file_id, seen).json()
    orbit.index.conn.execute("UPDATE media_file SET deleted_at = 1 WHERE id = ?", (orbit.file_id,))

    assert _run(client, test_config, queued["act"]) == FAILED_EXIT

    [act] = _acts(client)
    assert (act["outcome"], act["reason"]) == ("refused", "library.file_not_waiting")
    assert all(name.startswith("S01E12") for name in orbit.names())


def test_a_name_taken_is_refused_with_its_reason(v1_client: Callable[..., TestClient], orbit: _Orbit) -> None:
    """A file that appeared under the new name since the preview is never overwritten."""
    client = v1_client(rights=_RIGHTS)
    preview = client.get(f"{_QUEUE}/{orbit.file_id}/correction", params=_TARGET).json()
    taken = orbit.season / preview["renames"][0]["after"]
    taken.write_bytes(b"other")

    refused = _correct(client, orbit.file_id, preview["seen"])

    assert refused.status_code == 409
    assert refused.json()["code"] in {"library.correction_refused", "library.folders_changed"}
    assert taken.read_bytes() == b"other"
    assert (orbit.season / "S01E12 - Wrong.mkv").is_file()


def test_the_queue_asks_the_rescrape_right(v1_client: Callable[..., TestClient], orbit: _Orbit) -> None:
    """An account that only reads the library is refused every one of them."""
    client = v1_client(rights=frozenset({Right.LIBRARY_READ}))
    assert client.get(_QUEUE).status_code == 403
    assert _correct(client, orbit.file_id, "s").status_code == 403
    assert client.get(f"{_QUEUE}/{orbit.file_id}/correction", params=_TARGET).status_code == 403
    assert client.post(f"{_QUEUE}/corrections/1/undo", json={"seen": ""}).status_code == 403
    assert client.post(f"{_QUEUE}/corrections/1/dismiss", json={"seen": ""}).status_code == 403
    episode = {"ref": _REF, "season": 1, "episode": 12, "lastEpisode": 12, "name": "S01E12.mkv", "sizeBytes": 1}
    assert client.post(f"{_QUEUE}/accept", json={"episodes": [episode], "accepted": True}).status_code == 403


@pytest.mark.parametrize("act", ["undo", "dismiss"])
def test_a_stale_page_touches_no_other_correction(
    v1_client: Callable[..., TestClient], orbit: _Orbit, act: str
) -> None:
    """A number with what another line showed is refused, and a body that says nothing is no request."""
    client = v1_client(rights=_RIGHTS)
    done = _correct(client, orbit.file_id, _seen(client, orbit.file_id)).json()["correction"]
    after = orbit.names()

    refused = client.post(f"{_QUEUE}/corrections/{done}/{act}", json={"seen": "another line"})

    assert (refused.status_code, refused.json()["code"]) == (409, "library.folders_changed")
    assert client.post(f"{_QUEUE}/corrections/{done}/{act}").status_code == 400
    assert orbit.names() == after
