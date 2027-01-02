"""The settings by topic, built from the ``Config`` model and the files (K8, DESIGN § 2.7).

Every key of the model is a setting, whether or not a file holds it: a key left unset is
answered with its default, a job's cadence with the scheduler catalogue's for the environment.
The type comes from the field; ``schedule`` and ``duration`` from a marker on it. A list is one
setting, an object is its keys. No word is served: the interface words topics and keys.
"""

from __future__ import annotations

import types
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from enum import Enum, StrEnum
from pathlib import Path
from typing import Annotated, Any, Final, Literal, Union, get_args, get_origin

from annotated_types import Ge, Gt, Le, Lt
from pydantic import BaseModel
from pydantic_core import PydanticUndefined, to_jsonable_python

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.accounts.rights import Right
from personalscraper.app.configuration.files import MASTER_NAME, load_files
from personalscraper.app.schedulers.jobs import JOBS
from personalscraper.conf.environment import Environment
from personalscraper.conf.models.api_config import RETIRED_TORRENT_CLIENT
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.schedules import JobScheduleConfig, SchedulesConfig

#: The settings an overlay may still hold for the removed torrent client: none is offered.
_RETIRED_PREFIX: Final = f"torrent.clients.{RETIRED_TORRENT_CLIENT}."


class TopicId(StrEnum):
    """The topics, by the address the interface opens each at, in the page's order."""

    PLACEMENT = "rangement"  # french-ok: the interface's topic address
    NAMING = "nommage"  # french-ok: the interface's topic address
    ACQUISITION = "acquisition"
    IDENTITY = "identite"  # french-ok: the interface's topic address
    SERVICE = "service"
    SCHEDULES = "passages"  # french-ok: the interface's topic address


class SettingType(StrEnum):
    """What a setting's value is, as the contract names the kinds."""

    BOOLEAN = "boolean"
    DURATION = "duration"
    EMPTY = "empty"
    LIST = "list"
    NUMBER = "number"
    PATH = "path"
    SCHEDULE = "schedule"
    STRUCTURE = "structure"
    TEXT = "text"


#: Each topic's files, in the order its settings are listed.
_TOPIC_FILES: Final[Mapping[TopicId, tuple[str, ...]]] = {
    TopicId.PLACEMENT: ("paths", "disks", "categories"),
    TopicId.NAMING: ("patterns", "encoding"),
    TopicId.ACQUISITION: ("acquire", "tracker", "ranking", "thresholds", "torrent", "watch_seed"),
    TopicId.IDENTITY: ("metadata", "providers", "scraper", "trailers"),
    TopicId.SERVICE: ("indexer", "notify", "web", "pipeline", "playback", MASTER_NAME),
    TopicId.SCHEDULES: ("schedules",),
}

#: The topic of each configuration file.
FILE_TOPICS: Final[Mapping[str, TopicId]] = {name: topic for topic, names in _TOPIC_FILES.items() for name in names}

#: The file each top-level key of ``Config`` belongs to, as ``config.example`` lays them out.
#: It names a key's topic, and the file of a key no declared file holds.
HOME_FILES: Final[Mapping[str, str]] = {
    "config_version": MASTER_NAME,
    "paths": "paths",
    "disks": "disks",
    "custom_categories": "categories",
    "categories": "categories",
    "category_rules": "categories",
    "anime_rule": "categories",
    "genre_mapping": "categories",
    "fuzzy_match": "scraper",
    "scraper": "scraper",
    "ingest": "scraper",
    "sort": "scraper",
    "process_clean": "scraper",
    "library": "encoding",
    "staging_dirs": "patterns",
    "trailers": "trailers",
    "thresholds": "thresholds",
    "indexer": "indexer",
    "acquire": "acquire",
    "cross_seed": "watch_seed",
    "watch": "watch_seed",
    "rwk": "watch_seed",
    "web": "web",
    "mcp": "web",
    "pipeline": "pipeline",
    "playback": "playback",
    "schedules": "schedules",
    "metadata": "metadata",
    "torrent": "torrent",
    "tracker": "tracker",
    "ranking": "ranking",
    "notify": "notify",
    "push": "notify",
    "providers": "providers",
}

#: The one setting the Système page's levers draw, readable with ``system.view`` alone.
_BOUND_KEY: Final = "pipeline.tunnels.max_parallel"

