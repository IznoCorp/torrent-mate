"""``ToHandleWatch``: the push of what enters « À traiter » and waits for a person (``acquisition.to_handle``).

No event says an acquisition entered the list, and none could: the list is derived when it is read. The supervisor
therefore reads it on its watch cadence, from the ONE card derivation the page reads (§ 13), and pushes what is new.

WHAT IS PUSHED is a card stopped until a hand answers it: a medium to identify, a match of Plex to judge, a step that
failed, and a request whose every release a demand of its quality profile or a cost limit refused, named by the demand
(the operator, 2026-12-23: told of it, to change the profile). Never what the engine lifts on its own (a tracker, a
provider or Plex that does not answer, a full disk, a ratio), a closure to read, a folder set aside, nor a download a
person marked to be kept for seeding.

WHEN: a card still there after :data:`SETTLE_S`, so that what is answered or resolved within minutes says nothing.
Several cards arriving together make one push: the push waits for the last of them to settle, never longer than
:data:`GROUP_AT_MOST_S` after the first.

ONCE for an item and an account, for good: the environment's :class:`~.push_memory.PushMemory` keeps it. A push no
device took is asked again every :data:`RETRY_S` until the item is :data:`STALE_S` old; past that, the list alone
says it. The first reading of an environment says nothing of what waited already.

TO WHOM: an account that holds ``acquisition.todo.view``, for the cards the list shows it (its own, or every one with
``acquisition.see.others``) that it has the right to settle: the count a push says is the badge's (the operator,
2026-12-31), and a card an account may only read is no call to it. The rights are those the settling operations ask
(``OPERATION_RIGHTS``).

An account whose switch is off is told nothing, then or later, of what entered meanwhile.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Protocol

from personalscraper.app.accounts.requirements import OPERATION_RIGHTS, OWN_SCOPED
from personalscraper.app.accounts.rights import AnyOf, Right
from personalscraper.app.notifications.types import NotificationType
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.app.notifications.push_events import PushAccounts, PushSwitches
    from personalscraper.app.notifications.push_memory import PushMemory

__all__ = ["GROUP_AT_MOST_S", "RETRY_S", "SETTLE_S", "STALE_S", "ToHandleWatch", "WaitingItem"]

log = get_logger("app.notifications.to_handle")

#: How long a card waits before it is pushed: what is answered or lifted within it says nothing.
SETTLE_S: Final = 5 * 60

#: How long the first of several cards may wait for the others that keep arriving.
GROUP_AT_MOST_S: Final = 15 * 60

#: How long before a push no device took is asked again.
RETRY_S: Final = 10 * 60

#: The age past which a card is no longer news: it is in the list, and is never pushed.
STALE_S: Final = 24 * 3600

#: How long an item stays remembered: far past :data:`STALE_S`, so a file of entries can still forget.
_KEPT_S: Final = 400 * 24 * 3600

#: The settling operations open on one's own acquisition alone, unless one pilots any.
_ON_ONES_OWN: Final = OWN_SCOPED | {"setAcquisitionProfile"}

#: The entry saying the environment was read once.
_FIRST_READ: Final = "to_handle:first_read"


@dataclass(frozen=True, slots=True)
class WaitingItem:
    """A card of « À traiter » that waits for a person.

    Attributes:
        key: What it is remembered by: its journey's id, else its staged folder's.
        title: The medium's title, with its season and episode.
        journey_id: Its journey, which a tap opens; ``None`` for a folder no journey carries.
        since: When it stopped, epoch seconds; ``None`` when nothing says it.
        askers: The accounts it belongs to.
        settled_by: The contract's operations that answer it, any one of them.
        refused: For a request whose every release was refused, the demand that refused them
            (:attr:`~personalscraper.acquire.refusals.SearchRefusals.demand`); ``None`` for any other card.
    """

    key: str
    title: str
    journey_id: str | None
    since: int | None
    askers: frozenset[str]
    settled_by: frozenset[str]
    refused: str | None = None


class ToHandlePush(Protocol):
    """What pushes to one account; :class:`~.push_events.PushRelay`."""

    def push_to_handle(self, account_id: str, items: Sequence[WaitingItem], settled: Callable[[bool], None]) -> None:
        """Push the items to the account, then say whether a device took it."""
        ...


class ToHandleWatch:
    """Reads what waits for a person and pushes what is new."""

    def __init__(
        self,
        waiting: Callable[[], Sequence[WaitingItem]],
        push: ToHandlePush,
        *,
        accounts: PushAccounts,
        switches: PushSwitches,
        memory: PushMemory,
    ) -> None:
        """Bind the watch; nothing is read until the first tick.

        Args:
            waiting: Reads every card that waits for a person now.
            push: Pushes to one account.
            accounts: The accounts, by right.
            switches: Their switches.
            memory: What the environment already pushed.
        """
        self._waiting = waiting
        self._push = push
        self._accounts = accounts
        self._switches = switches
        self._memory = memory
        #: When each item was first read here: the age of one that does not say when it stopped.
        self._first_seen: dict[str, float] = {}
        #: What is not to be pushed again, as the memory holds it: a memory that cannot be written repeats nothing.
        self._said: set[str] = set()
        #: When an account's last untaken push may be asked again.
        self._retry_at: dict[str, float] = {}

    def tick(self, now: float) -> None:
        """Read the list once and push what is new; never raises.

        Args:
            now: The tick's epoch.
        """
        try:
            self._tick(now)
        except Exception:  # a notification that cannot be made stops nothing the supervisor does
            log.warning("to_handle.tick_failed", exc_info=True)

    def _tick(self, now: float) -> None:
        """Read the list, then each account's part of it.

        Args:
            now: The tick's epoch.
        """
        items = self._waiting()
        self._first_seen = {item.key: self._first_seen.get(item.key, now) for item in items}
        ages = {
            item.key: now - (item.since if item.since is not None else self._first_seen[item.key]) for item in items
        }
        readers = [account.id for account in self._accounts.holding(Right.ACQUISITION_TODO_VIEW)]
        if self._memory.recall(_FIRST_READ) is None and _FIRST_READ not in self._said:
            # What waited before the first reading is no news: without this, a whole backlog would ring at once.
            held = [item for item in items if item.since is None or ages[item.key] >= SETTLE_S]
            for account_id in readers:
                self._remember(account_id, held)
            self._said.add(_FIRST_READ)
            self._memory.remember(_FIRST_READ, True, _KEPT_S * 100)
        holding = {
            right: {account.id for account in self._accounts.holding(right)} for right in _rights_settling(items)
        }
        see_all = {account.id for account in self._accounts.holding(Right.ACQUISITION_SEE_OTHERS)}
        for account_id in readers:
            mine = [
                item
                for item in items
                if (account_id in see_all or account_id in item.askers)
                and _settles(account_id, item, holding)
                and ages[item.key] < STALE_S
                and not self._was_said(account_id, item)
            ]
            if mine:
                self._tell(account_id, mine, ages, now)

    def _tell(self, account_id: str, new: Collection[WaitingItem], ages: Mapping[str, float], now: float) -> None:
        """Push an account the items that settled, unless others are still arriving.

        Args:
            account_id: The account.
            new: The items it was not told of.
            ages: How long each has waited.
            now: The tick's epoch.
        """
        if not self._switches.enabled(account_id, NotificationType.ACQUISITION_TO_HANDLE.value):
            self._remember(account_id, new)
            return
        ripe = [item for item in new if ages[item.key] >= SETTLE_S]
        arriving = len(ripe) < len(new) and max(ages[item.key] for item in new) < GROUP_AT_MOST_S
        if not ripe or arriving or now < self._retry_at.get(account_id, 0.0):
            return

        def settled(taken: bool) -> None:
            """Keep the items as said once a device took the push, else let a later tick ask again.

            Args:
                taken: Whether a device took the push.
            """
            if taken:
                self._remember(account_id, ripe)

        # Before the send, which runs apart: the next tick must not ask the same push while it is on its way.
        self._retry_at[account_id] = now + RETRY_S
        self._push.push_to_handle(account_id, ripe, settled)

    def _was_said(self, account_id: str, item: WaitingItem) -> bool:
        """Whether the account was told of the item, or is never to be.

        Args:
            account_id: The account.
            item: The item.

        Returns:
            Whether it is remembered.
        """
        key = _entry(account_id, item)
        return key in self._said or self._memory.recall(key) is not None

    def _remember(self, account_id: str, items: Collection[WaitingItem]) -> None:
        """Keep the items as said to the account, and let its next push go at once.

        Args:
            account_id: The account.
            items: The items.
        """
        for item in items:
            key = _entry(account_id, item)
            self._said.add(key)
            self._memory.remember(key, True, _KEPT_S)
        self._retry_at.pop(account_id, None)


def _rights_settling(items: Collection[WaitingItem]) -> set[Right]:
    """The rights that settle at least one of the items, and the one that lifts « one's own ».

    Args:
        items: The items.

    Returns:
        The rights.
    """
    asked = (OPERATION_RIGHTS[operation] for item in items for operation in item.settled_by)
    found = {right for one in asked if isinstance(one, AnyOf) for right in one.rights}
    return found | {Right.ACQUISITION_PILOT_ANY}


def _settles(account_id: str, item: WaitingItem, holding: Mapping[Right, Collection[str]]) -> bool:
    """Whether an account may answer an item, by one of the operations that do.

    Args:
        account_id: The account.
        item: The item.
        holding: The accounts holding each right that settles something.

    Returns:
        Whether one operation is open to it, on another's acquisition as on its own.
    """
    any_acquisition = account_id in item.askers or account_id in holding[Right.ACQUISITION_PILOT_ANY]
    for operation in item.settled_by:
        asked = OPERATION_RIGHTS[operation]
        if operation in _ON_ONES_OWN and not any_acquisition:
            continue
        if isinstance(asked, AnyOf) and any(account_id in holding[right] for right in asked.rights):
            return True
    return False


def _entry(account_id: str, item: WaitingItem) -> str:
    """Name the memory's entry of an item said to an account.

    Args:
        account_id: The account.
        item: The item.

    Returns:
        The entry's key.
    """
    return f"to_handle:{item.key}:{account_id}"
