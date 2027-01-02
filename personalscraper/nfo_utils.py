"""Shared NFO file validation utilities.

Provides is_nfo_complete() for checking NFO validity across the
pipeline (scraper, indexer item stage, verify). Moved from
scraper/scraper.py to enable cross-module access.

Also hosts the three NFO helper functions extracted from
``library/scanner.py`` (Phase 1 of the lib-fold refactor):
``parse_title_year`` and ``extract_nfo_metadata``.
"""

import codecs
import os
import re
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from personalscraper._fs_utils import is_apple_double, name_key
from personalscraper.logger import get_logger

log = get_logger("nfo_utils")


# Values that appear in <uniqueid> text but do not identify a real record.
# These come from legacy NFOs written before a53a44f, when missing TMDB/TVDB
# ids were still emitted as "0" or the literal string "None" (from str(None)).
# Every reader of an id refuses them, the index included: a match on one would join
# every row carrying the same placeholder, and merge or replace another medium.
INVALID_UNIQUEID_VALUES = frozenset({"", "0", "none"})

# Title (Year) pattern — same as _parse_folder_name in scraper
_TITLE_YEAR_RE = re.compile(r"^(.+?)\s*\((\d{4})\)\s*$")

# Inverse map of ``scraper.nfo_generator._NFO_RATING_SOURCE_NAMES`` — the
# NFO writer translates internal source names to Plex/Kodi-compatible
# display names ; the indexer reverses the mapping so ``ratings_json``
# stores the same internal name shape the scraper / backfill produce.
_NFO_RATING_SOURCE_REVERSE: dict[str, str] = {
    "imdb": "imdb",
    "themoviedb": "tmdb",
    "tmdb": "tmdb",
    "rottentomatoes": "rotten_tomatoes",
    "rotten_tomatoes": "rotten_tomatoes",
    "metacritic": "metacritic",
    "trakt": "trakt",
}


def is_own_sheet(folder: Path, name: str) -> bool:
    """Whether a film folder's ``.nfo`` bears the folder's own name: the sheet of the film it is.

    Args:
        folder: The film's folder.
        name: The sheet's file name.

    Returns:
        ``True`` for ``<title>.nfo`` and ``<folder name>.nfo``, however each is spelled on the disk.
    """
    stem = name_key(Path(name).stem).casefold()
    return stem in {name_key(one).casefold() for one in (parse_title_year(folder.name)[0], folder.name)}


def own_sheet_first(folder: Path, names: Iterable[str]) -> list[str]:
    """Order a film folder's sheets, the folder's own first, then by name.

    A folder may hold another film's sheet: the one it was first taken for, or one a person left. Read in the order
    of the alphabet, the folder took that film's identity whenever its title came first.

    Args:
        folder: The film's folder.
        names: The sheets' file names.

    Returns:
        Them, ordered.
    """
    return sorted(names, key=lambda name: (not is_own_sheet(folder, name), name))


def glob_nfo_candidates(base: Path) -> list[Path]:
    """Return ``base/*.nfo``, the folder's own sheet first, skipping macOS AppleDouble metadata files.

    AppleDouble files (``._<name>``) are binary metadata sidecars
    created by macOS on NTFS / SMB volumes. They share the ``.nfo``
    suffix but contain extended-attribute blobs, not XML — feeding
    them to :class:`xml.etree.ElementTree` produces a ``ParseError``
    and masks the legitimate sibling NFO.

    Delegates to :func:`personalscraper._fs_utils.is_apple_double` so the
    AppleDouble convention has a single source of truth across the codebase.

    Args:
        base: Directory to glob (typically a media item's dispatch dir).

    Returns:
        The real ``.nfo`` paths (zero or more), in the order of :func:`own_sheet_first`.
    """
    names = [path.name for path in base.glob("*.nfo") if not is_apple_double(path.name)]
    return [base / name for name in own_sheet_first(base, names)]


def is_nfo_complete(nfo_path: Path) -> bool:
    """Check if an NFO file is complete and valid.

    A complete NFO must:
    1. Exist on disk
    2. Be readable by :func:`read_nfo_roots`, the one reader of a sheet
    3. Contain at least one <uniqueid> element with a non-empty,
       non-placeholder text value (``"0"`` and ``"None"`` are rejected —
       they indicate a provider miss that should trigger a re-scrape).

    Used to distinguish valid NFOs from crash-truncated or incomplete
    ones that should be re-scraped.

    Args:
        nfo_path: Path to the .nfo file.

    Returns:
        True if the NFO is complete and valid.
    """
    if not nfo_path.exists():
        return False
    try:
        return any(
            (uid.text or "").strip().lower() not in INVALID_UNIQUEID_VALUES
            for root in read_nfo_roots(nfo_path)
            for uid in root.findall("uniqueid")
        )
    except ET.ParseError:
        log.debug("nfo_not_parsable", file=nfo_path.name)
        return False
    except OSError as exc:
        log.warning("nfo_read_failed", path=str(nfo_path), error=str(exc))
        return False


