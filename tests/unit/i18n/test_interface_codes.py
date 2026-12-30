"""Every code the engine puts on the wire has the interface's words, in French and in English (K8-G1..G8).

The engine sends codes and ids; the interface words them from ``webui/design/src/i18n``. A code
with no word would be drawn as itself, so the sets are read from where the engine declares them:
the step reason codes, the verify and enforce check names, the scheduled jobs, v1's maintenance
actions and the destructive journal's operations.
"""

from __future__ import annotations

import json
import re
import types
from pathlib import Path
from typing import Annotated, Any, Union, get_args, get_origin

import pytest
from _repo_paths import DESIGN_SRC
from pydantic import BaseModel

import personalscraper.verify.checks  # noqa: F401 — registers the checks
from personalscraper.api.tracker._language import FRENCH_MARKS, AudioTier
from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acquisition.follows import RefusalCause
from personalscraper.app.configuration.catalogue import Setting, SettingsCatalogue, TopicId
from personalscraper.app.configuration.secrets import NOT_OFFERED
from personalscraper.app.maintenance.actions import CATALOGUE
from personalscraper.app.supervisor.acquisition_execution import PASS_COMMANDS
from personalscraper.app.supervisor.job_execution import SCHEDULED_JOBS
from personalscraper.app.supervisor.model import RunTrigger
from personalscraper.app.system.reads import _ORPHAN_PREFIXES
from personalscraper.app.trackers.activation import ProbeRefusal
from personalscraper.conf.envfile import read_env_catalog
from personalscraper.conf.environment import Environment
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.schedules import JobId
from personalscraper.indexer import destructive_journal
from personalscraper.reports import reasons
from personalscraper.reports.reasons import StepReasonCode
from personalscraper.verify.checks.base import CheckStage
from personalscraper.verify.checks.registry import registry as check_registry

_REPO_ROOT = Path(__file__).resolve().parents[3]
_CONTRACT = json.loads((_REPO_ROOT / "contract" / "openapi.json").read_text(encoding="utf-8"))
_LANGUAGES = ("fr", "en")

_ACTIONS = sorted(CATALOGUE)

# A word the interface composes from several parameters before the sentence takes it.
_COMPOSED = {StepReasonCode.SCRAPE_SCRAPED: {"found"}, StepReasonCode.TRAILERS_MISSING: {"when"}}


def _words(language: str) -> dict[str, Any]:
    """The interface's catalogue of one language.

    Args:
        language: ``fr`` or ``en``.

    Returns:
        The parsed catalogue.
    """
    return json.loads((DESIGN_SRC / "i18n" / f"{language}.json").read_text(encoding="utf-8"))


def _said(language: str, key: str) -> list[str]:
    """The sentences one dotted key holds: its own, or its two plural forms.

    Args:
        language: ``fr`` or ``en``.
        key: The dotted key.

    Returns:
        The sentences, empty when the key holds none.
    """
    *parents, leaf = key.split(".")
    node: Any = _words(language)
    for part in parents:
        node = node.get(part, {}) if isinstance(node, dict) else {}
    if isinstance(node.get(leaf), str):
        return [node[leaf]]
    plural = [node.get(f"{leaf}_one"), node.get(f"{leaf}_other")]
    return [word for word in plural if isinstance(word, str)] if all(plural) else []


def _check_names() -> list[str]:
    """The names the verify and enforce reasons give as ``checks`` and ``check`` parameters.

    Returns:
        Every registered check's name, both stages and both media types.
    """
    return sorted(
        {
            check.name
            for stage in CheckStage
            for media_type in ("movie", "tvshow")
            for check in check_registry.checks_for(stage, media_type)
        }
    )


