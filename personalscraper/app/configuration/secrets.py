"""The secrets of one environment: their names and whether each is set, never a value.

A value goes one way: into the environment's env file. No read, refusal, log line, event or
commit carries it.
"""

from __future__ import annotations

import io
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from dotenv import dotenv_values
from filelock import FileLock

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.configuration.events import ConfigurationChanged
from personalscraper.app.errors import AppValidationError, RefusalCode
from personalscraper.conf.envfile import FORBIDDEN_CONTROL_CHARS, read_env_catalog, write_env_keys
from personalscraper.core.event_bus import EventBus
from personalscraper.logger import get_logger

logger = get_logger(__name__)

#: Names Réglages does not offer: typing over one would lock the owner out, sign everybody out
#: or lose the kept Plex tokens. Their commands stay the only door.
NOT_OFFERED: Final[frozenset[str]] = frozenset({"WEB_PASSWORD_HASH", "WEB_JWT_SECRET", "PLEX_TOKEN_KEYS"})


@dataclass(frozen=True)
class SecretState:
    """One secret, without its value.

    Attributes:
        key: Its variable name.
        defined: The environment's env file gives it a value.
    """

    key: str
    defined: bool


def _is_writable(value: str) -> bool:
    """Whether the env file, written with this value, gives the same value back.

    Args:
        value: The value typed.

    Returns:
        False for a control character, for a text UTF-8 cannot encode, and for a value the
        loader would read otherwise (a leading space, a trailing comment, quotes, a ``${...}``
        it would expand).
    """
    if "\x00" in value or any(character in value for character in FORBIDDEN_CONTROL_CHARS):
        return False
    try:
        # Caught here: the error the write would raise holds the whole file, every secret in it.
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return dotenv_values(stream=io.StringIO(f"K={value}\n")).get("K") == value


class ConfigurationSecrets:
    """The read and the write of the secrets."""

    def __init__(
        self,
        *,
        example_path: Path,
        env_path: Path,
        event_bus: EventBus,
        restart_owed: Callable[[], bool] = lambda: True,
    ) -> None:
        """Read and write one environment's secrets.

        Args:
            example_path: The ``.env.example`` that names the secrets.
            env_path: The environment's own env file (``config.env_file_path``).
            event_bus: Where ``ConfigurationChanged`` is published, once a secret is written; it names none.
            restart_owed: Answers whether a running process holds something else than the disk.
        """
        self._example_path = example_path
        self._env_path = env_path
        self._bus = event_bus
        self._restart_owed = restart_owed

    def _offered(self) -> list[str]:
        """Name the secrets this surface reads and writes.

        Returns:
            The example file's names in its order, those not offered left out; none when that
            file is missing.
        """
        if not self._example_path.is_file():
            logger.warning("env_example_missing", path=str(self._example_path))
            return []
        return [key for key in read_env_catalog(self._example_path) if key not in NOT_OFFERED]

    @requires("updateSecrets")
    def update(self, actor: Actor, values: Mapping[str, str]) -> bool:
        """Write secrets into the environment's env file, an empty value clearing one.

        Args:
            actor: Who writes.
            values: Each name and its new value.

        Returns:
            Whether a restart is owed.

        Raises:
            AppValidationError: ``secret.unknown`` — a name not offered, never echoed;
                ``secret.invalid`` — a value the file cannot hold as typed. Nothing written.
        """
        if not set(values) <= set(self._offered()):
            raise AppValidationError("No secret of that name is set here.", code=RefusalCode.SECRET_UNKNOWN)
        for key, value in values.items():
            if not _is_writable(value):
                raise AppValidationError(
                    "This value cannot be written to the env file as typed.",
                    code=RefusalCode.SECRET_INVALID,
                    params={"key": key},
                )
        if values:
            # One read-modify-write at a time: two would each drop the other's key.
            with FileLock(self._env_path.with_name(f"{self._env_path.name}.lock")):
                write_env_keys(dict(values), self._env_path)
            logger.info("configuration_secrets_written", keys=sorted(values), account=actor.account_id)
            self._bus.emit(ConfigurationChanged())
        return self._restart_owed()

    @requires("readSecrets")
    def read(self, actor: Actor) -> list[SecretState]:
        """Answer each offered name and whether it is set.

        Args:
            actor: Who reads.

        Returns:
            The secrets in the example file's order; none when that file is missing.
        """
        # The values stay inside this expression: only their presence leaves it.
        defined = {key for key, value in dotenv_values(self._env_path, interpolate=False).items() if value}
        return [SecretState(key=key, defined=key in defined) for key in self._offered()]
