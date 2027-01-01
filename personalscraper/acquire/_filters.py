"""Hard-filter stage for the grab orchestrator (RP5b).

Eliminatory filters applied BEFORE dedup so a merge never drops the only
profile-passing variant.  Two filters are active at RP5b:

1. **Resolution floor** — drops results below ``profile.min_resolution``.
   None-resolution = FAIL-OPEN (passes) by default: unparseable resolution
   tokens (REMUX, WEB-DL pack) are often the best source and are soft-scored
   by ``rank()`` later.

2. **Audio language** (row 857) — a release without French audio is never
   taken, unless the profile accepts another language. Its audio is read from
   the name's marks after the title (the one parser,
   ``api/tracker/_language.py``), then from the tracker's label (positive
   evidence only), then from the medium's original language for an untagged
   name. The filter is on for every follow: an empty profile falls back to the
   overlay's ``acquire.accepted_audio``. It names its refusal
   (:class:`~personalscraper.acquire.refusals.RefusalCause`), which a search
   counts.

3. **The acquisition's own override** (``acquire/profile_override.py``) — a
   release of a source, a codec or a French track this one acquisition does
   not keep to. Off for every acquisition nobody overrode.

4. **Cost limits** (``acquire/cost_limits.py``) — a release above the size
   ceiling, or not freeleech on a tracker listed freeleech-only, is never
   taken. Last of the chain: a release another filter refuses is counted
   under that filter. Off by default (neither setting is set).

5. **What is no video of the medium** — a disc image or a disc's folders, which
   the pipeline cannot file and Plex cannot play, and a release of the extras
   alone. Off for nobody.

6. **What was recorded in a cinema**, picture or sound, and a film far too small
   for the resolution its name states beside its other releases. Off for nobody.
   Alone, it is told by its length (:func:`undersized`), as an episode or a season's pack is, and kept for a
   person's pick: the search asks it, not this chain.

Import direction: ``acquire/desired.py`` + ``api/tracker/_base.py`` +
``api/tracker/_language.py`` + ``acquire/refusals.py`` +
``acquire/cost_limits.py`` + stdlib.
Never imports sorter, cleaner, or indexer.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from statistics import median
from typing import TYPE_CHECKING, Any, Final, Protocol

from personalscraper.acquire._query import DOLLAR_AS_S, show_year_of
from personalscraper.acquire.cost_limits import NO_ASK_LIMITS, AskLimits
from personalscraper.acquire.desired import QualityProfile, Resolution
from personalscraper.acquire.domain import unhashable_token
from personalscraper.acquire.profile_override import refused_by_override
from personalscraper.acquire.refusals import RefusalCause
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._language import (
    AudioTier,
    label_tier,
    language_marks,
    names_other_languages,
    parse_language,
    tier_of,
)
from personalscraper.api.tracker._quality import after_title, parse_title_quality, stereo_3d_stated
from personalscraper.core.letters import SPELT, without_accents
from personalscraper.core.whole_work import EXTRAS_WORDS, MAKING_OF_WORDS, WITH_EXTRAS_RE
from personalscraper.logger import get_logger
from personalscraper.namesakes import one_year_named

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    from personalscraper.acquire.catalogue import CatalogueEpisode
    from personalscraper.core.identity import MediaRef

log = get_logger("acquire.filters")


def _parse_resolution(token: str | None) -> Resolution | None:
    """Map a raw resolution token to a :class:`Resolution` tier.

    Args:
        token: Raw ``TrackerResult.resolution`` string (e.g. ``"1080p"``,
            ``"4k"``, ``"uhd"``), or ``None``.

    Returns:
        Matching :class:`Resolution` tier, or ``None`` if the input was
        ``None`` (field absent from the tracker title).
        Unrecognised tokens return ``Resolution.UNKNOWN`` via
        :meth:`Resolution.from_token`.
    """
    if token is None:
        return None
    return Resolution.from_token(token)


def _passes_resolution(result: TrackerResult, profile: QualityProfile) -> bool:
    """Return True if *result* meets the profile's resolution floor.

    Args:
        result: Candidate torrent result.
        profile: Active quality profile.

    Returns:
        ``True`` when the result should survive the resolution filter.
    """
    if profile.min_resolution is None:
        # Permissive default: no floor configured — filter is a no-op.
        return True
    parsed = _parse_resolution(result.resolution)
    if parsed is None or parsed is Resolution.UNKNOWN:
        # Field absent (None) or unrecognised token (UNKNOWN): FAIL-OPEN by
        # default; FAIL-CLOSED only when the profile requires a known resolution.
        return not profile.require_known_resolution
    return parsed >= profile.min_resolution


#: Newznab category classes (``id // 1000``) that are positively NOT video.
#: 1=Console, 3=Audio, 4=PC, 7=Books. Every ``wanted.kind`` is video
#: (``movie``/``episode``/``season``), so a result in one of these classes can
#: never satisfy a wanted item — whichever tracker published it.
#:
#: Deliberately a REJECT list, not an accept list: the video classes (2=Movies,
#: 5=TV) are not the only ones a video release may legitimately carry
#: (8=Other/Misc), and an accept list would silently drop them. Only what we
#: positively know is non-video gets dropped. Class 6 (XXX) IS video and so is
#: absent here — it is rejected on its own grounds by
#: :data:`_ADULT_CATEGORY_CLASS`.
_NON_VIDEO_CATEGORY_CLASSES = frozenset({1, 3, 4, 7})

#: Newznab category class 6 = XXX. Adult content is never what a movie/TV wanted
#: item asked for, so it is eliminated outright rather than left to rank badly.
#:
#: Live incident 2026-08-06: the wanted film « The Odyssey » (TMDB 1368337) was
#: satisfied by ``[Cosplayground].The.Odyssey.Part.1.2026…-ONYXA``, published as
#: ``6010``. Its title carries no adult word at all, so only the tracker's own
#: category could stop it — and nothing looked at class 6. The two legitimate
#: class-2 releases scored twice as high but were filtered upstream, leaving the
#: adult one as the sole survivor (``last_search_found=1``) and therefore grabbed.
_ADULT_CATEGORY_CLASS = 6

#: Unambiguous adult-release markers, for the case where a tracker mis-files an
#: adult release under a video class. Every token here is a word a mainstream
#: release title does not carry.
#:
#: A bare ``XXX`` is deliberately ABSENT: « xXx » (2002) and « xXx: Return of
#: Xander Cage » are mainstream films, and the token alone would drop them. XXX
#: only counts when paired with ``PARODY`` — the standard adult-parody tag. The
#: category rule stays the authority; this is defense in depth, not a substitute.
_ADULT_TITLE_RE = re.compile(
    r"\b(PORN|PORNO|HENTAI|SEXTAPE|XXX[.\-_ ]?PARODY|PARODY[.\-_ ]?XXX)\b",
    re.IGNORECASE,
)


def _passes_video_category(result: TrackerResult) -> bool:
    """Return True unless the result's Newznab category is positively non-video.

    The tracker's category is authoritative metadata — unlike a title heuristic,
    it cannot be fooled by an artist prefix or a "Motion Picture" token. It is
    the field that would have caught the Spider-Man soundtrack: the album was
    tagged Audio (``3010`` on c411, ``3000`` elsewhere) while the title guard scored
    96/100 against the wanted film and the resolution filter failed open.

    Provider-agnostic: the rule keys on the Newznab class shared by every
    Torznab indexer, never on which tracker sent the result.

    FAIL-OPEN on anything unparseable — an absent category or a slug-based
    dialect (``"films"``) leaves the result in play. A tracker that publishes no
    category must never have its whole result set silently wiped.

    Args:
        result: Candidate torrent result.

    Returns:
        ``True`` when the result should survive the category filter.
    """
    raw = result.category
    if raw is None:
        return True
    text = raw.strip()
    if not text.isdigit():
        return True
    return int(text) // 1000 not in _NON_VIDEO_CATEGORY_CLASSES


#: A disc image or a disc's folders: no file of it is a video the pipeline files or Plex plays. Read after the
#: medium's title. A « COMPLETE BluRay » is the whole disc only when nothing says it was encoded or remuxed
#: (``Show.S01.COMPLETE.BluRay.x264`` is a season).
_DISC_RE: Final = re.compile(
    r"\b(?:ISO|BDMV|BDISO|VIDEO[-_. ]TS|DVD-?R|DVD-?[59]|BD-?(?:25|50|66|100))\b", re.IGNORECASE
)
_COMPLETE_DISC_RE: Final = re.compile(r"\bCOMPLETE[-_. ](?:UHD[-_. ])?BLU[-_. ]?RAY\b", re.IGNORECASE)
_ENCODED_RE: Final = re.compile(r"\b(?:[xh][-. ]?26[45]|AV1|REMUX|\w*RIP)\b", re.IGNORECASE)

#: A release of the medium's extras, not of the medium: a bonus disc, a sample. The filing reads the same words.
_EXTRAS_RE: Final = re.compile(rf"\b(?:{EXTRAS_WORDS})\b", re.IGNORECASE)
#: A season or an episode, as release names write them.
_SEASON_MARK_RE: Final = re.compile(r"\bS\d{2}(?:E\d{2,4})?\b", re.IGNORECASE)
_MAKING_OF_RE: Final = re.compile(rf"\b{MAKING_OF_WORDS}\b", re.IGNORECASE)


def _is_a_disc(name: str) -> bool:
    """Tell whether a release is a disc image, or a disc's folders.

    Args:
        name: The release's whole name.

    Returns:
        ``True`` for one (``Film.1984.MULTI.UHD.BluRay.ISO``, ``Film.2001.VFF.BDMV``).
    """
    tags = after_title(name)
    if name.lower().endswith(".iso") or _DISC_RE.search(tags):
        return True
    return _COMPLETE_DISC_RE.search(tags) is not None and _ENCODED_RE.search(tags) is None


def _is_only_extras(name: str) -> bool:
    """Tell whether a release holds the medium's extras and not the medium.

    ``Dune.2021.BONUS.VOSTFR`` is the disc's documentaries. ``Your.Name.2016.BONUS.MULTI.VFF`` is the film with
    its extras: extras have one audio track, so several say the film is there.

    Args:
        name: The release's whole name.

    Returns:
        ``True`` when nothing says the medium is with them.
    """
    tags = after_title(name)
    # With nothing that ends the title, the whole name comes back: its first word is the title's (« Extras.INTEGRALE »).
    said = any(found.start() > 0 or tags != name for found in _EXTRAS_RE.finditer(tags))
    if not said or WITH_EXTRAS_RE.search(name):
        return False
    return "MULTI" not in language_marks(name)


def _held_instead_of_the_medium(name: str) -> RefusalCause | None:
    """Say what a release holds in place of a video file of the medium.

    Args:
        name: The release's whole name.

    Returns:
        :attr:`RefusalCause.EXTRAS`, a disc of extras included, or :attr:`RefusalCause.DISC`; ``None`` for a
        release that holds the medium.
    """
    if _is_only_extras(name):
        return RefusalCause.EXTRAS
    return RefusalCause.DISC if _is_a_disc(name) else None


#: What says a release was recorded in a cinema: a camera, a telesync or a telecine, glued or not to what it is written
#: with (``HDTS``, ``HD-TS``, ``HQCAM``, ``TSRip``, ``HDTSRip``), in words no title holds.
_RECORDED_RE: Final = re.compile(
    r"(?<![0-9A-Z])(?:(?:HD|HQ)[-. ]?(?:CAM|TS|TC)(?:[-. ]?RIP)?|(?:CAM|TS|TC)[-. ]?RIP|TELESYNC|TELECINE)(?![0-9A-Z])",
    re.IGNORECASE,
)
#: The same, and the sound taken there (MD), in words a title or a file extension can hold (« Cam », ``.ts``): read in
#: capitals alone.
_RECORDED_CAPITALS_RE: Final = re.compile(r"(?<![0-9A-Za-z])(?:CAM|TS|TC|MD)(?![0-9A-Za-z])")
#: The group that ends a name, a file extension after it (``-GRP``, ``-GRP.mkv``): one word, never the ``DL`` of a
#: ``WEB-DL`` in the middle of the tags.
_GROUP_RE: Final = re.compile(r"-[^-. ]+(?:\.[0-9A-Za-z]{2,4})?$")


def _recorded_in_a_cinema(name: str) -> bool:
    """Tell whether a release is a cinema recording, by its picture or by its sound (MD, a dubbing taken there).

    Args:
        name: The release's whole name.

    Returns:
        ``True`` for one (``Film.2026.TRUEFRENCH.HDTS.1080p``, ``Film.2026.FRENCH.MD.1080p.WEB``).
    """
    tags = after_title(name)
    if tags == name:
        # No year, season nor resolution: the first word is the title's (« CAM »).
        tags = re.sub(r"^[^0-9A-Za-z]*[0-9A-Za-z]+", "", name)
    # An ``MPEG-TS`` is a broadcast's file, and so is the ``.TS`` that ends a name stating its source.
    tags = re.sub(r"(?i)\bMPEG2?[-. ]TS\b", "", tags)
    if parse_title_quality(name)["source"]:
        tags = tags.removesuffix(".TS")
    # Read before the group is cut: the ``TS`` of a final ``HD-TS`` is no group.
    return _RECORDED_RE.search(tags) is not None or _RECORDED_CAPITALS_RE.search(_GROUP_RE.sub("", tags)) is not None


#: Under how many bytes a film of a resolution is suspect: what a quarter of an hour weighs, no whole film.
_SUSPECT_BYTES: Final = {
    Resolution.R720P: 200_000_000,
    Resolution.R1080P: 350_000_000,
    Resolution.R2160P: 700_000_000,
}
#: How many times that weight its other releases have when the film is a long one. A short film's never do.
_TIMES_HEAVIER: Final = 6


def was_tried(release: TrackerResult, exclude_hashes: frozenset[str]) -> bool:
    """Tell whether a former grab of an item took a release.

    Args:
        release: The release.
        exclude_hashes: What those grabs took: hashes, and the tokens of the releases with none, lower-case.

    Returns:
        Whether one did.
    """
    return (release.info_hash or unhashable_token(release.provider, release.tracker_id)).lower() in exclude_hashes


def takeable_films(
    media_kind: str | None, min_seeders: int, exclude_hashes: frozenset[str] = frozenset()
) -> Callable[[TrackerResult], bool] | None:
    """Say which releases of a search a grab could take now, when a film is what is searched.

    Args:
        media_kind: What is searched: ``movie``, ``episode`` or ``season``; ``None`` when unknown.
        min_seeders: The seeders the ranking asks.
        exclude_hashes: The releases a former grab of the item tried.

    Returns:
        The test, for :func:`screen`; ``None`` for anything but a film, whose sizes are not judged.
    """
    if media_kind != "movie":
        return None
    asked = max(min_seeders, 1)
    return lambda one: one.seeders >= asked and not was_tried(one, exclude_hashes)


def _is_a_remux(release: TrackerResult) -> bool:
    """Tell whether a release is the disc's own picture, some ten times heavier than an encode of it."""
    return re.search(r"\bREMUX\b", after_title(release.title), re.IGNORECASE) is not None


