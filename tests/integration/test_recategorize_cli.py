"""``library-recategorize``: the media today's rules would file elsewhere, and the move of those named.

Temporary folders, a temporary index, temporary ``app.db`` and ``acquire.db`` only; no provider, no client, no Plex.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.store import build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.library import refiling
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import MaintenanceJob, RunKind, RunRequest, RunTrigger
from personalscraper.conf.environment import StoreName, store_path
from personalscraper.conf.models.config import Config
from personalscraper.config import get_settings
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.indexer.db import indexer_lock
from personalscraper.lock import library_folder_lock
from tests._doubles.write_hold import free_hold
from tests.commands._e2e_helpers import make_synthetic_db, make_test_config_with_db, run_cli

_SHOW = "Les Plongeurs (2001)"
_SEED_HASH = "a" * 40


class Killed(BaseException):
    """A process killed: nothing that catches errors runs on."""


@dataclass
class Library:
    """A temporary library: two disks, one index, one ``acquire.db``, a torrent client and providers of its own."""

    conn: sqlite3.Connection
    config: Config
    roots: dict[int, Path]
    torrents: list[TorrentItem] = field(default_factory=list)
    countries: dict[str, tuple[str, ...]] = field(default_factory=dict)
    asked: list[str] = field(default_factory=list)
    lister: Callable[[], Sequence[TorrentItem]] | None = None
    client: bool = True

    def configured(self) -> Config:
        """The configuration, with or without a torrent client."""
        torrent = self.config.torrent.model_copy(update={"active": "qbittorrent" if self.client else ""})
        return self.config.model_copy(update={"torrent": torrent})

    def folder(self, category: str, name: str = _SHOW, disk: int = 1) -> Path:
        """Where a medium of a category lies."""
        return self.roots[disk] / self.config.category(category).folder_name / name

    def add(
        self,
        name: str = _SHOW,
        *,
        category: str = "tv_shows",
        tvdb: str = "501",
        genres: Sequence[str] = ("Documentary",),
        disk: int = 1,
    ) -> Path:
        """Write one show of one episode, its sheet and its index rows."""
        folder = self.folder(category, name, disk)
        (folder / "Saison 01").mkdir(parents=True)
        (folder / "Saison 01" / "S01E01 - Depart.mkv").write_bytes(b"x" * 64)
        said = "".join(f"<genre>{genre}</genre>" for genre in genres)
        (folder / "tvshow.nfo").write_text(
            f"<tvshow><title>{name[:-7]}</title><uniqueid type='tvdb'>{tvdb}</uniqueid>{said}"
            f'<category source="personalscraper">{category}</category></tvshow>',
            encoding="utf-8",
        )
        item = self.conn.execute(
            "INSERT INTO media_item(kind, title, title_sort, category_id, date_created, date_modified,"
            " external_ids_json) VALUES ('show', ?, ?, ?, 0, 0, ?)",
            (name[:-7], name, category, json.dumps({"tvdb": {"series_id": tvdb, "episode_id": None}})),
        ).lastrowid
        season = self.conn.execute("INSERT INTO season(item_id, number) VALUES (?, 1)", (item,)).lastrowid
        episode = self.conn.execute("INSERT INTO episode(season_id, number) VALUES (?, 1)", (season,)).lastrowid
        release = self.conn.execute("INSERT INTO media_release(episode_id) VALUES (?)", (episode,)).lastrowid
        below = (folder / "Saison 01").relative_to(self.roots[disk]).as_posix()
        path_id = self.conn.execute("INSERT INTO path(disk_id, rel_path) VALUES (?, ?)", (disk, below)).lastrowid
        self.conn.execute(
            "INSERT INTO media_file(release_id, path_id, filename, size_bytes, mtime_ns, oshash, scan_generation,"
            " last_verified_at) VALUES (?, ?, 'S01E01 - Depart.mkv', 64, 0, '0', 1, 1)",
            (release, path_id),
        )
        self.conn.execute(
            "INSERT INTO item_attribute(item_id, key, value) VALUES (?, 'dispatch_path', ?)", (item, str(folder))
        )
        return folder

    def run(self, *args: str, hold: bool = False) -> Any:
        """Run the command over this library, the hand commands' guard stood down unless *hold*."""
        patches = [
            patch("personalscraper.conf.loader.load_config", return_value=self.configured()),
            patch(
                "personalscraper.app.tunnels.facts.SharedTorrentClient.every",
                lambda _client: (self.lister or (lambda: list(self.torrents)))(),
            ),
            patch("personalscraper.commands.library.recategorize._countries_asker", return_value=self._ask),
        ]
        if not hold:
            patches.append(patch("personalscraper.cli_helpers.catalogue_hold.write_hold", new_callable=free_hold))
        for one in patches:
            one.start()
        try:
            return run_cli([*args])
        finally:
            for one in reversed(patches):
                one.stop()

    def _ask(self, kind: str, ids: Any) -> tuple[str, ...] | None:
        self.asked.append(str(ids["tvdb"]))
        return self.countries.get(str(ids["tvdb"]))

    def payload(self, *args: str, code: int = 0) -> dict[str, Any]:
        """Run with ``--format json`` and decode what was printed."""
        result = self.run("--format", "json", "library-recategorize", *args)
        assert result.exit_code == code, result.output
        raw = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout)
        return json.loads(raw[raw.find("{\n") :])

    def said(self, *args: str, code: int = 0) -> str:
        """The lines a terminal would read."""
        result = self.run("library-recategorize", *args)
        assert result.exit_code == code, result.output
        return result.output

    def indexed(self) -> tuple[str, list[str], str]:
        """The one item's category, its directory rows and its recorded folder."""
        (category,) = self.conn.execute("SELECT category_id FROM media_item").fetchone()
        paths = [row[0] for row in self.conn.execute("SELECT rel_path FROM path ORDER BY rel_path")]
        (recorded,) = self.conn.execute("SELECT value FROM item_attribute WHERE key = 'dispatch_path'").fetchone()
        return category, paths, recorded

    def owe(self, folder: Path) -> None:
        """Record a seeding owed on a folder, filed there by a copy, with its journey and its trailer."""
        with closing(build_acquire_store(self.config.acquire)) as store:
            store.seed.add(
                SeedObligation(
                    info_hash=_SEED_HASH,
                    source_tracker="c411",
                    min_seed_time_s=999999,
                    min_ratio=1.0,
                    added_at=int(time.time()),
                    dispatched_path=str(folder),
                )
            )
        with closing(sqlite3.connect(str(self.config.acquire.db_path), isolation_level=None)) as acquire:
            acquire.execute(
                "INSERT INTO staging_provenance(info_hash, dispatch_path) VALUES (?, ?)", (_SEED_HASH, str(folder))
            )
        with closing(sqlite3.connect(str(self.config.app_db_path), isolation_level=None)) as app:
            app.execute(
                "INSERT INTO tunnel(id, state, filed_path, created_at, updated_at) VALUES ('j1', 'done', ?, 0, 0)",
                (str(folder),),
            )
        state = Path(self.config.paths.data_dir) / "trailers_state.json"
        state.write_text(
            json.dumps({"version": 1, "entries": {"tv:tvdb:501": {"media_path": str(folder), "trailer_path": None}}}),
            encoding="utf-8",
        )

    def owed(self) -> list[str]:
        """Where the obligation, the provenance, the journey and the trailer's record say the folder is."""
        with closing(sqlite3.connect(str(self.config.acquire.db_path))) as acquire:
            (obligation,) = acquire.execute("SELECT dispatched_path FROM seed_obligation").fetchone()
            (provenance,) = acquire.execute("SELECT dispatch_path FROM staging_provenance").fetchone()
        with closing(sqlite3.connect(str(self.config.app_db_path))) as app:
            (journey,) = app.execute("SELECT filed_path FROM tunnel").fetchone()
        state = json.loads((Path(self.config.paths.data_dir) / "trailers_state.json").read_text(encoding="utf-8"))
        return [obligation, provenance, journey, state["entries"]["tv:tvdb:501"]["media_path"]]

    def guarded(self, folder: Path) -> bool:
        """Whether the seeding records claim a folder, by an obligation or by a filing that may be there."""
        with closing(sqlite3.connect(str(self.config.acquire.db_path))) as acquire:
            said = acquire.execute(
                "SELECT dispatched_path FROM seed_obligation"
                " UNION SELECT dispatch_path FROM loose_filing WHERE dispatch_path IS NOT NULL"
            ).fetchall()
        return str(folder) in [row[0] for row in said]

    def records(self) -> list[dict[str, Any]]:
        """The moves written down."""
        found = (Path(self.config.paths.data_dir) / refiling.RECORDS_DIR).glob("*.json")
        return sorted((json.loads(one.read_text(encoding="utf-8")) for one in found), key=lambda one: one["at"])


