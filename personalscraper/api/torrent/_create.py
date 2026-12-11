"""Build a v1 private ``.torrent`` from a layout and its piece hashes.

Pure: nothing here reads the disk or the clock, so the same input always gives
the same bytes, and asking twice names the same torrent. See
:func:`~personalscraper.api.torrent._base.parse_torrent_layout` for the reader.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

_SHA1_SIZE = 20

BencodeValue = int | str | bytes | Sequence["BencodeValue"] | Mapping[str, "BencodeValue"]

# Ordered rows ``(below, piece_length)``: the first row whose ``below`` exceeds
# the total size wins; ``None`` is the last row, for every larger total.
PieceTable = Sequence[tuple[int | None, int]]


def bencode(value: BencodeValue) -> bytes:
    """Encode one value in bencode (BEP 3).

    Args:
        value: An integer, a string (``str`` is written as UTF-8), a list or a
            dictionary with ``str`` keys, nested at will.

    Returns:
        The bencoded bytes.

    Raises:
        TypeError: *value* is of none of the four types. A boolean is refused
            too, though Python counts it as an integer.
    """
    if isinstance(value, int) and not isinstance(value, bool):
        return b"i%de" % value
    if isinstance(value, str):
        value = value.encode("utf-8")
    if isinstance(value, bytes):
        return b"%d:%s" % (len(value), value)
    if isinstance(value, Mapping):
        # BEP 3 sorts keys as raw bytes; UTF-8 keeps the order of ``str``.
        return b"d" + b"".join(bencode(key) + bencode(value[key]) for key in sorted(value)) + b"e"
    if isinstance(value, Sequence):
        return b"l" + b"".join(bencode(item) for item in value) + b"e"
    raise TypeError(f"bencode has no type for {type(value).__name__}")


def piece_length_for(total: int, table: PieceTable) -> int:
    """Read the piece length a tracker asks for a content of *total* bytes.

    Args:
        total: Sum of the files' sizes, in bytes.
        table: The tracker's rows, smallest bound first.

    Returns:
        The piece length in bytes.

    Raises:
        ValueError: The table stops before *total*.
    """
    for below, piece_length in table:
        if below is None or total < below:
            return piece_length
    raise ValueError(f"no piece length for {total} bytes in this table")


def _path_parts(path: str) -> list[str]:
    """Split a slash-separated path into the components a torrent holds.

    Args:
        path: A path relative to the torrent root.

    Returns:
        Its components, in order.

    Raises:
        ValueError: A component is empty, ``.`` or ``..``.
    """
    parts = path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError(f"not a path inside the torrent: {path!r}")
    return parts


def build_torrent(
    name: str,
    files: Sequence[tuple[str, int]],
    piece_length: int,
    pieces: bytes,
    announce: str,
    source: str,
    *,
    folder: bool = False,
) -> bytes:
    """Write a v1 private ``.torrent``: ``announce`` and ``info``, nothing else.

    No date, no comment and no creator, so the bytes depend on the arguments
    only. ``announce`` stays outside the info hash; ``source`` is inside it.

    Args:
        name: ``info.name``: the root folder, or the file's name.
        files: ``(relative_path, size)`` in the torrent's order, root excluded,
            as ``TorrentLayout.files``. A single entry equal to *name* makes a
            single-file torrent, unless *folder*.
        piece_length: Bytes per piece.
        pieces: The SHA-1 digests of the pieces, joined.
        announce: The tracker's announce URL. It holds the passkey: never log
            the result.
        source: The tracker's tag. Without one, a private origin of the same
            piece size would give the origin's own hash.
        folder: The files are under a folder named *name*, even a single one of
            that same name.

    Returns:
        The ``.torrent`` bytes.

    Raises:
        ValueError: Empty *source*, a name or path that leaves the torrent, no
            byte to share, a negative size, a *piece_length* of zero or less, or
            *pieces* of another length than the layout asks.
    """
    if not source:
        raise ValueError("source is empty")
    if "/" in name:
        raise ValueError(f"the root name holds a slash: {name!r}")
    _path_parts(name)
    total = sum(size for _, size in files)
    if total <= 0 or any(size < 0 for _, size in files):
        raise ValueError("no byte to share, or a negative size")
    if piece_length <= 0:
        raise ValueError(f"piece length must be > 0, got {piece_length}")
    expected = -(-total // piece_length) * _SHA1_SIZE
    if len(pieces) != expected:
        raise ValueError(f"pieces holds {len(pieces)} bytes, the layout asks {expected}")

    info: dict[str, BencodeValue] = {
        "name": name,
        "piece length": piece_length,
        "pieces": pieces,
        "private": 1,
        "source": source,
    }
    if not folder and len(files) == 1 and files[0][0] == name:
        info["length"] = total
    else:
        info["files"] = [{"length": size, "path": _path_parts(path)} for path, size in files]
    return bencode({"announce": announce, "info": info})
