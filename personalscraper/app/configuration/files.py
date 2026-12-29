"""The configuration files of one environment, read from disk at each call.

A file is named without its ``.json5`` extension. The files are the master ``config.json5``,
the overlays it declares and ``local.json5``: no path comes from a caller. A directory the
loader refuses, the reads refuse too: a declared overlay is never answered with defaults.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import json5

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.config_service import _compute_shadowed_keys
from personalscraper.conf.genre_table import renumbered
from personalscraper.conf.loader import (
    LOCAL_FILENAME,
    MASTER_FILENAME,
    ConfigLoadError,
    ConfigValidationError,
    load_json5_file,
)
from personalscraper.conf.overlay import merge_overlays

#: The extension every configuration file carries on disk.
EXTENSION: Final = ".json5"

#: The master file's name, as the reads name it.
MASTER_NAME: Final = MASTER_FILENAME.removesuffix(EXTENSION)

#: The machine's own overrides' name, as the reads name it.
LOCAL_NAME: Final = LOCAL_FILENAME.removesuffix(EXTENSION)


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
        Each file's name and path: the master, every declared overlay, present or not,
        then ``local.json5`` when there is one.

    Raises:
        ConfigLoadError: The master file is missing.
        ConfigValidationError: The master file is not valid JSON5.
    """
    master = config_dir / MASTER_FILENAME
    names = list(load_json5_file(master).get("overlays", []))
    if (config_dir / LOCAL_FILENAME).is_file():
        names.append(LOCAL_FILENAME)
    return {MASTER_NAME: master} | {file_stem(name): config_dir / name for name in names}


@dataclass(frozen=True)
class LoadedFile:
    """One file as it was read.

    Attributes:
        values: What it holds, by top-level key, as the loader applies it: a misnumbered TVDB genre table is
            the right one (:mod:`personalscraper.conf.genre_table`).
        digest: The SHA-256 of the very bytes ``values`` was parsed from.
    """

    values: dict[str, Any]
    digest: str


def load_file(path: Path) -> LoadedFile:
    """Read a file's bytes once, then parse and digest those same bytes.

    Args:
        path: The file.

    Returns:
        The file.

    Raises:
        ConfigLoadError: There is no file at ``path``.
        ConfigValidationError: It is not valid JSON5.
    """
    if not path.is_file():
        raise ConfigLoadError(f"Overlay file not found: {path}")
    content = path.read_bytes()
    try:
        values = dict(json5.loads(content.decode("utf-8")))
    except Exception as exc:
        raise ConfigValidationError(f"JSON5 parse error in {path}: {exc}") from exc
    return LoadedFile(values=renumbered(values)[0], digest=hashlib.sha256(content).hexdigest())


def load_files(config_dir: Path) -> dict[str, LoadedFile]:
    """Read every file the loader reads, refusing the directory it would refuse.

    Args:
        config_dir: The configuration directory.

    Returns:
        Each file by name, in the order the loader merges them.

    Raises:
        ConfigLoadError: The master or a declared overlay is missing.
        ConfigValidationError: A file is not valid JSON5.
        ConfigConflictError: Two overlays hold one top-level key.
    """
    paths = declared_files(config_dir)
    loaded = {name: load_file(path) for name, path in paths.items()}
    # The loader's own merge, run for its refusal of a key two overlays hold.
    merge_overlays(*({**loaded[name].values, "__source__": path} for name, path in paths.items()))
    return loaded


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

        Raises:
            ConfigLoadError: A declared file is missing.
            ConfigValidationError: A file is not valid JSON5.
            ConfigConflictError: Two overlays hold one top-level key.
        """
        names = load_files(self._config_dir)
        changed = self._changed()
        return [FileEntry(name=name, changed=name in changed) for name in names]

    @requires("readConfigurationFile")
    def read(self, actor: Actor, name: str) -> FileContent | None:
        """Read one configuration file.

        Args:
            actor: Who reads.
            name: The file's name, with or without its extension.

        Returns:
            The file, or ``None`` when the environment has no file of that name.

        Raises:
            ConfigLoadError: A declared file is missing.
            ConfigValidationError: A file is not valid JSON5.
            ConfigConflictError: Two overlays hold one top-level key.
        """
        stem = file_stem(name)
        loaded = load_files(self._config_dir)
        held = loaded.get(stem)
        if held is None:
            return None
        local = loaded.get(LOCAL_NAME)
        shadowing = set() if local is None or stem == LOCAL_NAME else set(local.values)
        return FileContent(
            name=name,
            values=held.values,
            digest=held.digest,
            shadowed_keys=tuple(_compute_shadowed_keys(list(held.values), shadowing)),
        )
