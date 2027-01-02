"""The processes' push wiring: the channel the setting names, and the relay on the process's bus.

The processes with services (the supervisor, v1) build their relay with them (``app/composition.py``). Every
other one attaches one to its own bus with :func:`attach_push_relay`: the one-shot commands through
``per_step_boundary``, the run, the sweep and the supervisor's workers, the watcher, the web daemon, the index and
trailers commands. A bus carries one relay, the last one subscribed to it. Nothing is opened before an event is
relayed: ``app.db``, ``acquire.db`` and the FCM service account are read
at the first push. Every relay shares the environment's :class:`~.push_memory.PushMemory`.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from functools import partial
from typing import TYPE_CHECKING

from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.notifications.arrivals import PlexWord, plex_word_in
from personalscraper.app.notifications.askers import askers_of, better_copy_of
from personalscraper.app.notifications.push_events import (
    AppStoreAccounts,
    AppStoreNotices,
    AppStoreSwitches,
    PushRelay,
)
from personalscraper.app.notifications.push_memory import HEALTH_FINDING, job_failed_entry, push_memory_of
from personalscraper.app.notifications.quiet_nights import MorningPush, QuietChannel, StandingProofs
from personalscraper.app.notifications.titles import disk_id, disk_name, medium_title, shown_title
from personalscraper.app.store.store import build_app_store
from personalscraper.core.closing import close_each
from personalscraper.core.event_bus import EventBus
from personalscraper.logger import get_logger
from personalscraper.push.dispatch import PushChannel, UnconfiguredPush, build_push_channel
from personalscraper.subscribers.redis_stream import build_redis_publisher

if TYPE_CHECKING:
    from personalscraper.acquire._reswitch import ReplacedDownload
    from personalscraper.acquire.detect import DetectAction
    from personalscraper.acquire.domain import TrackerHealthRow
    from personalscraper.api.notify.fcm import PushMessage
    from personalscraper.api.torrent._contracts import TorrentLister
    from personalscraper.app.notifications.push_memory import PushMemory
    from personalscraper.app.notifications.to_handle import WaitingItem
    from personalscraper.app.store.store import AppStore
    from personalscraper.app.trackers.corrected import CorrectedMediaRead
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings
    from personalscraper.push.dispatch import DispatchReport

__all__ = [
    "AttachedRelay",
    "attach_push_relay",
    "build_morning_push",
    "build_push_relay",
    "notices_bus",
    "push_channel_of",
    "push_follows_ended",
    "push_health_finding",
    "push_replaced",
    "push_job_failed",
    "rearm_health_finding",
    "rearm_job_failed",
]

log = get_logger("app.notifications.wiring")


class _LazyPush:
    """The FCM channel, built at its first send: ``app.db`` and the service account are not read before."""

    def __init__(self, store: AppStore, service_account_file: str) -> None:
        """Hold what the channel is built from.

        Args:
            store: The environment's ``app.db``, whose subscriptions are sent to.
            service_account_file: The ``FCM_SERVICE_ACCOUNT_FILE`` setting.
        """
        self._store = store
        self._service_account_file = service_account_file
        self._channel: PushChannel | None = None

    def notify_account(self, account_id: str, message: PushMessage) -> DispatchReport:
        """Send one message to every live device of an account, through :func:`build_push_channel`.

        Args:
            account_id: The account.
            message: The message.

        Returns:
            The channel's report.
        """
        if self._channel is None:
            self._channel = build_push_channel(self._store.push, self._service_account_file)
        return self._channel.notify_account(account_id, message)


def push_channel_of(store: AppStore, service_account_file: str, memory: PushMemory) -> PushChannel:
    """Give a process its push channel from the setting.

    Args:
        store: The environment's ``app.db``.
        service_account_file: The ``FCM_SERVICE_ACCOUNT_FILE`` setting; empty means no FCM.
        memory: The environment's push memory, where what waits for the morning is kept.

    Returns:
        :class:`UnconfiguredPush` without the setting; else the FCM channel, built at its first send, which holds
        at night what is not urgent.
    """
    if not service_account_file:
        return UnconfiguredPush()
    return QuietChannel(
        _LazyPush(store, service_account_file), lambda account_id: len(store.push.live_for(account_id)), memory
    )


def build_morning_push(
    config: Config,
    store: AppStore,
    channel: PushChannel,
    *,
    waiting: Callable[[], Sequence[WaitingItem]] | None = None,
    bus: EventBus | None = None,
) -> MorningPush:
    """Build what tells at 8:30 what waited through the night.

    Args:
        config: The typed configuration.
        store: The environment's ``app.db``.
        channel: The process's push channel.
        waiting: Reads the cards of « À traiter » that wait for a person; ``None`` where none is read.
        bus: Where a notice kept is published; ``None`` publishes nothing.

    Returns:
        It; nothing is read until its first look.
    """
    memory = push_memory_of(config)

    def tracker_of(tracker: str) -> TrackerHealthRow | None:
        """Read a tracker's health, from a store of this call's own, closed here.

        Args:
            tracker: Its name.

        Returns:
            Its row, ``None`` when it has none.
        """
        with closing(build_acquire_store(config.acquire)) as acquire:
            return acquire.tracker_health.get(tracker)

    return MorningPush(
        channel,
        accounts=AppStoreAccounts(store),
        switches=AppStoreSwitches(store),
        memory=memory,
        notices=AppStoreNotices(store, bus=bus),
        still_true=StandingProofs(
            memory,
            waiting=waiting,
            tracker_of=tracker_of,
            journey_word=lambda journey: plex_word_in(store, journey, ()) is not PlexWord.GONE,
        ),
    )


def _corrected_of(config: Config, store: AppStore) -> CorrectedMediaRead:
    """Give the read of the torrents that hold another medium than asked; ``app.db`` is opened here, at a push.

    Args:
        config: The typed configuration; it names the staging, whose folders' sheets are read.
        store: The environment's ``app.db``.

    Returns:
        The read.
    """
    from personalscraper.app.trackers.corrected import CorrectedMediaRead  # noqa: PLC0415 — loaded at a push
    from personalscraper.app.tunnels.plex import (  # noqa: PLC0415 — idem: every command imports this module
        held_key,
        identification_under,
    )

    return CorrectedMediaRead(store.tunnels, held_key, identification_under(config.paths.staging_dir))


def build_push_relay(
    config: Config,
    store: AppStore,
    channel: PushChannel,
    *,
    torrent_client: TorrentLister | None = None,
    bus: EventBus | None = None,
) -> PushRelay:
    """Build the relay over the environment's accounts, naming media from its ``acquire.db``, disks from its index.

    Args:
        config: The typed configuration; ``config.acquire`` names ``acquire.db``.
        store: The environment's ``app.db``: the accounts and their switches.
        channel: The push channel.
        torrent_client: The process's torrent client, which names a torrent ``acquire.db`` says nothing of;
            ``None`` in a process that holds none.
        bus: Where a notice kept is published; ``None`` publishes nothing.

    Returns:
        The relay, not yet subscribed.
    """
    from personalscraper.app.library.one_title import titles_of  # noqa: PLC0415 — every command imports this module

    titles = titles_of(config)
    return PushRelay(
        AppStoreAccounts(store),
        AppStoreSwitches(store),
        channel,
        title_of=partial(
            medium_title,
            lambda: build_acquire_store(config.acquire),
            torrent_client=torrent_client,
            corrected=partial(_corrected_of, config, store),
            titles=titles,
        ),
        memory=push_memory_of(config),
        disk_name_of=partial(disk_name, config),
        disk_id_of=partial(disk_id, config),
        notices=AppStoreNotices(store, bus=bus),
        asked_by=partial(askers_of, lambda: build_acquire_store(config.acquire)),
        better_copy_of=partial(better_copy_of, lambda: build_acquire_store(config.acquire), store),
        shown_title=partial(shown_title, titles),
        plex_word=partial(plex_word_in, store),
    )


class AttachedRelay:
    """A process's relay and the ``app.db`` it holds, closed together."""

    def __init__(self, close: Callable[[], None] | None) -> None:
        """Hold the teardown.

        Args:
            close: Drains and releases the relay; ``None`` when none could be attached.
        """
        self._close = close

    def close(self) -> None:
        """Wait for the pushes already asked, stop listening and close ``app.db``; never raises."""
        close, self._close = self._close, None
        if close is None:
            return
        try:
            close()
        except Exception:  # the process's own work is done: a teardown fault costs nothing but its log
            log.warning("push_relay_close_failed", exc_info=True)