def _too_small(releases: Sequence[TrackerResult], takeable: Callable[[TrackerResult], bool]) -> set[int]:
    """Find the films far too small for what their name states, beside the others of one search.

    A « 1080p BluRay » of 300 MB among releases of 6 GB is a fake or a sample, and its swarm put it first. The film's
    length is not known here, a short film is as small and whole: its other releases tell which it is. They are
    those a grab could take now, so that one is left; no sharper than the suspect, no remux beside an encode, of the
    same source when there is one, and never the suspect itself on another tracker.

    Args:
        releases: The releases of one film the other filters kept.
        takeable: Which of them a grab could take.

    Returns:
        Their places in *releases*; none when no other release tells the film is a long one.
    """
    lines = [_parse_resolution(one.resolution) or Resolution.UNKNOWN for one in releases]
    small: set[int] = set()
    for at, one in enumerate(releases):
        floor = _SUSPECT_BYTES.get(lines[at])
        if floor is None or not 0 < one.size.bytes < floor:
            continue
        beside = [
            other
            for read, other in zip(lines, releases, strict=True)
            if Resolution.UNKNOWN < read <= lines[at]
            and other.size.bytes > 0
            and other.title.casefold() != one.title.casefold()
            and (_is_a_remux(one) or not _is_a_remux(other))
            and takeable(other)
        ]
        same_source = [other for other in beside if other.source and other.source == one.source]
        sizes = [other.size.bytes for other in same_source or beside]
        if sizes and median(sizes) >= _TIMES_HEAVIER * floor:
            small.add(at)
    return small


#: The least an episode of a resolution weighs, in kilobits a second: under it, its name lies or its picture is
#: worthless. Under each of the 10 919 episodes of a library, animation and short formats included, but two damaged
#: files of a megabyte (the lightest in 1080p, a cartoon in HEVC, weighs 806; read 2026-12-30).
_FLOOR_KBPS: Final = {Resolution.R720P: 400, Resolution.R1080P: 600, Resolution.R2160P: 1_800}
#: The same of a FILM, which no cartoon of ten minutes holds down: some 60 % of the lightest of that library's 461
#: films (1 300 in 1080p, 1 172 in 720p, 3 257 in 2160p). Whatever a codec or a source, the lightest release is taken,
#: so this floor alone stands between a person and a two-hour « 1080p » of 600 MB.
_FILM_FLOOR_KBPS: Final = {Resolution.R720P: 500, Resolution.R1080P: 800, Resolution.R2160P: 2_100}
#: What a codec weighs against HEVC: H.264 needs more, AV1 and VP9 less. A NAME THAT STATES NONE is a doubt by itself
#: (none of the 62 films in 1080p the trackers offered, read 2026-12-30), and a fake of 600 MB of an hour and a half
#: passed as HEVC: it needs the most, still a third under the lightest film of that library.
_HEVC_RE: Final = re.compile(r"\b(?:[xh][-. ]?265|HEVC)\b", re.IGNORECASE)
_H264_RE: Final = re.compile(r"\b(?:[xh][-. ]?264|AVC)\b", re.IGNORECASE)
_LIGHT_CODEC_RE: Final = re.compile(r"\b(?:AV1|VP9)\b", re.IGNORECASE)
_H264_WEIGHT: Final = 1.25
_LIGHT_CODEC_WEIGHT: Final = 0.75
_UNSTATED_WEIGHT: Final = 1.5
#: The longest film: a release that weighs enough for it is never doubted, and its film's length never asked.
_LONGEST_MINUTES: Final = 240


def _least_bytes(release: TrackerResult, minutes: int, film: bool) -> int:
    """Say what a video of a length weighs at the least, for what a release's name states.

    Args:
        release: The release.
        minutes: The length of what it is to hold.
        film: Whether it is to hold a film.

    Returns:
        The bytes; 0 for a resolution that is not judged, or that the name does not state.
    """
    floors = _FILM_FLOOR_KBPS if film else _FLOOR_KBPS
    floor = floors.get(_parse_resolution(release.resolution) or Resolution.UNKNOWN, 0)
    # A tracker may state on its row the codec the name leaves out.
    tags = f"{after_title(release.title)} {release.codec or ''}"
    stated = ((_LIGHT_CODEC_RE, _LIGHT_CODEC_WEIGHT), (_H264_RE, _H264_WEIGHT), (_HEVC_RE, 1.0))
    weight = next((weight for codec, weight in stated if codec.search(tags)), _UNSTATED_WEIGHT)
    return int(floor * weight * 1000 / 8 * 60 * minutes)


def undersized(release: TrackerResult, minutes: int | None = None, *, film: bool) -> bool:
    """Tell whether a release is too light to be whole, by the length of what it is to hold: a film, its episodes.

    What :func:`_too_small` cannot say of a release alone for its film. A short film, an old one, an animation or a
    modern codec passes: the floor is well under what the lightest real ones weigh. So does every real episode of the
    library it was read on, the lightest a cartoon of ten minutes at 1.09 times the floor.

    Args:
        release: The release.
        minutes: The length of what it is to hold; ``None`` asks whether a film's is worth reading, 0 is unknown.
        film: Whether it is to hold a film, whose floor is higher than an episode's.

    Returns:
        ``True`` when it weighs less than the least a video of that length does. A size of zero is unknown.
    """
    return 0 < release.size.bytes < _least_bytes(release, _LONGEST_MINUTES if minutes is None else minutes, film)


def _passes_not_adult(result: TrackerResult) -> bool:
    """Return True unless *result* is adult content.

    Two independent signals, because neither alone is sufficient:

    1. **The tracker's Newznab class 6** — authoritative metadata, and the only
       thing that could have caught the 2026-08-06 incident (the offending title
       carried no adult word whatsoever).
    2. **An unambiguous adult marker in the title** — the fallback for a tracker
       that mis-files the release under a video class.

    FAIL-OPEN on an unparseable category, exactly like
    :func:`_passes_video_category`: a tracker publishing a slug dialect must not
    have its result set wiped. The title guard still applies in that case.

    Args:
        result: Candidate torrent result.

    Returns:
        ``True`` when the result should survive the adult filter.
    """
    raw = result.category
    if raw is not None:
        text = raw.strip()
        if text.isdigit() and int(text) // 1000 == _ADULT_CATEGORY_CLASS:
            return False
    return _ADULT_TITLE_RE.search(result.title) is None


def _passes_not_3d(result: TrackerResult, profile: QualityProfile) -> bool:
    """Return True unless *result* is a stereoscopic-3D encode the profile drops.

    Args:
        result: Candidate torrent result.
        profile: Active quality profile.

    Returns:
        ``True`` when the result should survive (not 3D, or 3D allowed by the
        profile); ``False`` for a 3D Side-By-Side / Over-Under release when
        ``profile.exclude_3d`` is set.
    """
    if not profile.exclude_3d:
        # Opt-out: a 3D-capable rig wants these.
        return True
    return not stereo_3d_stated(result.title)


#: The audio a search accepts when neither the profile nor the overlay says otherwise: French.
DEFAULT_ACCEPTED_AUDIO: Final[frozenset[str]] = frozenset({AudioTier.FRENCH.value})

#: The original language that makes an untagged release French.
_FRENCH: Final = "fr"

#: The original language a provider answered with none (``core.languages`` folds it so).
_UNDETERMINED: Final = "und"


def audio_tier_of(result: TrackerResult, original_language: str | None) -> AudioTier | None:
    """Read what a release's audio is: French, French subtitles, the original version, or unknown.

    In order, each answering when it can (auditor ruling, 2026-12-24):

    1. the name's mark, after its title: French audio (MULTi, VFF, TRUEFRENCH…) first, else
       subtitles (VOSTFR, SUBFRENCH) or the original version (VO, VOST, VOSTA), whatever
       the tracker's label says — the label never overrules the name. A lone MULTI says
       several languages without naming one: where the name or the label names them and
       French is not among them, it is no French audio
       (:func:`~personalscraper.api.tracker._language.names_other_languages`);
    2. the tracker's label, when a sampled value proves French or subtitles;
    3. an untagged name: French when the medium's original language is French and the name names no other, the
       original version when it is known and another; unknown otherwise (``None`` or
       ``und``: unknown is not French).

    Args:
        result: The release.
        original_language: The medium's original language, two letters or ``und``, or
            ``None`` when not read yet.

    Returns:
        The tier, ``None`` when nothing tells it.
    """
    mark = tier_of(parse_language(result.title))
    elsewhere = names_other_languages(result.title, result.tracker_language)
    if mark is not None and elsewhere:
        # Several audio tracks, and the languages named are not French.
        return AudioTier.ORIGINAL
    if mark is not None:
        return mark
    label = label_tier(result.provider, result.tracker_language)
    if label is not None:
        return label
    if original_language == _FRENCH:
        # A dub in the language it names (``Lamour.ouf.2024.CZECH``) is neither French nor the original.
        return None if elsewhere else AudioTier.FRENCH
    if original_language is not None and original_language != _UNDETERMINED:
        return AudioTier.ORIGINAL
    return None


#: The ``language`` token a release with no mark in its name scores as, by the audio it was read to have.
_TIER_TOKENS: Final = {AudioTier.FRENCH: "FRENCH", AudioTier.SUBTITLES: "VOSTFR", AudioTier.ORIGINAL: "VO"}


def unmarked_language(result: TrackerResult, original_language: str | None) -> str | None:
    """Name the language a release with no mark in its name scores as (row 863).

    The hard filter keeps a release whose French is said by its tracker's label alone, or by
    no mark at all for a French-original medium (:func:`audio_tier_of`). The ranking read the
    name's mark only: such a release scored no language, under any marked one.

    Args:
        result: The release, its ``language`` empty.
        original_language: The medium's original language, ``None`` when unknown.

    Returns:
        ``FRENCH``, ``VOSTFR`` or ``VO``, the entries a ranking map names those audios by;
        ``None`` when nothing tells the audio.
    """
    tier = audio_tier_of(result, original_language)
    return _TIER_TOKENS.get(tier) if tier is not None else None


def _passes_audio(
    result: TrackerResult, profile: QualityProfile, original_language: str | None, accepted_audio: frozenset[str]
) -> bool:
    """Return True if *result*'s audio is one the profile accepts.

    Args:
        result: Candidate torrent result.
        profile: Active quality profile; its ``required_audio`` wins when it lists any.
        original_language: The medium's original language, or ``None``.
        accepted_audio: The overlay's accepted audio, for a profile that lists none.

    Returns:
        ``True`` when the result should survive the audio filter.
    """
    tier = audio_tier_of(result, original_language)
    return tier is not None and tier.value in (profile.required_audio or accepted_audio)


@dataclass(frozen=True)
class Screened:
    """The hard filters' answer over one search's results.

    Attributes:
        survivors: The results every filter kept, in their order.
        refusals: How many results each filter refused, under its cause.
        not_freeleech_on: The trackers whose releases the freeleech-only limit refused.
    """

    survivors: list[TrackerResult]
    refusals: dict[RefusalCause, int]
    not_freeleech_on: frozenset[str] = frozenset()


