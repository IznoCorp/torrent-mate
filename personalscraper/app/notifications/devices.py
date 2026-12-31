"""The signed-in account's push devices and switches (K5 DESIGN § 2.8), and the public web push config.

Session acts with no right to name: an account keeps its own devices and its own switches, and
only those. Which types it is offered follows its ROLE, not the instance's ceiling: the ceiling
forbids writes, and receiving a type is not one, so a read-only instance still shows every choice
the account holds (it refuses changing them).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.accounts.events import OwnAccountMoved
from personalscraper.app.accounts.sessions import SessionService
from personalscraper.app.errors import (
    AppBadRequest,
    AppConflict,
    AppForbidden,
    AppNotFound,
    AppUnauthenticated,
    RefusalCode,
)
from personalscraper.app.notifications.types import NOTIFICATION_RIGHTS, OFFERED_TYPES, NotificationType
from personalscraper.app.store.store import AppStore
from personalscraper.conf.models.api_config import FcmWebConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.push.store import DeadTokenError, PushPlatform

__all__ = ["NotificationSwitch", "PushDevices", "WebPushConfiguration"]


@dataclass(frozen=True)
class NotificationSwitch:
    """One type's switch of the signed-in account.

    Attributes:
        type: The type.
        enabled: Whether its pushes reach the account's devices.
    """

    type: NotificationType
    enabled: bool


@dataclass(frozen=True)
class WebPushConfiguration:
    """The public values a browser obtains its push token with (K5-G8); none is a secret.

    Attributes:
        api_key: Firebase web ``apiKey``.
        auth_domain: Firebase ``authDomain``; ``None`` when the overlay names none.
        project_id: Firebase ``projectId``.
        messaging_sender_id: Firebase ``messagingSenderId``.
        app_id: Firebase web ``appId``.
        vapid_key: The public VAPID key ``getToken`` takes.
    """

    api_key: str
    auth_domain: str | None
    project_id: str
    messaging_sender_id: str
    app_id: str
    vapid_key: str


def _receives(actor: Actor, notification_type: NotificationType) -> bool:
    """Whether the actor's role receives a type, whatever the instance forbids.

    Args:
        actor: The signed-in actor.
        notification_type: The type.

    Returns:
        True for a type asking no right, an Admin, or a role carrying the type's right.
    """
    right = NOTIFICATION_RIGHTS[notification_type]
    return right is None or actor.role_kind is RoleKind.ADMIN or right in actor.role_rights


class PushDevices:
    """Keeps the signed-in account's push devices and switches."""

    def __init__(
        self,
        store: AppStore,
        web: FcmWebConfig | None,
        sessions: SessionService,
        *,
        bus: EventBus,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Build the service; nothing is opened until the first call.

        Args:
            store: The environment's ``app.db``, opened on first use.
            web: The deployment's ``push.fcm.web`` block, ``None`` while it holds none.
            sessions: The session service, which names the session a cookie value holds.
            bus: Where a switch moved is published (``OwnAccountMoved``).
            clock: The epoch clock.
        """
        self._store = store
        self._bus = bus
        self._web = web
        self._sessions = sessions
        self._clock = clock

    @requires("registerPushDevice")
    def register(
        self, actor: Actor, session_token: str, token: str, platform: PushPlatform, user_agent: str | None
    ) -> None:
        """Keep a device's token for the account and its session; a token another account held moves to this one.

        The device receives until that session ends, or the token is registered again.

        Args:
            actor: The signed-in actor; authorised by ``@requires``.
            session_token: The request's session value, whose session the device is registered for.
            token: The FCM registration token.
            platform: The device's family.
            user_agent: The browser's user agent, as sent.

        Raises:
            AppForbidden: ``instance.read_only`` (``@requires``, before anything is written).
            AppUnauthenticated: ``auth.required`` — the session ended since the request was let in.
            AppConflict: ``device.token_dead`` — FCM declared the token dead: the device obtains a new one.
        """
        session_id = self._sessions.live_session_id(session_token)
        if session_id is None:
            raise AppUnauthenticated("The session ended.", code=RefusalCode.AUTH_REQUIRED)
        try:
            self._store.push.upsert(
                account_id=actor.account_id,
                token=token,
                platform=platform,
                user_agent=user_agent,
                now=self._clock(),
                session_id=session_id,
            )
        except DeadTokenError as dead:
            raise AppConflict(
                "The push service declared this token dead.", code=RefusalCode.DEVICE_TOKEN_DEAD
            ) from dead

    @requires("unregisterPushDevice")
    def unregister(self, actor: Actor, token: str) -> None:
        """Stop sending to a device of the account.

        Args:
            actor: The signed-in actor; authorised by ``@requires``.
            token: The FCM registration token, as it was registered.

        Raises:
            AppForbidden: ``instance.read_only`` (``@requires``, before anything is written).
            AppNotFound: ``device.unknown`` — the account holds no live such token; another
                account's is never touched, and answers the same.
        """
        if not self._store.push.unregister(account_id=actor.account_id, token=token, now=self._clock()):
            raise AppNotFound("No device of this account holds that token.", code=RefusalCode.DEVICE_UNKNOWN)

    @requires("readNotificationPreferences")
    def read_preferences(self, actor: Actor) -> list[NotificationSwitch]:
        """The switches of the types the account receives and some code sends.

        A type no code sends yet is left out: its switch would command nothing. A choice the account
        stored for it stays in the store, read again once its sender exists.

        Args:
            actor: The signed-in actor.

        Returns:
            One per received and sent type, in the contract's order; a type with no stored choice is on.
        """
        preferences = self._store.preferences
        return [
            NotificationSwitch(type=one, enabled=preferences.enabled(actor.account_id, one.value))
            for one in OFFERED_TYPES
            if _receives(actor, one)
        ]

    @requires("updateNotificationPreference")
    def set_preference(self, actor: Actor, notification_type: NotificationType, *, enabled: bool) -> NotificationSwitch:
        """Switch one type on or off for the account, on all its devices.

        Args:
            actor: The signed-in actor; authorised by ``@requires``.
            notification_type: The type.
            enabled: Whether its pushes reach the account's devices.

        Returns:
            The switch as now held.

        Raises:
            AppForbidden: ``instance.read_only`` (``@requires``), or ``right.missing`` for a type
                whose right the account does not hold.
            AppBadRequest: ``request.invalid`` naming ``type`` for a type no code sends yet: it is not
                offered, and the choice stored for it is left as it is.
        """
        if notification_type not in OFFERED_TYPES:
            raise AppBadRequest(
                "No code sends this notification type yet.",
                code=RefusalCode.REQUEST_INVALID,
                params={"fields": ["type"]},
            )
        right = NOTIFICATION_RIGHTS[notification_type]
        if right is not None and not _receives(actor, notification_type):
            raise AppForbidden(
                "The signed-in account does not receive this notification type.",
                code=RefusalCode.RIGHT_MISSING,
                params={"rights": [right.value]},
            )
        self._store.preferences.set_enabled(
            actor.account_id, notification_type.value, enabled=enabled, now=self._clock()
        )
        self._bus.emit(OwnAccountMoved(account_ids=(actor.account_id,)))
        return NotificationSwitch(type=notification_type, enabled=enabled)

    @requires("readPushConfiguration")
    def read_configuration(self, actor: Actor) -> WebPushConfiguration | None:
        """The public Web push configuration of this deployment.

        Args:
            actor: The signed-in actor.

        Returns:
            The values; ``None`` while the overlay misses one a token cannot be obtained without.
        """
        web = self._web
        if web is None:
            return None
        api_key, project_id, sender_id = web.api_key, web.project_id, web.messaging_sender_id
        app_id, vapid_key = web.app_id, web.vapid_key
        if not (api_key and project_id and sender_id and app_id and vapid_key):
            return None
        return WebPushConfiguration(
            api_key=api_key,
            auth_domain=web.auth_domain or None,
            project_id=project_id,
            messaging_sender_id=sender_id,
            app_id=app_id,
            vapid_key=vapid_key,
        )
