# Configuration Reference

Everything an operator can set: the environment variables and the credentials that live in the environment's secrets file,
then every key of the configuration overlays with its type, its default and its meaning. Where the files live, how they are
merged, who owns which key and how the application writes them is [`config-overlay-layout.md`](config-overlay-layout.md);
the environments that each hold a configuration are in [`operations.md`](operations.md).

Nothing here is read from a hard-coded path: storage paths, the staging layout and the categories are all configuration.
The model is strict, so an unknown key is refused at load, and a value out of range is refused with the key's name.

## Where a setting comes from

| Source | Holds | Notes |
| --- | --- | --- |
| The overlays of the configuration directory | Every non-secret setting | JSON5, commented; seeded from `config.example/` by `personalscraper init-config`. |
| The environment's secrets file | Credentials, and a few process switches | `.env` in a checkout, or the file `PERSONALSCRAPER_ENV_FILE` names; read by name, never committed. |
| The process environment | Which environment this is, where the configuration and the secrets are | Set by the PM2 app of a deployed environment. |
| The command line | A choice for one run | `--config`, `--dry-run`, the options of each command ([`commands.md`](commands.md)). |

Secrets never sit in an overlay. Hosts and ports are configuration (`torrent.clients.<name>.host`), not secrets.

## Environment variables

### Which environment, where the files are

| Variable | Meaning |
| --- | --- |
| `PERSONALSCRAPER_ENV` | The environment this process runs in: `dev`, `staging` or `prod`. **It must be set**: an absent or empty value is refused, never read as `prod`. It names the store files in `paths.data_dir` (`library.db`, `acquire.db`, `app.db` for `prod`; `library-staging.db` … for `staging`; `…-dev.db` for `dev`) and drives the isolation rules. An explicit `db_path` in the configuration wins. A data directory may carry a `.tm-environment` marker holding one of these names, and a process of another environment then refuses to load; `dev` and `staging` refuse an unmarked directory, and `staging` also refuses the default `web.stream_key`. |
| `PERSONALSCRAPER_CONFIG` | The configuration directory; second in the resolution order, after `--config`. |
| `PERSONALSCRAPER_ENV_FILE` | The secrets file, loaded **alone** (the process never reads another `.env`). Without it, the checkout's own `.env` is read, after the `.env` beside the configuration directory's parent when `PERSONALSCRAPER_CONFIG` names one: the checkout's file wins for every key it defines and the other only fills the keys it omits. |
| `PERSONALSCRAPER_PM2_NAME` | The PM2 app the web's restart endpoint (`POST /api/v1/config/restart-web`) restarts. Unset, or without `PERSONALSCRAPER_PM2_SUPERVISOR`: the endpoint answers 409, `GET /api/v1/config/status` says `restartAvailable: false`, and the interface offers no button and says the restart is done on the machine. |
| `PERSONALSCRAPER_PM2_SUPERVISOR` | The PM2 app of this environment's supervisor, restarted together with the web when a restart is asked. |
| `PERSONALSCRAPER_LANG` | The language of the messages a person reads (`en` or `fr`), ahead of `LC_ALL`, `LC_MESSAGES` and `LANG`. The default is English. |
| `PERSONALSCRAPER_I18N_STRICT` | `1` makes a missing translation key or placeholder an error instead of a logged degradation. For tests. |

The commands a worker starts receive a few more variables (`PERSONALSCRAPER_RUN_UID`, `PERSONALSCRAPER_TRIAL`); they are
set by the process that spawns the command and are never operator settings. The deploy scripts have their own, documented with
them in [`operations.md`](operations.md): `AUTODEPLOY_INTERVAL`, `TM_GIT_NET_TIMEOUT`, `TM_PROD_CLONE`, `TM_STAGING_CLONE`.

### Credentials and service settings

Which credential activates which provider is fixed in the code (`PROVIDER_CREDS`, `personalscraper/api/_activation.py`):
a provider that the configuration enables and whose **gating** credential is missing fails the boot, loudly. An **optional**
secret never deactivates anything.

