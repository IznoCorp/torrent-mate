"""What the watch last saw of each service and dependency, in ``app.db`` — one ``component_state`` row each.

Nothing more: when a state changes is the watch's rule, not this module's. The base keeps its own
constraints (the kind and the state are closed sets) and lets them surface as
``sqlite3.IntegrityError``.

The connection is in autocommit mode (``isolation_level=None``): a single statement commits on
its own, and a service that needs several calls to be one act wraps them in
:meth:`~personalscraper.app.store.store.AppStore.immediate`.

The connection is shared by several threads: every public method holds the store's lock.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

from personalscraper.core.sqlite import serialised

_COLUMNS: Final = "kind, id, state, since, checked_at, failures, key_refused, no_section"


class ComponentKind(StrEnum):
    """What is watched."""

    SERVICE = "service"
    DEPENDENCY = "dependency"


class ComponentState(StrEnum):
    """What a component was judged to be."""

    REACHABLE = "reachable"
    OFFLINE = "offline"


@dataclass(frozen=True)
class Component:
    """What the watch last saw of one service or dependency.

    Attributes:
        kind: A service or a dependency.
        id: Its id within its kind.
        state: What it was judged to be; ``None`` while it was not judged yet.
        since: Since when it is in that state (epoch); ``None`` with no state.
        checked_at: When it was last looked at (epoch).
        failures: How many looks in a row have failed.
        key_refused: Whether its last failed look was a refusal of the key it is given (a metadata
            provider answering 401 or 403), which is not a silence; ``False`` once it answers.
        no_section: For Plex, each ``(category, folder)`` the engine files into that no section covers, as last
            read; empty for every other component.
    """

    kind: ComponentKind
    id: str
    state: ComponentState | None
    since: float | None
    checked_at: float
    failures: int = 0
    key_refused: bool = False
    no_section: tuple[tuple[str, str], ...] = ()


def _component(row: tuple[Any, ...]) -> Component:
    """Build a component from a ``component_state`` row selected with ``_COLUMNS``.

    Args:
        row: The row.

    Returns:
        The component.
    """
    kind, component_id, state, since, checked_at, failures, key_refused, no_section = row
    return Component(
        kind=ComponentKind(kind),
        id=str(component_id),
        state=None if state is None else ComponentState(state),
        since=None if since is None else float(since),
        checked_at=float(checked_at),
        failures=int(failures),
        key_refused=bool(key_refused),
        no_section=tuple((str(category), str(folder)) for category, folder in json.loads(no_section)),
    )


class ComponentRepository:
    """The ``component_state`` rows over one ``app.db`` connection it is GIVEN; it opens nothing."""

    def __init__(self, conn: sqlite3.Connection, *, lock: threading.RLock | None = None) -> None:
        """Wrap an open, migrated ``app.db`` connection.

        Args:
            conn: The connection, in autocommit mode.
            lock: The lock every user of ``conn`` holds around it (the store's); a lock of
                its own when ``conn`` is this repository's alone.
        """
        self._conn = conn
        self._lock = lock if lock is not None else threading.RLock()

    @serialised
    def get(self, kind: ComponentKind, component_id: str) -> Component | None:
        """One component.

        Args:
            kind: Its kind.
            component_id: Its id.

        Returns:
            It, or ``None`` when it was never saved.
        """
        row = self._conn.execute(
            f"SELECT {_COLUMNS} FROM component_state WHERE kind = ? AND id = ?",  # noqa: S608 — fixed columns
            (kind.value, component_id),
        ).fetchone()
        return None if row is None else _component(row)

    @serialised
    def all(self) -> tuple[Component, ...]:
        """Every component saved, by kind then id.

        Returns:
            The components.
        """
        rows = self._conn.execute(f"SELECT {_COLUMNS} FROM component_state ORDER BY kind, id").fetchall()  # noqa: S608 — fixed columns
        return tuple(_component(row) for row in rows)

    @serialised
    def save(self, component: Component) -> None:
        """Store what was seen of a component, replacing what was.

        Args:
            component: The component.
        """
        self._conn.execute(
            f"INSERT INTO component_state ({_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)"  # noqa: S608 — fixed columns
            " ON CONFLICT (kind, id) DO UPDATE SET"
            " state = excluded.state, since = excluded.since, checked_at = excluded.checked_at,"
            " failures = excluded.failures, key_refused = excluded.key_refused,"
            " no_section = excluded.no_section",
            (
                component.kind.value,
                component.id,
                None if component.state is None else component.state.value,
                component.since,
                component.checked_at,
                component.failures,
                int(component.key_refused),
                json.dumps(component.no_section),
            ),
        )
