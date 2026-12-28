"""The ``acquisition`` tag's follow bodies, from the contract's ``Follow``, ``FollowCompleteness`` and the writes.

A property the contract leaves out of its required set and does not make nullable (a show's ``aired`` and
``owned``) is never assigned on a film, nor on a show whose count is unknown, and the routes serialise a
``Follow`` with ``response_model_exclude_unset``: a film's follow carries no show counts at all, while every
required property, null included, is always assigned.

The follow is named on the wire by the medium's key, ``<provider>:<providerId>`` (O-1 A), parsed by
:meth:`~personalscraper.app.acquisition.model.AcquisitionKey.parse`; no body here carries a title as an identity.
"""

from __future__ import annotations

from typing import Annotated, Any, Final, Literal, get_args

from pydantic import Field, SerializerFunctionWrapHandler, WithJsonSchema, model_serializer

from personalscraper.app.acquisition.completeness import (
    Completeness,
    EpisodeCompleteness,
    SeasonCompleteness,
)
from personalscraper.app.acquisition.follows import (
    AccountRef,
    AskCounts,
    ChosenProfile,
    FollowView,
    ProfileOverride,
    RefusalCause,
    RefusedSearch,
    binary_gigabytes,
)
from personalscraper.app.acquisition.model import UNSET, QualityFloor
from personalscraper.app.acquisition.owned_copy import ProfileInForce
from personalscraper.app.acquisition.states import EpisodeState, FollowStatus
from personalscraper.core.identity import MediaRef
from personalscraper.http_v1.contract import ContractModel
from personalscraper.http_v1.models.media import ProviderIdValue

#: How long a follow is « fresh » after it was made: the interface marks it and sorts it first. The
#: contract's ``Follow.fresh`` describes it as 24 hours (K3-G17, chosen on recommendation, no ruling
#: gives it); this constant is the one value, and the tests pin both sides of it.
FRESH_WINDOW_SECONDS: Final = 24 * 60 * 60

#: The wire's names of the quality floors the contract's profile enum lists.
QualityProfile = Literal["720p", "1080p", "2160p"]

#: The contract's ``ChosenProfile`` floor: a floor, or ``null`` for the default — ``null`` is a MEMBER
#: of its enum, which pydantic writes as a second branch.
ProfileOrDefault = Annotated[
    QualityProfile | None,
    WithJsonSchema({"type": ["string", "null"], "enum": ["720p", "1080p", "2160p", None]}),
]


#: What one acquisition may keep to or prefer, as ``acquire/desired.py`` offers it (a test holds the two together).
SourceName = Literal["BluRay", "WEB-DL", "WEBRip", "HDTV", "DVDRip"]
CodecName = Literal["x265", "x264", "AV1"]
TrackName = Literal["MULTI", "VFF", "VFQ", "VF"]


def floor_of(profile: QualityProfile | None) -> QualityFloor | None:
    """The floor a wire profile names.

    Args:
        profile: ``"720p"``, ``"1080p"``, ``"2160p"`` or ``None`` (the default profile).

    Returns:
        The floor, ``None`` for the default.
    """
    return None if profile is None else QualityFloor(int(profile.removesuffix("p")))


def profile_of(floor: QualityFloor | None) -> QualityProfile | None:
    """The wire profile a floor is served as.

    Args:
        floor: The floor, or ``None``.

    Returns:
        ``"720p"``, ``"1080p"``, ``"2160p"`` or ``None``.
    """
    if floor is None:
        return None
    profile: QualityProfile = f"{int(floor)}p"  # type: ignore[assignment]  # the enum holds exactly 720, 1080, 2160
    return profile


def _ids(ref: MediaRef) -> dict[str, int | str]:
    """A medium's provider ids as the wire carries them: TVDB and TMDB integers, IMDb text.

    Args:
        ref: The follow's ids, at least one set.

    Returns:
        The ids that are set.
    """
    ids: dict[str, int | str] = {}
    if ref.tvdb_id is not None:
        ids["tvdb"] = ref.tvdb_id
    if ref.tmdb_id is not None:
        ids["tmdb"] = ref.tmdb_id
    if ref.imdb_id is not None:
        ids["imdb"] = ref.imdb_id
    return ids


