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
    """What the configuration says, or what a service runs of it, moved: whoever draws either reads it again.

    A file saved, a secret set, or a service that started on what is on disk: the restart it was owed is made.

    Attributes:
        file: The configuration file saved, without its extension; ``None`` for a secret, which nothing names here,
            and for a service that started.
    """

    file: str | None = None