#: What the keys of the Trackers page start with, readable with ``trackers.view`` alone: RWK's switches and its two
#: bounds, never its folder, a path of the machine.
_TRACKER_PREFIXES: Final = ("tracker.", "rwk.mode", "rwk.trackers.", "rwk.disk_ceiling_gb", "rwk.free_space_floor_gb")

#: The master's own key, which no model field holds.
_OVERLAYS_KEY: Final = "overlays"

#: Marks a key no file holds and no default answers.
_MISSING: Final = PydanticUndefined


@dataclass(frozen=True)
class Setting:
    """One setting.

    Attributes:
        file: The configuration file its value comes from, ``local`` where it overrides.
        key: Its full dotted key.
        type: What its value is.
        raw: The value as that file holds it, or the default where it holds none.
        precision: How many decimals a whole number is written with, when it has any.
        minimum: The smallest number its field takes, when the model declares one.
        maximum: The largest number its field takes, when the model declares one.
        exclusive_minimum: The number its value must stay strictly above, when the model declares one
            on a decimal (a whole number's strict bound is served as ``minimum``).
        exclusive_maximum: The number its value must stay strictly under, likewise.
        whole: Whether its field takes whole numbers only.
        required: Whether it cannot be emptied: its field takes no ``None``, which an emptied field is saved as.
        absolute: Whether its path must be absolute.
        choices: The only values it may take, or each item of a list (the field's ``choices`` mark, its
            closed set of words, the names another key holds); ``None`` where any value is taken.
        choices_from: The dotted key whose names are taken too: an object's keys, a list's items (the
            field's ``choices_from`` mark); never served.
        fallback: The schedule that applies when the key is emptied; ``None`` for every other setting.
        default_number: The number that applies while no file writes the key, for a number that may be emptied:
            emptied, it holds none, which is not the same; ``None`` for every other setting.
        written: Whether that file holds the key. ``False`` where it holds none and ``raw`` is the default
            that applies: a reader must not call that value stored.
    """

    file: str
    key: str
    type: SettingType
    raw: Any
    precision: int | None = None
    minimum: float | None = None
    maximum: float | None = None
    exclusive_minimum: float | None = None
    exclusive_maximum: float | None = None
    whole: bool = False
    required: bool = False
    absolute: bool = False
    choices: tuple[str, ...] | None = None
    choices_from: str | None = None
    fallback: str | None = None
    default_number: float | None = None
    written: bool = True


@dataclass(frozen=True)
class TopicFile:
    """One file a topic's settings live in.

    Attributes:
        name: The file's name.
        digest: The SHA-256 of its bytes; empty for a file the environment does not declare.
    """

    name: str
    digest: str


@dataclass(frozen=True)
class SettingsTopic:
    """One topic and its settings.

    Attributes:
        id: The topic.
        file_names: The files its settings live in.
        files: The same files, each with its digest.
        settings: The settings.
    """

    id: TopicId
    file_names: tuple[str, ...]
    files: tuple[TopicFile, ...]
    settings: tuple[Setting, ...]


def _unwrap(annotation: Any) -> Any:
    """Strip ``Annotated`` and an optional's ``None`` from a field's annotation.

    Args:
        annotation: The annotation.

    Returns:
        The type underneath; the annotation unchanged when it unites several types.
    """
    while True:
        origin = get_origin(annotation)
        if origin is Annotated:
            annotation = get_args(annotation)[0]
            continue
        if origin in (Union, types.UnionType):
            members = [member for member in get_args(annotation) if member is not type(None)]
            if len(members) == 1:
                annotation = members[0]
                continue
        return annotation


def _type_of(annotation: Any, value: Any, marks: Mapping[str, Any]) -> SettingType:
    """Type a leaf from its field, and from its value where the field does not say.

    Args:
        annotation: The field's type, unwrapped.
        value: The value answered.
        marks: The field's ``json_schema_extra``.

    Returns:
        The setting's type.
    """
    if marks.get("schedule"):
        return SettingType.SCHEDULE
    if marks.get("duration"):
        return SettingType.DURATION
    # A list holding objects is a structure; a list of words is a list.
    if isinstance(value, list):
        return SettingType.STRUCTURE if any(isinstance(item, Mapping) for item in value) else SettingType.LIST
    kind = annotation if isinstance(annotation, type) else type(value)
    if get_origin(annotation) in (list, tuple):
        return SettingType.LIST
    if issubclass(kind, bool):
        return SettingType.BOOLEAN
    if issubclass(kind, (int, float)):
        return SettingType.NUMBER
    if issubclass(kind, Path):
        return SettingType.PATH
    if issubclass(kind, Mapping):
        return SettingType.STRUCTURE
    if kind is type(None):
        return SettingType.EMPTY
    return SettingType.TEXT