| Variable | Used by | Role |
| --- | --- | --- |
| `QBIT_USERNAME`, `QBIT_PASSWORD` | qBittorrent | Gating, both. Host and port are `torrent.clients.qbittorrent.host` and `.port`. |
| `TMDB_API_KEY` | TMDB | Gating. The Bearer token of the v4 API. |
| `TVDB_API_KEY` | TVDB | Gating. |
| `OMDB_API_KEY` | OMDb, IMDb, Rotten Tomatoes | Gating for the three: IMDb and Rotten Tomatoes are façades over OMDb and share its key and its budget. Empty: no ratings backfill. |
| `OMDB_DAILY_LIMIT` | OMDb | Optional. The daily request budget; default 1000 (the free tier). |
| `TRAKT_CLIENT_ID` | Trakt | Gating (application-only authentication). The OAuth user endpoints are out of scope, so no client secret is read. |
| `C411_API_KEY` | c411 | Gating. Its account statistics need the key's « profile (read) » scope. |
| `C411_PASSKEY` | c411 | Optional: the announce passkey used by the seeding consumers. |
| `C411_UPLOAD_API_KEY` | c411 | Optional: the separate key that publishes a torrent (three scopes, fixed at creation: Torznab/RSS read, torrent upload, upload drafts read/write). Absent: nothing is published, the search works. |
| `DRAUPNIRR_API_KEY` | draupnirr | Gating: the account's announce key, which the site also takes as the API key. It is embedded in every `.torrent` URL a search returns: never paste one. The publisher sends with it (the `X-Api-Key` header) and the torrents it makes announce with it: it must be the passkey, never a `drp_` device token. |
| `V3X_API_KEY` | v3x | Gating: a scoped API key with the `torznab` scope. The announce passkey is a different secret and authenticates nothing here. |
| `V3X_PASSKEY` | v3x | Optional: the announce passkey, which the announce URL of a torrent made to be uploaded carries. It authenticates no API call. |
| `V3X_UPLOAD_API_KEY` | v3x | Optional: the separate key that publishes a torrent (scope `upload`), sent as `Authorization: Bearer`. Absent: nothing is published, the search works. |
| `DIGITALCORE_API_KEY` | digitalcore | Gating: sent as the `X-API-KEY` header, in no URL. |
| `DIGITALCORE_PASSKEY` | digitalcore | Optional: the announce passkey, which the announce URL of a torrent made to be uploaded carries. The publisher sends with `DIGITALCORE_API_KEY` (the site has no scope) and publishes nothing without this one. |
| `PLEX_URL` | Plex | The server root; `http://localhost:32400` when unset. |
| `PLEX_TOKEN` | Plex | Gating for the post-dispatch refresh: with it empty the refresh subscriber is not wired and no request is made. Sent as the `X-Plex-Token` header, never logged. Under `web.plex_sign_in_only` it serves the sign-in door alone. |
| `PLEX_TOKEN_KEYS` | the interface's sign-in | Comma-separated Fernet keys that seal the Plex tokens a sign-in keeps (`app.db`). The first encrypts, every one decrypts; to rotate, put the new key first, run `accounts token-key rotate`, then drop the old key. Empty: tokens are not kept. |
| `FCM_SERVICE_ACCOUNT_FILE` | push | The path of the Firebase service-account JSON, the push channel's one secret (mode 600, outside every checkout). Empty: no push is sent. |
| `HEALTHCHECK_URL` | Healthchecks | Gating for `notify.healthchecks`. |
| `YOUTUBE_API_KEY` | trailers | The YouTube Data API key (100 quota units per search, 10 000 a day). Blank: the trailer search falls back to `yt-dlp`'s own search. |
| `YOUTUBE_COOKIES_FILE` | trailers | A Netscape-format `cookies.txt` for `yt-dlp` (mode 600, on APFS-native storage). |
| `YOUTUBE_COOKIES_FROM_BROWSER` | trailers | Alternative: read the cookies from a browser profile (`firefox`, `chrome`, `chromium`, `edge`, `opera`, `brave`, `safari`). |

`.env.example` lists every key the code reads and is checked against it by `scripts/check_env_keys.py` (the test
`tests/test_env_example_completeness.py` runs it); it also keeps `LIBRARY_ANALYZER_MAX_WORKERS`, which no code reads any more,
and a few operator notes (announce URLs and the like) that are documentation only. The interface's secrets page lists the
keys of that file and writes them, never reading a value back.

## The overlays

Each table gives the key, its type, its default and what it does. A key with no default is required. Durations are in
seconds unless the name says otherwise. A `Path` may be relative to the working directory, but `paths.data_dir` must be
absolute in a deployed environment.

### `config.json5` — the master

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `config_version` | int | 1 | The schema version, kept for a future migration. |
| `overlays` | list | the twenty overlays | The overlays to merge, in order. Popped before validation. |

### `paths.json5`

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `paths.torrent_complete_dir` | path | required | Where the download client deposits completed torrents. |
| `paths.staging_dir` | path | required | The staging area, before dispatch. |
| `paths.data_dir` | path | `.data` | The state directory: the stores, the locks, the analysis files. Absolute once `init-config` has run. |

### `disks.json5`

