"""The save of one configuration file: the seven steps of DESIGN § 2.7, in their order.

1. the right ``configuration.write`` (a read-only instance forbids it);
2. the file is one of this environment's overlays, and resolves inside its directory;
3. under a file lock in the directory, the digest the caller read is compared: a different one
   writes nothing;
4. the candidate configuration is validated whole, the isolation rules included, and no address
   in it may carry a password;
5. a tracker the save switches on is probed first, with the env file as it is now. On is the
   effective state: set on by the file, and not held off for a failure by ``tracker_health``;
6. backup, atomic write, commit in the directory's own git under the account's id: only the
   changed values are written, the comments and the rest of the file stay as they were;
7. an overlay the master does not declare is created, then declared; if that second write fails
   the first is undone.

With ``stopRunningCrossSeeds``, a save that turns a tracker's ``cross_seed`` off reads the download
client before step 6, writing nothing when it does not answer, and stops that tracker's running
cross-seeds once the file is written (K6 DESIGN § 2.8).

A refusal names keys and codes, never a value.
"""

from __future__ import annotations

import contextlib
import copy
import datetime
import hashlib
import json
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, get_args, get_origin
from urllib.parse import parse_qs, urlsplit

import json5
import pydantic
from dotenv import dotenv_values
from filelock import FileLock

from personalscraper.api.tracker import build_tracker_client
from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.configuration.catalogue import HOME_FILES, _unwrap
from personalscraper.app.configuration.events import ConfigurationChanged
from personalscraper.app.configuration.files import (
    EXTENSION,
    LOCAL_NAME,
    MASTER_NAME,
    file_stem,
    load_file,
)
from personalscraper.app.errors import AppNotFound, AppValidationError, RefusalCode
from personalscraper.app.trackers.activation import TrackerActivation
from personalscraper.app.trackers.health import TrackerHealth
from personalscraper.conf.config_git import commit_config_dir, ensure_config_repo
from personalscraper.conf.isolation import EnvironmentIsolationError
from personalscraper.conf.json5_edit import Json5EditRefused, edit_json5, holds
from personalscraper.conf.loader import (
    LOCAL_FILENAME,
    MASTER_FILENAME,
    ConfigConflictError,
    ConfigValidationError,
    load_json5_file,
    validate_candidate,
)
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from personalscraper.io_utils import atomic_write_text
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.app.trackers.cross_seed import CrossSeedService

log = get_logger("app.configuration.save")

#: Where a file's earlier versions are kept, ignored by the directory's own git.
BACKUPS_DIR: Final = ".backups"

#: The lock every writer of the directory holds, whatever process it runs in.
LOCK_NAME: Final = ".save.lock"

#: How many earlier versions of one file are kept.
BACKUPS_KEPT: Final = 10

#: The master's key listing the overlays.
_OVERLAYS_KEY: Final = "overlays"


def digest_of(path: Path) -> str:
    """Digest a file as the reads do.

    Args:
        path: The file.

    Returns:
        The SHA-256 of its bytes.
    """
    return hashlib.sha256(path.read_bytes()).hexdigest()


@dataclass(frozen=True)
class SaveOutcome:
    """What a save answers.

    Attributes:
        conflict: The file is no longer what the caller read: nothing was written.
        restart_required: A running process holds something else than what is on disk.
    """

    conflict: bool
    restart_required: bool


@dataclass(frozen=True)
class _Target:
    """The file a save names.

    Attributes:
        stem: Its name without extension.
        path: Where it lies.
        declared: The master lists it among its overlays.
    """

    stem: str
    path: Path
    declared: bool


def _invalid(problems: list[tuple[str, str]]) -> AppValidationError:
    """Refuse a candidate with each key and its code.

    Args:
        problems: Each refused key, dotted, empty for the configuration as a whole, and its code.

    Returns:
        The refusal.
    """
    return AppValidationError(
        "The configuration would not load with these values.",
        code=RefusalCode.CONFIGURATION_INVALID,
        params={"keys": [key for key, _ in problems], "codes": [code for _, code in problems]},
    )


