"""The notification types an account switches, the right each asks of it, and the code that sends it.

The contract's ``NotificationType`` and its ``x-rights`` (``contract/openapi.json``), in the
contract's order, which is the order a list of switches is answered in.
``tests/http_v1/test_notification_devices_routes.py`` holds the two equal.

:data:`NOTIFICATION_SENDERS` is the one table of who sends each type. A type no code sends is not
offered: the served switches leave it out (:data:`OFFERED_TYPES`), so no switch commands nothing,
until its sender is written and named here. ``tests/unit/app/notifications/test_notification_senders.py``
holds every name true.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Final

from personalscraper.app.accounts.rights import Right

__all__ = ["NOTIFICATION_RIGHTS", "NOTIFICATION_SENDERS", "OFFERED_TYPES", "NotificationType"]


class NotificationType(StrEnum):
    """One push type, the unit an account switches on or off; members in the contract's order."""

    OBLIGATION_MET = "obligation.met"
    OBLIGATION_RELEASED = "obligation.released"
    OBLIGATION_BREACHED = "obligation.breached"
    TRACKER_RATIO_LOW = "tracker.ratio_low"
    TRACKER_DISABLED = "tracker.disabled"
    CROSSSEED_FAILED = "crossseed.failed"
    ACQUISITION_ARRIVED = "acquisition.arrived"
    ACQUISITION_TO_HANDLE = "acquisition.to_handle"
    SYSTEM_RUN_FAILED = "system.run_failed"
    SYSTEM_DISK_FULL = "system.disk_full"
    SYSTEM_SERVICE_DOWN = "system.service_down"
    SYSTEM_SUPERVISOR_DOWN = "system.supervisor_down"
    ACCOUNT_SIGN_IN = "account.sign_in"


#: The right an account holds to receive each type; ``None``: every account receives it.
NOTIFICATION_RIGHTS: Final[Mapping[NotificationType, Right | None]] = MappingProxyType(
    {
        NotificationType.OBLIGATION_MET: Right.TRACKERS_VIEW,
        NotificationType.OBLIGATION_RELEASED: Right.TRACKERS_VIEW,
        NotificationType.OBLIGATION_BREACHED: Right.TRACKERS_VIEW,
        NotificationType.TRACKER_RATIO_LOW: Right.TRACKERS_VIEW,
        NotificationType.TRACKER_DISABLED: Right.TRACKERS_VIEW,
        NotificationType.CROSSSEED_FAILED: Right.TRACKERS_VIEW,
        NotificationType.ACQUISITION_ARRIVED: Right.ACQUISITION_FOLLOW,
        NotificationType.ACQUISITION_TO_HANDLE: Right.ACQUISITION_TODO_VIEW,
        NotificationType.SYSTEM_RUN_FAILED: Right.SYSTEM_VIEW,
        NotificationType.SYSTEM_DISK_FULL: Right.SYSTEM_VIEW,
        NotificationType.SYSTEM_SERVICE_DOWN: Right.SYSTEM_VIEW,
        NotificationType.SYSTEM_SUPERVISOR_DOWN: Right.SYSTEM_VIEW,
        NotificationType.ACCOUNT_SIGN_IN: None,
    }
)

#: The relay's methods, which push every type but the sign-in.
_RELAY: Final = "personalscraper.app.notifications.push_events:PushRelay."

#: Where each type is pushed from, ``module:qualified.name`` of the callable that builds its push; ``None``: no
#: code sends it yet (``acquisition.to_handle``: no event says an item entered « À traiter », row 842).
NOTIFICATION_SENDERS: Final[Mapping[NotificationType, str | None]] = MappingProxyType(
    {
        NotificationType.OBLIGATION_MET: f"{_RELAY}on_obligation_satisfied",
        NotificationType.OBLIGATION_RELEASED: f"{_RELAY}on_obligation_released",
        NotificationType.OBLIGATION_BREACHED: f"{_RELAY}on_obligation_breached",
        NotificationType.TRACKER_RATIO_LOW: f"{_RELAY}on_ratio_alert_raised",
        NotificationType.TRACKER_DISABLED: f"{_RELAY}on_tracker_disabled",
        NotificationType.CROSSSEED_FAILED: f"{_RELAY}_relay_cross_seed",
        NotificationType.ACQUISITION_ARRIVED: f"{_RELAY}on_item_dispatched",
        NotificationType.ACQUISITION_TO_HANDLE: None,
        NotificationType.SYSTEM_RUN_FAILED: f"{_RELAY}on_step_errored",
        NotificationType.SYSTEM_DISK_FULL: f"{_RELAY}on_disk_full",
        NotificationType.SYSTEM_SERVICE_DOWN: f"{_RELAY}on_breaker_opened",
        NotificationType.SYSTEM_SUPERVISOR_DOWN: f"{_RELAY}on_service_state_changed",
        NotificationType.ACCOUNT_SIGN_IN: (
            "personalscraper.app.accounts.sign_in_notice:SignInNotifier.on_plex_session_opened"
        ),
    }
)

#: The types an account is offered a switch for: those some code sends, in the contract's order.
OFFERED_TYPES: Final[tuple[NotificationType, ...]] = tuple(
    one for one in NotificationType if NOTIFICATION_SENDERS[one] is not None
)
