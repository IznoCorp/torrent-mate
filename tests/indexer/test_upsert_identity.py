"""Identity of ``item_repo.upsert``: the canonical provider id first, the title second.

The index used to find an existing ``media_item`` by its canonicalised title only.
A row whose stored title still carried « (YYYY) » (« House of the Dragon (2022) »)
was then missed by a later write of the canonical title, and a 0-file phantom row
holding the same TVDB id was inserted beside it (prod, 2026-09-02: 18 such rows).
The write now looks up the incoming row's canonical provider id first. When two
or more rows already hold it (the ambiguity is logged, never merged), the one
holder whose dispatch folder is the incoming folder is updated. The title path
runs when the incoming row carries no id, when no row holds it, when the single
holder carries another explicit year, or when an ambiguous id has no single
holder in the incoming folder.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
import unicodedata
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

import pytest

from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.repos import item_repo
from personalscraper.indexer.scanner._modes._item_stage import upsert_item_with_attrs
from personalscraper.indexer.schema import ItemAttributeRow, MediaItemKind, MediaItemRow

_MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "indexer" / "migrations"


@pytest.fixture()
def conn() -> sqlite3.Connection:
    """Open an in-memory SQLite DB with every indexer migration applied.

    Returns:
        An open :class:`sqlite3.Connection`.
    """
    c = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    c.execute("PRAGMA foreign_keys=ON")
    apply_migrations(c, _MIGRATIONS_DIR)
    return c


def _ids_json(**ids: str) -> str:
    """Build an ``external_ids_json`` value from provider-family keyword ids.

    Args:
        **ids: Provider family → series id (``tvdb="361753"``).

    Returns:
        The JSON string in the scanner's shape, ``"{}"`` when no id is given.
    """
    if not ids:
        return "{}"
    return json.dumps({family: {"series_id": sid, "episode_id": None} for family, sid in ids.items()})


def _make_item(
    title: str,
    *,
    kind: MediaItemKind = "show",
    year: int | None = None,
    external_ids_json: str = "{}",
    canonical_provider: str | None = None,
    category_id: str = "tv_shows",
) -> MediaItemRow:
    """Return a minimal :class:`MediaItemRow`.

    Args:
        title: Title as the caller passes it (may carry « (YYYY) »).
        kind: ``'movie'`` or ``'show'``.
        year: Release year, or ``None``.
        external_ids_json: Provider ids JSON.
        canonical_provider: ``'tvdb'`` / ``'tmdb'`` / ``None``.
        category_id: Logical category.

    Returns:
        A row ready for :func:`item_repo.insert` or :func:`item_repo.upsert`.
    """
    now = int(time.time())
    return MediaItemRow(
        id=0,
        kind=kind,
        title=title,
        title_sort=title,
        original_title=None,
        year=year,
        category_id=category_id,
        external_ids_json=external_ids_json,
        ratings_json=None,
        canonical_provider=canonical_provider,
        nfo_status=None,
        artwork_json=None,
        date_created=now,
        date_modified=now,
        date_metadata_refreshed=None,
        is_locked=0,
        preferred_lang="fr",
    )


def _count(conn: sqlite3.Connection, kind: str = "show") -> int:
    """Count the ``media_item`` rows of one kind.

    Args:
        conn: Open connection.
        kind: ``'movie'`` or ``'show'``.

    Returns:
        The row count.
    """
    count: int = conn.execute("SELECT COUNT(*) FROM media_item WHERE kind = ?", (kind,)).fetchone()[0]
    return count


def _events(caplog: pytest.LogCaptureFixture, name: str) -> list[dict[str, object]]:
    """Return the structlog event dicts named *name* captured by *caplog*.

    Args:
        caplog: The pytest log capture.
        name: Event name to keep.

    Returns:
        The matching event dicts, in emission order.
    """
    return [r.msg for r in caplog.records if isinstance(r.msg, dict) and r.msg.get("event") == name]


def test_upsert_same_tvdb_id_updates_the_row_whose_title_carries_its_year(conn: sqlite3.Connection) -> None:
    """« Silo (2023) » tvdb 361753 stored; an upsert of « Silo » tvdb 361753 updates it, no phantom."""
    stored_id = item_repo.insert(
        conn,
        _make_item("Silo (2023)", year=2023, external_ids_json=_ids_json(tvdb="361753"), canonical_provider="tvdb"),
    )

    result_id = item_repo.upsert(
        conn,
        _make_item("Silo", year=2023, external_ids_json=_ids_json(tvdb="361753"), canonical_provider="tvdb"),
    )

    assert result_id == stored_id, "the row holding the id must be updated, not a phantom inserted"
    assert _count(conn) == 1


def test_upsert_movie_matches_by_tmdb_id(conn: sqlite3.Connection) -> None:
    """A movie is found by its TMDB id even when the stored title differs."""
    stored_id = item_repo.insert(
        conn,
        _make_item(
            "Dune (2021)",
            kind="movie",
            year=2021,
            external_ids_json=_ids_json(tmdb="438631"),
            canonical_provider="tmdb",
            category_id="movies",
        ),
    )

    result_id = item_repo.upsert(
        conn,
        _make_item(
            "Dune",
            kind="movie",
            year=2021,
            external_ids_json=_ids_json(tmdb="438631"),
            canonical_provider="tmdb",
            category_id="movies",
        ),
    )

    assert result_id == stored_id
    assert _count(conn, "movie") == 1


def test_upsert_tmdb_canonical_show_matches_by_tmdb_id(conn: sqlite3.Connection) -> None:
    """A show whose canonical provider is TMDB is found by its TMDB id."""
    stored_id = item_repo.insert(
        conn,
        _make_item("Bref (2011)", year=2011, external_ids_json=_ids_json(tmdb="39275"), canonical_provider="tmdb"),
    )

    result_id = item_repo.upsert(
        conn,
        _make_item("Bref", year=2011, external_ids_json=_ids_json(tmdb="39275"), canonical_provider="tmdb"),
    )

    assert result_id == stored_id
    assert _count(conn) == 1


def test_upsert_id_shared_by_two_rows_takes_title_path_and_logs(
    conn: sqlite3.Connection, caplog: pytest.LogCaptureFixture
) -> None:
    """Two rows hold tvdb 79168: the write runs the title path, logs the ids, merges nothing.

    The incoming title resolves to the SECOND holder, so a write that took the
    first holder of an ambiguous id instead of the title path is caught.
    """
    friends_id = item_repo.insert(
        conn, _make_item("Friends", external_ids_json=_ids_json(tvdb="79168"), canonical_provider="tvdb")
    )
    uncut_id = item_repo.insert(
        conn, _make_item("Friends [UNCUT]", external_ids_json=_ids_json(tvdb="79168"), canonical_provider="tvdb")
    )

    with caplog.at_level(logging.WARNING):
        result_id = item_repo.upsert(
            conn, _make_item("Friends [UNCUT]", external_ids_json=_ids_json(tvdb="79168"), canonical_provider="tvdb")
        )

    # The first holder (by id) is « Friends »: only the title path reaches the uncut row.
    assert result_id == uncut_id, "the title path must pick the row titled « Friends [UNCUT] »"
    assert _count(conn) == 2, "an ambiguous id must never merge the duplicate rows"
    events = _events(caplog, "indexer.upsert.external_id_ambiguous")
    assert events, f"expected the ambiguity to be logged; got {[r.msg for r in caplog.records]}"
    assert events[0]["provider"] == "tvdb"
    assert events[0]["series_id"] == "79168"
    assert events[0]["item_ids"] == [friends_id, uncut_id]


def test_upsert_ambiguous_id_prefers_the_holder_in_the_incoming_folder(
    conn: sqlite3.Connection, caplog: pytest.LogCaptureFixture
) -> None:
    """Two rows hold tvdb 275274; a re-scan of one holder's folder updates that holder, no phantom.

    « Rick and Morty (2013) » is stored with its year in its title, so the title
    path (« Rick and Morty » 2013) misses it and would insert a phantom row in its
    folder. The holder whose ``dispatch_path`` is the incoming folder wins.
    """
    ids = _ids_json(tvdb="275274")
    misdated_id = item_repo.insert(
        conn, _make_item("Rick et Morty", year=2006, external_ids_json=ids, canonical_provider="tvdb")
    )
    right_id = item_repo.insert(
        conn, _make_item("Rick and Morty (2013)", year=2013, external_ids_json=ids, canonical_provider="tvdb")
    )
    misdated_dir = "/Volumes/Disk1/series/Rick et Morty (2006)"
    right_dir = "/Volumes/Disk1/series/Rick and Morty (2013)"
    for item_id, folder in ((misdated_id, misdated_dir), (right_id, right_dir)):
        item_repo.upsert_attr(conn, ItemAttributeRow(item_id=item_id, key=item_repo._ATTR_DISPATCH_PATH, value=folder))
    incoming = _make_item("Rick and Morty (2013)", year=2013, external_ids_json=ids, canonical_provider="tvdb")

    with caplog.at_level(logging.INFO):
        result_id = upsert_item_with_attrs(conn, asdict(incoming), {item_repo._ATTR_DISPATCH_PATH: right_dir})

    assert result_id == right_id, "the holder in the incoming folder must be updated, not a phantom inserted"
    assert _count(conn) == 2
    updates = _events(caplog, "indexer.item.upsert_update")
    assert [u["matched_by"] for u in updates] == ["dispatch_path"]


def test_upsert_ambiguous_id_with_no_holder_in_the_folder_keeps_the_title_path(
    conn: sqlite3.Connection, caplog: pytest.LogCaptureFixture
) -> None:
    """Two holders, neither in the incoming folder: the title path decides and the ambiguity is logged."""
    ids = _ids_json(tvdb="79168")
    item_repo.insert(conn, _make_item("Friends", external_ids_json=ids, canonical_provider="tvdb"))
    uncut_id = item_repo.insert(conn, _make_item("Friends [UNCUT]", external_ids_json=ids, canonical_provider="tvdb"))
    item_repo.upsert_attr(
        conn, ItemAttributeRow(item_id=uncut_id, key=item_repo._ATTR_DISPATCH_PATH, value="/Volumes/Disk1/series/X")
    )

    with caplog.at_level(logging.INFO):
        result_id = item_repo.upsert(
            conn,
            _make_item("Friends [UNCUT]", external_ids_json=ids, canonical_provider="tvdb"),
            dispatch_path="/Volumes/Disk2/series/Friends [UNCUT]",
        )

    assert result_id == uncut_id
    assert _count(conn) == 2
    assert _events(caplog, "indexer.upsert.external_id_ambiguous")
    assert [u["matched_by"] for u in _events(caplog, "indexer.item.upsert_update")] == ["title"]


def test_upsert_ambiguous_id_with_several_holders_in_the_folder_keeps_the_title_path(
    conn: sqlite3.Connection,
) -> None:
    """Two holders recorded in the same folder: the folder decides nothing, the title path does."""
    ids = _ids_json(tvdb="79168")
    folder = "/Volumes/Disk1/series/Friends"
    item_repo.insert(conn, _make_item("Friends", external_ids_json=ids, canonical_provider="tvdb"))
    uncut_id = item_repo.insert(conn, _make_item("Friends [UNCUT]", external_ids_json=ids, canonical_provider="tvdb"))
    for item_id in (uncut_id - 1, uncut_id):
        item_repo.upsert_attr(conn, ItemAttributeRow(item_id=item_id, key=item_repo._ATTR_DISPATCH_PATH, value=folder))

    result_id = item_repo.upsert(
        conn, _make_item("Friends [UNCUT]", external_ids_json=ids, canonical_provider="tvdb"), dispatch_path=folder
    )

    assert result_id == uncut_id
    assert _count(conn) == 2


def test_upsert_without_ids_keeps_the_title_path(conn: sqlite3.Connection) -> None:
    """A row without provider ids updates the row its title names, and never creates one."""
    stored_id = item_repo.insert(conn, _make_item("Foo", kind="movie", year=2020, category_id="movies"))

    result_id = item_repo.upsert(conn, _make_item("Foo", kind="movie", year=2020, category_id="movies"))
    with pytest.raises(item_repo.MissingProviderIdError):
        item_repo.upsert(conn, _make_item("Bar", kind="movie", year=2020, category_id="movies"))

    assert result_id == stored_id
    assert _count(conn, "movie") == 1


def test_upsert_remakes_with_distinct_ids_stay_two_rows(conn: sqlite3.Connection) -> None:
    """« Scrubs (2026) » tvdb 465690 and « Scrubs (2001) » tvdb 76156 stay two rows."""
    original_id = item_repo.upsert(
        conn,
        _make_item("Scrubs (2001)", year=2001, external_ids_json=_ids_json(tvdb="76156"), canonical_provider="tvdb"),
    )
    revival_id = item_repo.upsert(
        conn,
        _make_item("Scrubs (2026)", year=2026, external_ids_json=_ids_json(tvdb="465690"), canonical_provider="tvdb"),
    )

    assert revival_id != original_id
    assert _count(conn) == 2


def test_upsert_same_id_other_explicit_year_stays_two_rows(
    conn: sqlite3.Connection, caplog: pytest.LogCaptureFixture
) -> None:
    """« Rick et Morty (2006) » and « Rick and Morty (2013) » share tvdb 275274: two folders, two rows."""
    misdated_id = item_repo.upsert(
        conn,
        _make_item(
            "Rick et Morty (2006)", year=2006, external_ids_json=_ids_json(tvdb="275274"), canonical_provider="tvdb"
        ),
    )

    with caplog.at_level(logging.WARNING):
        right_id = item_repo.upsert(
            conn,
            _make_item(
                "Rick and Morty (2013)",
                year=2013,
                external_ids_json=_ids_json(tvdb="275274"),
                canonical_provider="tvdb",
            ),
        )

    assert right_id != misdated_id
    assert _count(conn) == 2
    stored = item_repo.get_by_id(conn, misdated_id)
    assert stored is not None
    assert stored.year == 2006
    events = _events(caplog, "indexer.upsert.external_id_year_mismatch")
    assert events, f"expected the year mismatch to be logged; got {[r.msg for r in caplog.records]}"
    assert events[0]["item_id"] == misdated_id
    assert events[0]["stored_year"] == 2006
    assert events[0]["incoming_year"] == 2013


@pytest.mark.parametrize("became", ["the folder written", "gone"])
def test_a_corrected_folder_that_gets_a_new_row_is_no_second_folder(
    conn: sqlite3.Connection, caplog: pytest.LogCaptureFixture, tmp_path: Path, became: str
) -> None:
    """« The Virtues (2019) » corrected into « Maid (2021) »: said as what it is, and not as a warning.

    Killed by: the eight warnings of 2026-12-28, which named two folders where the disk held one.
    """
    films = tmp_path / "series"
    new = films / "Maid (2021)"
    new.mkdir(parents=True)
    conn.execute("INSERT INTO disk (uuid, label, mount_path, is_mounted) VALUES ('u', 'Disk1', ?, 1)", (str(tmp_path),))
    ids = {"external_ids_json": _ids_json(tvdb="362696"), "canonical_provider": "tvdb"}
    stored = item_repo.upsert(conn, _make_item("The Virtues", year=2019, **ids))
    old = new if became == "the folder written" else films / "The Virtues (2019)"
    item_repo.upsert_attr(conn, ItemAttributeRow(item_id=stored, key="dispatch_path", value=str(old)))

    with patch.object(item_repo, "is_mounted", return_value=True), caplog.at_level(logging.INFO):
        item_repo.upsert(conn, _make_item("Maid", year=2021, **ids), dispatch_path=str(new))

    assert _events(caplog, "indexer.upsert.external_id_year_mismatch") == []
    assert _events(caplog, "indexer.upsert.corrected_folder_new_row")


def test_upsert_by_id_keeps_the_stored_title(conn: sqlite3.Connection) -> None:
    """The UPDATE reached by id never rewrites ``title``."""
    stored_id = item_repo.insert(
        conn,
        _make_item("Silo (2023)", year=2023, external_ids_json=_ids_json(tvdb="361753"), canonical_provider="tvdb"),
    )

    result_id = item_repo.upsert(
        conn, _make_item("Silo", year=2023, external_ids_json=_ids_json(tvdb="361753"), canonical_provider="tvdb")
    )

    assert result_id == stored_id
    stored = item_repo.get_by_id(conn, stored_id)
    assert stored is not None
    assert stored.title == "Silo (2023)"


def test_upsert_by_id_backfills_a_year_another_row_of_its_title_holds(conn: sqlite3.Connection) -> None:
    """A year-less row found by id takes the year another row of its title holds: no UNIQUE forbids it (K2)."""
    yearless_id = item_repo.insert(
        conn, _make_item("Foo", external_ids_json=_ids_json(tvdb="111"), canonical_provider="tvdb")
    )
    item_repo.insert(
        conn, _make_item("Foo", year=2020, external_ids_json=_ids_json(tvdb="222"), canonical_provider="tvdb")
    )

    result_id = item_repo.upsert(
        conn, _make_item("Foo", year=2020, external_ids_json=_ids_json(tvdb="111"), canonical_provider="tvdb")
    )

    assert result_id == yearless_id
    stored = item_repo.get_by_id(conn, yearless_id)
    assert stored is not None
    assert stored.year == 2020
    assert _count(conn) == 2


def test_upsert_yearless_by_id_picks_the_holder_without_the_ambiguity_warning(
    conn: sqlite3.Connection, caplog: pytest.LogCaptureFixture
) -> None:
    """« Foo » 2020 tvdb 111 and « Foo » 2021 tvdb 222; a year-less « Foo » tvdb 111 updates the 2020 row.

    The id decides between the two remakes, so the year-less guess warning of the
    title path is not logged, and the update log names the provider id as the key.
    """
    foo_2020 = item_repo.insert(
        conn, _make_item("Foo", year=2020, external_ids_json=_ids_json(tvdb="111"), canonical_provider="tvdb")
    )
    item_repo.insert(
        conn, _make_item("Foo", year=2021, external_ids_json=_ids_json(tvdb="222"), canonical_provider="tvdb")
    )

    with caplog.at_level(logging.INFO):
        result_id = item_repo.upsert(
            conn, _make_item("Foo", external_ids_json=_ids_json(tvdb="111"), canonical_provider="tvdb")
        )

    assert result_id == foo_2020
    assert _count(conn) == 2
    assert not _events(caplog, "indexer.item.ambiguous_yearless_match")
    updates = _events(caplog, "indexer.item.upsert_update")
    assert [u["matched_by"] for u in updates] == ["provider_id"]


def test_upsert_update_log_names_the_title_path(conn: sqlite3.Connection, caplog: pytest.LogCaptureFixture) -> None:
    """A row matched by its title (no id on the incoming row) is logged ``matched_by="title"``."""
    stored_id = item_repo.insert(conn, _make_item("Foo", year=2020))

    with caplog.at_level(logging.INFO):
        result_id = item_repo.upsert(conn, _make_item("Foo (2020)", year=2020))

    assert result_id == stored_id
    updates = _events(caplog, "indexer.item.upsert_update")
    assert [u["matched_by"] for u in updates] == ["title"]


def test_get_by_canonical_id_ignores_a_placeholder_id(conn: sqlite3.Connection) -> None:
    """A leaked placeholder id (``0``) never matches a row."""
    item_repo.insert(conn, _make_item("Foo", external_ids_json=_ids_json(tvdb="0"), canonical_provider="tvdb"))

    found = item_repo.get_by_canonical_id(
        conn, _make_item("Bar", external_ids_json=_ids_json(tvdb="0"), canonical_provider="tvdb")
    )

    assert found is None


def test_get_by_canonical_id_filters_on_kind(conn: sqlite3.Connection) -> None:
    """A movie and a show sharing a TMDB number are distinct identities."""
    item_repo.insert(
        conn,
        _make_item(
            "Foo", kind="movie", external_ids_json=_ids_json(tmdb="42"), canonical_provider="tmdb", category_id="movies"
        ),
    )

    found = item_repo.get_by_canonical_id(
        conn, _make_item("Foo", external_ids_json=_ids_json(tmdb="42"), canonical_provider="tmdb")
    )

    assert found is None


# ---------------------------------------------------------------------------
# The order: the provider id, then the folder's owner, then the title.
# ---------------------------------------------------------------------------

# Spelled with escapes: the accent is what the NFC/NFD and case match turns on,
# and the test-prose ratchet counts an accented literal as French.
_E_ACUTE = "\N{LATIN SMALL LETTER E WITH ACUTE}"


def _in_folder(conn: sqlite3.Connection, row: MediaItemRow, folder: str) -> int:
    """Insert *row* and record *folder* as its ``dispatch_path``.

    Args:
        conn: Open connection.
        row: The row to insert.
        folder: Its media folder.

    Returns:
        The inserted row's id.
    """
    item_id = item_repo.insert(conn, row)
    item_repo.upsert_attr(conn, ItemAttributeRow(item_id=item_id, key=item_repo._ATTR_DISPATCH_PATH, value=folder))
    return item_id


def test_upsert_provider_id_wins_over_the_folder_owner(
    conn: sqlite3.Connection, caplog: pytest.LogCaptureFixture
) -> None:
    """The one holder of the incoming id is updated even when another row owns the folder."""
    folder = "/Volumes/Disk1/series/Severance (2022)"
    owner_id = _in_folder(conn, _make_item("Severance", year=2022), folder)
    holder_id = item_repo.insert(
        conn, _make_item("Severance", year=None, external_ids_json=_ids_json(tvdb="371980"), canonical_provider="tvdb")
    )

    with caplog.at_level(logging.INFO):
        result_id = item_repo.upsert(
            conn,
            _make_item("Severance", year=2022, external_ids_json=_ids_json(tvdb="371980"), canonical_provider="tvdb"),
            existing_id=owner_id,
            dispatch_path=folder,
        )

    assert result_id == holder_id
    assert [u["matched_by"] for u in _events(caplog, "indexer.item.upsert_update")] == ["provider_id"]


def test_upsert_ambiguous_id_finds_its_holder_on_an_nfd_or_case_variant_of_the_folder(conn: sqlite3.Connection) -> None:
    """Two holders of one id: the one whose folder matches on the NFC+casefold key wins, not verbatim only."""
    ids = _ids_json(tvdb="76703")
    stored = f"/Volumes/Disk1/s{_E_ACUTE}ries/Pok{_E_ACUTE}mon (1997)"
    holder_id = _in_folder(
        conn, _make_item("Pokemon (1997)", year=1997, external_ids_json=ids, canonical_provider="tvdb"), stored
    )
    _in_folder(
        conn,
        _make_item("Pokemon Indigo", year=1997, external_ids_json=ids, canonical_provider="tvdb"),
        "/Volumes/Disk2/series/Pokemon Indigo",
    )
    walked = unicodedata.normalize("NFD", stored).upper()

    result_id = item_repo.upsert(
        conn,
        _make_item("Pokemon", year=1997, external_ids_json=ids, canonical_provider="tvdb"),
        dispatch_path=walked,
    )

    assert result_id == holder_id
    assert _count(conn) == 2


def test_upsert_without_a_provider_match_reuses_the_folder_owner_and_heals_its_title(
    conn: sqlite3.Connection, caplog: pytest.LogCaptureFixture
) -> None:
    """No row holds the id: the folder's owner, whose title drifted, is updated and its title healed."""
    folder = "/Volumes/Disk1/series/Silo (2023)"
    owner_id = _in_folder(conn, _make_item("Silo (2023) [MULTi]", year=2023), folder)

    with caplog.at_level(logging.INFO):
        result_id = item_repo.upsert(
            conn,
            _make_item("Silo (2023)", year=2023, external_ids_json=_ids_json(tvdb="361753"), canonical_provider="tvdb"),
            existing_id=owner_id,
            dispatch_path=folder,
        )

    assert result_id == owner_id
    assert _count(conn) == 1
    assert conn.execute("SELECT title FROM media_item WHERE id = ?", (owner_id,)).fetchone()[0] == "Silo"
    assert [u["matched_by"] for u in _events(caplog, "indexer.item.upsert_update")] == ["folder_owner"]


