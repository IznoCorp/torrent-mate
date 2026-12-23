"""Provider-id NFOs for dispatch fixtures (v0 never-lose, wave 3, row 645).

A replace or a merge files only after an identity check (§7): a fixture that supersedes a library folder
gives both sides the same provider id.
"""

from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree as ET


def same_identity(kind: str, *folders: Path, provider_id: str = "4242") -> None:
    """Give every folder the same provider id, so the dispatch identity guard proves them one medium.

    Args:
        kind: ``"movie"`` writes ``<folder name>.nfo`` with a TMDB id; ``"show"`` writes ``tvshow.nfo`` with a
            TVDB id.
        *folders: The staged folder and the library folder (created if absent).
        provider_id: The id both sides carry.
    """
    for folder in folders:
        folder.mkdir(parents=True, exist_ok=True)
        show = kind == "show"
        root = ET.Element("tvshow" if show else "movie")
        ET.SubElement(root, "title").text = folder.name
        uid = ET.SubElement(root, "uniqueid")
        uid.set("type", "tvdb" if show else "tmdb")
        uid.text = provider_id
        nfo = folder / ("tvshow.nfo" if show else f"{folder.name}.nfo")
        ET.ElementTree(root).write(nfo, encoding="utf-8", xml_declaration=True)
