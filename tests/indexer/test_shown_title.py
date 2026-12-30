"""The title and the year a filed medium is said by: its folder's, whatever its sheet was given."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from personalscraper.conf.models.config import Config
from personalscraper.indexer.library_view import IndexItem, LibraryIndex, ListingOrder
from personalscraper.indexer.scanner._modes._item_stage import scan_and_stage_dir
from tests.commands._e2e_helpers import make_synthetic_db, make_test_config_with_db, seed_disk


@pytest.fixture
def config(tmp_path: Path, test_config: Config) -> Config:
    """A configuration whose first disk is a temporary folder the index knows.

    Args:
        tmp_path: The test's folder.
        test_config: The suite's configuration.

    Returns:
        The configuration.
    """
    db_path = make_synthetic_db(tmp_path)
    cfg = make_test_config_with_db(test_config, db_path)
    mount = Path(cfg.disks[0].path)
    mount.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        seed_disk(conn, cfg.disks[0].id, mount)
    return cfg


def _index(config: Config, tvdb: int, folder: str, sheet: str) -> None:
    """File a show with one episode and read it into the index, as a scan does.

    Args:
        config: The configuration.
        tvdb: The show's TVDB id.
        folder: The folder's name.
        sheet: What the NFO holds beside the id.
    """
    from personalscraper.dispatch.post_maintenance import run_scoped_refresh  # noqa: PLC0415

    place = Path(config.disks[0].path) / config.category("tv_shows").folder_name / folder
    (place / "Saison 01").mkdir(parents=True, exist_ok=True)
    (place / "Saison 01" / "S01E01 - x.mkv").write_bytes(folder.encode() * 9000)
    (place / "tvshow.nfo").write_text(
        f'<tvshow>{sheet}<uniqueid type="tvdb" default="true">{tvdb}</uniqueid></tvshow>', encoding="utf-8"
    )
    conn = sqlite3.connect(str(config.indexer.db_path), isolation_level=None)
    scan_and_stage_dir(conn, place, config.disks[0], "tv_shows", "show")
    conn.close()
    run_scoped_refresh(config, config.disks[0].id, [place])


def _listed(config: Config, query: str | None = None) -> list[IndexItem]:
    """The library, as its page lists it from A to Z.

    Args:
        config: The configuration.
        query: The text searched.

    Returns:
        The media.
    """
    db_path = config.indexer.db_path
    assert db_path is not None
    with LibraryIndex(db_path).reader() as reader:
        page = reader.page(categories=frozenset(), query=query, order=ListingOrder.AZ, reversed_=False, page=0)
    return list(page.items)


@pytest.mark.parametrize(
    ("folder", "sheet", "said", "year"),
    [
        # The sheet restores what the folder cannot hold, or lost.
        (
            "The Rookie Le Flic (2018)",
            "<title>The Rookie : Le Flic</title><year>2018</year>",
            "The Rookie : Le Flic",
            2018,
        ),
        ("La cour de recre (1997)", "<title>La cour de récré</title>", "La cour de récré", 1997),
        ("Qui a tué Sara (2021)", "<title>Qui a tué Sara ?</title>", "Qui a tué Sara ?", 2021),
        ("Fargo", "<title>Fargo</title><year>2014</year>", "Fargo", 2014),
        ("Doctor Who (2005) (2005)", "<title>Doctor Who (2005)</title><year>2005</year>", "Doctor Who", 2005),
        # A translation, and a year counted from another day: the folder keeps its own.
        ("Sur écoute (2002)", "<title>The Wire</title>", "Sur écoute", 2002),
        ("SAV des émissions (2005)", "<title>SAV des émissions</title><year>2006</year>", "SAV des émissions", 2005),
        # The right ids under the title, the year, of another show.
        (
            "Les Animaniacs (1993)",
            "<title>Demain nous appartient</title><year>2017</year>",
            "Les Animaniacs",
            1993,
        ),
        ("Fable", "<title>Another show</title><year>2017</year>", "Fable", None),
    ],
)
def test_a_medium_is_said_by_the_title_and_the_year_of_its_folder(
    config: Config, folder: str, sheet: str, said: str, year: int | None
) -> None:
    """The person named it so; the sheet only spells whole the title they know."""
    _index(config, 1, folder, sheet)

    assert [(one.title, one.year) for one in _listed(config)] == [(said, year)]


def test_a_medium_is_found_by_its_other_titles_and_filed_under_the_one_said(config: Config) -> None:
    """« The Wire » finds « Sur écoute », between Rome and Treme; the title of another show finds nothing."""
    _index(config, 1, "Rome (2005)", "<title>Rome</title>")
    _index(config, 2, "Sur écoute (2002)", "<title>Sur écoute</title><originaltitle>The Wire</originaltitle>")
    _index(config, 3, "Treme (2010)", "<title>Treme</title>")
    _index(config, 4, "Les Animaniacs (1993)", "<title>Demain nous appartient</title><year>2017</year>")

    assert [one.title for one in _listed(config)] == ["Les Animaniacs", "Rome", "Sur écoute", "Treme"]
    assert [one.title for one in _listed(config, "the wire")] == ["Sur écoute"]
    assert [one.title for one in _listed(config, "ecoute")] == ["Sur écoute"]
    assert _listed(config, "Demain nous") == []


def test_a_sheet_put_right_takes_its_former_title_back(config: Config) -> None:
    """What an earlier sheet added leaves with it."""
    _index(config, 1, "Sur écoute (2002)", "<title>Sur Écoute !</title><originaltitle>The Wire</originaltitle>")
    _index(config, 1, "Sur écoute (2002)", "<title>Wiretap</title>")

    assert [one.title for one in _listed(config)] == ["Sur écoute"]
    assert _listed(config, "the wire") == []