def apply_hard_filters(
    results: list[TrackerResult],
    profile: QualityProfile,
    media_ref: MediaRef | None = None,
    *,
    original_language: str | None = None,
    accepted_audio: frozenset[str] = DEFAULT_ACCEPTED_AUDIO,
    cost_limits: AskLimits = NO_ASK_LIMITS,
    takeable: Callable[[TrackerResult], bool] | None = None,
) -> list[TrackerResult]:
    """Apply eliminatory hard-filters; return surviving results.

    Filters applied in order:
    0. TMDB identity — drops a result whose ``tmdb_id`` contradicts the
       wanted item's ``tmdb_id`` (prevents grabbing the wrong version/remake,
       e.g. a 1984 vs 2021 same-title film). Engages ONLY when both the result
       and ``media_ref`` carry a ``tmdb_id``; otherwise it is a no-op (can't
       disambiguate). Cheapest and most decisive, so it runs first.
    0b. Video category — drops a result whose Newznab category is positively
       non-video (Audio / Console / PC / Books). Unconditional: every
       ``wanted.kind`` is video, so no wanted item can ever be satisfied by an
       album or a game. Fail-open on an absent or non-numeric category.
    0c. A cinema recording (:func:`_recorded_in_a_cinema`).
    1. Resolution floor (fail-open on unrecognised tokens).
    2. Stereoscopic-3D exclusion (Side-By-Side / Over-Under) — on by default,
       a 2D library never wants a 3D encode.
    3. Audio language (:func:`audio_tier_of`), on for every follow (row 857).
    3b. What this acquisition's own override keeps to: its sources, codecs and French tracks.
    4. Cost limits (:meth:`AskLimits.refusal_of`): the size ceiling, then the
       freeleech-only trackers. None by default.
    5. A film far too small for its resolution beside the ones left (:func:`_too_small`).

    A result must pass **all** filters to survive.  An empty survivor list
    signals ``all_filtered`` in the orchestrator; the request stays queued.

    Args:
        results: Candidate results from the search stage.
        profile: Effective quality profile for this grab attempt.
        media_ref: The wanted item's provider IDs, used by the TMDB identity
            filter. Optional: when ``None`` (e.g. the manual CLI grab has no
            wanted item) or when either ``media_ref.tmdb_id`` or the result's
            ``tmdb_id`` is ``None``, the identity filter is a no-op.
        original_language: The medium's original language (two letters, or
            ``und``), ``None`` when unknown: an untagged release is French only
            when it is ``fr``.
        accepted_audio: The overlay's accepted audio (``acquire.accepted_audio``),
            in force when the profile lists none.
        cost_limits: The size ceiling of what is asked and the freeleech-only trackers; none by default.
        takeable: :func:`takeable_films`' test, for the last filter; ``None`` judges no size.

    Returns:
        Filtered list (may be empty).
    """
    return screen(
        results,
        profile,
        media_ref,
        original_language=original_language,
        accepted_audio=accepted_audio,
        cost_limits=cost_limits,
        takeable=takeable,
    ).survivors


def screen(
    results: list[TrackerResult],
    profile: QualityProfile,
    media_ref: MediaRef | None = None,
    *,
    original_language: str | None = None,
    accepted_audio: frozenset[str] = DEFAULT_ACCEPTED_AUDIO,
    cost_limits: AskLimits = NO_ASK_LIMITS,
    takeable: Callable[[TrackerResult], bool] | None = None,
) -> Screened:
    """Apply the hard filters, and count the refusals per profile demand.

    Args:
        results: Candidate results from the search stage.
        profile: Effective quality profile.
        media_ref: The wanted item's provider IDs, or ``None``.
        original_language: The medium's original language, ``None`` when unknown.
        accepted_audio: The overlay's accepted audio, for a profile that lists none.
        cost_limits: The size ceiling of what is asked and the freeleech-only trackers; none by default.
        takeable: :func:`takeable_films`' test, for the last filter; ``None`` judges no size.

    Returns:
        The survivors, the counts (:func:`apply_hard_filters`' filters, in its order) and the
        trackers the freeleech-only limit refused a release of.
    """
    survivors: list[TrackerResult] = []
    refusals: dict[RefusalCause, int] = {}
    not_freeleech_on: set[str] = set()
    for r in results:
        kept, cause = _screen_one(r, profile, media_ref, original_language, accepted_audio, cost_limits)
        if kept:
            survivors.append(r)
        elif cause is not None:
            refusals[cause] = refusals.get(cause, 0) + 1
            if cause is RefusalCause.NOT_FREELEECH:
                not_freeleech_on.add(r.provider)
    small = _too_small(survivors, takeable) if takeable is not None else set()
    if small:
        log.info("acquire.filter.too_small_dropped", titles=[survivors[at].title for at in sorted(small)])
        refusals[RefusalCause.TOO_SMALL] = len(small)
        survivors = [one for at, one in enumerate(survivors) if at not in small]
    return Screened(survivors=survivors, refusals=refusals, not_freeleech_on=frozenset(not_freeleech_on))


def refusal_of(
    result: TrackerResult,
    profile: QualityProfile,
    media_ref: MediaRef | None = None,
    *,
    original_language: str | None = None,
    accepted_audio: frozenset[str] = DEFAULT_ACCEPTED_AUDIO,
    cost_limits: AskLimits = NO_ASK_LIMITS,
) -> RefusalCause | None:
    """Name the profile demand that refuses one release.

    Args:
        result: The release.
        profile: Effective quality profile.
        media_ref: The wanted item's provider IDs, or ``None``.
        original_language: The medium's original language, ``None`` when unknown.
        accepted_audio: The overlay's accepted audio, for a profile that lists none.
        cost_limits: The size ceiling of what is asked and the freeleech-only trackers; none by default.

    Returns:
        The cause; ``None`` when the release is kept.
    """
    return _screen_one(result, profile, media_ref, original_language, accepted_audio, cost_limits)[1]


def _screen_one(
    r: TrackerResult,
    profile: QualityProfile,
    media_ref: MediaRef | None,
    original_language: str | None,
    accepted_audio: frozenset[str],
    cost_limits: AskLimits = NO_ASK_LIMITS,
) -> tuple[bool, RefusalCause | None]:
    """Run the hard filters over one release, in :func:`apply_hard_filters`' order.

    Args:
        r: The release.
        profile: Effective quality profile.
        media_ref: The wanted item's provider IDs, or ``None``.
        original_language: The medium's original language, ``None`` when unknown.
        accepted_audio: The overlay's accepted audio, for a profile that lists none.
        cost_limits: The size ceiling of what is asked and the freeleech-only trackers; none by default.

    Returns:
        ``(kept, cause)``: the cause of the first filter that refuses it, ``None`` when
        the release is kept.
    """
    if (
        media_ref is not None
        and media_ref.tmdb_id is not None
        and r.tmdb_id is not None
        and r.tmdb_id != media_ref.tmdb_id
    ):
        log.debug("acquire.filter.tmdb_mismatch", title=r.title, result_tmdb=r.tmdb_id, wanted_tmdb=media_ref.tmdb_id)
        return False, RefusalCause.IDENTITY
    if not _passes_video_category(r):
        log.debug("acquire.filter.non_video_category_dropped", title=r.title, category=r.category, provider=r.provider)
        return False, RefusalCause.NOT_VIDEO
    held_instead = _held_instead_of_the_medium(r.title)
    if held_instead is not None:
        log.info("acquire.filter.no_medium_dropped", title=r.title, provider=r.provider, cause=held_instead.value)
        return False, held_instead
    if not _passes_not_adult(r):
        # info, not debug: the operator must be able to see that an adult
        # release was offered for one of their wanted items.
        log.info("acquire.filter.adult_dropped", title=r.title, category=r.category, provider=r.provider)
        return False, RefusalCause.ADULT
    if _recorded_in_a_cinema(r.title):
        log.info("acquire.filter.recorded_dropped", title=r.title, provider=r.provider)
        return False, RefusalCause.RECORDED
    if not _passes_resolution(r, profile):
        log.debug(
            "acquire.filter.resolution_dropped",
            title=r.title,
            resolution=r.resolution,
            min_resolution=profile.min_resolution,
        )
        return False, RefusalCause.RESOLUTION
    if not _passes_not_3d(r, profile):
        log.debug("acquire.filter.stereo_3d_dropped", title=r.title)
        return False, RefusalCause.STEREO_3D
    if not _passes_audio(r, profile, original_language, accepted_audio):
        log.debug(
            "acquire.filter.audio_dropped",
            title=r.title,
            accepted=sorted(profile.required_audio or accepted_audio),
            original_language=original_language,
        )
        return False, RefusalCause.LANGUAGE
    if not profile.override.empty:
        refused = refused_by_override(r, profile.override, r.language or unmarked_language(r, original_language))
        if refused is not None:
            log.debug("acquire.filter.override_dropped", title=r.title, cause=refused.value)
            return False, refused
    cost = cost_limits.refusal_of(r)
    if cost is not None:
        # info, not debug: a limit the operator set kept a release out, and he must be able to see which.
        log.info(
            "acquire.filter.cost_limit_refused",
            title=r.title,
            provider=r.provider,
            cause=cost.value,
            size_bytes=r.size.bytes,
            freeleech=r.freeleech,
        )
        return False, cost
    return True, None


def filter_to_episode(
    results: list[TrackerResult],
    season: int,
    episode: int,
    *,
    titles: Sequence[str | None] | None = None,
    year_window: tuple[int, int] | None = None,
    other_series: Callable[[str], bool | None] | None = None,
    other_titles: Callable[[], Sequence[str]] | None = None,
) -> list[TrackerResult]:
    """Keep only results whose title carries the exact ``SxxEyy`` token.

    A title-based query (``"{title} SxxEyy"``) returns fuzzy matches — other
    episodes of the season, season packs — because trackers match loosely. Left
    unfiltered they rank by seeders, so the wrong episode can win (observed:
    ``S09E05`` wanted → an ``S09E01`` release ranked top). This keeps only
    releases naming the requested episode, tolerating zero-padding (``S9E5`` /
    ``S09E05``) and multi-episode spans (``S09E05-E06`` / ``S09E05E06`` still
    match E05). Season packs (no ``E`` token) are intentionally dropped — an
    exact-episode want should not pull a whole season.

    **Series-identity guard** (when *titles* is provided): the ``SxxEyy`` token
    alone never establishes WHICH series a release belongs to, and a title
    query returns fuzzy matches — ``Les Groos S02E01`` on c411 can yield the
    ``Je.S.Appelle.Groot.S02E01`` releases, the SxxEyy token being exact while
    the title tokens are fuzzy, as observed for the season-pack query
    (2026-08-23 class, sibling of the season-pack guard #489). So the release's
    parsed title must name any known title of the wanted series
    (:func:`_titles_match` — the same guard ``filter_to_movie`` and
    ``filter_to_season`` apply). *titles* ``None``
    leaves the guard inactive, and so does a sequence with no known title:
    an unknown wanted identity must not drop every episode — the guard only
    bites when the wanted series is known and the release contradicts it.

    **Season-year guard** (when *year_window* is provided): a release whose
    parsed year lies outside the season's window is an episode of ANOTHER
    season or show — see :func:`_year_outside_window`.

    **Other-series guard** (when *other_series* is provided): a release whose
    title adds words to the followed show's is refused when the catalogue says
    that title is another series' own — see :func:`_is_other_series`.

    Args:
        results: The raw tracker results for the query.
        season: Wanted season number.
        episode: Wanted episode number.
        titles: Every known title of the wanted series (display title,
            original title), or ``None`` to leave the identity guard inactive.
            ``None``/empty entries and duplicates are ignored.
        year_window: ``(show's first air year, season's last air year)`` from
            :func:`season_year_window`, or ``None`` to leave the year
            unchecked.
        other_series: Tells whether a title is the exact title of ANOTHER
            series the provider knows (``True``), is not (``False``), or the
            catalogue could not be read (``None``); ``None`` to ask nothing.
        other_titles: Reads the other titles the provider knows the series by (:func:`_bears_another_title`);
            asked only for a release that bears none of *titles*. ``None`` to ask nothing.

    Returns:
        The subset whose title names the exact episode (possibly empty).

    Raises:
        TypeError: If *titles* is a bare ``str`` — a string IS a sequence of
            single characters, and matching against characters would silently
            drop every release.
    """
    if isinstance(titles, str):
        raise TypeError("filter_to_episode takes a sequence of titles, not a bare str")
    known_titles = list(dict.fromkeys(t for t in titles if t)) if titles is not None else []
    guard_active = bool(known_titles)

    # (?<![0-9]) / (?![0-9]) bound the numbers so E5 does not match E51 and
    # S9 does not match S19; 0* absorbs the zero-padding difference.
    pattern = re.compile(rf"(?<![0-9])s0*{season}e0*{episode}(?![0-9])", re.IGNORECASE)
    kept: list[TrackerResult] = []
    for r in results:
        if not pattern.search(r.title):
            continue
        if guard_active or year_window is not None:
            parsed_title, parsed_year = _parse_release_identity(r.title)
            if _year_outside_window(parsed_year, year_window, known_titles):
                log.debug(
                    "acquire.filter.episode_year_mismatch",
                    title=r.title,
                    parsed_year=parsed_year,
                    year_window=year_window,
                )
                continue
            named = guard_active and bool(parsed_title)
            if named and not _names_wanted_title(
                parsed_title,
                parsed_year,
                known_titles,
                year_window is not None and _original_title_known(titles),
                other_titles,
            ):
                log.debug(
                    "acquire.filter.episode_title_mismatch",
                    title=r.title,
                    parsed_title=parsed_title,
                    wanted_titles=known_titles,
                )
                continue
            if named and _is_other_series(parsed_title, known_titles, other_series):
                log.info(
                    "acquire.filter.episode_other_series",
                    title=r.title,
                    parsed_title=parsed_title,
                    wanted_titles=known_titles,
                )
                continue
        kept.append(r)
    return kept


