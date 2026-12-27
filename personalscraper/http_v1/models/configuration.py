"""Settings as the wire carries it (K8-G6, G7, G11): keys, values and facts, no word."""

from __future__ import annotations

from typing import Any

from personalscraper.app.configuration.catalogue import Setting, SettingsTopic, SettingType
from personalscraper.app.configuration.files import FileContent, FileEntry
from personalscraper.app.configuration.restart import BootProcess, RestartStatus
from personalscraper.app.configuration.restart_effects import RestartFate, WorkUnderWay
from personalscraper.app.configuration.save import SaveOutcome
from personalscraper.app.configuration.secrets import SecretState
from personalscraper.app.supervisor.model import RunKind
from personalscraper.http_v1.contract import ContractModel


class SettingModel(ContractModel):
    """One setting (the contract's ``Setting``).

    Attributes:
        file: The configuration file its value comes from.
        key: Its full dotted key.
        type: What its value is.
        raw: The value as the file holds it.
        precision: How many decimals it is written with; left out when it has none.
        minimum: The smallest number it takes; left out when its field declares none.
        maximum: The largest number it takes; left out when its field declares none.
        exclusive_minimum: The number it must stay strictly above; left out when its field declares none.
        exclusive_maximum: The number it must stay strictly under; left out when its field declares none.
        integer: Whether it takes whole numbers only; left out when it does not.
        required: Whether it cannot be emptied; left out when it can.
        absolute: Whether its path must be absolute; left out when it need not.
        choices: The only values it, or each item of a list, may take; left out when any value is taken.
        fallback: The schedule that applies when it is emptied; left out for every other setting.
        written: Whether the file holds the key; ``False`` where ``raw`` is the default that applies.
    """

    file: str
    key: str
    type: SettingType
    raw: Any
    precision: int = 0
    minimum: float = 0
    maximum: float = 0
    exclusive_minimum: float = 0
    exclusive_maximum: float = 0
    integer: bool = False
    required: bool = False
    absolute: bool = False
    choices: list[str] = []
    fallback: str = ""
    written: bool = True

    @classmethod
    def of(cls, setting: Setting) -> SettingModel:
        """The wire of one setting.

        Args:
            setting: The setting.

        Returns:
            The body, ``precision`` and each bound unset where the setting has none (the route
            leaves them out).
        """
        fields: dict[str, Any] = {
            "file": setting.file,
            "key": setting.key,
            "type": setting.type,
            "raw": setting.raw,
            "written": setting.written,
        }
        if setting.precision is not None:
            fields["precision"] = setting.precision
        if setting.minimum is not None:
            fields["minimum"] = setting.minimum
        if setting.maximum is not None:
            fields["maximum"] = setting.maximum
        if setting.exclusive_minimum is not None:
            fields["exclusive_minimum"] = setting.exclusive_minimum
        if setting.exclusive_maximum is not None:
            fields["exclusive_maximum"] = setting.exclusive_maximum
        if setting.whole:
            fields["integer"] = True
        if setting.required:
            fields["required"] = True
        if setting.absolute:
            fields["absolute"] = True
        if setting.choices is not None:
            fields["choices"] = list(setting.choices)
        if setting.fallback is not None:
            fields["fallback"] = setting.fallback
        return cls(**fields)


class TopicFileModel(ContractModel):
    """One file a topic's settings live in.

    Attributes:
        name: The file's name.
        digest: What a save of it compares against; empty for a file not declared yet.
    """

    name: str
    digest: str


class SettingsTopicModel(ContractModel):
    """One topic (the contract's ``SettingsTopic``).

    Attributes:
        id: The topic, by the address the page opens it at.
        file_names: The files its settings live in.
        files: The same files, each with its digest.
        settings: The settings.
    """

    id: str
    file_names: list[str]
    files: list[TopicFileModel]
    settings: list[SettingModel]

    @classmethod
    def of(cls, topic: SettingsTopic) -> SettingsTopicModel:
        """The wire of one topic.

        Args:
            topic: The topic.

        Returns:
            The body.
        """
        return cls(
            id=topic.id.value,
            file_names=list(topic.file_names),
            files=[TopicFileModel(name=file.name, digest=file.digest) for file in topic.files],
            settings=[SettingModel.of(setting) for setting in topic.settings],
        )


class ConfigurationFileModel(ContractModel):
    """One file of the list.

    Attributes:
        name: Its name.
        changed: A running process has not loaded it as it is now.
    """

    name: str
    changed: bool

    @classmethod
    def of(cls, entry: FileEntry) -> ConfigurationFileModel:
        """The wire of one entry.

        Args:
            entry: The file.

        Returns:
            The body.
        """
        return cls(name=entry.name, changed=entry.changed)


