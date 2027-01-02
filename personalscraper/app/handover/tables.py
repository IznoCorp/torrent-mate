"""Every table of the preprod's ``acquire.db`` and ``app.db``, and what the handover does with it.

A test compares this list with the stores the migrations make: a new table fails it until somebody decides.

``CARRIED``: its rows about what leaves are written in production. ``REBUILT``: production makes its own again from
a provider, the client, Plex or the disks. ``LEFT``: not wanted in production, for the reason said.
"""

from __future__ import annotations

from typing import Final

CARRIED: Final = "carried"
REBUILT: Final = "rebuilt"
LEFT: Final = "left"

_JOURNEY: Final = "the preprod's own history of runs and journeys; one still running refuses the handover"
_ENVIRONMENT: Final = "belongs to one environment: its accounts, sessions, settings, locks or state"
_PROVIDER: Final = "a cache of what a provider or a tracker says, read again"
_TRACKER: Final = "the account's measures at a tracker, which production takes itself"

#: Table to (decision, why), for ``acquire.db``.
ACQUIRE: Final[dict[str, tuple[str, str]]] = {
    "acquisition_requester": (CARRIED, "who asks for a follow"),
    "catalogue_episode": (REBUILT, _PROVIDER),
    "catalogue_show": (REBUILT, _PROVIDER),
    "catalogue_union_difference": (REBUILT, _PROVIDER),
    "cross_seed_clock": (LEFT, _ENVIRONMENT),
    "cross_seed_exclusion": (CARRIED, "a person's refusal, when said since the cut"),
    "cross_seed_history": (CARRIED, "what was searched for a torrent"),
    "cross_seed_pair": (CARRIED, "a torrent's other seeding"),
    "cross_seed_publication": (CARRIED, "what was published of a torrent, or it would be published twice"),
    "cross_seed_quota": (LEFT, _ENVIRONMENT),
    "download_marks": (CARRIED, "what was announced of a torrent"),
    "download_reading": (REBUILT, "read from the client"),
    "episode_set_aside": (CARRIED, "what a person stopped waiting for"),
    "long_wait_kept": (CARRIED, "a show a person keeps, never to be proposed to leave again"),
    "explore_kept": (REBUILT, _PROVIDER),
    "followed_series": (CARRIED, "the follow"),
    "grab_cost": (CARRIED, "what a torrent cost the ratio"),
    "library_synopsis": (REBUILT, _PROVIDER),
    "loose_filing": (CARRIED, "what else a torrent owes: the folders its files went to"),
    "ratio_pass": (LEFT, "RWK's passes on this environment's switches"),
    "ratio_take": (LEFT, "this environment's ratio takes: its ratio torrents stay its own"),
    "reswitch_withheld": (LEFT, "of a download still running, which refuses the handover"),
    "schema_version": (LEFT, _ENVIRONMENT),
    "seed_obligation": (CARRIED, "what a torrent owes"),
    "staging_provenance": (CARRIED, "where a torrent's files came from and went"),
    "stall_watch": (REBUILT, "read from the client"),
    "suggestion": (REBUILT, _PROVIDER),
    "suggestion_seed": (REBUILT, _PROVIDER),
    "suggestion_seen": (LEFT, "what an account asked to see others than, about nothing that leaves"),
    "suggestion_source": (REBUILT, _PROVIDER),
    "torrent_upload": (CARRIED, "what a torrent uploaded"),
    "torrent_upload_day": (CARRIED, "what a torrent uploaded, by day"),
    "tracker_day": (LEFT, _TRACKER),
    "tracker_health": (LEFT, _TRACKER),
    "tracker_observation": (LEFT, _TRACKER),
    "viewed_seed": (REBUILT, _PROVIDER),
    "viewed_suggestion": (REBUILT, _PROVIDER),
    "viewed_waiting": (REBUILT, _PROVIDER),
    "wanted": (CARRIED, "what a follow still asks for"),
    "wanted_candidate": (REBUILT, "the next search finds them"),
    "watch_state": (LEFT, _ENVIRONMENT),
}

#: Table to (decision, why), for ``app.db``.
APP: Final[dict[str, tuple[str, str]]] = {
    "account": (LEFT, "production's accounts are made by signing in; they are matched, never copied"),
    "account_notice": (LEFT, _ENVIRONMENT),
    "app_setting": (LEFT, "production's settings are its own (step D3b)"),
    "begun_deletion": (LEFT, _ENVIRONMENT),
    "brought_file": (LEFT, "what a release brought, read while it is in the staging only"),
    "closure_seen": (LEFT, _JOURNEY),
    "component_state": (LEFT, _ENVIRONMENT),
    "configuration_boot": (LEFT, _ENVIRONMENT),
    "destructive_op": (LEFT, "the preprod's journal of its own deletions"),
    "assistant_access": (LEFT, _ENVIRONMENT),
    "ended_session": (LEFT, _ENVIRONMENT),
    "episode_correction": (LEFT, "the preprod's undo of a correction; the files leave as corrected"),
    "filed_release": (LEFT, "which choice is newest among the preprod's journeys; production's are all later"),
    "filed_release_history": (LEFT, _JOURNEY),
    "filing_progress": (LEFT, _JOURNEY),
    "idempotency_record": (LEFT, _ENVIRONMENT),
    "image_mark": (REBUILT, "read from the disks"),
    "notification_preference": (LEFT, _ENVIRONMENT),
    "off_catalogue_accepted": (CARRIED, "episodes a person accepted outside the catalogue"),
    "owed": (CARRIED, "what a filed medium still lacks"),
    "owed_lane": (LEFT, _ENVIRONMENT),
    "owed_look": (LEFT, _ENVIRONMENT),
    "pipeline_run": (LEFT, _JOURNEY),
    "plex_gone": (LEFT, "preprod paths Plex is to be told are gone"),
    "playback_now": (LEFT, "what plays as this environment hears it"),
    "plex_device": (REBUILT, "read from Plex"),
    "plex_item_id": (REBUILT, "read from Plex"),
    "plex_link": (LEFT, "made by signing in; read to match accounts"),
    "plex_person": (REBUILT, "read from Plex"),
    "plex_pin": (LEFT, _ENVIRONMENT),
    "plex_watchlist": (REBUILT, "read from Plex"),
    "push_subscription": (LEFT, "a device subscribes to one address"),
    "reclassification": (LEFT, "history; the category chosen is where the folder is, and ``written_file``"),
    "removed_account": (LEFT, _ENVIRONMENT),
    "role": (LEFT, _ENVIRONMENT),
    "role_right": (LEFT, _ENVIRONMENT),
    "role_start": (LEFT, _ENVIRONMENT),
    "run_joiner": (LEFT, _JOURNEY),
    "run_lease": (LEFT, _ENVIRONMENT),
    "run_request": (LEFT, _JOURNEY),
    "schedule_state": (LEFT, _ENVIRONMENT),
    "scrape_decision": (LEFT, "about the preprod's staging"),
    "session": (LEFT, _ENVIRONMENT),
    "shared_plex_profile": (LEFT, "an Admin's setting on this environment's accounts, set again in production"),
    "suggestion_rejection": (CARRIED, "a title a person refused, never to be proposed to them again"),
    "tunnel": (LEFT, _JOURNEY),
    "tunnel_block": (LEFT, _JOURNEY),
    "tunnel_rung": (LEFT, _JOURNEY),
    "viewing": (REBUILT, "read from Plex's history, which each environment imports itself"),
    "written_file": (CARRIED, "what the app wrote in a folder, and a category a person chose"),
}