def _episode_numbers(episode_raw: object) -> list[int]:
    """Normalize guessit's ``episode`` field (int or list) to a sorted int list.

    Args:
        episode_raw: The raw ``episode`` value from a guessit parse — an int,
            a list of ints, or ``None``.

    Returns:
        The episode numbers sorted ascending; empty when absent or when any
        value cannot be coerced to an int (fail-soft — an unparseable marker
        must never read as coverage).
    """
    if episode_raw is None:
        return []
    values: list[Any] = episode_raw if isinstance(episode_raw, list) else [episode_raw]
    numbers: list[int] = []
    for value in values:
        try:
            numbers.append(int(value))
        except (TypeError, ValueError):
            return []
    return sorted(numbers)


def filter_to_season(
    results: list[TrackerResult],
    season: int,
    *,
    expected_count: int | None = None,
    titles: Sequence[str | None] | None = None,
    year_window: tuple[int, int] | None = None,
    other_series: Callable[[str], bool | None] | None = None,
    other_titles: Callable[[], Sequence[str]] | None = None,
) -> list[TrackerResult]:
    """Keep only WHOLE-season packs targeting the given *season*.

    A season pack is identified by title markers — there is no provider-ID
    on tracker results, so identity is verified from the parsed release name:

    * **Bare season**: ``Sxx`` / ``Season N`` / ``Integrale`` / ``Complete``
      forms with NO episode markers anywhere in the title — the title claims
      the whole season and nothing contradicts it. Kept.
    * **Verified full coverage**: a release carrying episode markers is kept
      ONLY when its coverage is proven against *expected_count* (the number
      of aired episodes in the target season): the episode list must start
      at E01 and reach at least ``expected_count`` (``SxxE01-Eyy`` with
      ``yy >= expected_count``), or be a lone E01 whose guessit
      ``episode_count`` reaches it.
    * **Reject**: partial ranges (``S02E01-E05`` of a 12-episode season),
      single episodes even when a season keyword is present
      (``S02E05.COMPLETE`` — the keyword never overrides an explicit episode
      marker), ANY marker-carrying release when *expected_count* is unknown
      (a pack whose coverage cannot be verified is not « the season »),
      multi-season packs (``S01-S03``, ``Saisons 1-4``), and releases whose
      parsed season differs from the requested *season*.
    * **Series-identity guard** (when *titles* is provided): the season
      markers alone never establish WHICH series a release belongs to, and a
      title query returns fuzzy matches — « Les Groos S02 » on c411 yields
      the ``Je.S.Appelle.Groot.S02`` releases (2026-08-23). So the release's
      parsed title must name any known title of the wanted series
      (:func:`_titles_match` — the same guard ``filter_to_movie`` applies). *titles* ``None`` leaves the guard
      inactive (legacy callers), and so does a sequence with no known title:
      an unknown wanted identity must not drop every pack — the guard only
      bites when the wanted series is known and the release contradicts it.
    * **Season-year guard** (when *year_window* is provided): the season
      marker alone never establishes WHICH season of the show a release holds
      — ``Les.Groos.2026.S01`` is the 2026 season (TVDB S02), not the season 1
      that aired 2022-2023, and was grabbed as such (2026-08-28). A release
      whose parsed year lies outside the window is dropped — see
      :func:`_year_outside_window`.
    * **Other-series guard** (when *other_series* is provided): a release whose
      title adds words to the followed show's is refused when the catalogue
      says that title is another series' own — see :func:`_is_other_series`.

    Args:
        results: Raw tracker results from the season search query.
        season: The target season number.
        expected_count: Number of aired episodes in the target season, when
            known (from the aired catalog cache). ``None`` = unknown →
            episode-marker releases are rejected conservatively.
        titles: Every known title of the wanted series (display title,
            original title), or ``None`` to leave the identity guard inactive.
            ``None``/empty entries and duplicates are ignored.
        year_window: ``(show's first air year, season's last air year)`` from
            :func:`season_year_window`, or ``None`` to leave the year
            unchecked.
        other_series: Tells whether a title is the exact title of ANOTHER
            series the provider knows (``True``), is not (``False``), or the
            catalogue could not be read (``None``); ``None`` to ask nothing.
        other_titles: Reads the other titles the provider knows the series by (:func:`_bears_another_title`);
            asked only for a release that bears none of *titles*. ``None`` to ask nothing.

    Returns:
        The subset identified as whole-season packs for the given season
        (possibly empty).

    Raises:
        TypeError: If *titles* is a bare ``str`` — a string IS a sequence of
            single characters, and matching against characters would silently
            drop every release.
    """
    from guessit import guessit  # noqa: PLC0415

    if isinstance(titles, str):
        raise TypeError("filter_to_season takes a sequence of titles, not a bare str")
    known_titles = list(dict.fromkeys(t for t in titles if t)) if titles is not None else []
    guard_active = bool(known_titles)

    kept: list[TrackerResult] = []
    for r in results:
        title = r.title
        title_lower = title.lower()

        # --- Gate 1: reject multi-season packs ---
        if re.search(r"\bS\d{1,2}[-–]\d{1,2}\b", title, re.IGNORECASE):
            continue
        if re.search(r"(?i)saisons?\s*\d{1,2}\s*[-–àa]\s*\d{1,2}", title):  # french-ok: matches French release titles
            continue

        # --- Gate 2: parse the title via guessit ---
        try:
            info = guessit(title)
        except Exception:
            continue  # unparseable → skip (fail-soft)

        parsed_season = info.get("season")
        if parsed_season is None:
            continue  # no season signal at all
        try:
            # guessit can return a list for multi-season packs (e.g. S01-S03);
            # int() on a list raises TypeError → dropped (also caught by Gate 1).
            parsed_season = int(parsed_season)
        except (TypeError, ValueError):
            continue

        # Season MUST match the target
        if parsed_season != season:
            continue

        # --- Gate 3: series-identity and season-year guards ---
        if guard_active or year_window is not None:
            parsed_title, parsed_year = _parse_release_identity(title)
            if _year_outside_window(parsed_year, year_window, known_titles):
                log.debug(
                    "acquire.filter.season_year_mismatch",
                    title=title,
                    parsed_year=parsed_year,
                    year_window=year_window,
                )
                continue
            named = guard_active and bool(parsed_title)
            if named and not _names_wanted_title(
                parsed_title,
                parsed_year,
                known_titles,
                year_window is not None and _original_title_known(titles),
                other_titles,
            ):
                log.debug(
                    "acquire.filter.season_title_mismatch",
                    title=title,
                    parsed_title=parsed_title,
                    wanted_titles=known_titles,
                )
                continue
            if named and _is_other_series(parsed_title, known_titles, other_series):
                log.info(
                    "acquire.filter.season_other_series",
                    title=title,
                    parsed_title=parsed_title,
                    wanted_titles=known_titles,
                )
                continue

        # --- Gate 4: classify the pack ---
        episode_raw = info.get("episode")
        episode_count = info.get("episode_count")
        episode_range = info.get("episode_range")

        has_episode_marker = bool(
            episode_raw is not None
            or episode_count is not None
            or episode_range is not None
            or re.search(r"(?<![0-9])s\d{1,2}e\d{1,2}", title_lower)
        )

        # Bare season (keyword or not): no episode markers → the title claims
        # the whole season and nothing contradicts it.
        if not has_episode_marker:
            kept.append(r)
            continue

        # Episode markers present: only PROVEN full coverage may pass (review
        # F4 — R3 replace-all would install a 5-of-12 pack as « the season »
        # and the missing episodes would never be acquired). Coverage cannot
        # be proven without the aired-episode count.
        if expected_count is None:
            continue

        eps = _episode_numbers(episode_raw)
        if not eps or eps[0] != 1:
            continue  # no E01 start → partial pack whatever its length

        if eps[-1] >= expected_count:
            kept.append(r)
            continue

        # A lone E01 with an explicit episode_count (« E01 of 12 ») is
        # coverage evidence too.
        if len(eps) == 1 and episode_count is not None:
            try:
                if int(episode_count) >= expected_count:
                    kept.append(r)
                    continue
            except (TypeError, ValueError):
                pass

        # Partial coverage (E01-E05 of 12, keyword + lone episode) → dropped.

    # Name every survivor with the year window's verdict on it. The season probe of
    # « Les Groos » S01 left one unnamed survivor on every prod pass, and the log could
    # not say whether it was the 2022 pack or the 2026 one the window exists to drop.
    for r in kept:
        _title, parsed_year = _parse_release_identity(r.title)
        log.info(
            "acquire.filter.season_survivor",
            title=r.title,
            parsed_year=parsed_year,
            year_window=year_window,
            year_verdict=_season_year_verdict(parsed_year, year_window),
        )
    return kept


def _season_year_verdict(parsed_year: int | None, year_window: tuple[int, int] | None) -> str:
    """Say what the season-year window concluded about a release that survived it.

    Args:
        parsed_year: The release's year, as guessit parsed it.
        year_window: ``(first, last)`` from :func:`season_year_window`, or ``None``.

    Returns:
        ``no_window`` (the season's years are unknown, nothing was checked), ``no_year``
        (the release names no year, so it cannot be refuted), ``inside_window``, or
        ``exempt_title_year`` (the year is outside the window but is a word of the
        wanted title, like « 1923 »).
    """
    if year_window is None:
        return "no_window"
    if parsed_year is None:
        return "no_year"
    first, last = year_window
    return "inside_window" if first - 1 <= parsed_year <= last + 1 else "exempt_title_year"


#: Minimum rapidfuzz token-set score between a release's parsed title and a
#: wanted title to survive the series/movie identity guard. Deliberately LOOSE —
#: a subset like "Wicker" vs "The Wicker Man" scores high either way, so the
#: YEAR (movie) is the real discriminator; this threshold only drops the
#: wholly-unrelated — like "Je s'appelle Groot" vs "Les Groos" (52/100 on the
#: title pair, 44/100 on the parsed release title, the 2026-08-23 wrong-show
#: grab).
_TITLE_SIMILARITY_THRESHOLD = 60

#: Minimum rapidfuzz token-sort score for a release whose title holds the wanted
#: title plus words of its own. It tolerates a few extra words — ``The Wicker
#: Man`` for « Wicker » scores 60, the year then deciding — and refuses a title
#: whose words are mostly others: ``Please Excuse My Younger Brothers`` for
#: « Brothers » scores 39, and was grabbed for it (audit A, 2026-12-12).
_EXTRA_WORDS_SIMILARITY_THRESHOLD = 50


class _Named(Protocol):
    """What the movie identity guard reads of a release: its name."""

    @property
    def title(self) -> str:
        """The release's name.

        Returns:
            The name.
        """
        ...


def without_shows[Named: _Named](results: list[Named], titles: Sequence[str | None]) -> list[Named]:
    """Drop a film's search results that are a show's: a season or an episode.

    A film has none (``Les.Grands.Mythes.L.Odyssee.S01.2026`` for « L'Odyssée »), whatever its title says:
    :func:`filter_to_movie` compares titles and years, and a show often bears a film's (« Fargo »).

    Args:
        results: Raw tracker results for the film's query, or the candidates a search kept.
        titles: Every known title of the film; one that holds such a mark itself drops nothing.

    Returns:
        The results that name no season, in the same order.
    """
    if any(_SEASON_MARK_RE.search(title) for title in titles if title):
        return results
    return [one for one in results if not _SEASON_MARK_RE.search(one.title)]


