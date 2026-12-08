"""The ``notifications`` tag's routes: the signed-in account's own notices, push devices and switches.

Its in-app notices, read and marked read; its devices' push tokens, registered and removed; its
switches per notification type; and the public Web push configuration a device registers with.
"""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, Path, Request

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.notifications.types import NotificationType
from personalscraper.app.services import AppServices
from personalscraper.http_v1.contract import PROBLEM_RESPONSES
from personalscraper.http_v1.deps import actor, services
from personalscraper.http_v1.models.notifications import (
    DeviceAcknowledged,
    MarkNoticesReadBody,
    NoticeModel,
    NoticesMarkedRead,
    NoticesModel,
    NotificationPreferenceModel,
    NotificationPreferencesModel,
    NotificationSwitchBody,
    PushConfigurationModel,
    PushDeviceBody,
)
from personalscraper.http_v1.routes.authentication import signed_in_token

router = APIRouter()

#: ``unregisterPushDevice``'s refusals: it names a device (404).
_NAMED_RESPONSES: Final = {**PROBLEM_RESPONSES, 404: PROBLEM_RESPONSES[400]}


@router.get(
    "/notices",
    operation_id="readNotices",
    response_model=NoticesModel,
    response_model_exclude_none=True,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_notices(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> NoticesModel:
    """The signed-in account's in-app notices, the newest first.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        Its notices.
    """
    views = app_services.notices.read_notices(signed_in)
    return NoticesModel(notices=[NoticeModel.from_view(view) for view in views])


@router.post(
    "/notices/read",
    operation_id="markNoticesRead",
    response_model=NoticesMarkedRead,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def mark_notices_read(
    body: MarkNoticesReadBody,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> NoticesMarkedRead:
    """Mark the signed-in account's notices read, up to the one named.

    Args:
        body: The highest notice id marked.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        How many it newly marked.
    """
    return NoticesMarkedRead(marked=app_services.notices.mark_notices_read(signed_in, body.up_to))


@router.post(
    "/notifications/devices",
    operation_id="registerPushDevice",
    response_model=DeviceAcknowledged,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def register_push_device(
    body: PushDeviceBody,
    request: Request,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
    token: Annotated[str, Depends(signed_in_token)],
) -> DeviceAcknowledged:
    """Keep this device's push token for the signed-in account, until its session ends.

    Args:
        body: The token and the device's family.
        request: The incoming request, whose user agent is kept with the device.
        signed_in: The signed-in actor.
        app_services: The application services.
        token: The caller's session value, whose session the device is registered for.

    Returns:
        The acknowledgement.
    """
    app_services.notifications.devices.register(
        signed_in, token, body.token, body.platform, request.headers.get("user-agent")
    )
    return DeviceAcknowledged(ok=True)


@router.delete(
    "/notifications/devices/{token}",
    operation_id="unregisterPushDevice",
    response_model=DeviceAcknowledged,
    status_code=200,
    responses=_NAMED_RESPONSES,
)
def unregister_push_device(
    token: str,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> DeviceAcknowledged:
    """Forget one device of the signed-in account: no push is sent to it again.

    Args:
        token: The FCM registration token, as it was registered.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The acknowledgement.
    """
    app_services.notifications.devices.unregister(signed_in, token)
    return DeviceAcknowledged(ok=True)


@router.get(
    "/notifications/preferences",
    operation_id="readNotificationPreferences",
    response_model=NotificationPreferencesModel,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_notification_preferences(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> NotificationPreferencesModel:
    """The signed-in account's switches, one per type it receives.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        Its switches.
    """
    switches = app_services.notifications.devices.read_preferences(signed_in)
    return NotificationPreferencesModel(preferences=[NotificationPreferenceModel.from_view(one) for one in switches])


@router.put(
    "/notifications/preferences/{type}",
    operation_id="updateNotificationPreference",
    response_model=NotificationPreferenceModel,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def update_notification_preference(
    notification_type: Annotated[NotificationType, Path(alias="type")],
    body: NotificationSwitchBody,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> NotificationPreferenceModel:
    """Switch one notification type on or off for the signed-in account.

    Args:
        notification_type: The type switched.
        body: Whether it reaches the account's devices.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The switch as now held.
    """
    switch = app_services.notifications.devices.set_preference(signed_in, notification_type, enabled=body.enabled)
    return NotificationPreferenceModel.from_view(switch)


@router.get(
    "/notifications/web-config",
    operation_id="readPushConfiguration",
    response_model=PushConfigurationModel,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_push_configuration(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> PushConfigurationModel:
    """The public Web push configuration a device obtains its token with.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The configuration, or ``web: null`` while the deployment holds none.
    """
    return PushConfigurationModel.from_view(app_services.notifications.devices.read_configuration(signed_in))
