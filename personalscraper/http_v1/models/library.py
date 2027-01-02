"""The ``library`` tag's bodies, written from the contract's library schemas and the deletion's request and answer.

The contract's ``LibraryItem``, ``LibraryRow``, ``LibraryCategory``, ``IncompleteShow``,
``LibraryMembership`` and ``MediaRef``, and the inline answers of ``readLibraryItems`` and
``deleteLibraryItems``.

Every entry carries its provider identity (``LibraryIds``) and a poster: ``readMediaPoster``'s URL when
the library folder holds one, else the provider's URL, else null.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict
from typing import Annotated, Literal

from pydantic import Field, WithJsonSchema

from personalscraper.app.acts.service import QueuedAct, QueuedDeletion
from personalscraper.app.library.deletion import DeletionPreview, KeptReason, MediaDeletion, PlexOutcome
from personalscraper.app.library.folder_identity import FolderStanding, FormerPart, IdentityShown
from personalscraper.app.library.identity import Provider, ref_key
from personalscraper.app.library.poster import poster_of_medium
from personalscraper.app.library.reads import (
    CategoryCount,
    IncompleteEntry,
    LibraryEntry,
    LibraryPage,
    LibrarySort,
    ListingIndex,
    Membership,
    UnidentifiedItem,
)
from personalscraper.app.library.same_id import FolderBlock, SameIdMedium
from personalscraper.core.identity import MediaRef
from personalscraper.http_v1.contract import ContractModel
from personalscraper.http_v1.models.decisions import DecisionCandidateModel, HeldIdentityModel
from personalscraper.http_v1.models.media import ProviderIdValue
from personalscraper.http_v1.models.text import PathText, TitleText

#: The contract's ``LibraryIds``: its ``ProviderIds`` (a map of ids, each an integer or a
#: string) with at least one id, written as the contract writes it, a one-member ``allOf``.
LibraryIds = Annotated[
    dict[str, ProviderIdValue],
    WithJsonSchema(
        {
            "allOf": [{"type": "object", "additionalProperties": {"oneOf": [{"type": "integer"}, {"type": "string"}]}}],
            "minProperties": 1,
        }
    ),
]


def _poster(entry: LibraryEntry) -> str | None:
    """The poster an entry is shown with: :func:`poster_of_medium`, the derivation the sheet shares.

    Args:
        entry: The service's entry.

    Returns:
        The folder's through ``readMediaPoster`` when it holds one; else the poster a follow of it holds;
        else the provider URL, or ``None``.
    """
    return poster_of_medium(entry.kind, entry.ids, entry.local_poster, entry.poster_url, entry.language_poster_url)


def _ids(ids: Mapping[str, int | str]) -> dict[str, int | str]:
    """Copy an entry's provider ids for the wire.

    Args:
        ids: The service's ids.

    Returns:
        A plain dict, in the service's order.
    """
    return dict(ids)


class LibraryRow(ContractModel):
    """The contract's ``LibraryRow``: a row as a listing shows it, facts only.

    Attributes:
        title: The title the library files it under.
        ids: Its provider ids, at least one.
        poster: Its poster's address, or ``None``.
        year: Its year, or ``None``.
        kind: ``movie`` or ``show``.
    """

    title: str
    ids: LibraryIds
    poster: str | None
    year: int | None
    kind: Literal["movie", "show"]

    @classmethod
    def from_entry(cls, entry: LibraryEntry) -> LibraryRow:
        """Map one library entry.

        Args:
            entry: The service's entry.

        Returns:
            The body.
        """
        return cls(title=entry.title, ids=_ids(entry.ids), poster=_poster(entry), year=entry.year, kind=entry.kind)


class LibraryItem(ContractModel):
    """The contract's ``LibraryItem``: a listing row with its category and its synopsis.

    Attributes:
        title: The title the library files it under.
        category: The engine leaf category it is filed under.
        overview: The synopsis in the metadata language where one is held, else the NFO's, or ``None``.
        ids: Its provider ids, at least one.
        poster: Its poster's address, or ``None``.
        year: Its year, or ``None``.
        kind: ``movie`` or ``show``.
    """

    title: str
    category: str
    overview: str | None = None
    ids: LibraryIds
    poster: str | None
    year: int | None
    kind: Literal["movie", "show"]

    @classmethod
    def from_entry(cls, entry: LibraryEntry) -> LibraryItem:
        """Map one library entry.

        Args:
            entry: The service's entry.

        Returns:
            The body.
        """
        return cls(
            title=entry.title,
            category=entry.category_id,
            overview=entry.overview,
            ids=_ids(entry.ids),
            poster=_poster(entry),
            year=entry.year,
            kind=entry.kind,
        )


class UnidentifiedFolder(ContractModel):
    """One library folder no provider id names: shown apart, with no sheet; ``correctFolderIdentity`` says what it is.

    Attributes:
        title: The title the index holds for it.
        kind: ``movie`` or ``show``.
        path: Its media folder, or ``None`` when the index records none.
        disk: The disk it is on, as the settings name it, or ``None`` when the index records none.
        disk_away: Whether that disk is not there: the folder is said as it was last seen, and waits for it.
    """

    title: str
    kind: Literal["movie", "show"]
    path: str | None
    disk: str | None
    disk_away: bool

    @classmethod
    def from_item(cls, item: UnidentifiedItem) -> UnidentifiedFolder:
        """Map one row holding no provider id.

        Args:
            item: The index's row.

        Returns:
            The body.
        """
        return cls(
            title=item.title,
            kind="show" if item.kind == "show" else "movie",
            path=item.folder,
            disk=item.disk,
            disk_away=item.disk_away,
        )


class FormerFileModel(ContractModel):
    """A file a correction moves out of a folder.

    Attributes:
        name: Its path in the folder.
        part: What it is.
    """

    name: str
    part: FormerPart


#: Why a folder cannot be corrected now, with the ``null`` the contract lists among its members.
_StandingOrNone = Annotated[
    FolderStanding | None,
    WithJsonSchema({"type": ["string", "null"], "enum": [*(one.value for one in FolderStanding), None]}),
]


class IdentityFolder(ContractModel):
    """One folder a correction renames and writes in.

    Attributes:
        path: It, on its disk.
        disk: Its disk.
        files: What the correction would move out of it, kept and given back on demand.
        standing: Why it cannot be corrected now; ``None`` when it can.
    """

    path: str
    disk: str
    files: list[FormerFileModel]
    standing: _StandingOrNone


class FolderIdentity(ContractModel):
    """``readFolderIdentity``'s answer: what is shown before a choice.

    Attributes:
        kind: ``movie`` or ``show``.
        title: The title its folder's name gives.
        year: Its year, or ``None``.
        folders: The folders that hold it.
        seen: Their state, given back by ``correctFolderIdentity``.
        candidates: What the providers offer for that title.
        current: The medium the folders are filed as, by its number at each provider, whoever chose it.
        providers_answered: Whether they answered: ``False`` when they were asked and could not be heard, which is not
            that they have none.
    """

    kind: Literal["movie", "show"]
    title: str
    year: int | None
    folders: list[IdentityFolder]
    seen: str
    candidates: list[DecisionCandidateModel]
    current: list[HeldIdentityModel]
    providers_answered: bool

    @classmethod
    def from_shown(cls, shown: IdentityShown) -> FolderIdentity:
        """Map what the service read.

        Args:
            shown: It.

        Returns:
            The body.
        """
        return cls(
            kind="show" if shown.kind == "show" else "movie",
            title=shown.title,
            year=shown.year,
            folders=[
                IdentityFolder(
                    path=str(one.path),
                    disk=one.disk,
                    files=[FormerFileModel(name=file.path, part=file.part) for file in one.files],
                    standing=one.standing,
                )
                for one in shown.folders
            ],
            seen=shown.seen,
            candidates=[DecisionCandidateModel.from_candidate(one) for one in shown.candidates],
            current=[HeldIdentityModel(provider=provider, id=held) for provider, held in shown.current],
            providers_answered=shown.answered,
        )


class CorrectFolderIdentityBody(ContractModel):
    """``correctFolderIdentity``'s request: the folder, the medium chosen and the state shown.

    Attributes:
        ref: The medium a sheet names; ``None`` when a folder or a decision is named.
        kind: What *ref* names.
        folder: A library folder; ``None`` when a medium or a decision is named.
        decision_id: A filed medium's decision; ``None`` when a medium or a folder is named.
        provider: The provider of the medium chosen.
        provider_id: Its id there.
        via: How it was reached.
        title: Its title, as it was shown.
        seen: The state of the folders shown.
    """

    ref: MediaRefModel | None = None
    kind: Literal["movie", "show"] | None = None
    folder: PathText | None = None
    decision_id: str | None = None
    provider: Literal["tmdb", "tvdb"]
    provider_id: int
    via: Literal["pick", "search_override"] = "pick"
    title: TitleText | None = None
    seen: str


class FolderIdentityCorrected(ContractModel):
    """``correctFolderIdentity``'s answer.

    Attributes:
        corrected: How many folders are being corrected.
        folders: Of how many shown: fewer, and something began to work on one meanwhile, which is as it was.
        queued: Something keeps one of them from being written in now: it is, in its turn.
    """

    corrected: int
    folders: int
    queued: bool


class LibraryItemsPage(ContractModel):
    """``readLibraryItems``'s answer: one page, its three counts, and the folders no id names.

    Attributes:
        total: The library's count when nothing filters, else ``matching``.
        matching: How many entries the question matches.
        loaded: How many entries the library holds, whatever is filtered.
        items: The page's entries.
        unidentified: The library folders holding no provider id, whatever the page and the filter:
            they are on no listing, so they are served beside it.
    """

    total: int
    matching: int
    loaded: int
    items: list[LibraryItem]
    unidentified: list[UnidentifiedFolder]

    @classmethod
    def from_page(cls, page: LibraryPage, unidentified: Sequence[UnidentifiedItem] = ()) -> LibraryItemsPage:
        """Map one page of the listing.

        Args:
            page: The service's page.
            unidentified: The rows holding no provider id.

        Returns:
            The body.
        """
        return cls(
            total=page.total,
            matching=page.matching,
            loaded=page.loaded,
            items=[LibraryItem.from_entry(entry) for entry in page.items],
            unidentified=[UnidentifiedFolder.from_item(item) for item in unidentified],
        )


class LibraryIndexMark(ContractModel):
    """The contract's ``LibraryIndexMark``: where one letter or month starts in the listing.

    Attributes:
        value: ``A`` to ``Z``, ``#`` for a title no Latin letter opens, or a month ``YYYY-MM``.
        position: The rank of its first entry in the listing, zero based.
    """

    value: str
    position: int


#: What an index's marks are, or null: written as the contract writes a nullable enum, null a member.
_IndexedBy = Annotated[
    Literal["letter", "month"] | None,
    WithJsonSchema({"type": ["string", "null"], "enum": ["letter", "month", None]}),
]


class LibraryIndex(ContractModel):
    """``readLibraryIndex``'s answer: the marks of the listing the same question pages.

    Attributes:
        by: What the marks are; ``null`` for an order no landmark serves.
        matching: How many entries the question matches; ``null`` when nothing is marked.
        marks: The marks, in the listing's order.
    """

    by: _IndexedBy
    matching: int | None
    marks: list[LibraryIndexMark]

    @classmethod
    def from_index(cls, index: ListingIndex | None, sort: LibrarySort) -> LibraryIndex:
        """Map the service's marks.

        Args:
            index: The marks, or ``None`` for an order that has none.
            sort: The order asked.

        Returns:
            The body.
        """
        if index is None:
            return cls(by=None, matching=None, marks=[])
        return cls(
            by="letter" if sort is LibrarySort.AZ else "month",
            matching=index.matching,
            marks=[LibraryIndexMark(value=mark.value, position=mark.position) for mark in index.marks],
        )


class LibraryCategory(ContractModel):
    """The contract's ``LibraryCategory``: one engine leaf and its live media.

    Attributes:
        id: The leaf category id.
        count: Its live media.
    """

    id: str
    count: int

    @classmethod
    def from_count(cls, count: CategoryCount) -> LibraryCategory:
        """Map one leaf's count.

        Args:
            count: The service's count.

        Returns:
            The body.
        """
        return cls(id=count.category_id, count=count.count)


class IncompleteShow(ContractModel):
    """The contract's ``IncompleteShow``: a show missing aired episodes.

    Attributes:
        title: The title the library files it under.
        owned: Its aired episodes held.
        aired: Its aired episodes.
        year: Its year, or ``None`` when nothing states one.
        ids: Its provider ids, at least one.
        poster: Its poster's address, or ``None``.
        category: The engine leaf category it is stored under.
        kind: Always ``show``.
        on_its_way: Of the aired ones not held, those something brings.
        only_asked: Of those, the ones asked, that no release is taken for yet.
    """

    title: str
    owned: int
    aired: int
    on_its_way: int = 0
    only_asked: int = 0
    year: int | None
    ids: LibraryIds
    poster: str | None
    category: str
    kind: Literal["show"]

    @classmethod
    def from_incomplete(cls, incomplete: IncompleteEntry) -> IncompleteShow:
        """Map one incomplete show.

        Args:
            incomplete: The service's entry.

        Returns:
            The body.
        """
        entry = incomplete.entry
        return cls(
            title=entry.title,
            owned=incomplete.owned,
            aired=incomplete.aired,
            on_its_way=incomplete.on_its_way,
            only_asked=incomplete.only_asked,
            year=entry.year,
            ids=_ids(entry.ids),
            poster=_poster(entry),
            category=entry.category_id,
            kind="show",
        )


class LibraryMembership(ContractModel):
    """The contract's ``LibraryMembership``: what the library holds of one medium.

    Attributes:
        in_library: Whether some live row holds the id.
        rows: How many holdings the id names; two or more is a duplicate.
        incomplete: Whether it is a show held with aired episodes missing.
        ids: The held row's provider ids, or ``None`` when not held.
        kind: The held row's kind, or ``None`` when not held.
    """

    in_library: bool
    rows: int
    incomplete: bool
    ids: LibraryIds | None
    kind: Literal["movie", "show"] | None

    @classmethod
    def from_membership(cls, membership: Membership) -> LibraryMembership:
        """Map one membership.

        Args:
            membership: The service's membership.

        Returns:
            The body.
        """
        return cls(
            in_library=membership.in_library,
            rows=membership.rows,
            incomplete=membership.incomplete,
            ids=_ids(membership.ids) if membership.ids is not None else None,
            kind=membership.kind,
        )


class MediaRefModel(ContractModel):
    """The contract's ``MediaRef``: a medium named by its provider identity.

    Attributes:
        provider: The provider the id belongs to.
        provider_id: The id at that provider.
    """

    provider: Provider
    provider_id: str


class DoomedMedium(MediaRefModel):
    """One medium of ``deleteLibraryItems``'s request: its identity, and the folders its asker was told of.

    Attributes:
        folders: How many media folders ``previewLibraryDeletion`` listed for it, when more than one:
            a medium in several folders goes whole only for a request that names their count.
        state: The ``state`` ``previewLibraryDeletion`` answered for it: it goes only while its folders hold that.
    """

    folders: Annotated[int | None, Field(ge=1)] = None
    state: str | None = None


class DeleteLibraryItemsBody(ContractModel):
    """``deleteLibraryItems``'s request: the media to delete, by provider identity.

    Attributes:
        media: The media, one at least.
    """

    media: list[DoomedMedium] = Field(min_length=1)


#: When a kept medium's seeding is met: epoch seconds, declared a ``number`` as the
#: contract declares its epochs, served as the integer the authority computes.
_EpochSeconds = Annotated[int | None, WithJsonSchema({"anyOf": [{"type": "number"}, {"type": "null"}]})]


#: Why a medium was kept, or null: written as the contract writes a nullable enum, null a member.
_KeptReasonOrNone = Annotated[
    KeptReason | None,
    WithJsonSchema({"type": ["string", "null"], "enum": [*(reason.value for reason in KeptReason), None]}),
]


class LibraryDeletion(ContractModel):
    """The contract's ``LibraryDeletion``: what the deletion did to one medium (operator ruling R2).

    Attributes:
        ref: The medium, as the request named it.
        outcome: ``deleted`` when it went, ``kept`` when it is still in the library, ``queued`` when something
            holds it: the deletion waits its turn (``act``) and is judged again then.
        reason: Why a kept medium was kept, ``None`` when it went; ``outside_sandbox`` when, in a
            sandbox, the guard refused one of its folders and none of them was removed (row 718).
        owed_until: On ``seed_owed``, when the seeding is met, epoch seconds, ``None`` when
            the authority does not know it; ``None`` for any other reason.
        tracker: On ``seed_rules_unwritten``, the tracker whose seeding rules are not written
            (row 832); ``None`` for any other reason.
        folders_deleted: How many of its media folders this deletion removed from the disks: 0 on
            ``deleted`` when none was left to remove (only its rows went), above 0 on ``kept`` when
            a later folder's removal failed after an earlier one went.
        folders_partly_deleted: How many of its media folders are still there with part of their files
            gone, their removal having failed on the way.
        folders_of_another_medium: Its media folders left in place because their NFO names another medium,
            ``<category>/<media folder>``; on ``deleted`` as on ``kept``.
        plex_follows: Whether Plex is told apart that folders went, after this answer.
        act: On ``queued``, the act that waits, as ``readQueuedActs`` lists it; ``None`` otherwise.
    """

    ref: MediaRefModel
    outcome: Literal["deleted", "kept", "queued"]
    reason: _KeptReasonOrNone
    owed_until: _EpochSeconds
    tracker: str | None
    folders_deleted: int
    folders_partly_deleted: int
    folders_of_another_medium: list[str]
    plex_follows: bool
    act: str | None

    @classmethod
    def from_queued(cls, ref: MediaRef, queued: QueuedAct) -> LibraryDeletion:
        """Map one medium's deletion that waits its turn.

        Args:
            ref: The medium.
            queued: The act.

        Returns:
            The body: nothing is deleted yet.
        """
        provider, provider_id = ref_key(ref)
        return cls(
            ref=MediaRefModel(provider=provider, provider_id=provider_id),
            outcome="queued",
            reason=None,
            owed_until=None,
            tracker=None,
            folders_deleted=0,
            folders_partly_deleted=0,
            folders_of_another_medium=[],
            plex_follows=False,
            act=queued.uid,
        )

    @classmethod
    def from_deletion(cls, deletion: MediaDeletion) -> LibraryDeletion:
        """Map one medium's deletion.

        Args:
            deletion: The service's deletion of one medium.

        Returns:
            The body.
        """
        provider, provider_id = ref_key(deletion.ref)
        reason = deletion.kept_reason
        return cls(
            ref=MediaRefModel(provider=provider, provider_id=provider_id),
            outcome="kept" if reason is not None else "deleted",
            reason=reason,
            owed_until=deletion.owed_until if reason is KeptReason.SEED_OWED else None,
            tracker=deletion.rules_unwritten_tracker if reason is KeptReason.SEED_RULES_UNWRITTEN else None,
            folders_deleted=deletion.folders_deleted,
            folders_partly_deleted=deletion.folders_partial,
            folders_of_another_medium=list(deletion.folders_of_another),
            plex_follows=deletion.plex is PlexOutcome.FOLLOWING,
            act=None,
        )


#: Why a previewed medium would be kept, or its request refused, or null: a closed code, null a member.
_PREVIEW_REASONS: tuple[str, ...] = (
    *(reason.value for reason in KeptReason),
    "media.not_found",
    "media.ambiguous",
    "library.obligations_unreadable",
)
_PreviewReasonOrNone = Annotated[
    str | None,
    WithJsonSchema({"type": ["string", "null"], "enum": [*_PREVIEW_REASONS, None]}),
]


class LibraryDeletionPreview(ContractModel):
    """The contract's ``LibraryDeletionPreview``: what deleting one medium would do now, nothing deleted.

    Attributes:
        ref: The medium, as the request named it.
        verdict: ``deletes`` when it would go whole, ``keeps`` when it would be kept, ``refused`` when
            the request naming it would be refused.
        reason: Why it would be kept (a ``LibraryDeletion`` reason) or refused (the refusal's code);
            ``None`` on ``deletes``.
        owed_until: On ``seed_owed``, when the seeding is met, epoch seconds, ``None`` when unknown.
        tracker: On ``seed_rules_unwritten``, the tracker whose seeding rules are not written.
        folders: Its media folders on the disks, ``<category>/<media folder>``.
        folders_gone: Its media folders the index holds and the disks no longer list.
        folders_of_another_medium: Its media folders that would stay because their NFO names another medium.
        state: On ``deletes``, what its folders hold now, to hand back with the deletion; ``None`` else.
    """

    ref: MediaRefModel
    verdict: Literal["deletes", "keeps", "refused"]
    reason: _PreviewReasonOrNone
    owed_until: _EpochSeconds
    tracker: str | None
    folders: list[str]
    folders_gone: int
    folders_of_another_medium: list[str]
    state: str | None

    @classmethod
    def from_preview(cls, preview: DeletionPreview) -> LibraryDeletionPreview:
        """Map one medium's preview.

        Args:
            preview: The service's preview of one medium.

        Returns:
            The body.
        """
        provider, provider_id = ref_key(preview.ref)
        return cls(
            ref=MediaRefModel(provider=provider, provider_id=provider_id),
            verdict=preview.verdict.value,
            reason=preview.reason,
            owed_until=preview.owed_until,
            tracker=preview.tracker,
            folders=list(preview.folders),
            folders_gone=preview.folders_gone,
            folders_of_another_medium=list(preview.folders_of_another),
            state=preview.state,
        )


class LibraryDeletionPreviewResult(ContractModel):
    """``previewLibraryDeletion``'s answer: each medium's verdict.

    Attributes:
        media: One preview per medium asked, in request order.
    """

    media: list[LibraryDeletionPreview]

    @classmethod
    def from_previews(cls, previews: Sequence[DeletionPreview]) -> LibraryDeletionPreviewResult:
        """Map a request's previews.

        Args:
            previews: The service's previews.

        Returns:
            The body.
        """
        return cls(media=[LibraryDeletionPreview.from_preview(preview) for preview in previews])


class DeleteLibraryItemsResult(ContractModel):
    """``deleteLibraryItems``'s answer: what the deletion did, per medium.

    Attributes:
        media: Each medium deleted, kept or queued, in request order.
    """

    media: list[LibraryDeletion]

    @classmethod
    def from_answers(cls, answers: Sequence[MediaDeletion | QueuedDeletion]) -> DeleteLibraryItemsResult:
        """Map what became of each medium asked.

        Args:
            answers: The service's answers.

        Returns:
            The body.
        """
        return cls(
            media=[
                LibraryDeletion.from_queued(one.ref, one.act)
                if isinstance(one, QueuedDeletion)
                else LibraryDeletion.from_deletion(one)
                for one in answers
            ]
        )


class SameIdFolderModel(ContractModel):
    """One folder of a medium several library folders hold, with what tells it from the others.

    Attributes:
        id: What names it in an act.
        disk: Its disk.
        folder: ``<category>/<media folder>``.
        videos: Its video files.
        size_bytes: What they weigh together.
        resolutions: The resolutions among them, the most files first.
        codecs: The video codecs among them, likewise.
        audio_languages: The languages their audio tracks name.
        audio_unnamed: Whether an audio track of theirs names no language.
        subtitle_languages: The languages their subtitles name.
        episodes: The episodes they hold, in order; none for a film.
        other_files: The files beside its videos that a deletion would lose for good.
        block: Why it cannot be acted on, ``None`` when it can.
        kept: Why a deletion would keep it now, ``None`` when it would go.
        owed_until: On a seeding owed, when it is met, epoch seconds.
        tracker: On seeding rules that are not written, the tracker.
    """

    id: str
    disk: str
    folder: str
    videos: int
    size_bytes: int
    resolutions: list[str]
    codecs: list[str]
    audio_languages: list[str]
    audio_unnamed: bool
    subtitle_languages: list[str]
    episodes: list[str]
    other_files: int
    block: Annotated[
        FolderBlock | None,
        WithJsonSchema({"type": ["string", "null"], "enum": [*(block.value for block in FolderBlock), None]}),
    ]
    kept: _KeptReasonOrNone
    owed_until: _EpochSeconds
    tracker: str | None


class SameIdMediumModel(ContractModel):
    """A provider id several library folders, or several library entries, hold.

    Attributes:
        ref: The id.
        kind: What it names.
        title: The medium's title.
        empty_entries: Its library entries that hold no file.
        folders: Its folders.
        seen: The state of the folders, which an act on them gives back.
    """

    ref: MediaRefModel
    kind: Literal["movie", "show"]
    title: str
    empty_entries: int
    folders: list[SameIdFolderModel]
    seen: str

    @classmethod
    def from_medium(cls, medium: SameIdMedium) -> SameIdMediumModel:
        """Map a medium.

        Args:
            medium: The service's.

        Returns:
            The body.
        """
        return cls(
            ref=MediaRefModel(provider=Provider(medium.provider), provider_id=medium.provider_id),
            kind="show" if medium.kind == "show" else "movie",
            title=medium.title,
            empty_entries=medium.empty_entries,
            folders=[SameIdFolderModel.model_validate(asdict(folder)) for folder in medium.folders],
            seen=medium.seen,
        )


class KeepLibraryFolderBody(ContractModel):
    """``keepLibraryFolder``'s request: the one folder of a medium that stays.

    Attributes:
        ref: The id several folders hold.
        kind: What it names.
        keep: The folder that stays, by its ``id``.
        seen: The state of the folders the confirmation showed.
    """

    ref: MediaRefModel
    kind: Literal["movie", "show"]
    keep: PathText
    seen: str


class ReidentifyLibraryFolderBody(ContractModel):
    """``reidentifyLibraryFolder``'s request: the folder that is another medium.

    Attributes:
        ref: The id several folders hold.
        kind: What it names.
        folder: The folder, by its ``id``.
        seen: The state of the folders shown.
    """

    ref: MediaRefModel
    kind: Literal["movie", "show"]
    folder: PathText
    seen: str


class ReidentifiedFolder(ContractModel):
    """``reidentifyLibraryFolder``'s answer: the decision its identity awaits.

    Attributes:
        decision_id: The decision.
        folder: The folder it settles.
        candidates_count: How many candidates it offers.
    """

    decision_id: str
    folder: str
    candidates_count: int
