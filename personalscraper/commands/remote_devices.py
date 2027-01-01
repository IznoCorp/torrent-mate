"""Typer command naming the players Plex lets be commanded now. It reads, and sends nothing to any of them."""

from __future__ import annotations

import typer

from personalscraper.cli_app import app
from personalscraper.cli_helpers import CommandContext, boundary, handle_cli_errors
from personalscraper.cli_state import state
from personalscraper.i18n import t


@app.command(help=t("cli_acquisition.remote_devices.help"))
@handle_cli_errors
@boundary(needs="config", staging=False)
def remote_devices(ctx: typer.Context, *, bundle: CommandContext) -> None:
    """Print the identifiers and names of the players Plex lists, to fill ``playback.remote_devices``.

    Examples:
        personalscraper remote-devices
    """
    from personalscraper.api.plex_playback import PlexPlayback  # noqa: PLC0415
    from personalscraper.conf.plex_scope import library_settings  # noqa: PLC0415
    from personalscraper.conf.remote_scope import may_command  # noqa: PLC0415

    console = state["console"]
    settings = library_settings(bundle.config, bundle.settings)
    players = PlexPlayback(settings.plex_url, settings.plex_token).players() if settings.plex_token else None
    if players is None:
        console.print(t("cli_acquisition.remote_devices.unread"), markup=False)
        raise typer.Exit(1)
    if not players:
        console.print(t("cli_acquisition.remote_devices.none"), markup=False)
        return
    for one in players:
        allowed = may_command(bundle.config, one.client_id)
        words = t("cli_acquisition.remote_devices.listed") if allowed else t("cli_acquisition.remote_devices.unlisted")
        line = "  ".join((one.client_id, one.name, f"{one.product} {one.version}", words))
        console.print(line, markup=False, soft_wrap=True)