def filter_to_movie[Named: _Named](
    results: list[Named],
    titles: Sequence[str | None],
    year: int | None,
    *,
    other_titles: Callable[[], Sequence[str]] | None = None,
    other_film: Callable[[str], bool | None] | None = None,
    already_found: bool = False,
    unread: set[str] | None = None,
) -> list[Named]:
    """Keep only releases matching the wanted MOVIE's identity (titles + year, #28).

    A title query (``"{title} {year}"``) returns fuzzy matches — a bare title
    like « Wicker » pulls « The Wicker Man », « Wicker Park », … from title-based
    trackers, which then rank by seeders so the WRONG film can win (the Wicker
    incident, §5/§7). Tracker results carry no provider-ID, so identity is
    verified from the parsed release name:

    - **title**: the release's parsed title must name ANY known title of the
      wanted movie (:func:`_titles_match` — drops the unrelated and the
      look-alike).
      Several titles because releases are commonly named in the ORIGINAL
      language while the follow carries the localized display title
      (« Avant d'aller dormir » vs `Before.I.Go.To.Sleep.2014...`, #435) —
      with the display title alone the guard rejected the correct film before
      the year was even consulted;
    - **year**: the discriminator — a release whose parsed year is known and more
      than one year off the wanted year is a DIFFERENT film and is dropped
      (``Wicker 2026`` vs ``The Wicker Man 2006``). A ±1 tolerance absorbs the
      release-vs-production-year drift; a release with no parseable year is kept
      (year can't refute it) and left to the title guard + ranking;
    - **part of a saga**: a neighbouring part is often one year away, inside the
      tolerance, and a yearless name says nothing of its year. So a release that
      names another number (``Kill.Bill.Vol.1`` for « Kill Bill: Vol. 2 »), or
      that leaves out or adds a number or a subtitle without stating the film's
      exact year, is another film (:func:`_names_wanted_movie`). So is one whose
      title holds a year-like number the film's does not (``Blade.Runner.2049``
      for « Blade Runner »).

    A name can carry several titles (:func:`_film_names`): one of them naming the film is enough.

    Fail-soft per release: an unparseable name falls back to (raw title, no year)
    so a parser hiccup never silently drops a candidate on the year axis.

    Args:
        results: Raw tracker results for the movie query, or the candidates a search kept.
        titles: Every known title of the wanted movie (display title, original
            title). ``None``/empty entries and duplicates are ignored; an
            all-empty sequence drops every parseable release — FAIL-CLOSED,
            matching the pre-#435 behavior of a nameless follow (a guard that
            silently switched off would re-open the Wicker wrong-movie class
            on exactly the rows that carry the least identity).
        year: The wanted movie's release year, or ``None``: the year check is then
            off and the title must be a known title word for word
            (:func:`_names_title_word_for_word`).
        other_titles: Reads the other titles the provider knows the film by (:func:`_bears_another_title`);
            asked only for a release that bears none of *titles* and states the film's year, one year off or not.
            ``None`` to ask nothing.
        other_film: Tells whether a title is another film's own; asked only for a release that adds words to
            the wanted film's title. ``None`` (or an answer of ``None``) refuses nothing.
        unread: Receives the names of the releases kept while *other_film* could not say: they may be another
            film's, and the caller never takes one for sure.
        already_found: The releases are the ones a search kept: a title none of *titles* is, beside the film's
            year, was then matched to the provider's by that search, and nothing is asked again.

    Returns:
        The subset whose parsed identity matches the wanted movie (possibly empty).

    Raises:
        TypeError: If *titles* is a bare ``str`` — a string IS a sequence of
            single characters, and matching against characters would silently
            drop every release.
    """
    if isinstance(titles, str):
        raise TypeError("filter_to_movie takes a sequence of titles, not a bare str")
    known_titles = list(dict.fromkeys(t for t in titles if t))

    kept: list[Named] = []
    for r in results:
        # A film's making-of states the film's title and its year (``The.Odyssey.The.Making.of.an.Epic.2026``).
        if _MAKING_OF_RE.search(r.title) and not any(_MAKING_OF_RE.search(title) for title in known_titles):
            continue
        names, parsed_year = _film_names(r.title, known_titles, year)
        both_known = _original_title_known(titles)
        own = [one for one in names if _is_the_film(r.title, one, parsed_year, known_titles, year, both_known)]
        if own:
            told = {_is_another_film(one, known_titles, other_film) for one in own}
            if told != {True}:
                kept.append(r)
            if unread is not None and None in told and False not in told:
                unread.add(r.title)
            continue
        dated = year is not None and parsed_year is not None and abs(parsed_year - year) <= 1
        if dated and not any(_titles_match(names[0], title) for title in known_titles):
            words = [*_title_words(names[0]), *_numbering_words(r.title, names[0])]
            if already_found or _bears_another_title(words, other_titles):
                kept.append(r)
    return kept


def _is_another_film(
    parsed_title: str, known_titles: Sequence[str], other_film: Callable[[str], bool | None] | None
) -> bool | None:
    """Tell whether a release that names the wanted film bears another film's own title.

    ``L.Odyssee.de.Celeste.2026`` holds « L'Odyssée » and its year. Only the catalogue tells it from
    ``Dune.Premiere.Partie.2021``. A release that adds no word asks nothing.

    Args:
        parsed_title: The release's title, already matched to the film's.
        known_titles: Every known title of the wanted film.
        other_film: The catalogue's answer for a title, or ``None`` to ask nothing.

    Returns:
        ``True`` when the catalogue says the title is another film's; ``None`` when it could not be read.
    """
    if other_film is None:
        return False
    words = _title_words(parsed_title)
    if any(_words_cover(words, _title_words(title)) for title in known_titles):
        return False
    return other_film(parsed_title)


def _is_the_film(
    release_name: str,
    parsed_title: str,
    parsed_year: int | None,
    known_titles: Sequence[str],
    year: int | None,
    both_titles_known: bool,
) -> bool:
    """Tell whether one title a release's name carries, with its year, is the wanted movie's.

    Args:
        release_name: The release's whole name.
        parsed_title: One of its titles (:func:`_film_names`).
        parsed_year: Its parsed year, or ``None``.
        known_titles: Every known title of the wanted movie. With none, nothing matches and every
            parseable release drops: the fail-closed contract of :func:`filter_to_movie`.
        year: The wanted movie's year, or ``None``.
        both_titles_known: Whether the follow's display and original titles are both known.

    Returns:
        ``True`` when the release may be the wanted movie.
    """
    if year is not None:
        parsed_title, parsed_year = _year_of_the_title(release_name, parsed_title, parsed_year, known_titles, year)
    if parsed_title and not _names_wanted_movie(
        release_name, parsed_title, parsed_year, known_titles, year, both_titles_known=both_titles_known
    ):
        return False
    # With no wanted year nothing tells a sequel from its first film but the
    # title itself, so the subset rule is off: ``Invented.Saga.2009`` must not
    # pass for « Invented Saga 5 », nor the reverse (row 851).
    if year is None and parsed_title and not _names_title_word_for_word(release_name, parsed_title, known_titles):
        return False
    return year is None or parsed_year is None or abs(parsed_year - year) <= 1


_ROMAN_NUMERALS = "i ii iii iv v vi vii viii ix x xi xii xiii xiv xv xvi xvii xviii xix xx".split()
# The number words cover the same range as the Roman numerals, one to twenty
# (« Ocean's Eleven » is released as ``Oceans.11``).
_ENGLISH_NUMBERS = (
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen"
    " eighteen nineteen twenty"
).split()
_FRENCH_NUMBERS = (
    "un deux trois quatre cinq six sept huit neuf dix onze douze treize quatorze quinze seize dixsept dixhuit"
    " dixneuf vingt"
).split()
#: « Dix-sept » splits into two words at the hyphen: they are joined back first.
_FRENCH_TEENS = re.compile(r"\bdix (sept|huit|neuf)\b")

#: A number written as a word or a Roman numeral, read as its digits, so a
#: sequel matches whichever way the release writes it (« Rocky II » /
#: ``Rocky.2``, « Part One » / ``Part.1``, « Deuxième partie » / ``Partie.2``).
_NUMBER_WORDS: dict[str, str] = {
    **{numeral: str(value) for value, numeral in enumerate(_ROMAN_NUMERALS, start=1)},
    **{word: str(value) for value, word in enumerate(_ENGLISH_NUMBERS, start=1)},
    **{word: str(value) for value, word in enumerate(_FRENCH_NUMBERS, start=1)},
    **{word: "1" for word in ("first", "premier", "premiere")},
    **{word: "2" for word in ("second", "seconde", "deuxieme")},
    **{word: "3" for word in ("third", "troisieme")},
    **{word: "4" for word in ("fourth", "quatrieme")},
    **{word: "5" for word in ("fifth", "cinquieme")},
    # The words that carry a number, one spelling for both languages (« Deuxième partie » / ``Part.2``).
    "partie": "part",
    "volume": "vol",
    "chapitre": "chapter",
}

#: The words that carry a part's number and tell no film from another on their own.
_PART_WORDS = frozenset({"part", "vol", "chapter", "episode"})

#: An ordinal written with digits (``1ere``, ``2eme``, ``3rd``), read as its digits.
_DIGIT_ORDINAL = re.compile(r"^(\d+)(?:er|ere|re|e|eme|st|nd|rd|th)$")


@lru_cache(maxsize=512)
def other_film_named(release_name: str, titles: tuple[str | None, ...], year: int | None) -> str | None:
    """Name the film a release states when what it states contradicts the wanted one.

    NARROWER THAN :func:`filter_to_movie`, which refuses what it cannot confirm before a download: here the
    release is taken already, and a name merely unknown (a title in another language) contradicts nothing. Only a
    stated year more than one year off the film's, a year-like number of its title the film's lacks
    (``Blade.Runner.2049`` for « Blade Runner »), or a part's number where the film bears another, does. A name
    that states the film's own year beside another (``Heat.1995.Remastered.2019``) is not contradicted by it.
    With no year known, the title alone answers: a dated name without the number every known title ends with is
    the saga's first film (:func:`_is_an_unnumbered_part`).

    Args:
        release_name: The release's whole name.
        titles: Every known title of the wanted film.
        year: The wanted film's year, or ``None``: a year then contradicts nothing.

    Returns:
        What the release names, with its year (« Avatar (2009) »); ``None`` when it contradicts nothing.
    """
    known_titles = [t for t in titles if t]
    names, parsed_year = _film_names(release_name, known_titles, year)
    parsed_title = names[0]
    named = " ".join([parsed_title, *_numbering_words(release_name, parsed_title)])
    said = named if parsed_year is None else f"{named} ({parsed_year})"
    if year is not None and str(year) not in _stated_years(release_name):
        _title, stated = _year_of_the_title(release_name, parsed_title, parsed_year, known_titles, year)
        if stated is not None and abs(stated - year) > 1:
            return said
    if year is None and _original_title_known(titles) and _is_an_unnumbered_part(release_name, known_titles):
        return said
    return said if all(_contradicts_the_film(release_name, one, known_titles, year) for one in names) else None


def former_title_named(
    release_name: str, former: Sequence[str | None], titles: Sequence[str | None], year: int | None
) -> bool:
    """Tell whether a release bears the title a corrected medium had, and none of the medium held since.

    ``Casino.1995`` in a folder corrected into « Heat » (1995) is not told apart by a year or a number, so
    :func:`other_film_named` sees nothing in it. A short name the held title only extends (``Dune.2021`` for
    « Dune : Première partie », corrected from the « Dune » of 1984) is the held one when it states its year.

    Args:
        release_name: The release's whole name.
        former: The titles the medium had before its correction.
        titles: Every known title of the medium held.
        year: The held medium's year, or ``None``.

    Returns:
        ``True`` when the name says the former medium.
    """
    held = [title for title in titles if title]
    if any(_opens_with(release_name, title) for title in held):
        return False
    dated = year is not None and str(year) in _stated_years(release_name)
    for title in filter(None, former):
        words = _title_words(title)
        extended = any(_title_words(one)[: len(words)] == words for one in held)
        if _opens_with(release_name, title) and not (dated and extended):
            return True
    return False


def _is_an_unnumbered_part(release_name: str, known_titles: Sequence[str]) -> bool:
    """Tell whether a dated release bears the film's title without the number it ends with.

    ``Avatar.2009.Extended`` is not « Avatar 5 », whatever year that one comes out: a follow removed before its
    film's date was read holds no year to compare. Only what stands before the first year is read (the « 5 » of
    ``DTS-HD.MA.5.1`` is no part's number), and it must be the title word for word: a subtitle of its own
    (``Mission.Impossible.Ghost.Protocol`` for « Mission Impossible 4 ») contradicts nothing. A first part is
    released without its number, and a number after « part » or « volume » is left out by some names: neither counts.

    Args:
        release_name: The release's whole name.
        known_titles: Every known title of the wanted film, its original one among them.

    Returns:
        ``True`` when every known title is the release's with another part's number behind it.
    """
    dated = re.search(r"(?<![0-9A-Za-z])(?:19|20)\d{2}(?![0-9A-Za-z])", release_name)
    stated = _title_words(release_name[: dated.start()]) if dated is not None else []
    return bool(stated) and all(
        (words := _title_words(title))[:-1] == stated
        and words[-1].isdigit()
        and words[-1] != "1"
        and not _YEAR_WORD.fullmatch(words[-1])
        and stated[-1] not in _PART_WORDS
        for title in known_titles
    )


def _contradicts_the_film(release_name: str, parsed_title: str, known_titles: Sequence[str], year: int | None) -> bool:
    """Tell whether one title a release's name carries bears another number than the wanted film's.

    Args:
        release_name: The release's whole name.
        parsed_title: One of its titles (:func:`_film_names`).
        known_titles: Every known title of the wanted film.
        year: The wanted film's year, or ``None``.

    Returns:
        ``True`` when it names the film's saga with a year-like number or a part's number that is not the
        film's; ``False`` for a title that names none of the known ones.
    """
    compared = " ".join(
        [_without_the_cut(parsed_title, known_titles), *_numbering_words(release_name, parsed_title)]
    )  # fmt: skip
    matching = [t for t in known_titles if _titles_match(parsed_title, t) or _titles_match(compared, t)]
    if matching and all(_adds_a_year(compared, title, year) for title in matching):
        return True
    differences = [_numbers_apart(_title_words(compared), _title_words(title)) for title in matching]
    return any(added and left_out for added, left_out in differences)


