"""Ranking models re-export and engine for tracker results.

Implements DESIGN §6.3 / §8.5: the runtime ``rank()`` engine that scores
TrackerResult instances. The Pydantic config models (RankingCriterion,
ThresholdEntry, RankingBonuses, RankingConfig) now live in their config-layer
home ``personalscraper.conf.models._ranking`` (arch-cleanup-2 Phase 2,
Option A) and are re-exported below so runtime callers of
``personalscraper.api.tracker._ranking`` keep working unchanged. ByteSize-aware
threshold parsing lets config authors write ``at: "1GB"`` and get the integer
byte value at validation time.
"""

from collections.abc import Callable, Hashable, Mapping
from typing import Final

from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._language import AudioTier, dub_of_multi, tier_of
from personalscraper.api.tracker._quality import channels_stated, dynamic_range_stated, stereo_3d_stated

# Re-export Ranking* config models from their canonical config-layer home
# (arch-cleanup-2 Phase 2, Option A). Runtime callers of
# personalscraper.api.tracker._ranking keep working unchanged.
from personalscraper.conf.models._ranking import (
    RankingBonuses as RankingBonuses,
)
from personalscraper.conf.models._ranking import (
    RankingConfig as RankingConfig,
)
from personalscraper.conf.models._ranking import (
    RankingCriterion as RankingCriterion,
)
from personalscraper.conf.models._ranking import (
    ThresholdEntry as ThresholdEntry,
)

#: Above how many channels a sound is more than stereo.
_STEREO: Final = 2

#: The criteria whose points place one quality before another, beside the freeleech bonuses: the operator's rulings
#: name the resolution and the language. The others tell two releases apart at one weight, or copies of one release.
_PARTING: Final = frozenset({"resolution", "language"})

#: The criteria a title's own « put first » may part qualities by, beside those: the video is otherwise no quality.
_PREFERABLE: Final = ("source", "codec")

#: Each criterion with its value map casefolded, ``None`` for one of thresholds.
_Criteria = list[tuple[RankingCriterion, dict[str, int] | None]]


def _with_channels(codec: str) -> frozenset[str]:
    """Spell a codec alone and with the channels its name may carry (``ddp``, ``ddp5.1``, ``ddp.7.1``)."""
    return frozenset({codec} | {f"{codec}{mark}{layout}" for mark in ("", " ", ".") for layout in ("5.1", "7.1")})


#: The spellings of one quality, by criterion field: a release token the map does not hold scores as the
#: map's entry for another spelling of the same thing. The ranking map is the operator's; these only say
#: which of its keys a token means (rows 670, 834: ``H.265``, ``WEBDL``, a bare ``WEB``, ``DTS.HD`` and
#: ``DDP5.1`` matched no key and scored 0, so a release was ranked on a part of its name).
_SPELLINGS: dict[str, tuple[frozenset[str], ...]] = {
    "resolution": (
        frozenset({"2160p", "4k", "uhd"}),
        # The standard definitions: a map that scores 480p means them all.
        frozenset({"480p", "480i", "540p", "576p", "576i"}),
    ),
    "codec": (
        frozenset({"hevc"} | {f"{letter}{mark}265" for letter in "xh" for mark in ("", ".", "-", " ")}),
        frozenset({"avc"} | {f"{letter}{mark}264" for letter in "xh" for mark in ("", ".", "-", " ")}),
    ),
    "source": (
        frozenset({"web-dl", "webdl", "web dl", "web.dl", "web"}),
        frozenset({"webrip", "web-rip", "web rip", "web.rip"}),
        # A BDRip is encoded from a BluRay: a BluRay source, never a remux.
        frozenset(
            {"bluray", "blu-ray", "blu ray", "blu.ray", "bdrip"}
            | {f"uhd{first}blu{then}ray" for first in " .-" for then in ("", " ", ".", "-")}
        ),
    ),
    "audio": (
        frozenset({"truehd", "true-hd", "true hd", "true.hd", "mlp fba", "mlp.fba"}),
        # A DTS:X is a DTS-HD that carries objects.
        frozenset(
            {"dts-hd", "dtshd", "dts hd", "dts.hd", "dts-hd ma"} | {f"dts{mark}x" for mark in ("", "-", ":", ".", " ")}
        ),
        frozenset({"eac3", "e-ac3", "e-ac-3", "eac-3", "ddpa", *_with_channels("ddp"), *_with_channels("dd+")}),
        frozenset({"ac3", "ac-3", *_with_channels("dd")}),
    ),
}

