"""The ``notifications`` tag's bodies: the account's in-app notices, push devices, switches and web config."""

from __future__ import annotations

from typing import Final, Literal

from pydantic import Field

from personalscraper.app.accounts.notices import NoticeView
from personalscraper.app.notifications.devices import NotificationSwitch, WebPushConfiguration
from personalscraper.app.notifications.types import NotificationType
from personalscraper.http_v1.contract import SQLITE_MAX_INTEGER, ContractModel

#: The longest FCM registration token accepted; Firebase's are a few hundred characters.
PUSH_TOKEN_MAX_LENGTH: Final = 4096


class NoticeModel(ContractModel):
    """The contract's ``Notice``: one in-app notice of the signed-in account.

    Attributes:
        id: Its key.
        code: What it tells, as a code the interface words (``NoticeCode``): an account's own notice, or a
            ``system.*`` push kept under its push code, or one of the things a morning's grouped push counted.
        params: The code's parameters — facts, never words.
        created_at: When it was raised (epoch seconds).
        read_at: When the account marked it read (epoch seconds); absent while unread.
    """

    id: int
    code: Literal[
        "account.plex.refused",
        "account.sign_in.device",
        "account.sign_in.unknown_device",
        "acquisition.arrived.replaced",
        "acquisition.arrived.stopped",
        "system.supervisor.boot_refused",
        "system.run_failed",
        "system.run_failed.job",
        "system.run_failed.client_down",
        "system.disk_full",
        "system.disk_full.followed",
        "system.disk_full.unreadable",
        "system.service_down",
        "system.service_down.key_refused",
        "system.service_down.log_errors",
        "system.service_down.log_unreadable",
        "system.service_down.disk_unmounted",
        "system.service_down.disks_unmounted",
        "system.service_down.media_owed",
        "system.service_down.plex_gone",
        "system.service_down.backup_old",
        "system.supervisor_down",
        "obligation.met.seed_time",
        "obligation.met.ratio",
        "obligation.met.several",
        "obligation.released.removed_here",
        "obligation.released.gone_from_client",
        "obligation.released.several",
        "obligation.breached.removed_here",
        "obligation.breached.gone_from_client",
        "obligation.breached.files_gone",
        "tracker.ratio_low",
        "tracker.disabled",
        "crossseed.failed",
        "crossseed.failed.fetch_failed",
        "crossseed.failed.magnet_not_supported",
        "crossseed.failed.parse_failed",
        "crossseed.failed.inject_failed",
        "crossseed.failed.obligation_write_failed",
        "crossseed.failed.verify_timeout",
        "crossseed.failed.recheck_failed",
        "crossseed.failed.creation_failed",
        "crossseed.failed.publish_failed",
        "acquisition.arrived",
        "acquisition.arrived.episode",
        "acquisition.arrived.episodes",
        "acquisition.arrived.episode_count",
        "acquisition.arrived.filed",
        "acquisition.arrived.filed_episode",
        "acquisition.arrived.filed_episodes",
        "acquisition.arrived.filed_episode_count",
        "acquisition.arrived.better",
        "acquisition.arrived.better_quality",
        "acquisition.arrived.follows_ended",
        "acquisition.arrived.follows_ended_more",
        "acquisition.to_handle",
        "acquisition.to_handle.several",
        "acquisition.to_handle.refused_language",
        "acquisition.to_handle.refused_resolution",
        "acquisition.to_handle.refused_source",
        "acquisition.to_handle.refused_codec",
        "acquisition.to_handle.refused_track",
        "acquisition.to_handle.refused_stereo_3d",
        "acquisition.to_handle.refused_over_size",
        "acquisition.to_handle.refused_not_freeleech",
        "acquisition.to_handle.refused_several",
        "acquisition.to_handle.refused_pick",
    ]
    params: dict[str, str]
    created_at: float
    read_at: float | None = None

    @classmethod
    def from_view(cls, view: NoticeView) -> NoticeModel:
        """Map a notice view.

        Args:
            view: The service's view.

        Returns:
            The body.
        """
        params = {name: str(value) for name, value in view.params.items()}
        return cls(id=view.id, code=view.code, params=params, created_at=view.created_at, read_at=view.read_at)  # type: ignore[arg-type]


