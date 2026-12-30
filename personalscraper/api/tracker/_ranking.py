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

from collections.abc import Callable

from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._language import AudioTier, dub_of_multi, tier_of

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
from personalscraper.core.units import ByteSize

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
        frozenset({"dts-hd", "dtshd", "dts hd", "dts.hd", "dts-hd ma"}),
        frozenset({"ddp", "dd+", "eac3", "e-ac3", "e-ac-3", "ddp5.1", "ddp 5.1", "ddp.5.1", "dd+5.1", "ddp7.1"}),
        frozenset({"ac3", "dd", "dd5.1", "dd 5.1", "dd.5.1"}),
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


def rank(
    results: list[TrackerResult],
    ranking: RankingConfig,
    *,
    exclude_hashes: frozenset[str] = frozenset(),
    media_kind: str | None = None,
    language_of: Callable[[TrackerResult], str | None] | None = None,
) -> list[tuple[TrackerResult, int]]:
    """Score tracker results, apply bonuses, drop sub-min-seeders, sort desc.

    For each result:
      - Skip if ``seeders < ranking.min_seeders``.
      - For each criterion, look up the field on the result. If ``values``
        is set (categorical), score = values.get(str(value), 0). Otherwise
        if ``thresholds`` is set (numeric):
          - ``prefer = "higher"`` (default and ``None``): score = highest
            ``score`` of any threshold whose ``at`` is ≤ the numeric value
            (i.e. higher-is-better — bigger torrents score more).
          - ``prefer = "lower"``: score = highest ``score`` of any threshold
            whose ``at`` is ≥ the numeric value (i.e. lower-is-better — for
            criteria like episode-size where smaller is preferable).
        ByteSize values use ``.bytes``; other numerics are coerced via ``int()``.
      - Multiply by ``weight`` and add to total.
      - Add ``bonuses.freeleech`` / ``bonuses.silverleech`` if applicable.

    A MULTI whose name states which French it holds scores by it (:func:`_multi_scored_as`).

    When ``media_kind`` is set and ``ranking.size_thresholds_by_type`` has a
    non-empty entry for that kind, the ``size`` criterion uses those per-type
    thresholds instead of its own ``thresholds`` (the criterion's ``prefer``
    still applies).  When ``media_kind`` is ``None`` (default) or the kind has
    no by-type entry, the criterion's own thresholds are used — byte-identical
    to the current behaviour.

    Returns a list of ``(result, score)`` sorted by score descending; a tie is
    broken by the seeders, then the name, then the tracker, never by the input order.

    Args:
        results: Tracker results to score.
        ranking: Ranking configuration.
        exclude_hashes: Lowercase info-hashes to drop before scoring — releases
            already grabbed-and-failed for this item (reswitch #342). Empty by
            default, so the ordinary grab is unchanged.
        media_kind: The wanted item's kind (``"movie"`` or ``"episode"``) when
            the grab context knows it, so per-type size thresholds can be applied.
            ``None`` (default) keeps the current byte-identical behaviour.
        language_of: Names the language each release scores as, a token of the ``language`` criterion's
            map: for one whose NAME carries no mark, from what else tells it (its tracker's label, the
            medium's original language, row 863); for one that carries several, the one to score.
            ``None`` (default) scores the release's own ``language``, and 0 when it has none.

    Returns:
        Sorted list of (result, score) pairs, highest score first.
    """
    # Pre-casefold each categorical criterion's value map ONCE. A release token
    # carries the title's own casing (``dts-hd`` / ``TRUEHD`` / ``X265``), while
    # only ``language`` is normalized at parse time — so a case-sensitive lookup
    # silently scored 0 for a differently-cased token (e.g. a ``dts-hd`` release
    # under an ``audio: {"DTS-HD": …}`` criterion). Matching on the casefolded key
    # makes the score depend on the token's meaning, not its capitalization.
    cf_values: list[dict[str, int] | None] = [
        {k.casefold(): val for k, val in c.values.items()} if c.values is not None else None for c in ranking.criteria
    ]
    scored: list[tuple[TrackerResult, int]] = []
    for r in results:
        if r.seeders < ranking.min_seeders:
            continue
        # reswitch #342: never re-pick a release already grabbed-and-failed for
        # this item (dead swarm / broken). The exclusion set is lowercase hex;
        # compare case-insensitively so a differently-cased hash still matches.
        if r.info_hash is not None and r.info_hash.lower() in exclude_hashes:
            continue
        total = 0
        for c, cf in zip(ranking.criteria, cf_values, strict=True):
            v = language_of(r) if c.field == "language" and language_of is not None else getattr(r, c.field, None)
            if v is None:
                continue
            if c.field == "language" and v == "MULTI" and cf is not None:
                # « MULTI.VFQ » scored as any MULTI, though the operator sets the dubbing of France above that of
                # Quebec. One that holds France's keeps the better of its two marks: a MULTI that says nothing
                # never goes before it. The track one acquisition prefers comes in lower case
                # (``language_scored``) and is left as it is.
                v = _multi_scored_as(r.title, cf)
            pts = 0
            if cf is not None:
                pts = categorical_points(c.field, str(v).casefold(), cf)
            elif c.thresholds:
                # Per-media-type size thresholds override the generic size
                # criterion's thresholds when the grab context knows the wanted
                # kind (#376). The criterion's ``prefer`` still applies.
                thresholds = c.thresholds
                if c.field == "size" and media_kind is not None and ranking.size_thresholds_by_type is not None:
                    by_type = ranking.size_thresholds_by_type.get(media_kind)
                    if by_type:
                        thresholds = by_type
                numeric = v.bytes if isinstance(v, ByteSize) else int(v)
                if c.prefer == "lower":
                    applicable = [t for t in thresholds if numeric <= t.at]
                else:
                    applicable = [t for t in thresholds if numeric >= t.at]
                pts = max((t.score for t in applicable), default=0)
            total += int(pts * c.weight)
        if r.is_freeleech:
            total += ranking.bonuses.freeleech
        if r.is_silverleech:
            total += ranking.bonuses.silverleech
        scored.append((r, total))
    # Row 670: at an equal score the trackers' answering order decided, and the search and the grab, each
    # searching again, could pick two releases. A tie is broken by the swarm, then by the name: the same
    # set always ranks the same way.
    scored.sort(key=lambda x: (-x[1], -x[0].seeders, x[0].title, x[0].provider))
    return scored
