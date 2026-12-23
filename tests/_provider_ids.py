"""Test helper — give a fixture media folder a provider id.

The index creates no ``media_item`` without one, so a fixture that wants a row
needs an NFO holding a ``<uniqueid>`` where the scanner reads it.
"""

from __future__ import annotations

import shutil
import unicodedata
import zlib
from pathlib import Path

from personalscraper.dispatch.media_index import IndexEntry, MediaIndex
from personalscraper.nfo_utils import parse_title_year


def fixture_ids(name: str, provider: str = "tmdb") -> str:
    """Return an ``external_ids_json`` value holding one id derived from *name*.

    Args:
        name: Title or folder name; distinct names give distinct ids.
        provider: ``"tvdb"``, ``"tmdb"`` or ``"imdb"``.

    Returns:
        The column value.
    """
    return f'{{"{provider}": {{"series_id": "{_fixture_id(name)}", "episode_id": null}}}}'


def _fixture_id(name: str) -> int:
    """Return a numeric id stable for *name* whatever its Unicode normal form.

    Args:
        name: Title or folder name.

    Returns:
        The id.
    """
    return zlib.crc32(unicodedata.normalize("NFC", name).encode())


def write_id_nfo(media_dir: Path, kind: str = "movie", provider_id: str | None = None) -> Path:
    """Create *media_dir* if needed and write the NFO the scanner reads, with one id.

    Args:
        media_dir: The movie or show folder.
        kind: ``"movie"`` (``<Title>.nfo``, TMDB id) or ``"show"`` (``tvshow.nfo``, TVDB id).
        provider_id: The id to write; derived from the folder name when ``None``.

    Returns:
        *media_dir*.
    """
    media_dir.mkdir(parents=True, exist_ok=True)
    title = parse_title_year(media_dir.name)[0]
    root, filename, provider = ("tvshow", "tvshow.nfo", "tvdb") if kind == "show" else ("movie", f"{title}.nfo", "tmdb")
    (media_dir / filename).write_text(
        f'<{root}><title>{title}</title><uniqueid type="{provider}" default="true">'
        f"{provider_id or _fixture_id(media_dir.name)}</uniqueid></{root}>",
        encoding="utf-8",
    )
    return media_dir


def same_identity(kind: str, *folders: Path) -> None:
    """Give every folder the same provider id, so the dispatch identity guard proves them one medium.

    Since row 645 a replace or a merge files only after an identity check (§7): a fixture that
    supersedes a library folder needs both sides to carry the same id.

    Args:
        kind: ``"movie"`` or ``"show"``, as :func:`write_id_nfo`.
        *folders: The staged folder and the library folder (the id comes from the first one's name).
    """
    provider_id = str(_fixture_id(folders[0].name))
    for folder in folders:
        write_id_nfo(folder, kind, provider_id)


def seed_entry(index: MediaIndex, entry: IndexEntry) -> None:
    """Add *entry* with the provider id the index requires, leaving the filesystem as it was.

    For a test that seeds a dispatch index and then asserts what its folders hold.

    Args:
        index: The dispatch index.
        entry: The entry to add.
    """
    folder = Path(entry.path)
    kind = "show" if entry.media_type == "tvshow" else "movie"
    nfo = folder / ("tvshow.nfo" if kind == "show" else f"{parse_title_year(folder.name)[0]}.nfo")
    # The topmost folder the NFO makes us create, removed again afterwards.
    created = next((path for path in reversed([folder, *folder.parents]) if not path.exists()), None)
    previous = nfo.read_bytes() if nfo.exists() else None
    write_id_nfo(folder, kind)
    try:
        index.add(entry)
    finally:
        if created is not None:
            shutil.rmtree(created)
        elif previous is None:
            nfo.unlink()
        else:
            nfo.write_bytes(previous)
