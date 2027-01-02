"""A title and a synopsis as TVDB holds them in one language, nothing overlaid on anything."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


def _words(value: Any) -> str:
    """A field as text, its line ends and edges set aside.

    Args:
        value: The field.

    Returns:
        It, or ``""`` when it holds no text.
    """
    return value.replace("\r\n", "\n").strip() if isinstance(value, str) else ""


@dataclass(frozen=True)
class ProviderText:
    """A title and a synopsis in one language.

    Attributes:
        name: The title; ``""`` when the language holds none.
        overview: The synopsis, likewise.
    """

    name: str = ""
    overview: str = ""

    @classmethod
    def of(cls, raw: Mapping[str, Any]) -> ProviderText:
        """Read a record's two texts.

        Args:
            raw: A record or a translation, unwrapped.

        Returns:
            Them.
        """
        return cls(_words(raw.get("name")), _words(raw.get("overview")))


@dataclass(frozen=True)
class EpisodeText:
    """An episode's texts, and what tells which one it is.

    Attributes:
        episode_id: Its TVDB id; ``""`` when the list gives none.
        season: Its season.
        number: Its number in it.
        text: Its title and synopsis.
    """

    episode_id: str
    season: int
    number: int | None
    text: ProviderText

    @classmethod
    def of(cls, raw: Mapping[str, Any]) -> EpisodeText:
        """Read one entry of an episode list.

        Args:
            raw: The entry, placed in a season.

        Returns:
            It.
        """
        number = raw.get("number")
        return cls(
            str(raw.get("id") or ""),
            int(raw["seasonNumber"]),
            number if isinstance(number, int) else None,
            ProviderText.of(raw),
        )
