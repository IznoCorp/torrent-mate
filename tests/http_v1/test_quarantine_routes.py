"""The staging's quarantine: listed with sizes and origins, emptied entry by entry, never what a torrent needs."""

from __future__ import annotations

import errno
import json
import os
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from personalscraper.api.torrent._base import TorrentItem
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acts import service as acts_module
from personalscraper.app.services import AppServices
from personalscraper.app.supervisor.model import RunKind, RunOptions, RunRequest, RunTrigger
from personalscraper.app.tunnels import quarantine as quarantine_module
from personalscraper.app.tunnels.facts import SharedTorrentClient
from personalscraper.app.tunnels.read_model import media_id_for
from personalscraper.conf.models.config import Config
from personalscraper.conf.staging import folder_name
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.former_files import KEPT_DIR, RECORD
from personalscraper.indexer.destructive_journal import INTENT_PREFIX, list_recent, read_page
from tests.http_v1.test_acts_routes import _acts, _run

_RIGHTS = frozenset({Right.PIPELINE_CONTROL, Right.ACQUISITION_SEE_OTHERS, Right.SYSTEM_VIEW})


@pytest.fixture
def staging(test_config: Config, monkeypatch: pytest.MonkeyPatch) -> Config:
    """A production instance's staging tree and ``app.db``, laid.

    Args:
        test_config: The synthetic config.
        monkeypatch: Pytest's patcher.

    Returns:
        The config.
    """
    monkeypatch.delenv("PERSONALSCRAPER_WEB_ROLE", raising=False)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    for entry in test_config.staging_dirs:
        (test_config.paths.staging_dir / folder_name(entry)).mkdir(parents=True, exist_ok=True)
    test_config.app_db_path.parent.mkdir(parents=True, exist_ok=True)
    ensure_app_schema(test_config.app_db_path)
    return test_config


def _services(client: TestClient) -> AppServices:
    """The services behind a client.

    Args:
        client: The client.

    Returns:
        Its application's services.
    """
    return client.app.state.services  # type: ignore[attr-defined,no-any-return]


def _set_aside(client: TestClient, config: Config, name: str, size: int = 1000) -> tuple[Path, str]:
    """Stage a film, and set it aside through the interface.

    Args:
        client: The client.
        config: The config.
        name: Its folder.
        size: Its video's size.

    Returns:
        Its folder in the quarantine, and the staging directory it was in.
    """
    entry = next(one for one in config.staging_dirs if one.file_type == "movie" and one.role is None)
    folder = config.paths.staging_dir / folder_name(entry) / name
    folder.mkdir(parents=True)
    (folder / "video.mkv").write_bytes(b"x" * size)
    address = f"/staging/media/{media_id_for(f'{folder_name(entry)}/{name}')}"
    answer = client.post(f"{address}/discard", json={"videos": client.get(f"{address}/copies").json()["videos"]})
    assert answer.status_code == 200, answer.text
    return Path(answer.json()["quarantine_path"]), folder_name(entry)


def _entries(client: TestClient) -> list[dict[str, Any]]:
    """What the quarantine is said to hold.

    Args:
        client: The client.

    Returns:
        Its entries.
    """
    answer = client.get("/staging/quarantine")
    assert answer.status_code == 200, answer.text
    listed: list[dict[str, Any]] = answer.json()["entries"]
    return listed


def _delete(client: TestClient, *entries: dict[str, Any]) -> list[dict[str, Any]]:
    """Delete entries, as they were read.

    Args:
        client: The client.
        entries: Them.

    Returns:
        What became of each.
    """
    asked = [{"id": one["id"], "state": one["state"]} for one in entries]
    answer = client.request("DELETE", "/staging/quarantine", json={"entries": asked})
    assert answer.status_code == 200, answer.text
    ends: list[dict[str, Any]] = answer.json()["entries"]
    return ends


