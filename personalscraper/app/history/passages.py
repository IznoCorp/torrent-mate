"""A tunnel's passage in the history (K8 DESIGN § 2.3, O-4): one line per medium processed.

With the tunnels on no pipeline run is recorded, so each tunnel request that climbed a rung writes one
``pipeline_run`` row once it is settled: its steps from the tunnel's stays, its title, and the rung it
stopped on when it stayed blocked. The row is inserted already ended, never ``running``.

Which stays are a request's is told by a mark its worker leaves before it climbs: how many stays the
tunnel had then. Kept across a pause or an interrupted worker, so the request's one line holds all of
its executions. A request that only went back into a wait (a Plex re-check) added none: it writes a line
only when it ends that wait blocked. The mark is removed once the line is written, so a refused write, a
request given up from outside the supervisor, or one the supervisor stopped before recording, is recorded
at a later tick.
"""

from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Final

from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.model import RequestState, RunRequest, Settlement
from personalscraper.app.tunnels.model import (
    BlockDetails,
    BlockReason,
    RungEntry,
    RungState,
    Tunnel,
    TunnelId,
)
from personalscraper.logger import get_logger
from personalscraper.pipeline_history import PipelineRunWriter

if TYPE_CHECKING:
    from personalscraper.app.store.store import AppStore
    from personalscraper.conf.models.config import Config

log = get_logger("app.history.passages")

#: The ``pipeline_run`` command a passage is recorded under.
TUNNEL_COMMAND: Final = "tunnel"

#: Where the marks of the requests not recorded yet are, under the data directory.
_MARKS_DIR: Final = "passage_marks"

#: The error of a block ``killPipeline`` asked: the rung was stopped, it did not fail.
_KILLED_ERROR: Final = "killed"


def mark_passage_start(data_dir: Path, uid: RunUid, stays: int) -> None:
    """Remember how many stays the tunnel had before *uid* climbed; the first execution's count stands.

    A mark that cannot be written is logged: that request gets no line, and runs all the same.

    Args:
        data_dir: The pipeline data directory.
        uid: The request about to climb.
        stays: How many stays its tunnel holds.
    """
    mark = data_dir / _MARKS_DIR / uid
    try:
        mark.parent.mkdir(parents=True, exist_ok=True)
        with mark.open("x") as handle:
            handle.write(str(stays))
    except FileExistsError:
        return
    except OSError:
        log.warning("app.history.passage_unmarked", uid=uid, exc_info=True)


def record_passage(config: Config, store: AppStore, request: RunRequest) -> None:
    """Write the line of a settled tunnel request, if one is owed; its mark is removed with it.

    Nothing is written while the tunnels are off. Fail-soft: the supervisor's tick goes on whatever
    the line costs, and a line refused stays owed.

    Args:
        config: Loaded configuration.
        store: The environment's ``app.db``.
        request: The settled tunnel request.
    """
    mark = config.paths.data_dir / _MARKS_DIR / request.uid
    try:
        if not mark.exists():
            return
        try:
            before = int(mark.read_text())
        except ValueError:
            # A torn mark says nothing of what was climbed: removed, so it is logged once.
            mark.unlink()
            log.warning("app.history.passage_mark_torn", uid=request.uid)
            return
        if not config.pipeline.tunnels.enabled or _write(config, store, request, before):
            mark.unlink()
    except Exception:  # the history is a record of the run, never a condition of it
        log.warning("app.history.passage_failed", uid=request.uid, exc_info=True)


def record_left_passages(config: Config, store: AppStore) -> None:
    """Record the settled requests whose line is not written yet.

    Args:
        config: Loaded configuration.
        store: The environment's ``app.db``.
    """
    marks = config.paths.data_dir / _MARKS_DIR
    if not marks.is_dir():
        return
    for mark in marks.iterdir():
        request = store.runs.get(RunUid(mark.name))
        if request is not None and request.state is RequestState.SETTLED:
            record_passage(config, store, request)


