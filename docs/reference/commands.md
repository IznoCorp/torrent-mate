# Commands Reference

The command line of the engine: the `personalscraper` executable (alias `torrentmate`), one Typer application. This
page lists every command, what it does, what it touches and its options. `personalscraper <command> --help` is the
authority for the exact flags and prints each in the interface's own language; the table of commands is generated from
the application and reviewed against the code, so a command added to the application is added here.

A command is either a step of the pipeline, a library or acquisition operation, or an operation of the processes around
the pipeline (the web server, the supervisor). The processes and how they are deployed are in
[`operations.md`](operations.md); the module map is in [`architecture.md`](architecture.md).

## Global options

They go **before** the command: `personalscraper --config /path/to/config run`.

| Option | Effect |
| --- | --- |
| `--config`, `-c PATH` | The configuration directory, ahead of `PERSONALSCRAPER_CONFIG` and `./config/` ([`config-overlay-layout.md`](config-overlay-layout.md)). |
| `--verbose`, `-v` | DEBUG logging. Use it to debug one step, not for a run. |
| `--quiet`, `-q` | No console output. |
| `--format`, `-f rich\|plain\|json` | The console format (`rich` by default). Anything else exits with code 2. |
| `--version` | Print the version and exit. |

Every command but `init-config` and `config …` loads the configuration first; a missing or invalid one exits with code 2.
The environment is `PERSONALSCRAPER_ENV` (`dev`, `staging` or `prod`; never read as prod when absent): it names the stores
a command opens ([`config-overlay-layout.md`](config-overlay-layout.md)).

Most `library-*` maintenance commands also take their own `--config`/`-c` (and some `--db`) to point at a configuration or
a store other than the loaded one.

## Side effects

| Mark | Meaning |
| --- | --- |
| read-only | Touches nothing on disk or in a store. |
| FS | Modifies files or folders under staging or on the storage disks. |
| DB | Writes a SQLite store (`library.db`, `acquire.db` or `app.db`). |
| network | Calls an external service (TMDB, TVDB, qBittorrent, a tracker, Plex). |

A command that changes data through `--apply` is a **preview by default** and says so: run it without `--apply` first.

## The pipeline

The nine steps run in this order, as `personalscraper run`, and each is also a command (`ingest`, `sort`, `clean`,
`scrape`, `cleanup`, `enforce`, `verify`, `trailers`, `dispatch`). The steps are idempotent: a second run over what is
processed changes nothing ([`pipeline-internals.md`](pipeline-internals.md)). Each takes `--dry-run`.

| Command | Step | What it does | Touches |
| --- | --- | --- | --- |
| `ingest` | 1 | Copies the completed torrents of the download client into the staging area (a copy, not a move); the torrents already ingested are skipped. | FS, network |
| `sort` | 2 | Sorts the ingested files into the category folders of staging and sanitises their names. | FS |
| `clean` | 3 | Re-cleans polluted folder names and removes fuzzy duplicates. Skipped when no name is polluted. | FS |
| `scrape` | 4 | Fetches the metadata and the artwork from TMDB and TVDB, writes the NFOs. Options: `--interactive`/`-i`, `--movies-only`, `--tvshows-only`. Fast-skips a staging area that is complete. | FS, network |
| `cleanup` | 5 | Removes the empty folders left by the scrape. | FS |
| `enforce` | 6 | Applies the staging conventions: sanitises names, validates the structure. Options: `--check NAME`, `--list-checks`. | FS |
| `verify` | 7 | The quality gate before dispatch: judges every staged folder and blocks the ones that fail; the verify step of the pipeline and the tunnels' dispatch rung run read-only (`fix=False`). Options: `--check NAME`, `--list-checks`, `--movies-only`, `--tvshows-only`. | FS |
| `trailers` | 8 | A step of the run; standalone it is the `trailers` group below. | FS, network |
| `dispatch` | 9 | Files the verified folders on the disks (replace for movies, merge for shows, free-space choice). Option: `--no-post-maintenance` skips the index maintenance after a move. Runs verify first to obtain its list. | FS, DB |