class _Scoped:
    """A scoped download client: its own listing leaves out another instance's torrent, the whole one does not."""

    def __init__(self, held: TorrentItem) -> None:
        """Hold one torrent of another instance.

        Args:
            held: It.
        """
        self._held = held

    def get_all_hashes(self) -> set[str]:
        """List its own torrents: none."""
        return set()

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Answer its own torrents: none."""
        return []

    def get_all_hashes_whole(self) -> set[str]:
        """List every torrent."""
        return {self._held.hash}

    def get_by_hashes_whole(self, hashes: set[str]) -> list[TorrentItem]:
        """Answer every torrent asked."""
        return [self._held] if self._held.hash in hashes else []


def _refused(client: TestClient, *entries: dict[str, Any]) -> tuple[int, str]:
    """Delete entries the server is to refuse whole.

    Args:
        client: The client.
        entries: Them.

    Returns:
        The answer's status and code.
    """
    asked = [{"id": one["id"], "state": one["state"]} for one in entries]
    answer = client.request("DELETE", "/staging/quarantine", json={"entries": asked})
    return answer.status_code, answer.json()["code"]


def test_each_entry_says_what_it_was_and_only_the_chosen_ones_go(
    v1_client: Callable[..., TestClient], staging: Config
) -> None:
    """Its name in the staging, its place there, its size; the one not chosen, and the staging, stay."""
    client = v1_client(rights=_RIGHTS)
    heavy, category = _set_aside(client, staging, "Heat (1995)", 5000)
    light, _ = _set_aside(client, staging, "Dune -> Part Two (2024)", 10)

    first, second = _entries(client)
    assert (first["title"], first["origin"], first["sizeBytes"], first["files"], first["kept"]) == (
        "Heat (1995)",
        f"{category}/Heat (1995)",
        5000,
        1,
        None,
    )
    assert first["setAsideAt"] == pytest.approx(time.time(), abs=60)
    assert second["title"] == "Dune -> Part Two (2024)"

    assert _delete(client, first) == [
        {"id": first["id"], "outcome": "deleted", "reason": None, "act": None, "refusal": None}
    ]

    assert not heavy.exists()
    assert (light / "video.mkv").is_file()
    assert [one["id"] for one in _entries(client)] == [second["id"]]
    row, intent = [one for one in list_recent(staging.app_db_path) if one["path"] == str(heavy)]
    assert str(row["detail"]).startswith("Delete quarantined medium: ")
    assert str(intent["detail"]).startswith(INTENT_PREFIX)
    assert str(row["actor"]).startswith("web:") and row["actor"] != "web:", "the journal names no account"
    assert _delete(client, first) == [
        {"id": first["id"], "outcome": "gone", "reason": None, "act": None, "refusal": None}
    ]


@pytest.mark.parametrize("name", ["..", "../001-FILMS", "/etc", "", ".", "sub/inside"])
def test_only_a_child_of_the_quarantine_can_be_named(
    v1_client: Callable[..., TestClient], staging: Config, name: str
) -> None:
    """A path is no name of the listing: nothing outside, above or below an entry is reached."""
    client = v1_client(rights=_RIGHTS)
    aside, _ = _set_aside(client, staging, "Heat (1995)")
    outside = staging.paths.staging_dir / "001-FILMS"
    outside.mkdir(exist_ok=True)

    [end] = _delete(client, {"id": name, "state": _entries(client)[0]["state"]})

    assert end["outcome"] == "gone"
    assert (aside / "video.mkv").is_file()
    assert outside.is_dir()


@pytest.mark.parametrize(
    "where", ["the entry", "a file in it", "a folder above it", "its save folder", "its name's case"]
)
def test_what_a_torrent_has_its_files_in_is_kept(
    v1_client: Callable[..., TestClient], staging: Config, where: str
) -> None:
    """The client is read whole at the act: a torrent whose files are there keeps the entry, whoever's it is."""
    client = v1_client(rights=_RIGHTS)
    aside, _ = _set_aside(client, staging, "Heat (1995)")
    shown = _entries(client)[0]
    assert shown["kept"] is None
    held = TorrentItem(hash="a" * 40, name="video.mkv", size_bytes=1, progress=1.0, state="uploading")
    if where == "its save folder":
        held.save_path = str(aside)
    else:
        held.content_path = {
            "the entry": aside,
            "a file in it": aside / "video.mkv",
            "a folder above it": aside.parent,
            "its name's case": Path(str(aside).upper()),
        }[where]
    _services(client).tunnels.quarantine._torrents = lambda: [held]

    assert _entries(client)[0]["kept"] == "torrent_held"
    [end] = _delete(client, shown)

    assert (end["outcome"], end["reason"]) == ("kept", "torrent_held")
    assert (aside / "video.mkv").is_file()


