"""Quiet nights: from 22:00 to 8:30 no push rings nor shows, save three emergencies (the operator, 2027-01-02).

THE ONE PLACE THAT DECIDES WHAT WAITS is :class:`QuietChannel`, the push channel of every process: whatever sends a
push sends it through here, so no kind of push has a night of its own. By day it passes through. At night it sends
the three emergencies (:func:`is_urgent`) and keeps the rest in the environment's
:class:`~.push_memory.PushMemory`, thing by thing (a message that counts several is kept as its
:attr:`~personalscraper.api.notify.fcm.PushMessage.parts`). The in-app notices are written where they always were, at
once.

AT 8:30 the supervisor tells what waited (:class:`MorningPush`), one push an account: one thing alone keeps its own
words and page; several are counted, the first named, and the tap opens the place that lists them. What is no longer
true by then is left out (:class:`StandingProofs`). A machine off at 8:30 tells at its return, unless it is night
again. Each thing is marked as it is sent, so a supervisor stopped in between repeats it in silence.

The hours are those of the machine's time zone, summer time included, and are read at the send: a
process that ends after 8:30 what it began before is not held.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from datetime import time as clock_time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from personalscraper.api.notify.fcm import PushMessage, urgency_of
from personalscraper.app.notifications.push_memory import (
    HEALTH_FINDING,
    closed_entry,
    component_entry,
    job_failed_entry,
)
from personalscraper.app.notifications.types import NOTIFICATION_RIGHTS, NotificationType
from personalscraper.core import disk_space
from personalscraper.logger import get_logger
from personalscraper.push.dispatch import DispatchReport

if TYPE_CHECKING:
    from personalscraper.app.accounts.model import Account
    from personalscraper.app.notifications.push_events import PushAccounts, PushNotices, PushSwitches
    from personalscraper.app.notifications.push_memory import PushMemory
    from personalscraper.app.notifications.to_handle import WaitingItem
    from personalscraper.push.dispatch import PushChannel

__all__ = ["MorningPush", "QuietChannel", "StandingProofs", "is_quiet", "is_urgent", "wall_clock"]

log = get_logger("app.notifications.quiet_nights")

#: The night, in the machine's time zone: from the first, until the second, which is already day.
_QUIET_FROM: Final = clock_time(22, 0)
_QUIET_UNTIL: Final = clock_time(8, 30)

#: What the memory's entry of a thing that waits starts with.
_HELD: Final = "held:"

#: How long one is kept: a machine off for weeks still tells it.
_KEPT_S: Final = 60 * 24 * 3600

#: How long a morning push that cannot be delivered is asked again.
_GIVEN_UP_AFTER_S: Final = 2 * 24 * 3600

#: The proofs that name a thing by themselves: a later word about it takes the former's place, whatever its code.
_SAME_THING: Final = ("switch:", "to_handle:")

#: The parameters that name a thing, the first it holds wins.
_NAMES: Final = ("title", "titles", "tracker", "disk", "service", "step", "job", "device")

#: How many things the grouped push names; four are all named, never three « and 1 other ».
_NAMED: Final = 3

#: Where what waited is listed: « Avis », in Profil; « À traiter » when every thing is one of its cards.
_NOTICES_LINK: Final = "/account"
_TO_HANDLE_LINK: Final = "/acquisition?tab=todo"


def wall_clock() -> float:
    """The epoch second now, which a test replaces."""
    return time.time()


def is_quiet(now: float) -> bool:
    """Say whether an instant is in the night.

    Args:
        now: Epoch seconds.

    Returns:
        Whether it is from 22:00 to 8:30 here.
    """
    at = _local(now).time()
    return at >= _QUIET_FROM or at < _QUIET_UNTIL


def _local(now: float) -> datetime:
    """Read an instant on the machine's own clock.

    Args:
        now: Epoch seconds.

    Returns:
        It, in the machine's time zone.
    """
    return datetime.fromtimestamp(now, UTC).astimezone()


def is_urgent(message: PushMessage) -> bool:
    """Say whether a push rings at night: the engine stopped, a broken sharing obligation, a sign-in.

    Args:
        message: The push.

    Returns:
        Whether it is one of the three; the health check's word that the supervisor does not run is the engine stopped.
    """
    code = message.code
    if code == "system.supervisor_down" or code.startswith(("obligation.breached", "account.sign_in")):
        return True
    return code == "system.service_down" and "supervisor" in str(message.params.get("service", "")).split(", ")


def _entry(account_id: str, message: PushMessage) -> str:
    """Name the memory's entry of a thing waiting for an account.

    Args:
        account_id: The account.
        message: The thing.

    Returns:
        The entry's key: what is about the same thing takes the same one.
    """
    proof = message.proof or ""
    return f"{_HELD}{account_id}:{proof if proof.startswith(_SAME_THING) else message.tag or message.code}"


class QuietChannel:
    """The push channel of a process: what is not urgent waits at night."""

    def __init__(
        self,
        channel: PushChannel,
        devices_of: Callable[[str], int],
        memory: PushMemory,
        *,
        clock: Callable[[], float] | None = None,
    ) -> None:
        """Wrap a channel; nothing is read until a push.

        Args:
            channel: What sends.
            devices_of: How many devices an account's push would reach.
            memory: The environment's, where what waits is kept.
            clock: The epoch clock; the machine's by default.
        """
        self._channel = channel
        self._devices_of = devices_of
        self._memory = memory
        self._clock = clock

    def notify_account(self, account_id: str, message: PushMessage) -> DispatchReport:
        """Send a push, or keep it for the morning.

        Args:
            account_id: The account.
            message: What to say.

        Returns:
            The channel's report. A push kept counts the devices it will reach as delivered: its caller is done with
            it. An account with no device is sent at once, which tells the caller nobody took it.
        """
        now = self._clock() if self._clock is not None else wall_clock()
        things = message.parts or (message,)
        if not is_quiet(now):
            report = self._channel.notify_account(account_id, message)
            if report.delivered:
                for thing in things:  # what is said now takes the place of what still waited about it
                    self._memory.forget(_entry(account_id, thing))
            return report
        devices = 0 if is_urgent(message) else self._devices_of(account_id)
        if not devices:
            return self._channel.notify_account(account_id, message)
        for thing in things:
            key = _entry(account_id, thing)
            self._memory.remember(key, _kept(account_id, thing, now), _KEPT_S)
            if self._memory.recall(key) is None:  # a memory that cannot be written would lose it
                return self._channel.notify_account(account_id, message)
        log.info("push.held_for_morning", account_id=account_id, code=message.code, things=len(things))
        return DispatchReport(delivered=devices)


def _kept(account_id: str, message: PushMessage, now: float) -> dict[str, object]:
    """Write a thing as the memory keeps it.

    Args:
        account_id: Who it is for.
        message: The thing.
        now: When it was held.

    Returns:
        Its entry.
    """
    return {
        "account": account_id,
        "code": message.code,
        "params": dict(message.params),
        "link": message.link,
        "tag": message.tag,
        "language": message.language,
        "proof": message.proof,
        "at": now,
        "sending": False,
    }


class StandingProofs:
    """Whether what a waiting thing says is still true, by the proof its sender gave it."""

    def __init__(
        self,
        memory: PushMemory,
        *,
        waiting: Callable[[], Sequence[WaitingItem]] | None = None,
        tracker_of: Callable[[str], object | None] = lambda _tracker: None,
        journey_word: Callable[[str], bool] = lambda _journey: True,
    ) -> None:
        """Bind the reads.

        Args:
            memory: The environment's, which holds what is still known as failing.
            waiting: Reads the cards of « À traiter » that wait for a person; ``None`` where none is read.
            tracker_of: Reads a tracker's health row (``tracker_health``), ``None`` when it has none.
            journey_word: Whether a journey's files are still in the library.
        """
        self._memory = memory
        self._waiting = waiting
        self._tracker_of = tracker_of
        self._journey_word = journey_word

    def __call__(self, proof: str | None, held_at: float) -> bool:
        """Say whether a thing is still true.

        Args:
            proof: What its sender gave, ``<kind>:<subject>``; ``None`` for what stays true.
            held_at: When it was held.

        Returns:
            ``False`` only when something read says it ended: a read that fails tells it.
        """
        if proof is None:
            return True
        try:
            return self._stands(proof, held_at)
        except Exception:  # what cannot be read is not known to have ended
            log.warning("quiet_nights.proof_unread", proof=proof, exc_info=True)
            return True

    def _still_held(self, arrival: str) -> bool:
        """Whether what a filing brought is still there to be announced.

        Args:
            arrival: ``<journey, or nothing>|<folder, or nothing>``.

        Returns:
            ``False`` once its journey is closed, or once its folder is gone from a category's folder that is read.
        """
        journey, _, folder = arrival.partition("|")
        if journey and not self._journey_word(journey):
            return False
        # Gone only where its category's folder is read without it: a disk not mounted says nothing.
        return not folder or Path(folder).exists() or not Path(folder).parent.is_dir()

    def _stands(self, proof: str, held_at: float) -> bool:
        """Read what a proof names.

        Args:
            proof: ``<kind>:<subject>``.
            held_at: When the thing was held.

        Returns:
            Whether it stands.
        """
        kind, _, subject = proof.partition(":")
        memory = self._memory
        if kind == "component":
            return memory.recall(component_entry(subject)) is not None
        if kind == "breaker":
            closed = memory.recall(closed_entry(subject))
            return not (isinstance(closed, (int, float)) and closed >= held_at)
        if kind == "job":
            return memory.recall(job_failed_entry(subject)) is not None
        if kind == "health":
            found = memory.recall(HEALTH_FINDING)
            return isinstance(found, list) and subject in found
        if kind == "disk":
            return memory.disk_signalled(Path(subject))
        if kind in ("ratio", "tracker"):
            row = self._tracker_of(subject)
            field = "ratio_alerted_at" if kind == "ratio" else "disabled_reason"
            return row is None or getattr(row, field) is not None
        if kind == "to_handle" and self._waiting is not None:
            return any(item.key == subject for item in self._waiting())
        if kind == "room":
            needed, _, disk = subject.partition("|")
            # A disk that cannot be read raises, and is told.
            return disk_space.usage(disk).free < int(needed)
        if kind == "arrival":
            return self._still_held(subject)
        return True


def _type_of(code: str) -> NotificationType:
    """The type a push code belongs to.

    Args:
        code: The code: its type, or the type and one variant.

    Returns:
        The type.

    Raises:
        ValueError: No type owns the code.
    """
    parts = code.split(".")
    return NotificationType(code if code in NotificationType else ".".join(parts[:-1]))


def _grouped(things: Sequence[Mapping[str, Any]], *, now: float, resent: bool) -> PushMessage:
    """Say several things in one push: how many, the first by name, and where they are listed.

    Args:
        things: Them, as kept, the first held first.
        now: When it is sent.
        resent: Whether a process that died may have sent it already.

    Returns:
        The push.
    """
    count = len(things)
    named = list(
        dict.fromkeys(
            str(thing["params"][name])
            for thing in things
            for name in [next((one for one in _NAMES if thing["params"].get(one)), None)]
            if name is not None
        )
    )
    shown = named if count == len(named) == _NAMED + 1 else named[:_NAMED]
    others = count - len(shown)
    params: dict[str, str | int | float] = {"count": count, "names": ", ".join(shown)}
    if not shown:
        code, params = "night.grouped_unnamed", {"count": count}
    elif others == 0:
        code = "night.grouped"
    elif others == 1:
        code = "night.grouped_other"
    else:
        code, params = "night.grouped_more", {**params, "others": others}
    to_handle = all(str(thing["code"]).startswith("acquisition.to_handle") for thing in things)
    return PushMessage(
        code=code,
        params=params,
        link=_TO_HANDLE_LINK if to_handle else _NOTICES_LINK,
        # One a morning: sent again, it takes the former's place.
        tag=f"night.grouped:{_local(now):%Y-%m-%d}",
        urgency="high" if any(urgency_of(str(thing["code"])) == "high" for thing in things) else "normal",
        language=things[-1]["language"],
        resent=resent,
    )


class MorningPush:
    """Tells at 8:30 what waited through the night; the supervisor looks on its watch cadence."""

    def __init__(
        self,
        channel: PushChannel,
        *,
        accounts: PushAccounts,
        switches: PushSwitches,
        memory: PushMemory,
        notices: PushNotices,
        still_true: Callable[[str | None, float], bool],
    ) -> None:
        """Bind it; nothing is read until the first look.

        Args:
            channel: The process's channel, which holds nothing by day.
            accounts: The accounts, by right, read again at the telling.
            switches: Their switches, read again too.
            memory: The environment's, where what waits is.
            notices: Where what a grouped push counts is listed (« Avis »).
            still_true: Whether a thing's proof still stands (:class:`StandingProofs`).
        """
        self._channel = channel
        self._accounts = accounts
        self._switches = switches
        self._memory = memory
        self._notices = notices
        self._still_true = still_true

    def tick(self, now: float) -> None:
        """Tell what waits, if it is day; never raises.

        Args:
            now: The tick's epoch.
        """
        if is_quiet(now):
            return
        waiting: dict[str, dict[str, dict[str, Any]]] = {}
        for key, value in self._memory.recall_under(_HELD).items():
            if isinstance(value, dict) and "account" in value:
                waiting.setdefault(value["account"], {})[key] = value
        for account_id, things in waiting.items():
            try:
                self._tell(account_id, things, now)
            except Exception:  # one account's morning must not cost the next its own
                log.warning("quiet_nights.telling_failed", account_id=account_id, exc_info=True)

    def _receives(self, account_id: str, thing: Mapping[str, Any]) -> bool:
        """Say whether an account still receives a thing's type.

        Args:
            account_id: The account.
            thing: The thing.

        Returns:
            Whether it may sign in, holds the type's right and left its switch on.
        """
        notification_type = _type_of(thing["code"])
        right = NOTIFICATION_RIGHTS[notification_type]
        holders: Sequence[Account] = () if right is None else self._accounts.holding(right)
        allowed = right is None or any(account.id == account_id for account in holders)
        return allowed and self._switches.enabled(account_id, notification_type.value)

    def _tell(self, account_id: str, held: Mapping[str, dict[str, Any]], now: float) -> None:
        """Tell one account its night, and forget what was told or ended.

        Args:
            account_id: The account.
            held: Its things, by their entry.
            now: The tick's epoch.
        """
        standing: dict[str, dict[str, Any]] = {}
        for key, thing in sorted(held.items(), key=lambda one: one[1]["at"]):
            if self._receives(account_id, thing) and self._still_true(thing["proof"], thing["at"]):
                standing[key] = thing
            else:
                self._memory.forget(key)
        if not standing:
            return
        things = list(standing.values())
        resent = any(thing["sending"] for thing in things)
        if len(things) == 1:
            one = things[0]
            message = PushMessage(
                code=one["code"],
                params=one["params"],
                link=one["link"],
                tag=one["tag"],
                urgency=urgency_of(one["code"]),
                language=one["language"],
                resent=resent,
            )
        else:
            message = _grouped(things, now=now, resent=resent)
            for thing in things:
                self._notices.keep(account_id, thing["code"], {k: str(v) for k, v in thing["params"].items()})
        for key, thing in standing.items():
            self._memory.remember(key, {**thing, "sending": True}, _KEPT_S)
        report = self._channel.notify_account(account_id, message)
        refused = not report.delivered and (report.deferred or report.failed)
        for key, thing in standing.items():
            if refused and now - thing["at"] < _GIVEN_UP_AFTER_S:
                self._memory.remember(key, {**thing, "sending": False}, _KEPT_S)
            else:
                self._memory.forget(key)
