"""Does a folder on the disk name, now, another medium than the one the index files it under?

The index says which folders a medium has; the NFO in a folder says which medium it is. The two part when a NFO is
corrected outside the application (MediaElch) and the library has not been indexed since. A deletion believes the
index: before it takes a folder it asks here, and the folder is read at that moment, never from the index.

« Another medium » is what the indexer would say of the folder: it finds a medium by its canonical id (TVDB for a show,
TMDB for a film or a show with no TVDB id), so a folder giving the same canonical id stays the medium's at every
indexing, whatever its other ids say. Refused here, it would be refused for good.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Iterator, Mapping
from enum import StrEnum
from pathlib import Path
from typing import Final

from personalscraper.core.path_forms import fold_text
from personalscraper.indexer.scanner._modes._canonical import derive_canonical_provider
from personalscraper.indexer.scanner._modes._item_stage import nfo_metadata_for_dir
from personalscraper.logger import get_logger
from personalscraper.nfo_utils import (
    extract_nfo_metadata,
    glob_nfo_candidates,
    is_nfo_complete,
    nfo_metadata_from_root,
    parse_title_year,
    read_nfo_roots,
)

__all__ = ["NfoDoubt", "names_another_medium", "nfo_doubt"]

log = get_logger("indexer.folder_identity")

_PROVIDERS: Final = ("tvdb", "tmdb", "imdb")

#: Placeholder ids historical scrapes leaked into NFOs; they name no medium ("0" is written without its zeros).
_PLACEHOLDER_IDS: Final = frozenset({"", "none"})


class NfoDoubt(StrEnum):
    """Why a show folder's NFO does not confirm which show it is, though it contradicts no id."""

    OTHER_TITLE = "other_title"
    """It names another title, and no id that decides."""
    UNREADABLE = "unreadable"
    """It cannot be read."""


def _usable(value: object) -> str | None:
    """Write one id so that two spellings of it compare equal.

    Args:
        value: The id as the index or a NFO holds it.

    Returns:
        The id, ``None`` when it names nothing.
    """
    text = str(value).strip().lower() if value is not None else ""
    if text.isascii() and text.isdigit():
        text = text.lstrip("0")
    return None if text in _PLACEHOLDER_IDS else text


def _named_by(folder: Path, kind: str) -> Iterator[dict[str, str]]:
    """The identities a folder's NFOs give it, by the scanner's own rule first.

    A film's NFO under another name than the scanner's (``movie.nfo``, the video's name) gives the index no identity;
    it still says what the folder is, and is read when the scanner's names say nothing.

    Args:
        folder: The media folder.
        kind: ``"movie"`` or ``"show"``.

    Yields:
        The usable ids of each NFO that names one, by provider.
    """
    read, _status = nfo_metadata_for_dir(folder, parse_title_year(folder.name)[0], kind == "show")
    found = [read]
    if kind != "show" and not any(_usable(read.get(f"{provider}_id")) for provider in _PROVIDERS):
        others = (path for path in glob_nfo_candidates(folder) if path.name.lower() != "tvshow.nfo")
        found = [extract_nfo_metadata(path) for path in others if is_nfo_complete(path)]
    for one in found:
        ids = {
            provider: usable for provider in _PROVIDERS if (usable := _usable(one.get(f"{provider}_id"))) is not None
        }
        if ids:
            yield ids


def names_another_medium(folder: Path, kind: str, held: Mapping[str, int | str]) -> bool:
    """Read a folder's NFO and say whether it names another medium than the one the index files it under.

    A same canonical id is the same medium, a stale id beside it included. Else ids are compared provider by provider,
    and one both sides name with two different ids is a contradiction. No NFO, one that cannot be read or parsed, or
    no provider in common contradicts nothing.

    Args:
        folder: The media folder, on the disk.
        kind: ``"movie"`` or ``"show"``: what the medium is, which says where its NFO is.
        held: The medium's ids, by provider (``"tvdb"``, ``"tmdb"``, ``"imdb"``).

    Returns:
        ``True`` when a NFO of the folder contradicts *held* and none agrees with it.
    """
    mine = {provider: usable for provider, value in held.items() if (usable := _usable(value)) is not None}
    contradicted: dict[str, str] | None = None
    try:
        for ids in _named_by(folder, kind):
            shared = [provider for provider in ids if provider in mine]
            if not shared:
                continue
            canonical = derive_canonical_provider(kind, ids.get("tvdb"), ids.get("tmdb"), None)
            decisive = [canonical] if canonical is not None and canonical in shared else shared
            if all(ids[provider] == mine[provider] for provider in decisive):
                return False
            contradicted = ids
    except OSError as exc:
        log.warning("indexer.folder_identity.unreadable", folder=str(folder), error=str(exc))
    if contradicted is None:
        return False
    log.warning("indexer.folder_identity.another_medium", folder=str(folder), held=mine, named=contradicted)
    return True


def _words(title: str) -> list[str]:
    """The words of a title, whatever its spelling, its punctuation and the year after it.

    Args:
        title: The title.

    Returns:
        Them.
    """
    return re.findall(r"\w+", fold_text(parse_title_year(title)[0]))


def nfo_doubt(
    folder: Path, held: Mapping[str, int | str], titles: Iterable[str | None]
) -> tuple[NfoDoubt | None, str | None]:
    """Say what leaves a doubt on a show's folder that :func:`names_another_medium` does not refuse.

    Args:
        folder: The show's folder, on the disk.
        held: The show's ids, by provider.
        titles: The titles the show is known by.

    Returns:
        The doubt, ``None`` when there is none: the folder has no NFO, or its NFO bears one of the show's ids or
        titles, or names none. Then the title it names, when that is the doubt.

    Raises:
        OSError: The folder cannot be read.
    """
    nfo = next((one for one in folder.iterdir() if one.name.lower() == "tvshow.nfo"), None)
    if nfo is None:
        return None, None
    try:
        roots = read_nfo_roots(nfo)
    except (ET.ParseError, OSError):
        roots = []
    if not roots:
        return NfoDoubt.UNREADABLE, None
    ids = nfo_metadata_from_root(roots[0])
    for provider in _PROVIDERS:
        named = _usable(ids.get(f"{provider}_id"))
        if named is not None and named == _usable(held.get(provider)):
            return None, None
    said = [text.strip() for tag in ("title", "originaltitle") if (text := roots[0].findtext(tag)) and text.strip()]
    known = [_words(title) for title in (*titles, folder.name) if title]
    if not said or any(_words(title) in known for title in said):
        return None, None
    return NfoDoubt.OTHER_TITLE, said[0]