def _tree(folder: Path) -> list[str]:
    return sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*"))


@pytest.fixture
def library(tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch) -> Iterator[Library]:
    """Two mounted disks as temporary folders: the first takes every category tested, the second only series."""
    monkeypatch.setenv("PLEX_TOKEN", "")
    roots = {disk: (tmp_path / f"Disk{disk}" / "medias").resolve() for disk in (1, 2)}
    mounts = {root.parent for root in roots.values()} | {Path("/")}
    monkeypatch.setattr(os.path, "ismount", lambda path: Path(path) in mounts)
    takes = {1: ["tv_shows", "tv_shows_animation", "tv_shows_documentary", "anime"], 2: ["tv_shows"]}
    disks = [
        test_config.disks[0].model_copy(update={"id": f"disk{disk}", "path": root, "categories": takes[disk]})
        for disk, root in roots.items()
    ]
    db_path = make_synthetic_db(tmp_path)
    config = make_test_config_with_db(test_config, db_path).model_copy(update={"disks": disks})
    assert config.acquire.db_path is not None and config.acquire.db_path.is_relative_to(tmp_path)
    assert Path(config.paths.data_dir).is_relative_to(tmp_path)
    Path(config.paths.data_dir).mkdir(parents=True, exist_ok=True)
    build_acquire_store(config.acquire).close()
    ensure_app_schema(config.app_db_path)
    conn = sqlite3.connect(str(db_path), isolation_level=None)
    for disk, root in roots.items():
        root.mkdir(parents=True)
        conn.execute(
            "INSERT INTO disk(id, uuid, label, mount_path, is_mounted) VALUES (?, ?, ?, ?, 1)",
            (disk, f"u{disk}", f"Disk{disk}", str(root)),
        )
    yield Library(conn, config, roots)
    conn.close()