def test_a_client_that_does_not_answer_deletes_nothing(v1_client: Callable[..., TestClient], staging: Config) -> None:
    """What a torrent needs is not known: the entry stays, and says why."""
    client = v1_client(rights=_RIGHTS)
    aside, _ = _set_aside(client, staging, "Heat (1995)")
    shown = _entries(client)[0]

    def silent() -> list[TorrentItem]:
        """Answer nothing."""
        raise ConnectionError("no answer")

    _services(client).tunnels.quarantine._torrents = silent

    [end] = _delete(client, shown)

    assert (end["outcome"], end["reason"]) == ("kept", "client_unreadable")
    assert (aside / "video.mkv").is_file()


def test_a_file_kept_elsewhere_under_another_name_is_kept(
    v1_client: Callable[..., TestClient], staging: Config, tmp_path: Path
) -> None:
    """A hard link shares its data with a file that may seed: refused, though deleting one name frees nothing."""
    client = v1_client(rights=_RIGHTS)
    aside, _ = _set_aside(client, staging, "Heat (1995)")
    os.link(aside / "video.mkv", tmp_path / "seeding.mkv")

    [end] = _delete(client, _entries(client)[0])

    assert (end["outcome"], end["reason"]) == ("kept", "linked_elsewhere")
    assert (aside / "video.mkv").is_file()


def test_what_changed_since_it_was_shown_is_kept(v1_client: Callable[..., TestClient], staging: Config) -> None:
    """A file arrived in it after the confirmation: nothing goes."""
    client = v1_client(rights=_RIGHTS)
    aside, _ = _set_aside(client, staging, "Heat (1995)")
    shown = _entries(client)[0]
    (aside / "subtitles.srt").write_text("kept by hand")

    [end] = _delete(client, shown)

    assert (end["outcome"], end["reason"]) == ("kept", "changed")
    assert (aside / "subtitles.srt").is_file()


def test_a_link_is_never_followed(v1_client: Callable[..., TestClient], staging: Config, tmp_path: Path) -> None:
    """A link in the quarantine is kept; a quarantine that is itself a link is not read, and nothing is said gone."""
    client = v1_client(rights=_RIGHTS)
    elsewhere = tmp_path / "library"
    elsewhere.mkdir()
    (elsewhere / "film.mkv").write_bytes(b"x")
    quarantine = staging.paths.staging_dir / "_quarantine"
    quarantine.mkdir()
    (quarantine / "link").symlink_to(elsewhere)

    [shown] = _entries(client)
    [end] = _delete(client, shown)
    assert (end["outcome"], end["reason"]) == ("kept", "unreadable")

    (quarantine / "link").unlink()
    quarantine.rmdir()
    quarantine.symlink_to(elsewhere)
    assert _refused(client, {"id": "film.mkv", "state": ""}) == (503, "staging.quarantine_unreadable")
    assert (elsewhere / "film.mkv").is_file()


