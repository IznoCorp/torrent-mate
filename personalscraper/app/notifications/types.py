"""The notification types an account switches, and the right each asks of it.

The contract's ``NotificationType`` and its ``x-rights`` (``contract/openapi.json``), in the
contract's order, which is the order a list of switches is answered in.
``tests/http_v1/test_notification_devices_routes.py`` holds the two equal.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Final

from personalscraper.app.accounts.rights import Right

__all__ = ["NOTIFICATION_RIGHTS", "NotificationType"]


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
