"""What one acquisition's override does to a search: which releases it refuses, what it puts first.

The override (:class:`~personalscraper.acquire.desired.ProfileOverride`) is part of the effective
:class:`~personalscraper.acquire.desired.QualityProfile`, so the search, the automatic grab, a person's pick, the
``grab --dry-run`` preview and a replacement's floor all read the one profile.

THE RANKING KEEPS ONE FORMULA (``rank()``). A preference edits the operator's ranking for this title alone: the value
preferred scores twice the criterion's best points, under the criterion's own weight. The other values, the other
criteria, the bonuses and the seeders minimum are his, so a later edit of his ranking reaches this title too. A
criterion his ranking does not score at all is scored for this title, the value preferred alone.

A RESTRICTION KEEPS WHAT A RELEASE STATES: a release whose name does not tell its source or its codec is refused by an
acquisition that keeps to one, since nothing says it is that one. The general profile refuses only what a name states
otherwise, and a list that names every value offered refuses nothing. A track is read from EVERY mark of the name:
« MULTi.VFF » is several tracks and the dubbing of France. A MULTi alone is French audio, and no proof of which.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from personalscraper.acquire.desired import OVERRIDE_CODECS, OVERRIDE_SOURCES, ProfileOverride
from personalscraper.acquire.refusals import RefusalCause
from personalscraper.api.tracker._language import FRENCH_MARKS, AudioTier, language_marks, tier_of
from personalscraper.api.tracker._ranking import RankingCriterion, categorical_points, spellings_of

if TYPE_CHECKING:
    from collections.abc import Iterable

    from personalscraper.api.tracker._base import TrackerResult
    from personalscraper.api.tracker._ranking import RankingConfig

__all__ = ["language_scored", "ranking_for", "refused_by_override"]

#: The language marks that say each French track (:data:`~personalscraper.acquire.desired.OVERRIDE_TRACKS`). VF2
#: carries both dubbings; TRUEFRENCH and VOF are the French of France.
_TRACK_MARKS: Final[dict[str, frozenset[str]]] = {
    "MULTI": frozenset({"multi"}),
    "VFF": frozenset({"vff", "truefrench", "vof", "vf2"}),
    "VFQ": frozenset({"vfq", "vf2"}),
    "VF": frozenset({"french", "vf", "vfi"}),
}

#: The best points of a criterion the operator's ranking does not score, for the title that prefers one of its values.
_UNSCORED_BEST: Final = 10


def _marks(field: str, value: str) -> frozenset[str]:
    """The tokens a release carries for one value of an override.

    Args:
        field: The ranking criterion's field.
        value: The override's value.

    Returns:
        The tokens, casefolded.
    """
    return _TRACK_MARKS[value] if field == "language" else spellings_of(field, value)


def _states(field: str, token: str | None, kept: Iterable[str]) -> bool:
    """Whether a release's token is one of the values an acquisition keeps to.

    Args:
        field: The ranking criterion's field.
        token: The release's token, ``None`` when its name tells none.
        kept: The values kept.

    Returns:
        ``True`` when it is.
    """
    return token is not None and any(token.casefold() in _marks(field, value) for value in kept)


def _states_track(release: TrackerResult, language: str | None, kept: Iterable[str]) -> bool:
    """Whether a release states one of the French tracks an acquisition keeps to.

    Args:
        release: The release.
        language: The audio it was read to have when its name carries no mark.
        kept: The tracks kept.

    Returns:
        ``True`` when one of its marks says so.
    """
    marks = language_marks(release.title) or {language}
    return any(_states("language", mark, kept) for mark in marks)


def language_scored(release: TrackerResult, override: ProfileOverride, language: str | None) -> str | None:
    """The language mark a release scores by for one acquisition.

    Args:
        release: The release.
        override: The acquisition's override.
        language: Its best mark, or the audio it was read to have when its name carries none.

    Returns:
        The track the acquisition prefers when the release states it, whatever its other marks; else *language*.
    """
    first = override.prefers.get("language")
    if first is None or tier_of(language) is not AudioTier.FRENCH or not _states_track(release, language, (first,)):
        return language
    return min(_TRACK_MARKS[first])


def _keeps_some(kept: frozenset[str], offered: tuple[str, ...]) -> bool:
    """Whether a list restricts anything: none named, or all of them, refuses nothing.

    Args:
        kept: The values kept.
        offered: Every value that may be.

    Returns:
        ``True`` when a release may be refused by it.
    """
    return bool(kept) and not kept >= frozenset(offered)


def refused_by_override(release: TrackerResult, override: ProfileOverride, language: str | None) -> RefusalCause | None:
    """Name what an acquisition's own override refuses a release for.

    Args:
        release: The release, which the profile's other filters kept.
        override: The acquisition's override.
        language: The release's best language mark, or the audio it was read to have when its name carries none.

    Returns:
        :attr:`RefusalCause.SOURCE`, :attr:`RefusalCause.CODEC` or :attr:`RefusalCause.TRACK`; ``None`` when the
        override keeps it. A release that is not French audio (the VOSTFR exception let it in) has no French track
        to be measured by.
    """
    unsaid = override.inherited
    if _keeps_some(override.sources, OVERRIDE_SOURCES) and not (release.source is None and "sources" in unsaid):
        if not _states("source", release.source, override.sources):
            return RefusalCause.SOURCE
    if _keeps_some(override.codecs, OVERRIDE_CODECS) and not (release.codec is None and "codecs" in unsaid):
        if not _states("codec", release.codec, override.codecs):
            return RefusalCause.CODEC
    if (
        override.tracks
        and tier_of(language) is AudioTier.FRENCH
        and not _states_track(release, language, override.tracks)
    ):
        return RefusalCause.TRACK
    return None


def _preferring(criterion: RankingCriterion, value: str) -> RankingCriterion:
    """One criterion of the ranking, the value preferred put first.

    Args:
        criterion: The operator's criterion.
        value: The value preferred.

    Returns:
        The criterion, every spelling of the value at twice its best points.
    """
    marks = _marks(criterion.field, value)
    points = criterion.values or {}
    best = max(points.values(), default=0)
    lead = 2 * best if best > 0 else _UNSCORED_BEST
    others = {key: score for key, score in points.items() if key.casefold() not in marks}
    if criterion.field == "language" and "french" in marks:
        # A FRENCH MARK THE RANKING DOES NOT NAME scores as its « FRENCH » entry: written here with the points it had,
        # or « VF first » put a VOF and a VF2 first too, through the entry it raises.
        before = {key.casefold(): score for key, score in points.items()}
        unnamed = {mark.casefold() for mark in FRENCH_MARKS} - marks - set(before)
        others |= {mark: categorical_points("language", mark, before) for mark in sorted(unnamed)}
    return criterion.model_copy(update={"values": others | dict.fromkeys(sorted(marks), lead)})


def ranking_for(ranking: RankingConfig, override: ProfileOverride) -> RankingConfig:
    """The operator's ranking as one acquisition reads it.

    Args:
        ranking: The operator's ranking.
        override: The acquisition's override.

    Returns:
        The ranking itself when the acquisition prefers nothing; else a copy where each value preferred leads its
        criterion.
    """
    if not override.prefers:
        return ranking
    criteria = list(ranking.criteria)
    for field, value in override.prefers.items():
        at = next((i for i, one in enumerate(criteria) if one.field == field and one.weight > 0), None)
        if at is None:
            criteria.append(_preferring(RankingCriterion(field=field), value))
        else:
            criteria[at] = _preferring(criteria[at], value)
    return ranking.model_copy(update={"criteria": criteria})
