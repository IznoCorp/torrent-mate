"""A deleting command's trial names, one per line, exactly what its real run then deletes.

Each command is run with the very command line v1 builds for it — the trial first, the real run
after — over a temporary library; what the trial printed is compared with what the real run took
away. Temporary folders and temporary indexes only.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from personalscraper.app.maintenance import execution
from personalscraper.app.maintenance.actions import CATALOGUE, ActionRisk
from personalscraper.app.maintenance.execution import _build_argv
from personalscraper.app.supervisor.model import Lane
from personalscraper.conf.loader import load_config
from personalscraper.conf.models.config import Config
from personalscraper.i18n import Language, t, use_language
from personalscraper.indexer.db import ensure_library_schema
from personalscraper.indexer.merkle import DiskMountStatus
from personalscraper.scraper.artwork import ArtworkDownloader
from tests.commands._e2e_helpers import make_synthetic_db, make_test_config_with_db, run_cli, seed_disk
from tests.commands.test_library_rescrape_episode_nfo_e2e import _TVSHOW_NFO, _mock_providers
from tests.indexer.test_ghost_items_cli import _Library
from tests.integration.test_keep_best_copy_cli import _FRENCH_AC3, _HD, Shelf, shelf  # noqa: F401 — fixture
from tests.unit.app.supervisor.test_maintenance_body import _real_config

_PATCH_LOAD_CONFIG = "personalscraper.conf.loader.load_config"

#: A folder name Rich would read as markup and wrap, were it printed through the console.
_LONG = "A Very Long Invented Title [b] " * 3 + "(2001)"


def _run(config: Any, action_id: str, *, dry_run: bool) -> str:
    """Run an action's command exactly as v1 builds it, and hand back what it wrote.

    Args:
        config: The temporary configuration.
        action_id: The action in v1's catalogue.
        dry_run: The trial, or the real run.

    Returns:
        The output, colour codes removed.
    """
    argv = _build_argv(CATALOGUE[action_id].command, "{}", dry_run)[3:]
    with patch(_PATCH_LOAD_CONFIG, return_value=config), use_language(Language.EN):
        result = run_cli(argv)
    assert result.exit_code == 0, result.output
    return re.sub(r"\x1b\[[0-9;]*m", "", result.output)


def _named(output: str, key: str) -> list[str]:
    """The entries a trial named with one of the trial's lines, in sorted order.

    Args:
        output: What the trial wrote.
        key: ``would_delete`` or ``would_rewrite``.

    Returns:
        One entry per line, duplicates kept.
    """
    with use_language(Language.EN):
        prefix = t(f"cli_library.trial.{key}", entry="")
    return sorted(line.removeprefix(prefix) for line in output.splitlines() if line.startswith(prefix))


def _named_ids(output: str) -> list[int]:
    """The index rows a trial named as deleted.

    Args:
        output: What the trial wrote.

    Returns:
        Their ``media_item`` ids, sorted, duplicates kept.
    """
    found = re.findall(r"^Would delete the entry: .* \(no\. (\d+)\)$", output, re.MULTILINE)
    return sorted(int(one) for one in found)


def _tree(root: Path) -> set[str]:
    """Every file and folder under *root*.

    Args:
        root: The folder walked.

    Returns:
        Their paths.
    """
    return {str(path) for path in root.rglob("*")}


def _gone(before: set[str], after: set[str]) -> list[str]:
    """What left the disk, a deleted folder standing for all it held.

    Args:
        before: The paths before.
        after: The paths after.

    Returns:
        The topmost deleted paths, sorted.
    """
    missing = before - after
    return sorted(path for path in missing if str(Path(path).parent) not in missing)


def _media_config(tmp_path: Path, test_config: Config) -> tuple[Config, Path]:
    """A configuration over a temporary index, and the movie folder of one temporary disk.

    Args:
        tmp_path: The test's directory.
        test_config: The synthetic configuration.

    Returns:
        The configuration and the movie category folder.
    """
    config = make_test_config_with_db(test_config, make_synthetic_db(tmp_path))
    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    movies = tmp_path / "drive_a" / "cat_movies"
    movies.mkdir(parents=True)
    return config, movies


def test_library_clean_trial_names_what_the_real_run_deletes(tmp_path: Path, test_config: Config) -> None:
    """Folders, junk files and release artifacts, past any preview count and whatever their name."""
    config, movies = _media_config(tmp_path, test_config)
    for number in range(25):
        movie = movies / f"{_LONG} {number}"
        (movie / ".actors").mkdir(parents=True)
        (movie / ".actors" / "thumb.jpg").write_text("t", encoding="utf-8")
        (movie / "film.mkv").write_bytes(b"x")
    (movie / ".DS_Store").write_text("j", encoding="utf-8")
    (movie / "empty").mkdir()
    (movie / "Film.2001.GROUP").mkdir()
    before = _tree(movies)

    trial = _run(config, "library-clean", dry_run=True)
    assert _tree(movies) == before
    _run(config, "library-clean", dry_run=False)

    named = sorted(
        match.group(1)
        for line in trial.splitlines()
        if (match := re.match(r"\[DRY-RUN\] Would delete [^:]+: (.+?)(?: \(\d+ bytes\))?$", line))
    )
    assert named == _gone(before, _tree(movies))
    assert len(named) == 28


def test_library_clean_trial_names_its_entries_in_french(tmp_path: Path, test_config: Config) -> None:
    """The line naming each entry comes from the French catalogue, its kind in words and its size in octets."""
    config, movies = _media_config(tmp_path, test_config)
    movie = movies / "Film (2001)"
    (movie / "empty").mkdir(parents=True)
    (movie / ".DS_Store").write_text("j", encoding="utf-8")
    (movie / "film.mkv").write_bytes(b"x")

    with patch(_PATCH_LOAD_CONFIG, return_value=config), use_language(Language.FR):
        result = run_cli(["library-clean"])

    assert result.exit_code == 0, result.output
    assert sorted(line for line in result.output.splitlines() if str(movie) in line) == [
        f"[ESSAI À BLANC] Supprimerait (dossier vide) : {movie / 'empty'} (0 o)",  # french-ok: rendered output
        f"[ESSAI À BLANC] Supprimerait (fichier parasite) : {movie / '.DS_Store'}",  # french-ok: rendered output
    ]


def test_library_validate_trial_names_what_the_real_run_deletes(tmp_path: Path, test_config: Config) -> None:
    """The bare report v1 runs as the trial names the empty folders ``--fix --apply`` removes."""
    config, movies = _media_config(tmp_path, test_config)
    movie = movies / _LONG
    (movie / "outer" / "inner").mkdir(parents=True)
    (movie / "empty").mkdir()
    (movie / "film.mkv").write_bytes(b"x")
    before = _tree(movies)

    trial = _run(config, "library-validate", dry_run=True)
    assert _tree(movies) == before
    _run(config, "library-validate", dry_run=False)

    assert _named(trial, "would_delete") == _gone(before, _tree(movies))
    assert _gone(before, _tree(movies)) == [str(movie / "empty"), str(movie / "outer" / "inner")]


def test_a_validation_says_the_corrections_it_would_make_then_those_it_made(
    tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On the page the trial and the real run name the same corrections, a medium left with another defect included."""
    monkeypatch.setenv("PERSONALSCRAPER_RUN_UID", "run-1")
    config, movies = _media_config(tmp_path, test_config)
    half, unnamed = movies / "Half (2007)", movies / "Named 2006"
    (half / "outer" / "empty").mkdir(parents=True)
    unnamed.mkdir()
    for folder in (half, unnamed):
        (folder / "film.mkv").write_bytes(b"x")
    (unnamed / "Named 2006.nfo").write_text("<movie><title>Named</title><year>2006</year></movie>", encoding="utf-8")
    unsafe = half / "trailer: one.txt"
    unsafe.write_text("t", encoding="utf-8")

    def facts(dry_run: bool) -> dict[str, Any]:
        """Run it, and read its one line of facts.

        Args:
            dry_run: The trial, or the real run.

        Returns:
            The facts.
        """
        output = _run(config, "library-validate", dry_run=dry_run)
        # Named once: neither a path of the server's under the facts, nor « nothing » over them.
        assert _named(output, "would_delete") == []
        assert "Nothing would be deleted" not in output
        payload: dict[str, Any] = json.loads(next(line for line in output.splitlines() if line.startswith("{")))
        return payload

    expected = [
        {
            "title": "Half",
            "year": 2007,
            "removed": ["outer/empty"],
            "renamed": [{"from": unsafe.name, "to": "trailer one.txt"}],
        },
        {"title": "Named 2006", "year": None, "removed": [], "renamed": [{"from": "Named 2006", "to": "Named (2006)"}]},
    ]
    before = _tree(movies)
    assert facts(True)["corrected"] == expected
    assert _tree(movies) == before

    real = facts(False)
    assert real["corrected"] == expected
    assert (movies / "Named (2006)").is_dir() and not unnamed.exists() and not (half / "outer" / "empty").exists()
    # Both still have another defect: they are among the problems too, with what remains.
    assert [one["title"] for one in real["problems"]] == ["Half", "Named 2006"]


