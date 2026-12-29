"""What the trailers lack on this machine, said once when the supervisor starts.

Each medium's trailer runs in a process of its own: said there, the same line came once per medium.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from personalscraper.logger import get_logger
from personalscraper.trailers.discovery.youtube_search import youtube_api_key_from_env
from personalscraper.trailers.discovery.ytdlp_downloader import missing_solver

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings

log = get_logger(__name__)


def log_what_trailers_lack(config: Config, settings: Settings) -> None:
    """Log what is missing for the trailers to come at their best, and what is lost without it.

    Args:
        config: The environment's configuration.
        settings: Its secrets.
    """
    if not config.trailers.enabled:
        return
    if (lacking := missing_solver()) is not None:
        log.warning(
            "trailers_solver_missing",
            missing=lacking,
            effect="YouTube's challenges are not solved: some trailers are refused, others come in a lower quality",
            hint="put deno or node on the PATH; yt-dlp-ejs is installed at the version yt-dlp names",
        )
    if not (settings.youtube_api_key or youtube_api_key_from_env()):
        log.warning(
            "trailers_youtube_api_key_missing",
            effect="the search of a trailer TMDB does not hold goes through yt-dlp: slower, and refused along "
            "with the downloads when YouTube refuses this machine",
            hint="set YOUTUBE_API_KEY (the secrets of the settings)",
        )