#: An audio tier a quality profile may accept (``acquire.accepted_audio``, row 857).
AudioTierName = Literal["VF", "VOSTFR", "VO"]

#: The tiers :data:`AudioTierName` names, for the membership test.
_AUDIO_TIERS: Final = frozenset(get_args(AudioTierName))


#: The contract's ``HeldPick``: why the release a person picked was not taken, while its row is held for that pick.
HeldPick = Literal["gone", "failed", "over_size", "not_freeleech", "not_better", "off_profile"]
#: The contract's ``GrabFailure``: why a request still waits after a grab.
GrabFailure = Literal[
    "fetch_failed",
    "client_refused",
    "key_refused",
    "already_in_client",
    "unverifiable",
    "no_seeders",
    "trackers_silent",
    "gone_from_client",
    "switched",
    "failed",
]


class _SetAlone(ContractModel):
    """A body that holds only what is set."""

    @model_serializer(mode="wrap")
    # NO RETURN ANNOTATION ON PURPOSE: one would replace the body's schema in the contract with a bare object.
    def _omit_unset(self, handler: SerializerFunctionWrapHandler):  # type: ignore[no-untyped-def]
        """Leave a field nothing sets out of the body: the contract names no null there.

        Args:
            handler: Pydantic's own serialisation of the model.

        Returns:
            The body, its values alone.
        """
        return {name: value for name, value in handler(self).items() if value is not None}


class PreferencesModel(_SetAlone):
    """The contract's ``ProfilePreferences``: the value one acquisition puts first, by criterion.

    Attributes:
        resolution: The resolution put first.
        source: The source put first.
        codec: The video codec put first.
        language: The French audio track put first.
    """

    resolution: QualityProfile | None = None
    source: SourceName | None = None
    codec: CodecName | None = None
    language: TrackName | None = None


class ProfileOverrideModel(_SetAlone):
    """The contract's ``ProfileOverride``: what one acquisition changes in the quality profile, for itself alone.

    A field left out follows the profile, its later edits included.

    Attributes:
        sources: The sources kept.
        codecs: The video codecs kept.
        tracks: The French audio tracks kept.
        prefers: The values put first, by criterion.
    """

    sources: Annotated[list[SourceName], Field(min_length=1)] | None = None
    codecs: Annotated[list[CodecName], Field(min_length=1)] | None = None
    tracks: Annotated[list[TrackName], Field(min_length=1)] | None = None
    prefers: PreferencesModel | None = None

    def to_engine(self) -> ProfileOverride:
        """The override as the engine reads it.

        Returns:
            The override; the empty one for a body that changes nothing.
        """
        prefers = {} if self.prefers is None else self.prefers.model_dump(exclude_none=True)
        return ProfileOverride(
            sources=frozenset(self.sources or ()),
            codecs=frozenset(self.codecs or ()),
            tracks=frozenset(self.tracks or ()),
            prefers=prefers,
        )


class ProfileInForceModel(ContractModel):
    """The contract's ``ProfileInForce``: the profile a film is searched under, which a confirmation shows and fixes.

    Attributes:
        floor: The resolution floor in force, ``null`` for none.
        subtitles_accepted: Whether a release subtitled in French is taken as well.
        override: What the film changes in the profile for itself; empty when nothing.
    """

    floor: ProfileOrDefault
    subtitles_accepted: bool
    override: ProfileOverrideModel

    @classmethod
    def from_profile(cls, profile: ProfileInForce) -> ProfileInForceModel:
        """Map a profile in force.

        Args:
            profile: The service's profile.

        Returns:
            The body.
        """
        return cls(
            floor=profile_of(profile.floor),
            subtitles_accepted=profile.subtitles_accepted,
            override=ProfileOverrideModel(**profile.override.to_dict()),
        )

    def shown(self) -> ProfileInForce:
        """The profile as the service compares it.

        Returns:
            The profile.
        """
        return ProfileInForce(
            floor=floor_of(self.floor), subtitles_accepted=self.subtitles_accepted, override=self.override.to_engine()
        )