#: The kinds whose value is typed in a field, which can be left empty.
_TYPED: Final = frozenset(
    {SettingType.NUMBER, SettingType.TEXT, SettingType.PATH, SettingType.DURATION, SettingType.SCHEDULE}
)


@dataclass(frozen=True)
class _Bounds:
    """The bounds a number's field declares.

    Attributes:
        minimum: The smallest value taken.
        maximum: The largest value taken.
        exclusive_minimum: The value a decimal must stay strictly above.
        exclusive_maximum: The value a decimal must stay strictly under.
    """

    minimum: float | None = None
    maximum: float | None = None
    exclusive_minimum: float | None = None
    exclusive_maximum: float | None = None


def _bounds(annotation: Any, constraints: Iterable[Any]) -> _Bounds:
    """Read the bounds a number's field declares.

    A strict bound on a whole number is the next whole number; on a decimal it has no inclusive
    form and is served as an exclusive bound, so the interface refuses where typed what the save
    refuses (a size ceiling of 0).

    Args:
        annotation: The field's type, unwrapped.
        constraints: The field's metadata (``annotated_types`` constraints among it).

    Returns:
        The bounds, each ``None`` where none is declared.
    """
    whole = annotation is int
    found: dict[str, float] = {}
    for constraint in constraints:
        if isinstance(constraint, Ge):
            found["minimum"] = constraint.ge  # type: ignore[assignment]
        elif isinstance(constraint, Le):
            found["maximum"] = constraint.le  # type: ignore[assignment]
        elif isinstance(constraint, Gt) and whole:
            found["minimum"] = constraint.gt + 1  # type: ignore[operator]
        elif isinstance(constraint, Lt) and whole:
            found["maximum"] = constraint.lt - 1  # type: ignore[operator]
        elif isinstance(constraint, Gt):
            found["exclusive_minimum"] = constraint.gt  # type: ignore[assignment]
        elif isinstance(constraint, Lt):
            found["exclusive_maximum"] = constraint.lt  # type: ignore[assignment]
    return _Bounds(**found)


def _closed_words(annotation: Any, marks: Mapping[str, Any]) -> tuple[str, ...] | None:
    """Name the words a field takes, when it closes them itself.

    Args:
        annotation: The field's type, unwrapped.
        marks: The field's ``json_schema_extra``.

    Returns:
        Its ``choices`` mark, or the words of its ``Literal``; ``None`` for a field that takes any.
    """
    if "choices" in marks:
        return tuple(marks["choices"])
    if get_origin(annotation) is Literal:
        return tuple(str(word) for word in get_args(annotation) if word is not None)
    return None


