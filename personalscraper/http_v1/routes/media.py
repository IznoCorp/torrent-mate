"""The media routes: one medium's sheet, poster, seasons, cross-seed and rescrape, by provider identity.

The contract files them under its ``media`` tag. Each route parses the wire identity
with :func:`~personalscraper.app.library.identity.parse_media_ref` and makes ONE
service call (the cross-seed's is the trackers', the rest the library's); the sheet answers any identity
the provider knows, held or not.
The poster route answers the library folder's own poster file, the one the library's tiles and
a held medium's sheet point at, with validators and a short private cache; its provider URL when
the file cannot be read.
"""

from __future__ import annotations

from email.utils import formatdate, parsedate_to_datetime
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.responses import RedirectResponse

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.rights import Right
from personalscraper.app.library.identity import MediaKind, Provider, parse_media_ref
from personalscraper.app.library.sheets import LocalPoster, ProviderPoster
from personalscraper.app.services import AppServices
from personalscraper.http_v1.contract import PROBLEM_RESPONSES
from personalscraper.http_v1.deps import actor, services
from personalscraper.http_v1.models.cross_seed import MediaCrossSeedModel
from personalscraper.http_v1.models.media import MediaFiles, MediaSeasons, MediaSheet, RescrapeQueued

router = APIRouter()

#: The reads' refusals: the contract declares 404 for an id the provider does not know.
_READ_RESPONSES = {**PROBLEM_RESPONSES, 404: PROBLEM_RESPONSES[400]}

#: ``rescrapeMedia``'s refusals: 404 for an id no row holds, and no 409 — a rescrape
#: already running is an accepted ask.
_RESCRAPE_RESPONSES = {status: answer for status, answer in _READ_RESPONSES.items() if status != 409}

#: ``readMediaPoster``'s refusals: it changes nothing (no 409); its 503 is the library index
#: that cannot be read (``library.unavailable``), since it reads no provider.
_POSTER_RESPONSES = {status: answer for status, answer in _READ_RESPONSES.items() if status != 409}

#: ``readMediaFiles``'s refusals: the poster's — a read of the library's folders that changes nothing
#: (no 409), 404 for an id no row holds, its 503 the library index that cannot be read.
_FILES_RESPONSES = _POSTER_RESPONSES

#: ``readMediaPoster``'s answer: the file's bytes, under the media type its extension names.
_POSTER_IMAGE: Final = {"schema": {"type": "string", "format": "binary"}}

#: How long a browser keeps a poster without asking again, in seconds: short, so a replaced file shows
#: within minutes, and ``private`` because the answer follows the signed-in session.
POSTER_MAX_AGE_SECONDS: Final = 300

#: A poster the browser keeps for ``POSTER_MAX_AGE_SECONDS``, then revalidates by its validators.
_POSTER_CACHE_CONTROL: Final = f"private, max-age={POSTER_MAX_AGE_SECONDS}"

ProviderParam = Annotated[Provider, Path(description="the provider the identifier belongs to")]
ProviderIdParam = Annotated[str, Path(alias="providerId", description="the identifier at that provider")]
KindParam = Annotated[
    MediaKind | None,
    Query(
        description=(
            "what the medium is. A film and a show can share one provider number, so a caller that knows "
            "which it means names it: it is then the only kind asked, and a held medium of the other kind "
            "answers 404 `media.not_found`. Absent: the show first, then the film."
        )
    ),
]


AheadParam = Annotated[
    bool,
    Query(
        description=(
            "whether the sheet is read before anyone opens it. The library folder of a held medium is then not "
            "looked at, so that a list read ahead opens no disk: the sheet says `folderBeingRead`, and is asked "
            "again without this when it is opened."
        )
    ),
]


def _poster_headers(poster: LocalPoster) -> dict[str, str]:
    """The headers a poster is answered with: the cache policy and, from its stat, its two validators.

    Args:
        poster: The folder's poster.

    Returns:
        ``Cache-Control``, and ``ETag`` (weak, from the file's modification time and size) with
        ``Last-Modified`` when the poster comes from a file.
    """
    headers = {"Cache-Control": _POSTER_CACHE_CONTROL}
    if poster.mtime_ns is not None and poster.size is not None:
        headers["ETag"] = f'W/"{poster.mtime_ns:x}-{poster.size:x}"'
        headers["Last-Modified"] = formatdate(poster.mtime_ns / 1e9, usegmt=True)
    return headers