def _parameters_of(code: StepReasonCode) -> set[str]:
    """The parameters a code's comment in ``reasons.py`` names.

    Args:
        code: The code.

    Returns:
        The names, empty for a code that carries none.
    """
    source = Path(reasons.__file__).read_text(encoding="utf-8")
    line = re.search(rf'^\s+{code.name} = "{re.escape(code.value)}"(.*)$', source, re.MULTILINE)
    assert line is not None, f"{code.name} is not declared on one line"
    comment = line.group(1).partition("#")[2]
    # A name is a word followed by its note (``name: the category folder``), a comma or the end.
    return set(re.findall(r"(?:^|,)\s*([A-Za-z]+)(?=\s*(?::|,|$))", comment))


@pytest.mark.parametrize("language", _LANGUAGES)
@pytest.mark.parametrize("code", list(StepReasonCode), ids=str)
def test_every_step_reason_code_has_a_word(language: str, code: StepReasonCode) -> None:
    """A reason is drawn in words, and its words ask for no parameter the code does not carry."""
    said = _said(language, f"reasons.{code.value}")
    assert said, f"reasons.{code.value} has no word in {language}"
    asked = {name for sentence in said for name in re.findall(r"\{\{(\w+)\}\}", sentence)}
    # ``…Said`` is a parameter the interface worded first (a list joined, a check named).
    asked = {name.removesuffix("Said") for name in asked}
    unknown = asked - _parameters_of(code) - _COMPOSED.get(code, set())
    assert not unknown, f"reasons.{code.value} asks for {unknown}"


@pytest.mark.parametrize("language", _LANGUAGES)
@pytest.mark.parametrize("name", _check_names())
def test_every_check_name_has_a_word(language: str, name: str) -> None:
    """A check a reason names is named in words."""
    assert _said(language, f"checks.{name}"), f"checks.{name} has no word in {language}"


@pytest.mark.parametrize("language", _LANGUAGES)
@pytest.mark.parametrize("job", list(JobId), ids=str)
def test_every_scheduled_job_has_a_word(language: str, job: JobId) -> None:
    """A scheduled job is named in words."""
    assert _said(language, f"screens.system.job.{job.value}"), f"{job.value} has no name in {language}"


@pytest.mark.parametrize("language", _LANGUAGES)
@pytest.mark.parametrize("action", _ACTIONS)
def test_every_maintenance_action_has_its_words(language: str, action: str) -> None:
    """An action of v1's catalogue has a title and a description."""
    for part in ("title", "description"):
        assert _said(language, f"screens.maintenance.actions.{action}.{part}"), f"{action}: no {part} in {language}"


@pytest.mark.parametrize("language", _LANGUAGES)
def test_every_journal_operation_has_a_word(language: str) -> None:
    """A row of the deletion journal says what was done in words."""
    operations = [getattr(destructive_journal, name) for name in dir(destructive_journal) if name.startswith("OP_")]
    assert operations, "the journal declares no operation: the test would check nothing"
    for operation in operations:
        assert _said(language, f"screens.maintenance.op.{operation}"), f"{operation} has no word in {language}"


@pytest.mark.parametrize("language", _LANGUAGES)
@pytest.mark.parametrize("trigger", list(RunTrigger), ids=str)
def test_every_run_trigger_has_a_word(language: str, trigger: RunTrigger) -> None:
    """A passage says in words who asked for it."""
    assert _said(language, f"screens.system.trigger.{trigger.value}"), f"{trigger.value} has no word in {language}"


