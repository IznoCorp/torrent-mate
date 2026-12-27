"""Settings on v1 (K8 DESIGN § 2.7): the settings, the files, the secrets and the restart.

Each route makes ONE call to a service of :class:`~personalscraper.app.services.ConfigurationServices`,
which holds every guard of a write. A refusal names keys and codes; no secret's value is
answered by any of them.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Body, Depends, Path, Query

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.errors import AppNotFound, RefusalCode
from personalscraper.app.services import AppServices
from personalscraper.http_v1.contract import PROBLEM_RESPONSES
from personalscraper.http_v1.deps import actor, services
from personalscraper.http_v1.models.configuration import (
    ConfigurationFileContent,
    ConfigurationFileModel,
    ConfigurationStatus,
    RestartAnswer,
    RestartEffects,
    SaveAnswer,
    SaveBody,
    SecretModel,
    SecretsAnswer,
    SettingsTopicModel,
)

router = APIRouter()


@router.get(
    "/config/schema",
    operation_id="readSettings",
    response_model=list[SettingsTopicModel],
    # ``precision`` is a property a setting may not have, never a null one.
    response_model_exclude_unset=True,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_settings(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> list[SettingsTopicModel]:
    """Every setting the account may read, by topic, from the files as they are now.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The topics.
    """
    return [SettingsTopicModel.of(topic) for topic in app_services.configuration.settings.topics(signed_in)]


@router.get(
    "/config/files",
    operation_id="readConfigurationFiles",
    response_model=list[ConfigurationFileModel],
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_configuration_files(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> list[ConfigurationFileModel]:
    """The environment's configuration files, and which a restart is owed for.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The files, in the loader's order.
    """
    return [ConfigurationFileModel.of(entry) for entry in app_services.configuration.files.listing(signed_in)]


@router.get(
    "/config/files/{name}",
    operation_id="readConfigurationFile",
    response_model=ConfigurationFileContent,
    status_code=200,
    responses={status: PROBLEM_RESPONSES[400] for status in (401, 403, 404, 500)},
)
def read_configuration_file(
    name: Annotated[str, Path(description="the file's name")],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> ConfigurationFileContent:
    """One configuration file, parsed, with the digest a save of it compares against.

    Args:
        name: The file's name, with or without its extension.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The file.

    Raises:
        AppNotFound: ``configuration.file_unknown``.
    """
    content = app_services.configuration.files.read(signed_in, name)
    if content is None:
        raise AppNotFound(
            "This environment has no configuration file of that name.", code=RefusalCode.CONFIGURATION_FILE_UNKNOWN
        )
    return ConfigurationFileContent.of(content)


@router.put(
    "/config/files/{name}",
    operation_id="updateConfigurationFile",
    response_model=SaveAnswer,
    status_code=200,
    responses={**PROBLEM_RESPONSES, 404: PROBLEM_RESPONSES[400], 422: PROBLEM_RESPONSES[400]},
)
def update_configuration_file(
    name: Annotated[str, Path(description="the file")],
    body: SaveBody,
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
    stop_running_cross_seeds: Annotated[bool, Query(alias="stopRunningCrossSeeds")] = False,
) -> SaveAnswer:
    """Write some of one file's settings over the version the caller read.

    Args:
        name: The file's name.
        body: The edits, and the digest read.
        signed_in: The signed-in actor.
        app_services: The application services.
        stop_running_cross_seeds: Also stop the running cross-seeds of each tracker this write turns off.

    Returns:
        Whether the file had moved (then nothing is written) and whether a restart is owed.

    Raises:
        AppForbidden: ``right.missing`` or ``instance.forbidden_write``.
        AppNotFound: ``configuration.file_unknown``.
        AppRefusal: 422 ``configuration.invalid``, ``configuration.password_in_url`` or
            ``tracker.still_failing``.
        AppUnavailable: 503 ``download.client_unavailable``: nothing was written.
    """
    outcome = app_services.configuration.save.update(
        signed_in, name, body.edits, body.digest, stop_running_cross_seeds=stop_running_cross_seeds
    )
    return SaveAnswer.of(outcome)


@router.get(
    "/config/secrets",
    operation_id="readSecrets",
    response_model=list[SecretModel],
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_secrets(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> list[SecretModel]:
    """The secrets and whether each is set: never a value.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        One entry per name offered.
    """
    return [SecretModel.of(state) for state in app_services.configuration.secrets.read(signed_in)]


@router.put(
    "/config/secrets",
    operation_id="updateSecrets",
    response_model=SecretsAnswer,
    status_code=200,
    responses={**PROBLEM_RESPONSES, 422: PROBLEM_RESPONSES[400]},
)
def update_secrets(
    values: Annotated[dict[str, str], Body()],
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> SecretsAnswer:
    """Write secrets into the environment's env file, an empty value clearing one.

    Args:
        values: Each name and its new value.
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        Whether a restart is owed.

    Raises:
        AppForbidden: ``right.missing`` or ``instance.forbidden_write``.
        AppRefusal: 422 ``secret.unknown`` or ``secret.invalid``.
    """
    return SecretsAnswer(restart_required=app_services.configuration.secrets.update(signed_in, values))


@router.get(
    "/config/status",
    operation_id="readConfigurationStatus",
    response_model=ConfigurationStatus,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_configuration_status(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> ConfigurationStatus:
    """Which processes hold something else than what is on disk.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The status.
    """
    return ConfigurationStatus.of(app_services.configuration.restart.status(signed_in))


@router.get(
    "/config/restart-web",
    operation_id="readRestartEffects",
    response_model=RestartEffects,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def read_restart_effects(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> RestartEffects:
    """What a restart would do to the work under way, for the question asked before it.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The runs under way, each with what becomes of it.

    Raises:
        AppForbidden: ``right.missing`` or ``instance.forbidden_write``.
        AppConflict: ``restart.not_configured``.
    """
    return RestartEffects.of(app_services.configuration.restart.effects(signed_in))


@router.post(
    "/config/restart-web",
    operation_id="restartWeb",
    response_model=RestartAnswer,
    status_code=200,
    responses=PROBLEM_RESPONSES,
)
def restart_web(
    signed_in: Annotated[Actor, Depends(actor)],
    app_services: Annotated[AppServices, Depends(services)],
) -> RestartAnswer:
    """Ask the restart of this environment's web and supervisor.

    Args:
        signed_in: The signed-in actor.
        app_services: The application services.

    Returns:
        The acknowledgement.

    Raises:
        AppForbidden: ``right.missing`` or ``instance.forbidden_write``.
        AppConflict: ``restart.not_configured``.
    """
    app_services.configuration.restart.restart(signed_in)
    return RestartAnswer(ok=True)
