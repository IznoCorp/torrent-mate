"""Why a search refused the releases it found: the cause per profile demand, and the counts (row 857).

A search that finds releases and keeps none must say which demand of the quality
profile refused them, so the operator can change the profile. Each hard filter that
is a profile demand names its :class:`RefusalCause`; a concluded search stores a
:class:`SearchRefusals` on its wanted row (``wanted.last_search_refusals_json``,
migration 042): the raw count the trackers returned, the count per cause, and the
accepted audio the search ran with (the screen's sentence names what the profile
accepts, never guessed by the client).

Row 857 PR 1 counts the language cause alone; the other demands name their cause in
PR 2. Row 970 adds ``title``: a release dropped for naming another film (not a demand of the
profile: the identity of the wanted film). Every cause has its words in the catalogue (a test
walks the enum).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from personalscraper.logger import get_logger

log = get_logger(__name__)


class RefusalCause(StrEnum):
    """Why a release was refused: a demand of the quality profile, or the identity of the wanted film."""

    #: No French audio (or no language the profile accepts): the name carries no accepted
    #: mark, the tracker's label proves none, and the medium is not French-original.
    LANGUAGE = "language"

    #: The release names ANOTHER film: its parsed title is not a known title of the wanted film, or its
    #: year is more than one off (the film-identity filter, ``filter_to_movie``). Counted for films alone.
    TITLE = "title"


@dataclass(frozen=True)
class SearchRefusals:
    """What one concluded search found and why it kept none of it.

    Attributes:
        raw: How many releases the trackers returned for the query that stood, before
            any filter.
        causes: How many of them each profile demand refused. A release refused by a
            filter that names no cause yet is in ``raw`` and in no count.
        accepted_audio: The audio tiers the search accepted (``VF``, ``VOSTFR``,
            ``VO``), as the profile or the overlay held them at the search.
    """

    raw: int
    causes: Mapping[RefusalCause, int] = field(default_factory=dict)
    accepted_audio: tuple[str, ...] = ()

    def to_json(self) -> str:
        """Encode the refusals for ``wanted.last_search_refusals_json``.

        Returns:
            The JSON text: ``{"raw": N, "causes": {"language": n}, "accepted_audio": ["VF"]}``.
        """
        return json.dumps(
            {
                "raw": self.raw,
                "causes": {cause.value: count for cause, count in self.causes.items()},
                "accepted_audio": list(self.accepted_audio),
            }
        )

    @classmethod
    def from_json(cls, blob: str | None) -> SearchRefusals | None:
        """Decode a stored refusal, fail-soft.

        Args:
            blob: The column's text, or ``None``.

        Returns:
            The refusals; ``None`` for no text, or a text that does not decode (logged): a
            corrupt cell must not break the read of the whole follow. A cause this code no
            longer knows is dropped.
        """
        if blob is None:
            return None
        try:
            data = json.loads(blob)
            causes: dict[RefusalCause, int] = {}
            for name, count in dict(data.get("causes") or {}).items():
                if name in RefusalCause._value2member_map_:
                    causes[RefusalCause(name)] = int(count)
            return cls(
                raw=int(data["raw"]),
                causes=causes,
                accepted_audio=tuple(str(tier) for tier in data.get("accepted_audio") or ()),
            )
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            log.warning("acquire.refusals.undecodable", error=str(exc))
            return None


__all__ = ["RefusalCause", "SearchRefusals"]