#: The audio codecs nearest each one, best first, for a codec the map scores under no spelling: an E-AC3 is an AC3
#: made better, a FLAC is as lossless as a DTS-HD. A map that names four codecs said nothing of the others, and
#: their releases scored 0 as if they had no sound.
_AUDIO_KIN: tuple[tuple[frozenset[str], tuple[str, ...]], ...] = (
    (frozenset({"eac3"}), ("ac3",)),
    (frozenset({"ac3"}), ("eac3",)),
    (frozenset({"atmos"}), ("eac3", "ac3", "truehd")),
    (frozenset({"truehd"}), ("dts-hd",)),
    (frozenset({"dts-hd"}), ("truehd", "dts")),
    (frozenset({"dts"}), ("ac3", "eac3")),
    (frozenset({"flac", "pcm", "lpcm", "alac"}), ("dts-hd", "truehd")),
    (frozenset({"aac", "opus", "vorbis", "mp3", "mp2"}), ("ac3", "eac3")),
)


def _kin_points(token: str, values: dict[str, int]) -> int:
    """Score an audio codec the map does not hold as the nearest one it holds.

    Args:
        token: The release's audio codec, casefolded.
        values: The criterion's map, its keys casefolded.

    Returns:
        The entry of the nearest codec held; 0 when the map holds none near it.
    """
    own = spellings_of("audio", token)
    for codecs, nearest in _AUDIO_KIN:
        if own & codecs:
            held = (values[one] for kin in nearest for one in sorted(spellings_of("audio", kin)) if one in values)
            return next(held, 0)
    return 0


def spellings_of(field: str, token: str) -> frozenset[str]:
    """Every spelling of one quality, the token's own included.

    Args:
        field: The criterion's field.
        token: A release's token, or a ranking map's key.

    Returns:
        The spellings, casefolded.
    """
    folded = token.casefold()
    return next((one for one in _SPELLINGS.get(field, ()) if folded in one), frozenset({folded}))


def categorical_points(field: str, token: str, values: dict[str, int]) -> int:
    """Score one categorical token against a criterion's map, whatever its spelling.

    Args:
        field: The criterion's field.
        token: The release's token, casefolded.
        values: The criterion's map, its keys casefolded.

    Returns:
        The map's entry for the token; else, for a token one of :data:`_SPELLINGS` knows, the best entry
        the map holds for another spelling of it; else, for an audio codec, the entry of the nearest one the
        map holds (:data:`_AUDIO_KIN`); else, for ``VOF``, the right mark of a French film, the map's ``VFF``
        entry; else, for a French-audio language mark the map does not hold (``VF2``, ``VFI``, a bare ``VF``),
        the map's own ``FRENCH`` entry — a fallback, never an override (row 863: such a release scored 0, under
        a VOSTFR one); else 0.
    """
    if token in values:
        return values[token]
    for spellings in _SPELLINGS.get(field, ()):
        held = [values[one] for one in spellings if one in values] if token in spellings else []
        if held:
            return max(held)
    if field == "audio":
        return _kin_points(token, values)
    if field == "language" and token == "vof" and "vff" in values:
        return values["vff"]
    if field == "language" and tier_of(token) is AudioTier.FRENCH:
        return values.get("french", 0)
    return 0


def _multi_scored_as(name: str, values: dict[str, int]) -> str:
    """Name the entry of the language map a MULTI scores as.

    Args:
        name: The release's name, whose best mark is MULTI.
        values: The map, its keys casefolded.

    Returns:
        The better of MULTI and VFF when the name states the dubbing of France, VFQ when it states that of Quebec
        alone and the map holds it, else MULTI.
    """
    dub = dub_of_multi(name)
    if dub == "VFQ":
        return dub if "vfq" in values else "MULTI"
    return dub if values.get(dub.casefold(), 0) > values.get("multi", 0) else "MULTI"