def attach_push_relay(
    config: Config, settings: Settings, event_bus: EventBus, *, torrent_client: TorrentLister | None = None
) -> AttachedRelay:
    """Push what a process's bus carries, until the handle is closed.

    Fail-soft: a relay that cannot be built is logged, and the process runs on without pushes.

    Args:
        config: The typed configuration.
        settings: The env-var settings; ``fcm_service_account_file`` names the push's service account.
        event_bus: The process's bus.
        torrent_client: The process's torrent client, if it holds one.

    Returns:
        The handle to close once the process's work is done.
    """
    try:
        store = build_app_store(config)
        channel = push_channel_of(store, settings.fcm_service_account_file, push_memory_of(config))
        relay = build_push_relay(config, store, channel, torrent_client=torrent_client, bus=event_bus)
        relay.subscribe(event_bus)
    except Exception:
        log.warning("push_relay_not_attached", exc_info=True)
        return AttachedRelay(None)

    def close() -> None:
        """Drain the relay, then close its store."""
        close_each(relay.close, store.close)

    return AttachedRelay(close)


@contextmanager
def notices_bus(config: Config, origin: str) -> Iterator[EventBus]:
    """Give a writer of notices that no process's bus serves one the live feed carries, for as long as it writes.

    What is emitted on it reaches the open screens as every other event does. Fail-soft: with no stream to reach, the
    notice is written all the same.

    Args:
        config: The typed configuration; its ``web`` section names the stream.
        origin: The role of the process, as the stream's entries carry it.

    Yields:
        The bus; what it carried is sent before this returns, or given up after the publisher's own deadline.
    """
    bus = EventBus()
    publisher = build_redis_publisher(bus, config.web, origin=origin)
    try:
        yield bus
    finally:
        if publisher is not None:
            publisher.close()