def _title_words(title: str) -> list[str]:
    """Split a title into comparable words: lower case, no accent, no punctuation.

    ``$`` inside a word reads as ``s`` (« L'amour n'a pa$ de prix » is released as
    ``L.Amour.N.A.Pas.De.Prix``), and beside an amount is a sign like any other
    (« $5 a Day » is released as ``5.A.Day``); ligatures are spelled out
    (:data:`~personalscraper.core.letters.SPELT`) and accents folded (« Tombé du ciel » is released as
    ``Tombe.Du.Ciel``); every other non-alphanumeric character separates
    words, as rapidfuzz's ``default_process`` does. A number written as a word,
    a Roman numeral or a digit ordinal becomes its digits
    (:data:`_NUMBER_WORDS`, :data:`_DIGIT_ORDINAL`).

    Args:
        title: A release's parsed title or a wanted title.

    Returns:
        The title's words, in order.
    """
    from rapidfuzz import utils  # noqa: PLC0415 — local import keeps module load light

    # A title of signs alone keeps its « $ » as a word: with no word left it would match every release.
    has_words = any(letter.isalnum() for letter in title)
    spelled = DOLLAR_AS_S.sub("s", title) if has_words else title.replace("$", "s")
    folded = without_accents(spelled.translate(SPELT))
    words = _FRENCH_TEENS.sub(r"dix\1", str(utils.default_process(folded))).split()
    return [_NUMBER_WORDS.get(word) or _DIGIT_ORDINAL.sub(r"\1", word) for word in words]


def _words_cover(words: Sequence[str], other: Sequence[str]) -> bool:
    """Tell whether every word of *words* is a word of *other*, joined words aside.

    A release name glues an elided or abbreviated word to the next one, or
    splits it: ``DAller`` for « d'aller », ``80s`` for « 80's ». So one word may
    match two or three adjacent words of the other side, and two or three
    adjacent words may match one word of the other side.

    Args:
        words: The words that must all be found.
        other: The words they are looked for in.

    Returns:
        ``True`` when every word of *words* is accounted for in *other*.
    """
    joins = {"".join(other[i : i + n]) for n in (1, 2, 3) for i in range(len(other) - n + 1)}
    i = 0
    while i < len(words):
        step = next((n for n in (1, 2, 3) if "".join(words[i : i + n]) in joins), 0)
        if not step:
            return False
        i += step
    return True


def _names_title_word_for_word(release_name: str, release_title: str, known_titles: Sequence[str]) -> bool:
    """Tell whether a release's title is one known title, word for word.

    The movie guard's rule when the wanted year is unknown: :func:`_titles_match`
    lets a release drop or add words, which only the year can then check, so
    without a year a first film (``Invented.Saga``) would name its sequel
    (« Invented Saga 5 ») and the reverse. Every distinct word must be on both
    sides; an article may be left out (:data:`_ARTICLE_WORDS`, as
    :func:`_drops_distinct_words` reads them). A year-like word is a distinct
    word (row 861): a known title may leave one out only when the release
    states that year apart from its title (« Invented Saga (2009) » for ``Invented.Saga.2009``),
    and the release's parsed title never, or ``Glass.Runner.1982`` would name
    « Glass Runner 2049 » and ``Glass.Runner.2049.2017`` « Glass Runner ». The
    spelling of a word may
    differ, glued or split as :func:`_words_cover` reads it (``DAller`` for
    « d'aller »). guessit takes a ``Part.N`` out of the parsed title: the number
    is put back, so ``Invented.Saga.Part.5`` is not « Invented Saga ».

    Args:
        release_name: The release's whole name.
        release_title: Its parsed title.
        known_titles: Every known title of the wanted movie.

    Returns:
        ``True`` when the release's distinct words and one known title's distinct
        words are each found in the other.
    """
    release_words = _title_words(release_title)
    # The only year a known title may leave out: the one the release states apart from its title.
    stated_year = _stated_years(release_name)
    release_words += _numbering_words(release_name)
    for title in known_titles:
        wanted_words = _title_words(title)
        if _covers_distinct(release_words, wanted_words, frozenset()) and _covers_distinct(
            wanted_words, release_words, stated_year
        ):
            return True
    return False


def _stated_years(release_name: str) -> frozenset[str]:
    """Return the years a release's name states, as words.

    Read from the name rather than from guessit's year: guessit reads
    ``Glass.Runner.2049.1080p`` as season 20 episode 49, and the name still states
    2049. A year-like word of the release's own title is among them, harmlessly: a
    known title's word that the release's title holds is found without being left out.

    Args:
        release_name: The release's whole name.

    Returns:
        The year-like words of the name, none when it states none.
    """
    return frozenset(word for word in re.split(r"[^0-9A-Za-z]+", release_name) if _YEAR_WORD.fullmatch(word))


def states_a_year(release_name: str, titles: Sequence[str | None]) -> bool:
    """Tell whether a film's release states a year, a year-like word of the film's own title aside.

    ``Mulan.MULTi.1080p`` states none, and nor does ``1917.MULTi.1080p`` for « 1917 »: nothing in such a name tells
    the film from another of the same title.

    Args:
        release_name: The release's whole name.
        titles: Every known title of the wanted film, empty entries ignored.

    Returns:
        ``True`` when the name holds a year its title does not, or its title's own a second time (``1984.1984``).
    """
    own = {word for title in titles if title for word in _title_words(title)}
    stated = [word for word in re.split(r"[^0-9A-Za-z]+", release_name) if _YEAR_WORD.fullmatch(word)]
    return any(word not in own or stated.count(word) > 1 for word in stated)


def _covers_distinct(words: Sequence[str], other: Sequence[str], droppable_years: frozenset[str]) -> bool:
    """Tell whether *other* holds every word of *words*, articles and the droppable years aside.

    The whole words are tried first: an article glued to its neighbour (« n'a »
    released as ``Na``) is found that way, and would be lost once dropped.

    Args:
        words: The words that must be found.
        other: The words they are looked for in.
        droppable_years: The year-like words of *words* that may be left out;
            any other year-like word is distinct (row 861).

    Returns:
        ``True`` when every distinct word of *words* is accounted for in *other*.
    """
    return _words_cover(words, other) or _words_cover(_distinct_words(words, droppable_years), other)


def _distinct_words(words: Sequence[str], droppable_years: frozenset[str]) -> list[str]:
    """Drop the words that do not tell one title from another: articles, and the droppable years.

    Args:
        words: Comparable words (:func:`_title_words`).
        droppable_years: The year-like words that may be dropped too.

    Returns:
        The words that are neither an article nor a droppable year, in order.
    """
    return [word for word in words if word not in _ARTICLE_WORDS and word not in droppable_years]


def _numbering_words(release_name: str, parsed_title: str = "") -> list[str]:
    """Return the part, volume or episode number guessit takes OUT of a release's title, as title words.

    ``Dune.Part.2`` is parsed as the title « Dune » and the part 2, ``Kill.Bill.Vol.1`` as « Kill Bill »
    and the volume 1: read by its parsed title alone, each would pass for the first film of its saga. A
    season and episode (``S01E02``) are no part of a film.

    Args:
        release_name: The release's whole name.
        parsed_title: The title the number is put back to: one it holds already is not said twice.

    Returns:
        ``["part", "2"]``, ``["vol", "1"]``, ``["episode", "5"]``, one after the other; empty when the
        name carries none or cannot be parsed.
    """
    try:
        info = _read_as_a_film(release_name)
    except Exception:  # noqa: BLE001 — fail-soft: no part read is no part
        return []
    season = info.get("season")
    numbered = {"part": info.get("part"), "vol": info.get("volume")}
    # guessit reads the year of ``Star.Wars.Episode.5.1980`` as a season too: that one is no season.
    if season is None or (isinstance(season, int) and _YEAR_WORD.fullmatch(str(season))):
        numbered["episode"] = info.get("episode")
    held = f" {' '.join(_title_words(parsed_title))} "
    return [
        text
        for word, number in numbered.items()
        if isinstance(number, int) and f" {word} {number} " not in held
        for text in (word, str(number))
    ]


def _words_apart(words: Sequence[str], other: Sequence[str]) -> list[str]:
    """Return the words of *words* that *other* does not hold, glued or split words aside.

    Read as :func:`_words_cover` reads them: the ``310`` of ``310.To.Yuma`` is the « 3 10 » of « 3:10 to
    Yuma », and ``10000`` the « 10,000 » of « 10,000 BC ».

    Args:
        words: Comparable words (:func:`_title_words`).
        other: The words they are looked for in.

    Returns:
        The words found neither alone nor joined to their neighbours, in order.
    """
    joins = {"".join(other[i : i + n]) for n in (1, 2, 3) for i in range(len(other) - n + 1)}
    held = {
        at
        for n in (1, 2, 3)
        for i in range(len(words) - n + 1)
        if "".join(words[i : i + n]) in joins
        for at in range(i, i + n)
    }
    return [word for i, word in enumerate(words) if i not in held]


def _numbers_apart(release_words: Sequence[str], wanted_words: Sequence[str]) -> tuple[frozenset[str], frozenset[str]]:
    """Return the numbers one title holds and the other lacks, years aside: what tells a saga's parts apart.

    Args:
        release_words: The release's comparable words (:func:`_title_words`).
        wanted_words: The wanted title's.

    Returns:
        ``(added, left_out)``: the release's own numbers, and those of the wanted title it does not hold. The
        same numbers in another order (« Fahrenheit 11/9 » for « Fahrenheit 9/11 ») are all on both sides. They
        are COUNTED: « Deuxième Volet, partie 1 » and « Deuxième Volet, partie 2 » both hold a 2, the second twice.
    """

    def numbers(words: Sequence[str]) -> list[str]:
        return [word for word in words if word.isdigit() and not _YEAR_WORD.fullmatch(word)]

    ours, theirs = numbers(release_words), numbers(wanted_words)
    if ours != theirs and sorted(ours) == sorted(theirs):
        return frozenset(ours), frozenset(theirs)
    more, fewer = Counter(ours) - Counter(theirs), Counter(theirs) - Counter(ours)
    return (
        frozenset(numbers(_words_apart(release_words, wanted_words))) | {word for word in more if word in theirs},
        frozenset(numbers(_words_apart(wanted_words, release_words))) | {word for word in fewer if word in ours},
    )


def _adds_a_year(release_title: str, wanted_title: str, year: int | None) -> bool:
    """Tell whether a release's title holds a year-like number the wanted title does not.

    ``Blade.Runner.2049`` is not « Blade Runner » (1982), though its name states no year. The film's own year,
    one year off or not, is no word of the title.

    Args:
        release_title: The release's title.
        wanted_title: One known title of the wanted movie.
        year: The wanted movie's year, or ``None``: nothing then tells a year from a title's number.

    Returns:
        ``True`` when the release's title holds such a number.
    """
    if year is None:
        return False
    added = _words_apart(_title_words(release_title), _title_words(wanted_title))
    return any(_YEAR_WORD.fullmatch(word) and abs(int(word) - year) > 1 for word in added)


#: A cut's name at the end of a title, in comparable words (:func:`_title_words`). guessit knows the usual
#: editions (``Directors.Cut``, ``Extended``) and takes them out itself; these it leaves in the title.
_CUT_NAME = re.compile(
    r"(?: (?:the|la|le))?"  # french-ok: matches French release titles
    r" (?:(?:final|assembly|rogue|ultimate|international|long|longer|original) cut"
    r"|redux"
    r"|version (?:longue|courte|integrale|originale|restauree|remasterisee|remastered|cinema|inedite)"
    r"|(?:\d+ )?(?:anniversary|final|definitive|integral) edition"
    r"|edition (?:\d+ )?(?:anniversaire|definitive|integrale|longue|restauree))$"
)


def _without_the_cut(release_title: str, known_titles: Sequence[str]) -> str:
    """Take the name of a cut off the end of a release's title: it tells no film from another.

    ``Apocalypse.Now.Final.Cut`` and ``Le.Bon.La.Brute.Et.Le.Truand.Version.Longue`` are the film itself, and
    their last words no sequel's subtitle. A name the wanted title bears (« The Final Cut ») stays.

    Args:
        release_title: The release's parsed title.
        known_titles: Every known title of the wanted movie.

    Returns:
        The title without the cut's name, or as given when it carries none.
    """
    words = " ".join(_title_words(release_title))
    cut = _CUT_NAME.search(words)
    if cut is None or any(cut.group().strip() in " ".join(_title_words(title)) for title in known_titles):
        return release_title
    return words[: cut.start()]


#: What stands between a film's name and its subtitle in a catalogue's title (« Thor : Ragnarok »).
_SUBTITLE_MARK = re.compile(r"\s*[:\u2013\u2014]\s*|\s+-\s+")


