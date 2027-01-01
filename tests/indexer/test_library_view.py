"""The library view's SQL listing against the Python listing it replaces.

The oracle below is the listing as the application computed it before the indexer did:
every live row read, the id-less ones dropped, then filtered, sorted (stable over the
recent order, reversed by a second pass) and sliced in Python. ``LibraryReader.page``
must give the same item ids and the same three counts for every order, direction,
question, category set and page.
"""

from __future__ import annotations

import json
import sqlite3
import time
import unicodedata
from collections.abc import Sequence
from pathlib import Path

import pytest

from personalscraper.core.title_search import best_rank, folded, says_something
from personalscraper.indexer.library_view import (
    LIBRARY_PAGE_SIZE,
    MARKED_ORDERS,
    IndexUnavailable,
    LibraryIndex,
    LibraryReader,
    ListingOrder,
    french_key,
    index_letter,
    parse_ids,
)
from tests._doubles.idle_wal import leave_wal_database, refuse_idle_wal_read_only
from tests.unit.app.library.world import FixtureIndex

# The listing's query before it moved: every live row, the most recently added first.
_ORACLE_SQL = (
    "SELECT m.id, m.title, m.title_sort, m.original_title, m.category_id, m.external_ids_json, m.kind, m.year"
    " FROM media_item m"
    " WHERE (EXISTS (SELECT 1 FROM media_release r JOIN media_file f ON f.release_id = r.id"
    " WHERE r.item_id = m.id AND f.deleted_at IS NULL)"
    " OR EXISTS (SELECT 1 FROM season s JOIN episode e ON e.season_id = s.id"
    " JOIN media_release r ON r.episode_id = e.id JOIN media_file f ON f.release_id = r.id"
    " WHERE s.item_id = m.id AND f.deleted_at IS NULL))"
    " ORDER BY m.date_created DESC, m.id DESC"
)

_Row = tuple[int, str, str, str | None, str, str, int | None]


def _oracle_rows(conn: sqlite3.Connection) -> list[_Row]:
    """Every live, identified row as the Python listing read it.

    Args:
        conn: The index.

    Returns:
        ``(id, title, sort title, original, category, kind, year)`` a row, most recently added first.
    """
    return [
        (item_id, title, title_sort or title, original, category, kind, year)
        for item_id, title, title_sort, original, category, ids, kind, year in conn.execute(_ORACLE_SQL)
        if parse_ids(ids)
    ]


def _oracle_rank(row: _Row, query: str) -> int | None:
    """How well a row answers a search: its title, then its original title. ``test_title_search.py`` holds the rule."""
    return best_rank((row[1], row[1], row[3]), query)


def _oracle_page(
    rows: Sequence[_Row],
    *,
    categories: frozenset[str],
    query: str | None,
    order: ListingOrder,
    reversed_: bool,
    page: int,
) -> tuple[list[int], int, int, int]:
    """One page as the Python listing cut it.

    Returns:
        ``(item ids, total, matching, loaded)``.
    """
    searched = says_something(query)
    selected = [
        row
        for row in rows
        if (not categories or row[4] in categories) and (not searched or _oracle_rank(row, query or "") is not None)
    ]
    if order is not ListingOrder.RECENT:
        selected.sort(key=lambda row: french_key(row[2]))
    if order is ListingOrder.YEAR:
        selected.sort(key=lambda row: (row[6] is None, -(row[6] or 0)))
    if order is ListingOrder.KIND:
        selected.sort(key=lambda row: row[5] != "movie")
    if reversed_:
        selected.reverse()
    if searched:
        selected.sort(key=lambda row: _oracle_rank(row, query or "") or 0)
    filtered = bool(categories) or searched
    cut = selected[page * LIBRARY_PAGE_SIZE : (page + 1) * LIBRARY_PAGE_SIZE]
    return [row[0] for row in cut], len(selected) if filtered else len(rows), len(selected), len(rows)