#: The sentences each cause says, by the key it is worded under: the language is said once per accepted set
#: (row 857); a release of another film is said alone (row 970); a cost limit says how many it refused.
_REFUSAL_SENTENCES = {
    RefusalCause.LANGUAGE: ("vf", "vfVostfr", "profile"),
    RefusalCause.TITLE: ("anotherFilm",),
    RefusalCause.RESOLUTION: ("belowProfile",),
    RefusalCause.SOURCE: ("notKept",),
    RefusalCause.CODEC: ("notKept",),
    RefusalCause.TRACK: ("notKept",),
    RefusalCause.STEREO_3D: ("only",),
    RefusalCause.SEEDERS: ("tooFew",),
    RefusalCause.NOT_VIDEO: ("only",),
    RefusalCause.ADULT: ("only",),
    RefusalCause.IDENTITY: ("anotherMedium",),
    RefusalCause.OVER_SIZE: ("aboveCeiling",),
    RefusalCause.NOT_FREELEECH: ("onTrackers",),
    RefusalCause.NOT_BETTER: ("none",),
    RefusalCause.BETTER_OFF_PROFILE: ("setAside",),
    RefusalCause.HELD_COPY: ("only",),
    RefusalCause.TRIED: ("only",),
    RefusalCause.REMOVED: ("only",),
    RefusalCause.YEAR: ("notStated",),
    RefusalCause.DISC: ("only",),
    RefusalCause.EXTRAS: ("only",),
    RefusalCause.RECORDED: ("only",),
    RefusalCause.TOO_SMALL: ("only",),
    RefusalCause.UNDERSIZED: ("kept",),
    RefusalCause.NOT_THE_SEASON: ("none",),
    RefusalCause.NOT_THE_EPISODE: ("none",),
}


@pytest.mark.parametrize("language", _LANGUAGES)
@pytest.mark.parametrize("cause", list(RefusalCause), ids=str)
def test_every_search_refusal_cause_has_its_count_sentences(language: str, cause: RefusalCause) -> None:
    """A cause a search names (row 857, 970) has its count sentences, in both plural forms."""
    for accepted in _REFUSAL_SENTENCES[cause]:
        for form in ("one", "other"):
            key = f"screens.acquisition.refused.{cause.value}.{accepted}_{form}"
            assert _said(language, key), f"{key} has no word in {language}"


@pytest.mark.parametrize("language", _LANGUAGES)
def test_the_accepted_audio_note_names_exactly_the_french_marks(language: str) -> None:
    """The note under ``acquire.accepted_audio`` lists the marks the language parser reads as French audio, no other.

    The operator types the words he knows (MULTI, VFF…) in a free list that accepts VF, VOSTFR and VO alone: the
    note tells him which marks VF stands for, and it must be the parser's own list (row 857).
    """
    note = _words(language)["settings"]["notes"]["acquire.accepted_audio"]
    french = FRENCH_MARKS - {AudioTier.FRENCH.value}
    named = set(re.findall(r"\b[A-Z0-9]{2,}\b", note)) - {"VF", "VOSTFR", "VO"}
    assert named == french


@pytest.mark.parametrize("language", _LANGUAGES)
def test_every_temporary_entry_prefix_has_a_word(language: str) -> None:
    """What a crash left behind is said in words, whichever prefix the engine names it by."""
    # Read as keys, not as a dotted path: a hidden entry's prefix begins with a dot.
    said = _words(language)["screens"]["system"]["orphanPrefix"]
    missing = [prefix for prefix in _ORPHAN_PREFIXES if prefix not in said]
    assert not missing, f"screens.system.orphanPrefix has no word in {language} for {missing}"


@pytest.mark.parametrize("language", _LANGUAGES)
def test_every_journal_actor_has_a_word(language: str) -> None:
    """Each actor the contract declares is named in words."""
    actors = _CONTRACT["components"]["schemas"]["JournalRow"]["properties"]["actor"]["enum"]
    for actor in actors:
        assert _said(language, f"screens.maintenance.actor.{actor}"), f"{actor} has no word in {language}"


def test_the_contract_declares_the_engine_s_codes() -> None:
    """The contract's enums are the engine's own sets: a code added to one is added to the other."""
    schemas = _CONTRACT["components"]["schemas"]
    assert schemas["StepReasonCode"]["enum"] == [code.value for code in StepReasonCode]
    assert schemas["SchedulerFact"]["properties"]["id"]["enum"] == [job.value for job in JobId]


