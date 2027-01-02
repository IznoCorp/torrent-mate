"""The push relay: the engine's events pushed to the accounts that receive them (K5 DESIGN § 2.7).

:class:`PushRelay` maps twelve events to their notification type, push code, parameters and link
(``contract/openapi.json`` ``NotificationType`` / ``PushCode``; the device's worker words them):

- ``SeedObligationSatisfied`` → ``obligation.met``;
- ``SeedObligationReleased`` → ``obligation.released``;
- ``SeedObligationBreached`` → ``obligation.breached``, its code naming why the seeding stopped;
- ``RatioAlertRaised`` → ``tracker.ratio_low``;
- ``TrackerDisabled`` → ``tracker.disabled``;
- ``CrossSeedSearched`` of a pair entering a failure → ``crossseed.failed``, its code naming the failure;
- ``CrossSeedRejected`` of a publication or a draft with an upload's failure → ``crossseed.failed``, once for
  each publication across the processes that share a :class:`~.push_memory.PushMemory`;
- ``StepErrored`` → ``system.run_failed``;
- a scheduled job that failed has no event: the worker hands it to :meth:`PushRelay.push_job_failed`, as
  ``system.run_failed.job`` (``.client_down`` when the torrent client did not answer it), pushed once until the job
  succeeds again;
- ``DiskFullWarning`` → ``system.disk_full`` (``.followed`` when it names a followed download, ``.unreadable`` when
  the free space could not be read), the disk's crossing remembered once a device took a push that read it;
- ``CircuitBreakerOpened`` → ``system.service_down``, once per breaker until ``CircuitBreakerClosed``, and at
  most once every six hours across the processes that share a :class:`~.push_memory.PushMemory`;
- obligations met, or released, in one pass → one push each, ``obligation.met.several`` and
  ``obligation.released.several``, which count them (:meth:`PushRelay._gather`);
- ``ItemDispatched`` of a filing that added media to the library → ``acquisition.arrived``, or a variant naming the
  episodes it brought (``.episode``, ``.episodes`` for a run of them, ``.episode_count`` for any others), once for
  each medium and its episodes per run (the event's correlation id: a pipeline run, a standalone step, a tunnel's
  rung) across the processes that share a :class:`~.push_memory.PushMemory`;
- a grab that switched a dead download hands it to :meth:`PushRelay.push_replaced` once the replacement is taken,
  as ``acquisition.arrived.replaced``, or ``.stopped`` while none is; kept as a notice;
- the follows a detection ended have no event of their own: the worker hands them to
  :meth:`PushRelay.push_follows_ended`, as ``acquisition.arrived.follows_ended``, or ``.follows_ended_more`` past
  the few it names, one push an account and a run;
- ``ServiceStateChanged`` to ``offline`` → ``system.supervisor_down`` for the supervisor, else
  ``system.service_down`` (``.key_refused`` for a dependency that refuses the key it is given), once until the
  component answers again. A component and the breaker of its name are
  one outage: whichever is pushed first silences the other.

An acquisition entering « À traiter » has no event either: :class:`~.to_handle.ToHandleWatch` hands what waits for a
person to :meth:`PushRelay.push_to_handle`, as ``acquisition.to_handle``, or ``.several`` for more than one, or
``.refused_<demand>`` for a request whose every release its profile or a cost limit refused.

The health check has no event: it hands what it found to :meth:`PushRelay.push_health_finding`, as
``system.service_down`` or one of its variants, pushed once until what is found changes or a healthy pass.

A push goes to every account that holds the type's right (``trackers.view``, ``acquisition.follow`` for an
arrival, or ``system.view`` for the ``system.*`` types), may sign in and has not switched the type off, in the
account's language. The sends run on a worker of the relay's own, so an emitter (a dispatch, a sweep) never waits
on FCM; ``close`` drains them. Nothing here raises into the emitter: a fault is logged. What it holds back is
logged too: ``push_relay.no_recipient`` (nobody holds the right with the switch on) and, for an arrival,
``push_relay.arrival_held`` with its reason (``nothing_new``, ``already_pushed``); a send is the channel's
``push.dispatched``.

A ``system.*`` push is also KEPT: each of its recipients gets an in-app notice of the push's code and
parameters (:class:`PushNotices`), written before the sends and whatever becomes of them, so what a phone
rang for can be read again in « Avis » once the warning's cause is gone. The other types have a screen of
their own that holds what they said (an obligation, an arrival, a tracker).

No push here knows the night: the channel holds what is not urgent from 22:00 to 8:30
(:mod:`.quiet_nights`), which each push serves with what says it is still true (``proof``) and, for one that counts
several, each thing as said alone (:class:`_Part`).
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from functools import partial
from itertools import pairwise
from threading import RLock, Timer
from typing import TYPE_CHECKING, Final, Protocol
from urllib.parse import quote
from weakref import WeakKeyDictionary, ref

from personalscraper.acquire.events import (
    CrossSeedRejected,
    CrossSeedSearched,
    RatioAlertRaised,
    SeedObligationBreached,
    SeedObligationReleased,
    SeedObligationSatisfied,
    TrackerDisabled,
)
from personalscraper.api.notify.fcm import PushMessage, tag_of, urgency_of
from personalscraper.app.accounts.events import OwnAccountMoved
from personalscraper.app.accounts.notice_repository import NOTICE_CAP_PER_ACCOUNT
from personalscraper.app.accounts.rights import Right
from personalscraper.app.library.identity import ref_key
from personalscraper.app.notifications.arrivals import WAIT_AT_MOST_S, Arrival, PlexWord, WaitingArrivals
from personalscraper.app.notifications.push_memory import (
    HEALTH_FINDING,
    UNTIL_REARMED_S,
    closed_entry,
    component_entry,
    disk_down_entry,
    job_failed_entry,
    waiting_entry,
)
from personalscraper.app.notifications.titles import filed_title
from personalscraper.app.notifications.types import NOTIFICATION_RIGHTS, NotificationType
from personalscraper.app.system.events import ServiceState, ServiceStateChanged
from personalscraper.core.circuit import CircuitBreakerClosed, CircuitBreakerOpened
from personalscraper.core.sqlite import volume_name
from personalscraper.dispatch.commit_record import journey_filed_for
from personalscraper.dispatch.events import ItemDispatched
from personalscraper.i18n import t
from personalscraper.indexer.events import DiskFullWarning
from personalscraper.logger import get_logger
from personalscraper.pipeline_events import StepErrored

if TYPE_CHECKING:
    from pathlib import Path

    from personalscraper.acquire._reswitch import ReplacedDownload
    from personalscraper.acquire.detect import DetectAction
    from personalscraper.acquire.domain import BreachCause
    from personalscraper.app.accounts.model import Account
    from personalscraper.app.notifications.askers import BetterCopy
    from personalscraper.app.notifications.push_memory import PushMemory
    from personalscraper.app.notifications.to_handle import WaitingItem
    from personalscraper.app.store.store import AppStore
    from personalscraper.core.event_bus import EventBus, SubscriptionToken
    from personalscraper.core.identity import MediaRef
    from personalscraper.i18n import Language
    from personalscraper.push.dispatch import PushChannel

__all__ = [
    "AppStoreAccounts",
    "AppStoreNotices",
    "AppStoreSwitches",
    "PushAccounts",
    "PushNotices",
    "PushRelay",
    "PushSwitches",
    "health_facts",
    "job_failed_entry",
]

log = get_logger("app.notifications.push_events")

#: The notification types, as the contract's ``NotificationType`` names them.
_MET: Final = "obligation.met"
_RELEASED: Final = "obligation.released"
_BREACHED: Final = "obligation.breached"
_RATIO_LOW: Final = "tracker.ratio_low"
_DISABLED: Final = "tracker.disabled"
_CROSSSEED_FAILED: Final = "crossseed.failed"
_RUN_FAILED: Final = "system.run_failed"
_JOB_FAILED: Final = "system.run_failed.job"
#: What a job's entry holds when its failure was told to the accounts that hear of no outage, and to them alone.
_TO_THE_UNAWARE: Final = "unaware"
_JOB_CLIENT_DOWN: Final = "system.run_failed.client_down"
_DISK_FULL: Final = "system.disk_full"
_DISK_FULL_FOLLOWED: Final = "system.disk_full.followed"
_DISK_UNREADABLE: Final = "system.disk_full.unreadable"
_SERVICE_DOWN: Final = "system.service_down"
_KEY_REFUSED: Final = "system.service_down.key_refused"
_SUPERVISOR_DOWN: Final = "system.supervisor_down"
#: One disk of those the health check finds not mounted (``.disks_unmounted``), said alone.
_DISK_UNMOUNTED: Final = "system.service_down.disk_unmounted"
_ARRIVED: Final = "acquisition.arrived"
_ARRIVED_EPISODE: Final = "acquisition.arrived.episode"
_ARRIVED_EPISODES: Final = "acquisition.arrived.episodes"
_ARRIVED_COUNT: Final = "acquisition.arrived.episode_count"
#: The same words for what is filed and that Plex was not seen to show, by the code of what it shows.
_FILED_CODES: Final = {
    _ARRIVED: "acquisition.arrived.filed",
    _ARRIVED_EPISODE: "acquisition.arrived.filed_episode",
    _ARRIVED_EPISODES: "acquisition.arrived.filed_episodes",
    _ARRIVED_COUNT: "acquisition.arrived.filed_episode_count",
}
#: A better copy of a held film, told to who asked for it: with its quality when it is above the former one's.
_BETTER: Final = "acquisition.arrived.better"
_BETTER_QUALITY: Final = "acquisition.arrived.better_quality"
_FOLLOWS_ENDED: Final = "acquisition.arrived.follows_ended"
#: A dead download switched for another release: with the release taken, or while none is taken yet.
_REPLACED: Final = "acquisition.arrived.replaced"
_STOPPED: Final = "acquisition.arrived.stopped"
#: How long a breaker's closing is remembered: past any morning that may tell of its opening.
_CLOSED_KEPT_S: Final = 60 * 24 * 3600
#: Where the card of the release taken instead lies: « En cours », whatever tab the device remembers.
_IN_PROGRESS_LINK: Final = "/acquisition?tab=now"
#: What a breaker's name adds to its service's id: ``c411-download``, ``tvdb-bootstrap``, ``trailers_youtube``.
_BREAKER_VARIANT: Final = re.compile(r"^trailers_|-(?:download|precheck|bootstrap)$")
#: The same, as what names every breaker a service may have.
_BREAKERS_OF_A_SERVICE: Final = ("{}", "trailers_{}", "{}-download", "{}-precheck", "{}-bootstrap")
_FOLLOWS_ENDED_MORE: Final = "acquisition.arrived.follows_ended_more"
_TO_HANDLE: Final = "acquisition.to_handle"
_TO_HANDLE_SEVERAL: Final = "acquisition.to_handle.several"
_TO_HANDLE_REFUSED: Final = "acquisition.to_handle.refused_"

#: The types whose pushes are kept as in-app notices, by prefix: what the machine says of itself.
_KEPT_PREFIX: Final = "system."

#: The reasons of a rejection that are a publication's own failure; a search's candidate never bears one.
_UPLOAD_FAILURES: Final = ("creation_failed", "publish_failed")

#: The component whose outage has its own type.
_SUPERVISOR: Final = "supervisor"

#: The variant of a satisfied obligation's code, by the arm that met it.
_MET_VARIANTS: Final = {"seedTime": "seed_time", "ratio": "ratio"}

#: The variant of a released obligation's code, by why it ended.
_RELEASED_VARIANTS: Final = {"removedHere": "removed_here", "goneFromClient": "gone_from_client"}

#: The variant of a broken obligation's code, by why its seeding stopped.
_BREACHED_VARIANTS: Final[Mapping[BreachCause, str]] = {
    "removedHere": "removed_here",
    "goneFromClient": "gone_from_client",
    "filesGone": "files_gone",
}

#: The prefix of a storage disk's breaker, before the uuid the index knows it by.
_DISK_BREAKER: Final = "disk:"

#: What words a parameter nothing names, in the recipient's language.
_UNNAMED: Final = {
    "title": "push_relay.unnamed_torrent",
    "service": "push_relay.unnamed_disk",
    "item": "push_relay.unnamed_download",
}

#: How many downloads that wait for room are named, the others counted.
_NAMED_WAITING: Final = 3

#: Where a tracker's push lands.
_TRACKERS_LINK: Final = "/trackers?list=trackers"

#: Where the obligations that ended together lie: the list of torrents.
_TORRENTS_LINK: Final = "/trackers?list=torrents"

#: How long after an obligation ended another may still belong to the same pass, in seconds: a sweep reads the disks
#: between two, and one asleep takes its time.
_GATHER_QUIET_S: Final = 30.0

#: Where a system push lands.
_SYSTEM_LINK: Final = "/system"
#: Where what Maintenance lists lands: what the filed media miss, and what Plex still shows.
_MAINTENANCE_LINK: Final = "/maintenance"
_LISTED_BY_MAINTENANCE: Final = ("system.service_down.media_owed", "system.service_down.plex_gone")
#: The rights any one of which opens a page a type's own right does not.
_PAGE_RIGHTS: Final[Mapping[str, tuple[Right, ...]]] = {
    "media": (Right.LIBRARY_READ,),
    "acquisition": (Right.ACQUISITION_REQUEST, Right.ACQUISITION_SEE_OTHERS),
}
#: Where a tap leads whose page its reader may not open: the application's own first page.
_FIRST_PAGE: Final = "/"

#: Where the follows lie, for an account that cannot open a run.
_FOLLOWS_LINK: Final = "/acquisition?tab=follows"

#: Where what waits for a person lands: « À traiter ».
_TO_HANDLE_LINK: Final = "/acquisition?tab=todo"

#: The kind a medium's sheet is addressed with (``?kind=``), by the family label its filing's event carries
#: (``DispatchSpec.bus_source``).
_KIND_OF_FAMILY: Final = {"dispatch.movie": "movie", "dispatch.tv": "show"}

#: Where an arrival lands when its event names no sheet: the library.
_LIBRARY_LINK: Final = "/media"

#: How many of the follows a detection ended its push names: one glance at a lock screen. One more is named too, never
#: « and 1 other ».
_NAMED_FOLLOWS: Final = 3

#: How long an arrival stays remembered. The entry is keyed by its run, which bounds the repeats; the lifetime
#: only lets the file forget runs long over (a run, a step, a tunnel's rung ends well within it).
_ARRIVAL_KEPT_S: Final = 2 * 24 * 3600

#: What the memory holds of an arrival being sent: found by another process, it may have left and may not.
_SENDING: Final = "sending"

#: How long a service pushed as down is not pushed again, whatever the process.
_REPEAT_AFTER_S: Final = 6 * 3600

#: How long a notice the account READ holds back the same warning, in seconds: a cause that lasts is said
#: again once a day, not at each pass that meets it.
NOTICE_REPEAT_AFTER_S: Final = 24 * 3600.0

#: The relay listening on each bus. A bus carries one, so an event emitted once is pushed once. Weak on both
#: sides: a relay nobody closed goes with its bus.
_LISTENING: Final[WeakKeyDictionary[EventBus, ref[PushRelay]]] = WeakKeyDictionary()


class PushAccounts(Protocol):
    """The accounts a type may reach."""

    def holding(self, right: Right) -> Sequence[Account]:
        """The accounts that hold *right* and may sign in."""
        ...


class PushSwitches(Protocol):
    """The accounts' push switches; :class:`~personalscraper.app.accounts.notice_repository.PreferenceRepository`."""

    def enabled(self, account_id: str, notification_type: str) -> bool:
        """Whether a push type reaches an account's devices."""
        ...


