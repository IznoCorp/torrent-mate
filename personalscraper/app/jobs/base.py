"""What the job bodies share: their result, their boundary, and the caller's bus."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from personalscraper.core.event_bus import Event, EventBus
from personalscraper.core.run_history_port import RunErrorCode

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings
    from personalscraper.core.app_context import AppContext


@dataclass(frozen=True)
class JobResult:
    """How one job ended.

    Attributes:
        code: The exit code the command raises; ``0`` on success.
        counts: The job's figures, as its run row records them; empty when it states none.
        incomplete: The job ended without failing and without doing all it was asked (a scan that left
            a disk unread): its run closes ``incomplete``, never ``error``.
        error_code: Why it failed, as a code the interface words; ``None`` when the job says only its
            exit code.
        error_params: The facts that code's words name.
        error: The technical lines of the failure (the anomalies found, in the log's English), kept
            beside the code as a detail; ``None`` when the job states none.
        warned: A check ran to its end and found something: its run closes ``warned``, never ``error``.
            ``error_code``, ``error_params`` and ``error`` then say what; a check sets them on a run that
            found nothing too, to word its result.
    """

    code: int
    counts: dict[str, int] = field(default_factory=dict)
    incomplete: bool = False
    error_code: RunErrorCode | None = None
    error_params: Mapping[str, str | int] = field(default_factory=dict)
    error: str | None = None
    warned: bool = False


class JobBoundary(Protocol):
    """Opens the per-invocation context of a job (the CLI's ``per_step_boundary``)."""

    def __call__(
        self, config: Config, settings: Settings, *, build_torrent_client: bool = False
    ) -> AbstractContextManager[AppContext]:
        """Build and bind the context for one invocation.

        Args:
            config: Loaded configuration.
            settings: Loaded settings.
            build_torrent_client: Whether to connect the torrent client.

        Returns:
            A context manager yielding the invocation's context.
        """
        ...


def repeat_events(source: object, target: EventBus) -> None:
    """Have *target* hear what a job's own bus carries.

    Args:
        source: The job's bus; anything else (a context that holds none) repeats nothing.
        target: The caller's bus. The job's own bus is never subscribed to itself.
    """
    if isinstance(source, EventBus) and source is not target:
        source.subscribe(Event, target.emit)


@contextmanager
def job_boundary(
    step_boundary: JobBoundary | None,
    config: Config,
    settings: Settings,
    *,
    event_bus: EventBus,
    build_torrent_client: bool,
) -> Iterator[AppContext]:
    """Open a job's context and repeat its events on the caller's bus.

    Args:
        step_boundary: The boundary to open; ``None`` opens ``per_step_boundary``.
        config: Loaded configuration.
        settings: Loaded settings.
        event_bus: The caller's bus.
        build_torrent_client: Whether to connect the torrent client.

    Yields:
        The job's context.
    """
    if step_boundary is None:
        from personalscraper.cli_helpers import per_step_boundary  # noqa: PLC0415 — loads only when a job runs

        step_boundary = per_step_boundary
    with step_boundary(config, settings, build_torrent_client=build_torrent_client) as app_context:
        repeat_events(getattr(app_context, "event_bus", None), event_bus)
        yield app_context