@pytest.fixture(scope="module")
def seeded(tmp_path_factory: pytest.TempPathFactory) -> FixtureIndex:
    """An index holding every case the orders and the search must agree on.

    Accented, ligatured, case-only-different and equal-key titles, equal creation times,
    an empty sort title, an original title, an id-less row, a placeholder-id row, a
    phantom 0-file row, a row whose only file is tombstoned, shows, several categories,
    and two full pages plus one row of listed entries.
    """
    index = FixtureIndex(tmp_path_factory.mktemp("view") / "library.db")
    listed: list[int] = []

    def movie(title: str, tmdb: str, **kwargs: object) -> int:
        item = index.item(title, tmdb=tmdb, **kwargs)  # type: ignore[arg-type]
        index.movie_file(item, f"films/{tmdb}")
        listed.append(item)
        return item

    movie("Eagle", "1")
    movie("Élite", "2")
    movie("élite", "3")
    movie("Eternals", "4", category="movies_animation")
    movie("cote", "5")
    movie("côte", "6")
    movie("Côte", "7", category="anime")
    movie("Œdipe", "8")
    movie("Oedipe", "9")
    movie("Œdipe", "10", year=2021, created=1_600_000_000)
    movie("Œdipe", "11", year=2022, created=1_600_000_000)
    movie("Same", "12", title_sort="Same")
    movie("Same", "13", year=2021, title_sort="Same", category="anime")
    movie("Le Bureau", "14", title_sort="Bureau", original_title="Le Bureau des légendes")
    movie("Ångström", "15", category="movies_animation", year=None)
    empty_sort = movie("Zèbre", "16")
    index.conn.execute("UPDATE media_item SET title_sort = '' WHERE id = ?", (empty_sort,))
    for number in range(17, 37):
        movie(f"Filler {number:02d}", str(number), category="movies" if number % 3 else "anime")
    show = index.item("Œuvre", kind="show", tvdb="501")
    index.episodes(show, 1, [1, 2], folder="series/Oeuvre")
    listed.append(show)
    imdb_only = index.item("Imdb Only", imdb="tt0000042")
    index.movie_file(imdb_only, "films/imdb")
    listed.append(imdb_only)
    for number in range(37, 48):
        movie(f"Late {number}", str(number), category="tv_shows")

    no_ids = index.item("No Id")
    index.movie_file(no_ids, "films/noid")
    placeholder = index.item("Placeholder", tmdb="0")
    index.movie_file(placeholder, "films/zero")
    index.item("Phantom", tmdb="900")
    gone = index.item("Gone", tmdb="901")
    index.movie_file(gone, "films/gone", deleted=True)

    assert len(listed) == 2 * LIBRARY_PAGE_SIZE + 1
    return index


_QUERIES: tuple[str | None, ...] = (None, "", "   ", "e", "ÉLI", "oedipe", "œ", "légendes", "cote", "zzz", "́")
_CATEGORIES: tuple[frozenset[str], ...] = (
    frozenset(),
    frozenset({"movies"}),
    frozenset({"anime", "movies_animation"}),
    frozenset({"nothing"}),
)


