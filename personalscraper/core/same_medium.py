"""Whether two records name one medium: by its identity, never by a title alone.

A medium is its provider ids and its kind. The rule, in this order:

1. Two records naming a common provider are one medium or two by that alone, whatever their titles: one only when
   every provider both name gives the same id.
2. Naming no common provider, they may be taken for one only when their kind, their year and a title (the title or
   the original one) agree, AND nothing else held agrees as well (:func:`the_same`). The years must be EQUAL: two
   catalogues may date one premiere on either side of a new year, but a remake may also follow its original by one
   year, so a one-year gap is never a yes (nor a no: it stays unknown).
3. Anything else is not known, which is never a yes: nothing is merged, replaced, deleted, moved or refused on it.

Recognising a medium from a raw name (a release, a folder, a typed search) and ranking names are not this: there
the title is all there is, and the year, the kind and a score decide.

Import direction: stdlib and ``core/`` only.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from personalscraper.core.letters import title_letters

__all__ = ["Medium", "Sameness", "compare", "may_be_same", "the_same"]


class Sameness(StrEnum):
    """What two records are to each other."""

    #: A provider both name gives them one id, and none gives them two.
    SAME = "same"
    #: Another kind, another id at a provider both name, or years more than one apart.
    OTHER = "other"
    #: No provider in common; the kind, the year and a title agree. One medium only if alone to be so.
    ALIKE = "alike"
    #: Nothing tells.
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Medium:
    """What a record says of the medium it names.

    Attributes:
        kind: ``"movie"`` or ``"show"``, ``None`` when the record does not say.
        ids: Its provider ids, spelled ``"<provider>:<id>"`` (:func:`~personalscraper.core.identity.keys_of`).
        titles: Its titles, the original one among them; empty and ``None`` ones count for nothing.
        year: Its release or first-air year, ``None`` when not known.
    """

    kind: str | None
    ids: frozenset[str] = frozenset()
    titles: tuple[str | None, ...] = ()
    year: int | None = None

    @property
    def names(self) -> frozenset[str]:
        """Its titles as they compare: letters and digits alone."""
        return frozenset(key for title in self.titles if title and (key := title_letters(title)))

    def _by_provider(self) -> dict[str, str]:
        """Its ids by provider."""
        return dict(key.split(":", 1) for key in self.ids)


def compare(one: Medium, other: Medium) -> Sameness:
    """Tell what two records are to each other.

    Args:
        one: A record.
        other: Another.

    Returns:
        The verdict, by the rule this module states.
    """
    if one.kind is not None and other.kind is not None and one.kind != other.kind:
        return Sameness.OTHER
    ours, theirs = one._by_provider(), other._by_provider()
    shared = ours.keys() & theirs.keys()
    if shared:
        return Sameness.SAME if all(ours[provider] == theirs[provider] for provider in shared) else Sameness.OTHER
    if one.year is None or other.year is None:
        return Sameness.UNKNOWN
    if abs(one.year - other.year) > 1:
        return Sameness.OTHER
    agree = one.year == other.year and one.kind is not None and other.kind is not None and one.names & other.names
    return Sameness.ALIKE if agree else Sameness.UNKNOWN


def may_be_same(one: Medium, other: Medium) -> bool:
    """Whether a doubt is allowed: they bear one name and nothing says they are two.

    For what errs towards leaving (« it may be held », never « it is held »).

    Args:
        one: A record.
        other: Another.

    Returns:
        ``True`` when they are the same, or may be.
    """
    verdict = compare(one, other)
    return verdict is Sameness.SAME or (verdict is not Sameness.OTHER and bool(one.names & other.names))


def the_same[T](wanted: Medium, candidates: Iterable[tuple[T, Medium]]) -> list[T]:
    """Find the candidates that are the medium wanted.

    Args:
        wanted: The medium looked for.
        candidates: Each candidate with what it says of its medium.

    Returns:
        Those an id proves (several rows may record one medium); without any, the one candidate that is alike, when
        it is the only one; else none. The caller answers for the other side: that no second record asks for the
        same candidate.
    """
    judged = [(item, compare(wanted, medium)) for item, medium in candidates]
    proven = [item for item, verdict in judged if verdict is Sameness.SAME]
    if proven:
        return proven
    alike = [item for item, verdict in judged if verdict is Sameness.ALIKE]
    return alike if len(alike) == 1 else []