def _write(config: Config, store: AppStore, request: RunRequest, before: int) -> bool:
    """Write the row of the stays *request* climbed.

    Args:
        config: Loaded configuration.
        store: The environment's ``app.db``.
        request: The settled request.
        before: How many stays the tunnel had before it climbed.

    Returns:
        ``False`` when the line was refused and is still owed; ``True`` once written, or when none is.
    """
    db_path = config.indexer.db_path
    tunnel = store.tunnels.get(TunnelId(request.tunnel_job.tunnel_id))
    if db_path is None or tunnel is None or request.settled_at is None:
        return True
    stays = _stays_of(tunnel, before, request.admitted_at, request.settled_at)
    if not stays:
        return True
    # A rung entered twice (an interrupted worker) is one step: from its first entry to its last exit.
    by_rung: dict[str, list[RungEntry]] = {}
    for stay in stays:
        by_rung.setdefault(stay.rung.value, []).append(stay)
    steps: list[dict[str, object]] = []
    error: str | None = None
    for name, entries in by_rung.items():
        last = entries[-1]
        step: dict[str, object] = {
            "name": name,
            "started_at": entries[0].entered_at,
            "ended_at": request.settled_at if last.left_at is None else last.left_at,
            # No reason code is a tunnel's: an empty list says none, not that they were lost.
            "reason_codes": [],
        }
        if last.state is RungState.DONE:
            step.update(status="success", success_count=1)
        elif last.state is RungState.BLOCKED:
            reason, details = _block_of(tunnel, last)
            failed = reason is BlockReason.STEP_ERROR and details.get("error") != _KILLED_ERROR
            if failed:
                error = str(details.get("error"))
            step.update(status="error" if failed else "blocked", counts={"blocked": 1})
        else:
            step.update(status="unfinished")
        steps.append(step)
    # Closed on its way (its release gone, or supplanted), its medium never filed: cut short, never a
    # success. A closure after the request settled is not this passage's.
    cut_short = tunnel.closed_at is not None and tunnel.closed_at <= request.settled_at
    return PipelineRunWriter(Path(db_path)).insert_settled(
        request.uid,
        trigger=request.trigger.value,
        started_at=float(stays[0].entered_at),
        ended_at=max(float(request.settled_at if stay.left_at is None else stay.left_at) for stay in stays),
        outcome="killed" if cut_short else _outcome(request.settlement, steps),
        steps=steps,
        command=TUNNEL_COMMAND,
        options_json=json.dumps({"subject": _title(config, tunnel)}, ensure_ascii=False),
        error=error,
    )


def _stays_of(tunnel: Tunnel, before: int, admitted_at: float | None, settled_at: float) -> list[RungEntry]:
    """The stays a request's line holds: those it added, else the wait it ended blocked.

    Bounded by the request's own times: a line written late takes nothing of a later request.

    Args:
        tunnel: The tunnel.
        before: How many stays it had before the request climbed.
        admitted_at: When the request was last admitted; ``None`` for one given up while queued.
        settled_at: When it ended.

    Returns:
        The stays; none when the request owes no line.
    """
    added = [stay for stay in tunnel.rungs[before:] if stay.entered_at <= settled_at]
    if added or before == 0 or admitted_at is None:
        return added
    # A Plex re-check goes back into the open stay, and a block, a kill or a failure ends it in place.
    wait = tunnel.rungs[before - 1]
    if wait.state is RungState.BLOCKED and wait.left_at is not None and int(admitted_at) <= wait.left_at <= settled_at:
        return [wait]
    return []


def _block_of(tunnel: Tunnel, stay: RungEntry) -> tuple[BlockReason | None, BlockDetails]:
    """The block a blocked stay ended on, standing or lifted since.

    Args:
        tunnel: The tunnel.
        stay: The blocked stay.

    Returns:
        Its reason and what it named; ``(None, {})`` when the tunnel keeps no trace of it.
    """
    if tunnel.block_reason is not None and tunnel.blocked_since == stay.left_at:
        return tunnel.block_reason, tunnel.block_details
    for lifted in reversed(tunnel.blocks):
        if lifted.rung is stay.rung and lifted.blocked_at == stay.left_at:
            return lifted.reason, lifted.details
    return None, {}


def _outcome(settlement: Settlement | None, steps: list[dict[str, object]]) -> str:
    """How the passage ended: as a run does, a block that is no failure leaving it a success.

    Args:
        settlement: How the request ended.
        steps: Its steps.

    Returns:
        ``killed``, ``error`` or ``success``.
    """
    if settlement is Settlement.KILLED:
        return "killed"
    if settlement is Settlement.ERROR or any(step["status"] == "error" for step in steps):
        return "error"
    return "success" if settlement is Settlement.SUCCESS else "killed"


def _title(config: Config, tunnel: Tunnel) -> str:
    """The medium's title: its follow's, else its folder's once identified, else its release's name.

    Args:
        config: Loaded configuration (``acquire.db`` holds the follows).
        tunnel: The tunnel.

    Returns:
        The title; the tunnel's id when nothing names the medium.
    """
    followed = tunnel.followed_id
    if followed is not None:
        from personalscraper.acquire.store import build_acquire_store  # noqa: PLC0415 — the acquisition tree loads here

        try:
            with closing(build_acquire_store(config.acquire)) as acquire:
                follow = acquire.follow.get(followed)
        except Exception:  # the line is written all the same, titled by what the tunnel holds
            log.warning("app.history.passage_title_unread", tunnel_id=tunnel.id, exc_info=True)
        else:
            if follow is not None:
                return follow.title
    path = tunnel.filed_path or tunnel.staging_path
    folder = PurePosixPath(path).name if path else None
    identified = folder if tunnel.media_key is not None else None
    return identified or tunnel.release_name or folder or tunnel.id