class AppStoreAccounts:
    """:class:`PushAccounts` over the environment's ``app.db``, opened at the first read."""

    def __init__(self, store: AppStore) -> None:
        """Hold the store without opening it.

        Args:
            store: The environment's ``app.db``.
        """
        self._store = store

    def holding(self, right: Right) -> list[Account]:
        """Return the accounts that hold *right*, read now.

        An account whose access was cut is left out: its devices are told nothing more.

        Args:
            right: The right.

        Returns:
            The accounts that may sign in and whose role is Admin or carries the right.
        """
        found: list[Account] = []
        for account in self._store.accounts.accounts():
            role = self._store.roles.role(account.role_id)
            if account.sign_in_allowed and role is not None and (role.is_admin or right in role.rights):
                found.append(account)
        return found


class AppStoreSwitches:
    """:class:`PushSwitches` over the environment's ``app.db``, opened at the first read."""

    def __init__(self, store: AppStore) -> None:
        """Hold the store without opening it.

        Args:
            store: The environment's ``app.db``.
        """
        self._store = store

    def enabled(self, account_id: str, notification_type: str) -> bool:
        """Whether a push type reaches an account's devices.

        Args:
            account_id: The account.
            notification_type: The type.

        Returns:
            The account's choice; ``True`` when it never made one.
        """
        return self._store.preferences.enabled(account_id, notification_type)


class PushNotices(Protocol):
    """Where a push is kept readable: the accounts' in-app notices."""

    def keep(self, account_id: str, code: str, params: Mapping[str, str]) -> None:
        """Keep one push for one account."""
        ...


class AppStoreNotices:
    """:class:`PushNotices` over the environment's ``app.db``, opened at the first write."""

    def __init__(self, store: AppStore, *, clock: Callable[[], float] = time.time, bus: EventBus | None = None) -> None:
        """Hold the store without opening it.

        Args:
            store: The environment's ``app.db``.
            clock: The epoch clock.
            bus: Where a notice kept is published (``OwnAccountMoved``); ``None`` publishes nothing.
        """
        self._store = store
        self._clock = clock
        self._bus = bus

    def keep(self, account_id: str, code: str, params: Mapping[str, str]) -> None:
        """Write the notice, unless the account already holds the same one unread, or read it lately.

        A warning repeated while its cause lasts (a disk still full at each health check, a job failing at
        each cadence whose push no device took) is one thing to read, not one line per pass. Read, it comes
        back :data:`NOTICE_REPEAT_AFTER_S` after it was written, not at the next pass: where no device takes
        the push nothing remembers it, and a line per pass pushed the account's other notices out of its
        newest :data:`NOTICE_CAP_PER_ACCOUNT`.

        Args:
            account_id: The account.
            code: The push's code.
            params: Its parameters, as text.
        """
        now = self._clock()
        held = self._store.notices.notices_of(account_id, limit=NOTICE_CAP_PER_ACCOUNT)
        if any(
            row.code == code
            and dict(row.params) == dict(params)
            and (row.read_at is None or now - row.created_at < NOTICE_REPEAT_AFTER_S)
            for row in held
        ):
            return
        self._store.notices.insert_notice(account_id, code, params, now=now)
        if self._bus is not None:
            self._bus.emit(OwnAccountMoved(account_ids=(account_id,)))


