"""The save of one configuration file: the seven steps of DESIGN § 2.7, in their order.

1. the right ``configuration.write`` (a read-only instance forbids it);
2. the file is one of this environment's overlays, and resolves inside its directory;
3. under a file lock in the directory, the digest the caller read is compared: a different one
   writes nothing;
4. the candidate configuration is validated whole, the isolation rules included, and no address
   in it may carry a password;
5. a tracker the save switches on is probed first, with the env file as it is now. On is the
   effective state: set on by the file, and not held off for a failure by ``tracker_health``;
6. backup, atomic write, commit in the directory's own git of the files written alone, the
   message naming the file and the keys and the account in its body: only the changed values are
   written, the comments and the rest of the file stay as they were; a value put back to what the
   configuration reads without it leaves the file instead of being written;
7. an overlay the master does not declare is created, then declared; if that second write fails
   the first is undone.

With ``stopRunningCrossSeeds``, a save that turns a tracker's ``cross_seed`` off reads the download
client before step 6, writing nothing when it does not answer, and stops that tracker's running
cross-seeds once the file is written (K6 DESIGN § 2.8). A cross-seed that still owes its seeding, or of
which nothing says it does not, is kept seeding: the answer counts those kept, by why.

A refusal names keys and codes, never a value.
"""

from __future__ import annotations

import contextlib
import copy
import datetime
import json
import os
import re
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, get_args, get_origin
from urllib.parse import parse_qs, urlsplit

import json5
import pydantic
import pydantic_core
from dotenv import dotenv_values
from filelock import FileLock

from personalscraper.api.metadata.registry._validation import issues_at_next_start
from personalscraper.api.tracker import build_tracker_client
from personalscraper.api.transport import RetryPolicy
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
from personalscraper.app.trackers.cross_seed import KeptSeeding
from personalscraper.app.trackers.health import TrackerHealth
from personalscraper.conf.config_git import commit_config_dir, ensure_config_repo, first_committed_text
from personalscraper.conf.genre_table import renumbered
from personalscraper.conf.ids import MOVIE_CATEGORY_IDS, NON_VIDEO_CATEGORY_IDS, TV_CATEGORY_IDS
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
from personalscraper.core.path_forms import fold_text
from personalscraper.i18n import t_code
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

#: What a validation failure calls the bound its rule holds a value to.
_BOUND_NAMES: Final = ("ge", "gt", "le", "lt", "min_length", "max_length")

#: A setting that caps the size of a medium, whichever file holds it, and the most it takes: ten terabytes, in
#: gigabytes. Above it the ceiling forbids nothing while the settings read as if it did.
_SIZE_CEILING_KEY: Final = re.compile(r"max(_[a-z]+)?_size(_[a-z]+)?_gb")
_LARGEST_SIZE_GB: Final = 10_000
# A minimum of free space above the same bound would refuse everything, for ever.
_FREE_SPACE_KEY: Final = re.compile(r"min_free_space_[a-z]+_gb|free_space_floor_gb")
# What a category's folder holds, by the category: the dispatch replaces a film's folder and merges a show's. A custom
# category names no kind of its own.
_FOLDER_KINDS: Final = (MOVIE_CATEGORY_IDS, TV_CATEGORY_IDS, NON_VIDEO_CATEGORY_IDS)

#: The master's key listing the overlays.
_OVERLAYS_KEY: Final = "overlays"


@dataclass(frozen=True)
class SaveOutcome:
    """What a save answers.

    Attributes:
        conflict: The file is no longer what the caller read: nothing was written.
        restart_required: A running process holds something else than what is on disk.
        kept_owed: How many running cross-seeds a switch turned off with ``stopRunningCrossSeeds`` kept
            seeding because their seeding is still owed.
        kept_unknown: How many it kept because nothing says they owe nothing more (their tracker's
            seeding rules are not written, or no obligation is recorded for them).
    """

    conflict: bool
    restart_required: bool
    kept_owed: int = 0
    kept_unknown: int = 0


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