#: An IMDb id as the old-style (pre-``<uniqueid>``) movie NFOs wrote it.
_LEGACY_IMDB_ID_RE = re.compile(r"^tt\d+$", re.IGNORECASE)

#: Root-level tags of an old-style movie NFO that name an IMDb id (``<id>`` held it for a film).
_LEGACY_IMDB_TAGS = ("id", "imdbid")


def extract_legacy_movie_ids(nfo_path: Path) -> tuple[dict[str, str], bool]:
    """Read the provider ids an old-style movie NFO names, with no ``<uniqueid>``.

    Old-style NFOs (written before the ``<uniqueid>`` form) carry root-level
    ``<id>tt…</id>`` / ``<imdbid>tt…</imdbid>`` (IMDb) and ``<tmdbid>…</tmdbid>`` (TMDB).
    Only those shapes are taken: a digits-only ``<id>`` is ambiguous (TVDB or TMDB), and
    a film has no TVDB id, so neither is read. Never a guess: two tags naming different
    values of one provider make the whole NFO unusable (``conflict``), and no id is returned.

    This reader is for the library scanner only. It does NOT make an NFO *complete*
    (:func:`is_nfo_complete` is the dispatch identity guard's input and stays strict): an
    item built from these ids keeps its NFO flagged incomplete until the scraper rewrites it.

    Args:
        nfo_path: Path to the ``.nfo`` file.

    Returns:
        ``(ids, conflict)``: ``ids`` maps ``"imdb"`` / ``"tmdb"`` to the id read (empty when the
        file is absent, is not a ``<movie>`` root, or names none); ``conflict`` is True when
        two tags disagreed (``ids`` is then empty).

    Raises:
        OSError: The file is there but cannot be read: never taken for « no id », as it may
            name another medium.
        xml.etree.ElementTree.ParseError: The file is truncated or is not XML (same reason).
    """
    try:
        root = read_nfo_root(nfo_path)  # a user-provided NFO: read, never trusted past its ids
    except FileNotFoundError:
        return {}, False
    if root.tag != "movie":
        return {}, False

    imdb = {
        (child.text or "").strip().lower()
        for tag in _LEGACY_IMDB_TAGS
        for child in root.findall(tag)
        if _LEGACY_IMDB_ID_RE.match((child.text or "").strip())
    }
    tmdb = {
        (child.text or "").strip()
        for child in root.findall("tmdbid")
        if (child.text or "").strip().isascii()
        and (child.text or "").strip().isdigit()
        and int((child.text or "").strip()) > 0
    }
    if len(imdb) > 1 or len(tmdb) > 1:
        return {}, True
    ids: dict[str, str] = {}
    if imdb:
        ids["imdb"] = imdb.pop()
    if tmdb:
        ids["tmdb"] = str(int(tmdb.pop()))
    return ids, False


_XML_DECLARATION_RE = re.compile(r"^\s*<\?xml[^>]*\?>")
# A DOCTYPE, with or without an internal subset, is as illegal inside the wrapper as the declaration.
_DOCTYPE_RE = re.compile(r"^\s*<!DOCTYPE(?:[^>\[]|\[.*?\])*>", re.DOTALL)
_XML_ENCODING_RE = re.compile(rb"^\s*<\?xml[^>]*?encoding\s*=\s*[\"']([A-Za-z0-9._-]+)[\"']")

# Root element the episode NFO writer produces (NFOGenerator.generate_episode_nfo).
_EPISODE_NFO_ROOT = "episodedetails"

# Fields the writer always emits for an episode; a root lacking any of them is a stub.
# <uniqueid> is NOT required: it is omitted when no provider id is known, and legacy
# NFOs get theirs through the scraper's upgrade-in-place.
_EPISODE_NFO_REQUIRED_FIELDS = ("title", "season", "episode")