def _walk(
    annotation: Any,
    value: Any,
    default: Any,
    key: str,
    marks: Mapping[str, Any],
    constraints: Iterable[Any] = (),
    required: bool = False,
) -> Iterator[Setting]:
    """List the settings under one key, with no file named yet.

    Args:
        annotation: The key's type.
        value: What the file holds there, or ``_MISSING``.
        default: What applies where the file holds nothing, or ``_MISSING``.
        key: The dotted key.
        marks: The field's ``json_schema_extra``.
        constraints: The field's metadata, where its bounds are declared.
        required: Whether the field has no default.

    Yields:
        One setting per leaf. Under an optional object that is not set: none, or, for an object marked
        ``offered_unset``, its required keys alone, each with no value (row 887: a tracker with no
        ``economy`` block showed no economy setting, so the block could not be given from the settings screen; its
        other keys are not listed, their defaults apply to nothing while the block is absent).
    """
    base = _unwrap(annotation)
    if isinstance(base, type) and issubclass(base, BaseModel):
        instance = default if isinstance(default, BaseModel) else None
        # Not set: the file says so (``null``), or says nothing and no default stands for it.
        if not isinstance(value, Mapping) and (value is not _MISSING or instance is None):
            if marks.get("offered_unset"):
                yield from _walk_model(base, {}, None, f"{key}.", required_only=True)
            return
        yield from _walk_model(base, value if isinstance(value, Mapping) else {}, instance, f"{key}.")
        return
    if get_origin(base) is dict:
        key_type, value_type = get_args(base)
        defaults = default if isinstance(default, Mapping) else {}
        held = value if isinstance(value, Mapping) else {}
        # A closed set of keys is listed whole; an open one as the file, or its default, names it.
        if isinstance(key_type, type) and issubclass(key_type, Enum):
            names = [member.value for member in key_type]
        else:
            names = list(defaults if value is _MISSING else held)
        # The values of a table take the words its field names.
        words = {mark: marks[mark] for mark in ("choices", "choices_from") if mark in marks}
        for name in names:
            yield from _walk(value_type, held.get(name, _MISSING), defaults.get(name, _MISSING), f"{key}.{name}", words)
        return
    written = value is not _MISSING
    if not written:
        value = None if default is _MISSING else to_jsonable_python(default)
    kind = _type_of(base, value, marks)
    emptiable = kind is SettingType.NUMBER and base is not annotation
    bounds = _bounds(base, constraints) if kind is SettingType.NUMBER else _Bounds()
    yield Setting(
        file="",
        key=key,
        type=kind,
        raw=value,
        precision=1 if isinstance(value, float) and value.is_integer() else None,
        minimum=bounds.minimum,
        maximum=bounds.maximum,
        exclusive_minimum=bounds.exclusive_minimum,
        exclusive_maximum=bounds.exclusive_maximum,
        whole=kind is SettingType.NUMBER and base is int,
        # A field emptied is saved as ``None``, whatever its default: one that takes no ``None`` refuses it. A kind
        # that is not typed is never emptied so.
        required=(required or kind in _TYPED) and base is annotation,
        absolute=kind is SettingType.PATH and bool(marks.get("absolute")),
        choices=_closed_words(base, marks),
        # The catalogue adds the names the other key holds.
        choices_from=marks.get("choices_from"),
        fallback=default if kind is SettingType.SCHEDULE and isinstance(default, str) else None,
        default_number=default if emptiable and isinstance(default, int | float) else None,
        written=written,
    )


def _walk_model(
    model: type[BaseModel],
    held: Mapping[str, Any],
    default: BaseModel | None,
    prefix: str,
    required_only: bool = False,
) -> Iterator[Setting]:
    """List the settings of a model's every field.

    Args:
        model: The model.
        held: What the file holds of it.
        default: The instance that applies where the file holds nothing, when there is one.
        prefix: The dotted key of the object, with its final dot.
        required_only: List only the fields that have no default (an object not set, offered).

    Yields:
        The settings, in the model's field order; none for a field marked ``offered: False``, which takes no other
        value than the one it has.
    """
    for name, field in model.model_fields.items():
        if required_only and not field.is_required():
            continue
        fallback = getattr(default, name) if default is not None else field.get_default(call_default_factory=True)
        marks = field.json_schema_extra if isinstance(field.json_schema_extra, Mapping) else {}
        if marks.get("offered") is False:
            continue
        yield from _walk(
            field.annotation,
            held.get(name, _MISSING),
            fallback,
            f"{prefix}{name}",
            marks,
            field.metadata,
            field.is_required(),
        )


