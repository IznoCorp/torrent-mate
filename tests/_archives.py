"""Archives for the tests that need no real one: what a set lists, and what its extraction writes."""

from __future__ import annotations

import zlib
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace


def listed(name: str, content: bytes, size: int | None = None) -> SimpleNamespace:
    """One file as ``rarfile`` lists it: its name, its size, its checksum.

    Args:
        name: Its path in the archive.
        content: Its content.
        size: The size the archive states, when it is not the content's.

    Returns:
        The entry.
    """
    stated = len(content) if size is None else size
    crc = zlib.crc32(content) if size is None else None
    return SimpleNamespace(filename=name, file_size=stated, CRC=crc, is_dir=lambda: False, is_symlink=lambda: False)


def rar_reader(
    held: Mapping[str, Mapping[str, bytes]], *, out: Mapping[str, Mapping[str, bytes]] | None = None
) -> type:
    """A stand-in for ``rarfile.RarFile`` over sets of one volume.

    Args:
        held: What each set lists, by its volume's name.
        out: What each extraction writes in fact, when it is not all the set lists.

    Returns:
        The class to patch in; ``extracted`` names the sets extracted, in order.
    """

    class _Rar:
        """One archive."""

        extracted: list[str] = []

        def __init__(self, path: str) -> None:
            """Open the set of a volume."""
            self._path = Path(path)

        def __enter__(self) -> _Rar:
            """Open."""
            return self

        def __exit__(self, *_raised: object) -> None:
            """Close."""

        def infolist(self) -> list[SimpleNamespace]:
            """What it lists."""
            return [listed(name, content) for name, content in held[self._path.name].items()]

        def volumelist(self) -> list[str]:
            """Its one volume."""
            return [str(self._path)]

        def extractall(self, path: str) -> None:
            """Write what comes out."""
            self.extracted.append(self._path.name)
            for name, content in (held if out is None else out).get(self._path.name, {}).items():
                (Path(path) / name).parent.mkdir(parents=True, exist_ok=True)
                (Path(path) / name).write_bytes(content)

    return _Rar