def _still_fresh(request: Request, headers: dict[str, str]) -> bool:
    """Whether the browser's copy is the file's current one (RFC 9110 § 13.1.3, § 13.1.4).

    ``If-None-Match`` decides when sent (weak comparison); ``If-Modified-Since`` only otherwise.

    Args:
        request: The request.
        headers: The validators the poster is answered with.

    Returns:
        True when the answer is a 304.
    """
    etag = headers.get("ETag")
    if etag is None:
        return False
    sent = request.headers.get("If-None-Match")
    if sent is not None:
        weak = etag.removeprefix("W/")
        return sent.strip() == "*" or any(tag.strip().removeprefix("W/") == weak for tag in sent.split(","))
    since = request.headers.get("If-Modified-Since")
    if since is None:
        return False
    try:
        return parsedate_to_datetime(headers["Last-Modified"]) <= parsedate_to_datetime(since)
    except (TypeError, ValueError):
        return False


@router.get(
    "/media/{provider}/{providerId}",
    operation_id="readMediaSheet",
    response_model=MediaSheet,
    response_model_exclude_unset=True,
    status_code=200,
    responses=_READ_RESPONSES,
)
def read_media_sheet(
    provider: ProviderParam,
    provider_id: ProviderIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
    kind: KindParam = None,
    ahead: AheadParam = False,
) -> MediaSheet:
    """One medium's sheet: the provider's facts crossed with the library's.

    Args:
        provider: The provider the id belongs to.
        provider_id: The id at that provider.
        signed_in: The signed-in actor.
        app_services: The application services.
        kind: ``movie`` or ``show`` when the caller knows what it asks.
        ahead: Whether the sheet is read before anyone opens it.

    Returns:
        The sheet; a film's carries no episodes, seasons or TMDB television id.

    Raises:
        AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
    """
    ref = parse_media_ref(provider.value, provider_id)
    facts = app_services.sheets.read_sheet(signed_in, ref, kind, ahead=ahead)
    sheet = MediaSheet.from_facts(facts)
    # The remote's episode rows draw a picture; asked of Plex only when one is opened.
    if app_services.remote.on and any(
        signed_in.holds(right) for right in (Right.PLAYBACK_VIEW, Right.PLAYBACK_COMMAND)
    ):
        sheet.draw_stills(f"/api/v1/media/{provider.value}/{provider_id}/episodes")
    return sheet


@router.get(
    "/media/{provider}/{providerId}/poster",
    operation_id="readMediaPoster",
    response_class=Response,
    status_code=200,
    responses={
        **_POSTER_RESPONSES,
        200: {"description": "the poster image", "content": {"image/jpeg": _POSTER_IMAGE, "image/png": _POSTER_IMAGE}},
    },
)
def read_media_poster(
    provider: ProviderParam,
    provider_id: ProviderIdParam,
    request: Request,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
    kind: KindParam = None,
) -> Response:
    """The poster file the medium's library folder holds, resolved on its disk now.

    The answer carries a weak ``ETag`` and a ``Last-Modified`` drawn from the file's modification time
    and size, and ``Cache-Control: private, max-age=300``: a browser asks again after five minutes, with
    its validator, and a file unchanged is answered 304 without being read. A held medium whose file cannot
    be read (disk unmounted, file gone) is answered a 302 to its provider's poster URL when its NFO names
    one (never cached); the browser then draws the interface's fallback if that fails too.

    Args:
        provider: The provider the id belongs to.
        provider_id: The id at that provider.
        request: The request, for its validators.
        signed_in: The signed-in actor.
        app_services: The application services.
        kind: ``movie`` or ``show`` when the caller knows what it asks.

    Returns:
        The image, under its media type; a 304 when the browser's copy is current; a 302 to the provider's URL.

    Raises:
        AppBadRequest: ``request.invalid`` naming the field at fault (``provider`` or
            ``providerId``), before any disk is read.
        AppNotFound: ``media.not_found`` when no row holding the id has a live file, or
            when none of its folders holds a poster that can be read inside it.
        AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
    """
    ref = parse_media_ref(provider.value, provider_id)
    poster = app_services.sheets.read_local_poster(signed_in, ref, kind)
    if isinstance(poster, ProviderPoster):
        return RedirectResponse(poster.url, status_code=302, headers={"Cache-Control": "no-store"})
    headers = _poster_headers(poster)
    if _still_fresh(request, headers):
        return Response(status_code=304, headers=headers)
    return Response(content=poster.content, media_type=poster.media_type, headers=headers)


