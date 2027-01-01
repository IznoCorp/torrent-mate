"""Why a search refused the releases it found: the cause per profile demand, and the counts (row 857).

A search that finds releases and keeps none must say which demand of the quality
profile refused them, so the operator can change the profile. Each hard filter that
is a profile demand names its :class:`RefusalCause`; a concluded search stores a
:class:`SearchRefusals` on its wanted row (``wanted.last_search_refusals_json``,
migration 042): the raw count the trackers returned, the count per cause, and the
accepted audio the search ran with (the screen's sentence names what the profile
accepts, never guessed by the client).

Every filter that can refuse every release of a search names its cause: the hard filters
(``acquire/_filters.py``: the tracker's own identifier, its category, a cinema recording (``recorded``), a size its
resolution cannot have (``too_small``, ``undersized``), the resolution floor, the 3D
exclusion, the language, what the acquisition's own override keeps to (``source``, ``codec``, ``track``:
``acquire/profile_override.py``), the two cost limits of ``acquire/cost_limits.py``), the film-identity filter
(``title``, row 970), the season and episode filters (``not_the_season``, ``not_the_episode``: they count when nothing
else came back), the ranking's seeders minimum (``seeders``) and a replacement's floor (``not_better``,
row 1012: no release the ranking scores strictly above the copy in place), the copy in place itself
(``held_copy``), a release a former grab already took (``tried``), and a film whose title another film
bears, when no release states a year (``year``). Every cause has its words in the
catalogue (a test walks the enum). The two cost causes are worded with a figure the client cannot guess:
the ceiling in force and the trackers that refused, kept beside the counts as the accepted audio is.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Final, Literal, cast

from personalscraper.logger import get_logger

log = get_logger(__name__)

#: What a request asks, as ``wanted.kind`` holds it.
WantedKind = Literal["movie", "episode", "season"]


class RefusalCause(StrEnum):
    """Why a release was refused: a demand of the quality profile, or the identity of the wanted film."""

    #: No French audio (or no language the profile accepts): the name carries no accepted
    #: mark, the tracker's label proves none, and the medium is not French-original.
    LANGUAGE = "language"

    #: The release names ANOTHER film: its parsed title is not a known title of the wanted film, or its
    #: year is more than one off (the film-identity filter, ``filter_to_movie``). Counted for films alone.
    TITLE = "title"

    #: Not the whole season asked: another season, single episodes, a pack of several seasons, or another show.
    NOT_THE_SEASON = "not_the_season"

    #: Not the episode asked: another episode, a whole season, or another show.
    NOT_THE_EPISODE = "not_the_episode"

    #: Below the profile's resolution floor, or of a resolution the name does not tell while the profile
    #: requires a known one.
    RESOLUTION = "resolution"

    #: Not of a source this acquisition keeps to, or of a source its name does not tell (its own override).
    SOURCE = "source"

    #: Not of a video codec this acquisition keeps to, or of a codec its name does not tell (its own override).
    CODEC = "codec"

    #: French audio, and not one of the French tracks this acquisition keeps to (its own override).
    TRACK = "track"

    #: A stereoscopic-3D encode (Side-By-Side, Over-Under) the profile excludes.
    STEREO_3D = "stereo_3d"

    #: Fewer seeders than the ranking's minimum: every hard filter kept it, the swarm cannot serve it.
    SEEDERS = "seeders"

    #: No video is in it: filed by its tracker under a category that is none (audio, console, PC, books).
    NOT_VIDEO = "not_video"

    #: A disc image, or a disc's folders: no video file Plex would play.
    DISC = "disc"

    #: The medium's extras alone (a making-of, a bonus disc), without the medium.
    EXTRAS = "extras"

    #: Recorded in a cinema: a camera or telesync picture, or a sound taken there (CAM, HDTS, MD…).
    RECORDED = "recorded"

    #: Far too small for the resolution its name states, while the other releases of the film are those of a long one.
    TOO_SMALL = "too_small"

    #: Every release left is too light for the length of what it is to hold (the film, the episode, the season) at the
    #: resolution its name states: a fake, or a picture not worth it. The search keeps them for a person to pick from.
    UNDERSIZED = "undersized"

    #: Adult content: the tracker's adult category, or an unambiguous adult mark in the name.
    ADULT = "adult"

    #: The tracker attaches the TMDB id of ANOTHER medium than the wanted one (a remake, a namesake).
    IDENTITY = "identity"

    #: Above the size ceiling of what is asked (``acquire/cost_limits.py``), or of a size the tracker does not state.
    OVER_SIZE = "over_size"

    #: Offered by a tracker listed freeleech-only (``acquire.freeleech_only_trackers``) and not freeleech:
    #: counted, or the tracker did not say (unknown is never free).
    NOT_FREELEECH = "not_freeleech"

    #: A replacement's want (row 1012): every filter kept the release, and the ranking does not score it
    #: strictly above the copy in place. A worse release, or an identical one, never replaces a film.
    NOT_BETTER = "not_better"

    #: A replacement's want: scored above the copy in place, and set aside by the acquisition's own profile alone.
    BETTER_OFF_PROFILE = "better_off_profile"

    #: A replacement's want: the release IS the copy in place, the one its torrent brought or the same on
    #: another tracker. It says nothing of its quality nor of its seeders: there is nothing to take from it.
    HELD_COPY = "held_copy"

    #: Every filter kept the release and people share it, but a former grab of this request took it already and it
    #: failed. It is not taken again.
    TRIED = "tried"

    #: The same, of a release that did not fail: its torrent, or its files, were removed by somebody. It is not taken
    #: again by itself.
    REMOVED = "removed"

    #: Nothing left states a year, and the catalogue knows another film of the wanted film's very title: which of
    #: the two a release is, its name does not tell. The search keeps them for a person to pick from.
    YEAR = "year"


#: The causes of a release the request took before, which is not taken again.
TAKEN_CAUSES: Final = frozenset({RefusalCause.TRIED, RefusalCause.REMOVED})

#: The causes a change of the acquisition's profile may lift: the demands of its floor, its audio, its override, and
#: the releases kept for a person's pick. « Not better » is not one: the general ranking alone says it.
PROFILE_CAUSES: Final = frozenset(
    {
        RefusalCause.LANGUAGE,
        RefusalCause.RESOLUTION,
        RefusalCause.SOURCE,
        RefusalCause.CODEC,
        RefusalCause.TRACK,
        RefusalCause.BETTER_OFF_PROFILE,
        RefusalCause.YEAR,
        RefusalCause.UNDERSIZED,
    }
)

#: The demands a person set: those of the profile, the 3D it excludes, and the two cost limits.
_DEMANDS: Final = (PROFILE_CAUSES - {RefusalCause.YEAR, RefusalCause.UNDERSIZED}) | {
    RefusalCause.STEREO_3D,
    RefusalCause.OVER_SIZE,
    RefusalCause.NOT_FREELEECH,
}

#: The causes whose releases the search keeps for a person to pick from, and the engine never takes.
PICK_CAUSES: Final = frozenset({RefusalCause.YEAR, RefusalCause.UNDERSIZED})


@dataclass(frozen=True)
class EpisodesAlone:
    """What a season's search that took no pack also read: the wanted episodes it would take one by one.

    Said to a person, who alone may turn the season's request into them (the operator, 2027-01-01).

    Attributes:
        found: The wanted episodes a release of the search would be taken for, by the one selection.
        missing: The other wanted episodes, sorted.
        causes: How many releases of the missing episodes each filter refused; empty when the search read none of
            them.
        until: When the season's request goes on by episodes by itself, epoch seconds.
    """

    found: tuple[int, ...]
    missing: tuple[int, ...] = ()
    causes: Mapping[RefusalCause, int] = field(default_factory=dict)
    until: int = field(kw_only=True)

    def to_data(self) -> dict[str, object]:
        """Encode it for the refusals' JSON.

        Returns:
            The object.
        """
        return {
            "found": list(self.found),
            "missing": list(self.missing),
            "causes": {cause.value: count for cause, count in self.causes.items()},
            "until": self.until,
        }

    @classmethod
    def from_data(cls, data: object) -> EpisodesAlone | None:
        """Decode what :meth:`to_data` wrote.

        Args:
            data: The object, or ``None``.

        Returns:
            It; ``None`` when there is none.
        """
        if not isinstance(data, dict) or not data.get("found"):
            return None
        return cls(
            found=tuple(int(one) for one in data["found"]),
            missing=tuple(int(one) for one in data.get("missing") or ()),
            causes={
                RefusalCause(name): int(count)
                for name, count in dict(data.get("causes") or {}).items()
                if name in RefusalCause._value2member_map_
            },
            until=int(data.get("until") or 0),
        )


@dataclass(frozen=True)
class SearchRefusals:
    """What one concluded search found and why it kept none of it, or what it left beside the release it kept.

    Attributes:
        raw: How many releases the trackers returned for the query that stood, before
            any filter. Another episode or season of the show answers another request and is
            counted only when nothing answered this one.
        causes: How many of them each filter refused.
        accepted_audio: The audio tiers the search accepted (``VF``, ``VOSTFR``,
            ``VO``), as the profile or the overlay held them at the search.
        max_release_size_gb: The size ceiling the search ran under, in decimal gigabytes, when it
            refused a release for its size; ``None`` otherwise.
        max_release_size_for: What that ceiling is the ceiling of; ``None`` with none, and for a search stored when
            one ceiling held for everything.
        freeleech_only_trackers: The trackers whose releases the search refused for not being
            freeleech, sorted; empty when it refused none for that.
        unanswered_trackers: The trackers that did not answer the search that kept a release, sorted: what they
            hold was not compared. Empty when all answered.
        alone: On a season's search that took no pack, the wanted episodes it would take one by one; ``None``
            when it would take none, and for a film or an episode.
    """

    raw: int
    causes: Mapping[RefusalCause, int] = field(default_factory=dict)
    accepted_audio: tuple[str, ...] = ()
    max_release_size_gb: float | None = None
    max_release_size_for: WantedKind | None = None
    freeleech_only_trackers: tuple[str, ...] = ()
    unanswered_trackers: tuple[str, ...] = ()
    alone: EpisodesAlone | None = None

    @property
    def leaves_a_pick(self) -> bool:
        """Whether releases are kept for a person to pick from (:data:`PICK_CAUSES`).

        Returns:
            ``True`` from the search that found the doubt until the next one that concludes.
        """
        return not PICK_CAUSES.isdisjoint(self.causes)

    @property
    def only_tried(self) -> bool:
        """Whether all that was found of the medium was taken before, one of them at least having failed (``tried``).

        Returns:
            ``True`` when nothing else was refused, but releases of another film.
        """
        causes = self.causes.keys() - {RefusalCause.TITLE}
        return RefusalCause.TRIED in causes and causes <= TAKEN_CAUSES

    @property
    def only_removed(self) -> bool:
        """Whether all that was found of the medium was taken before, then removed by somebody (``removed``).

        Returns:
            ``True`` when nothing else was refused, but releases of another film.
        """
        return self.causes.keys() - {RefusalCause.TITLE} == {RefusalCause.REMOVED}

    @property
    def demand(self) -> str | None:
        """What a person can change for a search that took nothing, as the push names it (``RefusedBy``).

        Returns:
            ``pick`` when the releases wait for their choice; the demand of the profile, or the cost limit, that alone
            refused every release of the medium; ``several`` when it shares them with another cause. ``None`` when no
            such demand refused one, or when a release passed them all: no better than the copy in place, or already
            tried.
        """
        if self.leaves_a_pick:
            return "pick"
        if self.alone is not None:
            # Nothing of the profile is to change: the episodes are there to take.
            return None
        causes = self.causes.keys() - {RefusalCause.TITLE, RefusalCause.IDENTITY}
        if causes & ({RefusalCause.NOT_BETTER, RefusalCause.HELD_COPY} | TAKEN_CAUSES) or not causes & _DEMANDS:
            return None
        sole = next(iter(causes))
        return "several" if len(causes) > 1 or sole is RefusalCause.BETTER_OFF_PROFILE else sole.value

    def of_unconcluded_search(self) -> SearchRefusals | None:
        """What the search that did not conclude refused by itself, without the doubt an earlier one left.

        Returns:
            The refusals without :data:`PICK_CAUSES`; ``None`` when nothing else is left of them.
        """
        if not self.leaves_a_pick:
            return self
        causes = {cause: count for cause, count in self.causes.items() if cause not in PICK_CAUSES}
        return replace(self, causes=causes) if causes else None

    def to_json(self) -> str:
        """Encode the refusals for ``wanted.last_search_refusals_json``.

        Returns:
            The JSON text: ``{"raw": N, "causes": {"language": n}, "accepted_audio": ["VF"]}``, with
            ``max_release_size_gb``, ``max_release_size_for`` and ``freeleech_only_trackers`` when a
            cost limit refused a release, and
            ``unanswered_trackers`` when one did not answer.
        """
        data: dict[str, object] = {
            "raw": self.raw,
            "causes": {cause.value: count for cause, count in self.causes.items()},
            "accepted_audio": list(self.accepted_audio),
        }
        if self.max_release_size_gb is not None:
            data["max_release_size_gb"] = self.max_release_size_gb
        if self.max_release_size_for is not None:
            data["max_release_size_for"] = self.max_release_size_for
        if self.freeleech_only_trackers:
            data["freeleech_only_trackers"] = list(self.freeleech_only_trackers)
        if self.unanswered_trackers:
            data["unanswered_trackers"] = list(self.unanswered_trackers)
        if self.alone is not None:
            data["alone"] = self.alone.to_data()
        return json.dumps(data)

    @classmethod
    def from_json(cls, blob: str | None) -> SearchRefusals | None:
        """Decode a stored refusal, fail-soft.

        Args:
            blob: The column's text, or ``None``.

        Returns:
            The refusals; ``None`` for no text, or a text that does not decode (logged): a
            corrupt cell must not break the read of the whole follow. A cause this code no
            longer knows is dropped. A text written before the cost limits holds no ceiling
            and no tracker; one written before the unanswered trackers were kept names none.
        """
        if blob is None:
            return None
        try:
            data = json.loads(blob)
            causes: dict[RefusalCause, int] = {}
            for name, count in dict(data.get("causes") or {}).items():
                if name in RefusalCause._value2member_map_:
                    causes[RefusalCause(name)] = int(count)
            ceiling, asked = data.get("max_release_size_gb"), data.get("max_release_size_for")
            return cls(
                raw=int(data["raw"]),
                causes=causes,
                accepted_audio=tuple(str(tier) for tier in data.get("accepted_audio") or ()),
                max_release_size_gb=None if ceiling is None else float(ceiling),
                max_release_size_for=cast("WantedKind", asked) if asked in ("movie", "episode", "season") else None,
                freeleech_only_trackers=tuple(str(name) for name in data.get("freeleech_only_trackers") or ()),
                unanswered_trackers=tuple(str(name) for name in data.get("unanswered_trackers") or ()),
                alone=EpisodesAlone.from_data(data.get("alone")),
            )
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            log.warning("acquire.refusals.undecodable", error=str(exc))
            return None


def with_kept_pick(refusals: SearchRefusals | None, before: SearchRefusals | None) -> SearchRefusals | None:
    """Carry over a search that did not conclude the doubt its row's kept releases were left for.

    Such a search leaves the stored releases as they were: why they wait for a person stays true of them.

    Args:
        refusals: What this search refused; ``None`` when it read nothing.
        before: What the row held.

    Returns:
        *refusals*, with *before*'s count of its :data:`PICK_CAUSES` when it held one.
    """
    if before is None or not before.leaves_a_pick:
        return refusals
    doubt = {cause: count for cause, count in before.causes.items() if cause in PICK_CAUSES}
    if refusals is None:
        return SearchRefusals(raw=before.raw, causes=doubt, accepted_audio=before.accepted_audio)
    return replace(refusals, causes={**refusals.causes, **doubt})


__all__ = ["PICK_CAUSES", "PROFILE_CAUSES", "EpisodesAlone", "RefusalCause", "SearchRefusals", "with_kept_pick"]