def _way(library: Library, old: str, new: str) -> str:
    return f"{library.config.category(old).folder_name} → {library.config.category(new).folder_name}"


def test_the_listing_groups_by_way_and_changes_nothing(library: Library) -> None:
    """Without a selection: « from → to », size, disk; stored genres ask no provider; nothing is written."""
    folder = library.add()
    library.add("La Maison Verte (1999)", tvdb="502", genres=["Comedy"])
    library.add("Les Phares (2004)", tvdb="503", disk=2)

    found = library.payload()

    way = _way(library, "tv_shows", "tv_shows_documentary")
    [group] = [one for one in found["misfiled_groups"] if one["title"].startswith(way)]
    assert len(group["notes"]) == 2
    assert any("tvdb:501" in note and "Disk1" in note for note in group["notes"])
    assert any("tvdb:503" in note and "another disk" in note for note in group["notes"])
    assert not any("tvdb:502" in note for one in found["misfiled_groups"] for note in one["notes"])
    assert (found["media_to_move"], found["media_not_judged"], library.asked) == (0, 0, [])
    assert folder.is_dir() and library.records() == []


def test_what_cannot_be_judged_is_said(library: Library) -> None:
    """No genre, or a cartoon nobody gives the country of where the country still decides: said, never guessed."""
    library.add("Sans Genre (2000)", tvdb="601", genres=[])

    found = library.payload()

    assert found["media_not_judged"] == 1


def test_a_show_in_either_animated_folder_is_not_listed(library: Library) -> None:
    """The two animated series categories are one: neither folder misfiles a show, and no country is asked."""
    library.add("Les Dessins (2001)", category="anime", tvdb="602", genres=["Animation"])
    library.add("Les Robots (2002)", category="tv_shows_animation", tvdb="603", genres=["Anime", "Animation"])

    found = library.payload()

    notes = [note for group in found["misfiled_groups"] for note in group["notes"]]
    assert not any("tvdb:602" in note or "tvdb:603" in note for note in notes)
    assert (found["media_not_judged"], library.asked) == (0, [])