def _no_disk_name(uuid: str) -> None:
    """Name nothing, for a relay given no disk lookup.

    Args:
        uuid: Unused.
    """
    return None


def _no_title(info_hash: str, dispatched_path: str | None) -> None:
    """Name nothing, for a relay given no title lookup.

    Args:
        info_hash: Unused.
        dispatched_path: Unused.
    """
    return None


def _as_kept(media_ref: MediaRef | None, kind: str | None, fallback: str) -> str:
    """Keep the title the caller holds, for a relay given no library.

    Args:
        media_ref: Unused.
        kind: Unused.
        fallback: The title.

    Returns:
        It.
    """
    return fallback


def _episodes_said(episodes: Sequence[tuple[int, int]]) -> tuple[str, dict[str, str | float | None], str]:
    """Say the episodes one filing brought: the one, the first and the last of a run, else how many.

    Args:
        episodes: Them, each ``(season, episode)``, in order.

    Returns:
        The push code, its parameters beside the title, and what tells this arrival from another of the medium.
    """
    if not episodes:
        return _ARRIVED, {}, ""
    first = f"S{episodes[0][0]:02d}E{episodes[0][1]:02d}"
    if len(episodes) == 1:
        return _ARRIVED_EPISODE, {"episode": first}, f":{first}"
    last = f"E{episodes[-1][1]:02d}"
    if all(after == (season, episode + 1) for (season, episode), after in pairwise(episodes)):
        return _ARRIVED_EPISODES, {"first": first, "last": last}, f":{first}-{last}"
    return _ARRIVED_COUNT, {"count": len(episodes)}, f":{first}+{len(episodes)}"


def _better_said(better: BetterCopy) -> tuple[str, dict[str, str | float | None], str]:
    """Say the better copy a person asked for.

    Args:
        better: It.

    Returns:
        The push code, its parameters beside the title, and what tells this arrival from another of the medium.
    """
    if better.quality is None:
        return _BETTER, {}, ":better"
    return _BETTER_QUALITY, {"quality": better.quality}, f":better:{better.quality}"


def _sheet_of(media_ref: MediaRef, kind: str | None) -> str:
    """Address a medium's sheet.

    Args:
        media_ref: Its ids, at least one.
        kind: ``movie`` or ``show``; ``None`` when not known.

    Returns:
        The address in the application.
    """
    provider, provider_id = ref_key(media_ref)
    return f"/media/{provider.value}/{provider_id}" + (f"?kind={kind}" if kind else "")


def health_facts(code: str, params: Mapping[str, str | float]) -> list[str]:
    """The facts a finding of the health check tells, each known alone.

    Args:
        code: The finding's push code.
        params: Its parameters.

    Returns:
        One fact for each service or disk it names, never a count; the code alone when it names none.
    """
    for kind in ("service", "disk"):
        if kind in params:
            return [f"{kind}:{name}" for name in str(params[kind]).split(", ")]
    return [code]


def _service_of(breaker: str) -> str:
    """Name the service a breaker speaks of: a provider's downloads and its sign-in have a breaker of their own.

    Args:
        breaker: The breaker's name.

    Returns:
        The service's id.
    """
    return _BREAKER_VARIANT.sub("", breaker)


def _breakers_of(service: str) -> tuple[str, ...]:
    """Name every breaker a service may have.

    Args:
        service: Its id.

    Returns:
        The names, its own first.
    """
    return tuple(form.format(service) for form in _BREAKERS_OF_A_SERVICE)


def _breaker_entry(breaker: str) -> str:
    """Name the memory's entry of an open breaker: when the outage it is in was pushed.

    Args:
        breaker: Its name.

    Returns:
        The entry's key.
    """
    return f"breaker:{breaker}"


def _follows_said(titles: Sequence[str]) -> tuple[str, dict[str, str | float | None]]:
    """Say the follows a detection ended: each by its title, or the first few and how many others.

    Args:
        titles: Their titles, at least one.

    Returns:
        The push code and its parameters. ``count`` is kept for a device whose worker words the first code by it, and
        ``title`` for one whose worker does not know the second and says it by its type's line, which names a title.
    """
    if len(titles) <= _NAMED_FOLLOWS + 1:
        return _FOLLOWS_ENDED, {"titles": ", ".join(titles), "count": len(titles)}
    named = ", ".join(titles[:_NAMED_FOLLOWS])
    return _FOLLOWS_ENDED_MORE, {"titles": named, "title": named, "others": len(titles) - _NAMED_FOLLOWS}


def _message(
    account_id: str,
    language: Language,
    code: str,
    params: Mapping[str, str | float | None],
    link: str,
    opens: Collection[str] | None,
    object_key: str | None,
    resent: bool,
) -> PushMessage:
    """Word one account's push.

    Args:
        account_id: The account.
        language: Its language.
        code: The push code.
        params: Its parameters; a ``None`` one gets the neutral label in the language.
        link: The page the tap opens.
        opens: The accounts whose rights open it; ``None`` when the type's own right does.
        object_key: What the push is about, which the tag carries.
        resent: Whether a process that died may have sent it already.

    Returns:
        The message.
    """
    worded = {name: t(_UNNAMED[name], language=language) if value is None else value for name, value in params.items()}
    return PushMessage(
        code=code,
        params=worded,
        link=link if opens is None or account_id in opens else _FIRST_PAGE,
        # A repeat about the same object replaces the one on screen (the worker re-rings it).
        tag=tag_of(code, object_key),
        urgency=urgency_of(code),
        language=language.value,
        resent=resent,
    )


def _to_handle_said(item: WaitingItem) -> _Part:
    """Say one card of « À traiter » as it is pushed alone.

    Args:
        item: The card.

    Returns:
        Its words, its page and what says it still waits.
    """
    code = _TO_HANDLE if item.refused is None else f"{_TO_HANDLE_REFUSED}{item.refused}"
    panel = "" if item.journey_id is None else f"&panel=journey:{quote(item.journey_id, safe='')}"
    return _Part(code, {"title": item.title}, f"{_TO_HANDLE_LINK}{panel}", item.key, f"to_handle:{item.key}")


def _nobody(media_ref: MediaRef | None, kind: str | None) -> Collection[str]:
    """Name nobody, for a relay given no lookup: an arrival then goes to who reads every acquisition.

    Args:
        media_ref: Unused.
        kind: Unused.

    Returns:
        No account.
    """
    return ()


def _unproven(journey_id: str | None, episodes: Collection[tuple[int, int]]) -> PlexWord:
    """Say nothing is known in Plex, for a relay given no reading.

    Args:
        journey_id: Unused.
        episodes: Unused.

    Returns:
        That it is unproven.
    """
    return PlexWord.UNPROVEN


def _no_better_copy(media_ref: MediaRef | None, folder: Path) -> BetterCopy | None:
    """Say nobody asked for a better copy, for a relay given no lookup.

    Args:
        media_ref: Unused.
        folder: Unused.

    Returns:
        ``None``.
    """
    return None


@dataclass(frozen=True, slots=True)
class _Ended:
    """An obligation met or released, as its own push would say it."""

    code: str
    info_hash: str
    tracker: str
    title: str | None


@dataclass(frozen=True, slots=True)
class _Part:
    """One thing of a push that counts several, as it would be said alone."""

    code: str
    params: Mapping[str, str | float | None]
    link: str
    object_key: str | None
    proof: str | None = None