`process` runs the composite `clean` + `scrape` + `cleanup` (`--dry-run`, `--interactive`/`-i`).

### `run`

The whole pipeline, `ingest` to `dispatch`.

| Option | Effect |
| --- | --- |
| `--dry-run` | Preview every step. |
| `--interactive`, `-i` | Ask on an ambiguous scrape match. Refused while a supervisor holds its lease (a queued run has no terminal). |
| `--skip-trailers` | Skip the trailers step. |
| `--continue-on-trailer-error` | Go on to dispatch when the trailers step errors. |
| `--no-post-maintenance` | Skip the index maintenance that follows a move. |
| `--headless`, `--no-console` | No console output (cron, CI); pushes are still sent. |
| `--detach` | With a live supervisor: queue the run and return at once instead of following it. Without one it is ignored with a notice. |
| `--trigger-reason` | Hidden. Attributes the run in its history: `completion`, `safety_net`, `manual`, `web` or `scrape-resolve`; empty is unlabelled. Any other value is refused. |

**Two ways to run.** While a **supervisor's lease is live** (`app.db`), `run` does not run in its own process: it asks the
supervisor through the queue and follows the run to its end ([`architecture.md`](architecture.md#concurrency-the-writer-hold-and-the-lease)).
With no live lease it runs here, holding the lease for its life; a second run exits with code 1. A lease whose state cannot be read
exits with code 1 rather than guess.

**Sentinel files** in `paths.data_dir`: `pipeline.pause` makes a running pipeline pause at the next step boundary
(and the supervisor admit no run) until it is removed; `watcher.paused` stops the watcher half of the supervisor from
starting runs on completions.

## Library: the index

The index ([`indexer.md`](indexer.md)) is the table of what the disks hold. A scan fills it; the other commands read it,
repair it or reconcile it with the disks.

| Command | What it does | Touches |
| --- | --- | --- |
| `library-index` | A scan of the storage disks into `library.db`; prints a JSON summary. `--mode full\|quick` (quick short-circuits on the Merkle roots and directory mtimes), `--disk`, `--budget`/`--no-budget`, `--backfill-streams`, `--dry-run`, `--wait-for-lock SECONDS`, `--confirm-bulk-change` (overrides the bulk-restore freeze guard), `--rebuild` (quarantines a corrupt database and rebuilds), `--replaced` with `--disk` (a new disk stands in the place of a dead one: [`operations.md`](operations.md#back-from-a-backup)). | DB |
| `library-scan` | The visible alias of `library-index --mode full` (`--disk`/`-d`, `--dry-run`). | DB |
| `library-status` | The summary of the latest completed scan. | read-only |
| `library-refresh-path PATH…` | A targeted reconciliation after a **manual** rename, move or delete of folders (`--dry-run`). | DB |
| `library-verify` | Re-stats every indexed file and queues the mismatches for repair (`--disk`, `--budget`, `--no-enqueue`). | DB |
| `library-reconcile` | Detects index ↔ filesystem divergences without a rescan, read-only by default. `--scope` (repeatable: `merkle`, `dispatch_path`, `enrich`, `release`, `season`, `item`, `path_missing`), `--enqueue-repairs`, `--clean-fk-orphans`, `--read-only`/`--dry-run`. | DB with `--enqueue-repairs` |
| `library-repair` | Drains the repair queue within a time budget (`--budget`, default 60 s; `--dry-run`). | FS, DB |
| `library-doctor` | Health checks on the index: repair queue length, outbox lag, canonical-provider coverage, stuck scans, videos cut, damaged or far shorter than their film, among the files the index points at, filings the library has not finished reading, videos with no track read (`--repair-queue-threshold`, `--outbox-lag-threshold-s`, `--canonical-threshold-pct`, `--stuck-scan-threshold-s`). `--read-videos` reads every video in place instead, several hours: one line for each that is not whole, with what is wrong. | read-only |
| `library-gc` | Garbage-collects the old `index_outbox` rows that are done (`--older-than-days`, default 30; `--dry-run`); each drain does it at 30 days. | DB |
| `library-ghost-audit` | Audits the disks for NTFS-via-macFUSE ghost directory entries (`--disk`). | read-only |
| `library-catalogue-refresh` | Refreshes the aired-episodes catalogue of the shows that are due, at most `--max` (default 50). | DB, network |

## Library: repairs of the data

Each repair prints what it would change and writes only with `--apply`.

| Command | What it repairs |
| --- | --- |
| `library-init-canonical` | Fills `canonical_provider` and seeds `external_ids_json` from the NFOs (`--dry-run`). Run it once after the first scan ([`external-ids-flow.md`](external-ids-flow.md)). |
| `library-fix-canonical-provider` | A wrong `canonical_provider` on `media_item` rows. |
| `library-fix-nfo` | NFO files broken by content after the closing root tag. |
| `library-fix-nfo-language` | Titles and summaries of shows an old fault wrote in another language than the library's, in their NFOs; lists them, `--apply` rewrites them alone, `--undo` takes the last run back. |
| `library-fix-orphan-files` | `media_file` rows whose `release_id` is NULL (`--purge-unrecoverable`, `--purge-release-orphans`). |
| `library-fix-season-counts` | A `season.episode_count` that differs from the episode rows. |
| `library-relink` | `media_file` rows with a NULL `release_id`, and files whose release ends at another episode than their name says (`--apply` or `--dry-run`). |
| `library-dedup-titles` | `media_item` rows that differ only by NFD/NFC normalisation. |
| `library-merge-duplicate-items` | Every group of items sharing a `dispatch_path`, merged into the oldest. |
| `library-retire-ghost-items` | The items whose `dispatch_path` is gone, on every configured and mounted disk (`--dry-run`, `--disk`). |
| `library-remove-phantom-rows` | The index rows that hold no file beside a row of the same provider id that holds some. |
| `library-idless` | Lists the media with no provider id; with `--apply` repairs the rows from their NFO. |
| `library-duplicates-by-id` | Reports the provider ids held by two or more rows, or by one row over two folders (read-only). |
| `library-keep-best-copy` | Prints, and with `--apply` deletes, the lesser copy of each medium duplicated across rows; it keeps all of them when a lesser one, or one of its episodes, is heavier than the best. Refused while a run holds the pipeline lock or a seed obligation cannot be read. With `--in-folder`: several videos of one episode inside one folder (`--show` limits it); `--in-folder --apply` is refused while a supervisor runs, so stop the environment's first (`pm2 stop <supervisor>`, then `pm2 start` it again). Exit 1 when a file that should have gone with `--apply` did not, in either mode; see maintenance.md. |

## Library: the files and the metadata

| Command | What it does | Touches |
| --- | --- | --- |
| `library-clean` | Removes `.actors/` folders, empty folders and junk files from the storage disks; a dry run unless `--apply`. `--only` selects a type (`orphans` removes the whole release folder of a release with no main video and is never part of the default run), `--disk`, `--category`. | FS |
| `library-validate` | Validates the NFOs, artwork and naming of the library items. `--fix --apply` corrects, `--from-index` is a fast pre-screen from the index (no fix), `--check NAME`, `--list-checks`, `--disk`, `--category`. | FS |
| `library-rescrape` | A targeted re-scrape of what is broken (a missing NFO or artwork, unrenamed episodes). `--only`, `--disk`, `--category`, `--interactive`, `--dry-run`, `--max-items`, `--item-id` (exclusive with `--disk` and `--category`; bypasses the needs-rescrape test). A video the catalogue has no episode for (not listed, a special) keeps its name and its sidecars; the result names it (`episodes_kept`). | FS, DB, network |
| `library-recategorize` | Lists the filed media today's rules would file in another category; `--only <provider:id>` with `--apply` moves those (one rename on their disk, records, index and Plex following), `--undo` takes the last move back. | FS, DB, network |
| `library-name-subtitles` | Proposes, and with `--apply` gives, the names the filed subtitles need for Plex to attach them with their language: beside their video, their language in their name. No video is touched. | FS, network |
| `library-rescrape-item ITEM_ID` | Re-scrapes exactly one item, live. | FS, DB, network |
| `library-backfill-ids` | Backfills the missing cross-provider ids and ratings (`--show`, `--ids-only`, `--ratings-only`, `--dry-run`). See [`external-ids-flow.md`](external-ids-flow.md). | DB, network |
| `library-analyze` | A summary of the codecs, audio and subtitles read from the index (`--disk`, `--category`, `--max-items`). | read-only |
| `library-recommend` | Re-download recommendations from the index (`--sort`, `--export`, `--disk`, `--category`). | read-only |
| `library-report` | Library statistics and a health report. | read-only |
| `library-search QUERY` | Searches the indexed items with the flex-attribute query language (`--limit`). | read-only |
| `library-show ITEM_ID` | Pretty-prints everything stored for one item. | read-only |
| `plex-guard` | Checks that Plex matched every dispatched item to the pipeline's ids; read-only and fail-soft. `--repair` re-matches a misaligned item over the Plex API, `--item-id` restricts it. | network |
| `remote-devices` | Prints the identifiers and names of the players Plex lets be commanded now, to fill `playback.remote_devices`; read only. | network |

`scrape-resolve STAGING_PATH` resolves a pending scrape decision by provider id (`--provider`, `--id`, `--via`): it fetches
the metadata, writes the NFO and the artwork into the staging folder and marks the decision resolved. It takes the
per-item scrape lock, so distinct items resolve in parallel and a live writer (a run, a command holding the lease) makes it back off. Exit
codes: 0 resolved, 1 a scrape error, 2 a misconfiguration (an unknown provider, no matching pending decision), 3 the lock
is busy (the caller may retry).

## Trailers

`personalscraper trailers scan|download|audit|purge|remove-vertical`: the options, the exit codes and the state file are
in [`trailers.md`](trailers.md). `remove-vertical` is a preview unless `--apply` is given (FS, DB).

## Acquisition

The follow → search → grab chain ([`architecture.md`](architecture.md)). Under the supervisor these run as its jobs; the
commands are the manual door.

| Command | What it does |
| --- | --- |
| `follow add` | Follows a TV series by provider id (`--tvdb`, `--tmdb`, `--imdb`, `--title`); idempotent. |
| `follow list` | Lists the followed series (`--all` includes the inactive). |
| `follow remove` | Stops following a series, keeping its history (`--tvdb` or `--id`). |
| `follow detect` | Detects the aired episodes of the followed series and queues them as wanted (`--dry-run`, `--series`). |
| `follow backfill-metadata` | Fills the missing poster, overview and year of follows (`--dry-run`). |
| `search` | The search pass: states the availability of the pending wanted items at the trackers (`--dry-run`, `--limit`/`-n`, `--followed-id`). |
| `grab` | The grab loop: searches the trackers and adds the top-ranked exact-episode torrents (`--dry-run`, `--limit`/`-n`, `--followed-id`). `--dry-run` asks the trackers for the requests the grab would take, those a search found a release for, and nothing else. |
| `acquisition-requeue` | Sends the `wanted` row of an item back to `pending` according to its journey state (`--hash`, `--dry-run`). |
| `acquisition-rescrape` | Re-scrapes a precise grab (`--hash`, `--path`) or resumes the stuck items (`--stuck`, `--older-than` seconds, default 7200), seeded from the provenance registry (`--dry-run`). |
| `acquisition-follow-duplicates` | Reports the provider ids held by two or more `followed_series` rows. |
| `acquisition-follows-reproject` | Rewrites, for each follow, what its requesters enforce on the row; prints the count written. |
| `acquisition-suggestions-refresh` | Rebuilds the suggestions deck from the first recommendation source that answers (`providers.RecommendationProvider`, in order), at most `--max` seeds (default 25); `--force` ignores the six-day freshness. First, whatever answers, a title neither held nor followed any more stops counting: the cards it alone brought leave the deck, one another title recommends stays (nothing is removed while the library cannot be read). Then completes the cards' localized title and poster from TMDB, then, with the calls left, asks TVDB and TMDB for the synopses the library lacks in `scraper.language` (stored in `acquire.db`, read by the library's lists, never written in an NFO): at most `--max-details` calls in all (default 1000), the rest taken by the next run. Before the synopses, draws from what each linked account watched on Plex (`acquire/viewed_suggestions.py`): at most 20 watched titles a run (fewer under `--max`), one account's after another's, never asked first, each asked again after 30 days, at most 10 cards each, on the calls the deck left (none left, or a source saying too many requests, ends the walk and the rest wait; a title a refused source alone left unanswered stays due and is taken after all the others), its figures in the server's log alone (never in the run nor the page). Which title counts is `acquire/viewed_seeds.weigh`: a film watched, not marked by hand nor given up; a show of three episodes or more, or of one or two when it aired no more than that, or when it was started within 30 days and watched within 14. Prints a JSON summary. |

## Seeding and torrents

| Command | What it does |
| --- | --- |
| `torrents-list` | Lists the completed torrents of the active download client. |
| `torrents adopt` | Marks the torrents already in the client as production's, with the instance tags; a preview unless `--apply`. Needs `production_scope`. |
| `seed list` / `seed mark HASH` / `seed unmark HASH` | The `seed-pure` mark: a torrent the triage leaves alone. Under a `production_scope` the tag is `seed-only` and refused on a torrent that is not the instance's. |
| `seed sweep` | One seed-obligation sweep: asks the client about every open obligation, stamps the satisfied and the released ones, pushes the alerts, prints one JSON line. `--silent` settles without telling anyone (the first sweep after the reprise); refused while a supervisor holds its lease. |
| `seed ledger [TRACKER]` | Reads what each tracker's account uploaded and downloaded by day, its rate with the period it rests on, and the room before each threshold with the date it is crossed at that rate (`--days`, default 14). Without a name, every tracker switched on. Reads `acquire.db` only: no tracker is called. The volumes are the whole account's, shared by the three environments and the torrents added by hand. |
| `seed purge` | A sandbox's purge: deletes its torrents whose seed obligation is met (`--dry-run`, `--max`, default 20). Refused in prod. |
| `cross-seed` | The native cross-seeding engine: `--sweep` for the whole back-catalogue, `--hash H` for one torrent (idempotent). Exclusive. Exit 1 on an unreachable client or total failure, 2 on a bad combination. A disabled `cross_seed.enabled` exits 0. |

## Processes and operations

| Command | What it does |
| --- | --- |
| `web` | Serves v1 under `/api/v1` for a reverse proxy on this machine. `--host` (default `127.0.0.1`), `--port` (default 8713), `--interface PATH` (a published application build to serve behind the session; without it the API alone). Exits 1 under `prod` or `staging` without `web.plex_forward_url`, and under `prod` with a torrent client that has no `production_scope`. |
| `supervise` | Starts the supervisor, the one process that starts runs, tunnels, acquisitions and jobs, and runs it until SIGTERM or SIGINT; a clean stop releases the lease. |
| `health-check` | Daemon liveness, the recent log errors and a stuck lock; pushes to the accounts that receive it on an anomaly (`--lookback-minutes` 90, `--max-run-minutes` 60, `--no-alert`). Exit 0 healthy, 1 on an anomaly. Closes the journal rows of runs whose process is gone. |
| `info providers` | A snapshot of the circuit state of every provider of the registry. |
| `reprise` | Carries the data folder of the previous version into this one: says what it would carry, writes the stores with `--apply` (set aside first), compares both versions' stores row by row with `--verify` (writes nothing, exit 1 on a broken rule), puts the stores back with `--undo FOLDER`, or goes `--back` (adds to the old ingest tracker what this version ingested since `--since`). Options `--from PATH`, `--apply`, `--verify`, `--undo FOLDER`, `--back`, `--since`. The day's order: `operations.md`, « The data take-over ». |
| `accounts create-owner EMAIL` | Seeds the Plex server's owner as an Admin account with a fallback password (typed twice, hidden); refused under prod. `--name`, `--plex-id`, `--plex-uuid`, `--plex-username`. |
| `accounts set-password EMAIL` | Sets an account's password at a hidden prompt. |
| `accounts open-session --owner` | Opens an owner session without a password and prints its token; the session lives 15 minutes and the owner's device list names it « TorrentMate CLI »; `dev` only, every other environment is refused. |
| `accounts token forget EMAIL` / `--all` | Forgets a kept Plex token, or every one. |
| `accounts token purge-undecryptable` | Clears every kept Plex token that no key of `PLEX_TOKEN_KEYS` opens (`--force`). |
| `accounts token-key rotate` | Re-seals every kept Plex token under the first key of `PLEX_TOKEN_KEYS`. |

## Configuration

| Command | What it does |
| --- | --- |
| `init-config` | Creates `./config/` from the `config.example/` template: `--yes` accepts the defaults, `--output` names another directory, `--dry-run` previews, `--force` overwrites, `--sync` adds what the template gained to an existing directory without touching a value (exclusive with `--force`). See [`config-overlay-layout.md`](config-overlay-layout.md). |
| `config migrate-category` | Rewrites `media_item.category_id` for a renamed category (`--from`, `--to`). |

## Scheduled jobs and their commands

A job is fired by the supervisor's scheduler while `schedules.enabled` is on ([`operations.md`](operations.md)); the cron
of each is in `app/schedulers/jobs.py` and overridable in `schedules.json5`.

| Job | Same as the command |
| --- | --- |
| `index-full`, `index-enrich` | `library-index` |
| `backfill-ids` | `library-backfill-ids` |
| `suggestions-refresh` | `acquisition-suggestions-refresh` |
| `follow-detect`, `search`, `grab` | `follow detect`, `search`, `grab` |
| `health-check` | `health-check` |
| `seed-sweep`, `seed-purge` | `seed sweep`, `seed purge` (the purge in the sandboxes only) |
| `library-catalogue-refresh` | `library-catalogue-refresh` |
| `owed-retry` | none: what the filed media miss, tried again ([`maintenance.md`](maintenance.md)) |
| `old-traces` | `old-traces`: printed texts and copies of the stores past 90 days ([`operations.md`](operations.md) « Scheduling »; `--dry-run` lists them) |
| `plex-watchlist-refresh` | none: each account's Plex watchlist, read only ([`plex-account-api.md`](plex-account-api.md)) |
| `coherence-check` | both [coherence checks](#coherence-checks), the library's disks left unread |
| `cross-seed-sweep` | the supervisor's cross-seed lane asked a bounded share of `cross-seed --sweep` |

## Coherence checks

Two scripts, read-only, compare what the stores say with each other and with the disks. They read the
environment `PERSONALSCRAPER_CONFIG` names, take `--json`, and exit with the number of anomalies.

| Script | What it checks |
| --- | --- |
| `python scripts/check-acquisition-coherence.py` | The follows and their requests (`acquire.db`) against the library, the download client and the journeys: a want whose work is owned, a request left open or waiting for ever under a removed follow, a torrent gone from the client, a follow stored as a one-off request, a season asked for beside its own episodes. |
| `python scripts/check-library-coherence.py` | The staging area, the journeys and the library: a file gone from its disk, a sheet with no file or no identity, an identity held twice, a journey or a question whose folder left, a staged folder no journey carries. |

## Make targets

The development entry points (`make help` lists them):

| Target | What it does |
| --- | --- |
| `make install-dev` | Installs the package in development mode with the dev dependencies. |
| `make test`, `test-unit`, `test-integration`, `test-cov` | The test suites. They default to half the processors. |
| `make lint` | `ruff check`, `ruff format --check` and `mypy` — the gate before a commit. |
| `make check` | The lot-close gate: lint, the guards, the OpenAPI drift check and the frontend checks. |
| `make format` | Formats with ruff. |
| `make openapi` | Exports the OpenAPI schemas (`contract/openapi.generated.json`). |
| `make update-ytdlp`, `perf-rebaseline`, `version`, `clean` | Maintenance of the tooling. |

A heavy local run goes through `scripts/heavy.sh`, admitted by the machine's budget ([`testing.md`](testing.md)).
