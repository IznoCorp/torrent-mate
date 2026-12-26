"""Why the reprise refuses to start: a closed set of codes, worded by the CLI."""

from __future__ import annotations

from enum import StrEnum


class Refusal(StrEnum):
    """What stops the reprise before it reads a line."""

    WRONG_ENVIRONMENT = "wrong_environment"
    PIPELINE_RUNNING = "pipeline_running"
    V0_ONLINE = "v0_online"
    PM2_UNREADABLE = "pm2_unreadable"
    SUPERVISOR_RUNNING = "supervisor_running"
    WORKER_RUNNING = "worker_running"
    NO_OWNER = "no_owner"
    SEVERAL_OWNERS = "several_owners"
    INDEX_EMPTY = "index_empty"
    INDEX_NOT_LINKED = "index_not_linked"
    SOURCE_MISSING = "source_missing"
    SOURCE_UNREADABLE = "source_unreadable"
    SOURCE_SCHEMA = "source_schema"
    SOURCE_MOVED = "source_moved"
    NOT_SET_ASIDE = "not_set_aside"


class RepriseRefused(Exception):
    """The reprise does not start.

    Attributes:
        code: Why.
        params: The values of the sentence that says it.
    """

    def __init__(self, code: Refusal, **params: str | int) -> None:
        """Name the refusal and its values.

        Args:
            code: Why.
            **params: The values of the sentence that says it.
        """
        super().__init__(code.value, params)
        self.code = code
        self.params = params
