# External IDs Flow

How a media item gets its identifiers on the other metadata providers (TVDB, TMDB, IMDb) and its ratings from several
sources: the stored shapes, the scrape flow, and the backfill that closes the gaps. Read it when touching the scrape, the
backfill, the dispatch or the verify paths. The scraper's own rules are in [`scraping.md`](scraping.md); the registry
calls the flows use (`chain`, `fan_out`, `locked`, `cross_ref`) are in [`architecture.md`](architecture.md#provider-registry).

## Stored shapes

All three columns are on `media_item` in `library.db` ([`indexer.md`](indexer.md)).

### `external_ids_json`

```jsonc
{
  "tvdb": { "series_id": "9001", "episode_id": null },
  "tmdb": { "series_id": "5005", "episode_id": null },
  "imdb": { "series_id": "tt0944947", "episode_id": null }
}
```

- `NOT NULL DEFAULT '{}'`; a family the scraper never resolved is an absent key. Expression indexes cover
  `$.tvdb.series_id`, `$.tmdb.series_id` and `$.imdb.series_id`.
- `ExternalIds` and `ProviderIds` (`personalscraper/indexer/external_ids.py`) are the typed handle, with `ProviderFamily`
  (`tvdb`, `tmdb`, `imdb`). There are no flat `tmdb_id`, `imdb_id` or `tvdb_id` columns.

### `ratings_json`

```jsonc
{
  "entries": [
    { "source": "imdb", "score": "8.5/10", "votes": 1000000 },
    { "source": "tmdb", "score": "7.4/10", "votes": 12000 },
    { "source": "rotten_tomatoes", "score": "91%", "votes": 0 }
  ]
}
```

- The `source` values stored are `imdb`, `tmdb`, `rotten_tomatoes`, `metacritic` and `trakt` (`RatingSource`). The NFO
  writer uses Plex's and Kodi's display names (`themoviedb`, `rottentomatoes`); `nfo_utils._NFO_RATING_SOURCE_REVERSE`
  maps them back, so a `themoviedb` rating in an NFO lands as `tmdb` in the column.
- `score` is a string so that NFO-formatted values (`"8.5/10"`, `"87%"`, `"74/100"`) survive a round trip.

### `canonical_provider`

`"tvdb"` or `"tmdb"` (a `CHECK` constraint), or `NULL` for a row that never went through the flow below: `tvdb` for the
shows, `tmdb` for the movies. The column feeds the backfill and the doctor's coverage check. The **verify** step does not
read it: it derives the canonical family from the show NFO itself (`verify/checker.py`,
`_canonical_family_from_nfo`: the `type` of the `<uniqueid default="true">`, else the first `<uniqueid>`) and enforces
that every episode NFO carries a `<uniqueid>` of that type. The check is NFO-based, so it stays right when the column is
null or stale.

## The scrape flow (a TVDB-canonical show)

1. The TVDB search gives the match (`provider_id = N`); the episodes of each season are read from TVDB, each carrying its
   own ids (`ep.external_ids`, the TVDB id and sometimes the IMDb one).
2. `TvServiceMixin._build_episode_map` (`scraper/tv_service.py`) builds, per `(season, episode)`, the title, the still
   and the episode ids (`tvdb_episode_id`, and `tmdb_episode_id`, `imdb_episode_id` when known).
3. `xref_enrichment` (`scraper/_xref.py`) asks TMDB for the same `(season, episode)` pairs and **adds** the missing
   non-canonical episode ids; it never overwrites an existing value.
4. The episode matcher carries the `*_episode_id` keys through to each matched file, and `_generate_episode_nfos`
   (`scraper/tv_service_nfo.py`) writes each episode NFO with `<uniqueid type="tvdb" default="true">` and the other
   `<uniqueid>` rows.
5. At the confirmed write, `run_external_ids_pass` calls `resolve_external_ids`: every non-canonical id is re-validated
   (`validate_id` of the OMDb facade, against the expected title and year) and an id the facade rejects is dropped; the
   IMDb and Rotten Tomatoes ratings are fetched in the same pass. The pass returns the ids the NFO should carry and the
   ratings, folded into the canonical provider's own rating.

The pass is **fail-soft**: `resolve_external_ids` lets an exhausted OMDb quota (`OmdbQuotaExhausted`) rise, and
`run_external_ids_pass` catches it, like any unexpected error: every id is kept unvalidated and no external rating is
added. A rating-provider failure never aborts a scrape. Per family, an id is dropped when a wired facade was
consulted and did not confirm it (rejected, or errored: `xref_validate_id_rejected`, `xref_validate_id_failed`), and kept
unvalidated when no facade is wired (`xref_no_client_for_family`) so that OMDb not being provisioned never empties an NFO.

A movie follows the same shape with TMDB as the canonical family (`MovieServiceMixin._apply_movie_external_ids`). When the canonical
provider of a show is TMDB (TVDB unavailable, or without that show), the roles of the canonical and the cross-referenced family swap, and the
NFO writer flags the default `<uniqueid>` from `canonical_provider`.

## The backfill

`personalscraper library-backfill-ids [--show NAME] [--dry-run] [--ids-only] [--ratings-only]`
(`commands/library/scan.py`) is also the scheduled job `backfill-ids` (`app/jobs/backfill_ids.py`). Both call
`run_backfill_ids` (`indexer/scanner/_modes/backfill_ids.py`), which walks every `media_item` and:

1. finds the gaps with `detect_gaps` (`indexer/backfill_ids.py`): the **non-canonical** families with no `series_id`, and
   the rating sources (IMDb and Rotten Tomatoes by default) with no entry. The canonical family is never a gap;
2. fetches what is missing: the ids through `registry.chain(MovieDetailsProvider | TvDetailsProvider)`, restricted to the
   row's canonical provider (a peer in the chain cannot stand in for it), and the ratings through
   `registry.fan_out(RatingProvider)`;
3. merges with `merge_ids_without_overwrite` and `merge_ratings_without_overwrite`, which are strictly additive;
4. writes the row and emits `BackfillStarted`, `BackfillItemCompleted`, `BackfillSkipped` and `BackfillCompleted`
   ([`event-bus.md`](event-bus.md)).

The registry-level mechanics are in [`indexer.md`](indexer.md#registry-integration).

### Invariants

- **No cross-contamination.** `<uniqueid type="tvdb">` always holds a real TVDB id; the xref enrichment and the backfill
  never replace the canonical family.
- **Append-only ratings.** A source that has a rating keeps it; refreshing one means deleting it first. This stops a
  regression of a provider from silently downgrading a good score.
- **Idempotence.** A second pass over a fully populated row produces no write.

## Running the backfill

**When.** After `library-init-canonical` has filled `canonical_provider` (the first time); after a `library-scan` that
brought NFOs carrying ids the index lacks; after a provider outage (an item that failed with a transient 5xx or 429 is
retried by the next pass). It is idempotent and resumable.

**Verify.** The `library-doctor` check `canonical_provider_populated` passes when at least 50 % of the items have a
canonical provider (`--canonical-threshold-pct` sets the threshold). The detail:

```sql
SELECT COUNT(*) FROM media_item WHERE canonical_provider IS NULL;
```

**Provider limits.** The HTTP transport (`api/transport/_http.py`) retries a 429 or a 5xx with an exponential, jittered
back-off that honours `Retry-After` (the retry policy is per provider), under the provider's circuit breaker
([`pipeline-internals.md`](pipeline-internals.md#circuit-breaker)). OMDb has a daily quota: when it is exhausted the backfill disables the ratings for the rest of the pass
(`backfill_ratings_disabled_quota_exhausted`, a skip with the reason `omdb_quota_exhausted`) and the next pass picks the
rows up again.

**Scheduling.** `backfill-ids` is a job of the supervisor's catalogue (`app/schedulers/jobs.py`), a heavy one (it never
overlaps another heavy job): weekly on Sunday, 05:00 in production and 05:30 in the other environments, local time, while
`schedules.enabled` is on in `config/schedules.json5`. There is no PM2 cron for it; a cadence is overridden with
`schedules.jobs["backfill-ids"] = { enabled, cron }` ([`operations.md`](operations.md)).
