"""A Matroska file of a few hundred bytes: its headers alone, which are all the application reads of a file's tracks.

Built byte by byte so that every machine that runs the tests has it, and so that a language element can be left out: no
encoder does that, and many files found are so.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

__all__ = ["Track", "write_matroska"]

_VIDEO, _AUDIO, _SUBTITLE = 1, 2, 17


@dataclass(frozen=True)
class Track:
    """An audio or subtitle track.

    Attributes:
        language: Its language tag; ``None`` writes no language element.
        title: Its name; ``None`` writes none.
    """

    language: str | None
    title: str | None = None


def _element(name: str, content: bytes) -> bytes:
    """One EBML element.

    Args:
        name: Its id, in hexadecimal.
        content: What it holds.

    Returns:
        Its bytes, the size on eight bytes.
    """
    return bytes.fromhex(name) + b"\x01" + len(content).to_bytes(7, "big") + content


def _number(name: str, value: int) -> bytes:
    """One unsigned integer element.

    Args:
        name: Its id.
        value: The number.

    Returns:
        Its bytes.
    """
    return _element(name, value.to_bytes(4, "big"))


def _track(number: int, kind: int, codec: str, track: Track, extra: bytes = b"") -> bytes:
    """One track entry.

    Args:
        number: Its number.
        kind: Its type.
        codec: Its codec's id.
        track: Its language and its name.
        extra: Its other elements.

    Returns:
        Its bytes.
    """
    said = _number("d7", number) + _number("73c5", number) + _number("83", kind) + _element("86", codec.encode())
    if track.language is not None:
        said += _element("22b59c", track.language.encode())
    if track.title is not None:
        said += _element("536e", track.title.encode())
    return _element("ae", said + extra)


def write_matroska(
    path: Path,
    audio: Sequence[Track],
    subtitles: Sequence[Track] = (),
    *,
    size: tuple[int, int] = (1920, 1080),
) -> Path:
    """Write a file with one video track and the tracks asked.

    Args:
        path: Where; its folders are made.
        audio: Its audio tracks.
        subtitles: Its subtitles.
        size: Its frame, width then height.

    Returns:
        The path.
    """
    head = _element("1a45dfa3", _element("4282", b"matroska") + _number("4287", 4) + _number("4285", 2))
    info = _element("1549a966", _number("2ad7b1", 1_000_000) + _element("4d80", b"test") + _element("5741", b"test"))
    frame = _element("e0", _number("b0", size[0]) + _number("ba", size[1]))
    tracks = [_track(1, _VIDEO, "V_MPEG4/ISO/AVC", Track("und"), frame)]
    tracks += [
        _track(number, _AUDIO, "A_AAC", one, _element("e1", _number("9f", 2)))
        for number, one in enumerate(audio, start=2)
    ]
    tracks += [
        _track(number, _SUBTITLE, "S_TEXT/UTF8", one) for number, one in enumerate(subtitles, start=2 + len(audio))
    ]
    parts = [("1549a966", info), ("1654ae6b", _element("1654ae6b", b"".join(tracks)))]
    # The index of the parts comes first and says where each is: its own length does not depend on what it says.
    index = b""
    for _pass in range(2):
        at, entries = len(index), b""
        for name, part in parts:
            entries += _element("4dbb", _element("53ab", bytes.fromhex(name)) + _number("53ac", at))
            at += len(part)
        index = _element("114d9b74", entries)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(head + _element("18538067", index + b"".join(part for _name, part in parts)))
    return path
