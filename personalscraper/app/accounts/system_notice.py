"""System notices: what the process itself tells the Admins, in the application.

A system notice is an in-app notice (a code and its parameters, which the interface words in the
account's language) raised by the machine, not by an account's own act. It is addressed to the
Admin accounts, the ones who can act on it.

The refused supervisor boot is the first: when the library store is refused for good (a failed
script, a store newer than the code, a corrupt store, a bad path), or the acquire store lies beside
a quarantined copy of itself, the supervisor exits and PM2 leaves it stopped, so the log event is
read by nobody. The notice is written in ``app.db``, which the refusal does not touch, and so reaches
the Admins without the store it refused.

A push goes out too (the operator's ruling O6: the signal is FCM and the application): the type
``system.supervisor_down`` is gated by ``system.view`` like the other ``system.*`` types, so every
holder of that right is pushed, the Admins among them, and each account's switch is honoured. The
push comes after every notice is written and is waited for no longer than a short deadline: the
process is about to exit, so there is no later for a deferred send, and an unreachable FCM must
delay neither the in-app signal nor the exit.
"""

from __future__ import annotations

import threading
from typing import Final

from personalscraper.api.notify.fcm import PushMessage, tag_of, urgency_of
from personalscraper.app.accounts.actor import SYSTEM_ROLE_ID
from personalscraper.app.accounts.events import OwnAccountMoved
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.notifications.push_events import AppStoreAccounts
from personalscraper.app.store.store import AppStore
from personalscraper.core.event_bus import EventBus
from personalscraper.logger import get_logger
from personalscraper.push.dispatch import PushChannel

log = get_logger("app.accounts.system_notice")

#: What the notice tells: the supervisor did not start, its library or acquire store was refused for good.
#: No parameter: the reason is in the server log (``supervisor.library_migration_failed``,
#: ``supervisor.acquire_quarantined``).
BOOT_REFUSED_CODE: Final = "system.supervisor.boot_refused"

#: The push type an account switches (the contract's ``NotificationType``, right ``system.view``);
#: also the code its push carries (``PushCode``), without parameters.
SUPERVISOR_DOWN_NOTIFICATION_TYPE: Final = "system.supervisor_down"

#: The longest the whole push step may take before the refused exit goes on (seconds).
PUSH_DEADLINE_SECONDS: Final = 5.0

#: Where the push's tap lands: Système, which shows what the machine is running.
_SYSTEM_LINK: Final = "/system"


def tell_admins_boot_refused(store: AppStore, *, now: float, bus: EventBus) -> list[AccountId]:
    """Write the refused-boot notice for every Admin account.

    Never raises: it runs on the way to an exit the caller has already decided, and an ``app.db``
    that cannot be written must not change that exit code or hide the log event. It does not
    depend on the push: the notice is written before anything of FCM is built.

    Args:
        store: The environment's ``app.db``, opened on first use.
        now: When the boot was refused (epoch seconds).
        bus: Where the notices are said (``OwnAccountMoved``), so an open « Avis » shows them at once.

    Returns:
        The Admin accounts told in the application; none when ``app.db`` could not be written.
    """
    told: list[AccountId] = []
    try:
        for account_id in store.accounts.accounts_on_role(SYSTEM_ROLE_ID):
            store.notices.insert_notice(account_id, BOOT_REFUSED_CODE, {}, now=now)
            told.append(account_id)
    except Exception:  # the refusal is already logged and its exit code decided: tell what can be told
        log.warning("system_notice.boot_refused_not_written", told=len(told), exc_info=True)
    if told:
        bus.emit(OwnAccountMoved(account_ids=tuple(told)))
    return told


def push_boot_refused(store: AppStore, push: PushChannel) -> bool:
    """Push every holder of ``system.view`` whose switch is on, within :data:`PUSH_DEADLINE_SECONDS` in all.

    The type's own recipients, as the relay finds them, not the Admins alone: the outage is then remembered
    as told, so nobody else would be.

    The sends run on a daemon thread the caller waits for up to the deadline: an unreachable FCM
    costs each send its own timeout, and the refused exit must not wait for them. A send still
    running at the deadline is left to die with the process.

    Never raises. A push that fails never costs another account its own.

    Args:
        store: The environment's ``app.db``.
        push: The push channel: the dispatcher, or :class:`UnconfiguredPush` without FCM.

    Returns:
        Whether a device took the push within the deadline.
    """
    taken: list[int] = []

    def send_all() -> None:
        """Push each account in turn, each failure logged on its own."""
        try:
            holders = AppStoreAccounts(store).holding(Right.SYSTEM_VIEW)
        except Exception as exc:  # an unusable app.db: nobody to push, the exit unchanged
            log.warning("system_notice.boot_refused_push_failed", error=type(exc).__name__, exc_info=True)
            return
        for account in holders:
            account_id = account.id
            try:
                if not store.preferences.enabled(account_id, SUPERVISOR_DOWN_NOTIFICATION_TYPE):
                    continue
                message = PushMessage(
                    code=SUPERVISOR_DOWN_NOTIFICATION_TYPE,
                    link=_SYSTEM_LINK,
                    tag=tag_of(SUPERVISOR_DOWN_NOTIFICATION_TYPE),
                    urgency=urgency_of(SUPERVISOR_DOWN_NOTIFICATION_TYPE),
                    language=account.language.value,
                )
                taken.append(push.notify_account(account_id, message).delivered)
            except Exception as exc:  # one account's push must not cost the next its own
                log.warning(
                    "system_notice.boot_refused_push_failed",
                    account_id=account_id,
                    error=type(exc).__name__,
                    exc_info=True,
                )

    worker = threading.Thread(target=send_all, name="boot-refused-push", daemon=True)
    worker.start()
    worker.join(PUSH_DEADLINE_SECONDS)
    if worker.is_alive():
        log.warning("system_notice.boot_refused_push_timed_out", deadline_seconds=PUSH_DEADLINE_SECONDS)
    return any(taken)
