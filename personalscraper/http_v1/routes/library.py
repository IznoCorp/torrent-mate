"""The library routes: the listing, its categories, the recents, the incomplete shows, one membership and the deletion.

The contract files them under its ``library`` tag. Each route makes ONE
library service call; a medium is named by its provider identity, parsed with
:func:`~personalscraper.app.library.identity.parse_media_ref`.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Body, Depends, Query

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.acts.service import QueuedAct
from personalscraper.app.library.folder_identity import IdentityTarget
from personalscraper.app.library.identity import Provider, parse_media_ref
from personalscraper.app.library.listing import LibrarySort
from personalscraper.app.services import AppServices
from personalscraper.http_v1.contract import PROBLEM_RESPONSES
from personalscraper.http_v1.deps import actor, services
from personalscraper.http_v1.models.library import (
    CorrectFolderIdentityBody,
    DeleteLibraryItemsBody,
    DeleteLibraryItemsResult,
    FolderIdentity,
    FolderIdentityCorrected,
    IncompleteShow,
    KeepLibraryFolderBody,
    LibraryCategory,
    LibraryDeletion,
    LibraryDeletionPreviewResult,
    LibraryIndex,
    LibraryItemsPage,
    LibraryMembership,
    LibraryRow,
    ReidentifiedFolder,
    ReidentifyLibraryFolderBody,
    SameIdMediumModel,
)
from personalscraper.http_v1.models.text import SearchText

router = APIRouter()

#: ``deleteLibraryItems``'s refusals: 404 for an id no row holds, beside the 409s
#: (an id two rows hold, the pipeline's lock).
_DELETE_RESPONSES = {**PROBLEM_RESPONSES, 404: PROBLEM_RESPONSES[400]}

#: The orders ``sort`` names on the wire; absent, the most recently added first.
_WireSort = Literal["az", "year", "kind", "missing"]

_QUERY_TEXT = (
    "the search text: accents, case, punctuation and the order of the words do not count, and the best answers"
    " come first"
)


@router.get(
    "/library/items",
    operation_id="readLibraryItems",
    response_model=LibraryItemsPage,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_library_items(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
    category: Annotated[list[str] | None, Query(description="the engine leaf category ids to keep")] = None,
    sort: Annotated[_WireSort | None, Query(description="the order; absent, the most recent first")] = None,
    reversed_: Annotated[Literal["1"] | None, Query(alias="reversed", description="the other way round")] = None,
    query: Annotated[SearchText | None, Query(description=_QUERY_TEXT)] = None,
    page: Annotated[int, Query(description="the page, zero based")] = 0,
) -> LibraryItemsPage:
    """One page of the library listing.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.
        category: The leaf categories to keep, repeated; absent, every one.
        sort: ``az``, ``year``, ``kind`` or ``missing``; absent, the most recently added first.
        reversed_: ``"1"`` to run the order the other way.
        query: The search text.
        page: The page, zero based.

    Returns:
        The page and its three counts.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``page`` for a negative page.
        AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
    """
    return LibraryItemsPage.from_page(
        app_services.library.read_items(
            signed_in,
            category=category,
            sort=LibrarySort(sort) if sort is not None else LibrarySort.RECENT,
            reversed_=reversed_ is not None,
            query=query,
            page=page,
        ),
        # On no listing, so beside every page of it: the library shows them apart, read-only.
        app_services.library.read_unidentified(signed_in),
    )


@router.get(
    "/library/index",
    operation_id="readLibraryIndex",
    response_model=LibraryIndex,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_library_index(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
    category: Annotated[list[str] | None, Query(description="the engine leaf category ids to keep")] = None,
    sort: Annotated[_WireSort | None, Query(description="the order; absent, the most recent first")] = None,
    reversed_: Annotated[Literal["1"] | None, Query(alias="reversed", description="the other way round")] = None,
    query: Annotated[SearchText | None, Query(description=_QUERY_TEXT)] = None,
) -> LibraryIndex:
    """Where each letter or month starts in the listing the same question pages.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.
        category: The leaf categories to keep, repeated; absent, every one.
        sort: ``az``, ``year``, ``kind`` or ``missing``; absent, the most recently added first.
        reversed_: ``"1"`` to run the order the other way.
        query: The search text.

    Returns:
        The marks, in the listing's order; none for an order no landmark runs through.

    Raises:
        AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
    """
    order = LibrarySort(sort) if sort is not None else LibrarySort.RECENT
    return LibraryIndex.from_index(
        app_services.library.read_index(
            signed_in, category=category, sort=order, reversed_=reversed_ is not None, query=query
        ),
        order,
    )


@router.delete(
    "/library/items",
    operation_id="deleteLibraryItems",
    response_model=DeleteLibraryItemsResult,
    status_code=200,
    responses=_DELETE_RESPONSES,
)
def delete_library_items(
    body: Annotated[DeleteLibraryItemsBody, Body()],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> DeleteLibraryItemsResult:
    """Delete media from the disks, the index and Plex, each named by its provider identity.

    Args:
        body: The media to delete.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        What the deletion did, per medium: deleted, kept and why (operator ruling R2), or queued while a run, a
        dispatch or another deletion holds it (product-intent § 6).

    Raises:
        AppBadRequest: ``request.invalid`` naming the field at fault (``provider`` or
            ``providerId``), before anything is read.
        AppNotFound: ``media.not_found`` when no library row holds an id; nothing deleted.
        AppConflict: ``media.ambiguous`` when an id is held by two rows, or by one row in several
            folders whose count the request does not name; ``library.folders_changed`` when a medium's folders
            no longer hold what its ``state`` names; nothing deleted.
        AppUnavailable: ``library.obligations_unreadable`` when the seed obligations cannot
            be read (operator ruling R1), ``library.unavailable`` when ``library.db`` cannot
            be read; nothing deleted.
    """
    refs = [parse_media_ref(medium.provider.value, medium.provider_id) for medium in body.media]
    known = {
        (medium.provider.value, medium.provider_id): medium.folders
        for medium in body.media
        if medium.folders is not None
    }
    seen = {
        (medium.provider.value, medium.provider_id): medium.state for medium in body.media if medium.state is not None
    }
    return DeleteLibraryItemsResult.from_answers(
        app_services.acts.delete_library(signed_in, refs, known_folders=known, seen=seen)
    )


@router.get(
    "/library/deletion-preview",
    operation_id="previewLibraryDeletion",
    response_model=LibraryDeletionPreviewResult,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def preview_library_deletion(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
    media: Annotated[
        list[str], Query(description="the media, each `<provider>:<providerId>`, one at least", min_length=1)
    ],
) -> LibraryDeletionPreviewResult:
    """Say what deleting these media would do now, and delete nothing.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.
        media: The media, each ``<provider>:<providerId>``.

    Returns:
        Each medium's verdict: it would go, it would be kept and why, or its request would be refused.

    Raises:
        AppBadRequest: ``request.invalid`` naming the field at fault (``provider`` or ``providerId``).
        AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
    """
    refs = [parse_media_ref(*one.partition(":")[::2]) for one in media]
    return LibraryDeletionPreviewResult.from_previews(app_services.deletion.preview_deletion(signed_in, refs))


@router.get(
    "/library/categories",
    operation_id="readLibraryCategories",
    response_model=list[LibraryCategory],
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_library_categories(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> list[LibraryCategory]:
    """The engine's leaf categories and their live media.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        One count per leaf holding a medium.

    Raises:
        AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
    """
    return [LibraryCategory.from_count(count) for count in app_services.library.read_categories(signed_in)]


@router.get(
    "/library/recent",
    operation_id="readLibraryRecent",
    response_model=list[LibraryRow],
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_library_recent(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> list[LibraryRow]:
    """The most recently added media.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The newest rows, newest first.

    Raises:
        AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
    """
    return [LibraryRow.from_entry(entry) for entry in app_services.library.read_recent(signed_in)]


@router.get(
    "/library/incomplete",
    operation_id="readLibraryIncomplete",
    response_model=list[IncompleteShow],
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_library_incomplete(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> list[IncompleteShow]:
    """The shows missing aired episodes.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The incomplete shows, most missing first, each with its episodes owned and aired:
        the client derives how many are missing.

    Raises:
        AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
    """
    return [IncompleteShow.from_incomplete(show) for show in app_services.library.read_incomplete(signed_in)]


@router.get(
    "/library/membership",
    operation_id="readLibraryMembership",
    response_model=LibraryMembership,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_library_membership(
    provider: Annotated[Provider, Query(description="the provider the id is read at")],
    provider_id: Annotated[str, Query(alias="providerId", description="the medium's id at that provider")],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> LibraryMembership:
    """What the library holds of one medium, named by its provider identity.

    Args:
        provider: The provider the id belongs to.
        provider_id: The id at that provider.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The membership, read from the whole library.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``providerId`` for an id its provider
            cannot hold, before anything is read.
        AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
    """
    ref = parse_media_ref(provider.value, provider_id)
    return LibraryMembership.from_membership(app_services.library.read_membership(signed_in, ref))


@router.get(
    "/library/duplicates",
    operation_id="readLibraryDuplicates",
    response_model=list[SameIdMediumModel],
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_library_duplicates(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> list[SameIdMediumModel]:
    """The provider ids several library folders hold, their folders side by side.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The media; empty when every id names one folder.

    Raises:
        AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
    """
    return [SameIdMediumModel.from_medium(medium) for medium in app_services.same_id.read(signed_in)]


@router.post(
    "/library/duplicates/keep",
    operation_id="keepLibraryFolder",
    response_model=LibraryDeletion,
    status_code=200,
    responses=_DELETE_RESPONSES,
)
def keep_library_folder(
    body: KeepLibraryFolderBody,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> LibraryDeletion:
    """Keep one folder of a medium several hold: the others are deleted, all of them or none.

    Args:
        body: The medium, the folder that stays and the state the confirmation showed.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        What the deletion did, why every folder was kept, or that it waits its turn.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``keep``.
        AppNotFound: ``media.not_found`` when the id is not held twice any more; nothing deleted.
        AppConflict: ``library.folders_changed``, ``library.folder_unreadable`` or ``library.kept_video_unsound``;
            nothing deleted.
        AppUnavailable: ``library.obligations_unreadable`` or ``library.unavailable``; nothing deleted.
    """
    provider, provider_id = body.ref.provider.value, body.ref.provider_id
    answer = app_services.acts.keep_folder(signed_in, provider, provider_id, body.kind, keep=body.keep, seen=body.seen)
    if isinstance(answer, QueuedAct):
        return LibraryDeletion.from_queued(parse_media_ref(provider, provider_id), answer)
    return LibraryDeletion.from_deletion(answer)


@router.post(
    "/library/duplicates/reidentify",
    operation_id="reidentifyLibraryFolder",
    response_model=ReidentifiedFolder,
    status_code=200,
    responses=_DELETE_RESPONSES,
)
def reidentify_library_folder(
    body: ReidentifyLibraryFolderBody,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> ReidentifiedFolder:
    """Say one folder of a medium is another medium: its identity awaits a decision, no file is touched.

    Args:
        body: The medium, the folder and the state shown.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The decision that waits.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``folder``.
        AppNotFound: ``media.not_found`` when the id is not held twice any more.
        AppConflict: ``library.folders_changed``, ``library.folder_unreadable`` or ``decision.started``.
        AppUnavailable: ``library.unavailable``.
    """
    waits = app_services.same_id.reidentify(
        signed_in, body.ref.provider.value, body.ref.provider_id, body.kind, folder=body.folder, seen=body.seen
    )
    return ReidentifiedFolder(
        decision_id=str(waits.decision_id), folder=waits.folder, candidates_count=waits.candidates_count
    )


@router.get(
    "/library/identity",
    operation_id="readFolderIdentity",
    response_model=FolderIdentity,
    response_model_exclude_unset=True,
    status_code=200,
    responses=_DELETE_RESPONSES,
)
def read_folder_identity(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
    provider: Annotated[Provider | None, Query(description="the provider of the medium a sheet names")] = None,
    provider_id: Annotated[str | None, Query(alias="providerId", description="its id there")] = None,
    kind: Annotated[Literal["movie", "show"] | None, Query(description="what that id names")] = None,
    folder: Annotated[str | None, Query(description="a library folder, for one no id names")] = None,
    decision_id: Annotated[str | None, Query(alias="decisionId", description="a filed medium's decision")] = None,
    search: Annotated[Literal["1"] | None, Query(description="whether the providers are searched")] = None,
) -> FolderIdentity:
    """What a correction starts from: the folders, the files it would move out of them, and what they may be.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.
        provider: The provider of the medium a sheet names.
        provider_id: Its id there.
        kind: What that id names.
        folder: A library folder.
        decision_id: A filed medium's decision.
        search: ``"1"`` to search the providers under the folder's title.

    Returns:
        It; nothing is written.
    """
    target = _identity_target(provider, provider_id, kind, folder, decision_id)
    return FolderIdentity.from_shown(app_services.identities.read(signed_in, target, search=search is not None))


@router.post(
    "/library/identity",
    operation_id="correctFolderIdentity",
    response_model=FolderIdentityCorrected,
    status_code=200,
    responses=_DELETE_RESPONSES,
)
def correct_folder_identity(
    body: CorrectFolderIdentityBody,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> FolderIdentityCorrected:
    """Say what a filed medium is: its decision opened and settled at once, its folder scraped in place.

    Args:
        body: The folder, the medium chosen and the state shown.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        How many folders are being corrected, and whether they wait their turn.
    """
    ref = body.ref
    target = _identity_target(
        None if ref is None else ref.provider,
        None if ref is None else ref.provider_id,
        body.kind,
        body.folder,
        body.decision_id,
    )
    done = app_services.identities.correct(
        signed_in, target, body.provider, body.provider_id, via=body.via, title=body.title, seen=body.seen
    )
    return FolderIdentityCorrected(
        corrected=done.corrected,
        folders=done.folders,
        queued=any(app_services.runs.tunnel_held_back(one) for one in done.asked),
    )


def _identity_target(
    provider: Provider | None, provider_id: str | None, kind: str | None, folder: str | None, decision_id: str | None
) -> IdentityTarget:
    """Name what a correction is asked of.

    Args:
        provider: The provider of the medium a sheet names.
        provider_id: Its id there.
        kind: What that id names.
        folder: A library folder.
        decision_id: A filed medium's decision.

    Returns:
        The target; one that names nothing is refused by the service.
    """
    medium = None
    if provider is not None and provider_id is not None and kind is not None:
        medium = (parse_media_ref(provider.value, provider_id), kind)
    return IdentityTarget(medium=medium, folder=folder, decision=decision_id)
