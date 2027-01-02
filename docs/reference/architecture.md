# Architecture Reference

Package layout, processes, stores, module map, shared utilities and the rules between them. It describes
the code on `develop`; the product it serves is `product-intent.md`, the contract of its HTTP surface is
`contract/openapi.json`.

## Package

Package name: `personalscraper`. CLI entry points: `torrentmate` and its alias `personalscraper`, one
Typer app (`personalscraper/cli_app.py`; the commands register themselves on import of
`personalscraper/cli.py`). Every command is listed in [`commands.md`](commands.md).

## Workflow Pipeline

1. **Download** — a torrent client (qBittorrent) finishes a torrent into `paths.torrent_complete_dir`.
2. **Ingest and sort** — `ingest` copies it into the staging folder that carries the `ingest` role (`staging_dirs`
   in `config/patterns.json5`; `097-TEMP` in the shipped layout). `sort` files it into the staging folder of its
   type (`001-MOVIES`, `002-TVSHOWS`, …, each folder `NNN-NAME` from `conf/staging.py`).
3. **Clean** — release-group tags, codecs and resolutions leave the folder names; fuzzy duplicates are merged.
4. **Scrape** — TMDB and TVDB give the `.nfo` files, the artwork and the episode names. MediaElch stays the
   manual fallback when an API match fails.
5. **Check, trailers, dispatch** — `enforce` and `verify` hold the dispatch contract; `trailers` fetches a trailer;
   `dispatch` moves the folder to the permanent disk its category and the disks' free space choose
   ([`storage.md`](storage.md)).

### Automated Pipeline (`personalscraper run`)

The full pipeline runs nine steps in order (`STEP_SPECS`, `personalscraper/pipeline_steps.py`):

```
INGEST → SORT → [gate: the ingest folder is empty] → CLEAN → SCRAPE → CLEANUP → ENFORCE → VERIFY → TRAILERS → DISPATCH
```

- `ingest` and `sort` are critical: a crash in either aborts the run. The other steps run with their own error
  isolation.
- The gate after `sort` only warns when files remain in the ingest folder.
- After `scrape`, the renames of `clean` that the scraper could not match are reverted, so the folder keeps its
  torrent name and stays eligible for a rescrape.
- `verify` hands the list of dispatchable folders to `dispatch`, which is skipped when the list is empty.
- A `trailers` error stops the run before `dispatch` unless the configuration opts out.
- Each step returns a `StepReport` whose `details_payload` is one of the typed classes of `personalscraper/reports/`;
  a step name, its adapter and its payload type must agree at import (`StepSpecError`).
- Every step is idempotent: a second run over the same staging does nothing it did.

## Directory Structure

The folders of the staging area come from the configuration (`staging_dirs`), never from the code. Under the
repository root:

```
personalscraper/            the Python package
├── acquire/                acquisition lobe: follows, wanted rows, search and grab passes, seed obligations,
│                           ratio, cross-seed; its own store (acquire.db) and its own events
├── api/                    third-party clients behind one transport
│   ├── transport/          HttpTransport + TransportPolicy: auth, retry, circuit breaker, rate limit
│   ├── metadata/           MetadataClient family (tmdb, tvdb, omdb, trakt, imdb, rotten_tomatoes) and the
│   │                       provider registry
│   ├── torrent/            TorrentClient family (qbittorrent) and its capability protocols
│   ├── tracker/            tracker clients (c411, digitalcore, draupnirr, v3x, torznab engine), ranking, fetch
│   ├── notify/             fcm (push sender), healthchecks
│   └── plex.py, plex_account.py
├── app/                    the application layer: every client of the engine (CLI, HTTP) enters here
│   ├── composition.py      the composition root (build_app_context, build_app_services)
│   ├── supervisor/         the supervisor: lease, request queue, lanes, workers, the writer hold
│   ├── schedulers/         the scheduled jobs' catalogue and their scheduler
│   ├── jobs/               the bodies of the scheduled jobs
│   ├── store/              app.db: baseline, migrations, repositories
│   ├── accounts/           accounts, rights, sessions, Plex sign-in, the instance ceiling
│   ├── acquisition/, decisions/, maintenance/, library/, history/, staging/, system/, tracker/…
│   │                       the services the HTTP routes and the CLI call
│   ├── tunnels/            a release carried from completion to its Plex match
│   ├── playback/           PlexRemote: what plays on the Plex server, the viewings recorded, who sees which
│   ├── remote/             PlexRemote: the players' commands, starting a medium, the queue
│   ├── notifications/      which event reaches which account
│   ├── configuration/      the settings, their files and secrets, restart status
│   └── reprise/            the one-off reprise of v0's data (deleted with the way back to v0)
├── http_v1/                the HTTP interface, a FastAPI sub-application served under /api/v1
│   ├── routes/, models/    one module per contract tag
│   └── perimeter.py        the one authorisation dependency; standalone.py: v1's own server
├── conf/                   configuration: JSON5 loader, overlay merger, models, classifier, environment, isolation
├── core/                   neutral contracts and machinery: event bus, circuit breaker, SQLite machinery,
│                           ports (run history, decisions, destructions, provenance), AppContext
├── indexer/                the library index (library.db): scanner, drift, repair, outbox, query, repositories
├── ingest/ sorter/ process/ scraper/ enforce/ verify/ trailers/ dispatch/
│                           one package per pipeline step
├── insights/               read-only analytics over the index
├── maintenance/            operator upkeep: disk cleaning, targeted re-scrape
├── push/                   the push channel's server side: subscriptions and per-account dispatch
├── subscribers/            event-bus subscribers (Redis stream publisher, acquisition notifier)
├── events/                 imports every producer so the event registry is complete
├── reports/                typed StepReport payload contracts
├── i18n/                   the backend's translation layer: every text a person sees, in French and English
├── commands/               the Typer commands (one module per command family; library/ for library-*)
├── cli_helpers/            command boundary helpers
├── pipeline.py, pipeline_protocol.py, pipeline_steps.py     the nine-step orchestrator and its registry
├── pipeline_history.py, run_journal.py, run_reaper.py       the run history writer, journal and reaper
├── lock.py, pause.py       the writer lock files and the cooperative pause
├── config.py, logger.py, models.py, scheduler.py (next_fire), naming_patterns.py, text_utils.py, nfo_utils.py …
webui/                      the interface: design/ (the app and its mocks), serve.py (tm-design)
contract/                   openapi.json, the contract between the interface and the server
config.example/             the configuration template (init-config copies it to config/)
scripts/                    deploys, promotion, guards, probes
tests/                      unit, integration, architecture, app_e2e (a real browser), e2e (real torrents)
docs/                       reference/, features/ (one design per feature), method documents
ecosystem.config.js         the PM2 apps (preprod and production)
```

