"""v1 answers every refusal and every failure as a ``Problem`` (X1, DESIGN C.4).

The handlers are registered on the v1 sub-application only: a v0 answer never
becomes a ``Problem``, and v0's ``{"detail"}`` handler never touches a v1 answer.
An unhandled exception is answered by :class:`ProblemOnCrash`, a pure ASGI guard,
rather than by an ``Exception`` handler: Starlette's ``ServerErrorMiddleware``
re-raises after answering, and inside a mount the exception would then reach the
parent with the response already started.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from personalscraper.app.accounts.requirements import OPERATION_RIGHTS
from personalscraper.app.errors import AcquireStoreQuarantined, AppRefusal, RefusalCode
from personalscraper.http_v1.contract import Problem
from personalscraper.http_v1.perimeter import v1_perimeter
from personalscraper.logger import get_logger

log = get_logger("http_v1.problem")

#: The one English title of each refusal code; the interface's words come from ``fr.json``.
REFUSAL_TITLES: Final[Mapping[RefusalCode, str]] = {
    RefusalCode.REQUEST_INVALID: "The request is invalid.",
    RefusalCode.REQUEST_CROSS_ORIGIN: "The request comes from another origin.",
    RefusalCode.REQUEST_KEY_REUSED: "The idempotency key was used for another request.",
    RefusalCode.REQUEST_IN_PROGRESS: "The request with this idempotency key is still running.",
    RefusalCode.ROUTE_UNKNOWN: "No operation answers this method and path.",
    RefusalCode.RUN_NOT_FOUND: "No run answers this identifier.",
    RefusalCode.INTERNAL: "The server failed.",
    RefusalCode.AUTH_REQUIRED: "A signed-in session is required.",
    RefusalCode.AUTH_REFUSED: "The sign-in was refused.",
    RefusalCode.AUTH_PLEX_ONLY: "This account signs in with Plex and holds no password here.",
    RefusalCode.AUTH_RATE_LIMITED: "Too many failed attempts; try again later.",
    RefusalCode.AUTH_ACCESS_DISABLED: "This account's access is cut.",
    RefusalCode.AUTH_ACCOUNT_DELETED: "This session's account was deleted.",
    RefusalCode.AUTH_PASSWORD_RESET: "An administrator changed this account's password.",
    RefusalCode.RIGHT_MISSING: "A right is missing.",
    RefusalCode.INSTANCE_READ_ONLY: "This instance is read-only.",
    RefusalCode.INSTANCE_FORBIDDEN_WRITE: "This instance forbids this write.",
    RefusalCode.ACCOUNT_UNKNOWN: "No account answers this identity.",
    RefusalCode.ACCOUNT_EMAIL_INVALID: "The account's name or e-mail is invalid.",
    RefusalCode.ACCOUNT_EMAIL_TAKEN: "An account already carries this e-mail.",
    RefusalCode.ACCOUNT_ADMIN_UNTOUCHABLE: "Only an Admin touches the Admin role.",
    RefusalCode.ACCOUNT_LAST_ADMIN: "No account would be left on the Admin role.",
    RefusalCode.ACCOUNT_ACCESS_ADMIN_ONLY: "Only an Admin cuts or gives back an account's access.",
    RefusalCode.ACCOUNT_PROFILES_ADMIN_ONLY: "Only an Admin sets the shared Plex profiles.",
    RefusalCode.ACCOUNT_PROFILE_UNKNOWN: "No Plex profile that may be shared answers this number.",
    RefusalCode.ACCOUNT_OWNER_ACCESS: "The server owner's access is never cut.",
    RefusalCode.ACCOUNT_OWN_ACCESS: "An Admin never cuts its own access.",
    RefusalCode.ACCOUNT_DELETE_ADMIN_ONLY: "Only an Admin deletes an account.",
    RefusalCode.ACCOUNT_OWNER_DELETE: "The server owner's account is never deleted.",
    RefusalCode.ACCOUNT_OWN_DELETE: "An Admin never deletes its own account.",
    RefusalCode.ACCOUNT_ADMIN_OWNER_ONLY: "Only the server's owner gives the Admin role.",
    RefusalCode.ACCOUNT_OWNER_ADMIN: "The server owner's account never leaves the Admin role.",
    RefusalCode.ROLE_UNKNOWN: "No role answers this identity.",
    RefusalCode.ROLE_SYSTEM_IMMUTABLE: "The Admin role is not modified.",
    RefusalCode.ROLE_OWN_ROLE: "A manager who is not Admin never touches its own role.",
    RefusalCode.ROLE_ESCALATION: "The change would give rights the caller's role does not hold.",
    RefusalCode.ROLE_NAME_REQUIRED: "A role carries the name the manager typed.",
    RefusalCode.ROLE_NAME_TAKEN: "Another role already carries this name.",
    RefusalCode.ROLE_CHANGED: "The role was renamed meanwhile.",
    RefusalCode.ROLE_IN_USE: "An account holds this role.",
    RefusalCode.ROLE_DEFAULT: "A newcomer starts on this role.",
    RefusalCode.RIGHT_UNKNOWN: "No right answers this name.",
    RefusalCode.PLEX_UNREACHABLE: "plex.tv did not answer.",
    RefusalCode.PLEX_SERVER_UNREACHABLE: "The Plex server did not answer.",
    RefusalCode.PLEX_NOT_CONFIGURED: "No Plex server is configured on this installation.",
    RefusalCode.PLEX_TOKEN_REFUSED: "plex.tv refused the token the sign-in yielded.",
    RefusalCode.PLEX_PIN_UNKNOWN: "No Plex sign-in started in this browser answers this PIN.",
    RefusalCode.PLEX_PIN_EXPIRED: "The Plex PIN expired; start the sign-in again.",
    RefusalCode.SESSION_UNKNOWN: "No live session of this account holds that id.",
    RefusalCode.SESSION_CURRENT: "The current session is ended by signing out.",
    RefusalCode.ACCESS_UNKNOWN: "No assistant access answers this number.",
    RefusalCode.ACCESS_LIMIT: "The account holds as many assistant accesses as it may.",
    RefusalCode.ACCESS_READ_ONLY: "This assistant access only reads.",
    RefusalCode.ACCESS_CLOSED: "This operation is not open to an assistant.",
    RefusalCode.DEVICE_UNKNOWN: "No device of this account holds that token.",
    RefusalCode.DEVICE_TOKEN_DEAD: "The push service declared this token dead.",
    RefusalCode.PASSWORD_REQUIRED: "A local account starts with a password.",
    RefusalCode.PASSWORD_TOO_SHORT: "The password is shorter than the minimum.",
    RefusalCode.PASSWORD_TOO_WEAK: "The password lacks an uppercase letter, a digit or a special character.",
    RefusalCode.PASSWORD_CURRENT_WRONG: "The current password does not match.",
    RefusalCode.PASSWORD_HELD_BY_CLI: "The server owner's fallback password is changed on the server only.",
    RefusalCode.PASSWORD_RESET_ADMIN_ONLY: "Only an Admin resets a password.",
    RefusalCode.PASSWORD_RESET_OWN: "An Admin changes its own password with its current one.",
    RefusalCode.MEDIA_NOT_FOUND: "No medium answers this provider identity.",
    RefusalCode.PLAYBACK_ENDED: "This playback has ended.",
    RefusalCode.PLAYBACK_PLEX_AWAY: "The Plex server is not answering.",
    RefusalCode.REMOTE_OFF: "The remote is off.",
    RefusalCode.REMOTE_DEVICE_GONE: "The device is not there any more.",
    RefusalCode.REMOTE_NOT_LISTED: "This device is not commanded here.",
    RefusalCode.REMOTE_MOVED: "What was expected has changed.",
    RefusalCode.REMOTE_NOT_ACCEPTED: "The device did not take the command.",
    RefusalCode.REMOTE_NO_ANSWER: "The device did not answer in time.",
    RefusalCode.REMOTE_EPISODE_NEEDED: "Who watches is not known: an episode must be chosen.",
    RefusalCode.MEDIA_AMBIGUOUS: "Several library rows or folders hold this provider identity.",
    RefusalCode.MEDIA_OUTSIDE_SANDBOX: "The medium's folders lie outside this environment's own roots.",
    RefusalCode.PROVIDER_UNAVAILABLE: "A metadata provider did not answer.",
    RefusalCode.PROVIDER_KEY_REFUSED: "A metadata provider refuses the key it is given.",
    RefusalCode.LIBRARY_FOLDERS_CHANGED: "The medium's folders changed since they were shown.",
    RefusalCode.LIBRARY_FOLDER_UNREADABLE: "A folder of the medium cannot be read whole.",
    RefusalCode.LIBRARY_KEPT_VIDEO_UNSOUND: "A video of the folder kept is not proved sound.",
    RefusalCode.LIBRARY_CORRECTION_REFUSED: "The episode file cannot be renamed so.",
    RefusalCode.LIBRARY_FILE_NOT_WAITING: "The file waits no more: renamed, accepted or no longer listed.",
    RefusalCode.LIBRARY_CORRECTION_GONE: "The correction stands no more: undone, closed or no longer listed.",
    RefusalCode.LIBRARY_LOCKED: "The pipeline holds the library.",
    RefusalCode.LIBRARY_DISK_AWAY: "The disk that holds the medium is not there.",
    RefusalCode.LIBRARY_ID_ELSEWHERE: "Another folder of the library holds the medium chosen.",
    RefusalCode.LIBRARY_OBLIGATIONS_UNREADABLE: "The seed obligations cannot be read.",
    RefusalCode.LIBRARY_UNAVAILABLE: "The library index cannot be read.",
    RefusalCode.ACQUISITION_NOT_FOUND: "No follow, request or owned medium answers this acquisition key.",
    RefusalCode.ACQUISITION_NOT_REQUESTER: "The signed-in account did not ask for this acquisition.",
    RefusalCode.ACQUISITION_FOLLOW_SHARED: "Other accounts asked for this follow too: each pauses it for itself.",
    RefusalCode.ACQUISITION_RELEASE_UNAVAILABLE: "The picked release's row cannot take it now.",
    RefusalCode.ACQUISITION_RELEASE_CHOSEN: "A release was just chosen for this acquisition.",
    RefusalCode.ACQUISITION_HELD: "The library already holds it.",
    RefusalCode.ACQUISITION_SEASON_UNKNOWN: "The episode list of that show is not known yet.",
    RefusalCode.ACQUISITION_NOTHING_SOUGHT: "No ask of this follow waits on a search.",
    RefusalCode.ACQUISITION_CLIENT_SILENT: "The torrent client says nothing of the removed follow's download.",
    RefusalCode.ACQUISITION_STILL_ARRIVING: "The removed follow's download is still awaited.",
    RefusalCode.ACQUISITION_NOW_FOLLOWED: "The medium is followed now: dropping its request would end the follow.",
    RefusalCode.ACQUISITION_STORE_QUARANTINED: "The acquisition store was set aside as damaged.",
    RefusalCode.ACQUISITION_STORE_UNREADABLE: "The acquisition store cannot be read.",
    RefusalCode.FOLLOW_NOT_RESTORABLE: "Nothing removed under this acquisition key can be put back.",
    RefusalCode.FOLLOW_AMBIGUOUS: "Several follow rows hold this provider identity.",
    RefusalCode.FOLLOW_PAUSED: "The follow is paused: no search takes its asks.",
    RefusalCode.FOLLOW_COMPLETE: "The show has ended and the library holds every episode.",
    RefusalCode.FOLLOW_NOT_RELEASED: "The film is not out: no release of it can exist yet.",
    RefusalCode.REPLACEMENT_FILM_ONLY: "Only a film is replaced.",
    RefusalCode.REPLACEMENT_NOT_HELD: "The library holds no film under this identity.",
    RefusalCode.REPLACEMENT_ALREADY_ASKED: "A replacement of this film is already asked.",
    RefusalCode.REPLACEMENT_NOT_BETTER: "The quality asked is not above the one of the copy in place.",
    RefusalCode.REPLACEMENT_QUALITY_UNKNOWN: "The quality of the copy in place is not known.",
    RefusalCode.REPLACEMENT_OWNERSHIP_UNKNOWN: "Whether the library holds this film cannot be read.",
    RefusalCode.SUGGESTION_NOT_FOUND: "No suggestion answers this id.",
    RefusalCode.STAGING_NOT_IN_TUNNEL: "No tunnel carries this staged medium.",
    RefusalCode.STAGING_NOT_RECLASSIFIED: "This staged medium was never reclassified.",
    RefusalCode.STAGING_PLACE_TAKEN: "A folder of that name already holds the place.",
    RefusalCode.STAGING_NOT_ENQUEUEABLE: "This staged medium is not one a decision resolves.",
    RefusalCode.STAGING_IN_TUNNEL: "A tunnel on its way carries this staged medium.",
    RefusalCode.QUARANTINE_NOT_RETURNABLE: "This entry does not say which library folder it came from.",
    RefusalCode.QUARANTINE_FOLDER_GONE: "The library folder these files came from is not there.",
    RefusalCode.STAGING_QUARANTINE_UNREADABLE: "The quarantine cannot be read.",
    RefusalCode.STAGING_FOLDER_GONE: "The folder left the staging.",
    RefusalCode.STAGING_UNREADABLE: "The staging cannot be read.",
    RefusalCode.PLEX_CORRECTION_NO_MATCH: "Plex shows no item to correct.",
    RefusalCode.PLEX_CORRECTION_PLEX_UNREACHABLE: "Plex does not answer the correction.",
    RefusalCode.PLEX_CORRECTION_IDENTITY_NOT_HELD: "The correction names another identity than the one held.",
    RefusalCode.PLEX_CORRECTION_AMBIGUOUS: "Plex offers several matches for the identity held.",
    RefusalCode.PLEX_CORRECTION_NO_CANDIDATE: "Plex offers no match for the identity held.",
    RefusalCode.PLEX_CORRECTION_MATCH_REFUSED: "Plex refused the new match.",
    RefusalCode.JOURNEY_ENDED: "This journey has ended: nothing moves it again.",
    RefusalCode.JOURNEY_FILED: "This journey's medium is filed: it is not scraped again.",
    RefusalCode.JOURNEY_NOT_AT_PLEX: "This journey waits on no Plex match.",
    RefusalCode.JOURNEY_NOT_CLOSED: "This journey is not closed: there is no closure to mark seen.",
    RefusalCode.JOURNEY_RUNNING: "This journey is running: it is abandoned once it stops.",
    RefusalCode.JOURNEY_NOT_FILED: "This journey's medium is not filed: its staged folder is discarded instead.",
    RefusalCode.JOURNEY_YEAR_NOT_AWAITED: "This journey waits on no year: another cause blocks it, or it goes on.",
    RefusalCode.JOURNEY_AUDIO_NOT_AWAITED: "This journey asks nothing about its audio, or no longer.",
    RefusalCode.JOURNEY_NOTHING_TO_CONFIRM: "Plex shows no item for this folder: there is no match to confirm.",
    RefusalCode.JOURNEY_PLEX_MATCH_CHANGED: "Plex shows another match than the one you answered.",
    RefusalCode.TUNNEL_MEDIUM_FILED: "The tunnel's medium is filed: it left the staging.",
    RefusalCode.DECISION_NOT_FOUND: "No decision answers this id.",
    RefusalCode.DECISION_NOT_PENDING: "This decision is already settled.",
    RefusalCode.DECISION_NOT_SETTLED: "This decision is not settled so: no operator resolved it, or it still waits.",
    RefusalCode.DECISION_STARTED: "The tunnel carrying this decision's medium has started its scrape.",
    RefusalCode.DECISION_FILING: "The medium is being filed: it is corrected once it is in the library.",
    RefusalCode.DECISION_FOLDER_TAKEN: "The medium's library folder is another decision's.",
    RefusalCode.DECISION_MEDIUM_GONE: "No tunnel and no staged folder carries this decision's medium.",
    RefusalCode.TRACKER_NOT_FOUND: "The configuration names no such tracker.",
    RefusalCode.TRACKER_BROKEN_OBLIGATION_NOT_FOUND: "That tracker has no broken obligation on that torrent.",
    RefusalCode.DOWNLOAD_NOT_FOUND: "The download client holds no such entry.",
    RefusalCode.RATIO_OFF: "RWK is off.",
    RefusalCode.RATIO_NO_TRACKER: "No tracker is switched on for RWK.",
    RefusalCode.RATIO_CANDIDATE_NOT_FOUND: "The last pass lists no such candidate.",
    RefusalCode.DOWNLOAD_CLIENT_UNAVAILABLE: "The download client did not answer.",
    RefusalCode.CROSS_SEED_NOT_RUNNING: "This cross-seed does not run: there is nothing to cut.",
    RefusalCode.CROSS_SEED_DUPLICATE: "That cross-seed already waits, runs or is being worked on.",
    RefusalCode.CROSS_SEED_ENGINE_OFF: "The cross-seed engine is off: it searches and injects nothing.",
    RefusalCode.CROSS_SEED_NOT_SEARCHABLE: "This cross-seed may not be searched.",
    RefusalCode.CROSS_SEED_NOT_UPLOADABLE: "This cross-seed may not take that publication gesture.",
    RefusalCode.CROSS_SEED_ALREADY_PUBLISHED: "This tracker already took the publication.",
    RefusalCode.CROSS_SEED_UNANSWERED: "The last publication had no answer: it is settled first.",
    RefusalCode.CROSS_SEED_SHEET_CHANGED: "The sheet changed since it was read.",
    RefusalCode.CROSS_SEED_DRAFT_EXISTS: "This cross-seed already holds a draft.",
    RefusalCode.CROSS_SEED_NO_DRAFT: "This cross-seed holds no draft.",
    RefusalCode.CROSS_SEED_DRAFT_MISSING: "The tracker does not have that draft.",
    RefusalCode.CROSS_SEED_TRACKER_UNAVAILABLE: "The tracker refused or did not answer.",
    RefusalCode.MAINTENANCE_ACTION_UNKNOWN: "No maintenance action carries that identifier.",
    RefusalCode.ACT_UNKNOWN: "No queued act answers this identifier.",
    RefusalCode.ACT_STARTED: "This act no longer waits: it runs, or it has ended.",
    RefusalCode.MAINTENANCE_DUPLICATE: "The same action already waits or runs.",
    RefusalCode.MAINTENANCE_DRY_RUN_FIRST: "A successful dry run of this action is required first.",
    RefusalCode.MAINTENANCE_JOURNAL_UNAVAILABLE: "The deletion journal does not answer.",
    RefusalCode.CONFIGURATION_FILE_UNKNOWN: "This environment has no configuration file of that name.",
    RefusalCode.CONFIGURATION_INVALID: "The configuration would not load with these values.",
    RefusalCode.CONFIGURATION_PASSWORD_IN_URL: "An address in the configuration may not carry a password.",
    RefusalCode.TRACKER_STILL_FAILING: "This tracker still fails: it is not switched on.",
    RefusalCode.SECRET_UNKNOWN: "No secret of that name is set here.",
    RefusalCode.SECRET_INVALID: "This value cannot be written to the env file as typed.",
    RefusalCode.RESTART_NOT_CONFIGURED: "No restart is configured for this instance.",
}

_INTERNAL_DETAIL: Final[str] = "An unexpected error occurred."
_ROUTE_UNKNOWN_STATUSES: Final[frozenset[int]] = frozenset({404, 405})


def problem_response(
    status: int,
    code: RefusalCode,
    detail: str,
    params: Mapping[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    """Build the JSON answer of one ``Problem``.

    Args:
        status: The HTTP status.
        code: The refusal's code; its title comes from :data:`REFUSAL_TITLES`.
        detail: The English developer line.
        params: The typed facts of the refusal.
        headers: Extra response headers (``Allow`` on a 405).

    Returns:
        The response, media type ``application/json`` as the contract declares.
    """
    body = Problem(status=status, title=REFUSAL_TITLES[code], detail=detail, code=code, params=dict(params or {}))
    return JSONResponse(
        body.model_dump(mode="json", by_alias=True),
        status_code=status,
        headers=dict(headers) if headers else None,
    )


def _internal() -> JSONResponse:
    """Build the 500 ``internal`` answer, which says nothing of the failure.

    Returns:
        The response.
    """
    return problem_response(500, RefusalCode.INTERNAL, _INTERNAL_DETAIL)


async def _invalid_request(request: Request, fields: list[str]) -> JSONResponse:
    """Answer an invalid request, unless the perimeter refuses it first.

    A body no parser reads is refused while it is read, before the dependencies run: the
    perimeter is applied here, so its refusal comes first all the same. A route naming no
    operation of the table, or one the perimeter already let in, is answered at once.

    Args:
        request: The refused request.
        fields: The dotted locations refused.

    Returns:
        The perimeter's refusal, else 400 ``request.invalid``.
    """
    operation_id = getattr(request.scope.get("route"), "operation_id", None)
    if not hasattr(request.state, "actor") and operation_id in OPERATION_RIGHTS:
        try:
            await run_in_threadpool(v1_perimeter, request)
        except AppRefusal as exc:
            if exc.code is None:
                return _internal()
            return problem_response(exc.status, exc.code, exc.detail, exc.params)
    return problem_response(
        400, RefusalCode.REQUEST_INVALID, "The request does not match the contract.", {"fields": fields}
    )


def install_problem_handlers(app: FastAPI) -> None:
    """Register the handlers answering refusals, refused requests and unknown routes as ``Problem``.

    Args:
        app: The v1 sub-application (never the v0 parent).
    """

    @app.exception_handler(AppRefusal)
    async def _app_refusal(request: Request, exc: AppRefusal) -> JSONResponse:
        """Answer an application-layer refusal.

        Args:
            request: The refused request.
            exc: The refusal.

        Returns:
            Its status, code and params; a code-less refusal is a v1 defect, answered 500.
        """
        if exc.code is None:
            log.error("v1_codeless_refusal", refusal=type(exc).__name__, path=request.url.path)
            return _internal()
        return problem_response(exc.status, exc.code, exc.detail, exc.params)

    @app.exception_handler(AcquireStoreQuarantined)
    async def _acquire_store_quarantined(request: Request, exc: AcquireStoreQuarantined) -> JSONResponse:
        """Answer a request that met ``acquire.db`` set aside as damaged, or unreadable (rows 994-998).

        The store refuses to open while a quarantined copy lies beside it: every screen reading the
        acquisitions answered a 500 that said nothing of it. The same error is raised by a read-only
        reader that met the file malformed and moved nothing, and for a folder that cannot be listed:
        those say the store cannot be read, never a quarantine that did not happen.

        Args:
            request: The refused request.
            exc: The store's refusal; its text names paths and stays in the log.

        Returns:
            503 ``acquisition.store_quarantined`` when a copy was set aside, else 503
            ``acquisition.store_unreadable``; no param.
        """
        log.error("v1_acquire_store_quarantined", path=request.url.path, set_aside=exc.set_aside, error=str(exc))
        if not exc.set_aside:
            return problem_response(
                503,
                RefusalCode.ACQUISITION_STORE_UNREADABLE,
                "The acquisition store cannot be read; nothing is read or written until it is repaired.",
            )
        return problem_response(
            503,
            RefusalCode.ACQUISITION_STORE_QUARANTINED,
            "The acquisition store was set aside as damaged; nothing is read or written until it is restored.",
        )

    @app.exception_handler(RequestValidationError)
    async def _request_invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        """Answer a body or parameter the contract refuses, naming where and never the value.

        Args:
            request: The refused request.
            exc: FastAPI's validation failure.

        Returns:
            The perimeter's refusal, else 400 ``request.invalid``, ``params.fields`` the dotted locations.
        """
        fields = sorted({".".join(str(part) for part in error["loc"]) for error in exc.errors()})
        return await _invalid_request(request, fields)

    @app.exception_handler(HTTPException)
    async def _http_exception(request: Request, exc: HTTPException) -> JSONResponse:
        """Answer the framework's own refusals: no route at that path and method, or a body it cannot read.

        Args:
            request: The refused request.
            exc: The router's exception.

        Returns:
            404/405 ``route.unknown``; for a body that is no text, the perimeter's refusal, else
            400 ``request.invalid``; any other status is a v1 defect (a v1 route raises refusals,
            never ``HTTPException``), answered 500.
        """
        # FastAPI's own 400, raised while it reads a body: not UTF-8, nested without end, a number without end.
        if exc.status_code == 400:
            return await _invalid_request(request, ["body"])
        if exc.status_code in _ROUTE_UNKNOWN_STATUSES:
            return problem_response(
                exc.status_code,
                RefusalCode.ROUTE_UNKNOWN,
                "No v1 operation at this method and path.",
                headers=exc.headers,
            )
        log.error("v1_http_exception", status=exc.status_code, path=request.url.path)
        return _internal()


class ProblemOnCrash:
    """Pure ASGI guard: an unhandled exception becomes a 500 ``internal`` Problem.

    Sits inside the sub-application's ``ServerErrorMiddleware``, so the exception
    never reaches it — nor the parent, when the sub-application is mounted. The
    traceback goes to the log, never to the body. Once the response has started
    nothing can be answered any more: the response is left incomplete, which the
    server ends by closing the connection. It never re-raises.
    """

    def __init__(self, app: ASGIApp) -> None:
        """Wrap the application.

        Args:
            app: The inner ASGI application.
        """
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Run the inner application, answering a crash before the response starts.

        Args:
            scope: The ASGI scope.
            receive: The ASGI receive channel.
            send: The ASGI send channel.

        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def _send(message: Message) -> None:
            """Forward one message, noting whether the response has started.

            Args:
                message: The ASGI message the inner application sends.
            """
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, _send)
        except Exception:
            log.error("v1_unhandled_exception", path=scope.get("path"), started=started, exc_info=True)
            if not started:
                await _internal()(scope, receive, send)
