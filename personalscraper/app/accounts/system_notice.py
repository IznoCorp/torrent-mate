"""System notices: what the process itself tells the Admins, in the application.

A system notice is an in-app notice (a code and its parameters, which the interface words in the
account's language) raised by the machine, not by an account's own act. It is addressed to the
Admin accounts, the ones who can act on it.

The refused supervisor boot is the first: when the library store is refused for good (a failed
script, a store newer than the code, a corrupt store, a bad path) the supervisor exits and PM2
leaves it stopped, so the log event is read by nobody. The notice is written in ``app.db``, which
the refusal does not touch, and so reaches the Admins without the library it failed to open.
"""

from __future__ import annotations

from typing import Final

from personalscraper.app.accounts.actor import SYSTEM_ROLE_ID
from personalscraper.app.store.store import AppStore
from personalscraper.logger import get_logger

log = get_logger("app.accounts.system_notice")

#: What the notice tells: the supervisor did not start, its library store was refused for good. No
#: parameter: the reason is in the server log (``supervisor.library_migration_failed``).
BOOT_REFUSED_CODE: Final = "system.supervisor.boot_refused"


def tell_admins_boot_refused(store: AppStore, *, now: float) -> int:
    """Write the refused-boot notice for every Admin account.

    Never raises: it runs on the way to an exit the caller has already decided, and an ``app.db``
    that cannot be written must not change that exit code or hide the log event.

    Args:
        store: The environment's ``app.db``, opened on first use.
        now: When the boot was refused (epoch seconds).

    Returns:
        How many Admin accounts were told; zero when ``app.db`` could not be written.
    """
    told = 0
    try:
        for account_id in store.accounts.accounts_on_role(SYSTEM_ROLE_ID):
            store.notices.insert_notice(account_id, BOOT_REFUSED_CODE, {}, now=now)
            told += 1
    except Exception:  # the refusal is already logged and its exit code decided: tell what can be told
        log.warning("system_notice.boot_refused_not_written", told=told, exc_info=True)
    return told