def _sound_place(release: TrackerResult) -> int:
    """Place a release by the channels its name states, its picture and its language being equal.

    The operator's ruling of 2026-12-30 (``docs/reference/rulings/lightest-same-quality-2026-12-30.md``): a 5.1 goes
    before a lighter stereo. A 7.1 is no better than a 5.1. A name that states no channels is taken for neither: it
    waits behind a stated 5.1, and goes before a stated stereo.

    Args:
        release: The release.

    Returns:
        0 for more than two channels, 1 when none is stated, 2 for a stereo or a mono.
    """
    channels = channels_stated(release.title)
    if channels is None:
        return 1
    return 0 if channels > _STEREO else 2


def _criteria(ranking: RankingConfig) -> _Criteria:
    """Read a ranking's criteria, each categorical map casefolded once.

    A release token carries the title's own casing (``dts-hd`` / ``TRUEHD`` / ``X265``), while only ``language`` is
    normalized at parse time — so a case-sensitive lookup silently scored 0 for a differently-cased token (e.g. a
    ``dts-hd`` release under an ``audio: {"DTS-HD": …}`` criterion). Matching on the casefolded key makes the score
    depend on the token's meaning, not its capitalization.
    """
    return [
        (c, {k.casefold(): val for k, val in c.values.items()} if c.values is not None else None)
        for c in ranking.criteria
    ]


def _points(
    release: TrackerResult,
    criterion: RankingCriterion,
    values: dict[str, int] | None,
    language_of: Callable[[TrackerResult], str | None] | None,
) -> int:
    """Score one release by one criterion, its weight counted; 0 when the release says nothing of it."""
    field = criterion.field
    v = language_of(release) if field == "language" and language_of is not None else getattr(release, field, None)
    if v is None:
        return 0
    if field == "language" and v == "MULTI" and values is not None:
        # « MULTI.VFQ » scored as any MULTI, though the operator sets the dubbing of France above that of Quebec.
        # One that holds France's keeps the better of its two marks: a MULTI that says nothing never goes before
        # it. The track one acquisition prefers comes in lower case (``language_scored``) and is left as it is.
        v = _multi_scored_as(release.title, values)
    pts = 0
    if values is not None:
        pts = categorical_points(field, str(v).casefold(), values)
    elif criterion.thresholds:
        numeric = int(v)
        if criterion.prefer == "lower":
            applicable = [t for t in criterion.thresholds if numeric <= t.at]
        else:
            applicable = [t for t in criterion.thresholds if numeric >= t.at]
        pts = max((t.score for t in applicable), default=0)
    return int(pts * criterion.weight)


def _puts_first(release: TrackerResult, field: str, preferred: Mapping[str, str]) -> bool:
    """Tell whether a release states what one title puts first for *field*."""
    value, token = preferred.get(field), getattr(release, field)
    return value is not None and token is not None and token.casefold() in spellings_of(field, value)


def _picture(
    release: TrackerResult,
    criteria: _Criteria,
    language_of: Callable[[TrackerResult], str | None],
    preferred: Mapping[str, str],
) -> tuple[Hashable, ...]:
    """Name what parts one release's quality from another's, its sound apart.

    Its resolution and its language, as the operator ruled; never its video codec, its container nor its source. A high
    dynamic range and a 3D are what a person calls another quality, and stand apart.

    TWO MARKS HIS RANKING SCORES ALIKE ARE ONE LANGUAGE (« MULTi.VFF » and « MULTi.VFi »), of one audio tier: a
    subtitled release is never a French one, whatever they score.

    Args:
        release: The release.
        criteria: The ranking's criteria (:func:`_criteria`).
        language_of: Names the language it scores as.
        preferred: What one title puts first, by criterion.

    Returns:
        A hashable name.
    """
    token = release.resolution
    language = language_of(release)
    return (
        None if token is None else spellings_of("resolution", token),
        dynamic_range_stated(release.title),
        stereo_3d_stated(release.title),
        tier_of(language),
        sum(_points(release, c, values, language_of) for c, values in criteria if c.field == "language"),
        *(_puts_first(release, field, preferred) for field in _PREFERABLE),
    )