## Processes, stores and environments

**Environments.** `PERSONALSCRAPER_ENV` names the environment: `dev`, `staging` or `prod`. It must be set: absent
or empty is refused, never read as prod (`conf/environment.py`). The three environments are described in
[`operations.md`](operations.md). Every environment but `prod` is a sandbox: its writes stay inside its own marked
roots (`conf/sandbox_guard.py`, `conf/isolation.py`), it publishes on a stream key of its own and tells only its own
Plex sections.

**Three SQLite stores**, each named after the environment (`prod` keeps `library.db`, `acquire.db`, `app.db`;
the others add a suffix, `library-staging.db`, …) and each in `paths.data_dir`, which a sandbox marks with its name:

| Store | Owner | Holds |
| --- | --- | --- |
| `library.db` | `indexer/` | the index of the permanent disks: titles, seasons, episodes, files, streams, repair queue, outbox |
| `acquire.db` | `acquire/` | follows, wanted rows and their candidates, seed obligations, ratio, cross-seed, provenance, the tracker health, the aired catalogue and the library's synopses in the metadata language |
| `viewed_seeds.py`, `viewed_suggestions.py`, `_viewed_store.py` | what was watched on Plex: which title is a seed and how heavy, its turn with the recommenders, the cards it brings (read per account, never stored per account) |
| `app.db` | `app/store/` | accounts and sessions, the supervisor's lease and request queue, schedules and jobs, tunnels, push subscriptions, **the run history, the scrape decisions, the destructive journal and the proof of the files the application wrote into a media folder**, the viewings of the Plex server |

Each store is built by one baseline script, then ordinary migrations: `library.db` at 19, `acquire.db` 037 and
038, `app.db` 028 (`indexer/migrations/`, `acquire/migrations/`, `app/store/migrations/`). A store that is neither empty nor at its baseline's
number is refused with its path and the two numbers; a store newer than the code is refused too.

The engine never imports `app/`. What it writes to `app.db` goes through three ports declared in `core/`
(`run_history_port.py`, `decision_port.py`, `destruction_port.py`), given by the composition root; the engine's
writers (`pipeline_history.py`, `scraper/decision_writer.py`, `indexer/destructive_journal.py`) call them. `written_files.py` and `brought_files.py` keep `written_file` and `brought_file` themselves, through `core/app_store.py`.

**Processes.** One PM2 app per role, in each environment:

- `personalscraper web` — v1's server (`http_v1/standalone.py`): `/api/v1`, and the published interface behind the
  session on every other path. Synchronous routes run in FastAPI's threadpool; only the event relay is async.
- `personalscraper supervise` — the supervisor: the one process that starts everything else (pipeline runs,
  acquisitions, scheduled jobs, tunnels, cross-seed searches), under a lease in `app.db`. Its workers are detached
  children that outlive it, so the next supervisor adopts a run in flight. It also hears the Plex server on two threads
  of its own (`app/playback/listener.py`), unless `playback.record` is off ([`plex-playback-api.md`](plex-playback-api.md)).
  A command to a player goes from the web process straight to Plex, never through the supervisor's queue.
- one-shot commands typed by hand, which hold the lease themselves when no supervisor runs.

**The event stream.** Producers publish EventBus events through `subscribers/redis_stream.py` onto a Redis stream
(one key per environment); the web process tails it (`app/relay.py`) and relays it on the WebSocket `/api/v1/events`.

## Shared Utilities (single source of truth)

- `classify()` — `personalscraper/conf/classifier.py`; the genre and rule to category mapping used by verify and
  dispatch.
- `media_processor()`, `sanitize_filename()` — `personalscraper/text_utils.py`: accent stripping for titles; the
  characters illegal in a file name (`<>:"/\|?*`) and the non-breaking space leave every artwork and NFO name.
- `SortResult`, `StepReport`, `PipelineReport` — `personalscraper/models.py`.
- Media-type constants (`VIDEO_EXTENSIONS`, `FileType`, `is_trailer_filename`) and the one rule of the trailer a medium holds (`find_trailer`) — `personalscraper/core/media_types.py`.
- TV show folders: the sorter creates `Show Name/`; the scraper renames it `Show Name (Year)/` once the API has
  matched it (idempotent).
- Tags (`seed-only`, the instance tag) — `core/tags.py`: the one seam between triage and acquisition.

## State ownership

Each row names one owner (write authority); several readers are allowed.

