"""The configuration files of one environment, read from disk at each call.

A file is named without its ``.json5`` extension. The files are the master ``config.json5``,
the overlays it declares and ``local.json5``: no path comes from a caller.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.config_service import _compute_shadowed_keys, _local_keys, _sha256
from personalscraper.conf.loader import LOCAL_FILENAME, MASTER_FILENAME, load_json5_file

#: The extension every configuration file carries on disk.
EXTENSION: Final = ".json5"

#: The master file's name, as the reads name it.
MASTER_NAME: Final = MASTER_FILENAME.removesuffix(EXTENSION)


def file_stem(name: str) -> str:
    """Name a configuration file as the reads do.

    Args:
        name: The file's name, with or without its extension.

    Returns:
        The name without the extension.
    """
    return name.removesuffix(EXTENSION)


def declared_files(config_dir: Path) -> dict[str, Path]:
    """List the files the loader reads, in the order it merges them.

    Args:
        config_dir: The configuration directory.

    Returns:
        Each file's name and path: the master, the declared overlays that exist, then
        ``local.json5`` when there is one.

    Raises:
        ConfigLoadError: The master file is missing.
        ConfigValidationError: The master file is not valid JSON5.
    """
    master = config_dir / MASTER_FILENAME
    names = [*load_json5_file(master).get("overlays", []), LOCAL_FILENAME]
    present = [config_dir / name for name in names if (config_dir / name).is_file()]
    return {MASTER_NAME: master} | {file_stem(path.name): path for path in present}


@dataclass(frozen=True)
class FileEntry:
    """One configuration file of the list.

    Attributes:
        name: Its name.
        changed: It differs from what a running process loaded at its start.
    """

    name: str
    changed: bool


@dataclass(frozen=True)
class FileContent:
    """One configuration file, parsed.

    Attributes:
        name: The name it was asked by.
        values: What the file holds, by top-level key.
        digest: The SHA-256 of its bytes, which a write compares against.
        shadowed_keys: Its keys that ``local.json5`` overrides.
    """

    name: str
    values: dict[str, Any]
    digest: str
    shadowed_keys: tuple[str, ...]


class ConfigurationFiles:
    """The reads of the configuration files."""

    def __init__(self, config_dir: Path, *, changed: Callable[[], Collection[str]]) -> None:
        """Read one environment's files.

        Args:
            config_dir: The directory the process booted with.
            changed: Answers the names of the files a restart is owed for.
        """
        self._config_dir = config_dir
        self._changed = changed

    @requires("readConfigurationFiles")
    def listing(self, actor: Actor) -> list[FileEntry]:
        """List the environment's configuration files.

        Args:
            actor: Who reads.

        Returns:
            One entry per file, in the loader's order.
        """
        changed = self._changed()
        return [FileEntry(name=name, changed=name in changed) for name in declared_files(self._config_dir)]

    @requires("readConfigurationFile")
    def read(self, actor: Actor, name: str) -> FileContent | None:
        """Read one configuration file.

        Args:
            actor: Who reads.
            name: The file's name, with or without its extension.

        Returns:
            The file, or ``None`` when the environment has no file of that name.

        Raises:
            ConfigValidationError: The file is not valid JSON5.
        """
        stem = file_stem(name)
        path = declared_files(self._config_dir).get(stem)
        if path is None:
            return None
        values = load_json5_file(path)
        shadowing = set() if path.name == LOCAL_FILENAME else _local_keys(self._config_dir)
        return FileContent(
            name=name,
            values=values,
            digest=_sha256(path),
            shadowed_keys=tuple(_compute_shadowed_keys(list(values), shadowing)),
        )