def quality_of(
    release: TrackerResult,
    ranking: RankingConfig,
    language_of: Callable[[TrackerResult], str | None] | None = None,
    preferred: Mapping[str, str] | None = None,
) -> tuple[Hashable, ...]:
    """Name the quality of a release for the profile: its resolution, its language and its channels.

    Two releases that share it are the same quality: only their weight, their tracker and what they cost in ratio
    tell them apart.

    Args:
        release: The release.
        ranking: The ranking, which says which language marks are one.
        language_of: Names the language it scores as, as :func:`rank` takes it.
        preferred: What one title puts first, as :func:`rank` takes it.

    Returns:
        A hashable name.
    """
    said = language_of or (lambda result: result.language)
    return (*_picture(release, _criteria(ranking), said, preferred or {}), _sound_place(release))


def _lightest_first(
    scored: list[tuple[TrackerResult, int]],
    picture_of: Callable[[TrackerResult], tuple[Hashable, ...]],
    parting_points: Callable[[TrackerResult], int],
    cost_apart: bool,
) -> list[tuple[TrackerResult, int]]:
    """Put the lightest release of each quality first, the qualities in the places their points give them.

    The operator's rulings of 2026-12-30 and 2027-01-01 (``docs/reference/rulings/``). A quality is a resolution, a
    language, a freeleech state (a free one costs no ratio) and a sound. The releases of one resolution, language and
    freeleech state stand together. Among them :func:`_sound_place` decides first, then the weight, then the ranking:
    neither the video codec, the container, the source nor the audio codec tells two of them apart.

    The groups go by the points of what parts them alone, so no codec, source or swarm of one release places its
    group; two groups of equal points (an HDR and an SDR) go by the place of the release each puts forward.

    Args:
        scored: The releases and their scores, best first.
        picture_of: :func:`_picture` of a release.
        parting_points: The points of the resolution, the language, what the title puts first and the bonuses.
        cost_apart: Whether the freeleech state parts no two releases: cost is ordered after (:func:`rank`).

    Returns:
        The same pairs, reordered.
    """
    groups: dict[object, list[tuple[tuple[int, bool, int, int], tuple[TrackerResult, int]]]] = {}
    for place, (release, score) in enumerate(scored):
        leech = () if cost_apart else (release.is_freeleech, release.is_silverleech)
        size = release.size.bytes
        key = (
            _sound_place(release),
            # A size the tracker does not state is never a light one.
            size <= 0,
            size,
            # At one weight the ranking decides, its seeders and its tracker counted: their place says it.
            place,
        )
        groups.setdefault((*picture_of(release), *leech), []).append((key, (release, score)))

    ordered_groups = [sorted(one, key=lambda keyed: keyed[0]) for one in groups.values()]
    ordered_groups.sort(key=lambda one: (-parting_points(one[0][1][0]), one[0][0][-1]))
    ordered = [pair for one in ordered_groups for _key, pair in one]
    # A 5.1 BEFORE A STEREO OF THE SAME RESOLUTION AND LANGUAGE, whatever parted them: a freeleech bonus put a free
    # stereo ahead of a counted 5.1. The places of each picture stay where they are, so no other order moves.
    places: dict[object, list[int]] = {}
    for place, (release, _score) in enumerate(ordered):
        places.setdefault(picture_of(release), []).append(place)
    sounded = list(ordered)
    for slots in places.values():
        for place, pair in zip(
            slots, sorted((ordered[at] for at in slots), key=lambda p: _sound_place(p[0])), strict=True
        ):
            sounded[place] = pair
    return sounded


