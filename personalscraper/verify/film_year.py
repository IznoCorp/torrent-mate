"""The year of a staged film's sheet: whether it is all the sheet lacks, and writing it."""

from __future__ import annotations

import io
import xml.etree.ElementTree as ET
from pathlib import Path

from personalscraper.io_utils import atomic_write_text
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import PATTERNS
from personalscraper.verify.checks.nfo import movie_nfo_of

__all__ = ["date_film", "lacks_only_its_year"]

log = get_logger("verify.film_year")


def _undated_sheet(folder: Path) -> tuple[Path, ET.ElementTree[ET.Element]] | None:
    """Read a film's sheet, when it names the film and gives it no year.

    Args:
        folder: The film's folder.

    Returns:
        The sheet's path and its tree; ``None`` for no film's sheet, one unread, untitled or dated.
    """
    nfo = movie_nfo_of(folder, PATTERNS)
    try:
        tree = ET.parse(nfo)
    except (ET.ParseError, OSError):
        return None
    root = tree.getroot()
    titled = (root.findtext("title") or "").strip()
    dated = (root.findtext("year") or "").strip()
    return (nfo, tree) if root.tag == "movie" and titled and not dated else None


def lacks_only_its_year(folder: Path) -> bool:
    """Say whether a film's sheet lacks nothing but its year.

    Args:
        folder: The film's folder.

    Returns:
        ``True`` when typing the year completes the sheet.
    """
    return _undated_sheet(folder) is not None


def date_film(folder: Path, year: int) -> bool:
    """Write a film's year into its sheet, when the sheet says none; the rest of the sheet is kept.

    Args:
        folder: The film's folder.
        year: The year.

    Returns:
        Whether it was written.

    Raises:
        OSError: The sheet could not be written; the one there is whole.
    """
    read = _undated_sheet(folder)
    if read is None:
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