| State | Owned by | Read by | Storage |
| --- | --- | --- | --- |
| Staging layout | `sort` and `dispatch` | `clean`, `scrape`, `cleanup`, `enforce`, `verify` | `paths.staging_dir` |
| Storage layout | `dispatch` | `library-index`, `library-clean`, `library-reconcile` | `paths.disks[*]` |
| The index | the scanner and the outbox drain | every `library-*` command, the HTTP library routes, `trailers`, ownership checks | `library.db` |
| Provider ids (`canonical_provider`) | `library-init-canonical` and `library-backfill-ids` | `library-show`, the NFO generator | `library.db` |
| Follows, wanted rows, obligations | `acquire/` | the supervisor's passes, the HTTP routes | `acquire.db` |
| Run history, decisions, destructive journal | the engine, through the three ports | the history routes, `maintenance` | `app.db` |
| The lease and the request queue | the supervisor | `System`, the admission, the item locks | `app.db` |
| Viewings, what plays now | `app/playback/` (the supervisor's listener) | the playback routes | `app.db` |
| Ingested torrents | `ingest` | `ingest` and the tunnels' arrivals | `ingested_torrents.json` in `data_dir` |
| Events | each emitter | the subscribers (logs, Redis stream, notifications) | in process |

**Single-writer rule.** Two writers of one state are a race. The staging and the library have one writer at a time,
read in one place (`app/supervisor/hold.py`): a pipeline-lane request the supervisor admitted, or a hand command
holding the lease when no supervisor runs. Inside the stores, SQLite WAL with `BEGIN IMMEDIATE` serialises writers.

**Database against file system.** For one assertion exactly one source is authoritative. The disks are the truth for
the existence and content of files; the index is the truth for what is derived (hashes, release binding, scan
generation). Reconciliation always compares the index to the disks, never the reverse: `library-reconcile` soft-deletes
the rows of vanished files and never creates or mutates a file from a row.

## Concurrency: the writer hold and the lease

- **The lease** (`app/supervisor/lease_repository.py`): the supervisor claims and renews it; a hand command takes it
  only when no supervisor holds it.
- **The lanes** (`app/supervisor/supervisor.py`): the pipeline lane runs one request at a time and pauses while
  `pipeline.pause` is present; the acquisition lane runs beside it and takes no writer lock; the tunnel lane admits up
  to `pipeline.tunnels.max_parallel` tunnels and excludes the pipeline lane; the jobs lane and the cross-seed lane take
  no lock. A maintenance write is a pipeline-lane request.
- **The acts lane** (`app/acts/service.py`): a deletion, a staged medium's act or a filed journey's abandon that finds a
  writer, a dispatch or a tunnel at work is not refused, it is a `run_request` of kind `act` carrying what was confirmed
  (folders, fingerprint, the sizes of the videos). It is admitted before the next pipeline request, once no writer runs
  and nothing holds its folder or its tunnel; the pipeline lane waits while one runs, a tunnel files
  around it through the folder locks. Its worker judges it
  again as its asker's account stands: anything that changed refuses it and nothing is touched. `started` is recorded
  before the first touch, so an act whose worker died before is queued again and one whose worker died after is
  `interrupted`, never run twice; so is one that fails on the way, since part of it may be done. Several asks of one act
  by one account are one request, another account's is its own. An act on a medium its tunnel carries stops that tunnel at
  its next step; the last one waiting on it, taken back or refused, sets it going again. An act ends when the disk is as
  asked: a deletion says it then, and tells Plex apart (`plexFollows`), whose scan may outlast a large copy; its worker
  stays until Plex was told, so the next act waits for it, not the reader.
- **The staging's quarantine** (`app/tunnels/quarantine.py`): « Abandonner » moves a medium to `<staging>/_quarantine`, and
  the entries chosen in Maintenance are deleted there, as acts of the same lane. While several journeys use one folder,
  « Abandonner » and « Supprimer » name theirs (`journeyId`): the videos surely its own (`real_audio.py::own_videos`) and
  the files named after them go alone, and it ends alone; the common files, and a video nobody or somebody else may have
  brought, stay for the last journey, which takes the folder whole. A page that names none is refused there. An entry goes only when it is a direct
  child of that folder and not a link, holds what was shown, no torrent of the whole client has its files in it, and none
  of its files has a hard link outside it. A client that does not answer, or a journal that does not, deletes nothing.
  A quarantine that is a link or cannot be listed is refused (`staging.quarantine_unreadable`), never read as empty. It
  also lists what a correction moved out of a library folder, kept on that disk (`maintenance.md`, « What a correction set
  aside »). A request stopped after its first entry answers the entries done, and says the others not tried.
- **The global PID file `pipeline.lock` is gone.** The exclusion of the staging and the library is the store's, read by
  `app/supervisor/hold.py`; the narrow locks of `lock.py` stay beside it (the item locks of `scrape-resolve` and the
  tunnels, the per-disk lock, one folder per library deletion).
- **SQLite**: `core/sqlite/_lock.py::db_lock` is a brief leaf taken only around open and migrate; runtime writes use
  `BEGIN IMMEDIATE` with `busy_timeout`; reads take no lock. `acquire.db` and `app.db` are locked, checked
  (`integrity_check`, `foreign_key_check`) and migrated once per process and database file as it stands
  (`core/sqlite/_checked.py`: identity and schema version); later openings only connect, and `acquire.db`'s
  quarantine is still looked for at each. A page damaged while a process runs is raised by SQLite; the connection
  notes it where it is raised (`core/sqlite/_watched.py`), whoever catches it, and the next opening is checked
  whole again. A connection already open is not closed. Production's stores are also checked every day by the data
  snapshot (`scripts/tm-data-snapshot.sh`). `acquire.db` is a file of its own, so the indexer's
  scanner and the acquire writer never share a connection.

Total order of locks: the writer hold (outer) > the library's `indexer_lock` > a store's migration lock (leaf).

## Module relationships

The engine is a set of pipeline steps over the staging and the disks; the application layer and the HTTP interface
are clients of it, never the reverse.

```
commands/ ──┐
http_v1/ ───┴─► app/ ─► engine (ingest, sorter, scraper, dispatch, indexer, acquire, …) ─► core/, conf/
```

- **commands/** — Typer adapters. A command builds its context at its boundary (`build_app_context`), calls a step or
  a service, and prints.
- **app/** — services over the engine, shared by the CLI and HTTP: accounts and rights, the supervisor, the schedules,
  the history, the library reads, the tunnels. `app/` imports `core/`, `conf/` and the engine; the engine never imports it.
- **http_v1/** — routes written from the contract, one module per tag. Every route sits under the **one** perimeter
  dependency (`perimeter.py`): it reads the route's `operation_id`, looks its requirement up in `OPERATION_RIGHTS`
  and applies `authorise`. The instance ceiling is a term of `authorise`, not a second dependency. The session is the
  `tm_v1_session` cookie. Every body is typed (Pydantic), and a route change means `make openapi` and committing the
  generated contract.
- **indexer/** — owns `library.db` exclusively and backs every `library-*` command.
- **scraper/** — metadata, NFO and artwork; consumes the metadata registry.
- **trailers/** — trailer discovery and download (yt-dlp), Plex-conformant placement (movies flat, shows in `Trailers/`),
  library-aware: it asks the index once which shows already hold a trailer.
- **core/event_bus.py** — in-process pub-sub with no business logic; one bus per `AppContext`.
- **conf/** — the Pydantic configuration loader (`config.json5` lists its `overlays`), read-only at runtime.

**Dependency direction.** `commands/` and `http_v1/` call `app/`; `app/` calls the engine; the engine calls `api/`;
`core/` and `conf/` are the lowest layers and import no engine package at runtime (`personalscraper.logger` is
allow-listed). `acquire/` imports downward only (`api/`, `core/`, `conf/`, `events/`) and never a triage package
(`ingest`, `sorter`, `process`, `scraper`, `dispatch`, `indexer`, `enforce`, `verify`, `insights`, `maintenance`,
`reports`, `trailers`, `pipeline*`, `commands`). `http_v1/` and `app/` import nothing of the engine's internals.
`tests/architecture/` holds these rules with an AST guard; the few documented exceptions carry a `# layering: allow`
marker. `conf/` never imports `api/`.

**Ownership boundary.** `acquire/` reads ownership through `core.ownership.OwnershipChecker` and never imports
`indexer`. The adapter (`IndexerOwnershipChecker`) lives in `indexer/` and is wired at the composition root, the way
the deletion authority (`core.delete_permit`) is.
Ownership has three answers: owned, not owned, and unknown. The engine's checker
(`build_ownership_checker`, strict) answers owned or not owned only from an index that holds a completed full scan (a
`scan_run` row of mode `full`, status `ok`, no disk filter, finished, whose `stats_json.disks_unfinished` is empty: the
list of the disks the config names that the scan did not finish, written by `unfinished_listed_disks`; a scan written
before that key existed is trusted). Otherwise it raises
`core.ownership.OwnershipUnknown`, with a reason: `no_index_configured`, `index_missing` (no file, never created by a
lookup), `never_scanned` (a fresh schema, or no full scan completed, a quick scan or an outbox drain never counts),
`scan_running`, `disks_unfinished` (the detail names the labels the latest completed full scan left unread; mount the
disk and run a full scan, or remove it from the config), or `unreadable`. `stats_json.disks_skipped` counts Merkle
short-circuits of the quick and incremental modes, never skipped disks. A healthy `scan --rebuild` rewrites the index in place and keeps its
earlier completed scan; a corrupt file is quarantined and its fresh replacement is unknown until a full scan completes;
detect and reconcile then leave that medium exactly as it is (no want enqueued, resurrected, closed, absorbed or
requeued) and say `ownership_unknown`, and a search or grab whose reconcile could not read opens and grabs nothing.
The default (lenient) checker still answers `False` for the screens, until the served-state lot gives them the third answer.

**The seed tags.** `core/tags.py` holds the one seam between triage and acquisition, and which tag a reader honours
depends on its instance. An unscoped instance skips `seed-pure`, the tag of the older system. A scoped one, which shares
its torrent client with other environments, skips `seed-only` beside its own instance tag, and `api/torrent/_base.py`
(`triage_skip_reason`) holds the rule: a sandbox triages only the torrents that carry its tag, production every torrent
outside the sandboxes. Acquisition writes the tag (`personalscraper seed mark <hash>`, a cross-seed injection), triage
reads it and skips.

- `TorrentTagger` (`api/torrent/_contracts.py`) adds and removes tags on an existing torrent. qBittorrent wraps its
  tag calls.
- `ingest` skips a completed torrent carrying the tag, with no configuration (`ItemProgressed(status="skipped",
  reason="seed_pure")`).
- `sort.verify_seed_pure` (off by default) also excludes such names on the sort side. The `process_clean` flag of the
  same name is kept for symmetry and is not enforced: by then the folders are sorted and renamed.

## Provider Registry

Capability-keyed, circuit-aware dispatch of the metadata providers, one ordered list per capability protocol.

### Module layout

`personalscraper/api/metadata/registry/`:

- `__init__.py` — the public `ProviderRegistry` (`chain`, `fan_out`, `locked`, `get`, `operations`, `status`,
  `providers_for`, `close`) and its data structures.
- `_errors.py` — `RegistryError`, `RegistryConfigError`, `UnknownProviderError`, `ProviderExhausted`, `WrongSemanticBug`.
- `_events.py` — the registry's six events: `ProviderFallbackTriggered`, `ProviderExhaustedEvent`,
  `LockedCapabilityUnresolved`, `RegistryFanOutCompleted`, `RegistryBootValidated`, `ProviderCallCompleted`.
- `_semantics.py` — capability to mode (`CAPABILITY_KEYS`, `mode_for()`).
- `_factory.py` — the provider builders and `build_providers()`.
- `_validation.py` — boot validation: five `ConfigIssue.code` families (`missing_credentials`, `protocol_mismatch`,
  `unknown_provider`, `empty_chain_section`, `locked_capability_orphan`).

### Boot sequence (DESIGN §6.1)

`build_app_context()` (`app/composition.py`) builds the registry at the process boundary; the steps below run in
`ProviderRegistry.__init__`:

1. Instantiate each provider listed in any section of `providers.json5`.
2. Validate, aggregated: every issue family is collected, and on any failure `RegistryConfigError` is raised after the
   partly built providers are closed.
3. Build the per-capability index from the priority-ordered configuration.
4. Emit `RegistryBootValidated`.

In the web and the supervisor the registry then follows the files (`follow_provider_settings`): a changed `providers`
section goes through the same validation and replaces the index whole (`ProviderRegistry.reload`).

### Three operations

- `chain(capability)` — the eligible providers (circuit closed or half open) in priority order, one answering badly
  after the others (« Health and order » below). For `Searchable`,
  `MovieDetailsProvider`, `TvDetailsProvider`, `EpisodeFetcher`.
- `fan_out(capability)` — all eligible providers, in configuration order, for aggregation (`RatingProvider`); always
  emits `RegistryFanOutCompleted`.
- `locked(capability, match)` — the provider that owns the match's id, and no other (`None` when it cannot serve; no
  cross-provider translation). For `ArtworkProvider`, `KeywordProvider`, `VideoProvider`, `RecommendationProvider`.

`IDValidator` is the tenth capability section and is served directly.

### Health and order

Each circuit breaker keeps a sliding score of the calls really made through it (`core/health_window.py`): the share of
good answers among the last 20 calls of the last five minutes. No call is made for the score's sake. A « not found » or
another client error is a good answer; a server error, a refused key (401, 403), a silence or an unreadable body is a bad
one; a rate limit counts for nothing. With at least four calls and a score under one half, `chain()` and
`providers_for()` give the provider **after the others**. It takes its place back when it answers well again, or when its
failures are five minutes old. An open circuit still leaves a provider out of `chain()` altogether.

**The provider that names a medium is never moved**: TVDB in `TvDetailsProvider` and `EpisodeFetcher`, TMDB in
`MovieDetailsProvider`.

What health moves today, with TMDB and TVDB (and Trakt for recommendations):

- the order artwork is read in (`ArtworkProvider`), each time an image is picked;
- in one run of the suggestions job, the order the watched titles' recommendations are asked in: the job reads it again
  after the deck's asks. The deck's own asks use the order read at the job's start, on a registry just built, so the
  score never moves them.

`Searchable` has no production caller. `fan_out()` keeps the configured order.

The score lives in the process that makes the calls: it is not stored, and the System page does not show it.

`reorder(capability, names)` replaces a capability's configured order, whole: the names must be the same providers, and
a reader gets the former order or the new one, never a mix. It has no production caller yet.

### Configuration

`config/providers.json5`, one overlay of the configuration bundle:

```json5
{
  providers: {
    Searchable: { tvdb: 1, tmdb: 2 },
    MovieDetailsProvider: { tmdb: 1, tvdb: 2 },
    // … ten capability sections in all
  },
}
```

A lower number is a higher precedence. The model is strict (`extra="forbid"`): an unknown section is rejected at boot.

### Introspection

`registry.status()` returns the circuit state and health score of each provider, and `personalscraper info providers`
prints both. The command runs in a process of its own that makes no call, so its score reads « no call yet ».

### Registry events on the `Event` contract

The registry's events are full `Event` subclasses, auto-registered in `_EVENT_CLASS_REGISTRY`, round-trippable through
an envelope and delivered to base-`Event` subscribers. The registry holds **63** concrete events: 35 of the
acquisition lobe, 8 of the pipeline, 8 of the indexer, 6 of the registry, 3 of the circuit breaker, and one each of
dispatch, trailers and verify (count it with `len(core.event_bus._EVENT_CLASS_REGISTRY)` after `import
personalscraper.events`).

### See also

- [`scraping.md`](scraping.md) — the three semantics from the scraper's side.
- [`indexer.md`](indexer.md) — how `backfill_ids` composes `fan_out(RatingProvider)` with the details chains.
- [`external-ids-flow.md`](external-ids-flow.md) — the cross-provider id flow at the pipeline level.

## Torrent client boot-wiring

The active torrent client is part of `AppContext` and is validated at boot, for the commands that consume it.

### Torrent Family — Capability Table

The torrent family (`api/torrent/`) is a set of `@runtime_checkable` protocols in `_contracts.py`:

| Capability | QBitClient |
| --- | --- |
| `TorrentLister`, `TorrentInspector`, `TorrentStateInspector`, `TorrentController` | ✓ |
| `TorrentAdder`, `TorrentTagger` | ✓ |
| `AuthenticatedClient`, `TorrentLimiter`, `GlobalRateLimiter`, `TorrentInjector`, `AnnounceReader` | ✓ |
| `CategoryLister`, `CategoryReader`, `HeldCategoryReader` | ✓ |

- `TorrentAdder.add(source, *, category, tags, paused, limits) → str` returns the info hash. A client without
  `TorrentLimiter` given `limits` raises `UnsupportedCapabilityError`.
- `TorrentInjector` adds a torrent without re-checking its pieces: it serves cross-seed.

### `AppContext` Field Table

`AppContext` (`core/app_context.py`) is the frozen, process-scoped service container; internal components receive the
service they need, never the whole bundle (`tests/architecture/test_app_context_boundary.py`).

| Field | Type | Description |
| --- | --- | --- |
| `config` | `Config` | the typed JSON5 configuration |
| `settings` | `Settings` | the environment's variables (keys, tokens) |
| `event_bus` | `EventBus` | in-process pub-sub |
| `provider_registry` | `ProviderRegistry` | metadata provider dispatch |
| `torrent_client` | `QBitClient \| None` | the active client; `None` when none is configured or the command does not need it |
| `acquire` | `AcquireContext \| None` | the acquisition lobe's handle: tracker registry and `acquire.db` store |
| `tracker_health` | `TrackerHealth \| None` | the record of each tracker's health |
| `run_history` | `RunHistoryPort \| None` | writes of `pipeline_run` rows, over `app.db` |
| `decisions` | `DecisionPort \| None` | the scraper's writes to the decision queue |
| `destruction` | `DestructionPort \| None` | the destructive journal |

### Boot Sequence

`build_app_context(config, settings, *, build_torrent_client=False, torrent_client_awaited=False)` resolves the client after the registry:

1. With `build_torrent_client` true and `config.torrent.active` set, it builds the client
   (`api/torrent/_factory.py`: a live connect and login) and requires it to compose `TorrentAdder`, else
   `RegistryConfigError` (`protocol_mismatch`, section `torrent`).
   With `torrent_client_awaited` (the supervisor, a journey's execution, an acquisition pass) the client is built without
   being reached: each call raises a `TorrentClientError` while it does not answer, and works once it does.
2. Otherwise `torrent_client` stays `None`: no boot error, no contact with the daemon.

Only the commands that read the client set the flag (`run`, `grab` unless `--dry-run`, `seed`, `cross-seed`, `torrents`,
`torrents-list`, `supervise` and the workers it starts); `follow`, `search`, `web` and the library commands never connect, so an unreachable daemon, or a stale credential whose login
would write an hour-long lockout, breaks nothing that has no use of torrents.

## `acquire/` Subsystem

The acquisition lobe is the closed-loop half of the product: follow a title, detect what is wanted, grab torrents, keep
the seed obligations and the ratio. It is structurally isolated from the triage engine: its own `acquire.db`, its own
events, a hard import boundary (see Module relationships).

### Role & boundaries

- **Import direction**: downward only; the ownership and the delete authority reach triage through ports
  (`core.ownership`, `core.delete_permit`: `acquire/delete_authority.py` implements `DeletePermit` and
  `SeedObligationRecorder`; a lookup it cannot read raises `ObligationsUnreadable`, which every deleter refuses on).
- **Store**: `ConcreteAcquireStore` (`acquire/store.py`) backs `acquire.db` with sub-stores on one connection
  (follow, wanted, seed, ratio, cross-seed, watch, aired catalogue, provenance, trackers, suggestions, requesters, the
  candidates of a search). The larger ones live in their own `_*_store.py`. Writers serialise on `BEGIN IMMEDIATE`;
  reads take no lock; `build_acquire_store` returns an inert lazy handle, so a command that never touches acquisition
  state opens nothing.
- **Events**: `acquire/events.py` defines 35 frozen `Event` subclasses (follow, grab, season, seed, ratio, tracker,
  watcher, cross-seed, download…), all in the event registry.

### Grab flow

Two passes, so that what is available but not yet taken stays visible. Both are driven by the supervisor's
acquisition lane (`personalscraper grab` runs the same code by hand).

**Search pass** (`AcquisitionService.run_search`): read the pending and stale-searching wanted rows → apply the cadence
gates (tier interval, 30-day cutoff) → `claim_for_search` → resolve the quality profile → search the trackers → hard
filters → dedup → rank → persist the verdict (`available` or `pending`). It never touches the torrent
client. An episode searched twice in vain (nothing found, or every release of it refused) asks its season once per pass:
a pack that search takes, under the profile and the cost limits, turns the request into the season's; one merely seen
among the episode's answers proves nothing. A season the library holds more than half of is asked so only for an episode
requested thirty days ago (the cadence's cutoff): until then it may still come by itself, and the pack brings the
others again. A library that cannot be read asks no season so. The pass records why on the season's row as it asks it
(`wanted.season_reason_json`: the episodes searched in vain, how many of the season were held), and the card says that and
the pack's size; the detection and a person's ask record nothing, and a person asking an open season clears it. A season that had been split into its episodes is reopened
the same way, unless one of its episodes is under way, a person's own pick for it still awaits their answer, or the pack
is one it already took (by its hash, or by its release name where the tracker publishes none).

An episode the provider lists with no date holds its season unfinished while the show runs. Once the provider says the
show ended, with none dated ahead, it is a hole in the catalogue and has aired (`domain.undated_aired_by`, the one rule):
it is counted by the sheet, the lists and the follow alike, asked with its season or alone, and a season with no date at
all is asked whole. The show leaves the follows once the library holds it too.

**Grab pass** (`AcquisitionService.run`): read the `available` rows → cutoff gate only (no cadence, no attempts cap)
→ claim → search again → resolve the best candidate's source (fetch the `.torrent`) → write the intent and the seeding
obligation in one transaction (`grab_obligation.py`; not written, the release is not added) → `torrent_client.add`
(idempotent) → `mark_grabbed(id, info_hash)` → `GrabSucceeded`. An add the client refused, or one whose torrent two
readings apart do not list, has its obligation withdrawn; one it holds after a failed answer is a grab.

| Module | Role |
| --- | --- |
| `desired.py` | `Resolution`, `QualityProfile`, `SourceCriteria`, `effective_quality` |
| `_dedup.py`, `_filters.py` | raw search seam and dedup; hard filters |
| `cost_limits.py`, `refusals.py` | the cost limits (size ceilings, freeleech-only trackers); the cause each hard filter names and what a search stores of its refusals |
| `episode_names.py` | the episodes a release's name lists, read once for the size ceiling (without the numbers that lack their `E`) and for the length check (with them) |
| `orchestrator.py`, `_search_pass.py`, `_grab_pass.py`, `_pass_gates.py` | the passes |
| `service.py` | `AcquisitionService`, `GrabCore`, `RunSummary` |
| `detect.py`, `airing.py`, `cadence.py`, `catalogue.py` | what is wanted: aired-episode detection, the catalogue, the re-search cadence |
| `reconcile.py`, `obligations.py`, `standing.py` | wanted ↔ library ↔ client; the obligation sweep; the ratio standing |
| `ratio_cost.py`, `_ratio_store.py` | what a release costs in ratio and what a held torrent gives back: the arithmetic and its tables |
| `provider_title.py` | a title nobody follows yet, as a provider's list gives it: what the library, the follows and the refusals are asked about it |
| `suggestions_refresh.py`, `library_synopses.py` | the suggestions deck, then, with the calls it left, the library's synopses in the metadata language |
| `cross_seed*.py` | the cross-seed engine, its quota and its publication |

**Failure taxonomy.** `CircuitOpenError` is a sibling of `ApiError`, not a subclass, so it has its own `except`.

| Failure | Class | Transition | Event |
| --- | --- | --- | --- |
| all trackers errored | retryable | `searching` → `pending` | `GrabFailed('trackers_unavailable')` |
| circuit open, transient or 5xx error on add, fetch failure, database lock, no client, no seeders | retryable | `searching` → `pending` | `GrabFailed(…)` |
| zero search results | concluded | `searching` → `pending`, verdict `no_candidates` | none |
| everything hard-filtered | concluded | `searching` → `pending`, verdict `all_filtered` | none |
| tracker authentication (401, 403) | broken key | `searching` → `pending`, verdict `tracker_auth` | `TrackerAuthFailed` |

A search that finds nothing never drops the request: it stays queued and is searched again at its cadence, whatever its
age. Only a person ends it (an episode set aside, a follow removed, a request narrowed to a season), which is what
`WantedAbandoned` tells. Past the cadence's cutoff a season still not found is split into its episodes.

**A removed follow's asks** (`app/acquisition/follows.py`). The removal closes the asks that hold no torrent and those
whose complete download the arrival watch will never take; one on its way is left, so that a right download is still
filed. If that one ends kept for seeding only, `FollowService.end_left_asks`, called by the supervisor at each watch
cycle, closes it; `deleteFollow` sent again by whoever held the follow does the same at once
(`acquisition.still_arriving` while the download is awaited, `acquisition.client_silent` when the client does not
answer). A torrent the client no longer holds, and that no journey files, is awaited by nobody: the watch cycle closes
its ask once the absence is confirmed, on the reconciliation's own marks and delay, and the act does so at once for a
grab older than that delay. Both publish `WantedAbandoned('follow_removed')`, and
neither touches the torrent nor its seeding obligation. The same look closes what such a follow still asks for with no
torrent behind it, the episodes absorbed by a season that ended included: no pass takes those rows, and no screen shows
them.

**A torrent removed from the client** (`app/acquisition/removed_downloads.py`). The supervisor reads it as removed at a
second answer without it, a minute after the first (`acquire/download_readings.py`). A client that restarts answers
before it has loaded its torrents: a silence, or a whole list that changed, starts the count again, and the proof takes
thirty minutes when the client answers for less than five, or when its list is empty or lacks many others. Its card says so, `on_its_way.py`
no longer counts it as coming, and the reconciliation's count starts from that first answer; its second reading, thirty
minutes later, still requeues the request by itself. A person's ask of the season, or a search of the follow, does it
at once: the client is asked once more, and only an answer without the torrent requeues the request, the release
remembered as tried. A client that is silent, or holds it again, refuses. A torrent a journey stands for is left to it,
and no seeding obligation is touched.

**A one-off request, then a follow.** A season asked once is a follow of scope `request`, its asker `via` `request`. The
asker who then follows the show follows it: its `via` becomes `follow`. A stored follow of scope `follow` that no
requester follows is read as followed by them all, and the watch cycle writes it so. « Abandonner la demande » sends
`requestOnly=1`: on a medium followed meanwhile, `deleteFollow` refuses it `acquisition.now_followed` and the follow
stands.

**A season beside its episodes.** Detection decides one show and writes it in one transaction, its events after the
commit: no reader sees the episodes of a finished season waiting before the season absorbs them. A season reopened absorbs
them as a new one does. The queue and the counters leave out a waiting episode whose season is asked for
(`season.without_covered`); one that holds a torrent, or waits on a person, stays. Only an open season stands for its
episodes (`season.covers_its_episodes`, which the passes ask too): fallen back to them, it hides none, whatever torrent
it still holds.

**Atomic claims.** The service never reads then writes. `claim_for_search` is one `UPDATE … WHERE status='pending'`
inside `BEGIN IMMEDIATE`, true only when one row changed. `mark_grabbed` persists the status and the hash together and
is itself a compare-and-set over a live row (`pending`, `searching`, `available`): it answers whether it wrote, and a row
absorbed or deleted meanwhile stays as it is (the torrent it added still gets its provenance and seed obligation). The
grab's intent hook raises `GrabClaimLost` when the claim is lost, so the add never runs. A rerun finding the same hash
returns without emitting `GrabSucceeded` again, which closes the window between `add()` and the status write. Every failure branch moves the row out of `searching`; a row stuck there for over an hour (a
process killed mid-grab) is folded into the next run. There is no attempts cap: `attempts` counts cadence-paced
searches. No request is dropped for its age: the 30-day cutoff, applied at both passes, splits a season never found into
its episodes, and any other item goes on at the last tier's interval.

**Hard-filter defaults are permissive.** `min_resolution = None` is no floor, and a release whose resolution cannot
be parsed passes (`rank()` sorts it softly); a French-only or 1080p policy is a per-follow opt-in. The audio filter
parses the language markers of the release **title** (`\b(VFF|VFQ|VFI|VF2|VOF|TRUEFRENCH|MULTI|VOSTFR|VOST|VO)\b`, so
`MULTILINGUAL` is not `MULTI`), because `TrackerResult.audio` is the codec only.

**The hard filters, in order** (`_filters.py`, `_screen_one`): the tracker's TMDB identifier (`identity`), a category
that is no video (`not_video`), the medium's extras alone (`extras`), a disc image or a disc's folders (`disc`), adult content (`adult`), a cinema
recording, by its picture or its sound (`recorded`: CAM, HDCAM, TS, HDTS, TELESYNC, TC, TELECINE, MD), the resolution floor (`resolution`), the 3D exclusion
(`stereo_3d`), the audio (`language`), what the acquisition alone keeps to (`source`, `codec`, `track`), then the two cost limits (`cost_limits.py`): the size ceiling of what is asked (`over_size`) and
the freeleech-only trackers (`not_freeleech`). Last, over what is left: a film far too small for the resolution it states
(`too_small`: under 350 MB for a 1080p, when its other releases weigh six times that; they are those a grab could take
now, no sharper, no remux, of the same source when there is one, so a short film is kept and one is always left). A film's
release with no other to compare it with is judged by the film's length, read from TMDB only when the release is small
enough to be doubted (`undersized`, `film_length.py`), and an episode's or a season's pack by the lengths of the episodes
it holds, read from the show's own provider for the same doubt (`show_length.py`: each episode's, else the show's figure;
a provider that gives none judges nothing, one that does not answer has the search run again): under 800 kb/s in 1080p, 500 in 720p and 2 100 in 2160p for a film, 600, 400 and 1 800 for an episode, a quarter
more when the name states H.264, a quarter less for AV1 and VP9, and half more when it states no codec, which no real
film release was seen to do. The engine takes none of those, and keeps them for a
person's pick, as it does the names that state no year (`PICK_CAUSES`). A film's release whose title is
longer than the film's goes after every other one while TMDB does not say whether it is another film's, and alone it waits
for the next search (`may_be_another`). A release is counted under the first filter that refuses it. Before
them all, a season's or an episode's search keeps what is named so: when nothing is, every release that came back is counted under
`not_the_season` or `not_the_episode`, and named in the log (`acquire.search.none_of_the_wanted`). Every pick
goes through the same chain (`rank_candidates`): the search pass, the grab's own choice, a release a person names and
the `grab --dry-run` preview, which prints the count per cause.

**A show whose title carries its year** (`Doctor Who (2005)`) is searched without it first, which finds the names with and
without the year, then with it when nothing could be taken. A name that states the year of another show of the title is
dropped; one that states the show's own, or its season's, is taken; one that states none is taken only when TVDB or TMDB
says that no other show of the title has that season, else it waits for a person's pick (`namesake_shows.py`). A
provider that does not answer refuses the pass, which is tried again. A show whose title carries no year is searched as
its title is written.

**One acquisition's own changes to the profile** (`desired.py` `ProfileOverride`, `profile_override.py`). Stored in the
follow's own `quality_profile_json` under `override`, absent when nothing is changed, so every reader of
`resolve_effective_profile` has it: the search, the automatic grab, a pick, a replacement's floor, the `grab --dry-run`
preview. It holds only what was changed. *Kept* sources, codecs and French tracks refuse the rest, and a release whose
name does not say its source or its codec; the tracks measure French releases alone, so they never let another audio in.
Every mark of the name is read (`language_marks`): `MULTi.VFF` states MULTI and VFF, a bare `MULTi` proves no named
dubbing and « only VFF » refuses it. A French version goes before a subtitled one whatever the two score. A *preferred*
value is worth twice the best points the operator's ranking gives its criterion, under the criterion's weight:
`ranking_for` edits the ranking for the title and `rank()` stays the one formula. A REPLACEMENT TAKES WHAT THE GENERAL
RANKING SCORES ABOVE THE COPY IN PLACE (any version, where that copy's resolution was never read), and the title's profile only restricts it: `effective_quality` keeps the floor and
the kept lists of a request that carries a held copy, and drops its preferences and its VOSTFR exception. A better release
the profile alone set aside is counted as `better_off_profile`, never « not better ».
`tests/acquire/test_replacement_profile_only_restricts.py` walks every field, a new one included.

The floor, the VOSTFR exception and the override are ONE write (`setAcquisitionProfile`, `FollowService.set_profile`), in
one transaction; a part left out is left as it is, and is not one emptied on purpose. An account that joins an
acquisition others asked for sets its own floor alone. A write that moves the profile in force makes the requests it had
refused due again, once (`search_refused_again`: the waiting rows refused by a `PROFILE_CAUSES` cause, and the rows held
as `chosen_release_off_profile`), and asks one prime HELD to those rows (`AcquisitionJob.wanted_ids`): nothing is
detected, no other row is searched, and every other keeps its clock. A profile moved while a pass holds a row is seen
by that pass: a search it refused is searched again, and a grab reads the profile again just before the add
(`ProfileMoved`) and starts over under the new one, three times at most in one pass (`MOST_PROFILE_MOVES`). A row held
for a release a person picked is let go by that person's change alone (`FollowService._own_picks`), and a film still to
come out is made due without a pass being asked.

**Cost limits.** An episode, a film and a season each have a size ceiling (`acquire.max_episode_size_gb`,
`acquire.max_film_size_gb`, `acquire.max_season_size_gb`; `CostLimits.asked`), which refuses a release above it, and one
whose size the tracker does not state (zero). What weighs is the whole torrent; a double or a triple episode is
allowed an episode's for each it names, a pack of more than three an episode's in all. `acquire.freeleech_only_trackers` refuses, on a tracker it lists, a release
the tracker does not state freeleech: a tracker client sets `TrackerResult.freeleech_stated` when its answer carried the
field, and `TrackerResult.freeleech` reads `True`, `False`, or `None` when it did not say; `None` is refused (unknown is
never free). A search they refuse whole is `all_filtered` with the cause counted: the row stays pending and is searched
again at its cadence. A release a person names that a limit refuses is not added, and the grab's reason names the limit
(`chosen_release_over_size`, `chosen_release_not_freeleech`), never `chosen_release_gone`: the row is held
(`chosen_release_failed`). The stored
candidate keeps the fact (`wanted_candidate.freeleech`, migration 049), served on the contract's `Release`.

**Ratio cost and yield.** Measured and shown, read by no filter, no ranking and no obligation. A release's cost is its
size times the share its tracker counts (`TrackerResult.download_factor`: Torznab's and V3X's `downloadvolumefactor`,
digitalcore's freeleech flag as 0 or 1), `None` when the tracker states none: unknown, never 0. It is stored on the
candidate and, at the take, on `grab_cost` (migration 054), which no later search replaces; a grab recovered after a
crash is recorded with an unknown cost, and a torrent the client already held before the add
(`GrabOutcome.already_held`) with none: nothing was downloaded. `readRatioCosts` totals this environment's own grabs by tracker and by period of
Paris days, never earlier than `watch_state.grab_cost_since`; it is never the account's volume, which three environments
and the torrents added by hand share. Every pass of the seed sweep keeps the client's upload counter of each complete
torrent in its scope (`torrent_upload`, and one figure per Paris day in `torrent_upload_day`, kept 90 days): a counter
started again by a new add is added up, one that dips without a new add adds nothing. `readTorrentYields` serves the
upload per GiB kept since the first add and over about seven days, with the days the figure really rests on. A torrent
that left the client is kept two years.

**Dedup.** The key is the lower-cased `info_hash` when present, else `(title_core, year, resolution tier, release group)`
with a token-set normalisation and the size within about 2 %; the `VF`, `VOSTFR` and `VO` markers stay distinguishing
tokens; within a group the copy kept is chosen by eligibility, freeleech, silverleech, the tracker's ratio standing, then seeders. It is best effort: cross-tracker duplicates
whose cores and sizes do not align stay apart.

**A grab's seed obligation is written before its torrent is added** (`acquire/grab_obligation.py`), with the intent on
the request, in one transaction: a row that cannot be written stops the grab. Both are keyed on the payload's own hash,
the one the client reports; a payload with none is not added. Until the client is known to hold the torrent, the row
carries a mark (`unconfirmed_add:<hash>` in `watch_state`), and only a marked row is ever withdrawn. The orchestrator
has no path to the obligation store: it calls the service's hook. The dispatch then names the filed folder on the row
(`record_dispatch`), and writes it for a torrent no grab wrote one for.

## Anti-decisions (out of scope for 1.0)

Each was considered and declined; re-opening one needs a new design document.

- **No microservices.** The engine is synchronous, one process per command; the stores are local SQLite. The HTTP
  server and the supervisor are two processes over the same in-tree code, not a service split.
- **Accounts, not a tenant model.** Accounts and rights exist (`app/accounts/`): the Plex server's owner is the first
  Admin, and every route is authorised by the one perimeter. There is no multi-tenant isolation: one instance serves one
  library.
- **No plugin loader.** Providers, trackers and torrent clients are configured, not loaded from a folder; adding one
  edits source.
- **No cloud or remote storage.** Storage is local, directly attached disks; backup is the operator's. No object
  storage tier, no network filesystem.
- **No web scraping fallback.** Metadata comes from typed provider APIs (TMDB, TVDB, OMDb, Trakt); MediaElch is the
  manual fallback.

## Reference Documentation

Provider and tool references of `docs/reference/`: [`qbittorrent-api.md`](qbittorrent-api.md),
[`tmdb-api.md`](tmdb-api.md), [`tvdb-api.md`](tvdb-api.md),
[`omdb-api.md`](omdb-api.md), [`trakt-api.md`](trakt-api.md), [`plex-api.md`](plex-api.md),
[`ffprobe-api.md`](ffprobe-api.md), [`healthchecks-api.md`](healthchecks-api.md), [`fcm-api.md`](fcm-api.md),
[`c411-api.md`](c411-api.md). Library notes (rapidfuzz, tenacity, structlog…) are in [`libraries.md`](libraries.md).