def test_library_fix_nfo_trial_names_what_the_real_run_rewrites(tmp_path: Path, test_config: Config) -> None:
    """The NFO cut and the earlier backup replaced; a backup newly written destroys nothing."""
    config, movies = _media_config(tmp_path, test_config)
    conn = sqlite3.connect(str(config.indexer.db_path))
    for number, title in enumerate((_LONG, "Second (2002)"), start=1):
        folder = movies / title
        folder.mkdir()
        (folder / "film.nfo").write_text(
            "<movie><title>T</title></movie>\nhttps://www.themoviedb.org/movie/1\n", encoding="utf-8"
        )
        conn.execute(
            "INSERT INTO media_item(id, kind, title, title_sort, category_id, date_created, date_modified)"
            " VALUES (?, 'movie', ?, ?, 'movies', 1, 1)",
            (number, title, title),
        )
        conn.execute("INSERT INTO item_attribute VALUES (?, 'dispatch_path', ?)", (number, str(folder)))
    conn.commit()
    conn.close()
    (movies / _LONG / "film.nfo.bak").write_text("an earlier backup", encoding="utf-8")
    before = {str(path): path.read_bytes() for path in movies.rglob("*") if path.is_file()}

    trial = _run(config, "library-fix-nfo", dry_run=True)
    assert {path: Path(path).read_bytes() for path in before} == before
    _run(config, "library-fix-nfo", dry_run=False)

    rewritten = sorted(path for path, data in before.items() if Path(path).read_bytes() != data)
    assert _named(trial, "would_rewrite") == rewritten
    assert len(rewritten) == 3