def _decode_nfo_bytes(raw: bytes) -> str:
    """Decode NFO bytes with the encoding the XML declaration names.

    With no declaration the content is UTF-8 (BOM dropped), then Latin-1 as a last
    resort: legacy tools wrote accented NFOs in Latin-1, and a well-formed one must
    not be judged unusable (and rewritten) for that. NUL bytes mean binary content
    (AppleDouble sidecar...) which Latin-1 would happily « decode ».

    Args:
        raw: The file content.

    Returns:
        The decoded text, BOM excluded.

    Raises:
        ET.ParseError: Binary content, an unknown declared encoding, or bytes that
            do not decode with the declared one.
    """
    if b"\x00" in raw:
        raise ET.ParseError("binary content (NUL byte)")
    raw = raw.removeprefix(codecs.BOM_UTF8)
    declared = _XML_ENCODING_RE.match(raw)
    if declared is not None:
        encoding = declared.group(1).decode("ascii")
        try:
            return raw.decode(encoding)
        except (LookupError, UnicodeDecodeError) as exc:
            raise ET.ParseError(f"cannot decode as {encoding}: {exc}") from exc
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def read_episode_nfo_roots(nfo_path: Path) -> list[ET.Element]:
    """Parse an episode NFO that may hold several root elements.

    A Kodi multi-episode NFO is a sequence of ``<episodedetails>`` roots, which
    ``ET.parse`` rejects (« junk after document element »). The content is
    wrapped in one synthetic root, after dropping the XML declaration and a leading
    DOCTYPE (both illegal anywhere but the very start), so a single-root file and a multi-root file
    are read the same way.

    Args:
        nfo_path: Path to the episode ``.nfo``.

    Returns:
        The top-level elements, in document order (empty for a blank file).

    Raises:
        ET.ParseError: The content is not well-formed XML (truncated, binary...).
        OSError: The file cannot be read.
    """
    text = _decode_nfo_bytes(nfo_path.read_bytes())
    body = _DOCTYPE_RE.sub("", _XML_DECLARATION_RE.sub("", text, count=1), count=1)
    return list(ET.fromstring(f"<nfo>{body}</nfo>"))


_FIRST_TAG_RE = re.compile(r"<([A-Za-z_][\w.-]*)")


#: The bytes of the sheets read within :func:`sheets_read_once`; ``None`` outside one.
_SHEETS: ContextVar[dict[Path, bytes] | None] = ContextVar("nfo_sheets", default=None)


@contextmanager
def sheets_read_once() -> Iterator[None]:
    """Read each NFO from its disk once within the block, however many readers ask for it.

    Each still parses what it is given: none sees another's changes. Nothing is kept after the block, so it is for
    a work that writes no NFO: one folder being indexed.

    Yields:
        Nothing.
    """
    token = _SHEETS.set({})
    try:
        yield
    finally:
        _SHEETS.reset(token)


def _sheet_bytes(nfo_path: Path) -> bytes:
    """Read an NFO's bytes, from the disk or from what this block has read already.

    Args:
        nfo_path: Path to the ``.nfo``.

    Returns:
        Its content.

    Raises:
        OSError: The file cannot be read; it is then asked again by the next reader.
    """
    kept = _SHEETS.get()
    if kept is None:
        return nfo_path.read_bytes()
    if nfo_path not in kept:
        kept[nfo_path] = nfo_path.read_bytes()
    return kept[nfo_path]


def read_nfo_roots(nfo_path: Path) -> list[ET.Element]:
    """Read everything an NFO holds, whichever of the shapes Kodi and the older tools wrote it in.

    A single document in any encoding; the sequence of roots of a multi-episode NFO; Latin-1 with no
    declaration (:func:`read_episode_nfo_roots`); and an NFO followed by the provider's address on its
    own line, which Kodi allows and no XML parser does: what follows the last root is left out, the ids
    of the NFO say as much.

    Args:
        nfo_path: Path to the ``.nfo``.

    Returns:
        The roots, in document order; empty when the content holds none.

    Raises:
        ET.ParseError: The content is not XML in any of these shapes (truncated, binary...).
        OSError: The file cannot be read.
    """
    raw = _sheet_bytes(nfo_path)
    try:
        return [ET.fromstring(raw)]  # an NFO of the library: read, its values only copied
    except (ET.ParseError, LookupError, ValueError):
        text = _decode_nfo_bytes(raw)
    body = _DOCTYPE_RE.sub("", _XML_DECLARATION_RE.sub("", text, count=1), count=1)
    first = _FIRST_TAG_RE.search(body)
    if first is None:
        return []
    closing = f"</{first.group(1)}>"
    end = body.rfind(closing)
    if end >= 0:
        body = body[: end + len(closing)]
    return list(ET.fromstring(f"<nfo>{body}</nfo>"))


