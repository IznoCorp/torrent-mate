"""The subtitle files beside a video, read by their names (pure: no disk, no index).

One reading for the screens that show a medium's subtitles, for the choice of the copy to keep and for the
library's insights.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Final

from personalscraper.core.languages import FRENCH_SUBTITLE_WORDS, LANGUAGE_ALIASES, file_words
from personalscraper.core.path_forms import after_prefix

#: The folders beside a video that hold its subtitle files.
_SUBTITLE_FOLDERS: Final[frozenset[str]] = frozenset({"subs", "subtitles"})

_SUBTITLE_FLAGS: Final[frozenset[str]] = frozenset({"forced", "sdh", "cc", "hi", "default", "full"})


@dataclass(frozen=True)
class Subtitle:
    """One subtitle of a video.

    Attributes:
        language: Its language, or ``None`` when nothing names it.
        forced: Whether it is the forced one.
        certain: Whether it is known to be this video's.
    """

    language: str | None
    forced: bool
    certain: bool


def read_name(text: str, *, attached: bool) -> tuple[str | None, bool]:
    """Read a subtitle file's language and forced flag from its name.

    Args:
        text: What follows the video's name when *attached*, else the file's whole stem.
        attached: Whether the file is named after its video; else only its last word is read
            (the others may be the title's).

    Returns:
        ``(language, forced)``; the language ``None`` when the name states none.
    """
    words = file_words(text)
    forced = "forced" in words
    words = [word for word in words if word not in _SUBTITLE_FLAGS and not word.isdigit()]
    if not attached:
        words = words[-1:]
    if not FRENCH_SUBTITLE_WORDS.isdisjoint(words):
        return "fr", forced
    known = [LANGUAGE_ALIASES[word] for word in words if word in LANGUAGE_ALIASES]
    return (known[-1] if known else None), forced


def owner_of(stem: str, videos: Mapping[str, str]) -> str | None:
    """The video stem a subtitle's stem is named after (the longest that fits), ``None`` when none."""
    fitting = [
        base for base in videos if (after := after_prefix(stem, base)) is not None and (not after or after[0] in ".-_ ")
    ]
    return max(fitting, key=len, default=None)


def _named_after(subtitle: str, stems: Mapping[str, str]) -> tuple[str, str] | None:
    """The video a subtitle file is named after, beside it or in its ``Subs/`` folder, and what follows its name."""
    path = PurePosixPath(subtitle).with_suffix("")
    for stem in (str(path), str(path.parent.parent / path.name)):
        if stem != str(path) and path.parent.name.casefold() not in _SUBTITLE_FOLDERS:
            break
        if (owner := owner_of(stem, stems)) is not None:
            return stems[owner], after_prefix(stem, owner) or ""
    return None


def unplaced(videos: Collection[str], subtitles: Collection[str]) -> list[tuple[str | None, bool]]:
    """The subtitle files named after no video, by :func:`subtitles_of`'s own reading.

    Args:
        videos: Each video's path below the folder.
        subtitles: Each subtitle file's path below the folder.

    Returns:
        Each one's ``(language, forced)``.
    """
    stems = {str(PurePosixPath(video).with_suffix("")): video for video in videos}
    return [read_name(PurePosixPath(one).stem, attached=False) for one in subtitles if _named_after(one, stems) is None]


def subtitles_of(videos: Collection[str], subtitles: Collection[str], kind: str) -> dict[str, list[Subtitle]]:
    """The subtitle files that go with each video of a folder.

    A video takes those named after it, beside it or in its ``Subs/`` folder. One named after no video may go with
    any: it counts toward what a copy may hold, but is certain only in a film's folder, which holds one film.

    Args:
        videos: Each video's path below the folder.
        subtitles: Each subtitle file's path below the folder.
        kind: ``"movie"`` or ``"show"``.

    Returns:
        ``{video: its subtitles}``.
    """
    stems = {str(PurePosixPath(video).with_suffix("")): video for video in videos}
    found: dict[str, list[Subtitle]] = {video: [] for video in videos}
    strays: list[Subtitle] = []
    for subtitle in subtitles:
        named = _named_after(subtitle, stems)
        if named is not None:
            video, tail = named
            language, forced = read_name(tail, attached=True)
            found[video].append(Subtitle(language, forced, certain=True))
        else:
            language, forced = read_name(PurePosixPath(subtitle).stem, attached=False)
            strays.append(Subtitle(language, forced, certain=kind == "movie"))
    return {video: [*own, *strays] for video, own in found.items()}
