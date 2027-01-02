"""Canonical artwork filename conventions — the ONE detection every layer uses.

Artwork on disk carries several legitimate spellings: the bare form
(``poster.jpg``, Kodi ``folder.jpg``), the scraper's title-prefixed form
(``{Title}-poster.jpg``) and MediaElch's folder-name-prefixed form
(``{Folder Name (YYYY)}-poster.png``), including MediaElch's short aliases
(``-logo`` → clearlogo, ``-disc`` → discart). Exact-name checks scattered
across layers each recognized a different subset and disagreed about reality
(e2e loops 1-2: items « sans poster » with their posters on disk; INDEXER-03:
the two scan modes wrote divergent ``artwork_json``).

This module is the single owner of that detection. The full 8-kind inventory
(:func:`artwork_inventory`) is what the indexer's ``artwork_json`` column
records; the 3-kind completeness view (:class:`ArtworkStatus` /
:func:`artwork_status`) is what the completeness read-model reasons about.
Both derive from the same regex table, so every consumer sees ONE reality.

Import direction: stdlib and ``core`` only — usable from indexer/, maintenance/ and web/.
"""

from __future__ import annotations

import os
import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from pathlib import Path

from personalscraper.core.dir_entries import is_file_entry
from personalscraper.core.media_types import VIDEO_EXTENSIONS, is_trailer_filename
from personalscraper.core.path_forms import fold_text, one_spelling

#: Item-level artwork kind → canonical filename matcher (case-insensitive,
#: jpg/jpeg/png, bare or ``{prefix}-`` forms). ``folder.*`` counts as poster
#: (Kodi), and so do the bare names Plex reads one under (``cover``,
#: ``default``, ``movie``, ``show``). ``clearlogo`` also accepts MediaElch's
#: ``{prefix}-logo`` alias and ``discart`` its ``{prefix}-disc`` alias — the
#: short spellings MediaElch (the project's manual scraper fallback) and Plex
#: local-art agents emit. This is the UNION previously split across the
#: enrich-mode suffix table, the item-stage flags, the web read-model and the
#: drift validator.
ARTWORK_KIND_RES: dict[str, re.Pattern[str]] = {
    "poster": re.compile(
        r"(?:(?:^|.+-)(?:poster|folder)|^(?:cover|default|movie|show))\.(?:jpe?g|png)$", re.IGNORECASE
    ),
    "fanart": re.compile(r"(?:^|.+-)fanart\.(?:jpe?g|png)$", re.IGNORECASE),
    "landscape": re.compile(r"(?:^|.+-)landscape\.(?:jpe?g|png)$", re.IGNORECASE),
    "banner": re.compile(r"(?:^|.+-)banner\.(?:jpe?g|png)$", re.IGNORECASE),
    "clearlogo": re.compile(r"(?:(?:^|.+-)clearlogo|.+-logo)\.(?:jpe?g|png)$", re.IGNORECASE),
    "clearart": re.compile(r"(?:^|.+-)clearart\.(?:jpe?g|png)$", re.IGNORECASE),
    "discart": re.compile(r"(?:(?:^|.+-)discart|.+-disc)\.(?:jpe?g|png)$", re.IGNORECASE),
    "characterart": re.compile(r"(?:^|.+-)characterart\.(?:jpe?g|png)$", re.IGNORECASE),
}

#: The kinds that are a medium's background, whichever tool wrote it (:func:`background_names`).
BACKGROUND_KINDS: tuple[str, ...] = ("fanart", "landscape")

#: Season-level artwork (``seasonNN-poster.jpg``, ``season-specials-poster.jpg``) — excluded from item flags. An
#: earlier version named it in French (« Saison01-poster.jpg »): never the show's own.
SEASON_ARTWORK_RE = re.compile(r"^s(?:ea|ai)son(?:\d+|-specials)-", re.IGNORECASE)


