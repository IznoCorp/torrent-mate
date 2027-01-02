"""PlexRemote's remote: the devices, one device's controls, starting a medium, the queue, ending a playback."""

from __future__ import annotations

from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, Depends, Path, Query

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.library.identity import Provider, parse_media_ref
from personalscraper.app.services import AppServices
from personalscraper.core.identity import MediaRef
from personalscraper.http_v1.contract import PROBLEM_RESPONSES, SQLITE_MAX_INTEGER
from personalscraper.http_v1.deps import actor, services
from personalscraper.http_v1.models.library import MediaRefModel
from personalscraper.http_v1.models.remote import (
    ContinuePlaybackAnswer,
    ContinuePlaybackRequest,
    RemoteAnswer,
    RemoteCommandRequest,
    RemoteDeviceModel,
    RemoteDevicesAnswer,
    RemotePlayRequest,
    RemoteQueueRequest,
    RemoteResumeAnswer,
    RemoteTaken,
    StopPlaybackRequest,
)

router = APIRouter()

_RESPONSES: Final[dict[int | str, dict[str, Any]]] = {**PROBLEM_RESPONSES, 404: PROBLEM_RESPONSES[400]}
_Device = Annotated[int, Path(alias="deviceId", ge=1, le=SQLITE_MAX_INTEGER, description="the device")]
_Signed = Annotated[Actor, Depends(actor)]
_Services = Annotated[AppServices, Depends(services)]


def _ref(medium: MediaRefModel) -> MediaRef:
    """Read the medium a request names.

    Args:
        medium: Its provider and id.

    Returns:
        The reference.

    Raises:
        AppBadRequest: ``request.invalid`` for an id the provider does not write.
    """
    return parse_media_ref(medium.provider.value, medium.provider_id)


@router.get(
    "/remote/devices",
    operation_id="readRemoteDevices",
    response_model=RemoteDevicesAnswer,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_remote_devices(signed_in: _Signed, app_services: _Services) -> RemoteDevicesAnswer:
    """The devices that may be commanded here; none while the remote is off.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The devices.
    """
    devices = [RemoteDeviceModel.of(one) for one in app_services.remote.read_devices(signed_in)]
    return RemoteDevicesAnswer(devices=devices, ever_ready=app_services.remote.ever_ready())


@router.get(
    "/remote/devices/{deviceId}",
    operation_id="readRemote",
    response_model=RemoteAnswer,
    status_code=200,
    responses=_RESPONSES,
)
def read_remote(device_id: _Device, signed_in: _Signed, app_services: _Services) -> RemoteAnswer:
    """One device's remote.

    Args:
        device_id: The device.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        What it plays and what may be done to it.
    """
    return RemoteAnswer.of(app_services.remote.read_remote(signed_in, device_id))


@router.get(
    "/remote/devices/{deviceId}/resume",
    operation_id="readRemoteResume",
    response_model=RemoteResumeAnswer,
    response_model_exclude_none=True,
    status_code=200,
    responses=_RESPONSES,
)
def read_remote_resume(
    device_id: _Device,
    provider: Provider,
    provider_id: Annotated[str, Query(alias="providerId", max_length=32)],
    kind: Literal["movie", "show"],
    signed_in: _Signed,
    app_services: _Services,
) -> RemoteResumeAnswer:
    """Where « continue » would start on a device, naming nobody.

    Args:
        device_id: The device.
        provider: The provider of the id.
        provider_id: The film's or the show's id there.
        kind: Which of the two.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The episode and the time; empty when nothing is known.
    """
    ref = parse_media_ref(provider.value, provider_id)
    found = app_services.remote.read_resume(signed_in, device_id, ref, kind=kind)
    return RemoteResumeAnswer(season=found.season, episode=found.episode, position_ms=found.position_ms)


@router.post(
    "/remote/devices/{deviceId}/commands",
    operation_id="commandRemote",
    response_model=RemoteTaken,
    status_code=200,
    responses=_RESPONSES,
)
def command_remote(
    device_id: _Device, body: RemoteCommandRequest, signed_in: _Signed, app_services: _Services
) -> RemoteTaken:
    """Send one command to a device.

    Args:
        device_id: The device.
        body: The command and what the person was looking at.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        That Plex took it.
    """
    app_services.remote.command(
        signed_in,
        device_id,
        body.verb,
        expects=(body.expects.item, body.expects.state),
        value=body.value,
        item=body.item,
    )
    return RemoteTaken()


@router.post(
    "/remote/devices/{deviceId}/play",
    operation_id="playOnDevice",
    response_model=RemoteTaken,
    status_code=202,
    responses=_RESPONSES,
)
def play_on_device(
    device_id: _Device, body: RemotePlayRequest, signed_in: _Signed, app_services: _Services
) -> RemoteTaken:
    """Start a film, a show, a season or an episode on a device.

    Args:
        device_id: The device.
        body: What to start.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        That Plex took it.
    """
    app_services.remote.play(
        signed_in,
        device_id,
        _ref(body.medium),
        kind=body.kind,
        scope=body.scope,
        season=body.season,
        episode=body.episode,
        order=body.order,
        replaces=body.replaces,
        position_ms=body.position_ms,
    )
    return RemoteTaken()


@router.post(
    "/remote/devices/{deviceId}/continue",
    operation_id="continuePlayback",
    response_model=ContinuePlaybackAnswer,
    status_code=200,
    responses=_RESPONSES,
)
def continue_playback(
    device_id: _Device, body: ContinuePlaybackRequest, signed_in: _Signed, app_services: _Services
) -> ContinuePlaybackAnswer:
    """Start on this device what another plays, then end it there.

    Args:
        device_id: The device it goes to.
        body: The device it comes from and what the person was looking at.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        Whether the first one was ended.
    """
    outcome = app_services.remote.continue_on(
        signed_in,
        device_id,
        body.from_device,
        message=body.message,
        expects=body.expects,
        play_id=body.play_id,
        replaces=body.replaces,
    )
    return ContinuePlaybackAnswer(outcome=outcome)


@router.post(
    "/remote/devices/{deviceId}/queue",
    operation_id="changeRemoteQueue",
    response_model=RemoteAnswer,
    status_code=200,
    responses=_RESPONSES,
)
def change_remote_queue(
    device_id: _Device, body: RemoteQueueRequest, signed_in: _Signed, app_services: _Services
) -> RemoteAnswer:
    """Add to a device's queue, take from it, move in it, shuffle it, stop it after its item or reorder it.

    Args:
        device_id: The device.
        body: The change and the version it was chosen on.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The remote after it.
    """
    return RemoteAnswer.of(
        app_services.remote.change_queue(
            signed_in,
            device_id,
            act=body.act,
            expects_version=body.expects_version,
            item=body.item,
            after=body.after,
            ref=None if body.medium is None else _ref(body.medium),
            season=body.season,
            episode=body.episode,
            items=body.items,
            on=body.on is not False,
        )
    )


@router.post(
    "/playback/now/{playId}/stop",
    operation_id="stopPlayback",
    response_model=RemoteTaken,
    status_code=200,
    responses=_RESPONSES,
)
def stop_playback(
    play_id: Annotated[str, Path(alias="playId", max_length=64, description="the playback")],
    body: StopPlaybackRequest,
    signed_in: _Signed,
    app_services: _Services,
) -> RemoteTaken:
    """End a playback, with a word shown on its screen.

    Args:
        play_id: The playback.
        body: The word.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        That Plex took it.
    """
    app_services.remote.stop(signed_in, play_id, body.message)
    return RemoteTaken()
