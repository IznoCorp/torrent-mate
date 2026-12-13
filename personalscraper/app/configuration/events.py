"""The configuration's domain events.

A file's name only, never a key or a value: the stream carries an event as it is. Registered by
being imported (``Event.__init_subclass__``), which ``personalscraper.app.services`` does like
the accounts' E8.
"""

from __future__ import annotations

from dataclasses import dataclass

from personalscraper.core.event_bus import Event


@dataclass(frozen=True, kw_only=True)
class ConfigurationChanged(Event):
    """A save was written and committed: the settings and the restart status are read again.

    Attributes:
        file: The configuration file saved, without its extension.
    """

    file: str