#: The images Plex and Kodi read beside a file.
IMAGE_SUFFIXES: frozenset[str] = frozenset({".jpg", ".jpeg", ".png"})


#: A season's poster, beside its show's or in its own folder.
_SEASON_POSTER_RE = re.compile(r"^s(?:ea|ai)son(?:[ ]?0*(\d+)|-specials)(?:-poster)?\.(?:jpe?g|png)$", re.IGNORECASE)


def season_of_poster(name: str) -> int | None:
    """The season an image's name says it is the poster of.

    Args:
        name: The file's name.

    Returns:
        It, 0 for the specials; ``None`` when it says none.
    """
    named = _SEASON_POSTER_RE.match(name)
    return int(named[1] or 0) if named else None


def own_artwork_kind(name: str, stems: Collection[str]) -> str | None:
    """The kind of an image that is a medium's own by its name: bare, or behind one of the medium's names.

    Args:
        name: The file's name.
        stems: What the medium's files may begin with, folded.

    Returns:
        A kind of :data:`ARTWORK_KIND_RES`, or ``None``.
    """
    if SEASON_ARTWORK_RE.match(name):
        return None
    prefix, dash, _ending = fold_text(Path(name).stem).rpartition("-")
    if dash and prefix not in stems:
        return None
    return next((kind for kind, pattern in ARTWORK_KIND_RES.items() if pattern.match(name)), None)


def _found_first(names: Iterable[str]) -> list[str]:
    """Order names, those Plex cannot find last: the image shown here is then the one it shows.

    Args:
        names: Plain filenames.

    Returns:
        Them: by name, one with an accent after every other (:func:`~personalscraper.core.path_forms.one_spelling`).
    """
    return sorted(names, key=lambda name: (not one_spelling(name), name))


def posters_plex_misses(names: Iterable[str], titles: Iterable[str]) -> list[str]:
    """List a film's posters when Plex finds none of them.

    One that bears another film's name is no poster of this one: a folder corrected since may still hold it.

    Args:
        names: The plain filenames found directly in the film's folder.
        titles: The names its files may bear beside its video's: its title, its folder's.

    Returns:
        Them, every one named with an accent; empty when it holds none, or one Plex finds.
    """
    names = list(names)
    own = {fold_text(title) for title in titles} | {fold_text(stem) for stem in _video_stems(names)}
    posters = []
    for name in artwork_names(names, "poster"):
        stem = fold_text(Path(name).stem)
        prefix, dash, _ending = stem.rpartition("-")
        if not dash or stem in own or prefix in own:
            posters.append(name)
    return [] if any(one_spelling(name) for name in posters) else posters


def background_plex_reads(name: str) -> bool:
    """Say whether Plex reads a background: a ``fanart``, with no accent in its name.

    Args:
        name: One of :func:`background_names`.

    Returns:
        Whether it does.
    """
    return ARTWORK_KIND_RES["fanart"].match(name) is not None and one_spelling(name)


def season_posters_plex_misses(names: Iterable[str], season: int) -> list[str]:
    """List a season's posters when Plex reads none of them: all named in French, as an earlier version did.

    Args:
        names: Plain filenames, of the show's folder and of the season's.
        season: The season.

    Returns:
        Them; empty when there is none, or one Plex reads.
    """
    posters = [name for name in names if season_of_poster(name) == season]
    return posters if all(name.lower().startswith("saison") for name in posters) else []


def _video_stems(names: Iterable[str]) -> set[str]:
    """The names of the videos among some files, trailers left out, without their extension.

    Args:
        names: Plain filenames.

    Returns:
        Them.
    """
    return {
        Path(name).stem
        for name in names
        if Path(name).suffix.lstrip(".").lower() in VIDEO_EXTENSIONS and not is_trailer_filename(name)
    }