def _problems(error: ConfigValidationError) -> list[tuple[str, str]]:
    """Read the keys and codes of a validation failure, leaving its messages: they quote values.

    Args:
        error: What the loader raised.

    Returns:
        Each key and code; ``isolation`` for a candidate that belongs to another environment.
    """
    cause = error.__cause__
    if not isinstance(cause, pydantic.ValidationError):
        return [("", "unreadable")]
    return [
        (
            ".".join(str(part) for part in entry["loc"]),
            "isolation" if isinstance(entry.get("ctx", {}).get("error"), EnvironmentIsolationError) else entry["type"],
        )
        for entry in cause.errors()
    ]


def _segments(key: str, held: Mapping[str, Any]) -> list[str] | None:
    """Split a dotted key along the model, a table's entry being one segment whatever it is called.

    Args:
        key: The dotted key.
        held: What the file holds.

    Returns:
        The segments; ``None`` for a key that reaches inside a value that has no keys.
    """
    if not key or key.startswith(".") or key.endswith("."):
        return None
    annotation: Any = Config
    node: Any = held
    rest = key
    segments: list[str] = []
    while rest:
        base = _unwrap(annotation)
        if isinstance(base, type) and issubclass(base, pydantic.BaseModel):
            name, _, rest = rest.partition(".")
            field = base.model_fields.get(name)
            annotation = Any if field is None else field.annotation
        elif get_origin(base) is dict:
            entries = node if isinstance(node, Mapping) else {}
            matches = [str(entry) for entry in entries if rest == str(entry) or rest.startswith(f"{entry}.")]
            name = max(matches, key=len) if matches else rest.partition(".")[0]
            rest = rest[len(name) + 1 :]
            annotation = get_args(base)[1]
        elif base is Any:
            # Under a name no model holds: the validator refuses it by that name.
            name, _, rest = rest.partition(".")
        else:
            return None
        segments.append(name)
        node = node.get(name) if isinstance(node, Mapping) else None
    return segments


def _written(key: str, value: Any, held: Mapping[str, Any]) -> Any:
    """Place an edit's value under its key, as the file would hold it.

    Args:
        key: The dotted key.
        value: Its value.
        held: The file's content.

    Returns:
        The nested object that holds this edit alone.
    """
    written = value
    for segment in reversed(_segments(key, held) or []):
        written = {segment: written}
    return written


def _unheld_keys(annotation: Any, value: Any, path: str = "") -> Iterator[str]:
    """Find the keys no model holds where the model would load them and ignore them.

    A model that forbids extras is left to the validator, which names the key itself; the
    ranking models do not forbid them.

    Args:
        annotation: The type the value is written under.
        value: What is written: an object, a list, or a leaf.
        path: The dotted key of ``value``.

    Yields:
        Each such key, dotted.
    """
    base = _unwrap(annotation)
    prefix = f"{path}." if path else ""
    if isinstance(base, type) and issubclass(base, pydantic.BaseModel):
        if isinstance(value, Mapping):
            for name, item in value.items():
                field = base.model_fields.get(name)
                if field is not None:
                    yield from _unheld_keys(field.annotation, item, f"{prefix}{name}")
                elif base.model_config.get("extra") != "forbid":
                    yield f"{prefix}{name}"
    elif get_origin(base) is dict and isinstance(value, Mapping):
        for name, item in value.items():
            yield from _unheld_keys(get_args(base)[1], item, f"{prefix}{name}")
    elif get_origin(base) is list and isinstance(value, list):
        for index, item in enumerate(value):
            yield from _unheld_keys(get_args(base)[0], item, f"{prefix}{index}")