def _no_single_folder(values: Mapping[str, Any], candidate: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Find the category folders a save writes that are no single folder's name.

    Asked of the save alone, never of the loader: a configuration in place keeps booting.

    Args:
        values: What the categories file holds.
        candidate: Its candidate content.

    Returns:
        Each key and ``folder_name_invalid``.
    """
    held = values.get("categories", {})
    problems = []
    for category, entry in candidate.get("categories", {}).items():
        name = entry.get("folder_name") if isinstance(entry, Mapping) else None
        before = held.get(category, {}).get("folder_name")
        if not isinstance(name, str) or name == before:
            continue
        if not name or name != name.strip() or name in (".", "..") or any(mark in name for mark in ("/", "\\")):
            problems.append((f"categories.{category}.folder_name", "folder_name_invalid"))
    return problems


def _absurd_sizes(value: Any, key: str) -> Iterator[str]:
    """Find the sizes of an edit that no medium, and no disk, could reach.

    Args:
        value: The edit's value.
        key: Its dotted key.

    Yields:
        The key of each.
    """
    if isinstance(value, Mapping):
        for name, below in value.items():
            yield from _absurd_sizes(below, f"{key}.{name}")
    elif isinstance(value, list):
        for index, below in enumerate(value):
            yield from _absurd_sizes(below, f"{key}.{index}")
    elif any(bound.fullmatch(key.rpartition(".")[2]) for bound in (_SIZE_CEILING_KEY, _FREE_SPACE_KEY)):
        if isinstance(value, int | float) and value > _LARGEST_SIZE_GB:
            yield key


def _refuse_unfit(stem: str, values: Mapping[str, Any], candidate: Mapping[str, Any], edits: Mapping[str, Any]) -> None:
    """Refuse, at the save alone, a category folder that is no folder's name and a size nothing reaches.

    Args:
        stem: The file saved.
        values: What it holds.
        candidate: Its candidate content.
        edits: Each dotted key and its value.

    Raises:
        AppValidationError: ``configuration.invalid``.
    """
    if stem == "categories" and (wrong := _no_single_folder(values, candidate)):
        raise _invalid(wrong)
    if absurd := [one for key, value in edits.items() for one in _absurd_sizes(value, key)]:
        raise _invalid([(one, "less_than_equal") for one in absurd], [str(_LARGEST_SIZE_GB)] * len(absurd))


def _mixes_kinds(categories: Iterable[str]) -> bool:
    """Whether categories of more than one kind are among these.

    Args:
        categories: The ids that share a folder.

    Returns:
        It.
    """
    sharing = set(categories)
    return sum(1 for kind in _FOLDER_KINDS if sharing & kind) > 1


def _refuse_unusable(before: Config | None, candidate: Config) -> None:
    """Find what a save would newly make unusable: a folder films and shows would share, a staging folder not there.

    Categories of one kind may share a folder. Only what the save CHANGES: a folder shared by hand stays.

    Args:
        before: The configuration as it loads now, ``None`` for a directory that does not load.
        candidate: The configuration that would load.

    Raises:
        AppValidationError: ``configuration.invalid``.
    """
    if before is None:
        return
    # Compared as the disks compare two names: whatever the case or the accents' Unicode form.
    names = {one: fold_text(candidate.category(one).folder_name.strip()) for one in candidate.all_category_ids}
    problems = [
        (f"categories.{one}.folder_name", "folder_name_taken")
        for one in sorted(names)
        if (
            one not in before.all_category_ids
            or before.category(one).folder_name != candidate.category(one).folder_name
        )
        and _mixes_kinds(other for other, name in names.items() if name == names[one])
    ]
    staging = candidate.paths.staging_dir
    if staging != before.paths.staging_dir and not staging.is_dir():
        problems.append(("paths.staging_dir", "folder_missing"))
    if problems:
        raise _invalid(problems)


def _invalid(
    problems: list[tuple[str, str]],
    limits: Sequence[str] = (),
    detail: str = "The configuration would not load with these values.",
) -> AppValidationError:
    """Refuse a candidate with each key and its code.

    Args:
        problems: Each refused key, dotted, empty for the configuration as a whole, and its code.
        limits: The bound each problem's rule holds the value to, empty where it has none; none at all by default.
        detail: The refusal's own words.

    Returns:
        The refusal; its ``limits`` are there only when a rule has one.
    """
    params = {"keys": [key for key, _ in problems], "codes": [code for _, code in problems]}
    if any(limits):
        params["limits"] = list(limits)
    return AppValidationError(
        detail,
        code=RefusalCode.CONFIGURATION_INVALID,
        params=params,
    )


def _problems(error: ConfigValidationError) -> list[tuple[str, str]]:
    """Read the keys and codes of a validation failure, leaving its messages: they quote values.

    Args:
        error: What the loader raised.

    Returns:
        Each key and code; the setting and the kind an isolation refusal carries, which the model as a whole
        raises and so bears no place of its own.
    """
    cause = error.__cause__
    if not isinstance(cause, pydantic.ValidationError):
        return [("", "unreadable")]
    problems = []
    for entry in cause.errors():
        refused = entry.get("ctx", {}).get("error")
        if isinstance(refused, EnvironmentIsolationError):
            problems.append((refused.key, refused.kind.value))
        else:
            problems.append((".".join(str(part) for part in entry["loc"]), entry["type"]))
    return problems


def _limits(error: ConfigValidationError) -> list[str]:
    """Read the bound each rule of a validation failure holds its value to: the model's own, never what was asked.

    Args:
        error: What the loader raised.

    Returns:
        One per problem of :func:`_problems`, empty for a rule that has no bound.
    """
    cause = error.__cause__
    if not isinstance(cause, pydantic.ValidationError):
        return [""]
    found = (
        next((entry.get("ctx", {})[name] for name in _BOUND_NAMES if name in entry.get("ctx", {})), None)
        for entry in cause.errors()
    )
    # A whole bound is read as one: « 0 », not « 0.0 ».
    return ["" if bound is None else str(int(bound) if bound == int(bound) else bound) for bound in found]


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


def _write_at(candidate: dict[str, Any], segments: Sequence[str], value: Any) -> None:
    """Write one value at its path in the candidate content, making the tables on the way.

    Args:
        candidate: The file's candidate content, changed in place.
        segments: The key's path.
        value: The value to write.
    """
    node = candidate
    for segment in segments[:-1]:
        child = node.get(segment)
        node[segment] = child if isinstance(child, dict) else {}
        node = node[segment]
    node[segments[-1]] = value


def _relative_paths(annotation: Any, value: Any, path: str = "", absolute: bool = False) -> Iterator[str]:
    """Find the paths written relative where the model marks them ``absolute``.

    The loader resolves a relative path against the checkout, for the files written by hand (the
    example ships some). A value typed in the interface is refused instead: saved, the transit
    folder would be a directory of the deployment.

    Args:
        annotation: The type the value is written under.
        value: What is written: an object or a leaf.
        path: The dotted key of ``value``.
        absolute: Whether the field ``value`` is written under carries the mark.

    Yields:
        Each such key, dotted.
    """
    base = _unwrap(annotation)
    if isinstance(base, type) and issubclass(base, pydantic.BaseModel) and isinstance(value, Mapping):
        for name, item in value.items():
            field = base.model_fields.get(name)
            if field is None:
                continue
            marks = field.json_schema_extra if isinstance(field.json_schema_extra, Mapping) else {}
            yield from _relative_paths(
                field.annotation, item, f"{path}.{name}" if path else name, bool(marks.get("absolute"))
            )
    elif absolute and isinstance(value, str) and not Path(value).is_absolute():
        yield path


def _without(held: Mapping[str, Any], segments: list[str]) -> tuple[dict[str, Any], tuple[str, ...]] | None:
    """Take a key out of a copy of the file's content, with every object it leaves empty.

    Args:
        held: The file's content.
        segments: The key's segments.

    Returns:
        The copy and the path of the highest key taken out; ``None`` when the file does not hold the key.
    """
    copied = copy.deepcopy(dict(held))
    chain: list[tuple[dict[str, Any], str]] = []
    node: Any = copied
    for segment in segments:
        if not isinstance(node, dict) or segment not in node:
            return None
        chain.append((node, segment))
        node = node[segment]
    top = len(chain)
    for index in range(len(chain) - 1, -1, -1):
        parent, segment = chain[index]
        del parent[segment]
        top = index
        if parent:
            break
    return copied, tuple(segments[: top + 1])


def _reads(config: Config, segments: list[str], value: Any) -> bool:
    """Whether the configuration reads a value at a key.

    Args:
        config: The configuration, as it would load.
        segments: The key's segments.
        value: The value asked.

    Returns:
        True when it reads exactly that value there; False for a key it cannot reach.
    """
    node: Any = config
    for segment in segments:
        if isinstance(node, pydantic.BaseModel) and segment in type(node).model_fields:
            node = getattr(node, segment)
        elif isinstance(node, Mapping) and segment in node:
            node = node[segment]
        else:
            return False
    try:
        # Compared as text: ``True`` is no ``1`` and ``2.0`` no ``2``, a doubt written out.
        return json.dumps(pydantic_core.to_jsonable_python(node), sort_keys=True) == json.dumps(value, sort_keys=True)
    except (TypeError, ValueError):
        return False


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


def _has(values: Mapping[str, Any], segments: list[str]) -> bool:
    """Whether a file holds a key.

    Args:
        values: The file's content.
        segments: The key's segments.

    Returns:
        True when the key is there, with any value.
    """
    node: Any = values
    for segment in segments:
        if not isinstance(node, Mapping) or segment not in node:
            return False
        node = node[segment]
    return True


def _held(values: Mapping[str, Any], segments: list[str], value: Any) -> bool:
    """Whether a file already holds a value at a key.

    Args:
        values: The file's content.
        segments: The key's segments.
        value: The value.

    Returns:
        True when the key is there with that value.
    """
    node: Any = values
    for segment in segments:
        if not isinstance(node, Mapping) or segment not in node:
            return False
        node = node[segment]
    return bool(json.dumps(node, sort_keys=True) == json.dumps(value, sort_keys=True))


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


def _content(
    path: Path, values: Mapping[str, Any], now: datetime.datetime, removed: Collection[tuple[str, ...]] = ()
) -> str:
    """Write the values into the file's own text; rewrite it whole when they cannot be placed.

    Args:
        path: The file, present or not.
        values: Its new content.
        now: The time a rewrite is stamped with.
        removed: The keys, as paths, that go out of the file alone.

    Returns:
        The text to write.

    Raises:
        Json5EditRefused: Neither form of the rewrite holds the values.
    """
    if path.is_file():
        try:
            # From the bytes: a text read would turn the file's own line ends into others.
            # The keyword only when there is a key to take out.
            kept = {"removed": removed} if removed else {}
            edited = edit_json5(path.read_bytes().decode("utf-8"), values, **kept)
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
            # A page opened before the genre table was renumbered may send the former one back whole.
            applied, _ = renumbered(self._apply(target, values, edits))
            candidate_values, removed = self._without_defaults(target, values, applied, edits)
            changed = candidate_values != values
            named = _trackers_named(edits, applied)
            # Nothing to write and no switch asked: a switch asked over a file already reading
            # on is still a switch, for a tracker held off by a failure.
            if not changed and not named:
                return SaveOutcome(conflict=False, restart_required=self._restart_owed())
            if changed:
                self._refuse_password(candidate_values)
            _refuse_unfit(stem, values, candidate_values, edits)
            candidate = self._validate(target, candidate_values)
            before = self._loaded()
            _refuse_unusable(before, candidate)
            self._refuse_unbootable_providers(before, candidate)
            answering = self._refuse_failing_trackers(before, candidate, named)
            switched_off = _switched_off(before, candidate) if stop_running_cross_seeds and changed else []
            # Before the write: with the client away the switch is not turned off either.
            if switched_off:
                self._cross_seeds.read_client(actor)
            if changed:
                self._write(target, candidate_values, removed)
                self._commit(actor, target, edits)
            # Only now: none was refused, and the switch is written.
            for tracker in answering:
                self._health.lift(tracker)
            # What still owes its seeding, or may, is kept seeding: the answer says how many, and why.
            kept = self._cross_seeds.stop_switched_off(actor, switched_off) if switched_off else KeptSeeding()
            if not changed:
                return SaveOutcome(conflict=False, restart_required=self._restart_owed())
        log.info("configuration_saved", file=target.stem, keys=sorted(edits), account=actor.account_id)
        self._bus.emit(ConfigurationChanged(file=target.stem))
        return SaveOutcome(
            conflict=False,
            restart_required=self._restart_owed(),
            kept_owed=len(kept.owed),
            kept_unknown=len(kept.unknown),
        )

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
                (``unknown_key``), one ``local.json5`` overrides (``overridden_locally``), a text
                no file can hold (``unreadable``), or a relative path where it must be absolute
                (``path_relative``).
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
            elif relative := list(_relative_paths(Config, _written(key, value, candidate))):
                problems.extend((path, "path_relative") for path in relative)
            else:
                _write_at(candidate, segments, value)
        if problems:
            raise _invalid(problems)
        return candidate

    def _without_defaults(
        self, target: _Target, values: dict[str, Any], applied: dict[str, Any], edits: Mapping[str, Any]
    ) -> tuple[dict[str, Any], set[tuple[str, ...]]]:
        """Leave out of the file each value the configuration reads without it.

        Putting a value back to what it was before it was set returns the file to its state: a key
        written explicitly would hold the value against a later change of the default.

        Args:
            target: The file.
            values: What it holds.
            applied: Its content with every edit written.
            edits: Each dotted key and its value.

        Returns:
            The content to write, and the paths of the keys that left the file.
        """
        current = applied
        removed: set[tuple[str, ...]] = set()
        for key, value in edits.items():
            segments = _segments(key, applied)
            # A key the file already holds at that value is no edit. One it held before its
            # saves is its owner's statement, kept explicit.
            if segments is None or _held(values, segments, value) or not self._is_ours(target, values, segments):
                continue
            without = _without(current, segments)
            if without is None:
                continue
            candidate, top = without
            try:
                config = self._validate(target, candidate)
            except AppValidationError:
                continue
            if _reads(config, segments, value):
                current = candidate
                removed.add(top)
        return current, removed

    def _is_ours(self, target: _Target, values: Mapping[str, Any], segments: list[str]) -> bool:
        """Whether a key came into the file by a save, so that putting it back may take it out.

        A key some earlier version of the file lacks was written since: by a save. The versions
        read are the kept backups and the file's first commit, which outlives them. A key every
        one holds, or a file with no earlier version, was written by hand and stays written.

        Args:
            target: The file.
            values: What it holds now.
            segments: The key's segments.

        Returns:
            True when the key is absent now, or absent from an earlier version of the file.
        """
        if not _has(values, segments):
            return True
        for backup in sorted((self._config_dir / BACKUPS_DIR).glob(f"{target.path.name}.*.json5")):
            with contextlib.suppress(ConfigValidationError, OSError, ValueError):
                if not _has(load_json5_file(backup), segments):
                    return True
        first = first_committed_text(self._config_dir, target.path.name)
        if first is not None:
            with contextlib.suppress(ValueError):
                return not _has(json5.loads(first), segments)
        return False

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
            raise _invalid(_problems(exc), _limits(exc)) from None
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

    def _refuse_unbootable_providers(self, before: Config | None, candidate: Config) -> None:
        """Refuse a providers section this save changes into one the registry would refuse at a start.

        A section the save leaves alone stops no save, refused or not.

        Args:
            before: The configuration as it loads now, ``None`` for a directory that does not load.
            candidate: The configuration that would load.

        Raises:
            AppValidationError: ``configuration.invalid``, each issue by its key and the registry's own code.
        """
        if before is not None and candidate.providers == before.providers:
            return
        # The env file last: a key saved since this process started is the one the next start reads.
        written = {key: value for key, value in dotenv_values(self._env_path).items() if value is not None}
        issues = issues_at_next_start(candidate.providers, {**os.environ, **written}, event_bus=self._bus)
        if not issues:
            return
        problems = [
            (".".join(part for part in ("providers", one.section, one.provider) if part), one.code.value)
            for one in issues
        ]
        words = (
            t_code("cli_failures.provider_issue", one.code, provider=one.provider or one.section) for one in issues
        )
        raise _invalid(problems, detail=" ".join(words))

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
            # ONE ATTEMPT: the person waits for it, and three of fifteen seconds outlast what the page waits.
            lambda name: self._build_client(
                name, candidate.tracker, event_bus=self._bus, env=env, retry=RetryPolicy(max_attempts=1)
            ),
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

    def _write(self, target: _Target, values: Mapping[str, Any], removed: Collection[tuple[str, ...]] = ()) -> None:
        """Write the file, then declare it when the master did not.

        Args:
            target: The file.
            values: Its new content.
            removed: The keys, as paths, that go out of the file alone.

        Raises:
            OSError: A write failed; the file is back as it was.
        """
        before = target.path.read_bytes() if target.path.is_file() else None
        self._replace(target.path, values, removed)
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

    def _replace(self, path: Path, values: Mapping[str, Any], removed: Collection[tuple[str, ...]] = ()) -> None:
        """Back a file up, then write its new content, owner-only.

        Args:
            path: The file.
            values: Its new content.
            removed: The keys, as paths, that go out of the file alone.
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
        content = _content(path, values, now, removed)
        try:
            atomic_write_text(path, content, mode=0o600)
        except BaseException:
            with contextlib.suppress(OSError):
                path.with_suffix(path.suffix + ".tmp").unlink()
            raise

    def _commit(self, actor: Actor, target: _Target, edits: Mapping[str, Any]) -> None:
        """Commit the files this save wrote, and no other; a git failure never undoes a save.

        Another person's edit in the directory, or a stray file, is not this save's to commit.

        Args:
            actor: Who saved.
            target: The file written, and the master when it declared it.
            edits: The keys written; their values are never named.
        """
        names = [target.path.name] if target.declared else [target.path.name, MASTER_FILENAME]
        keys = " ".join(" ".join(key.split()) for key in edits)
        message = f"config_edit: {target.path.name} {keys} (web-UI)\n\nAccount: {actor.account_id}"
        try:
            if ensure_config_repo(self._config_dir):
                commit_config_dir(self._config_dir, message, names)
        except OSError:
            log.warning("configuration_commit_failed", exc_info=True)
