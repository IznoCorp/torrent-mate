"""The ``.torrent`` TorrentMate builds, read back by the code that reads every tracker's."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence

import pytest

from personalscraper.api.torrent._base import _bencode_info_hash, parse_torrent_layout
from personalscraper.api.torrent._create import bencode, build_torrent, piece_length_for

MIB = 1024**2
GIB = 1024**3

# C411's piece sizes by total size (docs/reference/c411-api.md, « Moderation and content rules »).
C411_TABLE = (
    (1 * GIB, 1 * MIB),
    (2 * GIB, 2 * MIB),
    (3 * GIB, 4 * MIB),
    (8 * GIB, 8 * MIB),
    (None, 16 * MIB),
)

ANNOUNCE = "https://tracker.invalid/announce/sentinel-passkey"

MOVIE = "Am\u00e9lie (2001).mkv"
MOVIE_SIZE = 2 * MIB + 5
MOVIE_PIECES = b"a" * 20 + b"b" * 20 + b"c" * 20

SHOW = "Les Revenants (2012) Saison 01"
# Not in alphabetical order: the builder keeps the order it is given.
SHOW_FILES = (
    ("\u00c9pisodes/\u00c9pisode 02 - Simon.mkv", MIB),
    ("\u00c9pisodes/\u00c9pisode 01 - Camille.mkv", MIB - 3),
    ("Bonus/Derri\u00e8re la cam\u00e9ra/\u00c0 propos.nfo", 10),
)
SHOW_PIECES = b"d" * 20 + b"e" * 20 + b"f" * 20


def _text(value: str) -> bytes:
    """Bencode a string by hand, independently of the code under test.

    Args:
        value: The string.

    Returns:
        Its UTF-8 byte length, a colon and the bytes.
    """
    raw = value.encode("utf-8")
    return str(len(raw)).encode("ascii") + b":" + raw


def _movie_info(source: str = "C411") -> bytes:
    """Write the single-file ``info`` dict by hand.

    Args:
        source: The tracker's ``source`` tag.

    Returns:
        The bencoded ``info`` value.
    """
    return (
        b"d"
        + (b"6:lengthi2097157e")
        + (b"4:name" + _text(MOVIE))
        + (b"12:piece lengthi1048576e")
        + (b"6:pieces60:" + MOVIE_PIECES)
        + (b"7:privatei1e")
        + (b"6:source" + _text(source))
        + b"e"
    )


def _show_info() -> bytes:
    """Write the multi-file ``info`` dict by hand.

    Returns:
        The bencoded ``info`` value.
    """
    first = b"d6:lengthi1048576e4:pathl" + _text("\u00c9pisodes") + _text("\u00c9pisode 02 - Simon.mkv") + b"ee"
    second = b"d6:lengthi1048573e4:pathl" + _text("\u00c9pisodes") + _text("\u00c9pisode 01 - Camille.mkv") + b"ee"
    third = (
        b"d6:lengthi10e4:pathl"
        + _text("Bonus")
        + _text("Derri\u00e8re la cam\u00e9ra")
        + _text("\u00c0 propos.nfo")
        + b"ee"
    )
    return (
        b"d"
        + (b"5:filesl" + first + second + third + b"e")
        + (b"4:name" + _text(SHOW))
        + (b"12:piece lengthi1048576e")
        + (b"6:pieces60:" + SHOW_PIECES)
        + (b"7:privatei1e")
        + (b"6:source4:C411")
        + b"e"
    )


def _movie(announce: str = ANNOUNCE, source: str = "C411") -> bytes:
    """Build the single-file torrent.

    Args:
        announce: The announce URL.
        source: The tracker's ``source`` tag.

    Returns:
        The ``.torrent`` bytes.
    """
    return build_torrent(MOVIE, ((MOVIE, MOVIE_SIZE),), MIB, MOVIE_PIECES, announce, source)


class TestBencode:
    """The encoder of the four bencode types."""

    def test_four_types(self) -> None:
        """Integers, strings, lists and dictionaries, nested."""
        assert bencode(0) == b"i0e"
        assert bencode(-42) == b"i-42e"
        assert bencode("\u00e9") == b"2:\xc3\xa9"
        assert bencode(b"\x00\xff") == b"2:\x00\xff"
        assert bencode([1, "a", []]) == b"li1e1:alee"
        assert bencode({}) == b"de"

    def test_keys_are_sorted_as_bytes(self) -> None:
        """Dictionary keys come out in raw byte order, whatever the input order."""
        assert bencode({"\u00e9": 1, "z": 2, "Z": 3, "a": 4}) == b"d1:Zi3e1:ai4e1:zi2e2:\xc3\xa9i1ee"

    @pytest.mark.parametrize("value", [True, 1.5, None], ids=["bool", "float", "none"])
    def test_other_types_are_refused(self, value: object) -> None:
        """Bencode has no other type: nothing is converted silently."""
        with pytest.raises(TypeError):
            bencode(value)  # type: ignore[arg-type]


class TestBuildTorrent:
    """The bytes of a built ``.torrent``."""

    def test_one_file_reads_back(self) -> None:
        """A single file: same layout, and the hash of the dict written by hand."""
        data = _movie()

        layout = parse_torrent_layout(data)
        assert layout.name == MOVIE
        assert layout.files == ((MOVIE, MOVIE_SIZE),)
        assert layout.piece_length == MIB
        assert layout.total_size == MOVIE_SIZE
        assert layout.meta_version == 1
        assert _bencode_info_hash(data) == hashlib.sha1(_movie_info()).hexdigest()

    def test_several_files_in_folders_read_back(self) -> None:
        """Folders, accents and spaces: same layout, same order, hand-computed hash."""
        data = build_torrent(SHOW, SHOW_FILES, MIB, SHOW_PIECES, ANNOUNCE, "C411")

        layout = parse_torrent_layout(data)
        assert layout.name == SHOW
        assert layout.files == SHOW_FILES
        assert layout.piece_length == MIB
        assert _bencode_info_hash(data) == hashlib.sha1(_show_info()).hexdigest()

    def test_one_file_in_a_folder_stays_a_folder(self) -> None:
        """One file whose name is not the root's is written under ``files``."""
        data = build_torrent("Folder", (("movie.mkv", 5),), MIB, b"a" * 20, ANNOUNCE, "C411")

        assert b"5:filesl" in data
        assert parse_torrent_layout(data).files == (("movie.mkv", 5),)

    def test_whole_file_holds_announce_and_info_only(self) -> None:
        """Sorted keys, ``private`` at 1, no date, no comment, no creator."""
        assert _movie() == b"d8:announce" + _text(ANNOUNCE) + b"4:info" + _movie_info() + b"e"
        assert build_torrent(SHOW, SHOW_FILES, MIB, SHOW_PIECES, ANNOUNCE, "C411") == (
            b"d8:announce" + _text(ANNOUNCE) + b"4:info" + _show_info() + b"e"
        )

    def test_same_input_same_bytes(self) -> None:
        """Asking twice names the same torrent."""
        assert _movie() == _movie()

    def test_announce_is_outside_the_hash(self) -> None:
        """Another passkey, the same torrent."""
        other = _movie(announce="https://tracker.invalid/announce/other-passkey")

        assert other != _movie()
        assert _bencode_info_hash(other) == _bencode_info_hash(_movie())

    def test_source_is_inside_the_hash(self) -> None:
        """Another tracker's tag, another torrent."""
        assert _bencode_info_hash(_movie(source="V3X")) != _bencode_info_hash(_movie())

    @pytest.mark.parametrize("length", [0, 40, 59, 61, 80])
    def test_pieces_of_the_wrong_length_are_refused(self, length: int) -> None:
        """One digest per piece, 20 bytes each, no more and no less."""
        with pytest.raises(ValueError, match="pieces"):
            build_torrent(MOVIE, ((MOVIE, MOVIE_SIZE),), MIB, b"a" * length, ANNOUNCE, "C411")

    def test_whole_number_of_pieces_has_no_extra_digest(self) -> None:
        """A size that falls on a piece edge asks for exactly that many digests."""
        files = (("a.mkv", 2 * MIB),)

        build_torrent("a.mkv", files, MIB, b"a" * 40, ANNOUNCE, "C411")
        with pytest.raises(ValueError, match="pieces"):
            build_torrent("a.mkv", files, MIB, b"a" * 60, ANNOUNCE, "C411")

    @pytest.mark.parametrize(
        ("name", "files"),
        [
            ("Folder", ()),
            ("Folder", (("empty.mkv", 0),)),
            ("Folder", (("a.mkv", 6), ("b.mkv", -1))),
            ("a/b", (("a.mkv", 5),)),
            ("..", (("a.mkv", 5),)),
            ("Folder", (("/a.mkv", 5),)),
            ("Folder", (("sub//a.mkv", 5),)),
            ("Folder", (("../a.mkv", 5),)),
        ],
        ids=["no-file", "no-byte", "negative", "root-slash", "root-dots", "absolute", "empty-part", "leaves-root"],
    )
    def test_a_layout_that_is_not_one_is_refused(self, name: str, files: Sequence[tuple[str, int]]) -> None:
        """Nothing is built from a layout a client could not hold."""
        with pytest.raises(ValueError):
            build_torrent(name, files, MIB, b"a" * 20, ANNOUNCE, "C411")

    def test_source_is_always_set(self) -> None:
        """Without a tag the origin's own hash could come out."""
        with pytest.raises(ValueError, match="source"):
            _movie(source="")


class TestPieceLengthFor:
    """The piece size read from a tracker's table."""

    @pytest.mark.parametrize(
        ("total", "expected"),
        [
            (1, 1 * MIB),
            (1 * GIB - 1, 1 * MIB),
            (1 * GIB, 2 * MIB),
            (2 * GIB - 1, 2 * MIB),
            (2 * GIB, 4 * MIB),
            (3 * GIB - 1, 4 * MIB),
            (3 * GIB, 8 * MIB),
            (8 * GIB - 1, 8 * MIB),
            (8 * GIB, 16 * MIB),
            (100 * GIB, 16 * MIB),
        ],
    )
    def test_c411_table_at_each_edge(self, total: int, expected: int) -> None:
        """Each bound is exclusive: the size on it takes the next row."""
        assert piece_length_for(total, C411_TABLE) == expected

    def test_a_table_that_stops_short_is_refused(self) -> None:
        """No default is guessed past the last row."""
        with pytest.raises(ValueError):
            piece_length_for(2 * GIB, ((1 * GIB, MIB),))