def _is_encodable(value: object) -> bool:
    """Whether a value can be written to a UTF-8 file.

    Args:
        value: The value of an edit.

    Returns:
        False for a text holding a lone surrogate, which JSON allows.
    """
    try:
        json5.dumps(value, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _trackers_named(edits: Mapping[str, Any], held: Mapping[str, Any]) -> set[str]:
    """Name the trackers whose ``enabled`` the edits write, by its own key or inside a whole object.

    Args:
        edits: Each dotted key and its value, every key already accepted.
        held: The file's candidate content.

    Returns:
        Their names.
    """
    named: set[str] = set()
    for key, value in edits.items():
        written = _written(key, value, held)
        tracker = written.get("tracker") if isinstance(written, Mapping) else None
        providers = tracker.get("providers") if isinstance(tracker, Mapping) else None
        if isinstance(providers, Mapping):
            named.update(name for name, entry in providers.items() if isinstance(entry, Mapping) and "enabled" in entry)
    return named


def _switched_off(before: Config | None, after: Config) -> list[str]:
    """Name the trackers whose ``cross_seed`` goes from on to off.

    Args:
        before: The configuration as the files load now, never the one the process started with;
            ``None`` for a directory that does not load, which has no switch on.
        after: The configuration that would load.

    Returns:
        Their names, a tracker the save drops included.
    """
    if before is None:
        return []
    still_on = {name for name, entry in after.tracker.providers.items() if entry.cross_seed}
    return sorted(name for name, entry in before.tracker.providers.items() if entry.cross_seed and name not in still_on)


def _carries_password(address: object) -> bool:
    """Whether an address holds a password, well formed or not.

    Args:
        address: The value of an address setting.

    Returns:
        True for a password in the user part or the query, and for an ``@`` the address cannot
        be parsed around: a password with an unescaped ``/`` reads as none.
    """
    if not isinstance(address, str):
        return False
    try:
        parts = urlsplit(address)
    except ValueError:
        return "@" in address or "password=" in address
    if parts.password or parse_qs(parts.query).get("password"):
        return True
    return "@" in address and "@" not in parts.netloc


def _content(path: Path, values: Mapping[str, Any], now: datetime.datetime) -> str:
    """Write the values into the file's own text; rewrite it whole when they cannot be placed.

    Args:
        path: The file, present or not.
        values: Its new content.
        now: The time a rewrite is stamped with.

    Returns:
        The text to write.

    Raises:
        Json5EditRefused: Neither form of the rewrite holds the values.
    """
    if path.is_file():
        try:
            # From the bytes: a text read would turn the file's own line ends into others.
            edited = edit_json5(path.read_bytes().decode("utf-8"), values)
        except Json5EditRefused as exc:
            log.warning("configuration_comments_not_kept", file=path.name, reason=str(exc))
        else:
            if edited.dropped:
                log.warning("configuration_comments_dropped", file=path.name, keys=list(edited.dropped))
            return edited.text
    header = f"// Written by TorrentMate {now.isoformat()} — hand-written comments are not preserved.\n"
    # Plain JSON is JSON5 and escapes every control character; the two line separators it leaves
    # raw are refused by the loader's parser.
    plain = json.dumps(values, indent=2, ensure_ascii=False).replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    for dumped in (json5.dumps(values, indent=2, ensure_ascii=False), plain):
        text = f"{header}{dumped}\n"
        with contextlib.suppress(ValueError):
            if holds(text, values):
                return text
    raise Json5EditRefused("unreadable")


class ConfigurationSave:
    """The write of one configuration file."""

    def __init__(
        self,
        config_dir: Path,
        *,
        env_path: Path,
        health: TrackerHealth,
        event_bus: EventBus,
        restart_owed: Callable[[], bool],
        cross_seeds: CrossSeedService,
        build_client: Callable[..., object] = build_tracker_client,
    ) -> None:
        """Write one environment's files.

        Args:
            config_dir: The directory the process booted with.
            env_path: The environment's own env file, read for a switched-on tracker's key.
            health: Where the probe of a switched-on tracker is recorded.
            event_bus: Where ``ConfigurationChanged`` is published.
            restart_owed: Answers whether a running process holds something else than the disk.
            cross_seeds: Stops the running cross-seeds of a switch turned off.
            build_client: Builds a tracker's client for its probe.
        """
        self._config_dir = config_dir
        self._env_path = env_path
        self._health = health
        self._bus = event_bus
        self._restart_owed = restart_owed
        self._cross_seeds = cross_seeds
        self._build_client = build_client

    @requires("updateConfigurationFile")
    def update(
        self,
        actor: Actor,
        name: str,
        edits: Mapping[str, Any],
        digest: str,
        *,
        stop_running_cross_seeds: bool = False,
    ) -> SaveOutcome:
        """Save some of one file's settings, over the version the caller read.

        Args:
            actor: Who saves.
            name: The file's name, with or without its extension.
            edits: Each dotted key to write and its value.
            digest: The digest of the file as it was read; empty for a file not yet declared.
            stop_running_cross_seeds: Also stop the running pairs of each tracker whose ``cross_seed``
                this save turns off.

        Returns:
            The outcome; a conflict wrote nothing.

        Raises:
            AppNotFound: ``configuration.file_unknown``.
            AppValidationError: ``configuration.invalid``, ``configuration.password_in_url`` or
                ``tracker.still_failing``; nothing written.
            AppUnavailable: ``download.client_unavailable``, a switch to be turned off with its running
                pairs and no client answering; nothing written.
            OSError: A write failed; the files are as they were.
        """
        stem = file_stem(name)
        self._target(stem)
        backups = self._config_dir / BACKUPS_DIR
        backups.mkdir(mode=0o700, exist_ok=True)
        with FileLock(backups / LOCK_NAME):
            # Read again under the lock: another save may have declared the file meanwhile.
            target = self._target(stem)
            current, values = "", {}
            if target.declared:
                held = load_file(target.path)
                current, values = held.digest, held.values
            if digest != current:
                return SaveOutcome(conflict=True, restart_required=self._restart_owed())
            candidate_values = self._apply(target, values, edits)
            changed = candidate_values != values
            named = _trackers_named(edits, candidate_values)
            # Nothing to write and no switch asked: a switch asked over a file already reading
            # on is still a switch, for a tracker held off by a failure.
            if not changed and not named:
                return SaveOutcome(conflict=False, restart_required=self._restart_owed())
            if changed:
                self._refuse_password(candidate_values)
            candidate = self._validate(target, candidate_values)
            before = self._loaded()
            answering = self._refuse_failing_trackers(before, candidate, named)
            switched_off = _switched_off(before, candidate) if stop_running_cross_seeds and changed else []
            # Before the write: with the client away the switch is not turned off either.
            if switched_off:
                self._cross_seeds.read_client(actor)
            if changed:
                self._write(target, candidate_values)
                self._commit(actor)
            # Only now: none was refused, and the switch is written.
            for tracker in answering:
                self._health.lift(tracker)
            if switched_off:
                self._cross_seeds.stop_switched_off(actor, switched_off)
            if not changed:
                return SaveOutcome(conflict=False, restart_required=self._restart_owed())
        log.info("configuration_saved", file=target.stem, keys=sorted(edits), account=actor.account_id)
        self._bus.emit(ConfigurationChanged(file=target.stem))
        return SaveOutcome(conflict=False, restart_required=self._restart_owed())

    def _overlays(self) -> list[str]:
        """List the overlays the master declares.

        Returns:
            Their file names, in the loader's order.
        """
        return list(load_json5_file(self._config_dir / MASTER_FILENAME).get(_OVERLAYS_KEY, []))

    def _target(self, stem: str) -> _Target:
        """Find the file a save names. No path comes from the caller.

        Args:
            stem: The name asked, without extension.

        Returns:
            A declared overlay, or one this application knows and the master does not declare yet.

        Raises:
            AppNotFound: ``configuration.file_unknown`` — no such overlay (the master and
                ``local.json5`` are none), or the file resolves outside the directory.
        """
        unknown = AppNotFound(
            "This environment has no configuration file of that name.", code=RefusalCode.CONFIGURATION_FILE_UNKNOWN
        )
        if stem in (MASTER_NAME, LOCAL_NAME):
            raise unknown
        declared = {file_stem(name): name for name in self._overlays()}
        if stem not in declared and stem not in HOME_FILES.values():
            raise unknown
        path = self._config_dir / declared.get(stem, f"{stem}{EXTENSION}")
        if not path.resolve().is_relative_to(self._config_dir.resolve()):
            raise unknown
        return _Target(stem=stem, path=path, declared=stem in declared)

    def _apply(self, target: _Target, values: dict[str, Any], edits: Mapping[str, Any]) -> dict[str, Any]:
        """Put each edit into a copy of the file's values.

        Args:
            target: The file.
            values: What it holds.
            edits: Each dotted key and its value.

        Returns:
            The candidate content of the file.

        Raises:
            AppValidationError: ``configuration.invalid`` — a key this file does not hold
                (``unknown_key``), one ``local.json5`` overrides (``overridden_locally``), or a text
                no file can hold (``unreadable``).
        """
        local_path = self._config_dir / LOCAL_FILENAME
        local = load_file(local_path).values if local_path.is_file() else {}
        elsewhere: set[str] = set()
        for name in self._overlays():
            if file_stem(name) != target.stem:
                elsewhere.update(load_json5_file(self._config_dir / name))

        candidate = copy.deepcopy(values)
        problems: list[tuple[str, str]] = []
        for key, value in edits.items():
            root = key.partition(".")[0]
            segments = _segments(key, candidate)
            if root in local:
                problems.append((key, "overridden_locally"))
            elif segments is None or (
                root not in values and (HOME_FILES.get(root) != target.stem or root in elsewhere)
            ):
                problems.append((key, "unknown_key"))
            elif not _is_encodable(value):
                problems.append((key, "unreadable"))
            elif unheld := list(_unheld_keys(Config, _written(key, value, candidate))):
                problems.extend((path, "unknown_key") for path in unheld)
            else:
                node = candidate
                for segment in segments[:-1]:
                    child = node.get(segment)
                    node[segment] = child if isinstance(child, dict) else {}
                    node = node[segment]
                node[segments[-1]] = value
        if problems:
            raise _invalid(problems)
        return candidate

    @staticmethod
    def _refuse_password(candidate: Mapping[str, Any]) -> None:
        """Refuse a file whose Redis address carries a password: it belongs to the env file.

        Args:
            candidate: The candidate content of the file.

        Raises:
            AppValidationError: ``configuration.password_in_url``.
        """
        web = candidate.get("web")
        if isinstance(web, Mapping) and _carries_password(web.get("redis_url")):
            raise AppValidationError(
                "An address in the configuration may not carry a password.",
                code=RefusalCode.CONFIGURATION_PASSWORD_IN_URL,
                params={"key": "web.redis_url"},
            )

    def _validate(self, target: _Target, candidate: dict[str, Any]) -> Config:
        """Validate the whole configuration as it would load, writing nothing.

        Args:
            target: The file.
            candidate: Its candidate content.

        Returns:
            The configuration that would load.

        Raises:
            AppValidationError: ``configuration.invalid`` with each key and its code.
        """
        new = () if target.declared else (target.path.name,)
        try:
            config, _ = validate_candidate(self._config_dir, {target.path.name: candidate}, extra_overlays=new)
        # ``from None``: the loader's message quotes the values.
        except ConfigValidationError as exc:
            raise _invalid(_problems(exc)) from None
        except ConfigConflictError:
            raise _invalid([("", "conflict")]) from None
        return config

    def _loaded(self) -> Config | None:
        """Load the configuration as the directory holds it now.

        Returns:
            It; ``None`` for a directory that does not load.
        """
        try:
            config, _ = validate_candidate(self._config_dir, {})
        except (ConfigValidationError, ConfigConflictError):
            return None
        return config

    def _refuse_failing_trackers(self, before: Config | None, candidate: Config, named: set[str]) -> list[str]:
        """Probe each tracker this save switches on, and refuse the save for one that fails.

        Nothing is lifted here: a later tracker may refuse the save, or the write may fail.

        Args:
            before: The configuration as it loads now, ``None`` for a directory that does not load.
            candidate: The configuration that would load.
            named: The trackers whose ``enabled`` the save writes.

        Returns:
            The trackers probed, each of which answered.

        Raises:
            AppValidationError: ``tracker.still_failing`` with the tracker and why.
        """
        # A directory that does not load has no tracker on: every one switched on is probed.
        providers = {} if before is None else before.tracker.providers
        already = {name for name, entry in providers.items() if entry.enabled}
        switched_on = sorted(
            name
            for name, entry in candidate.tracker.providers.items()
            if name in named and entry.enabled and (name not in already or self._health.disabled(name))
        )
        if not switched_on:
            return []
        env = {key: value for key, value in dotenv_values(self._env_path).items() if value}
        activation = TrackerActivation(
            self._health,
            lambda name: self._build_client(name, candidate.tracker, event_bus=self._bus, env=env),
        )
        for tracker in switched_on:
            refused = activation.probe_code(tracker)
            if refused is not None:
                code, reason = refused
                raise AppValidationError(
                    "This tracker still fails: it is not switched on.",
                    code=code,
                    params={"tracker": tracker, "reason": reason.value},
                )
        return switched_on

    def _write(self, target: _Target, values: Mapping[str, Any]) -> None:
        """Write the file, then declare it when the master did not.

        Args:
            target: The file.
            values: Its new content.

        Raises:
            OSError: A write failed; the file is back as it was.
        """
        before = target.path.read_bytes() if target.path.is_file() else None
        self._replace(target.path, values)
        if target.declared:
            return
        master_path = self._config_dir / MASTER_FILENAME
        try:
            master = load_json5_file(master_path)
            master[_OVERLAYS_KEY] = [*master.get(_OVERLAYS_KEY, []), target.path.name]
            self._replace(master_path, master)
        except BaseException:
            if before is None:
                target.path.unlink(missing_ok=True)
            else:
                target.path.write_bytes(before)
            raise

    def _replace(self, path: Path, values: Mapping[str, Any]) -> None:
        """Back a file up, then write its new content, owner-only.

        Args:
            path: The file.
            values: Its new content.
        """
        now = datetime.datetime.now(datetime.UTC)
        if path.is_file():
            backups = self._config_dir / BACKUPS_DIR
            # To the microsecond: two saves in one second would overwrite one another's backup.
            backup = backups / f"{path.name}.{now.strftime('%Y%m%dT%H%M%S%fZ')}.json5"
            backup.touch(mode=0o600)
            backup.write_bytes(path.read_bytes())
            for old in sorted(backups.glob(f"{path.name}.*.json5"))[:-BACKUPS_KEPT]:
                old.unlink()
        content = _content(path, values, now)
        try:
            atomic_write_text(path, content, mode=0o600)
        except BaseException:
            with contextlib.suppress(OSError):
                path.with_suffix(path.suffix + ".tmp").unlink()
            raise

    def _commit(self, actor: Actor) -> None:
        """Commit the directory under the account's id; a git failure never undoes a save.

        Args:
            actor: Who saved.
        """
        try:
            if ensure_config_repo(self._config_dir):
                commit_config_dir(self._config_dir, actor.account_id)
        except OSError:
            log.warning("configuration_commit_failed", exc_info=True)