class ReplacedCopyModel(ContractModel):
    """The contract's ``ReplacedCopy``: what is known of the film copy a replacement would replace.

    Attributes:
        resolution: Its frame size; left out when its streams were never read.
        source: The source its file's name tells; left out when it tells none.
        confirmed: The film's profile when its replacement was confirmed, which bounds what it takes.
        confirmable: The profile in force is another one, and the replacement may be confirmed again under it.
    """

    resolution: str | None = None
    source: str | None = None
    confirmed: ProfileInForceModel
    confirmable: bool


class RefusalCountModel(ContractModel):
    """The contract's ``RefusalCount``: how many releases one demand of the quality profile refused.

    Attributes:
        cause: The demand that refused them.
        count: How many it refused.
    """

    cause: RefusalCause
    count: int


class SearchRefusalsModel(ContractModel):
    """The contract's ``SearchRefusals``: what a concluded search found and why it kept none (row 857).

    Attributes:
        raw_count: How many releases the trackers returned for the query that stood, before any filter.
        causes: How many each demand of the quality profile refused; empty when the trackers returned
            nothing, or no demand named its cause. A release refused by a filter that names no cause yet
            is counted in ``raw_count`` alone.
        accepted_audio: The audio the search accepted, as the profile or the overlay held it then: the
            sentence that names the language cause says what the profile accepts.
        max_release_size_gigabytes: The size ceiling the search ran under, in binary gigabytes;
            left out when no release was refused for its size.
        freeleech_only_trackers: The trackers whose releases were refused for not being freeleech;
            left out when none was.
        season: The season of the row searched; left out for a film.
        episode: The episode of the row searched; left out for a film or a season row.
        searched_at: When the search ran, epoch seconds; left out when the row holds no date.
    """

    raw_count: int
    causes: list[RefusalCountModel]
    accepted_audio: list[AudioTierName]
    max_release_size_gigabytes: float | None = None
    freeleech_only_trackers: list[str] | None = None
    season: int | None = None
    episode: int | None = None
    searched_at: int | None = None

    @classmethod
    def from_refusals(cls, refused: RefusedSearch) -> SearchRefusalsModel:
        """Map a refused search.

        Args:
            refused: The follow's latest refused search, with its row and hour.

        Returns:
            The body; an audio tier this contract does not name is left out, and so is a row or an hour
            the search does not hold, a ceiling that refused nothing and an empty list of trackers.
        """
        refusals = refused.refusals
        # Typed apart: the ints of the row and the hour were one type, the ceiling and the trackers are others.
        placed: dict[str, Any] = {
            name: value
            for name, value in (
                (
                    "max_release_size_gigabytes",
                    # Stored in decimal gigabytes, told in the binary ones every size of the interface is in.
                    None if refusals.max_release_size_gb is None else binary_gigabytes(refusals.max_release_size_gb),
                ),
                ("freeleech_only_trackers", list(refusals.freeleech_only_trackers) or None),
                ("season", refused.season),
                ("episode", refused.episode),
                ("searched_at", refused.searched_at),
            )
            if value is not None
        }
        accepted: list[AudioTierName] = [tier for tier in refusals.accepted_audio if tier in _AUDIO_TIERS]  # type: ignore[misc]  # narrowed by the membership test
        return cls(
            raw_count=refusals.raw,
            causes=[RefusalCountModel(cause=cause, count=count) for cause, count in refusals.causes.items()],
            accepted_audio=accepted,
            **placed,
        )


class AccountRefModel(ContractModel):
    """The contract's ``AccountRef``: an account named by another answer, a requester.

    Attributes:
        id: The account's key.
        name: Its display name; the one it had, once deleted.
        removed: True for a deleted account; left out for any other.
    """

    id: str
    name: str
    removed: bool | None = None

    @classmethod
    def from_ref(cls, ref: AccountRef) -> AccountRefModel:
        """Map a requester.

        Args:
            ref: The service's requester.

        Returns:
            The body.
        """
        return cls(id=ref.id, name=ref.name, removed=True) if ref.removed else cls(id=ref.id, name=ref.name)


