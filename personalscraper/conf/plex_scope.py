"""Who may use ``PLEX_TOKEN``: ``web.plex_sign_in_only`` keeps it to the sign-in.

A rehearsal runs on a copy of the production library and shares the production Plex server, so the
section refresh after a dispatch, the deletion's refresh and empty-trash, the match writes and the probes
must stay off there while the sign-in door still needs the server's token. Every consumer of the token
but the door reads its settings through :func:`library_settings`, so the switch is decided in ONE place and a
new consumer has one function to go through.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings

__all__ = ["library_settings"]


def library_settings(config: Config, settings: Settings) -> Settings:
    """The settings every Plex consumer but the sign-in door reads.

    Args:
        config: The typed configuration (``web.plex_sign_in_only``).
        settings: The process's settings, with the real ``PLEX_TOKEN``.

    Returns:
        *settings* itself when Plex serves every consumer; under ``web.plex_sign_in_only`` a copy with
        an empty ``plex_token`` — the state the consumers already handle (no client, no refresh, no
        probe) — and the same address, so nothing else changes. The door is handed the original.
    """
    if not config.web.plex_sign_in_only:
        return settings
    return settings.model_copy(update={"plex_token": ""})
