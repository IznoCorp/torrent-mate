"""What ingesting one torrent did — the outcome of :func:`~personalscraper.ingest.ingest.ingest_one`.

The batch ``run_ingest`` loops over the kernel and keeps its report; a tunnel
(K4b) reads the outcome of its own release's ingest to decide its next rung:
transferred (with the destination it now lives at), deferred (with the transient
cause that keeps it waiting) or skipped.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path


class OutcomeKind(StrEnum):
    """The kinds of outcome ingesting one torrent has.

    Attributes:
        TRANSFERRED: Copied or moved into the ingest directory.
        DEFERRED: Left for later on a cause that can clear on its own.
        SKIPPED: Not ingested this time and not waiting on a transient cause —
            already ingested or present, or left alone by the triage.
        FAILED: The transfer itself failed.
    """

    TRANSFERRED = "transferred"
    DEFERRED = "deferred"
    SKIPPED = "skipped"
    FAILED = "failed"


class DeferralReason(StrEnum):
    """The transient causes that defer a torrent's ingest.

    The values are the skip-event ``details.reason`` strings ingest emits and the
    watcher's deferral classifier (``ingest/deferral.py``) returns, so a tunnel's
    arrival rung and the watcher read the same three causes.

    Attributes:
        RATIO_BELOW_THRESHOLD: The live ratio is under ``ingest.min_ratio``.
        CONTENT_MISSING: The content path is absent and no staging copy exists.
        INSUFFICIENT_SPACE: The ingest disk lacks room for the content.
    """

    RATIO_BELOW_THRESHOLD = "ratio_below_threshold"
    CONTENT_MISSING = "content_missing"
    INSUFFICIENT_SPACE = "insufficient_space"


@dataclass(frozen=True)
class IngestOutcome:
    """What ingesting one torrent did.

    Attributes:
        kind: The outcome's kind.
        reason: The skip reason (the event's ``details.reason``), the
            :class:`DeferralReason` of a deferral, or the failure's error;
            ``None`` for a transfer.
        dest: Where the content now lives in the staging area — the transfer's
            destination, or the copy found already present; ``None`` otherwise.
        action: ``"copied"`` or ``"moved"`` for a transfer; ``None`` otherwise.
        details: What a deferral waits on — ``ratio`` and ``min_ratio`` for a
            ratio deferral, the absent ``path`` for missing content,
            ``size_bytes`` and ``min_free_gb`` for a lack of space; ``None``
            for every other outcome.
    """

    kind: OutcomeKind
    reason: str | None = None
    dest: Path | None = None
    action: str | None = None
    # A mapping is not hashable: kept out of the frozen dataclass's hash.
    details: Mapping[str, object] | None = field(default=None, hash=False)