def test_a_misfiled_cartoon_goes_to_the_animated_series(library: Library) -> None:
    """A cartoon among the series goes to the animated series, an old table naming « anime » or not."""
    library.add("Les Robots (2002)", tvdb="603", genres=["Anime", "Animation"])
    library.add("Une Comédie (2003)", category="anime", tvdb="604", genres=["Comedy"])

    found = library.payload()

    for old, new, ref in (("tv_shows", "tv_shows_animation", "603"), ("anime", "tv_shows", "604")):
        [group] = [one for one in found["misfiled_groups"] if one["title"].startswith(_way(library, old, new))]
        assert f"tvdb:{ref}" in "".join(group["notes"])


def test_a_selection_without_apply_moves_nothing(library: Library) -> None:
    """``--only`` says the move."""
    folder = library.add()

    found = library.payload("--only", "tvdb:501")

    assert found["media_to_move"] == 1 and folder.is_dir() and library.records() == []


def _assert_moved(library: Library) -> None:
    """The folder, and everything naming it, is at the documentaries."""
    old, new = library.folder("tv_shows"), library.folder("tv_shows_documentary")
    assert not old.exists()
    assert _tree(new) == ["Saison 01", "Saison 01/S01E01 - Depart.mkv", "tvshow.nfo"]
    category, paths, recorded = library.indexed()
    assert (category, recorded) == ("tv_shows_documentary", str(new))
    assert paths == [(new / "Saison 01").relative_to(library.roots[1]).as_posix()]
    assert library.owed() == [str(new)] * 4
    assert '<category source="personalscraper">tv_shows_documentary</category>' in (new / "tvshow.nfo").read_text()
    assert [one["state"] for one in library.records()][-1] == "done"


def _assert_back(library: Library) -> None:
    """Everything is as before the move."""
    old = library.folder("tv_shows")
    assert not library.folder("tv_shows_documentary").exists()
    assert _tree(old) == ["Saison 01", "Saison 01/S01E01 - Depart.mkv", "tvshow.nfo"]
    category, paths, recorded = library.indexed()
    assert (category, recorded) == ("tv_shows", str(old))
    assert paths == [(old / "Saison 01").relative_to(library.roots[1]).as_posix()]
    assert library.owed() == [str(old)] * 4
    assert '<category source="personalscraper">tv_shows</category>' in (old / "tvshow.nfo").read_text()


def test_apply_moves_the_folder_and_what_names_it(library: Library) -> None:
    """Folder, index, obligation, provenance, journey, sheet, trailer record and journal; only the one named."""
    folder = library.add()
    other = library.add("Les Phares (2004)", tvdb="503")
    library.owe(folder)

    done = library.payload("--only", "tvdb:501", "--apply")

    assert done["media_moved"] == 1
    assert other.is_dir()
    new = library.folder("tv_shows_documentary")
    assert not folder.exists() and new.is_dir()
    assert library.owed() == [str(new)] * 4
    with closing(sqlite3.connect(str(library.config.app_db_path))) as app:
        journal = app.execute("SELECT op, path FROM destructive_op ORDER BY id").fetchall()
    assert journal == [("move", str(folder))] * 2
    again = library.payload("--only", "tvdb:501", "--apply", code=1)
    assert again["media_moved"] == 0


def test_apply_leaves_the_index_at_the_new_place(library: Library) -> None:
    """The directory rows, the category and the recorded folder."""
    library.owe(library.add())

    library.payload("--only", "tvdb:501", "--apply")

    _assert_moved(library)


def _target_taken(library: Library, folder: Path) -> None:
    library.folder("tv_shows_documentary", _SHOW.upper()).mkdir(parents=True)


def _journey(library: Library, folder: Path) -> None:
    with closing(sqlite3.connect(str(library.config.app_db_path), isolation_level=None)) as app:
        app.execute(
            "INSERT INTO tunnel(id, state, media_key, created_at, updated_at)"
            " VALUES ('j2', 'running', 'tvdb:501', 0, 0)"
        )


def _seeds_inside(library: Library, folder: Path) -> None:
    library.torrents.append(_torrent(folder.parent, folder / "Saison 01"))


def _seeds_above(library: Library, folder: Path) -> None:
    library.torrents.append(_torrent(folder.parent, folder))