def artwork_names(names: Iterable[str], kind: str) -> list[str]:
    """List every file of one kind, under whatever name a person, a tool or the application gave it.

    Args:
        names: The plain filenames found directly in one directory.
        kind: A kind of :data:`ARTWORK_KIND_RES`.

    Returns:
        Those that match, the ones Plex finds first; for a poster, then the image bearing its film's own name, which
        Plex reads.
    """
    listed = _found_first(names)
    found = [name for name in listed if not SEASON_ARTWORK_RE.match(name) and ARTWORK_KIND_RES[kind].match(name)]
    if kind == "poster":
        videos = _video_stems(listed)
        found += [
            name
            for name in listed
            if name not in found and Path(name).suffix.lower() in IMAGE_SUFFIXES and Path(name).stem in videos
        ]
    return found


def background_names(names: Iterable[str]) -> list[str]:
    """List every background of a medium: the wide image behind its sheet.

    A ``fanart`` is the one Plex reads, and what the application writes. An earlier version wrote a ``landscape``, which
    Kodi reads as another kind of image: a folder that holds either lacks no background.

    Args:
        names: The plain filenames found directly in one directory.

    Returns:
        Them, each kind in sorted order, a season's left out.
    """
    listed = list(names)
    return [name for kind in BACKGROUND_KINDS for name in artwork_names(listed, kind)]


def artwork_inventory_from_names(names: Iterable[str]) -> dict[str, str | None]:
    """Classify already-listed filenames into the 8-kind artwork inventory.

    The pure (I/O-free) matcher shared by every layer, so the enrich scan mode
    (which lists via :func:`os.scandir` to keep its transient-error contract),
    the full/item-stage scan mode, the web read-model and the drift validator
    all agree on what artwork a directory holds (INDEXER-03). Season posters
    (``seasonNN-*``) are excluded — they are per-season facts, never the item's
    own poster.

    Args:
        names: The plain filenames (not paths) found directly in one directory.

    Returns:
        Mapping ``kind -> matched filename`` for every kind in
        :data:`ARTWORK_KIND_RES`, or ``None`` for a kind with no match. Names are
        scanned in one order (:func:`_found_first`) so the matched filename is deterministic when
        several spellings of the same kind coexist.
    """
    inventory: dict[str, str | None] = dict.fromkeys(ARTWORK_KIND_RES, None)
    listed = _found_first(names)
    for name in listed:
        if SEASON_ARTWORK_RE.match(name):
            continue
        for kind, pattern in ARTWORK_KIND_RES.items():
            if inventory[kind] is None and pattern.match(name):
                inventory[kind] = name
    if inventory["poster"] is None:
        inventory["poster"] = next(iter(artwork_names(listed, "poster")), None)
    return inventory


def artwork_inventory(directory: Path) -> dict[str, str | None]:
    """Detect the full 8-kind artwork inventory from ONE directory listing.

    The single artwork-presence owner the indexer's ``artwork_json`` column and
    the completeness read-model both consume (DESIGN §5 T4 / INDEXER-03).

    Args:
        directory: The media directory to inspect.

    Returns:
        Mapping ``kind -> matched filename`` (see
        :func:`artwork_inventory_from_names`); every kind maps to ``None`` on an
        unreadable directory (fail-soft). Callers that must distinguish "empty"
        from "unreadable" (the enrich pass, to avoid overwriting valid DB data
        on a transient error) list the directory themselves and call
        :func:`artwork_inventory_from_names`.
    """
    try:
        # The listing says what each name is: ``iterdir`` would ask the disk again, name by name.
        with os.scandir(directory) as entries:
            names = [entry.name for entry in entries if is_file_entry(entry)]
    except OSError:
        return dict.fromkeys(ARTWORK_KIND_RES, None)
    return artwork_inventory_from_names(names)


def artwork_flags(directory: Path) -> dict[str, bool]:
    """Detect item-level artwork kinds from ONE directory listing.

    Thin boolean view over :func:`artwork_inventory`.

    Args:
        directory: The media directory to inspect.

    Returns:
        Mapping ``kind -> present`` for every kind in
        :data:`ARTWORK_KIND_RES` (all ``False`` on an unreadable directory —
        fail-soft).
    """
    return {kind: name is not None for kind, name in artwork_inventory(directory).items()}


