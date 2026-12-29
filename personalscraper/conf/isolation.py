"""The isolation guard: a data directory names the environment that owns it.

A file ``.tm-environment`` in ``paths.data_dir`` holds one environment name. At config
load, a process whose environment differs from the marker refuses to start, so a
mistyped variable can never point production at a preprod data directory, nor the
reverse. A data directory with no marker is production's, as it always was: production
names itself (``PERSONALSCRAPER_ENV=prod``) and writes no marker. Every other environment must find its own marker and
keep every store it resolves inside that directory. Every sandbox (every environment
but prod) must also publish on a stream key of its own, may use a torrent client
only inside a scope of its own, and may name as a disk or staging directory no mounted
folder it has not marked as its own (``conf/sandbox_guard.py``). The markers are written
by hand, never by the code.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.conf.environment import Environment, current_environment, is_sandboxed
from personalscraper.conf.sandbox_guard import SandboxGuardError, assert_mounted_root_is_own

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config

ENVIRONMENT_MARKER: Final[str] = ".tm-environment"
PROD_STREAM_KEY: Final[str] = "personalscraper:events"  # the WebConfig default, conf/models/web.py


class IsolationKind(StrEnum):
    """What an isolation refusal is about, as a save's refusal codes it on the wire.

    Attributes:
        OTHER_ENVIRONMENT: The value is another environment's.
        UNMARKED: The folder bears no mark that says this environment owns it.
        OUTSIDE_DATA: The store lies outside the environment's own data directory.
        NO_SCOPE: The torrent client has no part of its own declared.
    """

    OTHER_ENVIRONMENT = "isolation"
    UNMARKED = "isolation_unmarked"
    OUTSIDE_DATA = "isolation_outside_data"
    NO_SCOPE = "isolation_no_scope"


class EnvironmentIsolationError(ValueError):
    """A process was pointed at another environment's data or media folders, or shares prod's key or client.

    Attributes:
        key: The dotted key of the setting refused.
        kind: What is wrong with it.
    """

    def __init__(self, message: str, *, key: str, kind: IsolationKind) -> None:
        """Build the refusal.

        Args:
            message: The sentence for the logs; it may name folders.
            key: The dotted key of the setting refused.
            kind: What is wrong with it.
        """
        super().__init__(message)
        self.key = key
        self.kind = kind


#: The setting that names the directory whose marker is read.
_DATA_DIR_KEY: Final = "paths.data_dir"


def read_marker(data_dir: Path) -> Environment | None:
    """Read the environment that owns ``data_dir``.

    Args:
        data_dir: The data directory.

    Returns:
        The environment named by ``data_dir/.tm-environment``; ``None`` when the file
        is absent (or ``data_dir`` is not a directory).

    Raises:
        EnvironmentIsolationError: The file names no Environment, or exists but cannot
            be read (a directory, no permission, not UTF-8) — fail closed, never untyped.
    """
    marker = data_dir / ENVIRONMENT_MARKER
    try:
        raw = marker.read_text(encoding="utf-8").strip()
    except (FileNotFoundError, NotADirectoryError):
        # No marker: the data directory is prod's, as it was before the guard existed.
        return None
    except (OSError, UnicodeDecodeError) as exc:
        # The marker may name another environment: an unreadable one is never read as absent.
        raise EnvironmentIsolationError(
            f"{marker} cannot be read: {exc}", key=_DATA_DIR_KEY, kind=IsolationKind.UNMARKED
        ) from exc
    try:
        return Environment(raw)
    except ValueError:
        allowed = ", ".join(repr(e.value) for e in Environment)
        raise EnvironmentIsolationError(
            f"{marker} holds {raw!r}, which is not an environment; expected one of {allowed}",
            key=_DATA_DIR_KEY,
            kind=IsolationKind.UNMARKED,
        ) from None


def _store_paths(config: Config) -> dict[str, Path]:
    """List the store paths a config resolves (``Config._resolve_derived_paths``).

    Args:
        config: The configuration, its store paths already resolved.

    Returns:
        The library store, the acquire store and the trailers state file, each under its setting's key.
    """
    paths = {
        "indexer.db_path": config.indexer.db_path,
        "acquire.db_path": config.acquire.db_path,
        "trailers.state_file": config.trailers.state_file,
    }
    return {key: Path(p) for key, p in paths.items() if p is not None}


def assert_isolated(config: Config, env: Environment | None = None) -> None:
    """Refuse a config whose data directory, stores, stream key, torrent client or media roots are not its own.

    Args:
        config: The configuration, its store paths already resolved.
        env: The process's environment; ``None`` reads ``PERSONALSCRAPER_ENV``.

    Raises:
        EnvironmentIsolationError: The marker names another environment or cannot be
            read; the data directory is unmarked outside prod; a store path sits outside
            the data directory outside prod; or, outside prod, the stream key is prod's,
            a torrent client has production's shape, an enabled one has no scope, or a disk
            or ``paths.staging_dir`` is a mounted folder without the environment's own root
            marker.
        EnvironmentSettingError: ``env`` is ``None`` and the variable is invalid.
    """
    env = env if env is not None else current_environment()
    data_dir = config.paths.data_dir
    owner = read_marker(data_dir)
    if owner is None:
        if env is not Environment.PROD:
            raise EnvironmentIsolationError(
                f"this process runs in {env.value!r} but {data_dir} has no {ENVIRONMENT_MARKER}; "
                f"only prod runs on an unmarked data directory",
                key=_DATA_DIR_KEY,
                kind=IsolationKind.UNMARKED,
            )
    elif owner is not env:
        raise EnvironmentIsolationError(
            f"this process runs in {env.value!r} but {data_dir / ENVIRONMENT_MARKER} names {owner.value!r}",
            key=_DATA_DIR_KEY,
            kind=IsolationKind.OTHER_ENVIRONMENT,
        )
    if env is not Environment.PROD:
        # A marked data directory proves nothing if a store path points into another one.
        root = data_dir.resolve()
        for key, path in _store_paths(config).items():
            if not path.resolve().is_relative_to(root):
                raise EnvironmentIsolationError(
                    f"this process runs in {env.value!r} but its store {path} lies outside {data_dir}; "
                    f"outside prod every store lives in the environment's own data directory",
                    key=key,
                    kind=IsolationKind.OUTSIDE_DATA,
                )
    if not is_sandboxed(env):
        return
    if config.web.stream_key == PROD_STREAM_KEY:
        raise EnvironmentIsolationError(
            f"{env.value!r} must set web.stream_key to a key of its own, not prod's {PROD_STREAM_KEY!r}",
            key="web.stream_key",
            kind=IsolationKind.OTHER_ENVIRONMENT,
        )
    for name, entry in config.torrent.clients.items():
        # Production's shape is the whole client: a sandbox taking it would take prod's torrents.
        if entry.production_scope is not None:
            raise EnvironmentIsolationError(
                f"{env.value!r} gives torrent client {name!r} a production_scope; that shape is prod's alone",
                key=f"torrent.clients.{name}.production_scope",
                kind=IsolationKind.OTHER_ENVIRONMENT,
            )
        # A sandbox shares prod's client only inside its own category (operator ruling Q4 A).
        if entry.enabled and entry.scope is None:
            raise EnvironmentIsolationError(
                f"{env.value!r} enables torrent client {name!r} with no scope; "
                f"outside prod a client is used only inside a scope of its own",
                key=f"torrent.clients.{name}.enabled",
                kind=IsolationKind.NO_SCOPE,
            )
    disks = ((f"disks.{index}.path", disk.path) for index, disk in enumerate(config.disks))
    for key, root in (*disks, ("paths.staging_dir", config.paths.staging_dir)):
        # Refused at load and at a save, not only at the first write: the folder may be prod's.
        try:
            assert_mounted_root_is_own(root, env)
        except SandboxGuardError as exc:
            raise EnvironmentIsolationError(
                f"this process runs in {env.value!r} but its disk or staging directory {root} is not its own: {exc}",
                key=key,
                kind=IsolationKind.UNMARKED,
            ) from exc


def assert_prod_scoped(config: Config, env: Environment | None = None) -> None:
    """Refuse a v1 process of prod whose torrent client has no ``production_scope``.

    Without a scope it would take the whole client, the sandboxes' torrents included; with a sandbox's
    ``scope`` it would take that sandbox's torrents and none of its own.

    Args:
        config: The loaded configuration.
        env: The process's environment; ``None`` reads ``PERSONALSCRAPER_ENV``.

    Raises:
        EnvironmentIsolationError: The environment is prod and its active torrent client is
            enabled without ``production_scope``.
        EnvironmentSettingError: ``env`` is ``None`` and the variable is invalid.
    """
    env = env if env is not None else current_environment()
    if env is not Environment.PROD:
        return
    entry = config.torrent.clients.get(config.torrent.active)
    if entry is not None and entry.enabled and entry.production_scope is None:
        raise EnvironmentIsolationError(
            f"prod's torrent client {config.torrent.active!r} has no production_scope; "
            f"without one the sandboxes' torrents would be taken for prod's",
            key=f"torrent.clients.{config.torrent.active}.production_scope",
            kind=IsolationKind.NO_SCOPE,
        )