def _numbers_the_saga(release_title: str, wanted_title: str, *, year_stated: bool) -> bool:
    """Tell whether a release only puts its saga's number inside the wanted title, held in full.

    ``Thor.3.Ragnarok`` is « Thor : Ragnarok »: the film's own subtitle follows the number, so no other part is
    meant. Without a mark between the name and the subtitle, a last word alone may be parted from a name that a
    sequel numbers (``Fast.2.Furious``): the release must then state a year, which the guard's year check reads.

    Args:
        release_title: The release's parsed title.
        wanted_title: One known title of the wanted movie.
        year_stated: Whether the release states a year.

    Returns:
        ``True`` when the release is the wanted title, word for word, with one number inside it.
    """
    release_words, wanted_words = _title_words(release_title), _title_words(wanted_title)
    heads = [_title_words(wanted_title[: mark.start()]) for mark in _SUBTITLE_MARK.finditer(wanted_title)]
    for at, word in enumerate(release_words):
        if not word.isdigit() or _YEAR_WORD.fullmatch(word):
            continue
        head = release_words[: at - 1 if at and release_words[at - 1] in _PART_WORDS else at]
        rest = release_words[at + 1 :]
        if not head or not rest or not (year_stated or len(rest) > 1 or head in heads):
            continue
        if _words_cover([*head, *rest], wanted_words) and _words_cover(wanted_words, [*head, *rest]):
            return True
    return False


def _year_of_the_title(
    release_name: str, parsed_title: str, parsed_year: int | None, known_titles: Sequence[str], year: int
) -> tuple[str, int | None]:
    """Give back to the title the year-like word guessit took for the release's year.

    ``1917.MULTi.1080p`` and ``Wonder.Woman.1984.MULTi`` name no year: theirs is the title's own word. Read
    as the year of the release, it refused the right film (1917 is not 2019).

    Args:
        release_name: The release's whole name.
        parsed_title: Its parsed title.
        parsed_year: Its parsed year, or ``None``.
        known_titles: Every known title of the wanted movie.
        year: The wanted movie's year.

    Returns:
        ``(title, year)``, the year ``None`` when the name's only one is a word of the wanted title and
        cannot be the film's.
    """
    if parsed_year is None or abs(parsed_year - year) <= 1:
        return parsed_title, parsed_year
    word = str(parsed_year)
    if not any(word in _title_words(title) for title in known_titles) or _stated_years(release_name) != {word}:
        return parsed_title, parsed_year
    # A NAME MADE OF THE NUMBER ALONE (``1984``) is a film of that very name, never « Class 1984 ».
    if parsed_title == word and all(_title_words(title) != [word] for title in known_titles):
        return parsed_title, parsed_year
    if word in _title_words(parsed_title):
        return parsed_title, None
    leads = release_name.lstrip(" [(").startswith(word)
    return (f"{word} {parsed_title}" if leads else f"{parsed_title} {word}"), None


def _names_wanted_movie(
    release_name: str,
    parsed_title: str,
    parsed_year: int | None,
    known_titles: Sequence[str],
    year: int | None,
    *,
    both_titles_known: bool,
) -> bool:
    """Tell whether a release names the wanted movie, and not another part of its saga.

    The title must match a known title (:func:`_titles_match`), and:

    * the numbers contradict none of the titles it matches: a number on each side that the other lacks is
      another part (``Part.One`` for « Part Two »), whatever the year;
    * a number on one side only (``Back.in.Action.2025`` for « Back in Action 2 », ``Rocky.II`` for
      « Rocky »), save the number 1 (``Dune.Part.One`` is « Dune »), needs the film's EXACT year in the
      release: the first film is often one year before its sequel, inside the year tolerance. Not so where
      the release holds the film's whole title around its saga's number (:func:`_numbers_the_saga`);
    * so does a year-like number the release's title adds (:func:`_adds_a_year`) or leaves out;
    * so does a word on one side only (:func:`_told_apart_by_a_word`), be it a sequel's subtitle (``Wicked.2024``
      for « Wicked: For Good », ``Rocky.Balboa`` for « Rocky ») or a word before the title
      (``The.Amazing.Spider.Man`` for « Spider-Man »), when the follow's two titles are known: with its
      original title unknown, a localized subtitle the release drops is no evidence (« The Rookie : Le Flic de
      Los Angeles »). The name of a cut (:func:`_without_the_cut`) is no such word.

    With no wanted year only the contradiction is judged here; :func:`_names_title_word_for_word` does the rest.

    Args:
        release_name: The release's whole name.
        parsed_title: Its parsed title.
        parsed_year: Its parsed year, or ``None``.
        known_titles: Every known title of the wanted movie.
        year: The wanted movie's year, or ``None``.
        both_titles_known: Whether the follow's display and original titles are both known.

    Returns:
        ``True`` when the release may be the wanted movie.
    """
    parsed_title = _without_the_cut(parsed_title, known_titles)
    whole_title = " ".join([parsed_title, *_numbering_words(release_name, parsed_title)])
    release_words = _title_words(whole_title)
    matching = [t for t in known_titles if _titles_match(parsed_title, t) or _titles_match(whole_title, t)]
    differences = [_numbers_apart(release_words, _title_words(title)) for title in matching]
    if any(added and left_out for added, left_out in differences):
        return False
    exact_year = year is None or parsed_year == year
    for title, (added, left_out) in zip(matching, differences, strict=True):
        if exact_year or _numbers_the_saga(parsed_title, title, year_stated=parsed_year is not None):
            return True
        if (added | left_out) - {"1"} or _leaves_a_year_out(release_name, title, year):
            continue
        if _adds_a_year(whole_title, title, year):
            continue
        if both_titles_known and _told_apart_by_a_word(whole_title, title):
            continue
        return True
    return False


def _told_apart(title: str) -> list[str]:
    """Return the words of a title that tell films apart: neither an article nor a link word.

    Args:
        title: A release's title or a wanted title.

    Returns:
        The comparable words left, in order.
    """
    return [word for word in _title_words(title) if word not in _LINK_WORDS]


def _leaves_a_year_out(release_name: str, wanted_title: str, year: int | None) -> bool:
    """Tell whether a release leaves out the year-like word its film is named with.

    ``Wonder.Woman.MULTi`` is not « Wonder Woman 1984 ». The film's own year in its title (« Scrubs (2026) »)
    is no part of its name.

    Args:
        release_name: The release's whole name.
        wanted_title: One known title of the wanted movie.
        year: The wanted movie's year, or ``None``.

    Returns:
        ``True`` when the title holds a year-like word, other than the film's year, the name does not state.
    """
    named = {word for word in _title_words(wanted_title) if _YEAR_WORD.fullmatch(word) and word != str(year)}
    return bool(named - _stated_years(release_name))


def _told_apart_by_a_word(release_title: str, wanted_title: str) -> bool:
    """Tell whether a release's title and the wanted one differ by a word that tells films apart.

    ``Matrix`` is no more « The Matrix Reloaded » than ``Rocky.Balboa`` is « Rocky ». The words that only carry a
    part's number (``Dune.Part.One``) tell nothing, and the numbers and the years are compared on their own
    (:func:`_numbers_apart`, :func:`_adds_a_year`).

    Args:
        release_title: The release's title, its part's number included.
        wanted_title: One known title of the wanted movie.

    Returns:
        ``True`` when either holds a word the other does not, or more often (« Beetlejuice Beetlejuice »), a
        studio's name before the title aside.
    """
    release_words, wanted_words = _told_apart(release_title), _told_apart(wanted_title)
    while release_words and release_words[0] in _STUDIO_WORDS and release_words[0] not in wanted_words:
        release_words = release_words[1:]
        # « Marvel's » is released as ``Marvel.s``.
        if release_words[:1] == ["s"]:
            release_words = release_words[1:]
    apart = [*_words_apart(release_words, wanted_words), *_words_apart(wanted_words, release_words)]
    ours, theirs = Counter(release_words), Counter(wanted_words)
    apart += [word for word in ours.keys() & theirs.keys() if ours[word] != theirs[word]]
    return any(not word.isdigit() and word not in _PART_WORDS for word in apart)


def _titles_match(release_title: str, wanted_title: str) -> bool:
    """Tell whether a release's parsed title names the wanted title.

    Two conditions, case, accents and punctuation aside (:func:`_title_words`):

    * the rapidfuzz token-set score reaches :data:`_TITLE_SIMILARITY_THRESHOLD`
      — the raw comparison scored ``L Empire Lvmh`` vs ``L'empire LVMH`` 53 and
      rejected the right release (2026-12-12);
    * one title's words all appear in the other (:func:`_words_cover`): a
      release may drop words (``The Rookie`` for « The Rookie : Le Flic de Los
      Angeles ») but not change one — ``Les Gros Poissons`` scored 69 against
      « Les Groos » and was taken for its season 1 (2026-12-12);
    * a release that ADDS words keeps them a minority: its token-sort score
      reaches :data:`_EXTRA_WORDS_SIMILARITY_THRESHOLD` (``The Wicker Man`` for
      « Wicker », the year being the discriminator, but not ``Please Excuse My
      Younger Brothers`` for « Brothers »).

    Args:
        release_title: The release's parsed title.
        wanted_title: One known title of the wanted media.

    Returns:
        ``True`` when the release names the wanted title.
    """
    from rapidfuzz import fuzz  # noqa: PLC0415 — local import keeps module load light

    release_words = _title_words(release_title)
    wanted_words = _title_words(wanted_title)
    if fuzz.token_set_ratio(" ".join(release_words), " ".join(wanted_words)) < _TITLE_SIMILARITY_THRESHOLD:
        return False
    release_text, wanted_text = " ".join(release_words), " ".join(wanted_words)
    if _words_cover(release_words, wanted_words):
        return True
    return (
        _words_cover(wanted_words, release_words)
        and fuzz.token_sort_ratio(release_text, wanted_text) >= _EXTRA_WORDS_SIMILARITY_THRESHOLD
    )


#: Words a release may drop from the wanted title without changing which media it
#: names: the articles (``Camarades`` for « Les Camarades »). A year (« Scrubs
#: (2026) ») is the other one, tested apart.
_ARTICLE_WORDS = frozenset({"le", "la", "les", "l", "un", "une", "des", "the", "a", "an"})

#: The words two spellings of a film's title may differ by: the articles, and what « & » stands for.
_LINK_WORDS = _ARTICLE_WORDS | {"and", "et"}

#: What a release may put before a film's title without naming another film.
_STUDIO_WORDS = frozenset({"marvel", "marvels", "disney", "disneys", "pixar", "pixars", "dc", "dcs"})

#: A year a film can bear: the first were made in the 1890s.
_YEAR_WORD = re.compile(r"(?:18|19|20)\d\d")

#: A year a show can bear. « 1883 » is a show's name, never the year of one.
_SHOW_YEAR_WORD = re.compile(r"(?:19|20)\d\d")


def _drops_distinct_words(release_title: str, wanted_title: str) -> bool:
    """Tell whether a release is the wanted title cut short of its subtitle.

    A release that names only the first words of a longer title is the PARENT of
    what is wanted when the words it leaves out are a subtitle:
    ``The.Walking.Dead`` for « The Walking Dead: Daryl Dixon »,
    ``La.Casa.De.Papel`` for « La casa de papel : Corée ». An article or a year
    left out changes nothing, and neither do words dropped from the front
    (``Show`` for « Test Show »), which no parent show is made of.

    Args:
        release_title: The release's parsed title.
        wanted_title: One known title of the wanted media, matched by
            :func:`_titles_match`.

    Returns:
        ``True`` when the release's words are the first words of *wanted_title*
        and a word that is neither an article nor a year follows.
    """
    release_words = _title_words(release_title)
    wanted_words = _title_words(wanted_title)
    if wanted_words[: len(release_words)] != release_words:
        return False
    return any(
        word not in _ARTICLE_WORDS and not _SHOW_YEAR_WORD.fullmatch(word)
        for word in wanted_words[len(release_words) :]
    )


def _original_title_known(titles: Sequence[str | None] | None) -> bool:
    """Tell whether the caller resolved BOTH titles of the follow, display and original.

    The callers pass ``[title, original_title]``, ``None`` standing for a title
    not resolved yet. With the original title unknown, a follow holds only its
    localized title, whose subtitle a release often drops (``The.Rookie`` for
    « The Rookie : Le Flic de Los Angeles », #1252): a shorter release is then no
    evidence of a parent show, and the guard keeps it.

    Args:
        titles: The *titles* argument of the filter.

    Returns:
        ``True`` when at least two titles were given and none is empty.
    """
    return titles is not None and len(titles) >= 2 and all(titles)