def _torrent(save: Path, content: Path) -> TorrentItem:
    return TorrentItem(
        hash=_SEED_HASH,
        name="x",
        size_bytes=1,
        progress=1.0,
        state="seeding",
        ratio=0.0,
        save_path=str(save),
        content_path=content,
    )


def _app(library: Library, sql: str, *values: object) -> None:
    with closing(sqlite3.connect(str(library.config.app_db_path), isolation_level=None)) as app:
        app.execute(sql, values)


def _corrected(library: Library, folder: Path) -> None:
    """A correction of one of its episodes, which can still be undone."""
    below = (folder / "Saison 01").relative_to(library.roots[1]).as_posix()
    _app(
        library,
        "INSERT INTO episode_correction(corrected_by, title, disk_id, root, moves, size_bytes, mtime_ns, begun_at,"
        " done_at, twins) VALUES ('a', 't', 1, ?, ?, 1, 1, ?, ?, '[]')",
        str(library.roots[1]),
        json.dumps([[f"{below}/a.mkv", f"{below}/b.mkv"]]),
        time.time(),
        time.time(),
    )


def _filing(library: Library, folder: Path) -> None:
    _app(
        library,
        "INSERT INTO filing_progress(owner, item, disk, folder, state, since, arrived_at, updated_at)"
        " VALUES ('run', 'x', 'Disk1', ?, 'copying', 0, 0, 0)",
        folder.relative_to(library.roots[1]).as_posix(),
    )


def _deleting(library: Library, folder: Path) -> None:
    _app(library, "INSERT INTO begun_deletion(begun_at, said) VALUES (0, ?)", json.dumps({"folders": [str(folder)]}))


def _refresh_owed(library: Library, folder: Path) -> None:
    records = Path(library.config.paths.data_dir) / "filed-refreshes"
    records.mkdir()
    (records / "one.json").write_text(json.dumps([str(folder)]))


def _target_indexed(library: Library, folder: Path) -> None:
    """The index holds a live file under the new name, the disk none."""
    new = library.folder("tv_shows_documentary").relative_to(library.roots[1]).as_posix()
    path_id = library.conn.execute("INSERT INTO path(disk_id, rel_path) VALUES (1, ?)", (new,)).lastrowid
    _intrude(library, path_id)


def _linked(library: Library, folder: Path) -> None:
    elsewhere = folder.parent / "elsewhere"
    folder.rename(elsewhere)
    folder.symlink_to(elsewhere)


def _index_owed(library: Library, folder: Path) -> None:
    library.conn.execute(
        "INSERT INTO index_outbox(source, op, payload_json, created_at) VALUES ('dispatch', 'move', ?, 0)",
        (json.dumps({"dest": str(folder)}),),
    )


def _another_medium(library: Library, folder: Path) -> None:
    (folder / "tvshow.nfo").write_text(
        "<tvshow><title>Autre</title><uniqueid type='tvdb'>999</uniqueid><genre>Documentary</genre></tvshow>"
    )


def _shared(library: Library, folder: Path) -> None:
    _intrude(library, 1)


def _intrude(library: Library, path_id: int | None) -> None:
    """A film's live file in a directory row."""
    item = library.conn.execute(
        "INSERT INTO media_item(kind, title, title_sort, category_id, date_created, date_modified)"
        " VALUES ('movie', 'Intrus', 'Intrus', 'movies', 0, 0)"
    ).lastrowid
    release = library.conn.execute("INSERT INTO media_release(item_id) VALUES (?)", (item,)).lastrowid
    library.conn.execute(
        "INSERT INTO media_file(release_id, path_id, filename, size_bytes, mtime_ns, scan_generation,"
        " last_verified_at) VALUES (?, ?, 'intrus.mkv', 1, 0, 1, 1)",
        (release, path_id),
    )