def test_behind_a_run_the_deletion_waits_then_is_judged_again(
    v1_client: Callable[..., TestClient], staging: Config
) -> None:
    """Never « busy »: queued by the medium's name; what a torrent took meanwhile is kept at its turn."""
    client = v1_client(rights=_RIGHTS)
    one, _ = _set_aside(client, staging, "Heat (1995)", 5000)
    other, _ = _set_aside(client, staging, "Dune (2021)", 10)
    shown = _entries(client)
    assert [entry["deletionQueued"] for entry in shown] == [False, False]
    store = _services(client).app_store
    batch = RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("account-1"), 1000.0)
    batch.admit(os.getpid(), time.time())
    store.runs.insert(batch)

    first, second = _delete(client, *shown)

    assert (first["outcome"], second["outcome"]) == ("queued", "queued")
    assert {act["title"]: act["verb"] for act in _acts(client)} == {
        "Heat (1995)": "delete_quarantined",
        "Dune (2021)": "delete_quarantined",
    }
    # EACH NAMES ITS ENTRY: the end of one goes with it (dev, 2026-12-29).
    assert {act["title"]: act["entry"] for act in _acts(client)} == {entry["title"]: entry["id"] for entry in shown}
    assert one.is_dir() and other.is_dir()
    assert [entry["deletionQueued"] for entry in _entries(client)] == [True, True]
    batch.settle(acts_module.Settlement.SUCCESS, time.time())
    store.runs.save(batch)
    assert _run(client, staging, first["act"]) == 0
    assert not one.exists()
    held = TorrentItem(hash="a" * 40, name="x", size_bytes=1, progress=1.0, state="uploading", content_path=other)
    _services(client).tunnels.quarantine._torrents = lambda: [held]
    _run(client, staging, second["act"])
    assert [(entry["title"], entry["deletionQueued"]) for entry in _entries(client)] == [("Dune (2021)", False)]
    assert other.is_dir()
    ends = {act["title"]: (act["outcome"], act["reason"]) for act in _acts(client)}
    assert ends == {"Heat (1995)": ("done", None), "Dune (2021)": ("kept", "torrent_held")}


def test_a_journal_that_does_not_answer_deletes_nothing(
    v1_client: Callable[..., TestClient], staging: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing goes without its trace."""
    client = v1_client(rights=_RIGHTS)
    aside, _ = _set_aside(client, staging, "Heat (1995)")
    shown = _entries(client)[0]
    monkeypatch.setattr(_services(client).tunnels.quarantine._journal, "reachable", lambda: False)

    answer = client.request(
        "DELETE", "/staging/quarantine", json={"entries": [{"id": shown["id"], "state": shown["state"]}]}
    )

    assert (answer.status_code, answer.json()["code"]) == (503, "library.unavailable")
    assert (aside / "video.mkv").is_file()


def test_a_sandbox_deletes_nothing_outside_its_roots(
    v1_client: Callable[..., TestClient], staging: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In a sandbox, a staging outside its marked roots is refused before anything is read of it."""
    client = v1_client(rights=_RIGHTS)
    aside, _ = _set_aside(client, staging, "Heat (1995)")
    shown = _entries(client)[0]
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "staging")

    answer = client.request(
        "DELETE", "/staging/quarantine", json={"entries": [{"id": shown["id"], "state": shown["state"]}]}
    )

    assert (answer.status_code, answer.json()["code"]) == (403, "instance.forbidden_write")
    assert (aside / "video.mkv").is_file()


def test_reading_it_opens_no_right_to_empty_it(v1_client: Callable[..., TestClient], staging: Config) -> None:
    """Whoever reads Système reads it; only who controls the pipeline deletes."""
    client = v1_client(rights=frozenset({Right.SYSTEM_VIEW}))

    assert _entries(client) == []
    answer = client.request("DELETE", "/staging/quarantine", json={"entries": [{"id": "x", "state": ""}]})

    assert answer.status_code == 403


@pytest.mark.parametrize("why", ["it cannot be listed", "it is a link", "the staging is not there"])
def test_a_quarantine_not_read_is_never_said_empty_nor_its_entries_gone(
    v1_client: Callable[..., TestClient],
    staging: Config,
    tmp_path: Path,
    request: pytest.FixtureRequest,
    why: str,
) -> None:
    """Read as empty, a deletion answered « gone », and an act ended well, with the files still there."""
    client = v1_client(rights=_RIGHTS)
    aside, _ = _set_aside(client, staging, "Heat (1995)")
    [shown] = _entries(client)
    quarantine, elsewhere = aside.parent, tmp_path / "elsewhere"
    batch = RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("account-1"), 1000.0)
    batch.admit(os.getpid(), time.time())
    _services(client).app_store.runs.insert(batch)
    [queued] = _delete(client, shown)
    batch.settle(acts_module.Settlement.SUCCESS, time.time())
    _services(client).app_store.runs.save(batch)
    if why == "it cannot be listed":
        quarantine.chmod(0)
        request.addfinalizer(lambda: quarantine.chmod(0o755))
    elif why == "it is a link":
        quarantine.rename(elsewhere)
        quarantine.symlink_to(elsewhere)
    else:
        staging.paths.staging_dir.rename(elsewhere)

    unread = client.get("/staging/quarantine")

    assert (unread.status_code, unread.json()["code"]) == (503, "staging.quarantine_unreadable")
    assert _refused(client, shown) == (503, "staging.quarantine_unreadable")
    _run(client, staging, queued["act"])
    [act] = _acts(client)
    assert (act["outcome"], act["reason"]) == ("refused", "staging.quarantine_unreadable")