def test_upsert_does_not_reuse_a_folder_owner_with_a_conflicting_provider_id(conn: sqlite3.Connection) -> None:
    """The folder's owner names another id of the same provider: another work, so it is left alone."""
    folder = "/Volumes/Disk1/series/Dune"
    owner_id = _in_folder(
        conn,
        _make_item("Dune Prophecy", year=2024, external_ids_json=_ids_json(tvdb="1111"), canonical_provider="tvdb"),
        folder,
    )
    owner_ids = conn.execute("SELECT external_ids_json FROM media_item WHERE id = ?", (owner_id,)).fetchone()[0]

    result_id = item_repo.upsert(
        conn,
        _make_item("Dune", year=2024, external_ids_json=_ids_json(tvdb="2222"), canonical_provider="tvdb"),
        existing_id=owner_id,
        dispatch_path=folder,
    )

    assert result_id != owner_id
    row = conn.execute("SELECT title, external_ids_json FROM media_item WHERE id = ?", (owner_id,)).fetchone()
    assert tuple(row) == ("Dune Prophecy", owner_ids), "the other work's row is untouched"


def test_upsert_with_no_id_and_no_folder_owner_falls_back_to_the_title(
    conn: sqlite3.Connection, caplog: pytest.LogCaptureFixture
) -> None:
    """No provider id, no folder owner: the title path finds the stored row."""
    stored_id = item_repo.insert(conn, _make_item("Fargo", year=2014))

    with caplog.at_level(logging.INFO):
        result_id = item_repo.upsert(
            conn, _make_item("Fargo (2014)", year=2014), dispatch_path="/Volumes/D/series/Fargo"
        )

    assert result_id == stored_id
    assert [u["matched_by"] for u in _events(caplog, "indexer.item.upsert_update")] == ["title"]


def test_upsert_by_id_heals_the_title_of_the_folder_owner_only(conn: sqlite3.Connection) -> None:
    """An id match on the folder's own row heals its title; on a row outside the folder it keeps it."""
    folder = "/Volumes/Disk1/series/Silo (2023)"
    owner_id = _in_folder(conn, _make_item("Silo [MULTi]", year=2023), folder)
    holder_id = item_repo.insert(
        conn,
        _make_item("Silo (2023)", year=2023, external_ids_json=_ids_json(tvdb="361753"), canonical_provider="tvdb"),
    )
    incoming = _make_item("Silo", year=2023, external_ids_json=_ids_json(tvdb="361753"), canonical_provider="tvdb")

    assert item_repo.upsert(conn, incoming, existing_id=owner_id, dispatch_path=folder) == holder_id
    assert conn.execute("SELECT title FROM media_item WHERE id = ?", (holder_id,)).fetchone()[0] == "Silo (2023)"

    assert item_repo.upsert(conn, incoming, existing_id=holder_id, dispatch_path=folder) == holder_id
    assert conn.execute("SELECT title FROM media_item WHERE id = ?", (holder_id,)).fetchone()[0] == "Silo"