def has_poster(directory: Path) -> bool:
    """Whether *directory* holds an item-level poster in any canonical spelling.

    Args:
        directory: The media directory to inspect.

    Returns:
        ``True`` iff a poster/folder image is present (season posters excluded).
    """
    return artwork_flags(directory)["poster"]


@dataclass(frozen=True)
class ArtworkStatus:
    """Canonical item-level artwork presence for the completeness read-model.

    Surfaces only the three completeness-relevant kinds (``poster``, ``fanart``,
    ``landscape``); the full 8-kind inventory stays behind
    :func:`artwork_inventory`. Detection spans every legitimate spelling
    recognized across the codebase — the bare Kodi name (``poster.jpg``), the
    Kodi ``folder.jpg``, the scraper's title-prefixed form
    (``{Title}-poster.jpg``) and MediaElch's folder-prefixed form
    (``{Folder (YYYY)}-poster.png``), case-insensitive, ``jpg``/``jpeg``/
    ``png`` — the UNION previously split across six divergent presence checks.

    Attributes:
        poster: Whether an item-level poster/folder image is present.
        fanart: Whether an item-level fanart image is present.
        landscape: Whether an item-level landscape image is present.
        poster_name: Filename of the matched poster, or ``None`` when absent.
            Lets a consumer serve/log the concrete file without re-scanning.
        fanart_name: Filename of the matched fanart, or ``None``.
        landscape_name: Filename of the matched landscape, or ``None``.
    """

    poster: bool
    fanart: bool
    landscape: bool
    poster_name: str | None = None
    fanart_name: str | None = None
    landscape_name: str | None = None

    @property
    def background(self) -> bool:
        """Whether the medium has a background, under either kind (:data:`BACKGROUND_KINDS`)."""
        return self.fanart or self.landscape


def artwork_status(directory: Path, media_type: str = "movie") -> ArtworkStatus:
    """Detect canonical poster/fanart/landscape presence from ONE directory listing.

    The single artwork-presence owner every layer must consult (DESIGN §5 T4).
    Delegates detection to :func:`artwork_inventory` and surfaces only the three
    completeness-relevant kinds. Detection is convention-based (see
    :data:`ARTWORK_KIND_RES`) and identical for movies and TV shows at the item
    root — season posters (``seasonNN-*``) are excluded for both. *media_type* is
    accepted for API symmetry with the rest of the completeness read-model
    (``nfo_status`` / ``media_completeness``) and for forward compatibility; it
    does not currently change item-root detection.

    Args:
        directory: The media directory to inspect.
        media_type: ``"movie"`` or ``"tvshow"`` — accepted for symmetry; item-root
            detection is media-type-agnostic.

    Returns:
        An :class:`ArtworkStatus` (all ``False`` / ``None`` on an unreadable
        directory — fail-soft), recording the concrete matched filename per kind.
    """
    inventory = artwork_inventory(directory)
    return ArtworkStatus(
        poster=inventory["poster"] is not None,
        fanart=inventory["fanart"] is not None,
        landscape=inventory["landscape"] is not None,
        poster_name=inventory["poster"],
        fanart_name=inventory["fanart"],
        landscape_name=inventory["landscape"],
    )


__all__ = [
    "ARTWORK_KIND_RES",
    "BACKGROUND_KINDS",
    "IMAGE_SUFFIXES",
    "SEASON_ARTWORK_RE",
    "ArtworkStatus",
    "artwork_flags",
    "artwork_inventory",
    "artwork_inventory_from_names",
    "artwork_names",
    "artwork_status",
    "background_names",
    "background_plex_reads",
    "has_poster",
    "own_artwork_kind",
    "posters_plex_misses",
    "season_of_poster",
    "season_posters_plex_misses",
]
