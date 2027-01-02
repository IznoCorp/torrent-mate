"""RWK's body: the contract's ``RatioKeeper``. What cannot be read is ``null``, never 0."""

from __future__ import annotations

from dataclasses import asdict
from typing import TYPE_CHECKING, Literal, cast

from personalscraper.http_v1.contract import ContractModel

if TYPE_CHECKING:
    from personalscraper.app.trackers.ratio_control import RatioPassState
    from personalscraper.app.trackers.ratio_keeper import RatioKeeper

RwkMode = Literal["off", "trial", "on"]
RwkTrackerName = Literal["c411", "v3x", "draupnirr"]
RwkRefusal = Literal[
    "freeleech_unstated",
    "not_free",
    "no_seeder",
    "too_many_seeders",
    "size_unknown",
    "too_large",
    "in_library",
    "followed",
    "in_client",
]
RwkNotTaken = Literal[
    "trial",
    "off",
    "tracker_off",
    "tracker_breached",
    "rules_unknown",
    "held_off",
    "batch_reached",
    "held_limit",
    "ceiling_reached",
    "floor_reached",
    "size_unknown",
    "client_unavailable",
    "no_folder",
    "folder_unavailable",
    "folder_outside_sandbox",
    "no_tag",
    "lock_busy",
    "freeleech_gone",
    "no_seeder",
    "too_many_seeders",
    "too_large",
    "in_library",
    "followed",
    "freeleech_unconfirmed",
    "in_client",
    "fetch_failed",
    "obligation_unwritten",
    "add_failed",
    "no_free_release",
    "library_unreadable",
    "interrupted",
]


class RwkTrackerSettingModel(ContractModel):
    """The contract's ``RwkTrackerSetting``."""

    name: RwkTrackerName
    enabled: bool
    batch: int
    taken_today: int | None


class RwkRefusedModel(ContractModel):
    """The contract's ``RwkRefused``."""

    reason: RwkRefusal
    count: int


class RwkPassTrackerModel(ContractModel):
    """The contract's ``RwkPassTracker``."""

    name: RwkTrackerName
    outcome: Literal["searched", "failed", "skipped"]
    reason: RwkNotTaken | None
    seen: int
    free: int
    refused: list[RwkRefusedModel]


class RwkCandidateModel(ContractModel):
    """The contract's ``RwkCandidate``."""

    id: str
    tracker: RwkTrackerName
    title: str
    size_bytes: int
    seeders: int
    points_per_gib_day: float | None
    points_source: Literal["published", "estimate", "none"]
    ranked_by: Literal["points", "seeders"]
    taken: bool
    not_taken: RwkNotTaken | None


class RatioPassModel(ContractModel):
    """The contract's ``RatioPass``."""

    run_uid: str
    mode: RwkMode
    by_hand: bool
    started_at: float
    ended_at: float | None
    stopped_reason: RwkNotTaken | None
    trackers: list[RwkPassTrackerModel]
    candidates: list[RwkCandidateModel]
    candidates_left_out: int


class RatioPassStateModel(ContractModel):
    """The contract's ``RatioPassState``."""

    pending_run_uid: str | None
    pending_candidate_id: str | None
    last: RatioPassModel | None

    @classmethod
    def from_state(cls, state: RatioPassState) -> RatioPassStateModel:
        """Map the reading.

        Args:
            state: The last pass and what is pending.

        Returns:
            The body.
        """
        return cls(
            pending_run_uid=state.pending_run_uid,
            pending_candidate_id=state.pending_candidate_id,
            last=None if state.last is None else RatioPassModel.model_validate(asdict(state.last)),
        )


class RatioRunQueuedModel(ContractModel):
    """The contract's ``RatioRunQueued``."""

    run_uid: str


class RatioKeeperModel(ContractModel):
    """The contract's ``RatioKeeper``: the room the ratio torrents take, and its bounds.

    Attributes:
        client_available: Whether the download client answered.
        client_off: Whether it is switched off, rather than silent.
        tag: The tag of this environment's ratio torrents, ``None`` when none is set.
        ceiling_bytes: The most every environment's may take together.
        used_bytes: What they take, ``None`` when it is not known.
        others_bytes: The part of it the other environments' take, ``None`` likewise.
        free_space_floor_bytes: The free space their disk must keep.
        free_space_bytes: Its free space now, ``None`` when no folder is set or it cannot be read.
        folder_set: Whether the arrival folder is set.
        mode: ``rwk.mode``.
        trackers: Each tracker's switch and batch, and what was taken from it in the last day.
        engine_running: Whether the engine that runs queued passes is up.
    """

    client_available: bool
    client_off: bool
    tag: str | None
    ceiling_bytes: int
    used_bytes: int | None
    others_bytes: int | None
    free_space_floor_bytes: int
    free_space_bytes: int | None
    folder_set: bool
    mode: RwkMode
    trackers: list[RwkTrackerSettingModel]
    engine_running: bool | None

    @classmethod
    def from_keeper(cls, keeper: RatioKeeper) -> RatioKeeperModel:
        """Map the reading.

        Args:
            keeper: The room and its bounds.

        Returns:
            The body.
        """
        return cls(
            client_available=keeper.client_available,
            client_off=keeper.client_off,
            tag=keeper.tag,
            ceiling_bytes=keeper.ceiling_bytes,
            used_bytes=keeper.used_bytes,
            others_bytes=keeper.others_bytes,
            free_space_floor_bytes=keeper.free_space_floor_bytes,
            free_space_bytes=keeper.free_space_bytes,
            folder_set=keeper.folder_set,
            mode=cast("RwkMode", keeper.mode),
            trackers=[RwkTrackerSettingModel.model_validate(asdict(one)) for one in keeper.trackers],
            engine_running=keeper.engine_running,
        )
