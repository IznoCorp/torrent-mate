"""The configuration keys an assistant may change, and why it changes no other.

Permitted: what is wanted and how it is chosen — quality, follows, schedules, ratio, languages. Refused: where
something is or is sent, and what protects the instance. A key in neither list is refused, and a test holds
every key of the settings catalogue in exactly one.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Final


def _keys(*patterns: str) -> tuple[re.Pattern[str], ...]:
    """Compile whole-key patterns.

    Args:
        *patterns: Regular expressions a whole dotted key matches.

    Returns:
        The patterns.
    """
    return tuple(re.compile(pattern) for pattern in patterns)


#: The dotted keys an assistant may write.
PERMITTED: Final = _keys(
    # Quality and sizes.
    r"library\.(video|audio|subtitles)\.[a-z0-9_]+",
    r"library\.encoding_rules",
    r"ranking\.(criteria|min_seeders|bonuses\.[a-z_]+)",
    # Follows, searches, downloads.
    r"acquire\.(max_(episode|film|season)_size_gb|freeleech_only_trackers|prefer_low_ratio_cost|accepted_audio)",
    r"acquire\.(min_resolution|accepted_codecs|accepted_sources|preferred_codec|preferred_source)",
    r"acquire\.cadence\.(tiers|cutoff_days)",
    r"acquire\.bandwidth\.(per_torrent|global)_(down|up)",
    r"thresholds\.[a-z0-9_]+",
    r"watch\.(enabled|poll_interval_s|debounce_s|safety_net_hours)",
    # Ratio and trackers.
    r"tracker\.priority",
    r"tracker\.providers\..+\.(enabled|cross_seed|accepts_uploads)",
    r"tracker\.providers\..+\.economy\."
    r"(target_ratio|min_ratio|account_min_ratio|seed_time_only|min_seed_time|hit_and_run_grace|alert_threshold)",
    r"cross_seed\.(enabled|max_searches_per_day|min_delay_between_searches_s|exclude_recent_search_days)",
    r"cross_seed\.verify_timeout_s",
    r"rwk\.(mode|disk_ceiling_gb|free_space_floor_gb|trackers\..+\.(enabled|batch))",
    # Schedules and the pipeline's pace.
    r"schedules\.(enabled|jobs\.[a-z0-9-]+\.(enabled|cron))",
    r"pipeline\.tunnels\.(enabled|max_parallel|settle_s)",
    r"indexer\.(scan|drift)\.[a-z0-9_]+",
    r"indexer\.post_dispatch_maintenance\.enabled",
    # Identification, sorting, languages.
    r"scraper\.(language|fallback_language|prefer_local_title|artwork_language)",
    r"metadata\.(priorities|episode_scraping_policy)\..+",
    r"metadata\.season_pack_policy\.(enabled|markers)",
    r"providers\.[A-Za-z]+\.[a-z]+",
    r"ingest\.(min_ratio|force_copy)",
    r"sort\.verify_seed_pure",
    r"fuzzy_match\.[a-z_]+",
    r"anime_rule\.[a-z_]+",
    r"genre_mapping\..+",
    # Trailers.
    r"trailers\.(enabled|languages|fallback_youtube_search|retry_after_days|seasons\.enabled)",
    r"trailers\.(library_check\.(movies|tv_shows)|filters\.(min_file_size_bytes|max_filesize_mb))",
    r"trailers\.(circuit_breakers\.youtube\.(errors_threshold|cooldown_sec)|step\.max_duration_sec)",
    r"trailers\.(youtube_api\.(daily_quota_units|search_list_cost_units)|ytdlp\.(format|socket_timeout_sec|retries))",
    r"trailers\.pipeline\.(skip|continue_on_error)",
    # What is recorded of playbacks, and the monitoring's switch.
    r"playback\.(record|keep_days)",
    r"notify\.healthchecks\.enabled",
)

#: The dotted keys an assistant never writes, each group with its reason.
REFUSED: Final[tuple[tuple[re.Pattern[str], str], ...]] = tuple(
    (re.compile(pattern), reason)
    for pattern, reason in (
        (r"paths\..+|disks|.+\.db_path|rwk\.download_dir|trailers\.state_file", "a folder or a file of the machine"),
        (
            r"categories\..+|custom_categories|category_rules|staging_dirs|scraper\.episode_default_name"
            r"|trailers\.filters\.allowed_extensions",
            "a name or a pattern that files are written or matched by",
        ),
        (r"torrent\..+", "where the download client is and what is sent to it"),
        (r"web\..+", "the web server's network, session and security"),
        (r"mcp\..+", "the assistants' own door"),
        (r"push\..+", "the push service's destination and credentials"),
        (r"playback\.remote(_devices)?", "which players may be commanded"),
        (r"trailers\.search_query_format", "the query sent out to find trailers"),
        (r"config_version|overlays", "which files the configuration is read from"),
    )
)

_UNLISTED: Final = "not in the list of keys an assistant may change"


def refused_keys(keys: Iterable[str]) -> dict[str, str]:
    """The keys of a save an assistant may not write.

    Args:
        keys: The dotted keys the save writes.

    Returns:
        Each refused key with its reason; empty when every one is permitted.
    """
    return {
        key: next((reason for pattern, reason in REFUSED if pattern.fullmatch(key)), _UNLISTED)
        for key in keys
        if not any(pattern.fullmatch(key) for pattern in PERMITTED)
    }
