"""System notices: what the process itself tells the Admins, in the application.

A system notice is an in-app notice (a code and its parameters, which the interface words in the
account's language) raised by the machine, not by an account's own act. It is addressed to the
Admin accounts, the ones who can act on it.

The refused supervisor boot is the first: when the library store is refused for good (a failed
script, a store newer than the code, a corrupt store, a bad path) the supervisor exits and PM2
leaves it stopped, so the log event is read by nobody. The notice is written in ``app.db``, which
the refusal does not touch, and so reaches the Admins without the library it failed to open.

The Admins are also pushed (the operator's ruling O6: the signal is FCM and the application, never
Telegram): the push type ``system.supervisor_down`` is gated by ``system.view`` like the other
``system.*`` types, which the Admin role holds, and each account's switch for it is honoured. The
push is sent in the caller's thread, after every notice is written: the process is about to exit,
so there is no later for a deferred send, and a slow FCM never delays the in-app signal.
"""

from __future__ import annotations

from typing import Final

from personalscraper.api.notify.fcm import PushMessage
from personalscraper.app.accounts.actor import SYSTEM_ROLE_ID
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.store.store import AppStore
from personalscraper.logger import get_logger
from personalscraper.push.dispatch import PushChannel

log = get_logger("app.accounts.system_notice")

#: What the notice tells: the supervisor did not start, its library store was refused for good. No
#: parameter: the reason is in the server log (``supervisor.library_migration_failed``).
BOOT_REFUSED_CODE: Final = "system.supervisor.boot_refused"

#: The push type an account switches (the contract's ``NotificationType``, right ``system.view``);
#: also the code its push carries (``PushCode``), without parameters.
SUPERVISOR_DOWN_NOTIFICATION_TYPE: Final = "system.supervisor_down"

#: Where the push's tap lands: Système, which shows what the machine is running.
_SYSTEM_LINK: Final = "/system"


def tell_admins_boot_refused(store: AppStore, push: PushChannel, *, now: float) -> int:
    """Write the refused-boot notice for every Admin account, then push the ones whose switch is on.

    Never raises: it runs on the way to an exit the caller has already decided, and an ``app.db``
    or a push channel that cannot be used must not change that exit code or hide the log event.
    A push that fails never costs another account its own, and never a notice already written.

    Args:
        store: The environment's ``app.db``, opened on first use.
        push: The push channel: the dispatcher, or :class:`UnconfiguredPush` without FCM.
        now: When the boot was refused (epoch seconds).

    Returns:
        How many Admin accounts were told in the application; zero when ``app.db`` could not be
        written.
    """
    told: list[AccountId] = []
    try:
        for account_id in store.accounts.accounts_on_role(SYSTEM_ROLE_ID):
            store.notices.insert_notice(account_id, BOOT_REFUSED_CODE, {}, now=now)
            told.append(account_id)
    except Exception:  # the refusal is already logged and its exit code decided: tell what can be told
        log.warning("system_notice.boot_refused_not_written", told=len(told), exc_info=True)
    for account_id in told:
        try:
            account = store.accounts.account(account_id)
            if account is None or not store.preferences.enabled(account_id, SUPERVISOR_DOWN_NOTIFICATION_TYPE):
                continue
            message = PushMessage(
                code=SUPERVISOR_DOWN_NOTIFICATION_TYPE, link=_SYSTEM_LINK, language=account.language.value
            )
            push.notify_account(account_id, message)
        except Exception as exc:  # one account's push must not cost the next its own
            log.warning(
                "system_notice.boot_refused_push_failed", account_id=account_id, error=type(exc).__name__, exc_info=True
            )
    return len(told)
