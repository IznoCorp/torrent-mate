"""Refusals raised by the application layer, free of any HTTP framework.

v0 answers them through one handler registered in ``web/app.py`` (``{"detail":
detail}`` with the refusal's ``status``), byte-for-byte what Starlette's
``HTTPException`` handler answers for the statuses used here. v1 answers them as
the contract's ``Problem``, from the refusal's ``code`` and ``params``
(``http_v1/problem.py``): the interface composes its sentence from those, never
from ``detail``.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import ClassVar

#: The typed facts a refusal carries for the interface's sentence — never a sentence.
type RefusalParams = Mapping[str, str | int | float | bool | list[str]]


class RefusalCode(StrEnum):
    """The closed set of refusal codes v1 answers (X4).

    Each lot adds its members; the interface owns every word (``fr.json``, by code).
    """

    REQUEST_INVALID = "request.invalid"
    REQUEST_CROSS_ORIGIN = "request.cross_origin"
    REQUEST_KEY_REUSED = "request.key_reused"
    REQUEST_IN_PROGRESS = "request.in_progress"
    ROUTE_UNKNOWN = "route.unknown"
    INTERNAL = "internal"
    AUTH_REQUIRED = "auth.required"
    AUTH_REFUSED = "auth.refused"
    AUTH_PLEX_ONLY = "auth.plex_only"
    AUTH_RATE_LIMITED = "auth.rate_limited"
    AUTH_ACCESS_DISABLED = "auth.access_disabled"
    RIGHT_MISSING = "right.missing"
    INSTANCE_READ_ONLY = "instance.read_only"
    INSTANCE_FORBIDDEN_WRITE = "instance.forbidden_write"
    ACCOUNT_UNKNOWN = "account.unknown"
    ACCOUNT_EMAIL_INVALID = "account.email_invalid"
    ACCOUNT_EMAIL_TAKEN = "account.email_taken"
    ACCOUNT_ADMIN_UNTOUCHABLE = "account.admin_untouchable"
    ACCOUNT_LAST_ADMIN = "account.last_admin"
    ACCOUNT_ACCESS_ADMIN_ONLY = "account.access_admin_only"
    ACCOUNT_OWNER_ACCESS = "account.owner_access"
    ACCOUNT_OWN_ACCESS = "account.own_access"
    ACCOUNT_ADMIN_OWNER_ONLY = "account.admin_owner_only"
    ACCOUNT_OWNER_ADMIN = "account.owner_admin"
    ROLE_UNKNOWN = "role.unknown"
    ROLE_SYSTEM_IMMUTABLE = "role.system_immutable"
    ROLE_OWN_ROLE = "role.own_role"
    ROLE_ESCALATION = "role.escalation"
    ROLE_NAME_REQUIRED = "role.name_required"
    ROLE_NAME_TAKEN = "role.name_taken"
    ROLE_IN_USE = "role.in_use"
    ROLE_DEFAULT = "role.default"
    RIGHT_UNKNOWN = "right.unknown"
    SESSION_UNKNOWN = "session.unknown"
    SESSION_CURRENT = "session.current"
    DEVICE_UNKNOWN = "device.unknown"
    DEVICE_TOKEN_DEAD = "device.token_dead"
    PASSWORD_REQUIRED = "password.required"
    PASSWORD_TOO_SHORT = "password.too_short"
    PASSWORD_TOO_WEAK = "password.too_weak"
    PASSWORD_CURRENT_WRONG = "password.current_wrong"
    PASSWORD_HELD_BY_CLI = "password.held_by_cli"
    PASSWORD_RESET_ADMIN_ONLY = "password.reset_admin_only"
    PASSWORD_RESET_OWN = "password.reset_own"
    PLEX_UNREACHABLE = "plex.unreachable"
    PLEX_SERVER_UNREACHABLE = "plex.server_unreachable"
    PLEX_TOKEN_REFUSED = "plex.token_refused"
    PLEX_PIN_UNKNOWN = "plex.pin_unknown"
    PLEX_PIN_EXPIRED = "plex.pin_expired"
    MEDIA_NOT_FOUND = "media.not_found"
    MEDIA_AMBIGUOUS = "media.ambiguous"
    PROVIDER_UNAVAILABLE = "provider.unavailable"
    LIBRARY_LOCKED = "library.locked"
    LIBRARY_OBLIGATIONS_UNREADABLE = "library.obligations_unreadable"
    LIBRARY_UNAVAILABLE = "library.unavailable"
    ACQUISITION_NOT_FOUND = "acquisition.not_found"
    ACQUISITION_NOT_REQUESTER = "acquisition.not_requester"
    ACQUISITION_FOLLOW_SHARED = "acquisition.follow_shared"
    ACQUISITION_RELEASE_UNAVAILABLE = "acquisition.release_unavailable"
    ACQUISITION_SEASON_UNKNOWN = "acquisition.season_unknown"
    FOLLOW_NOT_RESTORABLE = "follow.not_restorable"
    FOLLOW_AMBIGUOUS = "follow.ambiguous"
    SUGGESTION_NOT_FOUND = "suggestion.not_found"
    STAGING_NOT_IN_TUNNEL = "staging.not_in_tunnel"
    STAGING_NOT_RECLASSIFIED = "staging.not_reclassified"
    STAGING_PLACE_TAKEN = "staging.place_taken"
    STAGING_NOT_ENQUEUEABLE = "staging.not_enqueueable"
    STAGING_IN_TUNNEL = "staging.in_tunnel"
    PLEX_CORRECTION_NO_MATCH = "plex_correction.no_match"
    PLEX_CORRECTION_PLEX_UNREACHABLE = "plex_correction.plex_unreachable"
    PLEX_CORRECTION_IDENTITY_NOT_HELD = "plex_correction.identity_not_held"
    PLEX_CORRECTION_AMBIGUOUS = "plex_correction.ambiguous"
    PLEX_CORRECTION_NO_CANDIDATE = "plex_correction.no_candidate"
    PLEX_CORRECTION_MATCH_REFUSED = "plex_correction.match_refused"
    JOURNEY_ENDED = "journey.ended"
    JOURNEY_FILED = "journey.filed"
    JOURNEY_NOT_AT_PLEX = "journey.not_at_plex"
    JOURNEY_NOT_CLOSED = "journey.not_closed"
    JOURNEY_RUNNING = "journey.running"
    JOURNEY_NOT_FILED = "journey.not_filed"
    JOURNEY_NOTHING_TO_CONFIRM = "journey.nothing_to_confirm"
    TUNNEL_MEDIUM_FILED = "tunnel.medium_filed"
    DECISION_NOT_FOUND = "decision.not_found"
    DECISION_NOT_PENDING = "decision.not_pending"
    DECISION_NOT_SETTLED = "decision.not_settled"
    DECISION_STARTED = "decision.started"
    DECISION_FOLDER_TAKEN = "decision.folder_taken"
    DECISION_MEDIUM_GONE = "decision.medium_gone"
    TRACKER_BROKEN_OBLIGATION_NOT_FOUND = "tracker.broken_obligation_not_found"
    DOWNLOAD_NOT_FOUND = "download.not_found"
    DOWNLOAD_CLIENT_UNAVAILABLE = "download.client_unavailable"
    CROSS_SEED_NOT_RUNNING = "cross_seed.not_running"
    CROSS_SEED_DUPLICATE = "cross_seed.duplicate"
    CROSS_SEED_ENGINE_OFF = "cross_seed.engine_off"
    CROSS_SEED_NOT_SEARCHABLE = "cross_seed.not_searchable"
    CROSS_SEED_NOT_UPLOADABLE = "cross_seed.not_uploadable"
    CROSS_SEED_ALREADY_PUBLISHED = "cross_seed.already_published"
    CROSS_SEED_UNANSWERED = "cross_seed.unanswered"
    CROSS_SEED_SHEET_CHANGED = "cross_seed.sheet_changed"
    CROSS_SEED_DRAFT_EXISTS = "cross_seed.draft_exists"
    CROSS_SEED_NO_DRAFT = "cross_seed.no_draft"
    CROSS_SEED_DRAFT_MISSING = "cross_seed.draft_missing"
    CROSS_SEED_TRACKER_UNAVAILABLE = "cross_seed.tracker_unavailable"
    MAINTENANCE_ACTION_UNKNOWN = "maintenance.action_unknown"
    MAINTENANCE_DUPLICATE = "maintenance.duplicate"
    MAINTENANCE_DRY_RUN_FIRST = "maintenance.dry_run_first"
    MAINTENANCE_JOURNAL_UNAVAILABLE = "maintenance.journal_unavailable"
    CONFIGURATION_FILE_UNKNOWN = "configuration.file_unknown"
    CONFIGURATION_INVALID = "configuration.invalid"
    CONFIGURATION_PASSWORD_IN_URL = "configuration.password_in_url"
    TRACKER_STILL_FAILING = "tracker.still_failing"
    SECRET_UNKNOWN = "secret.unknown"
    SECRET_INVALID = "secret.invalid"
    RESTART_NOT_CONFIGURED = "restart.not_configured"


class AppRefusal(Exception):
    """A refusal raised by the application layer, answered by v0 as ``{"detail": detail}`` with ``status``.

    Attributes:
        status: The HTTP status both v0 and v1 answer it with.
        detail: The refusal's text, carried verbatim from the v0 raise it replaces; v1
            answers it as the Problem's English developer line.
        code: The refusal's code, which v1 answers; ``None`` only on a refusal v0 alone
            raises (v1 answers a code-less refusal as an ``internal`` defect).
        params: The typed facts the interface composes its sentence from (empty when none).

    ``detail`` and ``params`` reach the wire verbatim, so they never carry an
    exception's text, a path, a token or any value from configuration.
    """

    status: ClassVar[int] = 500

    def __init__(
        self,
        detail: str,
        *,
        code: RefusalCode | None = None,
        params: RefusalParams | None = None,
    ) -> None:
        """Carry the refusal's text, its code and its facts.

        Args:
            detail: The refusal's text, answered verbatim as the v0 ``detail``.
            code: The refusal's code, answered by v1.
            params: The typed facts of the refusal; ``None`` means none.
        """
        super().__init__(detail)
        self.detail = detail
        self.code = code
        self.params: RefusalParams = params if params is not None else {}


class AppBadRequest(AppRefusal):
    """The request carries a body or a parameter the contract refuses."""

    status = 400


class AppUnauthenticated(AppRefusal):
    """The request carries no valid session."""

    status = 401


class AppForbidden(AppRefusal):
    """The caller may not do this: a right not held, an instance ceiling, an escalation."""

    status = 403


class AppNotFound(AppRefusal):
    """The named subject does not exist."""

    status = 404


class AppConflict(AppRefusal):
    """The request conflicts with the current state (a duplicate, an already-running launch)."""

    status = 409


class AppValidationError(AppRefusal):
    """The request's options failed validation."""

    status = 422


class AppPreconditionRequired(AppRefusal):
    """A precondition (a fresh dry-run) is required before the request is accepted."""

    status = 428


class AppInternalError(AppRefusal):
    """The application layer failed to carry out an accepted request."""

    status = 500


class AppTooManyRequests(AppRefusal):
    """The caller exceeded a rate limit (the sign-in limiter)."""

    status = 429


class AppUnavailable(AppRefusal):
    """A dependency the request needs is down (plex.tv, the torrent client, the library index)."""

    status = 503