class AskCountsModel(ContractModel):
    """The contract's ``AskCounts``: a follow's waiting wanted rows counted per outcome of their last search.

    Attributes:
        found_nothing: Rows whose last search concluded that no release is there.
        all_filtered: Rows whose last search found releases and the quality profile rejected every one.
        inconclusive: Rows searched whose last search concluded nothing (an outage, a broken key, an API error).
        not_searched: Rows the search pass never took.
    """

    found_nothing: int
    all_filtered: int
    inconclusive: int
    not_searched: int

    @classmethod
    def from_counts(cls, counts: AskCounts) -> AskCountsModel:
        """Map a follow's counts.

        Args:
            counts: The service's counts.

        Returns:
            The body.
        """
        return cls(
            found_nothing=counts.found_nothing,
            all_filtered=counts.all_filtered,
            inconclusive=counts.inconclusive,
            not_searched=counts.not_searched,
        )


class FollowModel(ContractModel):
    """The contract's ``Follow``: a medium followed, as the signed-in account reads it.

    Attributes:
        title: The title.
        kind: ``movie`` or ``show``.
        year: The year, ``None`` when unknown. The contract also lets a string through (the maquette's own
            mocks hold one); the service serves an integer or ``None``.
        status: The acquisition status token.
        show_status: Whether the show is still running, ``None`` for a film.
        added_at: Unix-epoch seconds the follow was made.
        next_air_date: ISO date of the next release, ``None`` when none is known.
        searches: How many searches have run for it.
        next_search_at: The search pass that takes one of its waiting rows again, epoch seconds; left out when
            none waits on a search, one was never searched (the next pass takes it), the follow is paused, or no
            scheduled pass will run.
        all_filtered: A waiting row's last search found releases and the quality profile rejected every one; left
            out otherwise.
        search_inconclusive: A waiting row was searched and the search concluded nothing about what the trackers
            hold (an outage, a broken key, an API error); left out otherwise.
        search_key_refused: A waiting row's last search was refused by every tracker for the identifier given;
            left out otherwise.
        ask_counts: Its waiting wanted rows counted per outcome of their last search; left out when none waits.
        owned: A show's episodes held; unassigned on a film.
        aired: A show's episodes aired; unassigned on a film.
        fresh: Made recently enough to be marked as such.
        ids: The medium's provider ids.
        poster: The poster's address, ``None`` when none is known.
        requesters: Who asked for it.
        own_quality: The floor the caller set, ``None`` when none.
        quality: The floor in force, ``None`` when none is set.
        own_paused: Whether the caller asked for a pause.
        paused: Whether the follow is paused in force.
        search_refusals: What the latest concluded search of a row waiting on a search found and why it kept
            none (row 857); left out when no waiting row's search concluded.
        replacing: A film follow replaces the copy the library holds, from the ask until the replacement ends
            (row 1012); left out otherwise.
        search_set_aside: What the latest search that kept a release refused beside it, while that release is
            offered or taken and not yet filed; left out when it refused none.
        pick_held: Why the release a person picked for one of its rows was not taken, while that row waits to be
            taken again; left out when no row is held for a pick.
        release_date: A film's release date while it is ahead and nothing was found nor taken for it, the follow
            paused or not (row 813); left out otherwise.
        release_undated: The provider announces the film and names no date; left out otherwise.
        subtitles_accepted: This acquisition also takes a release subtitled in French; left out otherwise.
        profile_override: What this acquisition changes in the quality profile for itself; left out when nothing.
        refused_by_profile: How many of its requests a change of the profile searches again; left out when none.
        replaced_copy: The copy in place a film's replacement is compared with; left out for any other follow.
        grab_failed: Why one of its requests still waits after a grab; left out when none does.
    """

    title: str
    kind: str
    year: int | str | None
    status: FollowStatus
    show_status: str | None
    added_at: float
    next_air_date: str | None
    searches: int
    next_search_at: float | None = None
    all_filtered: bool | None = None
    search_inconclusive: bool | None = None
    search_key_refused: bool | None = None
    ask_counts: AskCountsModel | None = None
    owned: int | None = None
    aired: int | None = None
    fresh: bool | None = None
    ids: dict[str, ProviderIdValue]
    poster: str | None
    requesters: list[AccountRefModel] | None = None
    own_quality: str | None = None
    quality: str | None = None
    own_paused: bool | None = None
    paused: bool | None = None
    search_refusals: SearchRefusalsModel | None = None
    replacing: bool | None = None
    search_set_aside: SearchRefusalsModel | None = None
    pick_held: HeldPick | None = None
    release_date: str | None = None
    release_undated: bool | None = None
    subtitles_accepted: bool | None = None
    profile_override: ProfileOverrideModel | None = None
    refused_by_profile: int | None = None
    replaced_copy: ReplacedCopyModel | None = None
    grab_failed: GrabFailure | None = None

    @classmethod
    def from_view(cls, view: FollowView, now: float) -> FollowModel:
        """Map a follow as its reader sees it; a film's show counts stay unassigned.

        Args:
            view: The service's view.
            now: The epoch the answer is made at, which ``fresh`` is read against.

        Returns:
            The body.
        """
        # Integers in the contract: a count the service does not know (no aired catalogue cached) is left unassigned.
        counts = {"owned": view.owned, "aired": view.aired} if view.kind == "show" else {}
        shows_only: dict[str, Any] = {name: count for name, count in counts.items() if count is not None}
        # Left out, not null, where no search is due: the answer is read with ``exclude_unset``.
        due: dict[str, Any] = {} if view.next_search_at is None else {"next_search_at": view.next_search_at}
        # Left out, not false, where the profile rejected nothing: the same reading.
        filtered: dict[str, Any] = {"all_filtered": True} if view.all_filtered else {}
        # Left out, not false, where the search concluded: the same reading.
        inconclusive: dict[str, Any] = {"search_inconclusive": True} if view.search_inconclusive else {}
        if view.search_key_refused:
            inconclusive["search_key_refused"] = True
        # Left out, not null, where no row waits on a search: the same reading.
        asks: dict[str, Any] = (
            {} if view.ask_counts is None else {"ask_counts": AskCountsModel.from_counts(view.ask_counts)}
        )
        # Left out, not null, where no waiting row's search concluded: the same reading.
        refused: dict[str, Any] = (
            {}
            if view.search_refusals is None
            else {"search_refusals": SearchRefusalsModel.from_refusals(view.search_refusals)}
        )
        # Left out, not false, where no replacement is asked: the same reading.
        replacing: dict[str, Any] = {"replacing": True} if view.replacing else {}
        # Left out, not null, where the search that kept a release refused none beside it: the same reading.
        set_aside: dict[str, Any] = (
            {}
            if view.search_set_aside is None
            else {"search_set_aside": SearchRefusalsModel.from_refusals(view.search_set_aside)}
        )
        # Left out, not null, where no row is held for a pick: the same reading.
        held: dict[str, Any] = {} if view.pick_held is None else {"pick_held": view.pick_held}
        # Left out, not null, where no request waits after a grab: the same reading.
        if view.grab_failed is not None:
            held["grab_failed"] = view.grab_failed
        # Left out where the film is out, or already found or taken: the same reading.
        awaited: dict[str, Any] = {} if view.release_date is None else {"release_date": view.release_date}
        if view.release_undated:
            awaited["release_undated"] = True
        # Left out, not false, where the acquisition keeps the common rule: the same reading.
        exception: dict[str, Any] = {"subtitles_accepted": True} if view.subtitles_accepted else {}
        if not view.profile_override.empty:
            exception["profile_override"] = ProfileOverrideModel(**view.profile_override.to_dict())
        if view.refused_by_profile > 0:
            exception["refused_by_profile"] = view.refused_by_profile
        if view.replaced_copy is not None:
            confirmed = ProfileInForce.of(view.replaced_copy.confirmed)
            copy: dict[str, Any] = {
                "resolution": view.replaced_copy.resolution,
                "source": view.replaced_copy.source,
                "confirmed": ProfileInForceModel.from_profile(confirmed),
                "confirmable": view.replacement_confirmable,
            }
            exception["replaced_copy"] = ReplacedCopyModel(**{k: v for k, v in copy.items() if v is not None})
        return cls(
            **held,
            **awaited,
            **exception,
            title=view.title,
            kind=view.kind,
            year=view.year,
            status=view.status,  # type: ignore[arg-type]  # the single derivation's tokens, the contract's enum
            show_status=view.show_status,
            added_at=view.added_at,
            next_air_date=view.next_air_date,
            searches=view.searches,
            fresh=now - view.added_at < FRESH_WINDOW_SECONDS,
            ids=_ids(view.ids),
            poster=view.poster,
            requesters=[AccountRefModel.from_ref(one) for one in view.requesters],
            own_quality=profile_of(view.own_quality),
            quality=profile_of(view.quality),
            own_paused=view.own_paused,
            paused=view.paused,
            **due,
            **filtered,
            **inconclusive,
            **asks,
            **refused,
            **replacing,
            **set_aside,
            **shows_only,
        )


