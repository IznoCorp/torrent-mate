# Event Bus

The in-process event bus is the runtime spine of the engine: the pipeline, the indexer, the scraper, the dispatcher, the
acquisition lobe, the supervisor and the tunnels emit typed events on it, and their subscribers (the console, Plex, the
Redis publisher, the push relay…) listen. This document is the reference: the primitives, the catalogue, the
serialisation contract, the correlation convention, the subscribers that ship, and how to add an event or a subscriber.
The processes the bus sits in are described in [`architecture.md`](architecture.md).

## Primitives

All of them live in `personalscraper.core.event_bus`.

- **`Event`**: the frozen, keyword-only dataclass every event subclasses. It carries five framework-managed fields:

  | Field | Type | Default |
  | --- | --- | --- |
  | `timestamp` | `datetime` | `datetime.now(UTC)` at construction. |
  | `source` | `str` | Derived in `__post_init__` as `<module>.<class>` when left empty; an explicit value is respected. |
  | `event_id` | `UUID` | `uuid4()` per instance. |
  | `correlation_id` | `str \| None` | A snapshot of `current_correlation_id` at construction; an explicit argument (even `None`) wins. |
  | `schema_version` | `int` | `1`. A per-class serialisation constant, bumped on the first breaking change of an event's shape once a cross-process consumer needs the distinction; today every event is at `1`. |

  `Event.__init_subclass__` registers every subclass whose module starts with `personalscraper.` in
  `_EVENT_CLASS_REGISTRY`, keyed by the class name. A test stub under `tests.` is not registered, so the registry's size
  is the production catalogue's.

- **`EventBus`**: the multicast dispatcher. `subscribe(event_type, callback)` returns a `SubscriptionToken`;
  `unsubscribe(token)` ignores a stale one; `emit(event)` calls, in order, the callbacks registered on the event's class,
  then on each ancestor along its MRO, so a subscriber on `Event` hears everything, after the subscribers of the concrete
  class. Within one class the callbacks run in subscription order.
  - A callback that raises is logged at `WARNING` (`event_emit_failed`, with the subscriber, the event type and id) and
    isolated: the later callbacks still run and the emitter never sees the exception.
  - Subscriptions are copy-on-write tuples and the MRO chain of an event type is cached, so a callback that subscribes
    or unsubscribes during an emit does not change the emit in flight, and a re-entrant emit is supported.
  - With no subscriber at all, `emit` returns after one check.
  - The dispatch is synchronous, on the emitter's thread: a subscriber returns fast or hands its work to a thread of its
    own (the Redis publisher, the Plex subscriber and the push relay all do).
  - A subscriber must not subscribe to the type it emits: the recursion would be caught by the same isolation and logged.
- **`event_to_dict`, `event_to_envelope`**: the serialisation helpers (see below).
- **`current_correlation_id`**: a `ContextVar[str | None]` read when an event is constructed.
- **`current_pipeline_run_uid`** and `current_run_uid()`: a second `ContextVar`, bound only by `Pipeline.run()` to the
  run's own `pipeline_run.run_uid`. A standalone single-step command does not bind it, so its stages stamp `NULL` rather
  than a uid no `pipeline_run` row owns.

The bus is process-scoped. A process builds one `AppContext`; the context holds the one `EventBus`; every component that
emits or subscribes takes it by injection. There is no module-level singleton: every emitting entry point takes
`event_bus: EventBus` as a required, non-optional parameter, enforced by
`tests/architecture/test_event_bus_required_signatures.py`.

## Event catalogue

The catalogue defines exactly 94 production event classes. The count is pinned by
`tests/event_bus/test_pipeline_events.py` (`len(_EVENT_CLASS_REGISTRY) == 94`), together with a factory for each class in
`tests/fixtures/event_samples.py`.

`personalscraper.events` imports every producer module of the engine, so that the classes register before any
reader of the registry: the pipeline, dispatch, verify, trailers, indexer, circuit-breaker, registry and acquisition
modules. The catalogue sits below the application layer and imports nothing from `personalscraper.app`: the classes of
the `personalscraper.app` packages register when `personalscraper.app.services` (or the package that defines them) is
imported, which every process that can emit them does.

`VerifyItemDone` used to be the one class outside the eager list. Unlike the other 93 classes it registered only when
`personalscraper.verify.run` was loaded. It is in the list now, and `tests/event_bus/test_verify_item_done_catalog.py`
proves it resolves without the verify step loaded.