@pytest.mark.parametrize("fails", ["the journal", "app.db"])
def test_a_batch_stopped_midway_answers_what_was_done_and_what_was_not(
    v1_client: Callable[..., TestClient], staging: Config, monkeypatch: pytest.MonkeyPatch, fails: str
) -> None:
    """Two were deleted when the journal failed on the third: refused whole, the screen said nothing was deleted."""
    client = v1_client(rights=_RIGHTS)
    folders = [_set_aside(client, staging, name, 100 - at)[0] for at, name in enumerate(["A", "B", "C", "D"])]
    shown = _entries(client)
    quarantine = _services(client).tunnels.quarantine
    if fails == "the journal":
        answers = iter([True, True, False])
        monkeypatch.setattr(quarantine._journal, "reachable", lambda: next(answers))
    else:
        real, calls = quarantine.delete, iter([True, True, False])

        def delete(*args: Any, **kwargs: Any) -> Any:
            """Delete twice, then find the store locked."""
            if next(calls):
                return real(*args, **kwargs)
            raise sqlite3.OperationalError("database is locked")

        monkeypatch.setattr(quarantine, "delete", delete)

    ends = _delete(client, *shown)

    assert [(end["outcome"], end["refusal"]) for end in ends] == [
        ("deleted", None),
        ("deleted", None),
        ("not_tried", "library.unavailable"),
        ("not_tried", "library.unavailable"),
    ]
    assert [folder.exists() for folder in folders] == [False, False, True, True]


@pytest.mark.parametrize("gone", [True, False])
def test_a_deletion_cut_midway_says_so_and_is_journaled(
    v1_client: Callable[..., TestClient], staging: Config, monkeypatch: pytest.MonkeyPatch, gone: bool
) -> None:
    """Cut by an error: kept, said failed, and the journal's page shows it partial, or not at all when nothing went."""
    client = v1_client(rights=_RIGHTS)
    aside, _ = _set_aside(client, staging, "Heat (1995)")
    (aside / "subtitles.srt").write_text("x")
    [shown] = _entries(client)

    unlink = Path.unlink

    def cut(path: Path, missing_ok: bool = False) -> None:
        """Remove the subtitles or nothing, then fail."""
        if path.parent == aside and (path.name == "video.mkv" or not gone):
            raise OSError("Input/output error")
        unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", cut)

    [end] = _delete(client, shown)

    assert (end["outcome"], end["reason"]) == ("kept", "failed")
    assert (aside / "video.mkv").is_file()
    served = [one for one in read_page(staging.app_db_path, limit=20, offset=0)[1] if one.path == str(aside)]
    assert [(one.partial, one.unconfirmed) for one in served] == ([(True, False)] if gone else [])
    if gone:
        assert served[0].actor.startswith("web:")
        assert _entries(client)[0]["state"] != shown["state"]