def _item(conn: sqlite3.Connection, title: str, *, tvdb: str = "", folder: str = "", files: int = 0) -> int:
    """Insert one show row, optionally with a provider id, a dispatch folder and live files.

    Args:
        conn: The temporary index.
        title: Its title.
        tvdb: Its TVDB series id.
        folder: Its ``dispatch_path``.
        files: How many live files it holds.

    Returns:
        The row's id.
    """
    ids = '{"tvdb": {"series_id": "%s", "episode_id": null}}' % tvdb if tvdb else "{}"
    item = conn.execute(
        "INSERT INTO media_item(kind, title, title_sort, category_id, date_created, date_modified,"
        " external_ids_json) VALUES ('show', ?, ?, 'tv_shows', 1, 1, ?)",
        (title, title, ids),
    ).lastrowid
    assert item is not None
    if folder:
        conn.execute("INSERT INTO item_attribute VALUES (?, 'dispatch_path', ?)", (item, folder))
    if files:
        conn.execute(
            "INSERT OR IGNORE INTO disk(id, uuid, label, mount_path, is_mounted, unreachable_strikes)"
            " VALUES (1, 'u', 'D', '/nowhere', 1, 0)"
        )
        path_id = conn.execute("INSERT INTO path(disk_id, rel_path) VALUES (1, ?)", (f"s/{item}",)).lastrowid
        release = conn.execute("INSERT INTO media_release(item_id) VALUES (?)", (item,)).lastrowid
        for number in range(files):
            conn.execute(
                "INSERT INTO media_file(release_id, path_id, filename, size_bytes, mtime_ns, oshash,"
                " scan_generation, last_verified_at) VALUES (?, ?, ?, 1, 1, '0', 1, 1)",
                (release, path_id, f"e{number}.mkv"),
            )
    return item


