"""The secrets of one environment: their names and whether each is set, never a value."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from dotenv import dotenv_values

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.conf.envfile import read_env_catalog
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


class ConfigurationSecrets:
    """The read of the secrets."""

    def __init__(self, *, example_path: Path, env_path: Path) -> None:
        """Read one environment's secrets.

        Args:
            example_path: The ``.env.example`` that names the secrets.
            env_path: The environment's own env file (``config.env_file_path``).
        """
        self._example_path = example_path
        self._env_path = env_path

    @requires("readSecrets")
    def read(self, actor: Actor) -> list[SecretState]:
        """Answer each offered name and whether it is set.

        Args:
            actor: Who reads.

        Returns:
            The secrets in the example file's order; none when that file is missing.
        """
        if not self._example_path.is_file():
            logger.warning("env_example_missing", path=str(self._example_path))
            return []
        # The values stay inside this expression: only their presence leaves it.
        defined = {key for key, value in dotenv_values(self._env_path, interpolate=False).items() if value}
        return [
            SecretState(key=key, defined=key in defined)
            for key in read_env_catalog(self._example_path)
            if key not in NOT_OFFERED
        ]
