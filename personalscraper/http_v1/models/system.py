"""The ``system`` tag's bodies."""

from __future__ import annotations

from typing import Literal

from personalscraper.app.system.events import ServiceState
from personalscraper.app.system.reads import ComponentFact, Errors
from personalscraper.http_v1.contract import ContractModel


class Health(ContractModel):
    """``readHealth``'s answer (the contract's ``GET /health`` 200).

    Attributes:
        status: ``"ok"``: the process answers.
        build_commit: The git commit it booted with, or ``"dev"``.
    """

    status: Literal["ok"]
    build_commit: str


class Version(ContractModel):
    """``readVersion``'s answer (the contract's ``GET /version`` 200).

    Attributes:
        version: The package version the running process serves.
        commit: The git commit it booted with, or ``"dev"``.
    """

    version: str
    commit: str


class ServiceFact(ContractModel):
    """One service of this site (the contract's ``ServiceFact``).

    Attributes:
        id: Which one; the interface names it.
        state: Whether it answers.
        since: Since when, epoch seconds; ``None`` when never established.
        checked_at: When it was last looked at; ``None`` before the first look.
    """

    id: Literal["web", "supervisor", "autodeploy"]
    state: ServiceState
    since: float | None
    checked_at: float | None

    @classmethod
    def from_fact(cls, fact: ComponentFact) -> ServiceFact:
        """The wire's shape of a service as it was last seen.

        Args:
            fact: The service.

        Returns:
            The body.
        """
        return cls.model_validate(
            {"id": fact.id, "state": fact.state, "since": fact.since, "checked_at": fact.checked_at}
        )


class FolderWithoutSection(ContractModel):
    """A folder the engine files into that no section of Plex covers (the contract's ``FolderWithoutSection``).

    Attributes:
        category: The category filed there; the interface names it.
        folder: The folder to add to a section, as the disk spells it.
    """

    category: str
    folder: str


class DependencyFact(ContractModel):
    """One thing the engine depends on (the contract's ``DependencyFact``).

    Attributes:
        id: Which one; the interface names it.
        state: Whether it answers.
        since: Since when, epoch seconds; ``None`` when never established.
        checked_at: When it was last looked at; ``None`` before the first look.
        restriction: ``"sign_in_only"`` for Plex where it serves the sign-in alone (``web.plex_sign_in_only``),
            ``"disabled"`` for the torrent client the configuration switches off: the interface says so instead of
            a state; absent otherwise.
        key_refused: ``True`` for an offline dependency that refuses the key it is given (a metadata
            provider answering 401 or 403): it answers, and only a new key repairs it; absent otherwise.
        without_section: For a Plex that answers, the folders none of its sections covers: a medium filed there
            never shows; absent when there is none.
    """

    id: Literal["redis", "qbittorrent", "plex", "tmdb", "tvdb"]
    state: ServiceState
    since: float | None
    checked_at: float | None
    restriction: Literal["sign_in_only", "disabled"] | None = None
    key_refused: bool | None = None
    without_section: list[FolderWithoutSection] | None = None

    @classmethod
    def from_fact(cls, fact: ComponentFact) -> DependencyFact:
        """The wire's shape of a dependency as it was last seen.

        Args:
            fact: The dependency.

        Returns:
            The body.
        """
        body: dict[str, object] = {
            "id": fact.id,
            "state": fact.state,
            "since": fact.since,
            "checked_at": fact.checked_at,
        }
        if fact.restriction is not None:
            # Set only when there is one: the route leaves an unset field out (``response_model_exclude_unset``).
            body["restriction"] = fact.restriction
        if fact.key_refused:
            body["key_refused"] = True
        if fact.no_section:
            body["without_section"] = [{"category": category, "folder": folder} for category, folder in fact.no_section]
        return cls.model_validate(body)


class LatestError(ContractModel):
    """The latest failed run (the contract's ``LatestError``).

    Attributes:
        at: When it started, epoch seconds.
        run_uid: Its uid.
        command: A maintenance run's command; ``None`` for a pipeline run.
        dry_run: Whether it only previewed.
        step: The step that failed, by its code.
        code: The failure's code.
    """

    at: float
    run_uid: str
    command: str | None
    dry_run: bool
    step: str | None
    code: str | None


class CodeErrors(ContractModel):
    """``readErrors``' answer (the contract's ``CodeErrors``).

    Attributes:
        total: How many runs failed over the last seven days.
        out_of: How many ran over the same days.
        latest: The latest failed one; ``None`` when none failed.
    """

    total: int
    out_of: int
    latest: LatestError | None

    @classmethod
    def from_errors(cls, errors: Errors) -> CodeErrors:
        """The wire's shape of the week's tally.

        Args:
            errors: The tally.

        Returns:
            The body.
        """
        latest = errors.latest
        return cls(
            total=errors.total,
            out_of=errors.out_of,
            latest=None
            if latest is None
            else LatestError(
                at=latest.at,
                run_uid=latest.run_uid,
                command=latest.command,
                dry_run=latest.dry_run,
                step=latest.step,
                code=latest.code,
            ),
        )