`disks` is a list; `dispatch` files nothing until it holds at least one entry.

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `disks[].id` | string | required | A free identifier matching `^[a-z][a-z0-9_]*$`. |
| `disks[].path` | path | required | The absolute mount path. |
| `disks[].categories` | list | required | The category ids this disk accepts. |
| `disks[].fs_type` | one of `ntfs_macfuse`, `apfs`, `hfsplus`, `exfat`, `ext4`, `unknown` | none | Overrides the filesystem auto-detection; any other value is refused at load rather than degraded to the NTFS-safe `unknown`. See [`storage.md`](storage.md#operator-override). |

### `categories.json5`

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `custom_categories` | list of string | `[]` | Category ids beyond the built-in ones. |
| `categories.<id>.folder_name` | string | required | The category's folder name on disk. Categories of one kind may share one; the settings refuse a folder shared between films, shows and audiobooks. |
| `categories.<id>.aliases` | list of string | `[]` | Other labels the CLI accepts for `--category`. |
| `category_rules[]` | list | the template's | Classification rules, evaluated in order; the first that matches wins. |
| `category_rules[].category` | string | required | The category the rule gives. |
| `category_rules[].applies_to` | `movie`, `tv`, `both` | `both` | The media type the rule applies to. |
| `category_rules[].path_contains` | string | none | A substring of the resolved staging path; case-sensitive. |
| `category_rules[].path_regex` | regex | none | `re.search` on the resolved path; case-sensitive unless `(?i)`. |
| `category_rules[].title_regex` | regex | none | `re.search` on the NFO title, else the file stem. |
| `category_rules[].tmdb_genre_contains` | string | none | A substring of a TMDB genre name, in the scrape language; case-insensitive. |
| `category_rules[].tmdb_keyword` | list of string | none | TMDB keywords; matches when at least one is present (the scraper then asks TMDB for `/keywords`). |
| `anime_rule.enabled` | bool | true | Whether the anime rule runs. |
| `anime_rule.requires_genre_id` | int | 16 | The TMDB Animation genre. |
| `anime_rule.requires_origin_country` | list of string | `["JP"]` | ISO origin-country codes. |
| `anime_rule.maps_to` | string | `tv_shows_animation` | The category it gives. |
| `anime_rule.applies_to` | `movie`, `tv`, `both` | `tv` | The media types it covers. |
| `genre_mapping.tmdb_movies`, `.tmdb_tv`, `.tvdb` | map of genre id → category | `{}` | The category of a genre, per provider. For a series holding several genres of `.tvdb`, the table's first line wins. The table seeded before 2026-12-29 misnumbered TVDB's genres (`personalscraper/conf/genre_table.py`): the loader and the settings screen both read it under the right ids, the lines a person changed kept, with the warning `tvdb_genre_table_renumbered`; the next save writes it so. Any other table is read as written. |
| `genre_mapping.default_movies_category` | string | `movies` | The fallback when no movie genre matches. |
| `genre_mapping.default_tv_category` | string | `tv_shows` | The fallback when no show genre matches. |

`anime` is a declared category for the folders that carry it; it is named and judged as `tv_shows_animation`
([ruling of 2026-12-31](rulings/one-animated-category-2026-12-31.md)).

The category ids and the move rules each family follows are in [`storage.md`](storage.md#move-rules-dispatch).

### `patterns.json5`

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `staging_dirs[].id` | int 0–999 | required | The numeric prefix of the folder; unique. |
| `staging_dirs[].name` | string | required | A kebab-case label; the folder is `<id as 3 digits>-<NAME IN CAPITALS>`. |
| `staging_dirs[].file_type` | string | none | The file type this folder receives (`movie`, `tvshow`, …). |
| `staging_dirs[].role` | `ingest` | none | Exactly one entry must carry `ingest`: the entry point of new downloads. |

### `encoding.json5` — the library's preferences

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `library.video.preferred_codec` | string | `hevc` | The target codec for recommendations. |
| `library.video.fallback_codecs` | list | `["av1"]` | Codecs accepted without a flag. |
| `library.video.rejected_codecs` | list | `["mpeg2", "mpeg4"]` | Codecs always flagged. |
| `library.video.preferred_resolution` | string | `1080p` | The target resolution label. |
| `library.video.max_size_movie_gb` | float | 4.0 | Above this size, re-encoding the movie is advised; it does not limit a download (`acquire.max_film_size_gb` does). |
| `library.video.max_size_episode_gb` | float | 2.0 | Above this size, re-encoding the episode is advised; it does not limit a download (`acquire.max_episode_size_gb` does). |
| `library.audio.profile_priority` | list | `["multi", "vf", "vostfr", "vo"]` | The order of preference of audio profiles. |
| `library.subtitles.required_languages` | list | `["fra"]` | Languages that must be present, as ISO 639-2/T codes (`fra`, `eng`, `jpn`; not `fre`). |
| `library.encoding_rules[]` | list | `[]` | Overrides for specific media. |
| `library.encoding_rules[].criteria.genre`, `.title` | string | none | Case-insensitive substring to match. |
| `library.encoding_rules[].criteria.tmdb_id` | string | none | An exact TMDB id. At least one criterion is required. |
| `library.encoding_rules[].resolution`, `.codec` | string | none | The override; none leaves the preference as it is. |
| `library.encoding_rules[].max_size_gb` | float | none | The size override. |

### `scraper.json5`

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `scraper.language` | string | `fr-FR` | The primary metadata language, in TMDB's BCP-47 form (TVDB calls are mapped to its 3-letter codes). |
| `scraper.fallback_language` | string | `en-US` | Used when `language` has no translation. |
| `scraper.prefer_local_title` | bool | true | Prefer the title in the configured language over the API match's. |
| `scraper.episode_default_name` | string | `Episode` | The prefix of the synthetic title of an episode the provider lacks (`Episode 8`). |
| `scraper.artwork_language` | string | `original` | The language of the posters. `original`: the medium's own first, for a film, a show and a season; then, and for the backgrounds, English, French, no text, any other. An ISO 639-1 code (`fr`, `en`…): that one first for every medium, then the same. |
| `ingest.min_ratio` | float | 0.0 | The seeding ratio a completed torrent needs to be ingested; below it, it stays in the client. 0 disables the threshold. The one floor of the ingest deferral and its lifts: a tracker's `economy.min_ratio` never replaces it. |
| `ingest.force_copy` | bool | false | Always copy, never move, so the client's payload is always preserved. Off, ingest copies while the torrent seeds or a seed obligation lives, and moves otherwise. |
| `sort.verify_seed_pure` | bool | false | The sort step also skips any staging item matching a torrent the triage leaves alone (`seed-pure`), as a defence in depth behind the always-on ingest skip. |
| `fuzzy_match.min_length_ratio` | float (0, 1] | 0.67 | `len(shorter) / len(longer)` under which two titles are rejected before scoring. |
| `fuzzy_match.short_title_length` | int | 10 | The processed length at or below which a title is short. |
| `fuzzy_match.short_title_threshold` | float | 95.0 | The WRatio score a short title needs. |
| `fuzzy_match.long_title_threshold` | float | 90.0 | The WRatio score a longer title needs. |

`process_clean.verify_seed_pure` is a model field reserved and not enforced; it has no overlay, stays `false`, and no settings screen offers it.

### `thresholds.json5`

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `thresholds.min_free_space_staging_gb` | int | 20 | The free space the staging disk needs before ingest. |
| `thresholds.min_free_space_disk_gb` | float | 100 | The free space a storage disk needs before dispatch files onto it. |
| `thresholds.circuit_breaker_threshold` | int | 5 | Consecutive errors that open an API client's circuit breaker. |
| `thresholds.circuit_breaker_cooldown` | int | 300 | Seconds before an open breaker lets a call through; a web request waits 60 at most ([`pipeline-internals.md`](pipeline-internals.md#circuit-breaker)). |

### `trailers.json5`

The trailer step is off by default. Every key of the `trailers` section (languages, the search query, the file filters, the
retry schedule, the circuit breakers, the YouTube quota, the `yt-dlp` options, the step's duration cap, the seasons and the
library check) is documented with its default in [`trailers.md`](trailers.md#configuration).

### `indexer.json5`

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `indexer.db_path` | path | derived | The library database; derived as `paths.data_dir / library[-<env>].db`. It must not sit on an external or macFUSE mount. |
| `indexer.scan.budget_seconds` | int | 1800 | The hard time cap of a scan run. |
| `indexer.scan.checkpoint_every_n_files` | int | 100 | A checkpoint is written every N files. |
| `indexer.scan.max_workers_total` | int | 4 | The scan's parallel workers. |
| `indexer.scan.n_strikes_for_softdelete` | int | 3 | Missed scans before a file is soft-deleted. |
| `indexer.scan.read_rate_mb_per_sec` | float | none | An I/O throttle; none is unlimited. |
| `indexer.scan.drop_indexes_during_full_scan` | bool | true | Drop and rebuild the non-primary indexes around a full cold scan. |
| `indexer.scan.paranoia_window_seconds` | int | 86400 | The look-back of the quick mode's paranoia branch. |
| `indexer.drift.merkle_delta_freeze_threshold` | float | 0.5 | A scan halts when the Merkle delta exceeds this fraction (a bulk restore); 1.0 disables the freeze. |
| `indexer.post_dispatch_maintenance.enabled` | bool | true | Run the index maintenance automatically after a dispatch. |

The scan modes, the drift policy and the budgets are in [`indexer.md`](indexer.md) and [`storage.md`](storage.md#scan-budgets).

### `acquire.json5`

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `acquire.db_path` | path | derived | The acquisition database (`paths.data_dir / acquire[-<env>].db`). A WAL-unsafe filesystem is refused. |
| `acquire.cadence.tiers[]` | list | Hot / Warm / Cold | The search cadence by age of a wanted item. Past the last tier the item keeps its interval. A film out for less than 180 days is searched every day at least, whatever its tier. |
| `acquire.cadence.tiers[].max_age_hours` | int | required | The age up to which the tier applies, ascending. |
| `acquire.cadence.tiers[].interval_minutes` | int | required | The minutes between two searches in this tier. From twelve hours on, an item is due an hour before the interval ends, so that the pass of the same minute a day or a week later takes it. |
| `acquire.cadence.cutoff_days` | int | 30 | The age at which a season still not found is split into its episodes, each searched by itself, and at which the missing episodes of a season held for the most part, still not found, are searched as the whole season; no request is abandoned for its age. It must exceed the last tier's age in days. |
| `acquire.bandwidth.per_torrent_down`, `.per_torrent_up` | bytes/s, or a string such as `"5MB"` | none | Per-torrent caps. Zero is refused: it is not the "unlimited" sentinel. |
| `acquire.bandwidth.global_down`, `.global_up` | bytes/s | none | Caps applied to the client as a whole; none leaves the client's own setting alone. |
| `acquire.accepted_audio` | list of `"VF"`, `"VOSTFR"`, `"VO"`, at least one | `["VF"]` | The audio a release must carry to be taken, for a follow whose quality profile lists none. `VF` is French audio: a French mark in the name (MULTI, VFF, VFQ, VFI, VF2, VOF, TRUEFRENCH, FRENCH, a bare VF), a tracker label proven French, or, for an untagged release, a medium whose original language is French. `VOSTFR` is French subtitles only (VOSTFR, SUBFRENCH), `VO` the original version (VO, a bare VOST). Anything else is refused by the hard filter, and a search that refuses every release on it says so. |
| `acquire.min_resolution` | `"any"`, `"720p"`, `"1080p"`, `"2160p"` | `"1080p"` | The lowest resolution a release may have, for a follow that sets none: one of the five keys of the general quality profile, with `accepted_audio` beside them, read again without a restart and edited in the settings alone. A follow may set its own, lower or higher, for itself; among several followers the highest applies, and one who chose none counts for this one. `any` refuses no resolution. The [ruling of 2027-01-02](rulings/general-quality-profile-2027-01-02.md). |
| `acquire.accepted_sources` | list of `"BluRay"`, `"WEB-DL"`, `"WEBRip"`, `"HDTV"`, `"DVDRip"`, at least one | all five | The sources accepted, for a follow that keeps to none of its own. A release is refused only when its name states another one; all five refuse nothing. A list a follow chooses itself also refuses a name that states no source. |
| `acquire.accepted_codecs` | list of `"x265"`, `"x264"`, `"AV1"`, at least one | `["x265", "x264"]` | The video codecs accepted, read the same way: AV1 is refused, a name that states no codec is taken. |
| `acquire.preferred_source` | `"ranking"`, or one of the five sources | `"ranking"` | The source put first among the releases accepted; `ranking` leaves the order to `ranking.json5`. |
| `acquire.preferred_codec` | `"ranking"`, `"x265"`, `"x264"`, `"AV1"` | `"x265"` | The video codec put first among the releases accepted; `ranking` leaves the order to `ranking.json5`. |
| `acquire.max_episode_size_gb` | number above zero | 3 | The size above which no release of an episode is taken, in decimal gigabytes (`1.5` is 1 500 000 000 bytes); the interface tells sizes in binary gigabytes (« Gio »), but a ceiling as it was set: a search that refuses a release for its size says « 15 Go ». A hard filter of the search, of the grab's own choice and of a release a person picks; a release whose tracker states no size is refused too. It never lets through what the quality profile refuses. A search it refuses whole stays pending and says so (`over_size`); it is due again as soon as the ceiling of what it asks is raised. A double or a triple episode, spelled in the name (`S01E05E06`, `S01E05-E07`), may weigh the ceiling for each; a name that lists more than three, or does not spell them, is held to one episode's in all. The [ruling of 2026-12-30](rulings/size-ceilings-2026-12-30.md). |
| `acquire.max_film_size_gb` | number above zero | 15 | The same for a film. The whole torrent counts, since all of it is downloaded: a collection weighs the collection. |
| `acquire.max_season_size_gb` | number above zero | 50 | The same for a whole season. A pack of several seasons is refused whatever it weighs. |
| `acquire.freeleech_only_trackers` | list of tracker names | `[]` | The trackers, by their `tracker.providers` name, of which only a release the tracker itself states freeleech is taken. A release it states counted is refused, and so is one it says nothing of: unknown is never free. The same hard filter as above (`not_freeleech`). Names are lowercased; a name that is no configured tracker is refused at load. |
| `acquire.prefer_low_ratio_cost` | boolean | `false` | Among releases of one quality for the profile (resolution, language, channels, high dynamic range and 3D), take freeleech first, then the lightest; between releases of one weight, or copies of one release, the tracker whose ratio stands best (`economy` of its `tracker.providers` block against its last reading) decides. The ranking's freeleech and silverleech bonuses then count for nothing, so cost never lifts a lesser quality. A release of unknown cost is never free; a tracker's comfort moves releases only when every cost and standing among them is read. Refuses nothing (`acquire/cost_order.py`). `scripts/replay_ratio_pick.py` replays it over the stored candidates. |

### `metadata.json5` and `providers.json5`

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `metadata.priorities.episode_scraping` | map name → int | `{}` | The order of the providers an episode is fetched from; lower wins. |
| `metadata.episode_scraping_policy.lock_to_series_provider` | bool | true | An episode is scraped from the provider that owns the series. |
| `metadata.episode_scraping_policy.allow_synthetic_rename_on_unmatched` | bool | false | Rename an episode no provider matched to a synthetic title. Read by the staging scrape only: the library rescrape never invents a name. |
| `metadata.season_pack_policy.enabled` | bool | true | Recognise season packs by name. |
| `metadata.season_pack_policy.markers` | list of string | the template's | The name markers of a pack (`integrale`, `complete`, `coffret`, …). |
| `providers.<Capability>` | map name → int > 0 | `{}` | The provider registry's chain, per capability: `Searchable`, `MovieDetailsProvider`, `TvDetailsProvider`, `EpisodeFetcher`, `RatingProvider`, `ArtworkProvider`, `KeywordProvider`, `VideoProvider`, `RecommendationProvider`, `IDValidator`. Lower is tried first. An unknown section is refused. |

`providers.<Capability>` and `metadata.priorities` owe no restart. The web and the supervisor take a saved
`providers` section at the next use, whole, the calls under way finishing with the former one; a section that cannot be
read or that the registry refuses (missing key, unknown provider, empty chain, orphan of a locked capability) is logged
and the former one stands. A save from the settings that changes the section into one a start would refuse is refused
itself (`configuration.invalid`, the registry's own codes), with the keys read from the env file as it is now.

IMDb and Rotten Tomatoes feed ratings and id validation only; they never scrape a title. How the registry resolves a
capability is [`architecture.md`](architecture.md#provider-registry). A locked capability (artwork, keywords, videos) is
served only by a provider that owns the match's id.

### `torrent.json5`

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `torrent.active` | string | `""` | The client used: `qbittorrent`, the only one implemented. |
| `torrent.clients.<name>.enabled` | bool | true | Whether the client is configured. |
| `torrent.clients.<name>.host` | string | `localhost` | The client's host. |
| `torrent.clients.<name>.port` | int | 8080 | The client's port. |
| `torrent.clients.<name>.scope` | object | none | The part of a **shared** client this instance owns (a sandbox environment): `category`, `download_root`, `instance_tags` (default `["tm-preprod"]`; `seed-pure` and `seed-only` are refused there), `ratio_tag` (default none: the tag of the torrents kept for the ratio alone, `rwk-` and the environment's name) and the deprecated `v0_seed_pure` (default true). |
| `torrent.clients.<name>.production_scope` | object | none | Production's share of a client it shares with sandboxes: the whole client less their categories. `sandbox_categories` (required), `instance_tags` (default `["tm-prod"]`) and `ratio_tag` (default none, as in `scope`). Refused in `staging` and `dev`, and beside `scope`. v1's processes refuse to start in `prod` on a client without it. |
| `torrent.clients.<name>.sandbox_categories` | list | `()` | On an unscoped instance only: the sandboxes' categories, whose hashes it refuses to grab. Refused on a scoped instance. |

How the scopes keep the environments apart is [`operations.md`](operations.md#the-three-environments).

### `tracker.json5` and `ranking.json5`

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `tracker.providers.<name>.enabled` | bool | false | Switches a tracker (`c411`, `draupnirr`, `v3x`, `digitalcore`). It stays inactive until its gating credential is also present. |
| `tracker.providers.<name>.cross_seed` | bool | false | Whether the tracker takes part in cross-seeding. |
| `tracker.providers.<name>.accepts_uploads` | bool | false | Opt-in: the operator uploads to this tracker. |
| `tracker.providers.<name>.economy.target_ratio` | float | required | The ratio the seeding loop works toward; at least `min_ratio` and `account_min_ratio`. |
| `tracker.providers.<name>.economy.min_ratio` | float | 1.0 | Each torrent's floor, snapshotted on its seed obligation: the obligation is met when the torrent's own ratio reaches it plus the 0.1 margin, or at `min_seed_time`. It serves that rule alone: neither the ingest's deferral (`ingest.min_ratio`) nor the account's standing (`account_min_ratio`) reads it. |
| `tracker.providers.<name>.economy.account_min_ratio` | float or null | null | The ACCOUNT's floor: the tracker's standing reads `under_floor` when the account's ratio is below it. Absent: no account floor is written, and no `under_floor` is ever given. Finite, at least 0, at most `target_ratio`. |
| `tracker.providers.<name>.economy.seed_time_only` | bool | false | An obligation of this tracker is met by `min_seed_time` alone; no ratio meets it. Snapshotted on each obligation when it is written: changing it later leaves existing obligations under the rule they were written with (a row written before the rule was recorded reads the tracker's economy as it is now). |
| `tracker.providers.<name>.economy.min_seed_time` | duration | required | `"72h"` and the like (`s`, `m`, `h`, `d`, `w`), or integer seconds. |
| `tracker.providers.<name>.economy.hit_and_run_grace` | duration | 0 | The grace after a download before a hit-and-run counts. |
| `tracker.providers.<name>.economy.hit_and_run_min_downloaded` | float in ]0, 1] | absent | The part downloaded from which a torrent owes its seeding although it never completed (digitalcore: 0.1). Absent: only a completed download owes. A dead download at or above it that is not met stays in the client instead of being replaced, and removing it by hand is recorded as breaking the obligation. |
| `tracker.providers.<name>.economy.alert_threshold` | float or null | 1.2 | A ratio alert under this value; null switches it off. Absent applies 1.2, also with no economy block. |
| `tracker.priority` | list | `[]` | The order the trackers are searched and preferred. An enabled tracker the list leaves out is searched after the listed ones, in the file's order of `providers`, and the boot logs one line naming them (`tracker_unlisted_in_priority`); only `enabled: false` switches a tracker off. |
| `tracker.priority_by_media_type` | map `movie`/`tv` → list | `{}` | A different order for one media type. |
| `ranking.criteria[]` | list | the template's | The scoring of a result. Each criterion: `field` (`resolution`, `codec`, `format`, `audio`, `language`, `source`, `seeders`, `provider`), `weight` (default 1.0) and either `values` (a token → score map) or `thresholds` (`[{at, score}]`, with `prefer: higher` or `lower`). The size gives no point: of the releases of one quality (resolution, language, channels) the lightest goes first, whatever its video codec, container, source or audio codec, a 5.1 before a stereo ([the ruling](rulings/lightest-same-quality-2026-12-30.md), [completed](rulings/same-quality-any-codec-2027-01-01.md)). Only the `resolution` and `language` points and the freeleech bonus place one quality before another; the other criteria act at one weight, between qualities of equal points and between copies of one release, and `resolution` and `source` still say what a replacement betters. Language marks the map scores alike are one language. A `size` criterion of an older file is left out. An `audio` codec the map does not name scores as the nearest it names (E-AC3 as AC3, FLAC as DTS-HD). A `MULTI` whose name states Quebec's dubbing alone scores as `VFQ`; one that states France's takes the better of `MULTI` and `VFF`. |
| `ranking.bonuses.freeleech`, `.silverleech` | int | 10, 5 | Added when a result is freeleech or silverleech. |
| `ranking.min_seeders` | int | 1 | A release with fewer seeders is excluded. |

The seeding obligations the economy block carries, and how the application reads them, are in
[`config-overlay-layout.md`](config-overlay-layout.md#the-tracker-economy-block).

### `notify.json5`

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `notify.healthchecks.enabled` | bool | false | Switch the Healthchecks dead-man's-switch: a pipeline run pings `HEALTHCHECK_URL` at its start, on success and on failure; the pings are fail-soft. |
| `push.fcm.web.api_key`, `.auth_domain`, `.project_id`, `.messaging_sender_id`, `.app_id`, `.vapid_key` | string | none | The web push's Firebase client values and VAPID key. All public (they ship in the interface's bundle): none is a secret. Empty: the interface cannot obtain a push token. |

### `watch_seed.json5`

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `cross_seed.enabled` | bool | false | The kill-switch of the whole cross-seeding engine (per completion and sweep). |
| `cross_seed.max_searches_per_day` | int | 250 | The daily quota; one unit is one torrent's search, whatever the number of trackers. The day is the local calendar day. |
| `cross_seed.min_delay_between_searches_s` | seconds | 30 | The throttle between two searches, shared by every process. |
| `cross_seed.exclude_recent_search_days` | int | 3 | A torrent searched within this many days is skipped. |
| `cross_seed.verify_timeout_s` | seconds | 900 | How long to wait for the client to recheck an injected cross-seed; a check still running at the deadline rejects it (`verify_timeout`), one finished under 100 % is rejected at once (`recheck_failed`). |
| `rwk.mode` | string | `off` | RWK (`docs/features/rwk/DESIGN.md`): `off` searches and downloads nothing, `trial` says what it would take, `on` takes. Read live. |
| `rwk.trackers.<name>.enabled` | bool | false | Whether RWK searches and takes on `c411`, `v3x` or `draupnirr`. Read live. |
| `rwk.trackers.<name>.batch` | int | 10 | The most torrents RWK takes from that tracker in 24 hours (1 to 50). Read live. |
| `rwk.disk_ceiling_gb` | GiB | 100 | The most RWK's ratio torrents may take, every tracker and every environment of the shared client together. Read live. |
| `rwk.free_space_floor_gb` | GiB | 150 | The free space RWK must leave on its disk. Read live. |
| `rwk.download_dir` | path | none | Where the ratio torrents arrive; absolute, and refused when it meets the completed downloads or the staging area. Read live. |
| `watch.enabled` | bool | false | The supervisor's watcher: fires a run when downloads complete. |
| `watch.poll_interval_s` | seconds | 60 | The seconds between two watcher polls. |
| `watch.debounce_s` | seconds | 60 | The grace delay, counted only while nothing is downloading; a new download resets it. |
| `watch.safety_net_hours` | hours | 24 | With no successful run for this long, a safety-net run fires regardless of the debounce. |

### `pipeline.json5`

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `pipeline.tunnels.enabled` | bool | false | Tunnels replace the batch run: one release is carried from its completion to its Plex match. Off, the batch path stays the pipeline. |
| `pipeline.tunnels.max_parallel` | int ≥ 1 | 2 | How many tunnels run at once; the others wait. |
| `pipeline.tunnels.settle_s` | seconds | `watch.debounce_s` | How long a completed release stays still before its tunnel starts. |

### `schedules.json5`

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `schedules.enabled` | bool | false | The switch of the whole scheduler: the supervisor fires the jobs only while it is on. |
| `schedules.jobs.<id>.enabled` | bool | the environment's default | Switches one job. |
| `schedules.jobs.<id>.cron` | string | the environment's default | A five-field cron, in the machine's local time. |

The job ids, their default cadence per environment and which of them are heavy are in
[`operations.md`](operations.md#scheduling).

### `playback.json5`

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `playback.record` | bool | true | The supervisor hears the Plex server, records the viewings and imports the server's history. Off, nothing is asked of Plex for it. |
| `playback.keep_days` | int ≥ 1 or null | null | How long a viewing is kept; `null` keeps everything, the server's whole history included. |
| `playback.remote` | bool | true | The remote acts: commands, « Lire sur », the queue, ending a playback. `false` hides everything of it; read at the web process's start. |
| `playback.remote_devices` | list of Plex identifiers or null | null | The devices that may be commanded. `null`: every device Plex announces, in `prod` and `staging`, and **none** in `dev`, where automated trials run beside the real Plex server. `personalscraper remote-devices` prints the identifiers. |

`web.plex_sign_in_only` wins: with it nothing is heard. What is asked of Plex, and how often:
[`plex-playback-api.md`](plex-playback-api.md).

### `web.json5`

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `web.enabled` | bool | true | The kill-switch of the web server: off, `personalscraper web` exits at once. |
| `web.host` | string | `127.0.0.1` | The bind address; the reverse proxy reaches it there. |
| `web.port` | int | 8710 | The TCP port. Each environment has its own ([`operations.md`](operations.md#the-three-environments)). |
| `web.redis_url` | string | `redis://127.0.0.1:6379/0` | The Redis that relays the events to the interface. |
| `web.stream_key` | string | `personalscraper:events` | The Redis stream's key; each environment needs its own, and `staging` refuses the default. |
| `web.stream_maxlen` | int | 10000 | The entries the stream keeps. |
| `web.session_idle_days` | int > 0 | 30 | A session ends after this many days unused; each use renews it. |
| `web.cookie_secure` | bool | true | The session cookie carries the `Secure` flag (HTTPS only). |
| `web.plex_forward_url` | string | none | Where plex.tv sends the sign-in window once the person confirms: the interface's public address. Configuration only, never derived from a request. `web` refuses to start without it under `prod` and `staging`. |
| `web.plex_sign_in_only` | bool | false | `PLEX_TOKEN` serves the Plex sign-in alone: the door keeps its server client and its vault, and the post-dispatch section refresh, the deletion's refresh and empty-trash, the match correction and the tunnels' match rung, the lift and dependency probes and `plex-guard` get no client. The dependencies page then says « sign-in only » for Plex. For an environment on a copy of the production library that shares the production Plex server (the K9 rehearsal's preprod). Without a `PLEX_TOKEN` it changes nothing: no server, no sign-in. |