@router.get(
    "/media/{provider}/{providerId}/seasons",
    operation_id="readMediaSeasons",
    response_model=MediaSeasons,
    status_code=200,
    responses=_READ_RESPONSES,
)
def read_media_seasons(
    provider: ProviderParam,
    provider_id: ProviderIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
    kind: KindParam = None,
) -> MediaSeasons:
    """A show's seasons and what the library holds of each.

    Args:
        provider: The provider the id belongs to.
        provider_id: The id at that provider.
        signed_in: The signed-in actor.
        app_services: The application services.
        kind: ``movie`` or ``show`` when the caller knows what it asks.

    Returns:
        The seasons, the held episodes and the aired counts.

    Raises:
        AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
    """
    ref = parse_media_ref(provider.value, provider_id)
    return MediaSeasons.from_facts(app_services.library.read_seasons(signed_in, ref, kind))


@router.get(
    "/media/{provider}/{providerId}/files",
    operation_id="readMediaFiles",
    response_model=MediaFiles,
    status_code=200,
    responses=_FILES_RESPONSES,
)
def read_media_files(
    provider: ProviderParam,
    provider_id: ProviderIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> MediaFiles:
    """The files a deletion of one held medium would remove, measured on its disks.

    Args:
        provider: The provider the id belongs to.
        provider_id: The id at that provider.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        Its videos by name and size, and the other files of its media folders counted and summed.

    Raises:
        AppBadRequest: ``request.invalid`` naming the field at fault, before any disk is read.
        AppNotFound: ``media.not_found`` when no row holding the id has a live file.
        AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
    """
    ref = parse_media_ref(provider.value, provider_id)
    return MediaFiles.from_files(app_services.library.read_files(signed_in, ref))


@router.get(
    "/media/{provider}/{providerId}/cross-seed",
    operation_id="readMediaCrossSeed",
    response_model=MediaCrossSeedModel,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_media_cross_seed(
    provider: ProviderParam,
    provider_id: ProviderIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
    kind: KindParam = None,
) -> MediaCrossSeedModel:
    """The medium's torrents in the download client, each with its cross-seed tracker by tracker.

    Args:
        provider: The provider the id belongs to.
        provider_id: The id at that provider.
        signed_in: The signed-in actor.
        app_services: The application services.
        kind: ``movie`` or ``show`` when the caller knows what it asks.

    Returns:
        The origins; none when no torrent carries the medium, never a 404, and ``clientOff`` when the
        active client is switched off or none is configured.

    Raises:
        AppBadRequest: ``request.invalid`` naming the field at fault (``provider`` or ``providerId``).
        AppUnavailable: ``download.client_unavailable``, the enabled download client does not answer.
    """
    ref = parse_media_ref(provider.value, provider_id)
    return MediaCrossSeedModel.from_sheet(app_services.trackers.downloads.read_media_cross_seed(signed_in, ref, kind))


@router.post(
    "/media/{provider}/{providerId}/rescrape",
    operation_id="rescrapeMedia",
    response_model=RescrapeQueued,
    status_code=202,
    responses=_RESCRAPE_RESPONSES,
)
def rescrape_media(
    provider: ProviderParam,
    provider_id: ProviderIdParam,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
    kind: KindParam = None,
) -> RescrapeQueued:
    """Ask the providers for one medium's metadata again.

    Args:
        provider: The provider the id belongs to.
        provider_id: The id at that provider.
        signed_in: The signed-in actor.
        app_services: The application services.
        kind: ``movie`` or ``show`` when the caller knows what it asks.

    Returns:
        The acceptance: running now, or visibly in file.

    Raises:
        AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
    """
    ref = parse_media_ref(provider.value, provider_id)
    return RescrapeQueued.from_acceptance(app_services.rescrape.request_rescrape(signed_in, ref, kind))