@pytest.mark.parametrize(
    ("arrange", "words"),
    [
        (_target_taken, "nothing is merged"),
        (_journey, "under way"),
        (_seeds_inside, "a torrent seeds from its folder"),
        (_seeds_above, "a torrent seeds from its folder"),
        (_index_owed, "the index is still owed"),
        (_another_medium, "names another medium"),
        (_shared, "also holds another medium"),
        (_corrected, "correction of its episodes"),
        (_filing, "files are being filed"),
        (_deleting, "deletion of it is under way"),
        (_refresh_owed, "the index is still owed"),
        (_target_indexed, "already holds files under the new name"),
        (_linked, "cannot be reached"),
    ],
)
def test_a_refused_move_says_why_and_moves_nothing(
    library: Library, arrange: Callable[[Library, Path], None], words: str
) -> None:
    """Each refusal, in the dry run as with ``--apply``."""
    folder = library.add()
    arrange(library, folder)

    for flags in ((), ("--apply",)):
        assert words in library.said("--only", "tvdb:501", *flags, code=1)

    assert (folder / "Saison 01" / "S01E01 - Depart.mkv").is_file() and library.records() == []


def test_an_unreadable_record_stops_every_move(library: Library) -> None:
    """What was moved cannot be told, so nothing more is."""
    folder = library.add()
    records = Path(library.config.paths.data_dir) / refiling.RECORDS_DIR
    records.mkdir()
    (records / "broken.json").write_text("{")

    assert "cannot be read" in library.said("--only", "tvdb:501", "--apply", code=1)
    assert folder.is_dir()


def test_a_client_that_does_not_answer_refuses(library: Library) -> None:
    """Whether a torrent seeds from the folder cannot be told."""
    folder = library.add()

    def fails() -> list[TorrentItem]:
        raise ConnectionError("down")

    library.lister = fails
    assert "cannot be told" in library.said("--only", "tvdb:501", "--apply", code=1)
    library.client = False
    assert "cannot be told" in library.said("--only", "tvdb:501", "--apply", code=1)

    assert folder.is_dir() and library.records() == []


def test_another_disk_is_refused(library: Library) -> None:
    """Nothing is copied from a disk to another."""
    folder = library.add(disk=2)

    assert "another disk" in library.said("--only", "tvdb:501", "--apply", code=1)
    assert folder.is_dir()


def test_a_held_folder_or_index_is_refused(library: Library) -> None:
    """A lock someone holds refuses at once."""
    folder = library.add()

    with library_folder_lock(folder, Path(library.config.paths.data_dir), timeout=0):
        assert "another operation" in library.said("--only", "tvdb:501", "--apply", code=1)
    assert library.config.indexer.db_path is not None
    with indexer_lock(library.config.indexer.db_path, timeout=0):
        assert "another operation" in library.said("--only", "tvdb:501", "--apply", code=1)
    assert folder.is_dir()


def test_a_running_writer_is_refused(library: Library) -> None:
    """The hand commands' guard stands before a real move, not before a listing."""
    folder = library.add()
    request = RunRequest.ask(
        RunKind.MAINTENANCE,
        RunTrigger.WEB,
        MaintenanceJob(action="library-gc", dry_run=False),
        AccountId("account-a"),
        time.time() - 1,
    )
    request.admit(os.getppid(), time.time())
    store = AppStore(store_path(Path(library.config.paths.data_dir), StoreName.APP))
    store.runs.insert(request)
    store.close()

    refused = library.run("library-recategorize", "--only", "tvdb:501", "--apply", hold=True)

    assert refused.exit_code == 3, refused.output
    assert library.run("library-recategorize", hold=True).exit_code == 0
    assert folder.is_dir()


def _dies_before(monkeypatch: pytest.MonkeyPatch, owner: Any, name: str) -> None:
    def dies(*_args: Any, **_kwargs: Any) -> None:
        raise Killed

    monkeypatch.setattr(owner, name, dies)


def _dies_after(monkeypatch: pytest.MonkeyPatch, owner: Any, name: str) -> None:
    real = getattr(owner, name)

    def does_then_dies(*args: Any, **kwargs: Any) -> None:
        real(*args, **kwargs)
        raise Killed

    monkeypatch.setattr(owner, name, does_then_dies)


#: Every instant a move may be cut at: the step, and whether the kill comes before or after it.
_CUTS: list[tuple[str, Callable[..., None], str]] = [
    ("after the record", _dies_after, "_write_record"),
    ("after the category folder", _dies_after, "_make_category"),
    ("before the rename, the new name announced", _dies_before, "_rename"),
    ("after the rename, the records not committed", _dies_after, "_rename"),
    ("after the records, before the index", _dies_before, "rebase_folder"),
    ("after the index", _dies_after, "rebase_folder"),
    ("after the sheet", _dies_after, "_rewrite_sheets"),
    ("after the trailers' record", _dies_after, "_rebase_trailers"),
    ("before the record is done", _dies_before, "_tell"),
    ("after the telling", _dies_after, "_tell"),
]