Producers, by module:

- `personalscraper.pipeline_events`: `Pipeline.run` (`PipelineStarted`, `PipelineEnded`), `Pipeline._run_step`
  (`StepStarted`, `StepCompleted`, `StepErrored`), `PauseController` (`PipelinePaused`, `PipelineResumed`), and every
  step's per-item lifecycle (`ItemProgressed`: ingest, sort, enforce, clean, scrape, verify, trailers, dispatch; the
  scrape also from a tunnel's staging).
- `personalscraper.dispatch.events`: the dispatcher, once per folder moved (`ItemDispatched`, with the action `moved`,
  `merged` or `replaced`), and while it copies (`FilingProgressed`, at
  most one every two seconds while a copy has just begun, then one every ten seconds while it only moves on: [the progress of a copy](pipeline-internals.md#the-progress-of-a-copy)).
- `personalscraper.verify.events`: `verify.run.run_verify`, once per media item (`VerifyItemDone`, with the error codes).
- `personalscraper.trailers.events`: the trailers orchestrator, on a download (`TrailerDownloaded`).
- `personalscraper.indexer.events`: the scanner (`LibraryScanCompleted`, `LibraryScanSkipped`), the free-space guard
  (`DiskFullWarning`), the ids backfill (`Backfill*`), the library deletion (`LibraryItemsDeleted`),
  the answer given for files the catalogue does not know (`OffCatalogueAnswered`), and whatever new the
  index holds of a library medium: an episode renamed as another, a folder corrected, a filing told, an image or a
  catalogue obtained, files given back (`LibraryEpisodesCorrected`, emitted once the index holds it, never before).
- `personalscraper.core.circuit`: every circuit breaker, on its transitions (`CircuitBreakerOpened`, `Closed`,
  `HalfOpened`). The breaker is built with the bus and the event captures the run's correlation id.
- `personalscraper.api.metadata.registry._events`: the provider registry (`ProviderFallbackTriggered`,
  `ProviderExhaustedEvent`, `LockedCapabilityUnresolved`, `RegistryFanOutCompleted`, `RegistryBootValidated`) and the HTTP
  transport (`ProviderCallCompleted`, throttled to one per ten seconds per transport).
- `personalscraper.acquire.events`: the acquisition lobe and its services: follows, wanted rows, grabs, downloads,
  seed obligations, ratio, trackers, cross-seed, the pre-production purge, and the watcher trigger.
- `personalscraper.app.supervisor.events`: the supervisor's queue (`RunQueued`, `RunAdmitted`, `RunProgressed`, `RunSettled`).
- `personalscraper.app.tunnels.events`: the tunnel service and its rung runner (`Tunnel*`), the decision, staging and
  global-lever services (`DecisionsChanged`, `StagingChanged`, `PipelineStateChanged`).
- `personalscraper.app.system.events`: the component monitor (`ServiceStateChanged`).
- `personalscraper.app.configuration.events`: a configuration save, a secret set or a service started
  (`ConfigurationChanged`, the file's name only, no key
  and no value).
- `personalscraper.app.accounts.events`: the role and roster writes, a Plex sign-in, and what an account reads of itself in
  Profil, its sessions and its notices (`AccountRightsChanged`, `RosterChanged`, `PlexSessionOpened`, `OwnAccountMoved`).
- `personalscraper.app.playback.events`: what plays on the Plex server moved, a viewing was written
  (`PlaybackChanged`, `ViewingRecorded`), and the remote moved (`RemoteMoved`); no payload.
- `personalscraper.app.owed.events`: the retry of what a filed medium misses, once per try, whatever it gave (`OwedTried`).

The payload fields of every class, generated from the code:

| Class | Module | Payload fields |
| --- | --- | --- |
| `PipelineStarted` | `personalscraper.pipeline_events` | `report: PipelineReport` |
| `PipelineEnded` | `personalscraper.pipeline_events` | `report: PipelineReport` |
| `StepStarted` | `personalscraper.pipeline_events` | `step: str` |
| `StepCompleted` | `personalscraper.pipeline_events` | `step: str`, `report: StepReport`, `elapsed_s: float` |
| `StepErrored` | `personalscraper.pipeline_events` | `step: str`, `error_class: str`, `error_message: str`, `code: str` |
| `ItemProgressed` | `personalscraper.pipeline_events` | `step: str`, `item: str`, `status: str`, `details: dict[str, Any]` |
| `PipelinePaused` | `personalscraper.pipeline_events` | _(no fields)_ |
| `PipelineResumed` | `personalscraper.pipeline_events` | _(no fields)_ |
| `FilingProgressed` | `personalscraper.dispatch.events` | `item: str`, `disk: str`, `state: str`, `bytes_done: int \| None`, `bytes_total: int \| None` |
| `ItemDispatched` | `personalscraper.dispatch.events` | `item: str`, `target_disk: Path`, `category_id: str`, `action: Literal['moved', 'merged', 'replaced']`, `target_path: Path \| None`, `media_ref: MediaRef \| None`, `adds_media: bool`, `episodes: tuple[tuple[int, int], ...]` (the season and episode numbers the filing put in the library) |
| `VerifyItemDone` | `personalscraper.verify.events` | `item: str`, `status: str`, `errors: list[str]`, `checks_passed: int`, `checks_total: int`, `error_codes: list[str]` |
| `TrailerDownloaded` | `personalscraper.trailers.events` | `media_path: Path`, `trailer_path: Path`, `source_url: str` |
| `DiskFullWarning` | `personalscraper.indexer.events` | `disk_path: Path`, `free_bytes: int`, `threshold_bytes: int`, `items: tuple[str, ...]` (the followed downloads that wait for room, in one warning) |
| `LibraryScanCompleted` | `personalscraper.indexer.events` | `mode: str`, `scanned: int`, `errors: int`, `elapsed_s: float` |
| `LibraryScanSkipped` | `personalscraper.indexer.events` | `disk: str`, `reason: ScanSkipReason` |
| `BackfillStarted` | `personalscraper.indexer.events` | `scope: str`, `item_count: int` |
| `BackfillItemCompleted` | `personalscraper.indexer.events` | `item_id: int`, `item_title: str`, `ids_added: tuple[str, ...]`, `ratings_added: tuple[str, ...]` |
| `BackfillSkipped` | `personalscraper.indexer.events` | `item_id: int`, `item_title: str`, `reason: str` |
| `BackfillCompleted` | `personalscraper.indexer.events` | `scope: str`, `scanned: int`, `updated: int`, `skipped: int`, `failed: int`, `ids_added_count: int`, `ratings_added_count: int` |
| `LibraryItemsDeleted` | `personalscraper.indexer.events` | `media_count: int` |
| `OffCatalogueAnswered` | `personalscraper.indexer.events` | `files: int` |
| `LibraryEpisodesCorrected` | `personalscraper.indexer.events` | `files: int` |
| `CircuitBreakerOpened` | `personalscraper.core.circuit` | `breaker: str`, `failure_count: int`, `last_error_class: str`, `last_error_message: str`, `cooldown_seconds: float \| None` |
| `CircuitBreakerClosed` | `personalscraper.core.circuit` | `breaker: str` |
| `CircuitBreakerHalfOpened` | `personalscraper.core.circuit` | `breaker: str` |
| `ProviderFallbackTriggered` | `personalscraper.api.metadata.registry._events` | `capability: str`, `from_provider: str`, `to_provider: str`, `reason: Literal['circuit_open', 'network', 'empty_result', 'other']`, `exc_type: str \| None`, `item: dict[str, Any]` |
| `ProviderExhaustedEvent` | `personalscraper.api.metadata.registry._events` | `capability: str`, `attempted: tuple[AttemptOutcome, ...]`, `item: dict[str, Any]` |
| `LockedCapabilityUnresolved` | `personalscraper.api.metadata.registry._events` | `capability: str`, `match: ProviderMatch`, `chain_tried: tuple[str, ...]` |
| `RegistryFanOutCompleted` | `personalscraper.api.metadata.registry._events` | `capability: str`, `attempted: tuple[AttemptOutcome, ...]`, `eligible: int` |
| `RegistryBootValidated` | `personalscraper.api.metadata.registry._events` | `providers: tuple[str, ...]`, `capabilities: dict[str, tuple[str, ...]]` |
| `ProviderCallCompleted` | `personalscraper.api.metadata.registry._events` | `provider: str`, `latency_ms: float`, `ok: bool` |
| `SeriesFollowed` | `personalscraper.acquire.events` | `media_ref: MediaRef`, `title: str` |
| `SeriesUnfollowed` | `personalscraper.acquire.events` | `media_ref: MediaRef` |
| `AcquisitionChanged` | `personalscraper.acquire.events` | `media_ref: MediaRef` |
| `SuggestionsChanged` | `personalscraper.acquire.events` | `account_ids: tuple[str, ...]` |
| `BrokenObligationSeen` | `personalscraper.acquire.events` | `info_hash: str`, `source_tracker: str` |
| `FilmAcquired` | `personalscraper.acquire.events` | `media_ref: MediaRef`, `title: str`, `followed_id: int` |
| `WantedEnqueued` | `personalscraper.acquire.events` | `media_ref: MediaRef`, `kind: Literal['movie', 'episode', 'season']`, `season: int \| None`, `episode: int \| None`, `trigger: Literal['manual', 'automatic'] \| None` |
| `WantedAbandoned` | `personalscraper.acquire.events` | `media_ref: MediaRef`, `reason: str` |
| `SeasonAbsorbedEpisodes` | `personalscraper.acquire.events` | `season_wanted_id: int`, `media_ref: MediaRef`, `season: int`, `absorbed_ids: tuple[int, ...]` |
| `SeasonEscalatedAfterEpisodeFailures` | `personalscraper.acquire.events` | `season_wanted_id: int`, `media_ref: MediaRef`, `season: int`, `trigger_outcome: str`, `starved_episode_ids: tuple[int, ...]` |
| `SeasonFellBackToEpisodes` | `personalscraper.acquire.events` | `season_wanted_id: int`, `media_ref: MediaRef`, `season: int`, `reenqueued_count: int` |
| `GrabSucceeded` | `personalscraper.acquire.events` | `media_ref: MediaRef \| None`, `info_hash: str`, `source_tracker: str`, `category: str \| None`, `tags: tuple[str, ...]` |
| `GrabFailed` | `personalscraper.acquire.events` | `media_ref: MediaRef \| None`, `source_tracker: str \| None`, `reason: str`, `code: str \| None` |
| `GrabReswitched` | `personalscraper.acquire.events` | `media_ref: MediaRef`, `old_hash: str`, `reason: str` |
| `SeedObligationRecorded` | `personalscraper.acquire.events` | `info_hash: str`, `source_tracker: str`, `min_seed_time_s: int`, `dispatched_path: str \| None` |
| `SeedObligationBreached` | `personalscraper.acquire.events` | `info_hash: str`, `source_tracker: str`, `dispatched_path: str \| None`, `cause: BreachCause` |
| `LostSeedMoved` | `personalscraper.acquire.events` | `info_hash: str`, `source_tracker: str`, `files: Literal['gone', 'back', 'seeding']` |
| `SeedObligationSatisfied` | `personalscraper.acquire.events` | `info_hash: str`, `source_tracker: str`, `satisfied_by: str \| None` |
| `SeedObligationReleased` | `personalscraper.acquire.events` | `info_hash: str`, `source_tracker: str`, `released_by: str \| None`, `breached: bool` |
| `PreprodPurgeCompleted` | `personalscraper.acquire.events` | `purged: int`, `kept: int`, `dry_run: bool` |
| `RatioMeasured` | `personalscraper.acquire.events` | `tracker: str`, `observed_ratio: float`, `target_ratio: float` |
| `RatioPassChanged` | `personalscraper.acquire.events` | `run_uid: str` |
| `PlaybackChanged` | `personalscraper.app.playback.events` | none |
| `ViewingRecorded` | `personalscraper.app.playback.events` | none |
| `RemoteMoved` | `personalscraper.app.playback.events` | none |
| `RatioAlertRaised` | `personalscraper.acquire.events` | `tracker: str`, `ratio: float`, `threshold: float` |
| `TrackerAuthFailed` | `personalscraper.acquire.events` | `tracker: str`, `http_status: int \| None`, `media_ref: MediaRef` |
| `TrackerDisabled` | `personalscraper.acquire.events` | `tracker: str`, `reason: TrackerDisabledReason`, `since: int` |
| `TrackerReenabled` | `personalscraper.acquire.events` | `tracker: str` |
| `WatcherRunTriggered` | `personalscraper.acquire.events` | `reason: str` |
| `CrossSeedInjected` | `personalscraper.acquire.events` | `info_hash: str`, `tracker: str`, `source_tracker: str`, `source_hash: str`, `save_path: str` |
| `CrossSeedSearched` | `personalscraper.acquire.events` | `info_hash: str`, `tracker: str`, `state: CrossSeedPairState`, `entered_failure: CrossSeedReason \| None`, `origin_tracker: str \| None` |
| `CrossSeedExclusionChanged` | `personalscraper.acquire.events` | `info_hash: str`, `tracker: str \| None` |
| `CrossSeedDraftChanged` | `personalscraper.acquire.events` | `info_hash: str`, `tracker: str`, `status: Literal['draft', 'draft_missing', 'deleted']` |
| `CrossSeedRejected` | `personalscraper.acquire.events` | `info_hash: str`, `tracker: str`, `reason: str`, `source_hash: str`, `publication: float \| None`, `origin_tracker: str \| None` |
| `DownloadStarted` | `personalscraper.acquire.events` | `info_hash: str`, `title: str`, `provider: str`, `kind: str` |
| `DownloadProgressed` | `personalscraper.acquire.events` | `info_hash: str`, `title: str`, `progress: float`, `threshold_pct: int` |
| `DownloadCompleted` | `personalscraper.acquire.events` | `info_hash: str`, `title: str`, `provider: str`, `kind: str` |
| `TorrentRemoved` | `personalscraper.acquire.events` | `info_hash: str`, `tracker: str \| None`, `by: str` |
| `DownloadRates` | `personalscraper.acquire.events` | `entries: tuple[DownloadRate, ...]` |
| `DownloadsMoved` | `personalscraper.acquire.events` | `coming`: whether what comes changed too (a torrent removed, or back), for the figures of a show; what the queue says of the downloads under way changed at one reading (every 10 s while one is under way) |
| `RunQueued` | `personalscraper.app.supervisor.events` | `uid: RunUid`, `kind: RunKind`, `trigger: RunTrigger`, `joined: bool` |
| `RunAdmitted` | `personalscraper.app.supervisor.events` | `uid: RunUid`, `kind: RunKind` |
| `RunProgressed` | `personalscraper.app.supervisor.events` | `uid: RunUid`, `kind: RunKind` |
| `RunSettled` | `personalscraper.app.supervisor.events` | `uid: RunUid`, `kind: RunKind`, `settlement: Settlement` |
| `TunnelQueued` | `personalscraper.app.tunnels.events` | `tunnel_id: TunnelId`, `media_key: str \| None`, `season: int \| None`, `episode: int \| None` |
| `TunnelAdmitted` | `personalscraper.app.tunnels.events` | `tunnel_id: TunnelId`, `media_key: str \| None`, `season: int \| None`, `episode: int \| None` |
| `TunnelProgressed` | `personalscraper.app.tunnels.events` | `tunnel_id: TunnelId`, `media_key: str \| None`, `season: int \| None`, `episode: int \| None`, `rung: Rung` |
| `TunnelBlocked` | `personalscraper.app.tunnels.events` | `tunnel_id: TunnelId`, `media_key: str \| None`, `season: int \| None`, `episode: int \| None`, `reason: BlockReason`, `resumes: Resumes` |
| `TunnelResumed` | `personalscraper.app.tunnels.events` | `tunnel_id: TunnelId`, `media_key: str \| None`, `season: int \| None`, `episode: int \| None`, `reason: BlockReason` |
| `TunnelClosed` | `personalscraper.app.tunnels.events` | `tunnel_id: TunnelId`, `media_key: str \| None`, `season: int \| None`, `episode: int \| None`, `reason: ClosureReason` |
| `TunnelClosureSeen` | `personalscraper.app.tunnels.events` | `tunnel_id: TunnelId`, `media_key: str \| None`, `season: int \| None`, `episode: int \| None` |
| `TunnelDone` | `personalscraper.app.tunnels.events` | `tunnel_id: TunnelId`, `media_key: str \| None`, `season: int \| None`, `episode: int \| None` |
| `DecisionsChanged` | `personalscraper.app.tunnels.events` | `decision_id: str` |
| `StagingChanged` | `personalscraper.app.tunnels.events` | `media_id: str` |
| `PipelineStateChanged` | `personalscraper.app.tunnels.events` | `state: PipelineState` |
| `ServiceStateChanged` | `personalscraper.app.system.events` | `component: str`, `kind: ComponentKind`, `state: ServiceState`, `since: float \| None`, `key_refused: bool` |
| `ConfigurationChanged` | `personalscraper.app.configuration.events` | `file: str \| None` |
| `AccountRightsChanged` | `personalscraper.app.accounts.events` | `account_ids: tuple[str, ...]`, `cause: RightsChangeCause` |
| `PlexSessionOpened` | `personalscraper.app.accounts.events` | `account_id: AccountId`, `device: str \| None` |
| `OwnAccountMoved` | `personalscraper.app.accounts.events` | `account_ids: tuple[str, ...]` |
| `RosterChanged` | `personalscraper.app.accounts.events` | none |
| `OwedTried` | `personalscraper.app.owed.events` | `medium: str`, `kind: str`, `outcome: str` |

## Boundary-only AppContext rule

`AppContext` (`core/app_context.py`) is the frozen dataclass of the process-scoped services: the configuration, the
settings, the event bus, the provider registry, the torrent client, the acquisition handle, the tracker-health record and
the ports the engine writes through (run history, decisions, destruction). Only the **boundaries** build one; domain
modules take the service they need as a parameter, never the context.

`tests/architecture/test_app_context_boundary.py` enforces it with an AST scan: a function that declares an `AppContext`
parameter must be on the allowlist, and every allowlist entry must still exist. The allowlist holds `cli.main`, the
composition root's `build_app_context`, `commands.pipeline.run`, `commands.library.scan.library_index`, the three
`trailers.cli` commands (`scan`, `download`, `purge`) and `Pipeline.__init__`. To add a boundary, add its
`(module, qualified name)` to the allowlist in the same commit, with the reason in the message.

## Serialisation contract

A subscriber that persists or relays events needs a deterministic JSON shape:

| Value | Encoded as |
| --- | --- |
| `None`, `bool`, `int`, `float`, `str` | Itself. |
| `datetime` | An ISO-8601 string with its timezone. |
| `UUID`, `Path` | A string. |
| `Enum` | The member's `.value`. |
| A dataclass | A recursive dict of its fields, in declared order. |
| `list`, `tuple` | A JSON array (a tuple does not round-trip as a tuple on its own: the decoder rebuilds it from the annotation). |
| `dict` | A JSON object; a key that is not a `str` raises `TypeError`, because the decoder cannot recover its type. |
| Anything else | `TypeError`: the encoder fails loudly; add an explicit rule if a new kind must flow. |

`event_to_dict(event)` is the flat payload (the fields and the five base fields, no discriminator): use it for logging.
`event_to_envelope(event)` is `{"_type": "<ClassName>", "data": {<payload>}}`: use it when the receiver rebuilds the
class. No production code decodes one: the round-trip tests do, with `tests/fixtures/event_decoder.py`, which looks the
`_type` up in the registry and rebuilds the instance from its annotations.
The class name is part of the wire contract: renaming an event, or removing a field a subscriber reads, is a breaking
change.

## Correlation id

`current_correlation_id` is read in `Event.__post_init__`, so the id is frozen on the event at construction (emit does not
read it again). It is bound **once at a run's boundary** and reset at its end, never inside a domain function: a
breaker that emits from deep in a call stack inherits it from the boundary.

| Boundary | Bound to |
| --- | --- |
| `Pipeline.run` | The run's id. |
| `commands.library.scan.library_index` and the index job (`app/jobs/index.py`) | A fresh uuid per scan. |
| `trailers.cli` commands | A fresh uuid per invocation. |
| The per-step command boundary (`cli_helpers`) | A fresh uuid per invocation. |

A `ThreadPoolExecutor` worker started after the binding sees it. A long-lived emitter (a breaker built at import time)
carries the id of whichever run calls into it. Outside any binding the id is `None`, which the field allows.

## Subscribers that ship

`personalscraper/subscribers/` holds the engine's subscribers. A subscriber subscribes in its constructor and keeps its
tokens; `close()` unsubscribes them (idempotent). Whoever builds a subscriber owns its lifetime and closes it in a
`finally`.

- **`RichConsoleSubscriber`** (`rich_console.py`): draws the run on a `rich` console. It listens to `PipelineStarted`,
  `PipelineEnded`, `StepStarted`, `StepCompleted`, `StepErrored` and `ItemProgressed`: a banner, a header and a summary
  line per step, a fatal line on a step error, and a final panel of counts. The per-item and detail lines print only with
  `verbose`. The output is pinned by `tests/snapshots/rich_console_canonical.txt`. It is built when the run has a console
  (not `--headless`, not `--no-console`).
- **`DebugLogSubscriber`** (`debug_log.py`): subscribes once to `Event` and logs every event at `DEBUG` as
  `event_emitted` with its `event_to_dict` payload. Built by `--verbose`, independently of `--headless`.
- **`PlexSubscriber`** (`plex.py`): on `ItemDispatched`, asks Plex to scan the dispatched folder and aligns its
  match, but for one a person may have made ([`plex-api.md`](plex-api.md)), on a thread of its own so the dispatch is never held; `close()` waits, for a bounded time, for the work in
  flight. `build_plex_subscriber` returns `None` without a Plex token. It is wired outside `--headless`, since it makes
  the filed media visible rather than producing output.
- **`RedisEventPublisher`** (`redis_stream.py`): subscribes to `Event` and relays every event to the Redis stream
  (`web.stream_key`, `personalscraper:events` by default, trimmed to about `web.stream_maxlen` entries) so that another
  process sees it. The callback only enqueues on a bounded in-memory queue (1000 events) and a daemon thread does the
  `XADD`; each entry holds the envelope as JSON, the type and an `origin` of the form `<role>:<pid>`. It is fail-soft:
  Redis down is warned about once (`redis_publish_failed`) and the events are dropped; a full queue is warned about once
  (`redis_publish_queue_full`). `build_redis_publisher` returns `None` when `web.enabled` is false. The processes that
  build one (the pipeline run, the workers, the supervisor, the web process and the commands that act on the engine) name
  their role in `origin`.
- **`PostDispatchReconcileSubscriber`** (`dispatch_reconcile.py`): on `LibraryScanCompleted` (the enrich scan that follows
  a dispatch), runs the ownership-based reconciliation of the wanted rows, retires the follow of a film that arrived and
  emits `FilmAcquired`. It is wired at the dispatch roots only (the `dispatch` command, the dispatch step and a tunnel's
  dispatch), never for a plain `library-index`.

The application layer adds its own subscribers, wired by the composition root:

- the **push relay** (`app/notifications/push_events.py`), which turns eleven events into the pushes the accounts
  receive (the seed obligations, the ratio alert, a disabled tracker, the cross-seed failures, a step error, a full
  disk, an open breaker, a service state), on a worker of its own;
- the **sign-in notifier** (`app/accounts/sign_in_notice.py`), which tells an account of a new Plex session
  (`PlexSessionOpened`);
- the **follow service** (`app/acquisition/follows.py`), which re-projects the follows of the accounts whose rights moved
  (`AccountRightsChanged`);
- the **ratio alert** (`app/trackers/alert.py`), which listens to `RatioMeasured` and raises `RatioAlertRaised`;
- the **job relay** (`app/jobs/base.py`, `repeat_events`): a scheduled job builds its own context and bus, and repeats
  what that bus carries on the caller's bus. The worker streams that caller's bus to Redis while the body runs, so an
  open application hears the job; `seed-sweep` alone streams its own (`ScheduledBody.streams_itself`).

The interface's live feed is not a subscriber of the web process's bus: a process publishes to the Redis stream, and the
relay (`app/relay.py`) reads the stream and fans the envelopes out to the WebSocket clients, with the stream id as the
reconnect cursor, so a client that reconnects replays what it missed.

### The WebSocket protocol

The interface opens `/api/v1/events` (`http_v1/routes/events.py`); the one protocol it speaks:

1. A handshake from another origin is closed `1008` before the socket opens: a browser sends the cookie to a sibling
   subdomain.
2. The server **accepts first**, then reads the session cookie. A refused session therefore arrives as a close with the
   custom code **`4401`** on an open socket; closing before the accept would give a browser an opaque `1006` and no way to
   tell a sign-out from a network failure.
3. The first message is `{"type": "ws.hello", "data": {"build_commit": …, "last_id": …}}`: the commit the server booted
   with (the interface compares it with its own build and updates itself on a difference) and the stream's newest entry. A
   client holding no cursor adopts that `last_id`, so a reconnection before any event still reads the gap. The hello
   carries `"gap": true` when the client's `?last_id=` lies outside the entries the stream keeps, or the stream cannot be
   read: the replay is not all that was missed, so the interface reads everything again.
4. The entries after the client's `?last_id=` (an exclusive lower bound, a stream id) are replayed under the same rights as
   live delivery, then live events follow, each as `{"id": <stream id>, "type": …, "data": …}`.
5. A `{"type": "ws.ping"}` is sent at a fixed interval to every socket whose session lives; a socket whose session has
   ended is closed `4401`, one whose session cannot be read `1011`. A text frame a client sends is read
   and ignored.
6. A page may close at any moment, under the accept, a send or a close: its socket ends there, logged at debug, and is no
   error. Any other failure leaves the route and is logged as one.

A publisher that dropped events (Redis down, its queue full) writes one entry of type `ws.gap`, with no data, as soon as
Redis takes entries again. It is no bus event: every signed-in socket receives it, live or replayed, and the interface
reads everything again.

An event reaches an account only if its type is mapped to a right the account holds, or to a list of accounts it is on
(`http_v1/event_rights.py`); a type with no mapping reaches nobody. Rights are checked again at every delivery, so a right
withdrawn stops the feed at once.

## Writing a new event

1. **Pick the module.** A domain event lives in its domain's `events.py`; a pipeline-wide one in `pipeline_events.py`; an
   application-layer one in the `events.py` of its `app/` package.
2. **Define the dataclass**, frozen and keyword-only, documented:

   ```python
   @dataclass(frozen=True, kw_only=True)
   class MyDomainEvent(Event):
       """One line for the catalogue.

       Attributes:
           foo: What it carries.
       """

       foo: str
   ```

3. **Register it.** An engine event is imported in `personalscraper/events/__init__.py`. An application event needs its
   module imported by every process that can emit it (and by the catalogue tests, which list those modules).
4. **Add its factory** to `EVENT_SAMPLE_FACTORIES` in `tests/fixtures/event_samples.py`, with real data (no `MagicMock`);
   `test_every_event_has_factory` fails without it. Cover the envelope round trip.
5. **Update the pinned count** in `tests/event_bus/test_pipeline_events.py` and the count and the table in this document;
   the doc test checks the count and the rows of the run events.

## Writing a new subscriber

A class whose `__init__(bus, …)` subscribes, one method per event type, and a `close()`:

```python
class MyAlerter:
    """Say when a run starts and ends."""

    def __init__(self, bus: EventBus, sender: Sender) -> None:
        self._bus = bus
        self._sender = sender
        self._tokens: list[SubscriptionToken] = [
            bus.subscribe(PipelineStarted, self._on_start),
            bus.subscribe(PipelineEnded, self._on_end),
        ]

    def close(self) -> None:
        for token in self._tokens:
            self._bus.unsubscribe(token)
        self._tokens.clear()
```

Rules: subscribe in the constructor and nowhere else; keep every token; unsubscribe only in `close()`; return fast, or
hand a slow send to a thread; catch your own failures (the bus isolates them, but a log line with context beats a
`event_emit_failed`). To react to everything, subscribe to `Event`.

## Testing

- **A fresh bus per test.** `EventBus()` costs nothing; every `CircuitBreaker(...)` and every emitting entry point takes
  `event_bus=` explicitly, which the signature test enforces.
- **`CollectingSubscriber[E]`** (`tests/fixtures/event_bus.py`): stores what it receives, for "this emit happened"
  assertions: `sink = CollectingSubscriber(bus, ItemDispatched)`, run the code, then `sink.received`.
- **The factories registry** (`tests/fixtures/event_samples.py`): a real instance of each class, for tests that run over
  the whole catalogue (the round trip, the debug logger).
- **Assert through the bus**, not by calling a handler: build the subscriber on a real bus with a fake collaborator (a
  `rich.Console` over a `StringIO`, a recording Plex client), emit, and read the collaborator. A subscriber that works on
  a thread is joined (or its spawn patched to run inline) before the assertion.
- **Architecture guards**: the boundary test above, the required-bus signature test (an AST sweep of `personalscraper/`),
  `tests/architecture/test_event_schema_version.py` and `tests/architecture/test_registry_events_contract.py`.
