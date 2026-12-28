"""The copy a replacement replaces, and the floor it sets on what the replacement may take (row 1012).

A replacement must never land a release worse than the copy in place, nor an identical one: the dispatch
replaces a film folder whatever the quality of what arrives. The replacement's want therefore carries the
held copy's facts, as the library knows them (:class:`HeldCopy`, in the want's criteria), and the engine
refuses every candidate the operator's ranking does not score STRICTLY above that copy
(:func:`above_held`), with a typed cause (``RefusalCause.NOT_BETTER``).

THE COMPARISON IS THE OPERATOR'S RANKING, OVER THE FACTS THE COPY HAS. The held copy is scored like a
release by the criteria of ``ranking.json5`` that read its resolution, its source and its size, each only
when the library knows it. The candidate is scored by the same criteria alone: its seeders, its tracker, a
freeleech bonus say how well it downloads, not how good the film is, and the held copy has none of them.

THE VERY RELEASE THE COPY WAS FILED FROM IS NO BETTER COPY (:attr:`HeldCopy.release`): under another hash on
another tracker it brings the same files and a second seeding obligation, so it is refused whatever is known
of the copy's quality.

A COPY WHOSE RESOLUTION WAS NEVER READ SETS NO FLOOR (:attr:`HeldCopy.known`): its size alone says nothing
of its quality. The confirmation says so and the person confirms knowing it; the profile alone chooses.

WHAT WAS CONFIRMED BOUNDS WHAT FOLLOWS (:func:`takes_place`): under a profile changed since the confirmation, a release
must beat the copy by the general ranking AND as the confirmed profile compares it, and a copy whose resolution or
source is unknown is not replaced at all until someone who may delete from the library confirms again.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

from personalscraper.acquire._dedup import same_release
from personalscraper.acquire.desired import HeldCopy
from personalscraper.acquire.domain import unhashable_token
from personalscraper.acquire.profile_override import ranking_for
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._quality import parse_title_quality
from personalscraper.api.tracker._ranking import RankingBonuses, rank
from personalscraper.core.units import ByteSize

if TYPE_CHECKING:
    from personalscraper.acquire.desired import QualityProfile
    from personalscraper.api.tracker._ranking import RankingConfig

__all__ = [
    "QUALITY_FIELDS",
    "HeldCopy",
    "above_held",
    "compared_fields",
    "is_held_release",
    "resolution_named",
    "serving_trackers",
    "source_named",
    "takes_place",
]

#: The fields of a release a held copy can answer: what its files say of it.
QUALITY_FIELDS: tuple[str, ...] = ("resolution", "source", "size")


def source_named(name: str) -> str | None:
    """The source a held file's name tells, in the word a tracker's release carries.

    Read by the parser every tracker's release is read with, so a held ``BluRay`` and an offered one are
    the same token for the ranking.

    Args:
        name: The file's name, or its path below the media folder.

    Returns:
        The source token, ``None`` when the name tells none (a renamed file).
    """
    return parse_title_quality(name)["source"]


def resolution_named(name: str) -> str | None:
    """The resolution a release's name tells, read by the same parser as its source.

    Args:
        name: The release's name.

    Returns:
        The resolution token (``"1080p"``), ``None`` when the name tells none.
    """
    return parse_title_quality(name)["resolution"]


def compared_fields(held: HeldCopy) -> tuple[str, ...]:
    """The fields a held copy answers, among :data:`QUALITY_FIELDS`.

    Args:
        held: The copy in place.

    Returns:
        The fields whose value the library knows.
    """
    known = {"resolution": held.resolution, "source": held.source, "size": held.size_bytes}
    return tuple(name for name in QUALITY_FIELDS if known[name] is not None)


def is_held_release(release: TrackerResult, held: HeldCopy) -> bool:
    """Whether a tracker's release is the very one the copy in place was filed from, whatever tracker holds it.

    Args:
        release: The release found.
        held: The copy in place.

    Returns:
        ``True`` when it is; ``False`` too when no grab recorded what the copy was filed from.
    """
    return held.release is not None and same_release(release, held.release, held.size_bytes)


def above_held(
    ranked: list[tuple[TrackerResult, int]],
    held: HeldCopy,
    ranking: RankingConfig,
    *,
    media_kind: str | None,
) -> tuple[list[tuple[TrackerResult, int]], int]:
    """Keep the ranked releases the operator's ranking scores strictly above the held copy, never its own release.

    Args:
        ranked: The ranked ``(release, score)`` pairs, best first.
        held: The copy in place.
        ranking: The operator's ranking.
        media_kind: The want's kind, for the per-kind size thresholds.

    Returns:
        ``(kept, refused)``: the pairs kept, in their order and with their own scores, and how many were
        refused. A copy whose facts are unknown refuses its own release alone.
    """
    offered = len(ranked)
    ranked = [pair for pair in ranked if not is_held_release(pair[0], held)]
    if not held.known:
        return ranked, offered - len(ranked)
    fields = compared_fields(held)
    quality = ranking.model_copy(
        update={
            "criteria": [criterion for criterion in ranking.criteria if criterion.field in fields],
            "bonuses": RankingBonuses(freeleech=0, silverleech=0),
            "min_seeders": 0,
        }
    )

    def score(release: TrackerResult) -> int:
        """Score one release by the quality criteria alone.

        Args:
            release: The release, or the held copy as one.

        Returns:
            Its score.
        """
        return rank([release], quality, media_kind=media_kind)[0][1]

    floor = score(
        TrackerResult(
            provider="",
            tracker_id="",
            title="",
            size=ByteSize(held.size_bytes or 0),
            seeders=0,
            leechers=0,
            resolution=held.resolution,
            source=held.source,
        )
    )
    kept = [pair for pair in ranked if score(pair[0]) > floor]
    return kept, offered - len(kept)


def takes_place(
    ranked: list[tuple[TrackerResult, int]],
    held: HeldCopy,
    ranking: RankingConfig,
    profile: QualityProfile,
    *,
    media_kind: str | None,
) -> tuple[list[tuple[TrackerResult, int]], int]:
    """Keep the ranked releases that may take the held copy's place under one effective profile.

    Args:
        ranked: The ranked ``(release, score)`` pairs, best first.
        held: The copy in place.
        ranking: The operator's ranking, no title's preference in it.
        profile: The effective profile of the attempt.
        media_kind: The want's kind, for the per-kind size thresholds.

    Returns:
        ``(kept, refused)``, as :func:`above_held`.
    """
    if profile.confirmed is not None and not held.fully_known:
        # NOTHING SAYS WHAT WOULD BE LOST, and nobody confirmed losing it under this profile.
        return [], len(ranked)
    kept, refused = above_held(ranked, held, ranking_for(ranking, profile.scoring), media_kind=media_kind)
    if profile.confirmed is not None:
        kept, more = above_held(kept, held, ranking_for(ranking, profile.confirmed.scoring), media_kind=media_kind)
        refused += more
    return kept, refused


def serving_trackers(
    survivors: Iterable[TrackerResult],
    held: HeldCopy | None,
    ranking: RankingConfig,
    profile: QualityProfile,
    *,
    exclude_hashes: frozenset[str],
    media_kind: str | None,
) -> frozenset[str]:
    """The trackers that hold a release a want could take, which no other spelling need be sent to.

    A tracker whose every release is the copy in place, no better than it, was tried already or has too
    few seeders holds nothing to take: « Remplacer » never asked it the original title, and said the
    version in place was all there was while a better one stood there under another name.

    Args:
        survivors: The releases the hard filters kept, before the dedup.
        held: The copy in place, ``None`` for a want that replaces nothing.
        ranking: The operator's ranking, no title's preference in it.
        profile: The effective profile of the attempt.
        exclude_hashes: What the want's grab tried already: lower-case hashes, and the tokens of the
            releases that have none (:func:`~personalscraper.acquire.domain.unhashable_token`).
        media_kind: The want's kind, for the per-kind size thresholds.

    Returns:
        Their names.
    """
    untried = [
        one
        for one in survivors
        if one.info_hash or unhashable_token(one.provider, one.tracker_id) not in exclude_hashes
    ]
    scoring = ranking_for(ranking, profile.scoring)
    takeable = rank(untried, scoring, exclude_hashes=exclude_hashes, media_kind=media_kind)
    if held is not None:
        takeable, _refused = takes_place(takeable, held, ranking, profile, media_kind=media_kind)
    return frozenset(one.provider for one, _score in takeable)