class ChosenProfileModel(ContractModel):
    """The contract's ``ChosenProfile``: what a person chose of one acquisition's quality profile, in one write.

    A part left out changes nothing; ``null`` clears the floor, an empty override goes back to the profile.

    Attributes:
        floor: Their own resolution floor, ``null`` for none.
        subtitles_accepted: Whether the acquisition also takes a release subtitled in French.
        override: Everything the acquisition changes in the profile for itself.
    """

    floor: ProfileOrDefault = None
    subtitles_accepted: bool = False
    override: ProfileOverrideModel = Field(default_factory=lambda: ProfileOverrideModel())

    def chosen(self) -> ChosenProfile:
        """The choice as the service takes it.

        Returns:
            The choice.
        """
        return ChosenProfile(
            floor=floor_of(self.floor) if "floor" in self.model_fields_set else UNSET,
            subtitles_accepted=self.subtitles_accepted if "subtitles_accepted" in self.model_fields_set else None,
            override=self.override.to_engine() if "override" in self.model_fields_set else None,
        )


class CreateFollowBody(ContractModel):
    """The contract's ``createFollow`` body: the medium to follow, identified by one provider pair.

    The pair is optional on the wire and required here in fact: a follow with no identity has no sheet
    to open, so the route refuses a body that names none.

    Attributes:
        title: The title, for a new follow.
        kind: ``movie`` or ``show``.
        year: The year, for a new follow.
        provider: The provider the id belongs to.
        provider_id: The id at that provider.
        profile: What the caller chose of its quality profile, in force from its first search.
    """

    title: str
    kind: str
    year: int | None = None
    provider: str | None = None
    provider_id: int | None = None
    profile: ChosenProfileModel | None = None