def read_nfo_root(nfo_path: Path) -> ET.Element:
    """Read an NFO that describes one medium: the first of :func:`read_nfo_roots`.

    Args:
        nfo_path: Path to the ``.nfo``.

    Returns:
        Its root.

    Raises:
        ET.ParseError: The content is not XML in any of the shapes read, or holds nothing.
        OSError: The file cannot be read.
    """
    roots = read_nfo_roots(nfo_path)
    if not roots:
        raise ET.ParseError("no element found")
    return roots[0]


def provider_ids(root: ET.Element) -> dict[str, str]:
    """Read the ids a sheet names its medium by, a provider miss (``0``, ``None``) being no id.

    Args:
        root: The sheet's root.

    Returns:
        The ids, by provider in lower case.
    """
    return {
        family: text
        for uid in root.findall("uniqueid")
        if (family := (uid.get("type") or "").strip().lower())
        and (text := (uid.text or "").strip()).lower() not in INVALID_UNIQUEID_VALUES
    }


def canonical_family(root: ET.Element) -> str | None:
    """Return the provider a show's sheet is numbered by: the ``type`` of its ``<uniqueid default="true">``.

    Args:
        root: The sheet's root.

    Returns:
        The provider, in lower case; the first ``<uniqueid>``'s when none is the default (the older sheets), ``None``
        when there is none.
    """
    uids = root.findall("uniqueid")
    named = next((uid for uid in uids if uid.get("default") == "true"), uids[0] if uids else None)
    return None if named is None else (named.get("type") or "").strip().lower() or None


#: Anything that names a provider or one of its ids, in whatever form a sheet or a release's text writes it.
_PROVIDER_RE = re.compile(
    r"(?<![a-z0-9])tt\d{5,}|uniqueid|<\s*id\b"
    r"|imdb|tmdb|tvdb|moviedb|tvmaze|anidb|anilist|omdb|trakt|allocine|senscritique|simkl|wikidata|myanimelist",
    re.IGNORECASE,
)
_SHEET_ROOT_RE = re.compile(r"<\s*(?:movie|tvshow|episodedetails|season|video)\b", re.IGNORECASE)


def may_name_a_provider(nfo_path: Path) -> bool:
    """Whether an NFO names its medium at a provider, or cannot be cleared of it.

    Wider than every reader of ids: a sheet a parser refuses (an address after its end, a bare « & », an unknown
    encoding), an old ``<id>tt…</id>`` and a plain text giving an address all identify a medium for someone.

    Args:
        nfo_path: Path to the ``.nfo``.

    Returns:
        ``False`` only when it was read whole and holds nothing of the sort.
    """
    try:
        text = _decode_nfo_bytes(nfo_path.read_bytes())
        if _PROVIDER_RE.search(text):
            return True
        if _SHEET_ROOT_RE.search(text):
            read_nfo_roots(nfo_path)
    except Exception as exc:  # noqa: BLE001 — a doubt is a yes: the file is kept
        log.info("nfo_not_cleared", path=str(nfo_path), error=str(exc))
        return True
    return False