def test_a_process_killed_during_the_deletion_leaves_its_trace(
    v1_client: Callable[..., TestClient], staging: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The intent is written before the first file goes: the journal's page shows an act that never ended."""
    client = v1_client(rights=_RIGHTS)
    aside, _ = _set_aside(client, staging, "Heat (1995)")
    [shown] = _entries(client)

    class Killed(BaseException):
        """The process ends here: no handler of the deletion runs."""

    unlink = Path.unlink

    def killed(path: Path, missing_ok: bool = False) -> None:
        """Stop the process at the first file."""
        if path.parent == aside:
            raise Killed
        unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", killed)

    with pytest.raises(BaseException):  # noqa: B017 — the client may wrap it
        _delete(client, shown)

    [left] = [one for one in read_page(staging.app_db_path, limit=20, offset=0)[1] if one.path == str(aside)]
    assert (left.partial, left.unconfirmed) == (False, True)


def test_the_client_wired_in_is_read_whole(
    v1_client: Callable[..., TestClient], staging: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The application's own wiring, no stand-in for the listing: a torrent of another instance keeps the entry."""
    client = v1_client(rights=_RIGHTS)
    aside, _ = _set_aside(client, staging, "Heat (1995)")
    [shown] = _entries(client)
    held = TorrentItem(hash="a" * 40, name="x", size_bytes=1, progress=1.0, state="uploading", content_path=aside)
    whole = SharedTorrentClient(staging.torrent)
    _services(client).tunnels.quarantine._torrents = whole.every

    @contextmanager
    def shared(torrent: object) -> Iterator[object]:
        """Lend a scoped client whose own listing leaves the torrent out."""
        yield _Scoped(held)

    monkeypatch.setattr("personalscraper.app.tunnels.facts.shared_torrent_client", shared)

    [end] = _delete(client, shown)

    assert (end["outcome"], end["reason"]) == ("kept", "torrent_held")
    assert (aside / "video.mkv").is_file()


def test_an_entry_deleted_while_the_list_is_read_is_gone_not_unreadable(
    v1_client: Callable[..., TestClient],
    staging: Config,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Another request empties it between the listing and its reading: it is not shown, and nothing warns."""
    client = v1_client(rights=_RIGHTS)
    gone, _ = _set_aside(client, staging, "Gone (2020)")
    kept, _ = _set_aside(client, staging, "Kept (2021)")
    read = quarantine_module._content_of

    def raced(entry: Path) -> Any:
        if entry == gone and entry.is_dir():
            (entry / "video.mkv").unlink()
            entry.rmdir()
        return read(entry)

    monkeypatch.setattr(quarantine_module, "_content_of", raced)

    assert [one["id"] for one in _entries(client)] == [kept.name]
    assert not any("quarantine.unread" in record.getMessage() for record in caplog.records)


@pytest.mark.parametrize("error", [errno.EIO, errno.EACCES])
def test_an_entry_its_disk_answers_an_error_for_is_kept_and_said_unreadable(
    v1_client: Callable[..., TestClient],
    staging: Config,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: int,
) -> None:
    """Still there, it neither leaves the list nor is said deleted: it says it could not be read, and it warns."""
    client = v1_client(rights=_RIGHTS)
    sick, _ = _set_aside(client, staging, "Sick (2020)")
    [shown] = _entries(client)
    lstat, os_lstat = Path.lstat, os.lstat

    def _path_lstat(self: Path) -> os.stat_result:
        if self == sick:
            raise OSError(error, os.strerror(error), str(self))
        return lstat(self)

    def _os_lstat(path: Any, **kwargs: Any) -> os.stat_result:
        if str(path) == str(sick):
            raise OSError(error, os.strerror(error), str(path))
        return os_lstat(path, **kwargs)

    monkeypatch.setattr(Path, "lstat", _path_lstat)
    monkeypatch.setattr(os, "lstat", _os_lstat)  # what ``os.path.lexists`` asks

    [listed] = _entries(client)
    [end] = _delete(client, shown)

    assert (listed["id"], listed["kept"]) == (sick.name, "unreadable")
    assert (end["outcome"], end["reason"]) == ("kept", "unreadable")
    assert any("quarantine.unread" in record.getMessage() for record in caplog.records)
    assert (sick / "video.mkv").exists()


def _kept_apart(client: TestClient, config: Config, *, mounted: bool = True) -> tuple[Path, Path]:
    """Have a library disk keep the poster a correction moved out of a film's folder.

    Args:
        client: The client.
        config: The config.
        mounted: Whether the library's disks are there.

    Returns:
        The film's folder, and the place.
    """
    disk = config.disks[0].path
    folder, place = disk / "films" / "Heat (1995)", disk / KEPT_DIR / "0123456789ab-Heat (1995)"
    for one in (folder, place):
        one.mkdir(parents=True)
    (folder / "Heat.mkv").write_bytes(b"x" * 1000)
    (place / "Heat-poster.jpg").write_bytes(b"mine")
    told = {"folder": str(folder), "title": "Heat (1995)", "decision": 1, "named": [], "at": 1.0, "done": True}
    (place / RECORD).write_text(json.dumps(told))
    _services(client).tunnels.quarantine._mounted = lambda _disk: mounted
    return folder, place


@pytest.mark.parametrize("may", [False, True])
def test_the_library_s_files_are_deleted_by_who_may_delete_the_library(
    v1_client: Callable[..., TestClient], staging: Config, may: bool
) -> None:
    """Asked with others, they are judged first: refused, nothing of the request goes, and nothing is queued."""
    client = v1_client(rights=_RIGHTS | ({Right.LIBRARY_DELETE} if may else frozenset()))
    aside, _ = _set_aside(client, staging, "Dune (2021)")
    _folder, place = _kept_apart(client, staging)
    shown = _entries(client)
    assert {one["title"]: one["former"] for one in shown} == {"Dune (2021)": False, "Heat (1995)": True}

    if may:
        assert [one["outcome"] for one in _delete(client, *shown)] == ["deleted", "deleted"]
        assert not place.exists()
        return

    assert _refused(client, *shown) == (403, "right.missing")

    assert aside.is_dir() and (place / "Heat-poster.jpg").is_file()
    assert _acts(client) == []


def test_behind_a_run_a_return_waits_its_turn(v1_client: Callable[..., TestClient], staging: Config) -> None:
    """Never « busy »: queued by the medium's name, shown so on its entry, and done once the run ended."""
    client = v1_client(rights=_RIGHTS)
    folder, place = _kept_apart(client, staging)
    [shown] = _entries(client)
    store = _services(client).app_store
    batch = RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("account-1"), 1000.0)
    batch.admit(os.getpid(), time.time())
    store.runs.insert(batch)

    answer = client.post("/staging/quarantine/return", json={"id": shown["id"], "state": shown["state"]})

    assert answer.status_code == 200, answer.text
    queued = answer.json()
    assert (queued["back"], queued["kept"]) == ([], []) and queued["act"]
    assert [(act["title"], act["verb"]) for act in _acts(client)] == [("Heat (1995)", "return_quarantined")]
    [entry] = _entries(client)
    assert (entry["returnQueued"], entry["deletionQueued"]) == (True, False)
    batch.settle(acts_module.Settlement.SUCCESS, time.time())
    store.runs.save(batch)
    _run(client, staging, queued["act"])

    assert (folder / "Heat-poster.jpg").read_bytes() == b"mine"
    assert not place.exists()
    assert [(act["outcome"], act["reason"]) for act in _acts(client)] == [("done", None)]


def test_a_disk_away_is_said_with_the_list(v1_client: Callable[..., TestClient], staging: Config) -> None:
    """What it keeps cannot be listed: without its name, the page called the quarantine empty."""
    client = v1_client(rights=_RIGHTS)
    _kept_apart(client, staging, mounted=False)

    answer = client.get("/staging/quarantine").json()

    assert answer["entries"] == []
    assert answer["disksAway"] == [disk.id for disk in staging.disks]


def test_what_a_correction_moved_says_the_name_the_files_came_from(
    v1_client: Callable[..., TestClient], staging: Config
) -> None:
    """The record's folder bears the NEW name: « medias1:films/New » said the files came from where they did not."""
    client = v1_client(rights=_RIGHTS)
    folder, place = _kept_apart(client, staging)
    told = json.loads((place / RECORD).read_text())
    (place / RECORD).write_text(json.dumps({**told, "title": "Old Heat (1994)"}))

    [shown] = _entries(client)

    assert shown["origin"] == f"Old Heat (1994) (films, {staging.disks[0].id})"
    assert folder.name not in shown["origin"]