def _ids(db_path: Path) -> set[int]:
    """The ids of the index rows.

    Args:
        db_path: The temporary index.

    Returns:
        Every ``media_item.id``.
    """
    conn = sqlite3.connect(str(db_path))
    try:
        return {row[0] for row in conn.execute("SELECT id FROM media_item")}
    finally:
        conn.close()


@pytest.mark.parametrize(
    "action_id", ["library-dedup-titles", "library-merge-duplicate-items", "library-remove-phantom-rows"]
)
def test_index_trial_names_the_rows_the_real_run_deletes(tmp_path: Path, test_config: Config, action_id: str) -> None:
    """One line per row removed, the row kept named nowhere as deleted."""
    config, _movies = _media_config(tmp_path, test_config)
    db_path = config.indexer.db_path
    assert db_path is not None
    conn = sqlite3.connect(str(db_path))
    if action_id == "library-dedup-titles":
        for title, folder in ((_LONG, "/lib/one"), ("Two", "/lib/two")):
            _item(conn, title, folder=folder)
            _item(conn, title.lower(), folder=folder)
    elif action_id == "library-merge-duplicate-items":
        for title, folder in ((_LONG, "/lib/one"), ("Two", "/lib/two")):
            _item(conn, title, folder=folder)
            _item(conn, f"{title} again", folder=folder)
    else:
        for title, tvdb in ((_LONG, "1"), ("Two", "2")):
            _item(conn, title, tvdb=tvdb, files=1)
            _item(conn, f"{title} again", tvdb=tvdb)
    conn.commit()
    conn.close()
    before = _ids(db_path)

    trial = _run(config, action_id, dry_run=True)
    assert _ids(db_path) == before
    _run(config, action_id, dry_run=False)

    deleted = sorted(before - _ids(db_path))
    assert _named_ids(trial) == deleted
    assert len(deleted) == 2


def test_retire_ghost_items_trial_names_the_rows_the_real_run_retires(tmp_path: Path) -> None:
    """One line per ghost retired; a folder that is there and a ghost kept are not named."""
    library = _Library(tmp_path, ["d1"])
    library.item("d1", _LONG, present=False)
    library.item("d1", "Gone too", present=False)
    library.item("d1", "Here", present=True)
    library.item("d1", "Gone with a live file", present=False, file_deleted_at=None)
    db_path = library.cfg.indexer.db_path
    before = _ids(db_path)

    with patch("personalscraper.indexer.merkle.verify_disk_mounted", return_value=DiskMountStatus.MOUNTED_AND_VERIFIED):
        trial = _run(library.cfg, "library-retire-ghost-items", dry_run=True)
        assert _ids(db_path) == before
        _run(library.cfg, "library-retire-ghost-items", dry_run=False)

    deleted = sorted(before - _ids(db_path))
    assert _named_ids(trial) == deleted
    assert len(deleted) == 2


