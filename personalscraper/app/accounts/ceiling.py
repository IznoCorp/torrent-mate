"""The instance ceiling: the writes an instance forbids to every account, Admin included (ruling 23).

No environment forbids anything today: prod, the preprod and dev each write only their own
stores, disks and torrent-client category, so every action is allowed in each (operator,
2026-12-12: « On peut faire fonctionner tout les environnements à 100% »). The ceiling
subtracts before the role adds (``webui/design/src/lib/rights.ts``); a read-only ceiling still
refuses every write, the session's own included.
"""

from __future__ import annotations

from dataclasses import dataclass

from personalscraper.app.accounts.rights import Right


@dataclass(frozen=True)
class InstanceCeiling:
    """What this instance forbids, whatever the role.

    Attributes:
        forbidden: The write rights no account holds here (served as ``Account.forbiddenWrites``).
        read_only: True when every write is refused, the session's own writes included.
    """

    forbidden: frozenset[Right]
    read_only: bool


def current_ceiling() -> InstanceCeiling:
    """Read this instance's ceiling, at each call.

    Returns:
        Nothing forbidden and writable, in every environment.
    """
    return InstanceCeiling(forbidden=frozenset(), read_only=False)
