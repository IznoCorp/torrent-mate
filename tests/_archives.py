"""Archives for the tests that need no real one: what a set lists, and what its extraction writes."""

from __future__ import annotations

import zlib
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar

from rarfile import RAR_BLOCK_ENDARC


def listed(name: str, content: bytes) -> SimpleNamespace:
    """One file as ``rarfile`` lists it: its name, its size, its checksum.

    Args:
        name: Its path in the archive.
        content: Its content.

    Returns:
        The entry.
    """
    return SimpleNamespace(
        filename=name,
        file_size=len(content),
        CRC=zlib.crc32(content),
        blake2sp_hash=None,
        file_redir=None,
        is_dir=lambda: False,
        is_symlink=lambda: False,
    )


class OneVolume:
    """A stand-in for ``rarfile.RarFile`` over a set of one volume, read to its end; it lists nothing."""

    def __init__(self, path: str, *, errors: str, info_callback: Callable[[Any], object]) -> None:
        """Open the set of a volume, and read it to its end block."""
        assert errors == "strict"
        self._path = Path(path)
        info_callback(SimpleNamespace(type=RAR_BLOCK_ENDARC, flags=0, volume=0))

    def needs_password(self) -> bool:
        """It has none."""
        return False

    def infolist(self) -> list[Any]:
        """What it lists."""
        return []

    def volumelist(self) -> list[str]:
        """Its one volume."""
        return [str(self._path)]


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

    class _Rar(OneVolume):
        """One archive."""

        extracted: ClassVar[list[str]] = []

        def infolist(self) -> list[Any]:
            """What it lists."""
            return [listed(name, content) for name, content in held[self._path.name].items()]

        def extractall(self, path: str, members: Sequence[Any]) -> None:
            """Write what comes out."""
            self.extracted.append(self._path.name)
            asked = {member.filename for member in members}
            for name, content in (held if out is None else out).get(self._path.name, {}).items():
                if name in asked:
                    (Path(path) / name).parent.mkdir(parents=True, exist_ok=True)
                    (Path(path) / name).write_bytes(content)

    return _Rar