def test_keep_best_copy_trial_names_what_the_real_run_deletes(shelf: Shelf) -> None:  # noqa: F811
    """The lesser copies' folders alone: the category folder left empty stays, for it is a location of Plex."""
    for number, title in enumerate(("One (2020)", "Two (2020)"), start=1):
        release = shelf.movie(title, str(number))
        shelf.file(release, 1, f"movies/{title}", "Film.mkv")
        shelf.file(release, 2, f"movies/{title}", "Film.mkv", video=_HD, audio=_FRENCH_AC3)
    root = shelf.roots[2]
    folders = {str(path) for disk in shelf.roots.values() for path in disk.rglob("*") if path.is_dir()}

    trial = _run(shelf.config, "library-keep-best-copy", dry_run=True)
    assert all(Path(folder).is_dir() for folder in folders)
    _run(shelf.config, "library-keep-best-copy", dry_run=False)

    copies = re.findall(r"^ +delete: Disk2:(.+) \(score \d+\)$", trial, re.MULTILINE)
    named = sorted(str(root / folder) for folder in copies)
    assert named == sorted(folder for folder in folders if not Path(folder).exists())
    assert (_named(trial, "would_delete"), (root / "movies").is_dir()) == ([], True)


def test_rescrape_trial_names_what_the_real_run_deletes(
    tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sidecars of the episode renamed; those of a second file of that episode, which stays, are not."""
    _mock_providers(monkeypatch, tmp_path)
    monkeypatch.setattr(ArtworkDownloader, "download_tvshow_artwork", lambda *_args, **_kwargs: [])
    show = tmp_path / "drive_a" / "cat_tv_shows" / "Show (2008)"
    season = show / "Saison 01"
    season.mkdir(parents=True)
    (show / "tvshow.nfo").write_text(_TVSHOW_NFO, encoding="utf-8")
    # Named without SxxEyy, which is what the command takes for an episode to rename.
    for name in ("Show.1x01.720p", "Show.1x01.1080p"):
        (season / f"{name}.mkv").write_bytes(b"x")
        (season / f"{name}-thumb.jpg").write_bytes(b"t")
        (season / f"{name}.nfo").write_text("<episodedetails/>", encoding="utf-8")
    before = _tree(show)

    trial = _run(test_config, "library-rescrape", dry_run=True)
    assert _tree(show) == before
    _run(test_config, "library-rescrape", dry_run=False)

    after = _tree(show)
    sidecars = sorted(path for path in before - after if path.endswith((".nfo", "-thumb.jpg")))
    assert _named(trial, "would_delete") == sidecars
    assert len(sidecars) == 2


def _trial_kept(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    action_id: str,
    *,
    phantom: bool = False,
    disk_row: bool = False,
    exit_code: int = 0,
) -> str:
    """Run an action's trial as v1's worker does, the real command as its child, and read what the run keeps.

    Args:
        tmp_path: The test's directory, which every path of the configuration is under.
        monkeypatch: The test's patcher.
        action_id: The action.
        phantom: Whether the index holds one phantom row.
        disk_row: Whether the index knows the first configured disk.
        exit_code: What the trial must end with.

    Returns:
        The kept output, as the panel shows it.
    """
    root = tmp_path / "real"
    root.mkdir()
    config_dir = _real_config(root)
    monkeypatch.setenv("PERSONALSCRAPER_CONFIG", str(config_dir))
    # The child loads no secret: a named env file that does not exist loads nothing.
    monkeypatch.setenv("PERSONALSCRAPER_ENV_FILE", str(root / "no.env"))
    # A forced colour in the worker's environment must not reach what a person reads.
    monkeypatch.setenv("FORCE_COLOR", "1")
    config = load_config(config_dir)
    db_path = config.indexer.db_path
    assert db_path is not None and db_path.is_relative_to(tmp_path.resolve())
    assert all(disk.path.is_relative_to(tmp_path.resolve()) for disk in config.disks)
    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    ensure_library_schema(db_path)
    if disk_row:
        conn = sqlite3.connect(str(db_path))
        seed_disk(conn, "d1", config.disks[0].path)
        conn.close()
    if phantom:
        conn = sqlite3.connect(str(db_path))
        _item(conn, "Kept", tvdb="1", files=1)
        _item(conn, "Phantom", tvdb="1")
        conn.commit()
        conn.close()

    code = execution.run_action(
        config, run_uid="a" * 32, action_id=action_id, dry_run=True, trigger="web", lane=Lane.JOBS, asked_at=0.0
    )

    conn = sqlite3.connect(str(config.app_db_path))
    try:
        (kept,) = conn.execute("SELECT output_tail FROM pipeline_run WHERE run_uid = ?", ("a" * 32,)).fetchone()
    finally:
        conn.close()
    assert code == exit_code, kept
    return str(kept)


@pytest.mark.parametrize("action_id", [one.id for one in CATALOGUE.values() if one.risk is ActionRisk.DESTRUCTIVE])
def test_a_deleting_trial_keeps_only_what_a_person_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action_id: str
) -> None:
    """No escape sequence, no log line, no printed dict but the one line of facts the page words, and a sentence."""
    kept = "\n".join(
        line
        for line in _trial_kept(tmp_path, monkeypatch, action_id).splitlines()
        if not (line.startswith('{"') and isinstance(json.loads(line), dict))
    )

    assert kept.strip(), "the trial says nothing"
    assert not re.search(r"\x1b|\{|\[(debug|info|warning)|\d{4}-\d\d-\d\dT", kept), kept


def test_the_phantom_rows_trial_keeps_one_line_per_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The kept output of a trial with one row to remove is that row's line."""
    monkeypatch.setenv("PERSONALSCRAPER_LANG", "en")

    kept = _trial_kept(tmp_path, monkeypatch, "library-remove-phantom-rows", phantom=True)

    assert kept.splitlines() == ["Would delete the entry: Phantom (no. 2)"], os.linesep + kept


@contextmanager
def _unreadable(*paths: Path) -> Iterator[None]:
    """Take every right away from each path for the time of the block.

    Args:
        *paths: The files and folders.

    Yields:
        Nothing.
    """
    modes = {path: path.stat().st_mode for path in paths}
    for path in paths:
        path.chmod(0)
    try:
        yield
    finally:
        for path, mode in modes.items():
            path.chmod(mode)


def _said_unread(output: str, entry: object, reason: str) -> None:
    """Assert the trial has the one line saying *entry* was not read.

    Args:
        output: What the trial wrote.
        entry: The disk, folder, file or season.
        reason: Why, in words.
    """
    assert output.splitlines().count(f"Not read: {entry} ({reason})") == 1, output


@pytest.mark.parametrize("action_id", ["library-clean", "library-validate", "library-rescrape"])
def test_a_trial_says_each_folder_it_could_not_read(
    tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch, action_id: str
) -> None:
    """A category folder, a media folder and a folder inside one, which no listing opens."""
    _mock_providers(monkeypatch, tmp_path)
    config, movies = _media_config(tmp_path, test_config)
    category = tmp_path / "drive_a" / "cat_standup"
    category.mkdir()
    locked = movies / "Locked (2001)"
    (locked / "empty").mkdir(parents=True)
    inside = movies / "Open (2002)" / "inner"
    inside.mkdir(parents=True)
    monkeypatch.setenv("PERSONALSCRAPER_TRIAL", "1")

    with _unreadable(category, locked, inside):
        trial = _run(config, action_id, dry_run=True)

    _said_unread(trial, category, "folder cannot be read")
    _said_unread(trial, locked, "folder cannot be read")
    # The validation gives up on the whole media folder, the two others on the folder inside it.
    folder = inside.parent if action_id == "library-validate" else inside
    _said_unread(trial, folder, "folder cannot be read")


@pytest.mark.parametrize("action_id", ["library-clean", "library-validate", "library-rescrape", "library-fix-nfo"])
def test_a_trial_says_each_disk_that_is_not_mounted(
    tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch, action_id: str
) -> None:
    """The trial succeeds, names the disk, and never says « nothing » alone."""
    _mock_providers(monkeypatch, tmp_path)
    config, _movies = _media_config(tmp_path, test_config)
    conn = sqlite3.connect(str(config.indexer.db_path))
    item = _item(conn, "Away", folder=str(tmp_path / "drive_b" / "cat_tv_shows" / "Away"))
    assert item
    conn.commit()
    conn.close()
    monkeypatch.setenv("PERSONALSCRAPER_TRIAL", "1")

    trial = _run(config, action_id, dry_run=True)

    _said_unread(trial, "drive_b", "disk not mounted")


def test_fix_nfo_trial_says_what_it_could_not_read(
    tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An NFO no one may open, and a show folder and a movie folder no one may list."""
    config, movies = _media_config(tmp_path, test_config)
    film = movies / "Film (2001)"
    film.mkdir()
    (film / "film.nfo").write_text("<movie/>\nhttps://www.themoviedb.org/movie/1\n", encoding="utf-8")
    locked_show, locked_film = movies / "Show (2002)", movies / "Other (2003)"
    locked_show.mkdir()
    locked_film.mkdir()
    conn = sqlite3.connect(str(config.indexer.db_path))
    for kind, folder in (("movie", film), ("show", locked_show), ("movie", locked_film)):
        item = conn.execute(
            "INSERT INTO media_item(kind, title, title_sort, category_id, date_created, date_modified)"
            " VALUES (?, ?, ?, 'movies', 1, 1)",
            (kind, folder.name, folder.name),
        ).lastrowid
        conn.execute("INSERT INTO item_attribute VALUES (?, 'dispatch_path', ?)", (item, str(folder)))
    conn.commit()
    conn.close()
    monkeypatch.setenv("PERSONALSCRAPER_TRIAL", "1")

    with _unreadable(film / "film.nfo", locked_show, locked_film):
        trial = _run(config, "library-fix-nfo", dry_run=True)

    _said_unread(trial, film / "film.nfo", "NFO cannot be read")
    _said_unread(trial, locked_show, "folder cannot be read")
    _said_unread(trial, locked_film, "folder cannot be read")


@pytest.mark.parametrize(
    ("failure", "season"),
    [
        ("season_unreachable", True),
        ("season_refused", True),
        ("show_data", False),
        ("matching", False),
        ("nfo", False),
        ("tmdb_season", True),
        ("tmdb_matching", False),
    ],
)
def test_rescrape_trial_says_what_did_not_answer(
    tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch, failure: str, season: bool
) -> None:
    """A season or a show whose catalogue does not answer, and a show NFO no one may open."""
    _mock_providers(monkeypatch, tmp_path)
    tvdb = sys.modules["personalscraper.api.metadata.tvdb"].TVDBClient.return_value
    tmdb = sys.modules["personalscraper.api.metadata.tmdb"].TMDBClient.return_value
    monkeypatch.setattr(ArtworkDownloader, "download_tvshow_artwork", lambda *_args, **_kwargs: [])
    show = tmp_path / "drive_a" / "cat_tv_shows" / "Show (2008)"
    (show / "Saison 01").mkdir(parents=True)
    (show / "Saison 01" / "Show.1x01.720p.mkv").write_bytes(b"x")
    (show / "Saison 01" / "Show.1x01.720p.nfo").write_text("<episodedetails/>", encoding="utf-8")
    if failure not in ("matching", "tmdb_matching"):
        nfo = _TVSHOW_NFO.replace('type="tvdb"', 'type="tmdb"') if failure == "tmdb_season" else _TVSHOW_NFO
        (show / "tvshow.nfo").write_text(nfo, encoding="utf-8")
    if failure == "season_unreachable":
        tvdb.get_series_episodes.side_effect = ConnectionError("provider down")
    elif failure == "season_refused":
        tvdb.get_series_episodes.side_effect = RuntimeError("provider down")
    elif failure == "show_data":
        tvdb.get_tv.side_effect = tvdb.get_series.side_effect = RuntimeError("provider down")
    elif failure == "matching":
        tvdb.search.side_effect = tvdb.search_series.side_effect = RuntimeError("provider down")
    elif failure == "tmdb_season":
        tmdb.get_tv_season.side_effect = ConnectionError("provider down")
    elif failure == "tmdb_matching":
        # TVDB answers with nothing, and the TMDB fallback fails.
        tmdb.search_tv.side_effect = RuntimeError("provider down")
    monkeypatch.setenv("PERSONALSCRAPER_TRIAL", "1")

    with _unreadable(*([show / "tvshow.nfo"] if failure == "nfo" else [])):
        trial = _run(test_config, "library-rescrape", dry_run=True)

    if failure == "nfo":
        _said_unread(trial, show / "tvshow.nfo", "NFO cannot be read")
    else:
        _said_unread(trial, f"{show}, season 1" if season else show, "catalogue did not answer")


def test_ghost_trial_says_a_frozen_disk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A disk whose mount cannot be verified is judged by no one: the trial says so."""
    library = _Library(tmp_path, ["d1"])
    library.item("d1", "Gone", present=False)
    monkeypatch.setenv("PERSONALSCRAPER_TRIAL", "1")

    with patch("personalscraper.indexer.merkle.verify_disk_mounted", return_value=DiskMountStatus.UNMOUNTED):
        trial = _run(library.cfg, "library-retire-ghost-items", dry_run=True)

    _said_unread(trial, "d1", "disk frozen")


def test_the_ghost_trial_that_walked_a_disk_keeps_one_line_per_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The trial's whole output is its rows: no line per disk beside them."""
    library = _Library(tmp_path, ["d1"])
    library.item("d1", "Gone", present=False)
    monkeypatch.setenv("PERSONALSCRAPER_TRIAL", "1")

    with patch("personalscraper.indexer.merkle.verify_disk_mounted", return_value=DiskMountStatus.MOUNTED_AND_VERIFIED):
        trial = _run(library.cfg, "library-retire-ghost-items", dry_run=True)

    assert [line.split(":")[0] for line in trial.splitlines()] == ["Would delete the entry"], trial


def test_a_trial_that_fails_keeps_its_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An error logged in a trial reaches the kept output, and the disk it broke on is said not read."""
    site = tmp_path / "site"
    site.mkdir()
    # The child's disk pass raises: nothing in a temporary library makes it do so by itself.
    (site / "sitecustomize.py").write_text(
        "from personalscraper.indexer import ghost_items\n\n\n"
        "def _fail(*args, **kwargs):\n"
        '    raise RuntimeError("the disk pass broke")\n\n\n'
        "ghost_items.retire_ghost_items = _fail\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(filter(None, (str(site), os.environ.get("PYTHONPATH")))))
    monkeypatch.setenv("PERSONALSCRAPER_LANG", "en")

    kept = _trial_kept(tmp_path, monkeypatch, "library-retire-ghost-items", disk_row=True, exit_code=1)

    assert "retire_ghost_items.disk_failed" in kept, kept
    _said_unread(kept, "d1", "could not be examined")


@pytest.mark.parametrize("action_id", ["library-clean", "library-validate", "library-rescrape"])
def test_a_trial_says_a_disk_whose_root_cannot_be_read(
    tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch, action_id: str
) -> None:
    """A mounted disk that refuses to be read is said; the trial still succeeds."""
    _mock_providers(monkeypatch, tmp_path)
    config, _movies = _media_config(tmp_path, test_config)
    monkeypatch.setenv("PERSONALSCRAPER_TRIAL", "1")

    with _unreadable(tmp_path / "drive_a"):
        trial = _run(config, action_id, dry_run=True)

    _said_unread(trial, tmp_path / "drive_a", "folder cannot be read")