@pytest.mark.parametrize("language", _LANGUAGES)
def test_no_temporary_entry_prefix_is_worded_that_the_engine_never_writes(language: str) -> None:
    """A word for a prefix nothing writes is a word no entry ever reads."""
    said = _words(language)["screens"]["system"]["orphanPrefix"]
    assert sorted(set(said) - set(_ORPHAN_PREFIXES)) == []


# The names a run is recorded under that no catalogue of actions or jobs holds as such: each
# read from where the engine writes it, ``scrape-resolve`` and the two journalled step
# commands excepted, which it writes as literals.
#: The commands v0's runners recorded (its acquisition runner and its pipeline queue, deleted with it):
#: their rows stay in the run history, which still names them.
_V0_RECORDED_COMMANDS = (
    "grab",
    "follow-detect",
    "prime",
    "acquisition-rescrape",
    "acquisition-requeue",
    "pipeline-queue",
)

_RECORDED_COMMANDS = sorted(
    {
        *PASS_COMMANDS.values(),
        *(body.command for body in SCHEDULED_JOBS.values()),
        *_V0_RECORDED_COMMANDS,
        "scrape-resolve",
        "verify",
        "enforce",
    }
)


@pytest.mark.parametrize("language", _LANGUAGES)
@pytest.mark.parametrize("command", _RECORDED_COMMANDS)
def test_every_recorded_command_has_a_word(language: str, command: str) -> None:
    """A run's command is named as ``commandName`` names it: an action, a job, or its own word."""
    assert (
        _said(language, f"screens.maintenance.actions.{command}.title")
        or _said(language, f"screens.system.job.{command}")
        or _said(language, f"screens.system.command.{command}")
    ), f"{command} has no word in {language}"


@pytest.mark.parametrize(("language", "stopped"), [("fr", "arr\u00eat\u00e9"), ("en", "stopped")])
def test_a_stopped_supervisor_is_not_said_as_a_refused_boot_alone(language: str, stopped: str) -> None:
    """The web raises ``system.supervisor_down`` for any stop: the push and its switch say both cases."""
    words = _words(language)
    body = words["push"]["system"]["supervisor_down"]["body"]
    description = words["notifications"]["types"]["system"]["supervisor_down"]["description"]
    assert stopped in body, body
    assert stopped in description.split(",")[0], description
    declared = _CONTRACT["components"]["schemas"]["NotificationType"]["description"]
    assert "the web's watch of the supervisor" in declared


def _described_keys(model: type[BaseModel], prefix: str = "") -> list[str]:
    """The setting keys a configuration model describes, an entry of a table written ``*``.

    Args:
        model: The model to walk.
        prefix: The dotted key the model sits under.

    Returns:
        The keys whose field carries a description, those the settings screens never offer left out.
    """
    keys: list[str] = []
    for name, field in model.model_fields.items():
        # NOT OFFERED, never shown: the settings screens' catalogue leaves it out, so nobody reads its note.
        if isinstance(field.json_schema_extra, dict) and field.json_schema_extra.get("offered") is False:
            continue
        key = f"{prefix}{name}"
        kind = _unwrapped(field.annotation)
        if isinstance(kind, type) and issubclass(kind, BaseModel):
            keys += _described_keys(kind, f"{key}.")
        elif get_origin(kind) is dict:
            entry = _unwrapped(get_args(kind)[1])
            if isinstance(entry, type) and issubclass(entry, BaseModel):
                keys += _described_keys(entry, f"{key}.*.")
        if field.description:
            keys.append(key)
    return keys


def _unwrapped(annotation: Any) -> Any:
    """An annotation without its ``Annotated`` and ``| None`` wrappers.

    Args:
        annotation: The annotation.

    Returns:
        The type inside.
    """
    while True:
        if get_origin(annotation) is Annotated:
            annotation = get_args(annotation)[0]
            continue
        members = [one for one in get_args(annotation) if one is not type(None)]
        if get_origin(annotation) in (Union, types.UnionType) and len(members) == 1:
            annotation = members[0]
            continue
        return annotation


