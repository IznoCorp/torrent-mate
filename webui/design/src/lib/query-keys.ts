// THE CACHE'S KEYS — one name for each answer the server gives, wherever it is read or refreshed.
//
// A key is the operation's address, then what was asked of it. A read, the act that refreshes it and the server's
// event that does each wrote the address again: one letter apart, and a list stays old with nothing said.
//
// An answer read and refreshed in one file alone keeps its key there. The addresses stay written out, one a line:
// the relay's guard (`tests/http_v1/test_event_rights.py`) reads them here.

/** The roster of the accounts. */
export const ACCOUNTS_KEY = ["/api/v1/accounts"] as const;
/** The torrents the client holds. */
export const DOWNLOADS_KEY = ["/api/v1/acquisition/downloads"] as const;
/** The follows. One show's completeness is read under it, its title and « completeness » after. */
export const FOLLOWS_KEY = ["/api/v1/acquisition/followed"] as const;
/** The journeys, one ladder under its id. */
export const JOURNEYS_KEY = ["/api/v1/acquisition/journeys"] as const;
/** The seeding obligations. */
export const OBLIGATIONS_KEY = ["/api/v1/acquisition/obligations"] as const;
/** The releases found, under the title asked, its units and its follow. */
export const RELEASES_KEY = ["/api/v1/acquisition/releases"] as const;
/** What the acquisition is doing. */
export const ACQUISITION_STATUS_KEY = ["/api/v1/acquisition/status"] as const;
/** The suggestions. */
export const SUGGESTIONS_KEY = ["/api/v1/acquisition/suggestions"] as const;
/** The queue: what is in progress and what waits for a person. */
export const QUEUE_KEY = ["/api/v1/acquisition/to-handle"] as const;
/** Who is signed in, and their rights. */
export const ACCOUNT_KEY = ["/api/v1/auth/me"] as const;
/** The accesses the account gave its assistants. */
export const ACCESSES_KEY = ["/api/v1/auth/assistant-accesses"] as const;
/** The account's open sessions. */
export const SESSIONS_KEY = ["/api/v1/auth/sessions"] as const;
/** The ranking's own file. */
export const RANKING_FILE_KEY = ["/api/v1/config/files/ranking.json5"] as const;
/** The settings' catalogue, with the values in force. */
export const SETTINGS_KEY = ["/api/v1/config/schema"] as const;
/** Which secrets are set, never a value. */
export const SECRETS_KEY = ["/api/v1/config/secrets"] as const;
/** Whether the settings are valid and applied. */
export const SETTINGS_STATUS_KEY = ["/api/v1/config/status"] as const;
/** The identifications to settle, and those settled. */
export const DECISIONS_KEY = ["/api/v1/decisions/"] as const;
/** The library's categories, with their counts. */
export const CATEGORIES_KEY = ["/api/v1/library/categories"] as const;
/** The identifiers several folders hold. */
export const SAME_ID_KEY = ["/api/v1/library/duplicates"] as const;
/** What is owned but incomplete. */
export const INCOMPLETE_KEY = ["/api/v1/library/incomplete"] as const;
/** Where each letter or month starts in the listing: the listing's own question after it. */
export const LIBRARY_INDEX_KEY = ["/api/v1/library/index"] as const;
/** The listing. Its query, category, sort and reversal follow. */
export const LIBRARY_ITEMS_KEY = ["/api/v1/library/items"] as const;
/** Whether a title is held, each title under it. */
export const MEMBERSHIP_KEY = ["/api/v1/library/membership"] as const;
/** The maintenance actions. */
export const MAINTENANCE_ACTIONS_KEY = ["/api/v1/maintenance/actions"] as const;
/** The journal of what was deleted or replaced. */
export const DESTRUCTIVE_LOG_KEY = ["/api/v1/maintenance/destructive-log"] as const;
/** The disks. */
export const DISKS_KEY = ["/api/v1/maintenance/disks"] as const;
/** The state of the index. */
export const INDEX_HEALTH_KEY = ["/api/v1/maintenance/index-health"] as const;
/** What holds the pipeline. */
export const LOCKS_KEY = ["/api/v1/maintenance/locks"] as const;
/** What is still owed to a medium already filed. */
export const OWED_KEY = ["/api/v1/maintenance/owed"] as const;
/** The scheduled passes. */
export const SCHEDULERS_KEY = ["/api/v1/maintenance/schedulers"] as const;
/** The media's sheets, under their provider and id. */
export const SHEETS_KEY = ["/api/v1/media"] as const;
/** The seasons read of a sheet, under its provider and id: what is held, on its way and missing. */
export const SEASONS_KEY = ["/api/v1/media/seasons"] as const;
/** The cross-seed of the media held. */
export const MEDIA_CROSS_SEED_KEY = ["/api/v1/media/cross-seed"] as const;
/** What plays on the Plex server now. */
export const PLAYBACK_NOW_KEY = ["/api/v1/playback/now"] as const;
/** The history of viewings, and its filters. */
export const VIEWINGS_KEY = ["/api/v1/playback/viewings"] as const;
/** Who saw a medium. */
export const MEDIUM_VIEWINGS_KEY = ["/api/v1/media/viewings"] as const;
/** The devices of the remote, and one's controls. */
export const REMOTE_KEY = ["/api/v1/remote/devices"] as const;
/** The notices. */
export const NOTICES_KEY = ["/api/v1/notices"] as const;
/** Which notifications the account takes. */
export const PREFERENCES_KEY = ["/api/v1/notifications/preferences"] as const;
/** What a device needs to receive notifications. */
export const PUSH_CONFIGURATION_KEY = ["/api/v1/notifications/web-config"] as const;
/** The runs, one under its id. */
export const HISTORY_KEY = ["/api/v1/pipeline/history"] as const;
/** What the pipeline is doing. */
export const PIPELINE_KEY = ["/api/v1/pipeline/status"] as const;
/** The media in the staging area. */
export const STAGING_KEY = ["/api/v1/staging/media"] as const;
/** The quarantine. */
export const QUARANTINE_KEY = ["/api/v1/staging/quarantine"] as const;
/** The outside services TorrentMate calls. */
export const DEPENDENCIES_KEY = ["/api/v1/system/dependencies"] as const;
/** TorrentMate's own services. */
export const SERVICES_KEY = ["/api/v1/system/services"] as const;
/** The general quality profile, which every acquisition starts from. */
export const GENERAL_PROFILE_KEY = ["/api/v1/acquisition/general-profile"] as const;
/** The trackers. */
export const TRACKERS_KEY = ["/api/v1/trackers"] as const;
/** The trackers' accounts, day by day. */
export const LEDGER_KEY = ["/api/v1/trackers/ledger"] as const;
/** What the downloads cost in ratio. */
export const RATIO_COSTS_KEY = ["/api/v1/trackers/ratio-costs"] as const;
/** The room the ratio torrents take (RWK). */
export const RATIO_KEEPER_KEY = ["/api/v1/trackers/ratio-keeper"] as const;
export const RATIO_PASS_KEY = ["/api/v1/trackers/ratio-keeper/pass"] as const;
/** What each torrent gives back. */
export const YIELDS_KEY = ["/api/v1/trackers/yields"] as const;
/** The people a sheet names, and their titles. */
export const PEOPLE_KEY = ["/api/v1/people"] as const;
/** The studios and networks, and their titles. */
export const STUDIOS_KEY = ["/api/v1/studios"] as const;
/** The sagas, and their films. */
export const SAGAS_KEY = ["/api/v1/sagas"] as const;
