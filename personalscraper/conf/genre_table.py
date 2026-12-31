"""The table of the TVDB genres, read once and the same by the loader and by the settings screen.

``config.example/`` seeded every installation with a table whose ids were not TVDB's: 3 is Reality, 10 Fantasy and 11
Family. Nothing read it then; applied as it stands, every fantasy series would be a TV program. It is renumbered where
the file is read, so what the screen shows is what applies, and a save writes the right table to the file.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

#: The TVDB genres that name a category, by the key a file gives them. Their order settles a series holding several.
SHIPPED_TVDB_TABLE: Final[dict[str, str]] = {
    "27": "tv_shows_animation",  # Anime
    "17": "tv_shows_animation",  # Animation
    "13": "tv_shows_documentary",  # Documentary
    "3": "tv_programs",  # Reality
    "4": "tv_programs",  # News
    "8": "tv_programs",  # Game Show
    "23": "tv_programs",  # Talk Show
    "36": "tv_programs",  # Awards Show
}

#: What the seeded table gave three ids, meaning Documentary, Talk and News.
_WRONG: Final[dict[str, str]] = {"3": "tv_shows_documentary", "10": "tv_programs", "11": "tv_programs"}
#: The genres the seeded table held under their right id: one that is gone was taken out by a person.
_RIGHT_ALREADY: Final = frozenset({"27", "17", "8"})


def _is_misnumbered(table: Mapping[str, Any]) -> bool:
    """Whether a table is the seeded one, a person having changed one of its lines or not.

    Args:
        table: The table.

    Returns:
        ``True`` when two of the three wrong lines are there. Fantasy and Family alone tell it only where Documentary
        has no line: beside one, a person chose them.
    """
    held = {genre for genre, category in _WRONG.items() if table.get(genre) == category}
    return len(held) >= 2 and ("3" in held or "13" not in table)


def renumbered(values: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Read a file's TVDB table under TVDB's own ids.

    Args:
        values: What the file holds, by top-level key; left as it is.

    Returns:
        The values, the seeded table replaced by the right one with every line a person changed, and whether it was.
    """
    mapping = values.get("genre_mapping")
    table = mapping.get("tvdb") if isinstance(mapping, Mapping) else None
    if not isinstance(mapping, Mapping) or not isinstance(table, Mapping) or not _is_misnumbered(table):
        return values, False
    kept = {genre: category for genre, category in table.items() if _WRONG.get(genre) != category}
    right = {
        genre: kept.get(genre, category)
        for genre, category in SHIPPED_TVDB_TABLE.items()
        if genre in kept or genre not in _RIGHT_ALREADY
    }
    return {**values, "genre_mapping": {**mapping, "tvdb": {**right, **kept}}}, True