class ConfigurationFileContent(ContractModel):
    """One file's content (the contract's ``ConfigurationFileContent``).

    Attributes:
        name: The name it was asked by.
        values: What it holds, by top-level key.
        digest: What a write compares against.
        shadowed_keys: Its keys ``local.json5`` overrides.
    """

    name: str
    values: dict[str, Any]
    digest: str
    shadowed_keys: list[str]

    @classmethod
    def of(cls, content: FileContent) -> ConfigurationFileContent:
        """The wire of one file.

        Args:
            content: The file.

        Returns:
            The body.
        """
        return cls(
            name=content.name,
            values=content.values,
            digest=content.digest,
            shadowed_keys=list(content.shadowed_keys),
        )


class SaveBody(ContractModel):
    """``updateConfigurationFile``'s body.

    Attributes:
        edits: Each dotted key to write and its value.
        digest: The digest of the file as it was read; empty for a file not declared yet.
    """

    edits: dict[str, Any]
    digest: str


class CrossSeedsKeptSeeding(ContractModel):
    """The running cross-seeds a switch turned off with ``stopRunningCrossSeeds`` kept seeding, by why.

    Attributes:
        owed: How many still owe their seeding.
        unknown: How many of which nothing says they owe nothing more: their tracker's seeding rules are
            not written, or no obligation is recorded for them.
    """

    owed: int
    unknown: int


class SaveAnswer(ContractModel):
    """What a save answers.

    Attributes:
        restart_required: A running process holds something else than what is on disk.
        conflict: The file moved under the edit: nothing was written.
        cross_seeds_kept_seeding: The running cross-seeds the save kept seeding; zeros when it stopped
            every one, or was asked to stop none.
    """

    restart_required: bool
    conflict: bool
    cross_seeds_kept_seeding: CrossSeedsKeptSeeding

    @classmethod
    def of(cls, outcome: SaveOutcome) -> SaveAnswer:
        """The wire of a save's outcome.

        Args:
            outcome: The outcome.

        Returns:
            The body.
        """
        return cls(
            restart_required=outcome.restart_required,
            conflict=outcome.conflict,
            cross_seeds_kept_seeding=CrossSeedsKeptSeeding(owed=outcome.kept_owed, unknown=outcome.kept_unknown),
        )


class SecretModel(ContractModel):
    """One secret (the contract's ``Secret``): its name, never its value.

    Attributes:
        key: Its variable name.
        defined: Whether a value exists.
    """

    key: str
    defined: bool

    @classmethod
    def of(cls, state: SecretState) -> SecretModel:
        """The wire of one secret.

        Args:
            state: The secret, without its value.

        Returns:
            The body.
        """
        return cls(key=state.key, defined=state.defined)


class SecretsAnswer(ContractModel):
    """What a write of secrets answers.

    Attributes:
        restart_required: A running process holds something else than what is on disk.
    """

    restart_required: bool


class ConfigurationStatus(ContractModel):
    """Whether a restart is owed.

    Attributes:
        restart_required: A process holds something else than what is on disk.
        processes: Those processes.
        files: The files they have not loaded as they are now, as the catalogue names them; ``.env`` for
            the secrets.
        restart_available: A restart can be asked of this server; without it the interface offers none.
    """

    restart_required: bool
    processes: list[BootProcess]
    files: list[str]
    restart_available: bool

    @classmethod
    def of(cls, status: RestartStatus) -> ConfigurationStatus:
        """The wire of the restart status.

        Args:
            status: The status.

        Returns:
            The body.
        """
        return cls(
            restart_required=status.restart_required,
            processes=[BootProcess(process) for process in status.processes],
            files=list(status.files),
            restart_available=status.restart_available,
        )


class WorkUnderWayModel(ContractModel):
    """One run under way, and what a restart does to it (the contract's ``WorkUnderWay``).

    Attributes:
        kind: What it runs.
        command: The maintenance action or the scheduled job it runs; ``None`` for any other kind.
        dry_run: Whether it is a trial.
        fate: What becomes of it.
    """

    kind: RunKind
    command: str | None
    dry_run: bool
    fate: RestartFate


class RestartEffects(ContractModel):
    """What a restart would do to the work under way.

    Attributes:
        running: Each run under way, oldest first.
    """

    running: list[WorkUnderWayModel]

    @classmethod
    def of(cls, lines: tuple[WorkUnderWay, ...]) -> RestartEffects:
        """The wire of the runs under way.

        Args:
            lines: The runs and their fate.

        Returns:
            The body.
        """
        return cls(
            running=[
                WorkUnderWayModel(kind=line.kind, command=line.command, dry_run=line.dry_run, fate=line.fate)
                for line in lines
            ]
        )


class RestartAnswer(ContractModel):
    """The acknowledgement of a restart asked.

    Attributes:
        ok: Always true: a refusal is a ``Problem``.
    """

    ok: bool