class AskReplacementBody(ContractModel):
    """The contract's ``askReplacement`` body: the held film to replace, identified by one provider pair (row 1012).

    ``createFollow``'s identity, the pair required: a replacement names the film the library holds.

    Attributes:
        title: The title, for a new follow.
        kind: ``movie``; any other kind is refused ``replacement.film_only``.
        year: The year, for a new follow.
        provider: The provider the id belongs to.
        provider_id: The id at that provider.
        confirmed: The film's profile as the confirmation showed it; left out when it could not be read. The
            replacement takes nothing that profile would not.
    """

    title: str
    kind: str
    year: int | None = None
    provider: str
    provider_id: int
    confirmed: ProfileInForceModel | None = None


class UpdateFollowBody(ContractModel):
    """The contract's ``updateFollow`` body.

    Attributes:
        status: ``disabled`` pauses the follow; ``pending`` resumes a film and ``up_to_date`` a show.
    """

    status: Literal["disabled", "pending", "up_to_date"]


class SetEpisodeAsideBody(ContractModel):
    """The contract's ``setEpisodeAside`` body.

    Attributes:
        episode: The episode's number; ``None`` (or no body) sets the whole season aside.
    """

    episode: Annotated[int, Field(ge=0)] | None = None


class SetPauseBody(ContractModel):
    """The contract's ``setAcquisitionPause`` body.

    Attributes:
        paused: Whether the caller pauses its own ask.
    """

    paused: bool


class Acknowledgement(ContractModel):
    """The contract's ``deleteFollow`` answer.

    Attributes:
        ok: Always true: it is gone.
    """

    ok: bool


class ReassignBody(ContractModel):
    """The contract's ``reassignRequester`` body.

    Attributes:
        kind: A follow, or a card of the queue.
        acquisition: The acquisition's key, ``<provider>:<providerId>``.
        source: The requester moved off, by its account id (``from`` on the wire).
        target: The account moved on, by its account id (``to`` on the wire).
    """

    kind: Literal["follow", "card"]
    acquisition: str
    source: str = Field(alias="from")
    target: str = Field(alias="to")