class NoticesModel(ContractModel):
    """``readNotices``'s answer: the account's notices, the newest first.

    Attributes:
        notices: The notices.
    """

    notices: list[NoticeModel]


class MarkNoticesReadBody(ContractModel):
    """``markNoticesRead``'s body.

    Attributes:
        up_to: The highest notice id marked read; the notices raised after it stay unread. Bounded
            by SQLite's largest integer: a larger id is a refused request, not a driver error.
    """

    up_to: int = Field(ge=0, le=SQLITE_MAX_INTEGER)


class NoticesMarkedRead(ContractModel):
    """``markNoticesRead``'s answer.

    Attributes:
        marked: How many notices it newly marked read (zero when it repeats itself).
    """

    marked: int


class PushDeviceBody(ContractModel):
    """The contract's ``PushDevice``: one device's push registration.

    Attributes:
        token: The FCM registration token, as the SDK's ``getToken`` returns it.
        platform: The device's family.
    """

    token: str = Field(min_length=1, max_length=PUSH_TOKEN_MAX_LENGTH)
    platform: Literal["android", "ios", "desktop"]


class DeviceAcknowledged(ContractModel):
    """The answer of a device's registration and removal.

    Attributes:
        ok: Always true: a refusal is a ``Problem``.
    """

    ok: bool


class NotificationPreferenceModel(ContractModel):
    """The contract's ``NotificationPreference``: one type's switch.

    Attributes:
        type: The type.
        enabled: Whether its pushes reach the account's devices.
    """

    type: NotificationType
    enabled: bool

    @classmethod
    def from_view(cls, view: NotificationSwitch) -> NotificationPreferenceModel:
        """Map a switch.

        Args:
            view: The service's switch.

        Returns:
            The body.
        """
        return cls(type=view.type, enabled=view.enabled)


class NotificationPreferencesModel(ContractModel):
    """``readNotificationPreferences``'s answer: the switches of the types the account receives.

    Attributes:
        preferences: The switches, in ``NotificationType``'s order.
    """

    preferences: list[NotificationPreferenceModel]


class NotificationSwitchBody(ContractModel):
    """``updateNotificationPreference``'s body.

    Attributes:
        enabled: Whether the type reaches the account's devices.
    """

    enabled: bool


class PushFirebaseModel(ContractModel):
    """The Web app's ``firebaseConfig``, the keys the SDK's ``initializeApp`` reads.

    Attributes:
        api_key: ``apiKey``.
        auth_domain: ``authDomain``, null when the deployment names none.
        project_id: ``projectId``.
        messaging_sender_id: ``messagingSenderId``.
        app_id: ``appId``.
    """

    api_key: str
    auth_domain: str | None
    project_id: str
    messaging_sender_id: str
    app_id: str


class PushWebConfigurationModel(ContractModel):
    """The contract's ``PushWebConfiguration``.

    Attributes:
        firebase: The Web app's ``firebaseConfig``.
        vapid_key: The public half of the Web Push certificate.
    """

    firebase: PushFirebaseModel
    vapid_key: str


class PushConfigurationModel(ContractModel):
    """``readPushConfiguration``'s answer.

    Attributes:
        web: The configuration, or null while the deployment's overlay holds none.
    """

    web: PushWebConfigurationModel | None

    @classmethod
    def from_view(cls, view: WebPushConfiguration | None) -> PushConfigurationModel:
        """Map the deployment's configuration.

        Args:
            view: The service's view, or ``None``.

        Returns:
            The body.
        """
        if view is None:
            return cls(web=None)
        firebase = PushFirebaseModel(
            api_key=view.api_key,
            auth_domain=view.auth_domain,
            project_id=view.project_id,
            messaging_sender_id=view.messaging_sender_id,
            app_id=view.app_id,
        )
        return cls(web=PushWebConfigurationModel(firebase=firebase, vapid_key=view.vapid_key))
