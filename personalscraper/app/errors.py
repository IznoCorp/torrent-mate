"""Refusals raised by the application layer, free of any HTTP framework.

v1 answers them as the contract's ``Problem``, from the refusal's ``code`` and ``params``
(``http_v1/problem.py``): the interface composes its sentence from those, never
from ``detail``.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import ClassVar

# The acquire store's refusal to open while a quarantined copy lies beside it, named here for the v1
# interface, which never imports the engine: it answers it ``acquisition.store_quarantined`` when a copy
# was set aside, ``acquisition.store_unreadable`` when the file was read malformed where it lies or its
# folder cannot be listed.
from personalscraper.acquire.errors import AcquireCorruptError
from personalscraper.core import refuses_key

AcquireStoreQuarantined = AcquireCorruptError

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
    RUN_NOT_FOUND = "run.not_found"
    INTERNAL = "internal"
    AUTH_REQUIRED = "auth.required"
    AUTH_REFUSED = "auth.refused"
    AUTH_PLEX_ONLY = "auth.plex_only"
    AUTH_RATE_LIMITED = "auth.rate_limited"
    AUTH_ACCESS_DISABLED = "auth.access_disabled"
    AUTH_ACCOUNT_DELETED = "auth.account_deleted"
    AUTH_PASSWORD_RESET = "auth.password_reset"
    RIGHT_MISSING = "right.missing"
    INSTANCE_READ_ONLY = "instance.read_only"
    INSTANCE_FORBIDDEN_WRITE = "instance.forbidden_write"
    ACCOUNT_UNKNOWN = "account.unknown"
    ACCOUNT_EMAIL_INVALID = "account.email_invalid"
    ACCOUNT_EMAIL_TAKEN = "account.email_taken"
    ACCOUNT_ADMIN_UNTOUCHABLE = "account.admin_untouchable"
    ACCOUNT_LAST_ADMIN = "account.last_admin"
    ACCOUNT_ACCESS_ADMIN_ONLY = "account.access_admin_only"
    ACCOUNT_PROFILES_ADMIN_ONLY = "account.profiles_admin_only"
    ACCOUNT_PROFILE_UNKNOWN = "account.profile_unknown"
    ACCOUNT_OWNER_ACCESS = "account.owner_access"
    ACCOUNT_OWN_ACCESS = "account.own_access"
    ACCOUNT_DELETE_ADMIN_ONLY = "account.delete_admin_only"
    ACCOUNT_OWNER_DELETE = "account.owner_delete"
    ACCOUNT_OWN_DELETE = "account.own_delete"
    ACCOUNT_ADMIN_OWNER_ONLY = "account.admin_owner_only"
    ACCOUNT_OWNER_ADMIN = "account.owner_admin"
    ROLE_UNKNOWN = "role.unknown"
    ROLE_SYSTEM_IMMUTABLE = "role.system_immutable"
    ROLE_OWN_ROLE = "role.own_role"
    ROLE_ESCALATION = "role.escalation"
    ROLE_NAME_REQUIRED = "role.name_required"
    ROLE_NAME_TAKEN = "role.name_taken"
    ROLE_CHANGED = "role.changed"
    ROLE_IN_USE = "role.in_use"
    ROLE_DEFAULT = "role.default"
    RIGHT_UNKNOWN = "right.unknown"
    SESSION_UNKNOWN = "session.unknown"
    SESSION_CURRENT = "session.current"
    ACCESS_UNKNOWN = "access.unknown"
    ACCESS_LIMIT = "access.limit"
    ACCESS_READ_ONLY = "access.read_only"
    ACCESS_CLOSED = "access.closed"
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
    PLEX_NOT_CONFIGURED = "plex.not_configured"
    PLEX_TOKEN_REFUSED = "plex.token_refused"
    PLEX_PIN_UNKNOWN = "plex.pin_unknown"
    PLEX_PIN_EXPIRED = "plex.pin_expired"
    MEDIA_NOT_FOUND = "media.not_found"
    PLAYBACK_ENDED = "playback.ended"
    PLAYBACK_PLEX_AWAY = "playback.plex_away"
    REMOTE_OFF = "remote.off"
    REMOTE_DEVICE_GONE = "remote.device_gone"
    REMOTE_NOT_LISTED = "remote.not_listed"
    REMOTE_MOVED = "remote.moved"
    REMOTE_NOT_ACCEPTED = "remote.not_accepted"
    REMOTE_NO_ANSWER = "remote.no_answer"
    REMOTE_EPISODE_NEEDED = "remote.episode_needed"
    MEDIA_AMBIGUOUS = "media.ambiguous"
    MEDIA_OUTSIDE_SANDBOX = "media.outside_sandbox"
    PROVIDER_UNAVAILABLE = "provider.unavailable"
    PROVIDER_KEY_REFUSED = "provider.key_refused"
    LIBRARY_FOLDERS_CHANGED = "library.folders_changed"
    LIBRARY_CORRECTION_REFUSED = "library.correction_refused"
    LIBRARY_CORRECTION_GONE = "library.correction_gone"
    LIBRARY_FILE_NOT_WAITING = "library.file_not_waiting"
    LIBRARY_FOLDER_UNREADABLE = "library.folder_unreadable"
    LIBRARY_KEPT_VIDEO_UNSOUND = "library.kept_video_unsound"
    LIBRARY_LOCKED = "library.locked"
    LIBRARY_DISK_AWAY = "library.disk_away"
    LIBRARY_ID_ELSEWHERE = "library.id_elsewhere"
    LIBRARY_OBLIGATIONS_UNREADABLE = "library.obligations_unreadable"
    LIBRARY_UNAVAILABLE = "library.unavailable"
    ACQUISITION_NOT_FOUND = "acquisition.not_found"
    ACQUISITION_NOT_REQUESTER = "acquisition.not_requester"
    ACQUISITION_FOLLOW_SHARED = "acquisition.follow_shared"
    ACQUISITION_RELEASE_UNAVAILABLE = "acquisition.release_unavailable"
    ACQUISITION_RELEASE_CHOSEN = "acquisition.release_chosen"
    ACQUISITION_HELD = "acquisition.held"
    ACQUISITION_SEASON_UNKNOWN = "acquisition.season_unknown"
    ACQUISITION_NOTHING_SOUGHT = "acquisition.nothing_sought"
    ACQUISITION_CLIENT_SILENT = "acquisition.client_silent"
    ACQUISITION_STILL_ARRIVING = "acquisition.still_arriving"
    ACQUISITION_NOW_FOLLOWED = "acquisition.now_followed"
    ACQUISITION_STORE_QUARANTINED = "acquisition.store_quarantined"
    ACQUISITION_STORE_UNREADABLE = "acquisition.store_unreadable"
    FOLLOW_NOT_RESTORABLE = "follow.not_restorable"
    FOLLOW_AMBIGUOUS = "follow.ambiguous"
    FOLLOW_PAUSED = "follow.paused"
    FOLLOW_NOT_RELEASED = "follow.not_released"
    FOLLOW_COMPLETE = "follow.complete"
    REPLACEMENT_FILM_ONLY = "replacement.film_only"
    REPLACEMENT_NOT_HELD = "replacement.not_held"
    REPLACEMENT_ALREADY_ASKED = "replacement.already_asked"
    REPLACEMENT_NOT_BETTER = "replacement.not_better"
    REPLACEMENT_QUALITY_UNKNOWN = "replacement.quality_unknown"
    REPLACEMENT_OWNERSHIP_UNKNOWN = "replacement.ownership_unknown"
    SUGGESTION_NOT_FOUND = "suggestion.not_found"
    STAGING_NOT_IN_TUNNEL = "staging.not_in_tunnel"
    STAGING_NOT_RECLASSIFIED = "staging.not_reclassified"
    STAGING_PLACE_TAKEN = "staging.place_taken"
    STAGING_NOT_ENQUEUEABLE = "staging.not_enqueueable"
    STAGING_IN_TUNNEL = "staging.in_tunnel"
    QUARANTINE_NOT_RETURNABLE = "quarantine.not_returnable"
    QUARANTINE_FOLDER_GONE = "quarantine.folder_gone"
    STAGING_QUARANTINE_UNREADABLE = "staging.quarantine_unreadable"
    STAGING_FOLDER_GONE = "staging.folder_gone"
    STAGING_UNREADABLE = "staging.unreadable"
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
    JOURNEY_YEAR_NOT_AWAITED = "journey.year_not_awaited"
    JOURNEY_AUDIO_NOT_AWAITED = "journey.audio_not_awaited"
    JOURNEY_NOTHING_TO_CONFIRM = "journey.nothing_to_confirm"
    JOURNEY_PLEX_MATCH_CHANGED = "journey.plex_match_changed"
    TUNNEL_MEDIUM_FILED = "tunnel.medium_filed"
    DECISION_NOT_FOUND = "decision.not_found"
    DECISION_NOT_PENDING = "decision.not_pending"
    DECISION_NOT_SETTLED = "decision.not_settled"
    DECISION_STARTED = "decision.started"
    DECISION_FILING = "decision.filing"
    DECISION_FOLDER_TAKEN = "decision.folder_taken"
    DECISION_MEDIUM_GONE = "decision.medium_gone"
    TRACKER_NOT_FOUND = "tracker.not_found"
    TRACKER_BROKEN_OBLIGATION_NOT_FOUND = "tracker.broken_obligation_not_found"
    DOWNLOAD_NOT_FOUND = "download.not_found"
    RATIO_OFF = "ratio.off"
    RATIO_NO_TRACKER = "ratio.no_tracker"
    RATIO_CANDIDATE_NOT_FOUND = "ratio.candidate_not_found"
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
    ACT_UNKNOWN = "act.unknown"
    ACT_STARTED = "act.started"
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
    """A refusal raised by the application layer, answered by v1 as the contract's ``Problem``.

    Attributes:
        status: The HTTP status v1 answers it with.
        detail: The refusal's text, which v1 answers as the Problem's English developer line.
        code: The refusal's code, which v1 answers; v1 answers a code-less refusal as an
            ``internal`` defect.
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
            detail: The refusal's text, the Problem's developer line.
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