class PushRelay:
    """Pushes the trackers', obligations' and system's events to the accounts that receive them."""

    def __init__(
        self,
        accounts: PushAccounts,
        preferences: PushSwitches,
        channel: PushChannel,
        *,
        title_of: Callable[[str, str | None], str | None] = _no_title,
        defer: Callable[[Callable[[], None]], None] | None = None,
        memory: PushMemory | None = None,
        disk_name_of: Callable[[str], str | None] = _no_disk_name,
        disk_id_of: Callable[[str], str | None] = _no_disk_name,
        notices: PushNotices | None = None,
        asked_by: Callable[[MediaRef | None, str | None], Collection[str]] = _nobody,
        better_copy_of: Callable[[MediaRef | None, Path], BetterCopy | None] = _no_better_copy,
        shown_title: Callable[[MediaRef | None, str | None, str], str] = _as_kept,
        plex_word: Callable[[str | None, Collection[tuple[int, int]]], PlexWord] = _unproven,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Build the relay; nothing is read until the first event.

        Args:
            accounts: The accounts a type may reach.
            preferences: Their switches.
            channel: The push channel.
            title_of: Names the medium of an obligation's torrent, from its hash and the path the event
                carries, ``None`` when nothing names it; it never raises.
            defer: Runs the sends apart from the emitter; by default a single worker thread of the
                relay's own. A test passes a direct call to read the pushes at once; obligations that end
                together are then not waited for.
            memory: What the environment's processes already pushed; ``None`` remembers within this
                relay only.
            disk_name_of: Names the disk a disk's breaker knows by its uuid, ``None`` when nothing names
                it; it never raises.
            disk_id_of: The configured id of that disk, which the health check names it by; the same.
            notices: Where a ``system.*`` push is kept readable; ``None`` keeps none.
            asked_by: The accounts that asked for a medium, by its ids and its kind; it never raises.
            better_copy_of: The better copy asked for that a film's folder just received, by the film's ids and that
                folder, ``None`` when nobody asked for it; it never raises.
            shown_title: The title every screen says of a medium, by its ids, its kind and the title the caller
                holds, said when the library holds none; it never raises.
            plex_word: What is known in Plex of a filing, by its journey and its episodes; by default nothing, and an
                arrival is said as filed.
            clock: The epoch clock, which says whether a switch's push may ring.
        """
        self._clock = clock
        self._shown_title = shown_title
        self._asked_by = asked_by
        self._better_copy_of = better_copy_of
        self._notices = notices
        self._accounts = accounts
        self._preferences = preferences
        self._channel = channel
        self._title_of = title_of
        self._memory = memory
        self._disk_name_of = disk_name_of
        self._disk_id_of = disk_id_of
        # Built here, not on the first send: two threads sending first at once would each build one, and
        # ``close`` would wait for the last alone. Its thread starts on the first send only.
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="relay-push")
        self._defer = defer if defer is not None else self._submit
        self._bus: EventBus | None = None
        self._tokens: tuple[SubscriptionToken, ...] = ()
        #: The breakers open as this process heard them, each with the epoch its outage was pushed.
        self._down: dict[str, float] = {}
        #: The publications pushed as failed.
        self._failed_publications: set[str] = set()
        #: The arrivals pushed, each a medium in a run.
        self._arrived: set[str] = set()
        #: The obligations that ended and are not told yet, by type, then by torrent and tracker.
        self._ending: dict[str, dict[str, _Ended]] = {}
        self._ending_lock = RLock()
        self._quiet: Timer | None = None
        self._at_once = defer is not None
        #: The arrivals whose sends are under way.
        self._telling: set[str] = set()
        #: Those that wait for Plex; none without a memory to keep them.
        self._waiting = None if memory is None else WaitingArrivals(memory)
        self._plex_word = plex_word

    def subscribe(self, bus: EventBus) -> None:
        """Listen for the mapped events on a bus, and for the closing of a breaker.

        The relay already listening on the bus stops: a boundary attaches one to every context it opens,
        and a host that attaches its own on top takes its place.

        Args:
            bus: The process's bus.
        """
        listening = _LISTENING.get(bus)
        previous = listening() if listening is not None else None
        if previous is not None:
            previous._unsubscribe()
        _LISTENING[bus] = ref(self)
        self._bus = bus
        self._tokens = (
            bus.subscribe(SeedObligationSatisfied, self.on_obligation_satisfied),
            bus.subscribe(SeedObligationReleased, self.on_obligation_released),
            bus.subscribe(SeedObligationBreached, self.on_obligation_breached),
            bus.subscribe(RatioAlertRaised, self.on_ratio_alert_raised),
            bus.subscribe(TrackerDisabled, self.on_tracker_disabled),
            bus.subscribe(CrossSeedSearched, self.on_cross_seed_searched),
            bus.subscribe(CrossSeedRejected, self.on_cross_seed_rejected),
            bus.subscribe(ItemDispatched, self.on_item_dispatched),
            bus.subscribe(StepErrored, self.on_step_errored),
            bus.subscribe(DiskFullWarning, self.on_disk_full),
            bus.subscribe(CircuitBreakerOpened, self.on_breaker_opened),
            bus.subscribe(CircuitBreakerClosed, self.on_breaker_closed),
            bus.subscribe(ServiceStateChanged, self.on_service_state_changed),
        )

    def close(self) -> None:
        """Stop listening, wait for the sends already asked, then release the worker; idempotent."""
        self._unsubscribe()
        self._tell_ended()
        self._executor.shutdown(wait=True)

    def _unsubscribe(self) -> None:
        """Stop listening; the sends already asked go on."""
        if self._bus is None:
            return
        for token in self._tokens:
            self._bus.unsubscribe(token)
        self._tokens = ()
        listening = _LISTENING.get(self._bus)
        if listening is not None and listening() is self:
            del _LISTENING[self._bus]
        self._bus = None

    def on_obligation_satisfied(self, event: SeedObligationSatisfied) -> None:
        """Push ``obligation.met``, worded by the arm that met it.

        Args:
            event: The satisfied obligation; one that does not say which arm is not pushed.
        """
        variant = _MET_VARIANTS.get(event.satisfied_by or "")
        if variant is None:
            log.warning("push_relay.reason_unsaid", type=_MET, tracker=event.source_tracker)
            return
        self._gather(_MET, f"{_MET}.{variant}", event.info_hash, event.source_tracker)

    def on_obligation_released(self, event: SeedObligationReleased) -> None:
        """Push ``obligation.released``, worded by why it ended.

        Args:
            event: The released obligation; one that does not say why is not pushed, nor one still owed, whose
                breach is pushed, nor a cross-seed's, which owed nothing.
        """
        if event.breached or event.cross_seed:
            return
        variant = _RELEASED_VARIANTS.get(event.released_by or "")
        if variant is None:
            log.warning("push_relay.reason_unsaid", type=_RELEASED, tracker=event.source_tracker)
            return
        self._gather(_RELEASED, f"{_RELEASED}.{variant}", event.info_hash, event.source_tracker)

    def _gather(self, notification_type: str, code: str, info_hash: str, tracker: str) -> None:
        """Hold an obligation that ended until those that end with it are heard: one pass is one push.

        A sweep ends many at once, and the relay hears them one by one. They are told once none followed for
        :data:`_GATHER_QUIET_S`, or when the process closes its relay, which a sweep's does as it ends.

        Args:
            notification_type: The type the accounts switch.
            code: The push code of one alone.
            info_hash: The obligation's torrent.
            tracker: Its tracker.
        """
        lower = info_hash.lower()
        # Read now: a torrent removed is named by what the client still holds of it.
        ended = _Ended(code, lower, tracker, self._title_of(lower, None))
        with self._ending_lock:
            self._ending.setdefault(notification_type, {})[f"{lower}:{tracker}"] = ended
            if self._at_once:
                self._tell_ended()
                return
            if self._quiet is not None:
                self._quiet.cancel()
            self._quiet = Timer(_GATHER_QUIET_S, self._tell_ended)
            self._quiet.daemon = True
            self._quiet.start()

    def _tell_ended(self) -> None:
        """Push the obligations that ended together: by name when there is one, else how many."""
        with self._ending_lock:
            gathered, self._ending = self._ending, {}
            if self._quiet is not None:
                self._quiet.cancel()
                self._quiet = None
        for notification_type, by_object in gathered.items():
            ended = list(by_object.values())
            if len(ended) == 1:
                self._relay_ended(notification_type, ended[0])
                continue
            count = len(ended)
            # Its tag names the first: another pass's count does not take this one's place on the screen.
            self._relay(
                notification_type,
                f"{notification_type}.several",
                partial(dict, count=count),
                _TORRENTS_LINK,
                object_key=f"{ended[0].info_hash}:{ended[0].tracker}",
                parts=[
                    _Part(
                        one.code,
                        {"title": one.title, "tracker": one.tracker},
                        f"/trackers?panel=torrent:{one.info_hash}:{one.tracker}",
                        f"{one.info_hash}:{one.tracker}",
                    )
                    for one in ended
                ],
            )

    def _relay_ended(self, notification_type: str, ended: _Ended) -> None:
        """Push one obligation met or released, the tap on its torrent's panel.

        Args:
            notification_type: The type the accounts switch.
            ended: It.
        """
        self._relay(
            notification_type,
            ended.code,
            lambda: {"title": ended.title, "tracker": ended.tracker},
            f"/trackers?panel=torrent:{ended.info_hash}:{ended.tracker}",
            object_key=f"{ended.info_hash}:{ended.tracker}",
        )

    def on_obligation_breached(self, event: SeedObligationBreached) -> None:
        """Push ``obligation.breached``, worded by why the seeding stopped.

        Args:
            event: The breached obligation.
        """
        code = f"{_BREACHED}.{_BREACHED_VARIANTS[event.cause]}"
        self._relay_obligation(_BREACHED, code, event.info_hash, event.source_tracker, event.dispatched_path)

    def on_ratio_alert_raised(self, event: RatioAlertRaised) -> None:
        """Push ``tracker.ratio_low``.

        Args:
            event: The crossing.
        """
        params: dict[str, str | float] = {"tracker": event.tracker, "ratio": event.ratio, "threshold": event.threshold}
        self._relay(
            _RATIO_LOW,
            _RATIO_LOW,
            lambda: params,
            _TRACKERS_LINK,
            object_key=event.tracker,
            proof=f"ratio:{event.tracker}",
        )

    def on_tracker_disabled(self, event: TrackerDisabled) -> None:
        """Push ``tracker.disabled``.

        Args:
            event: The switch-off.
        """
        self._relay(
            _DISABLED,
            _DISABLED,
            lambda: {"tracker": event.tracker},
            _TRACKERS_LINK,
            object_key=event.tracker,
            proof=f"tracker:{event.tracker}",
        )

    def on_cross_seed_searched(self, event: CrossSeedSearched) -> None:
        """Push ``crossseed.failed``, worded by the failure the pair enters, the tap on the origin entry's panel.

        Args:
            event: The searched pair; one that did not enter a failure is not pushed.
        """
        if event.entered_failure is None:
            return
        self._relay_cross_seed(event.entered_failure, event.info_hash, event.tracker, event.origin_tracker)

    def on_cross_seed_rejected(self, event: CrossSeedRejected) -> None:
        """Push ``crossseed.failed`` for a publication or a draft that failed, once for each.

        A later pass may announce the same failure again: the removal of its entry that the client first
        refused, say. Another publication of the same pair is another failure.

        Args:
            event: The rejection; a search's candidate, or a publication stopped for another reason, is not
                pushed here.
        """
        if event.publication is None or event.reason not in _UPLOAD_FAILURES:
            return
        memory = self._memory
        key = f"publication:{event.source_hash.lower()}:{event.tracker}:{event.publication}"
        if key in self._failed_publications or (memory is not None and memory.recall(key) is not None):
            return
        self._failed_publications.add(key)

        def settled(taken: bool) -> None:
            """Remember the push, or let the next announcement ask again.

            Args:
                taken: Whether a device took the push.
            """
            if not taken:
                self._failed_publications.discard(key)
            elif memory is not None:
                memory.remember(key, True, UNTIL_REARMED_S)

        self._relay_cross_seed(event.reason, event.source_hash, event.tracker, event.origin_tracker, settled=settled)

    def on_item_dispatched(self, event: ItemDispatched) -> None:
        """Push ``acquisition.arrived`` for a filing that put media in the library, once per filing's media and run.

        A SHOW'S PUSH NAMES WHAT CAME: « Bad Monkey est disponible » rang each week, and several times the same night,
        without saying which episode. The episodes are the event's, those the filing put there.

        A film replacing its own filed copy, or a show merged with no episode it did not hold, adds nothing:
        « est disponible » was already true. The better copy a person asked for is told to who asked for it, and to
        nobody else (the operator, 2026-12-31). A run (the event's correlation id: ``Pipeline.run`` binds its run,
        ``per_step_boundary`` a fresh one per standalone step and per tunnel rung) says the same episodes once,
        here and in every process sharing the memory; one whose process died as it was sent is said again, and the
        device shows it in the former's place without ringing. Other episodes, in this run or a later one, are a new
        arrival, with a tag of its own: it does not take the place of the former on the screen.

        « EST DISPONIBLE » WAITS FOR PLEX: a filing is a copy on a disk, and a person who taps the push expects to play
        it. The arrival waits for the check its journey ends on (:mod:`.arrivals`), and the supervisor tells it
        (:meth:`tell_arrivals`). When nothing will prove it, or nothing did in half an hour, the words say it is filed.

        IT GOES WHERE THE CARD GOES (§17): to the accounts that asked for the medium, and to those that read
        every acquisition. A follower of other titles was told what its neighbour had asked for.

        Args:
            event: The filing; one that added nothing nobody asked for is not pushed.
        """
        better = self._better_copy(event)
        if better is None and not event.adds_media:
            log.info("push_relay.arrival_held", item=event.item, action=event.action, reason="nothing_new")
            return
        kind = _KIND_OF_FAMILY.get(event.source)
        if event.media_ref is not None:
            provider, provider_id = ref_key(event.media_ref)
            medium = f"{kind or ''}:{provider.value}:{provider_id}"
            link = _sheet_of(event.media_ref, kind)
        else:
            medium = f"item:{event.item}"
            link = _LIBRARY_LINK
        code, brought, which = _episodes_said(event.episodes) if better is None else _better_said(better)
        key = f"arrived:{medium}{which}:{event.correlation_id or event.event_id}"
        known = None if self._memory is None else self._memory.recall(key)
        waits = self._waiting is not None and self._waiting.holds(key)
        if key in self._arrived or waits or (known is not None and known != _SENDING):
            log.info("push_relay.arrival_held", item=event.item, action=event.action, reason="already_pushed")
            return
        self._arrived.add(key)
        try:
            folder = str(event.target_path) if event.target_path is not None else event.item
            arrival = Arrival(
                key=key,
                code=code,
                params={"title": self._shown_title(event.media_ref, kind, filed_title(folder, event.item)), **brought},
                link=link,
                object_key=f"{medium}{which}",
                accounts=tuple(self._told_of(event.media_ref, kind) if better is None else better.accounts),
                filed_at=self._clock(),
                journey_id=journey_filed_for(),
                episodes=tuple(event.episodes),
                folder=None if event.target_path is None else str(event.target_path),
            )
            if better is not None:
                self._tell_arrival(arrival, code, resent=known is not None)
                return
            word = self._plex_word(arrival.journey_id, arrival.episodes)
            if word is PlexWord.AWAITED and self._waiting is not None and self._waiting.keep(arrival):
                log.info("push_relay.arrival_waits", item=event.item, journey_id=arrival.journey_id)
                return
            if word is PlexWord.GONE:
                log.info("push_relay.arrival_held", item=event.item, action=event.action, reason="left_the_library")
                return
            said = code if word is PlexWord.SHOWN else _FILED_CODES[code]
            self._tell_arrival(arrival, said, resent=known is not None)
        except Exception as exc:  # the relay is a side signal: the filing goes on
            self._arrived.discard(key)
            log.warning("push_relay.failed", code=code, error=type(exc).__name__, exc_info=True)

    def tell_arrivals(self, now: float) -> None:
        """Tell the arrivals Plex shows by now, and those that waited for it long enough; never raises.

        The supervisor calls it on its watch cadence. What it reads is kept by the environment: one started again
        takes up where the former was, and says nothing twice.

        Args:
            now: The tick's epoch.
        """
        if self._waiting is None:
            return
        for arrival in self._waiting.all():
            try:
                self._tell_waiting(arrival, self._waiting, now)
            except Exception:  # one arrival must not cost the next its own
                log.warning("push_relay.arrival_failed", key=arrival.key, exc_info=True)

    def _tell_waiting(self, arrival: Arrival, waiting: WaitingArrivals, now: float) -> None:
        """Tell one arrival that waits, if its wait is over.

        Args:
            arrival: The arrival.
            waiting: Where it waits.
            now: The tick's epoch.
        """
        if arrival.key in self._telling:
            return
        known = None if self._memory is None else self._memory.recall(arrival.key)
        if known is not None and known != _SENDING:
            waiting.forget(arrival.key)  # told, by a process stopped before it wrote the wait over
            return
        if arrival.sending is not None:
            code = arrival.sending  # the same words, in the place of those that may have left
        else:
            word = self._plex_word(arrival.journey_id, arrival.episodes)
            if word is PlexWord.GONE:
                log.info("push_relay.arrival_held", key=arrival.key, reason="left_the_library")
                waiting.forget(arrival.key)
                return
            if word is PlexWord.AWAITED and now - arrival.filed_at < WAIT_AT_MOST_S:
                return
            code = arrival.code if word is PlexWord.SHOWN else _FILED_CODES[arrival.code]
        if not self._tell_arrival(arrival, code, resent=arrival.sending is not None or known is not None):
            waiting.forget(arrival.key)

    def _tell_arrival(self, arrival: Arrival, code: str, *, resent: bool) -> bool:
        """Push an arrival, and remember it once a device took it.

        Args:
            arrival: The arrival.
            code: The push code.
            resent: Whether a process that died may have sent it already.

        Returns:
            Whether somebody receives it.
        """
        memory, waiting, key = self._memory, self._waiting, arrival.key
        waits = waiting is not None and waiting.holds(key)
        self._telling.add(key)

        def sending() -> None:
            """Write that it is being sent: a process that dies before it is settled leaves it said."""
            if waiting is not None and waits:
                waiting.keep(replace(arrival, sending=code))
            elif memory is not None:
                memory.remember(key, _SENDING, _ARRIVAL_KEPT_S)

        def settled(taken: bool) -> None:
            """Remember the arrival, or let the run's next filing of the medium ask again.

            Args:
                taken: Whether a device took the push.
            """
            if not taken:
                self._arrived.discard(key)
                # One a process that died may have sent keeps saying so: its next push is silent too.
                if memory is not None and not resent:
                    memory.forget(key)
            elif memory is not None:
                memory.remember(key, True, _ARRIVAL_KEPT_S)
            if waiting is not None and waits:
                waiting.forget(key)
            self._telling.discard(key)

        told = self._relay(
            _ARRIVED,
            code,
            lambda: arrival.params,
            arrival.link,
            object_key=arrival.object_key,
            sending=sending,
            settled=settled,
            resent=resent,
            only=lambda: arrival.accounts,
            # Both: a journey that is done is never closed, whatever becomes of the folder it filed into.
            proof=f"arrival:{arrival.journey_id or ''}|{arrival.folder or ''}",
        )
        if not told:
            self._telling.discard(key)
        return told

    def _better_copy(self, event: ItemDispatched) -> BetterCopy | None:
        """The better copy a person asked for, when the filing is it.

        Args:
            event: The filing.

        Returns:
            It; ``None`` for a filing that brought new media, or that nobody asked for.
        """
        if event.action != "replaced" or event.adds_media or event.target_path is None:
            return None
        return self._better_copy_of(event.media_ref, event.target_path)

    def _told_of(self, media_ref: MediaRef | None, kind: str | None) -> Collection[str]:
        """The accounts an arrival is told to: who asked for the medium, and who reads every acquisition.

        Args:
            media_ref: Its provider ids.
            kind: Its kind.

        Returns:
            Their ids.
        """
        return {
            *self._asked_by(media_ref, kind),
            *(account.id for account in self._accounts.holding(Right.ACQUISITION_SEE_OTHERS)),
        }

    def _relay_cross_seed(
        self,
        reason: str,
        source_hash: str,
        tracker: str,
        origin_tracker: str | None,
        *,
        settled: Callable[[bool], None] | None = None,
    ) -> None:
        """Push ``crossseed.failed``: the origin's title and the tracker, the tap on the origin entry's panel.

        Args:
            reason: The failure's code.
            source_hash: The origin's info-hash.
            tracker: The tracker it failed on.
            origin_tracker: The tracker the origin runs on, ``None`` when nothing says it.
            settled: Told whether a device took the push.
        """
        lower = source_hash.lower()
        self._relay(
            _CROSSSEED_FAILED,
            f"{_CROSSSEED_FAILED}.{reason}",
            lambda: {"title": self._title_of(lower, None), "tracker": tracker},
            f"/trackers?panel=torrent:{lower}:{origin_tracker or ''}",
            object_key=f"{lower}:{tracker}",
            settled=settled,
        )

    def on_step_errored(self, event: StepErrored) -> None:
        """Push ``system.run_failed``.

        Args:
            event: The failed step.
        """
        self._relay(_RUN_FAILED, _RUN_FAILED, lambda: {"step": event.step}, _SYSTEM_LINK, object_key=event.step)

    def push_job_failed(self, job: str, client_down: str = "") -> None:
        """Push ``system.run_failed.job``: a scheduled job failed, with no step's event to say so.

        One the torrent client did not answer names it (``system.run_failed.client_down``).

        Once per failure streak: a job that fails at every cadence is pushed again only after a pass of it
        succeeded (:func:`job_failed_entry` forgotten), or when no device took the push.

        AN OUTAGE ALREADY TOLD IS NOT TOLD AGAIN by each job it fails: only an account that switched
        ``system.service_down`` off, and so heard nothing of it, is told of the job. The others are told once it fails
        with no such outage to explain it.

        Args:
            job: The job's id, as the schedulers name it (``search``, ``health-check``).
            client_down: The torrent client that did not answer it (``qbittorrent``); empty for any other cause.
        """
        memory, key = self._memory, job_failed_entry(job)
        explained = bool(client_down) and self._outage_told(client_down)
        said = None if memory is None else memory.recall(key)
        if said and (explained or said != _TO_THE_UNAWARE):
            return

        def settled(taken: bool) -> None:
            """Remember the push once a device took it.

            Args:
                taken: Whether a device took the push.
            """
            if taken and memory is not None:
                memory.remember(key, _TO_THE_UNAWARE if explained else True, UNTIL_REARMED_S)

        def told_of_outages(heard: bool) -> Collection[str]:
            """The accounts that hear of outages, or those that do not.

            Args:
                heard: Which of the two.

            Returns:
                Their ids.
            """
            return [
                account.id
                for account in self._accounts.holding(Right.SYSTEM_VIEW)
                if self._preferences.enabled(account.id, _SERVICE_DOWN) is heard
            ]

        code = _JOB_CLIENT_DOWN if client_down else _JOB_FAILED
        params = {"job": job, **({"service": client_down} if client_down else {})}
        only = partial(told_of_outages, not explained) if explained or said else None
        self._relay(
            _RUN_FAILED,
            code,
            lambda: params,
            _SYSTEM_LINK,
            object_key=job,
            settled=settled,
            only=only,
            proof=None if memory is None else f"job:{job}",
        )

    def push_follows_ended(self, run_uid: str, follows: Sequence[DetectAction]) -> None:
        """Push ``acquisition.arrived.follows_ended``: the follows a detection ended, by name, one notice an account.

        ONE FOR ALL OF THEM: a first detection ends nine at once, whose first few are named. Each account is told of
        its own (§17): those it asked for, or every one when it reads every acquisition. The tap opens the run; of ONE
        follow, its sheet, where « Suivre » keeps it (the operator, 2027-01-02).

        Args:
            run_uid: The detection's run.
            follows: The decisions that ended a follow.
        """
        readers = {account.id for account in self._accounts.holding(Right.SYSTEM_VIEW)}
        all_of_them = {account.id for account in self._accounts.holding(Right.ACQUISITION_SEE_OTHERS)}
        told: dict[str, list[tuple[str, str]]] = {}
        for one in follows:
            sheet = _FOLLOWS_LINK if one.media_ref is None else _sheet_of(one.media_ref, one.kind)
            said = (self._shown_title(one.media_ref, one.kind, one.title), sheet)
            for account_id in {*all_of_them, *self._asked_by(one.media_ref, one.kind)}:
                told.setdefault(account_id, []).append(said)
        for account_id, ended in sorted(told.items()):
            code, params = _follows_said([title for title, _ in ended])
            of_several = f"/run/{quote(run_uid, safe='')}" if account_id in readers else _FOLLOWS_LINK
            self._relay(
                _ARRIVED,
                code,
                partial(dict, params),
                ended[0][1] if len(ended) == 1 else of_several,
                object_key=run_uid,
                only=partial(frozenset, (account_id,)),
                parts=[_Part(*_follows_said([title]), sheet, f"{run_uid}:{title}") for title, sheet in ended]
                if len(ended) > 1
                else (),
            )

    def push_replaced(self, replaced: Sequence[ReplacedDownload]) -> None:
        """Tell who follows each title that its dead download was switched, as ``acquisition.arrived.replaced``.

        ``.stopped`` while no other release is taken yet. KEPT as a notice of each of them.

        Args:
            replaced: The switches, each told once: its dead release is never taken again.
        """
        for one in replaced:
            params: dict[str, str | float | None] = {"title": one.title, "stopped": one.stopped}
            if one.release is not None:
                params["release"] = one.release
            self._relay(
                _ARRIVED,
                _STOPPED if one.release is None else _REPLACED,
                partial(dict, params),
                _FOLLOWS_LINK if one.release is None else _IN_PROGRESS_LINK,
                object_key=one.old_hash,
                only=partial(self._asked_by, one.media_ref, one.kind),
                keep=True,
                proof=f"switch:{one.old_hash}",
            )

    def push_to_handle(self, account_id: str, items: Sequence[WaitingItem], settled: Callable[[bool], None]) -> None:
        """Push one account what waits for it in « À traiter »: the item by its name, or how many there are.

        One item's tap opens its journey over the list; several open the list. A request whose every release was
        refused says by which demand (``acquisition.to_handle.refused_<demand>``).

        Args:
            account_id: The account; told nothing when it lost the right or switched the type off.
            items: What waits, at least one.
            settled: Told whether a device took the push.
        """
        alone = [_to_handle_said(item) for item in items]
        several = len(alone) > 1
        one = _Part(_TO_HANDLE_SEVERAL, {"count": len(items)}, _TO_HANDLE_LINK, None) if several else alone[0]
        self._relay(
            _TO_HANDLE,
            one.code,
            lambda: one.params,
            one.link,
            object_key=one.object_key,
            proof=one.proof,
            parts=alone if several else (),
            settled=settled,
            only=lambda: (account_id,),
        )

    def on_disk_full(self, event: DiskFullWarning) -> None:
        """Push ``system.disk_full``, or its variant when the warning names followed downloads.

        ``.unreadable`` when the free space could not be read: the disk is not known to be full, so its
        crossing is not remembered. ``.followed`` when it was read under the floor a followed download needs.
        The type, and so the reader's switch, stays ``system.disk_full``.

        WHAT A PERSON ASKED FOR IS NAMED TO WHO READS EVERY REQUEST ALONE (§17): ``system.view`` shows the disks, and
        its holder is told that a followed download waits, not which. ONE PUSH FOR ALL that were found waiting
        together, and each download once for its wait, whichever process finds it.

        Args:
            event: The full disk.
        """
        disk = volume_name(event.disk_path)
        if not event.items:
            self._relay(
                _DISK_FULL,
                _DISK_FULL,
                lambda: {"disk": disk},
                _SYSTEM_LINK,
                object_key=disk,
                settled=self._disk_settled(event),
                # A free space that could not be read is not a crossing: nothing says when it ends.
                proof=None if self._memory is None or event.free_bytes is None else f"disk:{event.disk_path}",
            )
            return
        readers = {account.id for account in self._accounts.holding(Right.ACQUISITION_SEE_OTHERS)}
        others = {account.id for account in self._accounts.holding(Right.SYSTEM_VIEW)} - readers
        waiting = tuple(dict.fromkeys(event.items))
        self._relay_waiting(event, disk, readers, waiting, named=True)
        self._relay_waiting(event, disk, others, waiting, named=False)

    def _relay_waiting(
        self, event: DiskFullWarning, disk: str, accounts: Collection[str], waiting: Sequence[str], *, named: bool
    ) -> None:
        """Push to some accounts the downloads that wait for room, those already told left out.

        Args:
            event: The full disk.
            disk: Its name.
            accounts: Who is told.
            waiting: The downloads' names.
            named: Whether these accounts may read them.
        """
        memory, unread = self._memory, event.free_bytes is None
        if memory is not None and not unread:
            waiting = [name for name in waiting if not memory.recall(waiting_entry(event.disk_path, name, named=named))]
        if not accounts or not waiting:
            return
        more = f" (+{len(waiting) - _NAMED_WAITING})" if len(waiting) > _NAMED_WAITING else ""
        said = ", ".join(waiting[:_NAMED_WAITING]) + more if named else ""

        def settled(taken: bool) -> None:
            """Remember the downloads told, and never the disk: it may be over its own floor, which one day it crosses.

            Args:
                taken: Whether a device took the push.
            """
            if taken and memory is not None and not unread:
                for name in waiting:
                    memory.remember(waiting_entry(event.disk_path, name, named=named), True, _ARRIVAL_KEPT_S)

        self._relay(
            _DISK_FULL,
            _DISK_UNREADABLE if unread else _DISK_FULL_FOLLOWED,
            lambda: {"disk": disk, "item": said or None},
            _SYSTEM_LINK,
            # Other downloads keep their own push on screen; the bare warning has one per disk.
            object_key=f"{disk}:{said}",
            settled=settled,
            only=lambda: accounts,
            # The floor is the download's, which the disk may be over its own of: the room is read again.
            proof=None if unread else f"room:{event.threshold_bytes}|{event.disk_path}",
        )

    def _disk_settled(self, event: DiskFullWarning) -> Callable[[bool], None]:
        """Give what remembers a disk's push once a device took it.

        Args:
            event: The full disk; one whose free space could not be read is not remembered.

        Returns:
            It, told whether a device took the push.
        """
        memory = self._memory

        def settled(taken: bool) -> None:
            """Remember the crossing.

            Args:
                taken: Whether a device took the push.
            """
            if not taken or memory is None or event.free_bytes is None:
                return
            memory.remember_full_disk(event.disk_path)

        return settled

    def _outage_told(self, service: str) -> bool:
        """Say whether a service's outage was pushed and has not ended since.

        Args:
            service: Its id.

        Returns:
            Whether the watch or one of its breakers said it.
        """
        memory = self._memory
        return self._told_at(service) is not None or (
            memory is not None and memory.recall(component_entry(service)) is not None
        )

    def _told_at(self, service: str) -> float | None:
        """When the outage a service's breakers are in was pushed.

        Args:
            service: Its id.

        Returns:
            The epoch second of the push; ``None`` when none of its breakers is remembered as open, or when it is old
            enough to be said again: a breaker closes only once it is called, which may never come.
        """
        recent = self._clock() - _REPEAT_AFTER_S
        kept: list[object] = [
            at for breaker, at in self._down.items() if _service_of(breaker) == service and at > recent
        ]
        if self._memory is not None:
            kept += [self._memory.recall(_breaker_entry(breaker)) for breaker in _breakers_of(service)]
        # An entry of a former version holds ``True``: told, at a time nothing says.
        told = [self._clock() if isinstance(at, bool) or not isinstance(at, (int, float)) else at for at in kept if at]
        return min(told) if told else None

    def _join_outage(self, breaker: str, service: str) -> None:
        """Remember a breaker opening in an outage already told, as open since the push that told it.

        Args:
            breaker: The breaker's name.
            service: Its service's id.
        """
        memory, key, told_at = self._memory, _breaker_entry(breaker), self._told_at(service)
        if memory is None:
            self._down[breaker] = self._clock() if told_at is None else told_at
        elif told_at is not None and memory.recall(key) is None:
            # Held until the push it repeats may be said again, never longer.
            memory.remember(key, told_at, max(1, int(told_at + _REPEAT_AFTER_S - self._clock())))

    def on_breaker_opened(self, event: CircuitBreakerOpened) -> None:
        """Push ``system.service_down``, once for an outage.

        A failed probe re-opens a breaker at every cooldown, and every other process that calls the service
        trips its own breaker: neither pushes the one outage again. Nor does another breaker of the same service
        (``tvdb-bootstrap`` beside ``tvdb``), whose push would say the same words: it is remembered as open beside
        the first, so that the outage ends with the last of them. A disk the health check found gone is known too.

        Args:
            event: The trip.
        """
        breaker = event.breaker
        if breaker in self._down:
            return
        service, memory, key = _service_of(breaker), self._memory, _breaker_entry(breaker)
        if self._outage_told(service):
            self._join_outage(breaker, service)
            return
        disk = self._disk_of(breaker)
        if f"disk:{disk}" in self._found_standing():
            return  # the health check said it, and finds it gone still
        self._down[breaker] = self._clock()

        def settled(taken: bool) -> None:
            """Remember the push, or let the next trip ask again.

            Args:
                taken: Whether a device took the push.
            """
            if not taken:
                self._down.pop(breaker, None)
            elif memory is not None:
                for entry in (key, *([] if disk is None else [disk_down_entry(disk)])):
                    memory.remember(entry, self._clock(), _REPEAT_AFTER_S)

        def params() -> dict[str, str | None]:
            """Name the service.

            Returns:
                The code's parameters; a ``None`` service is worded per recipient.
            """
            return {"service": self._said_of(breaker)}

        self._relay(
            _SERVICE_DOWN,
            _SERVICE_DOWN,
            params,
            _SYSTEM_LINK,
            object_key=service,
            settled=settled,
            proof=f"breaker:{breaker}",
        )

    def _disk_of(self, breaker: str) -> str | None:
        """The configured id of the disk a breaker is of.

        Args:
            breaker: The breaker's name.

        Returns:
            It; ``None`` for another service's breaker, and for a disk nothing knows.
        """
        return self._disk_id_of(breaker.removeprefix(_DISK_BREAKER)) if breaker.startswith(_DISK_BREAKER) else None

    def _said_of(self, breaker: str) -> str | None:
        """What a push calls the service a breaker is of: a disk by its name, never by its uuid.

        Args:
            breaker: The breaker's name.

        Returns:
            The name; ``None`` for a disk nothing names.
        """
        if breaker.startswith(_DISK_BREAKER):
            return self._disk_name_of(breaker.removeprefix(_DISK_BREAKER))
        return _service_of(breaker)

    def on_breaker_closed(self, event: CircuitBreakerClosed) -> None:
        """Let the service's next outage be pushed, once none of its breakers is open.

        Args:
            event: The recovery.
        """
        self._down.pop(event.breaker, None)
        if self._memory is not None:
            self._memory.forget(_breaker_entry(event.breaker))
            self._memory.remember(closed_entry(event.breaker), self._clock(), _CLOSED_KEPT_S)
            disk = self._disk_of(event.breaker)
            if disk is not None:
                self._memory.forget(disk_down_entry(disk))
                # The health check may have said this outage too: it is over for both.
                left = [fact for fact in self._found_standing() if fact != f"disk:{disk}"]
                self._memory.remember(HEALTH_FINDING, left, UNTIL_REARMED_S)

    def on_service_state_changed(self, event: ServiceStateChanged) -> None:
        """Push a service or a dependency that stopped answering, once for its outage.

        Back, its next outage is pushed again, its breaker's included; unknown, nothing is said and what
        was pushed stays remembered. The watch emits once per change, so the shared memory alone holds
        what was pushed: the process that hears it answer again may not be the one that pushed it.

        Args:
            event: The change.
        """
        component, memory = event.component, self._memory
        key = component_entry(component)
        if event.state is ServiceState.REACHABLE:
            self._down = {one: at for one, at in self._down.items() if _service_of(one) != component}
            if memory is not None:
                memory.forget(key)
                for breaker in _breakers_of(component):
                    memory.forget(_breaker_entry(breaker))
            return
        if event.state is not ServiceState.OFFLINE:
            return
        if memory is not None and (memory.recall(key) or self._told_at(component) is not None):
            return

        def settled(taken: bool) -> None:
            """Remember the push once a device took it.

            Args:
                taken: Whether a device took the push.
            """
            if taken and memory is not None:
                memory.remember(key, True, UNTIL_REARMED_S)

        if component == _SUPERVISOR:
            self._relay(_SUPERVISOR_DOWN, _SUPERVISOR_DOWN, dict, _SYSTEM_LINK, settled=settled)
            return
        self._relay(
            _SERVICE_DOWN,
            # A REFUSED KEY IS NOT AN OUTAGE: the provider answers, and only a new key repairs it.
            _KEY_REFUSED if event.key_refused else _SERVICE_DOWN,
            lambda: {"service": component},
            _SYSTEM_LINK,
            object_key=component,
            settled=settled,
            proof=None if memory is None else f"component:{component}",
        )

    def _found_standing(self) -> list[str]:
        """The facts the health check told and has not seen end.

        Returns:
            Them, as :func:`health_facts` names them.
        """
        known = self._memory.recall(HEALTH_FINDING) if self._memory is not None else None
        return known if isinstance(known, list) else []

    def push_health_finding(self, code: str, params: Mapping[str, str | float], standing: Collection[str] = ()) -> None:
        """Push what the health check found, under ``system.service_down``'s right and switch.

        A fact already pushed is not pushed again for as long as it stands, whatever else came and went meanwhile.

        Args:
            code: ``system.service_down`` or one of its variants (the contract's ``PushCode``).
            params: The code's parameters.
            standing: The facts of the whole pass (:func:`health_facts`), those not pushed included: one that no
                longer stands is pushed again when it comes back.
        """
        memory, found = self._memory, health_facts(code, params)
        told = {one for one in self._found_standing() if one in {*standing, *found}}
        if memory is not None:
            memory.forget_disks_back({*standing, *found})
            # A disk its breaker said gone is known already.
            told |= {
                one
                for one in found
                if one.startswith("disk:") and memory.recall(disk_down_entry(one.removeprefix("disk:"))) is not None
            }
        if memory is not None and told.issuperset(found):
            memory.remember(HEALTH_FINDING, sorted(told), UNTIL_REARMED_S)
            return

        def settled(taken: bool) -> None:
            """Remember the finding once a device took its push.

            Args:
                taken: Whether a device took the push.
            """
            if taken and memory is not None:
                memory.remember(HEALTH_FINDING, sorted({*told, *found}), UNTIL_REARMED_S)

        # One alone is about what it names, as it is when said among others: it takes the same place on a screen.
        alone_of = found[0].partition(":")[2] if len(found) == 1 else ""
        object_key = alone_of or (None if params.get("service") is None else str(params["service"]))
        link = _MAINTENANCE_LINK if code in _LISTED_BY_MAINTENANCE else _SYSTEM_LINK
        proofs = [None if memory is None else f"health:{fact}" for fact in found]
        parts = []
        # Each service or disk may be back on its own by the morning.
        if len(found) > 1:
            for fact, proof in zip(found, proofs, strict=True):
                kind, _, name = fact.partition(":")
                alone = code if kind == "service" else _DISK_UNMOUNTED
                parts.append(_Part(alone, {kind: name}, link, name, proof))
        self._relay(
            _SERVICE_DOWN,
            code,
            lambda: params,
            link,
            object_key=object_key,
            settled=settled,
            proof=proofs[0] if len(proofs) == 1 else None,
            parts=parts,
        )

    def _relay_obligation(
        self, notification_type: str, code: str, info_hash: str, tracker: str, dispatched_path: str | None
    ) -> None:
        """Push an obligation's event: its medium's title and its tracker, the tap on the torrent's panel.

        Args:
            notification_type: The type the accounts switch.
            code: The push code.
            info_hash: The obligation's torrent.
            tracker: Its tracker.
            dispatched_path: Where the event says the files went, if it says.
        """
        lower = info_hash.lower()

        def params() -> dict[str, str | None]:
            """Read the title once for every recipient.

            Returns:
                The code's parameters; a ``None`` title is worded per recipient.
            """
            return {"title": self._title_of(lower, dispatched_path), "tracker": tracker}

        self._relay(
            notification_type,
            code,
            params,
            f"/trackers?panel=torrent:{lower}:{tracker}",
            object_key=f"{lower}:{tracker}",
        )

    def _relay(
        self,
        notification_type: str,
        code: str,
        params_of: Callable[[], Mapping[str, str | float | None]],
        link: str,
        *,
        object_key: str | None = None,
        sending: Callable[[], None] | None = None,
        settled: Callable[[bool], None] | None = None,
        resent: bool = False,
        only: Callable[[], Collection[str]] | None = None,
        keep: bool = False,
        proof: str | None = None,
        parts: Sequence[_Part] = (),
    ) -> bool:
        """Find who receives the type, then push each of them; never raises.

        The accounts and the parameters are read on the emitter's thread, the sends are deferred.

        Args:
            notification_type: The type the accounts switch.
            code: The push code.
            params_of: The code's parameters, read only when somebody receives it. A ``None`` one is a
                title or a disk nothing named: each recipient gets the neutral label in its language.
            link: The page the tap opens; an account whose rights do not open it is led to its first page.
            object_key: What the push is about, which the device's tag carries beside the code, so a repeat
                about the same object replaces the push on screen and another object's does not; ``None``
                for a code with one object only.
            sending: Told as the first send starts.
            settled: Told, once the sends are done, whether a device took the push: with no
                device, a dead token or no Firebase, nobody was told. Not called when nobody receives the type.
            resent: Whether a process that died may have sent it already.
            only: The accounts the push is for among those that receive the type; ``None``: every one.
            keep: Whether it is kept as a notice, beside the ``system.*`` types that always are.
            proof: What says it is still true, should it wait for the morning; ``None``: it stays true.
            parts: For a push that counts several, each thing as it would be said alone.

        Returns:
            Whether somebody receives it; ``True`` for one that failed, which *settled* was told of.
        """
        try:
            right = NOTIFICATION_RIGHTS[NotificationType(notification_type)]
            assert right is not None  # every type relayed here asks a right
            meant = None if only is None else only()
            recipients = [
                (account.id, account.language)
                for account in self._accounts.holding(right)
                if (meant is None or account.id in meant) and self._preferences.enabled(account.id, notification_type)
            ]
            if not recipients:
                # Nobody holds the right with the switch on: said, so a push expected and not sent can be read.
                log.info("push_relay.no_recipient", code=code)
                return False
            params = params_of()
            opens = self._openers_of(link)
            said = [(part, self._openers_of(part.link)) for part in parts]
            if keep or notification_type.startswith(_KEPT_PREFIX):
                self._keep(code, params, recipients)

            def send_all() -> None:
                """Push each account in turn, each failure logged on its own."""
                if sending is not None:
                    sending()
                delivered = 0
                for account_id, language in recipients:
                    try:
                        message = replace(
                            _message(account_id, language, code, params, link, opens, object_key, resent),
                            proof=proof,
                            parts=tuple(
                                replace(
                                    _message(
                                        account_id,
                                        language,
                                        part.code,
                                        part.params,
                                        part.link,
                                        openers,
                                        part.object_key,
                                        resent,
                                    ),
                                    proof=part.proof,
                                )
                                for part, openers in said
                            ),
                        )
                        delivered += self._channel.notify_account(account_id, message).delivered
                    except Exception as exc:  # one account's push must not cost the next its own
                        log.warning(
                            "push_relay.send_failed",
                            code=code,
                            account_id=account_id,
                            error=type(exc).__name__,
                            exc_info=True,
                        )
                if settled is not None:
                    settled(delivered > 0)

            self._defer(send_all)
        except Exception as exc:  # the relay is a side signal: the emitter's work goes on
            log.warning("push_relay.failed", code=code, error=type(exc).__name__, exc_info=True)
            if settled is not None:
                settled(False)
        return True

    def _openers_of(self, link: str) -> Collection[str] | None:
        """The accounts whose rights open a link's page.

        Args:
            link: The link.

        Returns:
            Their ids; ``None`` for a page the type's own right opens.
        """
        rights = _PAGE_RIGHTS.get(re.split(r"[/?]", link, maxsplit=2)[1])
        if rights is None:
            return None
        return {account.id for right in rights for account in self._accounts.holding(right)}

    def _keep(
        self,
        code: str,
        params: Mapping[str, str | float | None],
        recipients: Sequence[tuple[str, Language]],
    ) -> None:
        """Keep a push as an in-app notice of each recipient; never raises.

        Args:
            code: The push's code.
            params: Its parameters; a ``None`` one is worded per recipient, as the push words it.
            recipients: Each recipient's account and language.
        """
        if self._notices is None:
            return
        for account_id, language in recipients:
            try:
                kept = {
                    name: t(_UNNAMED[name], language=language) if value is None else str(value)
                    for name, value in params.items()
                }
                self._notices.keep(account_id, code, kept)
            except Exception as exc:  # noqa: BLE001 — a notice not written must not cost the push
                log.warning("push_relay.notice_failed", code=code, account_id=account_id, error=type(exc).__name__)

    def _submit(self, send: Callable[[], None]) -> None:
        """Run a send on the relay's worker, whose thread starts on first use.

        Args:
            send: The send; it logs its own failure and never raises.
        """
        self._executor.submit(send)