@pytest.mark.parametrize("language", _LANGUAGES)
def test_every_described_setting_has_a_note(language: str) -> None:
    """A setting the engine describes is explained to the operator."""
    keys = _described_keys(Config)
    assert len(keys) > 20, "the walk found no description: the test would check nothing"
    # Read as keys, not as a dotted path: a note's key is the setting's own dotted key.
    notes = _words(language)["settings"]["notes"]
    assert [key for key in keys if key not in notes] == []


@pytest.mark.parametrize("language", _LANGUAGES)
def test_every_offered_secret_has_a_name(language: str) -> None:
    """A secret the settings page offers is named in words."""
    offered = [key for key in read_env_catalog(_REPO_ROOT / ".env.example") if key not in NOT_OFFERED]
    assert offered, "the example names no secret: the test would check nothing"
    named = _words(language)["settings"]["secrets"]
    assert [key for key in offered if key not in named] == []


@pytest.mark.parametrize("language", _LANGUAGES)
@pytest.mark.parametrize("topic", list(TopicId), ids=str)
def test_every_settings_topic_has_its_words(language: str, topic: TopicId) -> None:
    """A topic has a title and a line."""
    for part in ("title", "line"):
        assert _said(language, f"settings.topics.{topic.value}.{part}"), f"{topic.value}: no {part} in {language}"


@pytest.mark.parametrize("language", _LANGUAGES)
@pytest.mark.parametrize("reason", list(ProbeRefusal), ids=str)
def test_every_probe_refusal_has_a_word(language: str, reason: ProbeRefusal) -> None:
    """``tracker.still_failing`` says its reason in words."""
    assert _said(language, f"settings.trackerReasons.{reason.value}"), f"{reason.value} has no word in {language}"


def _example_settings() -> list[Setting]:
    """Every setting the engine serves over ``config.example``.

    Returns:
        The settings, as one who may view the configuration reads them.
    """
    reader = Actor(
        account_id=AccountId("account-reader"),
        name="Reader",
        role_id=RoleId("role-reader"),
        role_kind=RoleKind.ORDINARY,
        role_rights=frozenset({Right.CONFIGURATION_VIEW}),
        ceiling=InstanceCeiling(forbidden=frozenset(), read_only=False),
    )
    topics = SettingsCatalogue(_REPO_ROOT / "config.example", Environment.DEV).topics(reader)
    return [setting for topic in topics for setting in topic.settings]


@pytest.mark.parametrize("language", _LANGUAGES)
def test_every_setting_of_the_example_is_named_in_words(language: str) -> None:
    """A setting's name and its subjects are words, never its key's own segments."""
    settings = _example_settings()
    assert len(settings) > 200, "the example answered no setting: the test would check nothing"
    # The segments the naming drops, read from where it declares them.
    source = (DESIGN_SRC / "features" / "settings" / "labels.ts").read_text(encoding="utf-8")
    declared = re.search(r"SETTING_CONTAINERS = new Set\(\[(.*?)\]\)", source, re.DOTALL)
    assert declared is not None, "labels.ts no longer declares SETTING_CONTAINERS"
    containers = set(re.findall(r'"(\w+)"', declared.group(1)))
    words = _words(language)["settings"]
    unnamed: set[str] = set()
    for setting in settings:
        *path, leaf = setting.key.split(".")
        if not (setting.key in words["labels"] or leaf in words["labels"] or leaf.isdigit()):
            unnamed.add(f"labels: {setting.key}")
        # A scheduled job is named as the system page names it, which its own test holds.
        if setting.key.startswith("schedules.jobs."):
            continue
        unnamed.update(
            f"subjects: {segment}"
            for segment in path
            if segment != setting.file and segment not in containers and segment not in words["subjects"]
        )
    assert sorted(unnamed) == [], f"no word in {language}"