class Requesters(ContractModel):
    """The contract's ``reassignRequester`` answer: the acquisition's requesters after the move.

    Attributes:
        requesters: Who asked for the acquisition now.
    """

    requesters: list[AccountRefModel]

    @classmethod
    def from_refs(cls, refs: tuple[AccountRef, ...]) -> Requesters:
        """Map the requesters.

        Args:
            refs: The service's requesters.

        Returns:
            The body.
        """
        return cls(requesters=[AccountRefModel.from_ref(one) for one in refs])


class EpisodeCompletenessModel(ContractModel):
    """The contract's ``EpisodeCompleteness``.

    Attributes:
        episode: Its number within the season.
        title: Its title, ``None`` when the provider gave none.
        air_date: ISO ``YYYY-MM-DD``, ``None`` when unknown.
        state: The single derivation's reading.
        last_search_outcome: The verdict of the governing search, ``None`` when none ran.
        kept: Acquiring on a torrent kept for seeding only: never filed, never searched again (row 866);
            served only when true.
    """

    episode: int
    title: str | None = None
    air_date: str | None = None
    state: EpisodeState
    last_search_outcome: str | None = None
    kept: bool | None = None
    set_aside: bool | None = None

    @classmethod
    def from_fact(cls, fact: EpisodeCompleteness) -> EpisodeCompletenessModel:
        """Map one episode.

        Args:
            fact: The service's fact.

        Returns:
            The body.
        """
        return cls(
            episode=fact.episode,
            title=fact.title,
            air_date=fact.air_date,
            state=fact.state,
            last_search_outcome=fact.last_search_outcome,
            **({"kept": True} if fact.kept else {}),
            **({"set_aside": True} if fact.set_aside else {}),
        )


class SeasonCompletenessModel(ContractModel):
    """The contract's ``SeasonCompleteness``.

    Attributes:
        season: Its number.
        total: Aired episodes.
        owned: Of those, the ones in the library.
        queued: Of those, the ones wanted and not yet held.
        announced: Episodes announced and not yet aired.
        episodes: Its episodes, by number.
        set_aside: How many of its episodes a person stopped waiting for; left out when none.
    """

    season: int
    total: int
    owned: int
    queued: int
    announced: int
    episodes: list[EpisodeCompletenessModel]
    set_aside: int | None = None

    @classmethod
    def from_fact(cls, fact: SeasonCompleteness) -> SeasonCompletenessModel:
        """Map one season.

        Args:
            fact: The service's fact.

        Returns:
            The body.
        """
        return cls(
            season=fact.season,
            total=fact.total,
            owned=fact.owned,
            queued=fact.queued,
            announced=fact.announced,
            episodes=[EpisodeCompletenessModel.from_fact(one) for one in fact.episodes],
            **({"set_aside": fact.set_aside} if fact.set_aside else {}),
        )


class FollowCompletenessModel(ContractModel):
    """The contract's ``FollowCompleteness``: what has aired against what the library holds, per season.

    Attributes:
        followed_id: The follow's key, ``<provider>:<providerId>``, as the follow operations name it (K3-G15).
        title: Its title.
        kind: ``show`` or ``movie`` (a film has no seasons).
        seasons: Its seasons, newest first; empty for a film or with no cached catalogue.
        source: ``cache``, ``catalogue`` when the library catalogue answered for an empty cache, or
            ``unknown`` when neither holds the show.
        provider_catalog_empty: Reserved for a detect-confirmed empty catalogue: never set today.
        catalog_refreshed_at: Epoch seconds of the detect pass that wrote the cache, ``None`` without one.
    """

    followed_id: Annotated[str, Field(pattern="^(tvdb|tmdb|imdb):.+$")]
    title: str
    kind: str
    seasons: list[SeasonCompletenessModel]
    source: Literal["cache", "catalogue", "unknown"]
    provider_catalog_empty: bool
    catalog_refreshed_at: float | None = None

    @classmethod
    def from_completeness(cls, fact: Completeness) -> FollowCompletenessModel:
        """Map a follow's completeness.

        Args:
            fact: The service's fact.

        Returns:
            The body.
        """
        return cls(
            followed_id=fact.key,
            title=fact.title,
            kind=fact.kind,
            seasons=[SeasonCompletenessModel.from_fact(one) for one in fact.seasons],
            source=fact.source,
            provider_catalog_empty=False,
            catalog_refreshed_at=fact.catalog_refreshed_at,
        )