@pytest.mark.parametrize("order", list(ListingOrder))
@pytest.mark.parametrize("reversed_", [False, True])
@pytest.mark.parametrize("query", _QUERIES)
@pytest.mark.parametrize("categories", _CATEGORIES, ids=lambda c: "+".join(sorted(c)) or "all")
def test_page_matches_the_python_listing(
    seeded: FixtureIndex,
    order: ListingOrder,
    reversed_: bool,
    query: str | None,
    categories: frozenset[str],
) -> None:
    """Every page of every question holds the oracle's items, in its order, with its counts."""
    rows = _oracle_rows(seeded.conn)
    with LibraryIndex(seeded.path).reader() as reader:
        pages = 0
        while True:
            want_ids, total, matching, loaded = _oracle_page(
                rows, categories=categories, query=query, order=order, reversed_=reversed_, page=pages
            )
            got = reader.page(categories=categories, query=query, order=order, reversed_=reversed_, page=pages)

            assert [item.item_id for item in got.items] == want_ids, f"page {pages}"
            assert (got.total, got.matching, got.loaded) == (total, matching, loaded)
            if not want_ids:
                break
            pages += 1
    assert pages == -(-matching // LIBRARY_PAGE_SIZE)


def test_the_seed_spans_three_pages(seeded: FixtureIndex) -> None:
    """The unfiltered listing is two full pages and one row: the last page holds one."""
    with LibraryIndex(seeded.path).reader() as reader:
        last = reader.page(categories=frozenset(), query=None, order=ListingOrder.AZ, reversed_=False, page=2)

    assert (len(last.items), last.loaded) == (1, 2 * LIBRARY_PAGE_SIZE + 1)


def test_live_items_category_counts_and_recent_match_the_python_reads(seeded: FixtureIndex) -> None:
    """The whole live list, the per-category counts and the recent strip are the oracle's."""
    rows = _oracle_rows(seeded.conn)
    counts: dict[str, int] = {}
    for row in rows:
        counts[row[4]] = counts.get(row[4], 0) + 1

    with LibraryIndex(seeded.path).reader() as reader:
        assert [item.item_id for item in reader.live_items()] == [row[0] for row in rows]
        assert reader.category_counts() == counts
        assert [item.item_id for item in reader.recent(12)] == [row[0] for row in rows[:12]]


def test_the_titles_of_an_unplugged_disk_are_still_listed(tmp_path: Path) -> None:
    """An unplugged disk loses nobody's title: the suggestions refresh takes what is not listed for gone."""
    index = FixtureIndex(tmp_path / "library.db")
    index.movie_file(index.item("Away", tmdb="1"), "films/away")
    index.conn.execute("UPDATE disk SET is_mounted = 0, mount_path = NULL")
    index.conn.commit()

    with LibraryIndex(index.path).reader() as reader:
        assert [item.title for item in reader.live_items()] == ["Away"]


def test_a_negative_page_is_refused(seeded: FixtureIndex) -> None:
    """A page below zero names no page."""
    with LibraryIndex(seeded.path).reader() as reader, pytest.raises(ValueError):
        reader.page(categories=frozenset(), query=None, order=ListingOrder.RECENT, reversed_=False, page=-1)


def test_the_reader_opens_nothing_writable(seeded: FixtureIndex) -> None:
    """A write through the reader raises, even with ``query_only`` lifted: the file is opened read-only."""
    with LibraryIndex(seeded.path).reader() as reader:
        conn = reader._conn  # the connection under test is private
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM media_item")
        conn.execute("PRAGMA query_only=OFF")
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM media_item")

    assert seeded.conn.execute("SELECT COUNT(*) FROM media_item").fetchone()[0] > 0


@pytest.mark.parametrize("content", [None, b"", b"not a database at all, just bytes" * 64])
def test_an_unreadable_index_is_unavailable(tmp_path: Path, content: bytes | None) -> None:
    """An absent file, an empty file and a file that is no database are refused at open, the cause kept."""
    path = tmp_path / "library.db"
    if content is not None:
        path.write_bytes(content)

    with pytest.raises(IndexUnavailable) as refused:
        LibraryIndex(path).reader()

    assert isinstance(refused.value.__cause__, sqlite3.Error)
    assert content is not None or not path.exists()


@pytest.fixture
def idle_wal_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A populated WAL ``library.db`` that no process holds, under an SQLite that cannot read it ``mode=ro``.

    Args:
        tmp_path: The test's directory.
        monkeypatch: The test's monkeypatch.

    Returns:
        The index's path.
    """
    path = tmp_path / "library.db"
    index = FixtureIndex(path)
    index.item("Idle WAL movie", tmdb="1")
    index.conn.close()
    leave_wal_database(path)
    refuse_idle_wal_read_only(monkeypatch)
    return path


def test_an_idle_wal_index_is_readable(idle_wal_index: Path) -> None:
    """A WAL index whose last writer closed (no ``-wal``/``-shm``) is read, not refused as unopenable."""
    with LibraryIndex(idle_wal_index).reader() as reader:
        assert reader.any_disk_unmounted() is False
        assert reader.holders("tmdb", "1")[0].title == "Idle WAL movie"


def test_an_idle_wal_reader_can_write_nothing(idle_wal_index: Path) -> None:
    """The retry connection is read-write at the file, but ``query_only``: every write is refused."""
    with LibraryIndex(idle_wal_index).reader() as reader:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            reader._conn.execute("DELETE FROM media_item")  # noqa: SLF001 — proving the connection refuses writes
        assert reader.holders("tmdb", "1")


def test_an_idle_wal_index_is_readable_with_the_real_sqlite(tmp_path: Path) -> None:
    """Whatever the SQLite build refuses or accepts, an idle WAL index reads (no double in the way)."""
    path = tmp_path / "library.db"
    FixtureIndex(path).conn.close()
    leave_wal_database(path)

    with LibraryIndex(path).reader() as reader:
        assert reader.any_disk_unmounted() is False


def test_the_titles_without_identifier_counted_are_the_ones_listed(tmp_path: Path) -> None:
    """The System screen counted a film known by its IMDb id alone, and a title whose files are gone: the list none."""
    index = FixtureIndex(tmp_path / "library.db")
    index.movie_file(index.item("Known at IMDb", imdb="tt0000001"), "films/imdb")
    index.movie_file(index.item("Known at TMDB", tmdb="1", canonical="tmdb"), "films/tmdb")
    index.movie_file(index.item("Nameless"), "films/nameless")
    index.item("Gone, and nameless")
    index.conn.commit()

    with LibraryIndex(index.path).reader() as reader:
        listed = [one.title for one in reader.unidentified_items()]
        counted = reader.index_figures().unidentified

    assert listed == ["Nameless"]
    assert counted == 1


def test_any_disk_unmounted(tmp_path: Path) -> None:
    """The reader says whether the index knows a disk that is not mounted."""
    index = FixtureIndex(tmp_path / "library.db")
    with LibraryIndex(index.path).reader() as reader:
        assert reader.any_disk_unmounted() is False
    index.mount(2, None)
    with LibraryIndex(index.path).reader() as reader:
        assert reader.any_disk_unmounted() is True
    index.conn.close()


def test_parse_ids_keeps_the_wire_order_and_drops_placeholders() -> None:
    """TVDB, TMDB, IMDb in that order; placeholders and malformed values dropped."""
    raw = json.dumps({"imdb": {"series_id": "tt1"}, "tmdb": {"series_id": "0"}, "tvdb": {"series_id": " 7 "}})

    assert list(parse_ids(raw).items()) == [("tvdb", 7), ("imdb", "tt1")]
    assert parse_ids("not json") == {}


def test_a_page_past_any_integer_is_empty(seeded: FixtureIndex) -> None:
    """A page whose offset no SQLite integer holds is past the end: empty, the counts kept."""
    with LibraryIndex(seeded.path).reader() as reader:
        first = reader.page(categories=frozenset(), query=None, order=ListingOrder.AZ, reversed_=False, page=0)
        far = reader.page(categories=frozenset(), query=None, order=ListingOrder.AZ, reversed_=False, page=10**30)

    assert far.items == ()
    assert (far.total, far.matching, far.loaded) == (first.total, first.matching, first.loaded)


class _WriterBetweenReads(sqlite3.Connection):
    """A reader connection that lets a second connection write right after the counts are read."""

    write: str = ""
    db_path: Path = Path()
    refused: list[str] = []

    def execute(self, sql: str, parameters: object = (), /) -> sqlite3.Cursor:  # type: ignore[override]
        """Run one statement; after the ``COUNT`` one, a writer tombstones a file and commits.

        Args:
            sql: The statement.
            parameters: Its parameters.

        Returns:
            The statement's cursor, the counts already fetched for the ``COUNT`` one.
        """
        cursor = super().execute(sql, parameters)  # type: ignore[arg-type]
        if "COUNT(*)" not in sql:
            return cursor
        counts = cursor.fetchall()
        writer = sqlite3.connect(str(self.db_path), isolation_level=None, timeout=0)
        try:
            writer.execute(self.write)
        except sqlite3.OperationalError as exc:
            self.refused.append(str(exc))
        finally:
            writer.close()
        return _Fetched(counts)  # type: ignore[return-value]


class _Fetched:
    """A cursor already read: ``fetchone`` hands its first row."""

    def __init__(self, rows: list[tuple[int, int]]) -> None:
        """Keep the rows.

        Args:
            rows: The fetched rows.
        """
        self._rows = rows

    def fetchone(self) -> tuple[int, int]:
        """The first row.

        Returns:
            It.
        """
        return self._rows[0]


def test_the_counts_and_the_page_are_one_snapshot(tmp_path: Path) -> None:
    """A writer committing between the counts and the page cannot make them disagree."""
    index = FixtureIndex(tmp_path / "library.db")
    for number in range(3):
        index.movie_file(index.item(f"Movie {number}", tmdb=str(number + 1)), f"films/{number}")
    _WriterBetweenReads.db_path = index.path
    _WriterBetweenReads.write = "UPDATE media_file SET deleted_at = 1 WHERE id = (SELECT MIN(id) FROM media_file)"
    _WriterBetweenReads.refused = []
    conn = sqlite3.connect(
        f"{index.path.resolve().as_uri()}?mode=ro", uri=True, isolation_level=None, factory=_WriterBetweenReads
    )
    conn.row_factory = sqlite3.Row

    with LibraryReader(conn) as reader:
        got = reader.page(categories=frozenset(), query=None, order=ListingOrder.RECENT, reversed_=False, page=0)

    assert (len(got.items), got.loaded) == (got.loaded, 3)
    # Rollback journal: the read transaction's lock keeps the writer out until the page is read
    # (« database is locked »; macOS's SQLite says « disk I/O error », SQLITE_IOERR_LOCK).
    assert len(_WriterBetweenReads.refused) == 1
    index.conn.close()


def test_search_finds_a_displayed_title_by_the_folders_spelling_too(tmp_path: Path) -> None:
    """Row 413: the card says « The Rookie : Le Flic », the folder « The Rookie Le Flic »: either finds it."""
    index = FixtureIndex(tmp_path / "library.db")
    item_id = index.item("The Rookie Le Flic de Los Angeles", tmdb="79744")
    index.movie_file(item_id, "films/rookie")
    index.conn.execute(
        "INSERT INTO item_attribute(item_id, key, value) VALUES (?, 'display_title', ?)",
        (item_id, "The Rookie : Le Flic de Los Angeles"),
    )

    with LibraryIndex(index.path).reader() as reader:
        found = {
            query: reader.page(
                categories=frozenset(), query=query, order=ListingOrder.AZ, reversed_=False, page=0
            ).items
            for query in ("the rookie le flic", "the rookie : le flic", "le flic de los angeles ", "nothing like it")
        }
    index.conn.close()

    assert {query: [item.item_id for item in items] for query, items in found.items()} == {
        "the rookie le flic": [item_id],
        "the rookie : le flic": [item_id],
        "le flic de los angeles ": [item_id],
        "nothing like it": [],
    }
    shown = found["the rookie : le flic"][0]
    assert shown.title == "The Rookie : Le Flic de Los Angeles"


def test_a_search_finds_the_words_typed_and_puts_the_best_answers_first(tmp_path: Path) -> None:
    """« spiderman », « mr robot » and a typographic apostrophe find what the library holds.

    288 titles of 1,031 typed whole without their punctuation were not found. An original title or a translation is
    a title too.
    """
    index = FixtureIndex(tmp_path / "library.db")
    held = {}
    for number, (title, original) in enumerate(
        [("Spider-Man : No Way Home", None), ("Mr. Robot", None), ("L'Auberge espagnole", None), ("Spider-Man", None)]
        + [("Sur la route", "On the Road")]
    ):
        held[title] = index.item(title, tmdb=str(number + 1), original_title=original, created=1_700_000_000 - number)
        index.movie_file(held[title], f"films/{number}")
    index.conn.execute(
        "INSERT INTO item_attribute(item_id, key, value) VALUES (?, 'other_titles', ?)",
        (held["Mr. Robot"], "Monsieur Robot\nMr. Robot: Hacker"),
    )
    index.conn.commit()
    index.conn.close()

    def found(query: str, reversed_: bool = False) -> list[str]:
        with LibraryIndex(index.path).reader() as reader:
            page = reader.page(
                categories=frozenset(), query=query, order=ListingOrder.RECENT, reversed_=reversed_, page=0
            )
        assert page.matching == len(page.items)
        return [item.title for item in page.items]

    assert found("spiderman") == found("spiderman", reversed_=True) == ["Spider-Man", "Spider-Man : No Way Home"]
    assert found("robot mr") == found("hacker") == ["Mr. Robot"]
    assert found("l’auberge") == found("AUBERGE espagnole") == ["L'Auberge espagnole"]
    assert found("road") == ["Sur la route"]
    assert found("superman") == []


def test_pinned_expectations_anchor_the_oracle_helpers(tmp_path: Path) -> None:
    """Literal expectations the oracle's helpers cannot move: a ligature, an NFD title, a provider id map."""
    assert folded("Œdipe") == "oedipe"
    assert parse_ids('{"imdb": {"series_id": "tt9"}, "tmdb": {"series_id": "12"}}') == {"tmdb": 12, "imdb": "tt9"}

    index = FixtureIndex(tmp_path / "library.db")
    titles = ("Fable", "Élite", unicodedata.normalize("NFD", "Élite"), "Ecole", "Œdipe", "Oasis")
    for number, title in enumerate(titles, start=1):
        index.movie_file(index.item(title, tmdb=str(number)), f"films/{number}")
    with LibraryIndex(index.path).reader() as reader:
        got = reader.page(categories=frozenset(), query=None, order=ListingOrder.AZ, reversed_=False, page=0)
    index.conn.close()

    # Equal keys keep the recent order (the NFD row is younger); « Œ » folds to « oe », after « oa ».
    assert [(item.item_id, unicodedata.normalize("NFC", item.title)) for item in got.items] == [
        (4, "Ecole"),
        (3, "Élite"),
        (2, "Élite"),
        (1, "Fable"),
        (6, "Oasis"),
        (5, "Œdipe"),
    ]


def test_the_az_order_follows_the_title_the_card_says(tmp_path: Path) -> None:
    """Journeys 2026-12-25: « The Twilight Zone », filed under « La quatrième dimension », sorted under L."""
    index = FixtureIndex(tmp_path / "library.db")
    kid = index.item("Le Kid", tmdb="10098")
    twilight = index.item("Le Ballon rouge", tmdb="6357")
    zodiac = index.item("Zodiac", tmdb="1949")
    for item_id, folder in ((kid, "films/kid"), (twilight, "films/twilight"), (zodiac, "films/zodiac")):
        index.movie_file(item_id, folder)
    index.attribute(twilight, "display_title", "The Red Balloon")

    with LibraryIndex(index.path).reader() as reader:
        shown = {
            reversed_: [
                item.title
                for item in reader.page(
                    categories=frozenset(), query=None, order=ListingOrder.AZ, reversed_=reversed_, page=0
                ).items
            ]
            for reversed_ in (False, True)
        }
    index.conn.close()

    assert shown == {
        False: ["Le Kid", "The Red Balloon", "Zodiac"],
        True: ["Zodiac", "The Red Balloon", "Le Kid"],
    }


@pytest.mark.parametrize(
    ("title", "letter"),
    [
        ("Le Kid", "K"),
        ("La La Land", "L"),
        ("Les \u00c9lus", "E"),
        ("L'\u00c2ge d'or", "A"),
        ("L\u2019Atlantide", "A"),
        ("Un Long Dimanche", "L"),
        ("Des Racines", "R"),
        ("Lego", "L"),
        ("Une", "U"),
        ("Un + une", "U"),
        ("The Red Balloon", "T"),
        ("\u200eLa Bataille", "B"),
        ("Œdipe", "O"),
        ("Les 4 Fantastiques", "#"),
        ("(500) jours ensemble", "#"),
        ("Сталкер", "#"),
    ],
)
def test_a_title_is_filed_under_the_letter_after_its_french_article(title: str, letter: str) -> None:
    """One French article and the accents say nothing of where a title is; an English « The » is kept."""
    assert index_letter(title) == letter


def test_the_az_order_files_a_title_under_the_word_its_article_opens(tmp_path: Path) -> None:
    """« Le Kid » stands between « Jaws » and « Lego », never among the L."""
    index = FixtureIndex(tmp_path / "library.db")
    golden_age = "L'\u00c2ge d'or"
    for number, title in enumerate(("Lego", "Le Kid", "Jaws", golden_age, "Zodiac"), start=1):
        index.movie_file(index.item(title, tmdb=str(number)), f"films/{number}")
    with LibraryIndex(index.path).reader() as reader:
        got = reader.page(categories=frozenset(), query=None, order=ListingOrder.AZ, reversed_=False, page=0)
    index.conn.close()

    assert [item.title for item in got.items] == [golden_age, "Jaws", "Le Kid", "Lego", "Zodiac"]


@pytest.mark.parametrize("reversed_", [False, True])
@pytest.mark.parametrize("categories", [frozenset(), frozenset({"anime", "movies_animation"}), frozenset({"theater"})])
@pytest.mark.parametrize("order", sorted(MARKED_ORDERS))
def test_a_mark_stands_at_the_rank_its_letter_or_month_starts_at_in_the_pages(
    seeded: FixtureIndex, order: ListingOrder, categories: frozenset[str], reversed_: bool
) -> None:
    """The index and the pages are one listing: each mark's value and rank are those of the rows paged."""
    with LibraryIndex(seeded.path).reader() as reader:
        rows = [
            item
            for page in range(3)
            for item in reader.page(
                categories=categories, query=None, order=order, reversed_=reversed_, page=page
            ).items
        ]
        index = reader.index(categories=categories, order=order, reversed_=reversed_)

    said = [
        time.strftime("%Y-%m", time.localtime(row.date_created))
        if order is ListingOrder.RECENT
        else index_letter(row.title_sort)
        for row in rows
    ]
    starts = [(value, at) for at, value in enumerate(said) if at == 0 or said[at - 1] != value]
    assert index.matching == len(rows)
    assert [(mark.value, mark.position) for mark in index.marks] == starts


def test_the_year_and_the_kind_keep_their_ties_alphabetical(tmp_path: Path) -> None:
    """The newest year first and a title without one last; the films, then the shows; one year's titles A to Z."""
    index = FixtureIndex(tmp_path / "library.db")
    for number, (title, year) in enumerate((("Zulu", 2020), ("Alpha", 2020), ("Undated", None), ("New", 2024)), 1):
        index.movie_file(index.item(title, tmdb=str(number), year=year), f"films/{number}")
    index.episodes(index.item("Aside", kind="show", tvdb="9", year=2022), 1, [1])

    def titles(order: ListingOrder, reversed_: bool = False) -> list[str]:
        """The titles of the first page."""
        with LibraryIndex(index.path).reader() as reader:
            page = reader.page(categories=frozenset(), query=None, order=order, reversed_=reversed_, page=0)
        return [item.title for item in page.items]

    by_year = ["New", "Aside", "Alpha", "Zulu", "Undated"]
    by_kind = ["Alpha", "New", "Undated", "Zulu", "Aside"]
    assert titles(ListingOrder.YEAR) == by_year
    assert titles(ListingOrder.YEAR, reversed_=True) == by_year[::-1]
    assert titles(ListingOrder.KIND) == by_kind
    assert titles(ListingOrder.KIND, reversed_=True) == by_kind[::-1]


@pytest.mark.parametrize("order", [ListingOrder.YEAR, ListingOrder.KIND])
def test_an_order_without_landmarks_gives_no_marks(seeded: FixtureIndex, order: ListingOrder) -> None:
    """Nobody looks a title up by its year or its kind: asking for their marks is a mistake, said."""
    with LibraryIndex(seeded.path).reader() as reader, pytest.raises(ValueError, match="no landmark"):
        reader.index(categories=frozenset(), order=order, reversed_=False)


def test_the_held_pairs_ignore_sidecars_and_empty_videos(tmp_path: Path) -> None:
    """A season folder's thumb, empty nfo and 0-byte video hold no episode: the « Incomplets » lens says so."""
    index = FixtureIndex(tmp_path / "library.db")
    show = index.item("Le Ballon rouge", kind="show", tvdb="73587")
    index.episodes(show, 1, [5])
    (season,) = index.conn.execute("SELECT id FROM season WHERE item_id = ? AND number = 1", (show,)).fetchall()[0]
    (path_id,) = index.conn.execute("SELECT path_id FROM media_file LIMIT 1").fetchall()[0]
    for number, files in ((2, (("S01E02-thumb.jpg", 48_000), ("S01E02.nfo-orig", 0))), (3, (("S01E03.avi", 0),))):
        episode = index.conn.execute("INSERT INTO episode(season_id, number) VALUES (?, ?)", (season, number)).lastrowid
        release = index.conn.execute("INSERT INTO media_release(episode_id) VALUES (?)", (episode,)).lastrowid
        for name, size in files:
            index.conn.execute(
                "INSERT INTO media_file(release_id, path_id, filename, size_bytes, mtime_ns, oshash,"
                " scan_generation, last_verified_at) VALUES (?,?,?,?,1,'0',1,1)",
                (release, path_id, name, size),
            )
    index.conn.commit()

    with LibraryIndex(index.path).reader() as reader:
        pairs = reader.live_episode_pairs()
    index.conn.close()

    assert pairs == {show: {(1, 5)}}


def test_the_held_pairs_count_a_video_under_an_unlisted_extension(tmp_path: Path) -> None:
    """An episode kept as « S01E04.divx » is held: the « Incomplets » lens does not list it missing."""
    index = FixtureIndex(tmp_path / "library.db")
    show = index.item("Le Ballon rouge", kind="show", tvdb="73587")
    index.episodes(show, 1, [5])
    season = index.conn.execute("SELECT id FROM season WHERE item_id = ? AND number = 1", (show,)).fetchone()[0]
    path_id = index.conn.execute("SELECT path_id FROM media_file LIMIT 1").fetchone()[0]
    episode = index.conn.execute("INSERT INTO episode(season_id, number) VALUES (?, 4)", (season,)).lastrowid
    release = index.conn.execute("INSERT INTO media_release(episode_id) VALUES (?)", (episode,)).lastrowid
    index.conn.execute(
        "INSERT INTO media_file(release_id, path_id, filename, size_bytes, mtime_ns, oshash,"
        " scan_generation, last_verified_at) VALUES (?,?,'S01E04.divx',180000000,1,'0',1,1)",
        (release, path_id),
    )
    index.conn.commit()

    with LibraryIndex(index.path).reader() as reader:
        pairs = reader.live_episode_pairs()
    index.conn.close()

    assert pairs == {show: {(1, 4), (1, 5)}}


def test_the_typical_sizes_are_the_medians_of_what_is_held(tmp_path: Path) -> None:
    """A film and an episode weigh their release's videos: a sidecar, a deleted file and an outlier move neither."""
    index = FixtureIndex(tmp_path / "library.db")
    show = index.item("Red Balloon", kind="show", tvdb="73587")
    index.episodes(show, 1, [1, 2, 3])
    path_id = index.conn.execute("SELECT path_id FROM media_file LIMIT 1").fetchone()[0]
    index.conn.execute("UPDATE media_file SET size_bytes = 0")
    episodes = [row[0] for row in index.conn.execute("SELECT id FROM episode ORDER BY number")]
    films = [index.item(f"Film {n}", kind="movie", tmdb=str(n)) for n in (1, 2, 3)]

    def hold(column: str, owner: int, name: str, size: int, deleted_at: int | None = None) -> None:
        """Hold one more file of an owner, under a release of its own."""
        release = index.conn.execute(f"INSERT INTO media_release({column}) VALUES (?)", (owner,)).lastrowid
        index.conn.execute(
            "INSERT INTO media_file(release_id, path_id, filename, size_bytes, mtime_ns, oshash,"
            " scan_generation, last_verified_at, deleted_at) VALUES (?,?,?,?,1,'0',1,1,?)",
            (release, path_id, name, size, deleted_at),
        )

    for owner, size in zip(films, (4_000, 6_000, 90_000), strict=True):
        hold("item_id", owner, f"{owner}.mkv", size)
    for owner, size in zip(episodes, (100, 300, 200), strict=True):
        hold("episode_id", owner, f"e{owner}.mkv", size)
    hold("episode_id", episodes[0], "thumb.jpg", 5)
    hold("episode_id", episodes[0], "gone.mkv", 1, deleted_at=1)
    index.conn.commit()

    with LibraryIndex(index.path).reader() as reader:
        sizes = reader.typical_sizes()
    index.conn.close()

    assert sizes == (6_000, 200)


def test_an_empty_library_has_no_typical_size(tmp_path: Path) -> None:
    """Nothing held tells no size: never a figure made up."""
    index = FixtureIndex(tmp_path / "library.db")
    index.conn.commit()

    with LibraryIndex(index.path).reader() as reader:
        assert reader.typical_sizes() == (None, None)
    index.conn.close()