def episode_nfo_usable_or_unreadable(nfo_path: Path) -> bool:
    """Tell whether an existing episode NFO can be kept, raising when it cannot be read (K-7).

    Unreadable is not unusable: an NFO absent or malformed is unusable (``False``), but one the
    filesystem refuses to read (EACCES, EIO) may hold content written by hand, which a writer
    must not replace on a read it could not do.

    Args:
        nfo_path: Path to the episode ``.nfo``.

    Returns:
        True when the file was read and every root element is the ``<episodedetails>`` the writer
        produces, with a non-empty ``<title>``, ``<season>`` and ``<episode>``; False otherwise or
        when the file is absent. A multi-root file carries several episodes and is conformant.

    Raises:
        OSError: The file is there but could not be read.
    """
    try:
        roots = read_episode_nfo_roots(nfo_path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except ET.ParseError as exc:
        log.debug("episode_nfo_unusable", file=nfo_path.name, error=str(exc))
        return False
    return bool(roots) and all(
        root.tag == _EPISODE_NFO_ROOT
        and all((root.findtext(field) or "").strip() for field in _EPISODE_NFO_REQUIRED_FIELDS)
        for root in roots
    )


def parse_title_year(dirname: str) -> tuple[str, int | None]:
    """Parse 'Title (Year)' from a directory name.

    Args:
        dirname: Directory name (not full path).

    Returns:
        Tuple of (title, year). Year is None if not found.
    """
    m = _TITLE_YEAR_RE.match(dirname)
    if m:
        return m.group(1).strip(), int(m.group(2))
    return dirname, None


def extract_nfo_metadata(nfo_path: Path) -> dict[str, Any]:
    """Extract provider IDs + canonical default + ratings from an NFO.

    Implements the indexer side of the provider-ids contract (DESIGN
    §3 + ACCEPTANCE #4). It reads the ``tmdb``, ``imdb``
    and ``tvdb`` uniqueids, the ``<uniqueid default="true">`` flag, and the entire
    ``<ratings>`` block so the indexer can populate
    ``media_item.external_ids_json``, ``canonical_provider``, and
    ``ratings_json`` from a single NFO parse.

    Args:
        nfo_path: Path to .nfo file (must exist and be valid XML).

    Returns:
        Dict with keys ``tmdb_id``, ``imdb_id``, ``tvdb_id``,
        ``canonical_provider`` (``"tvdb"`` / ``"tmdb"`` / ``None``),
        and ``ratings`` (list of ``{source, score, votes}``).
        All scalar fields default to ``None`` ; ``ratings`` defaults
        to an empty list. Returned shape is stable even when the
        parser fails — callers can read any key unconditionally.
    """
    blank: dict[str, Any] = {
        "tmdb_id": None,
        "imdb_id": None,
        "tvdb_id": None,
        "canonical_provider": None,
        "ratings": [],
    }
    try:
        root = read_nfo_root(nfo_path)
    except (ET.ParseError, OSError) as exc:
        log.debug("library_scan_nfo_ids_parse_error", nfo=str(nfo_path), exc_info=True, error=str(exc))
        return blank
    return nfo_metadata_from_root(root)


def nfo_metadata_from_root(root: ET.Element) -> dict[str, Any]:
    """Extract provider IDs + canonical default + ratings from an NFO already parsed.

    The body of :func:`extract_nfo_metadata`, for a caller that must read every field of one NFO
    from the same bytes (the film restore decides on its ids, title and year together).

    Args:
        root: The NFO's root element.

    Returns:
        The dict :func:`extract_nfo_metadata` returns.
    """
    canonical_provider: str | None = None
    ids = provider_ids(root)
    for uid in root.findall("uniqueid"):
        uid_type = (uid.get("type") or "").lower().strip()
        if uid.get("default") == "true" and uid_type in ("tvdb", "tmdb") and uid_type in ids:
            canonical_provider = uid_type

    ratings: list[dict[str, Any]] = []
    for rating in root.iter("rating"):
        name = (rating.get("name") or "").strip().lower()
        value = (rating.findtext("value") or "").strip()
        votes_raw = (rating.findtext("votes") or "").strip()
        if not name or not value:
            continue
        source = _NFO_RATING_SOURCE_REVERSE.get(name, name)
        # Sheets written before say 0 for a figure nobody answered: a count of 0 is unknown, and so is a score of
        # 0 that no vote stands behind.
        votes: int | None = int(votes_raw) or None if votes_raw.isdigit() else None
        if votes_raw == "0" and value in ("0", "0.0"):
            continue
        ratings.append({"source": source, "score": value, "votes": votes})

    return {
        "tmdb_id": ids.get("tmdb"),
        "imdb_id": ids.get("imdb"),
        "tvdb_id": ids.get("tvdb"),
        "canonical_provider": canonical_provider,
        "ratings": ratings,
    }


def film_runtime(movie_dir: Path) -> float | None:
    """How long a film's sheet says it runs.

    Args:
        movie_dir: The film's folder.

    Returns:
        Its minutes; ``None`` when no sheet of it says a length.
    """
    try:
        names = [one for one in os.listdir(movie_dir) if one.lower().endswith(".nfo") and not one.startswith(".")]
        for name in own_sheet_first(movie_dir, names):
            try:
                said = (read_nfo_root(movie_dir / name).findtext("runtime") or "").strip()
            except ET.ParseError as exc:
                log.warning("nfo_runtime_unread", folder=str(movie_dir), sheet=name, error=str(exc))
                continue
            if said.isdecimal() and int(said) > 0:
                return float(said)
    except OSError as exc:
        log.warning("nfo_runtime_unread", folder=str(movie_dir), error=str(exc))
    return None