class AppInternalError(AppRefusal):
    """The application layer failed to carry out an accepted request."""

    status = 500


class AppTooManyRequests(AppRefusal):
    """The caller exceeded a rate limit (the sign-in limiter)."""

    status = 429


class AppUnavailable(AppRefusal):
    """A dependency the request needs is down (plex.tv, the torrent client, the library index)."""

    status = 503


def provider_refusal(provider: str, *failures: BaseException) -> AppUnavailable:
    """Build the refusal for a metadata provider that gave no answer, telling a refused key from an outage.

    A provider answering 401 or 403 refuses the key it is given: said as an outage (« try again in a
    moment »), the refusal sent its reader to wait for what only a new key repairs. The failures are
    read through their causes, since a client may wrap what the transport raised.

    Args:
        provider: The provider asked.
        *failures: What the calls raised; with several, every one must be a refused key for the
            refusal to be one (an outage beside a refused key is still an outage of the whole).

    Returns:
        ``provider.key_refused`` when every failure is a refused key, ``provider.unavailable``
        otherwise, naming the provider.
    """
    if failures and all(refuses_key(failure) for failure in failures):
        return AppUnavailable(
            "A metadata provider refuses the key it is given.",
            code=RefusalCode.PROVIDER_KEY_REFUSED,
            params={"provider": provider},
        )
    return AppUnavailable(
        "A metadata provider did not answer.", code=RefusalCode.PROVIDER_UNAVAILABLE, params={"provider": provider}
    )