def rank(
    results: list[TrackerResult],
    ranking: RankingConfig,
    *,
    exclude_hashes: frozenset[str] = frozenset(),
    language_of: Callable[[TrackerResult], str | None] | None = None,
    cost_apart: bool = False,
    preferred: Mapping[str, str] | None = None,
) -> list[tuple[TrackerResult, int]]:
    """Score tracker results, apply bonuses, drop sub-min-seeders, put the best first, the lightest of its quality.

    For each result:
      - Skip if ``seeders < ranking.min_seeders``.
      - For each criterion, look up the field on the result. If ``values``
        is set (categorical), score = values.get(str(value), 0). Otherwise
        if ``thresholds`` is set (numeric):
          - ``prefer = "higher"`` (default and ``None``): score = highest
            ``score`` of any threshold whose ``at`` is ≤ the numeric value.
          - ``prefer = "lower"``: score = highest ``score`` of any threshold
            whose ``at`` is ≥ the numeric value.
      - Multiply by ``weight`` and add to total.
      - Add ``bonuses.freeleech`` / ``bonuses.silverleech`` if applicable.

    A MULTI whose name states which French it holds scores by it (:func:`_multi_scored_as`).

    THE SIZE GIVES NO POINT. The qualities are in the order of the points of their resolution, their language and
    the bonuses, a tie broken by the score, then the seeders, the name and the tracker, never by the input order;
    inside one, the lightest comes first (:func:`_lightest_first`), so a release may stand before one that scores more.

    Args:
        results: Tracker results to score.
        ranking: Ranking configuration.
        exclude_hashes: Lowercase info-hashes to drop before scoring — releases
            already grabbed-and-failed for this item (reswitch #342). Empty by
            default, so the ordinary grab is unchanged.
        language_of: Names the language each release scores as, a token of the ``language`` criterion's
            map: for one whose NAME carries no mark, from what else tells it (its tracker's label, the
            medium's original language, row 863); for one that carries several, the one to score.
            ``None`` (default) scores the release's own ``language``, and 0 when it has none.
        cost_apart: Rank by quality and weight alone, the freeleech state giving no point and parting no two
            releases: for a pick that orders cost after (``acquire/cost_order.py``).
        preferred: What one title puts first, by criterion (``ProfileOverride.prefers``): a source or a codec it
            names stands before the others, which the ruling otherwise joins.

    Returns:
        The (result, score) pairs, the one to take first.
    """

    def bonus_of(release: TrackerResult) -> int:
        """The freeleech and silverleech points of a release."""
        free = ranking.bonuses.freeleech if release.is_freeleech else 0
        return free + (ranking.bonuses.silverleech if release.is_silverleech else 0)

    criteria = _criteria(ranking)
    said = language_of or (lambda result: result.language)
    first = preferred or {}
    scored: list[tuple[TrackerResult, int]] = []
    for r in results:
        if r.seeders < ranking.min_seeders:
            continue
        # reswitch #342: never re-pick a release already grabbed-and-failed for
        # this item (dead swarm / broken). The exclusion set is lowercase hex;
        # compare case-insensitively so a differently-cased hash still matches.
        if r.info_hash is not None and r.info_hash.lower() in exclude_hashes:
            continue
        total = sum(_points(r, c, values, language_of) for c, values in criteria)
        if not cost_apart:
            total += bonus_of(r)
        scored.append((r, total))
    # Row 670: at an equal score the trackers' answering order decided, and the search and the grab, each
    # searching again, could pick two releases. A tie is broken by the swarm, then by the name: the same
    # set always ranks the same way.
    scored.sort(key=lambda x: (-x[1], -x[0].seeders, x[0].title, x[0].provider))

    def parting_points(release: TrackerResult) -> int:
        """The part of a release's score that places its quality among the others."""
        points = sum(
            _points(release, c, values, language_of)
            for c, values in criteria
            if c.field in _PARTING or (c.field in _PREFERABLE and _puts_first(release, c.field, first))
        )
        return points if cost_apart else points + bonus_of(release)

    return _lightest_first(scored, lambda r: _picture(r, criteria, said, first), parting_points, cost_apart)
