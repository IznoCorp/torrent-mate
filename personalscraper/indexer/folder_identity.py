"""Does a folder on the disk name, now, another medium than the one the index files it under?

The index says which folders a medium has; the NFO in a folder says which medium it is. The two part when a NFO is
corrected outside the application (MediaElch) and the library has not been indexed since. A deletion believes the
index: before it takes a folder it asks here, and the folder is read at that moment, never from the index.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Final

from personalscraper.indexer.scanner._modes._item_stage import nfo_metadata_for_dir
from personalscraper.logger import get_logger
from personalscraper.nfo_utils import extract_nfo_metadata, glob_nfo_candidates, is_nfo_complete, parse_title_year

__all__ = ["names_another_medium"]

log = get_logger("indexer.folder_identity")

_PROVIDERS: Final = ("tvdb", "tmdb", "imdb")

#: Placeholder ids historical scrapes leaked into NFOs; they name no medium ("0" is written without its zeros).
_PLACEHOLDER_IDS: Final = frozenset({"", "none"})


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

    Ids are compared provider by provider. One provider both sides name with two different ids is a contradiction. No
    NFO, one that cannot be read or parsed, or no provider in common contradicts nothing.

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
            if all(ids[provider] == mine[provider] for provider in shared):
                return False
            contradicted = ids
    except OSError as exc:
        log.warning("indexer.folder_identity.unreadable", folder=str(folder), error=str(exc))
    if contradicted is None:
        return False
    log.warning("indexer.folder_identity.another_medium", folder=str(folder), held=mine, named=contradicted)
    return True