@pytest.mark.parametrize(("dies", "step"), [(cut[1], cut[2]) for cut in _CUTS], ids=[cut[0] for cut in _CUTS])
def test_a_cut_move_is_the_old_state_or_the_next_run_finishes_it(
    library: Library, monkeypatch: pytest.MonkeyPatch, dies: Callable[..., None], step: str
) -> None:
    """Killed at any instant: nothing is lost, the folder stays owed for where it is, and the next run ends it."""
    library.owe(library.add())
    old, new = library.folder("tv_shows"), library.folder("tv_shows_documentary")
    with monkeypatch.context() as killed:
        dies(killed, refiling, step)
        with pytest.raises(Killed):
            library.run("library-recategorize", "--only", "tvdb:501", "--apply")

    [there] = [folder for folder in (old, new) if folder.is_dir()]
    assert (there / "Saison 01" / "S01E01 - Depart.mkv").is_file()
    assert library.guarded(there)

    if there == old:
        # The old state: the record is forgotten, and the move asked again is made.
        assert library.payload("--apply")["media_moved"] == 0
        assert library.records() == []
        _assert_back(library)
        library.payload("--only", "tvdb:501", "--apply")
    else:
        assert "interrupted half way" in library.said(code=1)
        assert library.payload("--apply")["media_moved"] == 1

    _assert_moved(library)


def test_a_folder_at_both_places_is_left_for_a_person(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    """A cut move whose two names are borne is touched by nobody."""
    library.owe(library.add())
    with monkeypatch.context() as killed:
        _dies_before(killed, refiling, "_rename")
        with pytest.raises(Killed):
            library.run("library-recategorize", "--only", "tvdb:501", "--apply")
    library.folder("tv_shows_documentary").mkdir(parents=True)

    assert "stopped half way" in library.said("--apply", code=1)
    assert library.folder("tv_shows").is_dir() and len(library.records()) == 1


def test_undo_takes_the_last_move_back(library: Library) -> None:
    """Said without ``--apply``, made with it, once."""
    library.owe(library.add())
    library.payload("--only", "tvdb:501", "--apply")

    assert library.payload("--undo")["media_to_move"] == 1
    assert library.folder("tv_shows_documentary").is_dir()

    assert library.payload("--undo", "--apply")["media_moved"] == 1

    _assert_back(library)
    assert "no move to take back" in library.said("--undo", "--apply", code=1)


def test_a_cut_undo_is_finished_by_the_next_run(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    """The way back is written down as any move."""
    library.owe(library.add())
    library.payload("--only", "tvdb:501", "--apply")
    with monkeypatch.context() as killed:
        _dies_before(killed, refiling, "rebase_folder")
        with pytest.raises(Killed):
            library.run("library-recategorize", "--undo", "--apply")

    assert library.payload("--apply")["media_moved"] == 1

    _assert_back(library)
    assert "no move to take back" in library.said("--undo", "--apply", code=1)


def test_plex_is_told_of_both_places(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    """As after a filing: the new place scanned, the old one owed until Plex lists it no more."""
    folder = library.add()
    told: list[tuple[str, Path]] = []
    settings = get_settings().model_copy(update={"plex_token": "t"})
    monkeypatch.setattr("personalscraper.cli_helpers.get_settings", lambda: settings)
    from personalscraper.app.library.plex_gone import PlexGone

    monkeypatch.setattr("personalscraper.api.plex.PlexClient.refresh", lambda _self, path: told.append(("new", path)))
    monkeypatch.setattr(PlexGone, "tell", lambda _self, gone, **_kw: told.append(("old", gone[0])))

    library.payload("--only", "tvdb:501", "--apply")

    assert told == [("new", library.folder("tv_shows_documentary")), ("old", folder)]
    with closing(sqlite3.connect(str(library.config.app_db_path))) as app:
        assert app.execute("SELECT path FROM plex_gone").fetchall() == [(str(folder),)]
