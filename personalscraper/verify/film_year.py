"""The year of a staged film's sheet: whether it is all the sheet lacks, and writing it."""

from __future__ import annotations

import io
import xml.etree.ElementTree as ET
from pathlib import Path

from personalscraper.io_utils import atomic_write_text
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import PATTERNS
from personalscraper.verify.checks.nfo import movie_nfo_of

__all__ = ["date_film", "dated_name", "film_year", "lacks_only_its_year"]

log = get_logger("verify.film_year")


def _titled_sheet(folder: Path) -> tuple[Path, ET.ElementTree[ET.Element]] | None:
    """Read a film's sheet, when it names the film.

    Args:
        folder: The film's folder.

    Returns:
        The sheet's path and its tree; ``None`` for no film's sheet, one unread or untitled.
    """
    nfo = movie_nfo_of(folder, PATTERNS)
    try:
        tree = ET.parse(nfo)
    except (ET.ParseError, OSError):
        return None
    root = tree.getroot()
    titled = (root.findtext("title") or "").strip()
    return (nfo, tree) if root.tag == "movie" and titled else None


def film_year(folder: Path) -> str | None:
    """Read the year a film's sheet says.

    Args:
        folder: The film's folder.

    Returns:
        It, empty when the sheet names the film and says no year; ``None`` without a readable, titled sheet.
    """
    read = _titled_sheet(folder)
    return None if read is None else (read[1].getroot().findtext("year") or "").strip()


def lacks_only_its_year(folder: Path) -> bool:
    """Say whether a film's sheet lacks nothing but its year.

    Args:
        folder: The film's folder.

    Returns:
        ``True`` when typing the year completes the sheet.
    """
    return film_year(folder) == ""


def dated_name(folder: Path, year: int, instead_of: frozenset[int]) -> str:
    """Name a film's folder by its right year, when it carries one that was typed wrong.

    Args:
        folder: The film's folder.
        year: The year.
        instead_of: The years typed before it.

    Returns:
        The folder's name, its year replaced; its own when it carries none of those.
    """
    wrong = next((f" ({one})" for one in sorted(instead_of) if folder.name.endswith(f" ({one})")), None)
    return folder.name if wrong is None else f"{folder.name.removesuffix(wrong)} ({year})"


def date_film(folder: Path, year: int, *, instead_of: frozenset[int] = frozenset()) -> bool:
    """Write a film's year into its sheet, when the sheet says none or one typed before; the rest is kept.

    Args:
        folder: The film's folder.
        year: The year.
        instead_of: The years typed before it, which it replaces: any other is a source's.

    Returns:
        Whether it was written.

    Raises:
        OSError: The sheet could not be written; the one there is whole.
    """
    read = _titled_sheet(folder)
    if read is None or film_year(folder) not in {"", *map(str, instead_of)}:
        return False
    nfo, tree = read
    root = tree.getroot()
    element = root.find("year")
    if element is None:
        element = ET.SubElement(root, "year")
    element.text = str(year)
    buffer = io.BytesIO()
    tree.write(buffer, encoding="utf-8", xml_declaration=True)
    atomic_write_text(nfo, buffer.getvalue().decode("utf-8"))
    log.info("verify.film_year.written", folder=folder.name, year=year)
    return True
