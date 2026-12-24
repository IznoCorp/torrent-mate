"""No medium without a provider id: the index refuses it, ``library-idless`` lists and repairs.

A temporary disk holds a show whose row predates the rule and holds no id, and a
movie folder with no NFO that nothing may index.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any
from unittest.mock import patch

from personalscraper.app.maintenance.execution import _DRY_RUN_STYLE
from personalscraper.app.maintenance.registry import REGISTRY
from personalscraper.conf.models.categories import CategoryConfig
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.dispatch.media_index import IndexEntry, MediaIndex
from personalscraper.indexer.idless import skipped_folders
from personalscraper.indexer.repos import item_repo
from personalscraper.indexer.scanner._modes._item_stage import stage_library_items
from personalscraper.indexer.schema import ItemAttributeRow, MediaItemRow
from tests.commands._e2e_helpers import make_synthetic_db, run_cli

_SHOW_NFO = (
    "<tvshow><title>Old Show</title>"
    '<uniqueid type="tmdb" default="true">42</uniqueid>'
    '<uniqueid type="tvdb">76156</uniqueid></tvshow>'
)


def _rows(db_path: Path) -> list[tuple[Any, ...]]:
    """Read every item's title, ids and canonical provider.

    Args:
        db_path: The index.

    Returns:
        ``(title, external_ids, canonical_provider)`` per row.
    """
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return [
            (title, json.loads(ids), canonical)
            for title, ids, canonical in conn.execute(
                "SELECT title, external_ids_json, canonical_provider FROM media_item ORDER BY id"
            )
        ]
    finally:
        conn.close()


def _seed_idless_show(conn: sqlite3.Connection, show: Path) -> None:
    """Insert a show row holding no id, as the index created them before the rule.

    Args:
        conn: Writer connection.
        show: Its folder.
    """
    item_id = item_repo.insert(
        conn,
        MediaItemRow(
            id=0,
            kind="show",
            title="Old Show",
            title_sort="Old Show",
            original_title=None,
            year=2001,
            category_id="tv_shows",
            external_ids_json="{}",
            ratings_json=None,
            canonical_provider=None,
            nfo_status="missing",
            artwork_json="{}",
            date_created=1,
            date_modified=1,
            date_metadata_refreshed=None,
            is_locked=0,
            preferred_lang="fr",
            overview=None,
            poster_url=None,
            date_provider_read=None,
        ),
    )
    item_repo.upsert_attr(conn, ItemAttributeRow(item_id=item_id, key="dispatch_path", value=str(show)))


def test_no_idless_row_is_created_and_the_command_lists_then_repairs(tmp_path: Path, test_config: Any) -> None:
    """The scan and the dispatch create no id-less row; the dry run writes nothing; ``--apply`` reads the NFO."""
    disk = tmp_path / "disk"
    show = disk / "series" / "Old Show (2001)"
    movie = disk / "films" / "No Nfo (2024)"
    show.mkdir(parents=True)
    movie.mkdir(parents=True)
    config = test_config.model_copy(
        update={
            "disks": [DiskConfig(id="drive_a", path=disk, categories=["movies", "tv_shows"])],
            "categories": {
                **test_config.categories,
                "movies": CategoryConfig(folder_name="films"),
                "tv_shows": CategoryConfig(folder_name="series"),
            },
        }
    )
    db_path = make_synthetic_db(tmp_path)
    conn = sqlite3.connect(str(db_path), isolation_level=None)
    _seed_idless_show(conn, show)

    stage_library_items(conn, config)
    conn.close()
    with MediaIndex(db_path, event_bus=EventBus()) as index:
        index.add(IndexEntry("No Nfo (2024)", "drive_a", "movies", str(movie), "movie"))

    assert _rows(db_path) == [("Old Show", {}, None)]

    (show / "tvshow.nfo").write_text(_SHOW_NFO, encoding="utf-8")
    argv = ["--format", "json", "library-idless", "--db", str(db_path)]
    with patch("personalscraper.conf.loader.load_config", return_value=config):
        dry = run_cli(argv)
        assert _rows(db_path) == [("Old Show", {}, None)]
        applied = run_cli([*argv, "--apply"])

    assert dry.exit_code == 0, dry.output
    report = json.loads(dry.output[dry.output.index("{\n") :])
    assert [(r["title"], r["ids"]) for r in report["idless_rows"]] == [("Old Show", {"tmdb": "42", "tvdb": "76156"})]
    assert report["would_repair"] == 1
    assert report["skipped_folders"] == [{"folder": str(movie), "reason": "nfo_missing"}]
    assert applied.exit_code == 0, applied.output
    assert _rows(db_path) == [
        (
            "Old Show",
            {"tmdb": {"series_id": "42", "episode_id": None}, "tvdb": {"series_id": "76156", "episode_id": None}},
            "tvdb",
        )
    ]
    (action,) = [a for a in REGISTRY if a.id == "library-idless"]
    assert (action.risk, action.dry_run, _DRY_RUN_STYLE[action.id]) == ("write", "supported", "apply")


def test_skipped_folders_names_the_old_style_nfo_reasons(tmp_path: Path, test_config: Any) -> None:
    """``library-idless`` says why an old-style NFO gave no id: two NFOs disagreeing, or one that does not parse."""
    disk = tmp_path / "disk"
    conflict = disk / "films" / "Sample Film (1995)"
    unreadable = disk / "films" / "Other Film (1996)"
    conflict.mkdir(parents=True)
    unreadable.mkdir(parents=True)
    (conflict / "Sample Film.nfo").write_text("<movie><tmdbid>1</tmdbid></movie>", encoding="utf-8")
    (conflict / "Sample Film (1995).nfo").write_text("<movie><tmdbid>2</tmdbid></movie>", encoding="utf-8")
    (unreadable / "Other Film.nfo").write_text("<movie><tmdbid>3", encoding="utf-8")
    (unreadable / "Other Film (1996).nfo").write_text("<movie><tmdbid>3</tmdbid></movie>", encoding="utf-8")
    config = test_config.model_copy(
        update={
            "disks": [DiskConfig(id="drive_a", path=disk, categories=["movies"])],
            "categories": {**test_config.categories, "movies": CategoryConfig(folder_name="films")},
        }
    )
    conn = sqlite3.connect(str(make_synthetic_db(tmp_path)), isolation_level=None)
    try:
        skipped, unmounted = skipped_folders(conn, config)
    finally:
        conn.close()

    assert unmounted == []
    assert sorted(skipped) == [
        (str(unreadable), "nfo_unreadable"),
        (str(conflict), "nfo_legacy_ids_conflict"),
    ]