def push_health_finding(
    config: Config,
    settings: Settings,
    code: str,
    params: Mapping[str, str | float],
    standing: Collection[str] = (),
) -> None:
    """Push what the health check found, and wait for the sends; the check has no event to emit.

    Fail-soft: a push that cannot be made is logged, and never changes the check's outcome.

    Args:
        config: The typed configuration.
        settings: The env-var settings; ``fcm_service_account_file`` names the push's service account.
        code: ``system.service_down`` or one of its variants.
        params: The code's parameters.
        standing: The facts of the whole pass.
    """
    try:
        store = build_app_store(config)
        try:
            channel = push_channel_of(store, settings.fcm_service_account_file, push_memory_of(config))
            with notices_bus(config, "worker") as bus:
                relay = build_push_relay(config, store, channel, bus=bus)
                relay.push_health_finding(code, params, standing)
                relay.close()
        finally:
            store.close()
    except Exception:  # the check's own outcome stands: alerting never crashes it
        log.warning("push_health_finding_failed", code=code, exc_info=True)


def push_job_failed(config: Config, settings: Settings, job: str, *, client_down: bool = False) -> None:
    """Push that a scheduled job failed, and wait for the sends; a job that dies has no event to emit.

    Fail-soft: a push that cannot be made is logged, and never changes the job's outcome.

    Args:
        config: The typed configuration.
        settings: The env-var settings; ``fcm_service_account_file`` names the push's service account.
        job: The job's id, as the schedulers name it.
        client_down: Whether it failed because the torrent client did not answer.
    """
    try:
        store = build_app_store(config)
        try:
            channel = push_channel_of(store, settings.fcm_service_account_file, push_memory_of(config))
            with notices_bus(config, "worker") as bus:
                relay = build_push_relay(config, store, channel, bus=bus)
                relay.push_job_failed(job, config.torrent.active if client_down else "")
                relay.close()
        finally:
            store.close()
    except Exception:  # the job's own outcome stands: alerting never crashes its worker
        log.warning("push_job_failed_failed", job=job, exc_info=True)


def push_follows_ended(config: Config, settings: Settings, run_uid: str, follows: Sequence[DetectAction]) -> None:
    """Push the follows a detection ended, one notice an account, and wait for the sends.

    A push alone: it leaves no notice, and an open list of follows heard of each by its ``SeriesUnfollowed``.

    Fail-soft: a push that cannot be made is logged, and never changes the detection's outcome.

    Args:
        config: The typed configuration.
        settings: The env-var settings; ``fcm_service_account_file`` names the push's service account.
        run_uid: The detection's run, which names them.
        follows: The decisions that ended a follow.
    """
    try:
        store = build_app_store(config)
        try:
            channel = push_channel_of(store, settings.fcm_service_account_file, push_memory_of(config))
            relay = build_push_relay(config, store, channel)
            relay.push_follows_ended(run_uid, follows)
            relay.close()
        finally:
            store.close()
    except Exception:  # the detection's own outcome stands: its run still names them
        log.warning("push_follows_ended_failed", run_uid=run_uid, exc_info=True)


def push_replaced(config: Config, settings: Settings, replaced: Sequence[ReplacedDownload]) -> None:
    """Tell who follows each title of a dead download switched, and wait for the sends.

    Fail-soft: a notice that cannot be made is logged, and never changes the grab's outcome.

    Args:
        config: The typed configuration.
        settings: The env-var settings; ``fcm_service_account_file`` names the push's service account.
        replaced: The switches; none opens nothing.
    """
    if not replaced:
        return
    try:
        store = build_app_store(config)
        try:
            channel = push_channel_of(store, settings.fcm_service_account_file, push_memory_of(config))
            with notices_bus(config, "worker") as bus:
                relay = build_push_relay(config, store, channel, bus=bus)
                relay.push_replaced(replaced)
                relay.close()
        finally:
            store.close()
    except Exception:  # the grab's own outcome stands: its run still names them
        log.warning("push_replaced_failed", exc_info=True)


def rearm_job_failed(config: Config, job: str) -> None:
    """Let a job's next failure be pushed; a pass of it that succeeded calls it.

    Fail-soft, as the push itself.

    Args:
        config: The typed configuration.
        job: The job's id.
    """
    try:
        push_memory_of(config).forget(job_failed_entry(job))
    except Exception:
        log.warning("rearm_job_failed_failed", job=job, exc_info=True)


def rearm_health_finding(config: Config) -> None:
    """Let the health check's next finding be pushed, the one already pushed included; a healthy pass calls it.

    Fail-soft, as the push itself.

    Args:
        config: The typed configuration.
    """
    try:
        memory = push_memory_of(config)
        memory.forget(HEALTH_FINDING)
        memory.forget_disks_back(())
    except Exception:  # the check's own outcome stands
        log.warning("health_finding_not_rearmed", exc_info=True)