class SettingsCatalogue:
    """The read of the settings, topic by topic."""

    def __init__(self, config_dir: Path, environment: Environment) -> None:
        """Read one environment's settings.

        Args:
            config_dir: The directory the process booted with.
            environment: The environment, whose job cadences apply where the files set none.
        """
        self._config_dir = config_dir
        self._environment = environment

    @requires("readSettings")
    def topics(self, actor: Actor) -> list[SettingsTopic]:
        """Answer the topics the actor's rights open, from the files as they are now.

        Args:
            actor: Who reads. ``configuration.view`` reads every setting; without it,
                ``trackers.view`` reads the tracker settings and ``system.view`` the
                parallelism bound.

        Returns:
            The topics holding at least one readable setting, in the page's order.

        Raises:
            ConfigLoadError: A declared file is missing.
            ConfigValidationError: A file is not valid JSON5.
            ConfigConflictError: Two overlays hold one top-level key.
        """
        loaded = load_files(self._config_dir)
        settings = self._settings({name: file.values for name, file in loaded.items()})
        if not actor.holds(Right.CONFIGURATION_VIEW):
            settings = [pair for pair in settings if self._readable(actor, pair[1].key)]

        topics = []
        for topic in TopicId:
            held = tuple(setting for placed, setting in settings if placed is topic)
            if not held:
                continue
            names = tuple(dict.fromkeys(setting.file for setting in held))
            # An undeclared file has no digest.
            files = tuple(TopicFile(name=name, digest=loaded[name].digest if name in loaded else "") for name in names)
            topics.append(SettingsTopic(id=topic, file_names=names, files=files, settings=held))
        return topics

    @staticmethod
    def _readable(actor: Actor, key: str) -> bool:
        """Whether a narrow right opens one setting.

        Args:
            actor: An actor without ``configuration.view``.
            key: The setting's key.

        Returns:
            True for a tracker's setting or an RWK bound with ``trackers.view``, and for the parallelism bound
            with ``system.view``.
        """
        if actor.holds(Right.TRACKERS_VIEW) and key.startswith(_TRACKER_PREFIXES):
            return True
        return actor.holds(Right.SYSTEM_VIEW) and key == _BOUND_KEY

    def _settings(self, contents: Mapping[str, Mapping[str, Any]]) -> list[tuple[TopicId, Setting]]:
        """List every setting with its topic.

        Args:
            contents: What each declared file holds, by name.

        Returns:
            The settings, each file's in the model's order.
        """
        # A later file wins, as the loader merges them: ``local.json5`` owns every key it holds.
        owners = {key: name for name, content in contents.items() for key in content}
        defaults = self._schedules_default()
        settings: list[tuple[TopicId, Setting]] = []
        for topic, names in _TOPIC_FILES.items():
            for home in names:
                for key, field in Config.model_fields.items():
                    if HOME_FILES[key] != home:
                        continue
                    owner = owners.get(key, home)
                    fallback = defaults if key == "schedules" else field.get_default(call_default_factory=True)
                    # An undeclared file is not read, whatever lies on disk.
                    value = contents.get(owner, {}).get(key, _MISSING)
                    settings.extend(
                        (topic, replace(setting, file=owner, choices=self._choices(setting, contents, owners)))
                        for setting in _walk(field.annotation, value, fallback, key, {})
                        if not setting.key.startswith(_RETIRED_PREFIX)
                    )
                if home == MASTER_NAME:
                    overlays = list(contents[MASTER_NAME].get(_OVERLAYS_KEY, []))
                    settings.append(
                        (topic, Setting(file=MASTER_NAME, key=_OVERLAYS_KEY, type=SettingType.LIST, raw=overlays))
                    )
        return settings

    @staticmethod
    def _choices(
        setting: Setting, contents: Mapping[str, Mapping[str, Any]], owners: Mapping[str, str]
    ) -> tuple[str, ...] | None:
        """Name the only values a setting takes: its field's own, and those of the key it points at.

        Args:
            setting: The setting.
            contents: What each declared file holds, by name.
            owners: The file that owns each top-level key.

        Returns:
            The field's own words, then the names at ``choices_from`` as the files hold them now (an
            object's keys, a list's items; none where no file holds it); ``None`` for a setting that
            takes any value.
        """
        if setting.choices_from is None:
            return setting.choices
        head, *rest = setting.choices_from.split(".")
        held: Any = contents.get(owners.get(head, ""), {}).get(head, {})
        for part in rest:
            held = held.get(part, {}) if isinstance(held, Mapping) else {}
        names = tuple(str(name) for name in held) if isinstance(held, (Mapping, list)) else ()
        return tuple(dict.fromkeys((*(setting.choices or ()), *names)))

    def _schedules_default(self) -> SchedulesConfig:
        """What the ``schedules`` file means where it says nothing, in this environment.

        Returns:
            The scheduler off, each job at its catalogue cadence.
        """
        jobs = {}
        for job, spec in JOBS.items():
            cadence = spec.default(self._environment)
            jobs[job] = JobScheduleConfig(enabled=cadence.enabled, cron=cadence.cron)
        return SchedulesConfig(jobs=jobs)