def _names_wanted_title(
    parsed_title: str,
    parsed_year: int | None,
    known_titles: Sequence[str],
    year_wanted: bool,
    other_titles: Callable[[], Sequence[str]] | None = None,
) -> bool:
    """Tell whether a release's parsed identity names the wanted media.

    The title must match a known title (:func:`_titles_match`). When it matches
    only by leaving out words that tell the media apart (:func:`_drops_distinct_words`)
    and the wanted year is known and the follow's original title is known too
    (*year_wanted* carries both), the release must name a year: the year check
    that follows (movie year, season window) then decides whether it is the right
    one. A yearless release of the parent show, which a spin-off's title contains,
    proves nothing about the spin-off.

    Args:
        parsed_title: The release's parsed title.
        parsed_year: The release's parsed year, or ``None``.
        known_titles: Every known title of the wanted media.
        year_wanted: Whether the caller holds a year (movie) or window (season,
            episode) to check the release against, and the follow's original
            title is known (:func:`_original_title_known`).
        other_titles: Reads the other titles the provider knows the media by, or ``None``.

    Returns:
        ``True`` when the release may be the wanted media.
    """
    matching = [t for t in known_titles if _titles_match(parsed_title, t)]
    if not matching:
        return _bears_another_title(_title_words(parsed_title), other_titles)
    if parsed_year is not None or not year_wanted:
        return True
    return any(not _drops_distinct_words(parsed_title, t) for t in matching)


def _bears_another_title(words: Sequence[str], other_titles: Callable[[], Sequence[str]] | None) -> bool:
    """Tell whether a release's title is, WORD FOR WORD, another title the provider knows the media by.

    A follow holds two titles, the one shown and the original one, and a release may be named by a third:
    ``Frieren.Beyond.Journeys.End.S01.MULTI`` for « Frieren » (葬送のフリーレン), ``Beating.Hearts.2024.FRENCH``
    for « L'Amour ouf ». The provider lists it among its translations and aliases. They are many and some are
    loose, so nothing may be added or left out but an article. A name may carry two of them, one after the other
    (``Frieren.Beyond.Journeys.End.Sousou.no.Frieren.S01``), with « AKA » between them or not.

    Args:
        words: The release's title, in comparable words, its part's number included.
        other_titles: Reads the provider's titles, or ``None``.

    Returns:
        ``True`` when one of them is the release's title.
    """
    if other_titles is None or not words:
        return False
    known = [theirs for title in other_titles() if (theirs := _title_words(title))]

    def _is_one(part: Sequence[str]) -> bool:
        return any(
            _covers_distinct(part, theirs, frozenset()) and _covers_distinct(theirs, part, frozenset())
            for theirs in known
        )

    if _is_one(words):
        return True
    return any(
        _is_one(words[:cut]) and _is_one(words[cut + (words[cut] == "aka") :]) for cut in range(1, len(words) - 1)
    )


def _is_other_series(
    parsed_title: str,
    known_titles: Sequence[str],
    other_series: Callable[[str], bool | None] | None,
) -> bool:
    """Tell whether a release that names the followed show is another series' own title (row 798).

    A release may add words to the followed show's title: a season's subtitle
    (``Koh.Lanta.Cambodge``), a country (``Top.Chef.France``), a studio
    (``Marvels.Daredevil``), or the name of a spin-off (``Fear.The.Walking.Dead``
    for « The Walking Dead », ``NCIS.Sydney`` for « NCIS »). No spelling rule
    tells the last from the others; the provider's catalogue does: the release
    is refused only when its whole title is the exact title of ANOTHER series.
    A release that adds no word is the follow's own title and asks nothing; a
    catalogue that cannot be read (``None``) refuses nothing.

    Args:
        parsed_title: The release's parsed title, already matched to a known title.
        known_titles: Every known title of the followed series.
        other_series: The catalogue's answer for a title, or ``None`` to ask nothing.

    Returns:
        ``True`` when the catalogue says the release's title is another series'.
    """
    if other_series is None:
        return False
    release_words = _title_words(parsed_title)
    if any(_words_cover(release_words, _title_words(title)) for title in known_titles):
        return False
    return other_series(parsed_title) is True


def title_words(title: str) -> list[str]:
    """Split a title into the comparable words the identity guards read (:func:`_title_words`).

    Args:
        title: A release's parsed title or a catalogue title.

    Returns:
        The title's words, in order.
    """
    return _title_words(title)


def season_year_window(aired: Iterable[CatalogueEpisode], season: int) -> tuple[int, int] | None:
    """Return the years a release of *season* may carry, from the aired catalog.

    The low bound is the show's FIRST air year, not the season's: release names
    commonly carry the show's year (``Show.2010.S03`` for a season aired in
    2014). The high bound is the season's LAST air year: no release of the
    season can name a later year.

    Args:
        aired: The aired-catalog rows of the followed series (every season).
        season: The wanted season number.

    Returns:
        ``(first air year of the show, last air year of the season)``, or
        ``None`` when the catalog has no dated episode of *season*.
    """
    show_years: list[int] = []
    season_years: list[int] = []
    for row in aired:
        if row.air_date is None:
            continue
        show_years.append(row.air_date.year)
        if row.season == season:
            season_years.append(row.air_date.year)
    if not season_years:
        return None
    return min(show_years), max(season_years)


def _year_outside_window(
    parsed_year: int | None, year_window: tuple[int, int] | None, known_titles: Sequence[str]
) -> bool:
    """Tell whether a release's year refutes the wanted season.

    One year of tolerance either side absorbs the broadcast-vs-release drift.
    A release with no parseable year, or no window, is never refuted; nor is a
    year that is a word of a known title (« 1923 »: guessit reads the show's
    name as its year). Where the season's years are not known, a title that
    carries the show's own (« Doctor Who (2005) ») refutes any other: which of
    a season or of a namesake it is, nothing tells.

    Args:
        parsed_year: The release's year, as guessit parsed it.
        year_window: ``(first, last)`` from :func:`season_year_window`, or ``None``.
        known_titles: The wanted media's known titles.

    Returns:
        ``True`` when the release names a year outside the window.
    """
    if parsed_year is None or any(str(parsed_year) in re.findall(r"\d+", t) for t in known_titles):
        return False
    if year_window is None:
        own = show_year_of(known_titles)
        if own is None:
            return False
        year_window = own, own
    first, last = year_window
    return not (first - 1 <= parsed_year <= last + 1)


@lru_cache(maxsize=512)
def _read_as_a_film(release_name: str) -> dict[str, Any]:
    """Parse a release name with guessit, told that it names a film.

    Left to guess, it takes a film's own number for a season and episode, or for a date: ``Blade.Runner.2049``
    is « Blade Runner » season 20 episode 49, ``310.To.Yuma`` « To Yuma » season 3 episode 10, and
    ``Fahrenheit.9.11.2004`` the ninth of November 2004. A name marked as an episode's (``S01E02``) stays one.

    Args:
        release_name: The release's whole name.

    Returns:
        What guessit reads of it.
    """
    from guessit import guessit  # noqa: PLC0415 — heavy import, grab-path only

    return dict(guessit(release_name, {"type": "movie", "excludes": ["date", "country"]}))


#: What parts the two titles of a name that gives both (``Cidade.de.Deus.AKA.City.of.God``).
_ALSO_KNOWN_AS = re.compile(r"\s+(?:aka|a\W?k\W?a)\W?\s+", re.IGNORECASE)


@lru_cache(maxsize=512)
def _film_title_parts(release_name: str) -> tuple[str, str, int | None]:
    """Parse a film's release name into its title, the subtitle guessit sets apart, and its year.

    guessit gives what follows a dash as another title: ``Wicked.-.For.Good.2025`` is « Wicked » and « For Good ».
    Read by its title alone, the sequel passed for the first film. Words that stand elsewhere in the name
    (``Heat.1995.Pacino.De.Niro``) are no subtitle.

    Args:
        release_name: The release's whole name.

    Returns:
        ``(title, subtitle, year)``; the subtitle is empty when the name carries none.
    """
    title, year = _parse_release_identity(release_name, film=True)
    # A film of the 1890s: guessit reads no year before 1900 and leaves it at the end of the title.
    early = re.fullmatch(r"(.*\S)\W+(18\d\d)\W*", title)
    if year is None and early is not None:
        title, year = early.group(1), int(early.group(2))
    try:
        apart = _read_as_a_film(release_name).get("alternative_title")
    except Exception:  # noqa: BLE001 — fail-soft: no subtitle read is no subtitle
        apart = None
    subtitle = " ".join(str(one) for one in (apart if isinstance(apart, list) else [apart] if apart else []))

    def spaced(text: str) -> str:
        """Return a text's words, one space around each."""
        return f" {' '.join(re.findall(r'[^\W_]+', text))} "

    if spaced(f"{title} {subtitle}") not in spaced(release_name):
        subtitle = ""
    return title, subtitle, year


def _film_names(release_name: str, known_titles: Sequence[str], year: int | None) -> tuple[list[str], int | None]:
    """Return the titles a film's release can be read under, the whole one first, and its year.

    * The whole title: guessit's, the subtitle it set apart put back (:func:`_film_title_parts`). Where the
      name opens with a longer known title, that title: guessit cuts ``OSS.117.Alerte.Rouge.En.Afrique.Noire``
      at a word it takes for a language, ``South.Park.Bigger.Longer.and.Uncut`` at an edition's.
    * Each title of a name that gives two: « X AKA Y », or « X - Y » when both are known titles.
    * The title without its subtitle, where it is a known title whole and the name states the film's exact year:
      ``Alien.-.Le.Huitieme.Passager.1979`` is « Alien », its subtitle a translation no provider names.

    Args:
        release_name: The release's whole name.
        known_titles: Every known title of the wanted movie.
        year: The wanted movie's year, or ``None``.

    Returns:
        ``(titles, year)``; at least one title, ``year`` being ``None`` when the name carries none.
    """
    title, subtitle, parsed_year = _film_title_parts(release_name)
    whole = f"{title} {subtitle}" if subtitle else title
    held = len(_told_apart(whole))
    opened = [one for one in known_titles if len(_told_apart(one)) > held and _opens_with(release_name, one)]
    if opened:
        return [max(opened, key=len)], parsed_year
    names = [whole]
    halves = [half for half in _ALSO_KNOWN_AS.split(whole) if half.strip()]
    if len(halves) > 1:
        names += halves
    known = [_told_apart(one) for one in known_titles]
    if subtitle and _told_apart(title) in known:
        if _told_apart(subtitle) in known or (year is not None and parsed_year == year):
            names.append(title)
    return names, parsed_year


def _opens_with(release_name: str, title: str) -> bool:
    """Tell whether a release's name opens with a whole title, a word glued or split and an article aside.

    Args:
        release_name: The release's whole name.
        title: A known title.

    Returns:
        ``True`` when the name's first words are the title's (``Freddys`` for « Freddy's »).
    """
    for words_of in (_title_words, _told_apart):
        wanted = "".join(words_of(title))
        opening = ""
        for word in words_of(release_name):
            opening += word
            if len(opening) >= len(wanted):
                break
        if wanted and opening == wanted:
            return True
    return False


#: guessit takes ``US`` and ``UK`` for a country wherever they stand and cuts them out of the title:
#: ``The.Office.US.S03`` was read « The Office », refused for « The Office (US) », and ``THE.LAST.OF.US.S01``
#: « THE LAST OF ». The words of a title are compared, so none may be lost.
_COUNTRY_KEPT: Final[dict[str, Any]] = {"excludes": ["country"]}


def _parse_release_identity(release_title: str, *, film: bool = False) -> tuple[str, int | None]:
    """Parse a release name into ``(title, year)`` via guessit (fail-soft).

    Returns ``(raw_title, None)`` on any guessit failure so a parse error never
    drops a candidate on the year axis. A name with a year and no title is a
    title made of a number (``1923.S02…``): the year is its title, as the
    identity guard compares words and the raw name carries every tag.

    Args:
        release_title: The release name.
        film: Whether a film is wanted (:func:`_read_as_a_film`).

    Returns:
        ``(title, year)``; ``year`` is ``None`` when the name carries none.
    """
    try:
        from guessit import guessit  # noqa: PLC0415 — heavy import, grab-path only

        # A show's run of years is read as its first year, as the sorter reads it.
        info = _read_as_a_film(release_title) if film else guessit(one_year_named(release_title), _COUNTRY_KEPT)
        raw_year = info.get("year")
        # Any other run comes as a list: its last year, never « no year », which no year guard refutes.
        if isinstance(raw_year, list):
            raw_year = max(raw_year)
        parsed_year = int(raw_year) if isinstance(raw_year, int) else None
        fallback = str(parsed_year) if parsed_year is not None else release_title
        parsed_title = str(info.get("title") or fallback)
        return parsed_title, parsed_year
    except Exception:  # noqa: BLE001 — fail-soft: a parser hiccup must not drop a candidate
        return release_title, None


def release_year(release_name: str) -> int | None:
    """Read the year a show's release states.

    Args:
        release_name: The release's whole name.

    Returns:
        Its year, ``None`` when the name states none.
    """
    return _parse_release_identity(release_name)[1]


__all__ = [
    "DEFAULT_ACCEPTED_AUDIO",
    "RefusalCause",
    "Screened",
    "apply_hard_filters",
    "audio_tier_of",
    "filter_to_episode",
    "filter_to_movie",
    "filter_to_season",
    "former_title_named",
    "other_film_named",
    "refusal_of",
    "release_year",
    "screen",
    "season_year_window",
    "states_a_year",
    "title_words",
    "without_shows",
]
