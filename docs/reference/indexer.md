# Indexer Reference

The media indexer (`personalscraper/indexer/`) is a SQLite-backed subsystem that
maintains a single queryable mirror of the configured storage disks. Its store is
`library.db`, one of the three stores of an environment (see
[`architecture.md`](architecture.md#processes-stores-and-environments)).

---

## Schema Overview

The database lives at `paths.data_dir / "library.db"` by default (`library-staging.db` and `library-dev.db` in the
other environments; configurable via `indexer.db_path` in `config/indexer.json5`; WAL mode). It must reside on a
WAL-safe filesystem, that is not NTFS-via-macFUSE and not an `unknown`-typed volume; an APFS volume mounted under
`/Volumes/` qualifies, and the `db_path` validator rejects only WAL-unsafe filesystem types, not a bare `/Volumes/`
prefix. The schema is the baseline `personalscraper/indexer/migrations/019_baseline.sql` and the migrations after it
(`PRAGMA user_version` 20): a database written by a newer release than the code is refused (`refuse_newer_schema`). The
table list gives the role of each table.

| Table | Role |
| --- | --- |
| `disk` | Stable disk identity by volume UUID; tracks mount path and unreachable-strike count. A walk error unmounts it only when its volume no longer verifies; each `library-index` restores the configured path of a disk whose volume verifies again. |
| `path` | Deduplicates `(disk_id, rel_path)` directory prefixes; holds `dir_mtime_ns` for skip. |
| `media_item` | One row per work (movie or show); carries metadata, `category_id`, `nfo_status`. |
| `item_attribute` | Flex-attribute table (beets pattern): arbitrary `key/value` pairs per item. |
| `season` | TV-only hierarchy; one row per season number of a `kind='show'` item. |
| `episode` | One row per episode within a season; title optional. |
| `media_release` | A specific version of a work (quality, edition, primary language). |
| `media_file` | Physical file; drift signal via `(size_bytes, mtime_ns, ctime_ns, oshash)`. |
| `media_stream` | One row per video, audio or subtitle stream inside a `media_file` (from pymediainfo). |
| `unread_video` | The videos a pass tried and read no track from (or no codec): the content tried, how many times, when, and the cause. The row leaves once the tracks are read. |
| `item_issue` | Scanner-detected quality issues per item (`junk_files`, `ntfs_unsafe`, …). |
| `index_outbox` | Write-through events from dispatch, the scraper and trailers; drained by the indexer. A drain removes the rows applied over 30 days ago, the newest row apart. An `nfo_write`, `artwork_write` or `trailer_download` row whose medium the index does not hold yet stays pending until it does, for 24 h, then fails; one whose file is gone from its disk is done. A failed row is retried by every drain for 24 h after it was written; a failed row that a later row for the same file supersedes is marked done instead, whatever its age. Past the 24 h, `library-doctor` counts the rows not superseded (`index_outbox_failed`) until a full `library-index` whose walk of their disk goes to its end, started after they were written, retires them. A walk retires only the ops whose facts it rewrites (`move`, `nfo_write`, `artwork_write`); a lost `trailer_download` row (only the enrich pass writes `trailer_found`) and a row naming no disk stay counted. A retired « file gone » change is then only at its first miss strike: the index lists the file until its strikes reach the soft-delete threshold. |
| `pending_op` | Hinted-handoff writes for unmounted disks; replayed on remount. |
| `repair_queue` | Drift discovered during a scan is enqueued here; drained by the repair worker. |
| `scan_run` | Audit log of every scan invocation: mode, generation, `stats_json`. |
| `scan_event` | High-frequency per-file and per-item events within a scan run. |
| `deleted_item` | Soft-delete tombstone for items, files or releases that were removed. |
| `unidentified_folder` | The media folders a scan saw and could not index, holding no provider id to be indexed by (no sheet, a sheet with no id): the library's « Sans identité » list, beside the rows with no id. A folder leaves it once it is indexed, is gone, or is no longer seen by a scan of its disk; a disk away keeps its own. The warning `indexer.item.skipped_no_provider_id` is said of a folder once, not at each scan. |
| `schema_version` | Singleton; mirrors `PRAGMA user_version`. |

The run history (`pipeline_run`), the decision queue (`scrape_decision`) and the destructive-operation journal
(`destructive_op`) are **not** in `library.db`: they belong to the application's store, `app.db` (its baseline
`028_baseline.sql` of `app/store/migrations/`). The indexer reads and writes them through the ports of
`core/`, never by opening that store.

JSON columns (`artwork_json`, `payload_json`, `stats_json`) are validated by
Pydantic models in `personalscraper/indexer/schema.py`; see
[`indexer-json-shapes.md`](indexer-json-shapes.md) for the canonical shape of each.

---

## Drift Policy

The indexer uses a multi-tier reconciliation strategy to detect and repair
divergence between the database and the disks without ever wiping live entries.

### Tier 1 — stat-only check (quick and incremental modes)

On each scan the walker calls `os.stat()` on every media file and compares
`(size_bytes, mtime_ns, ctime_ns)` against the stored row. If all three match
the file is unchanged; the `scan_generation` counter is bumped and the row is
left alone.

The comparison is **filesystem-aware**: the scan orchestrator resolves the disk's `FilesystemCapability` once per disk
(the same resolver the transfer layer uses, so scan and dispatch never diverge) and threads it into the scan modes. The
per-file compare (`fingerprint.normalize_tier1`, `round_mtime_ns`) and the gating layer (the Merkle root short-circuit,
the bulk-change freeze guard, the dir-mtime subtree skip) bucket mtime by that capability, as do the other consumers of a
stored Merkle root (`library-doctor`'s drift check and `library-repair`'s rewrite). The table and the details are in
[`storage.md`](storage.md#capability-table).

### Tier 2 — OSHash rename detection

When a file disappears on disk but a file with the same `oshash` appears at a
new path, the indexer applies a rename rather than a delete+insert. This
preserves the `media_item` row and all linked metadata.

### OSHash collision handling

If two distinct physical files hash to the same `oshash`, both files are
kept with distinct `media_file` rows; the collision is logged as
`indexer.drift.oshash_collision` at WARNING level.

### N-strikes soft-delete policy

A file that is not found on disk across **N consecutive scan generations** (N is
configurable via `indexer.json5: scan.n_strikes_for_softdelete`, default 3)
receives a soft-delete tombstone (`deleted_at` set, `deleted_item` row inserted).
Only `media_file` rows are soft-deleted. A human-readable `reason` is stored in
`deleted_item.reason`. A file a later scan sees again is resurrected: any write
of the walk (full, quick or incremental) sets `deleted_at` back to NULL and
`miss_strikes` to 0. When the full or quick walk resurrects a row whose size or
mtime differs from what it recorded, the file under that name is another one: its
`release_id`, `xxh3_partial`, `xxh3_full` and `enriched_at` are cleared, to be
linked and computed again. A tombstoned row is kept for that return and no act takes it out: System gives its
count as a figure (« Fichiers disparus »), never as something to clean, and it lights no badge.

A directory the walk cannot list (`PermissionError`) is reported by the walk
(`ScanVisitor.unreadable_dirs`) and its files are not « unseen »: they are stamped
with the current generation, so they take no strike and are not soft-deleted, and
their existing strikes stay as they are. `library-refresh-path` likewise keeps them
live and names the skipped directories. A file whose visit raises
`PermissionError` is sheltered the same way (`ScanVisitor.skip_unreadable_file`) and the walk goes on, so
the other files and the other disks are still scanned.

A file a filing replaced under another name (« S01E06-E08 » over « S01E06-E07 ») waits for no strike: the maintenance
that follows the filing, once the disk's scan has ended well, soft-deletes the files of the folders it filed into that the
scan did not see and that their folder, listed, lacks (`deleted_item.reason` `dispatch_replaced`,
`dispatch/post_maintenance.py`). A disk not mounted, or a folder that does not list, retires nothing.

### Two folders holding one id

`item_attribute(dispatch_path)` names a medium's own folder: the dispatch files there, and the deletions, the
obligations and the trailers read it. When several folders name the same provider id, a scan never moves it
(`personalscraper/indexer/own_folder.py`):

- the recorded folder stays the medium's own while it is there, or cannot be told gone (its disk is unplugged, its
  parent does not list). A disk removed from the configuration holds nothing back: a medium recorded there follows
  its copy on a configured disk;
- another folder naming the id is recorded beside it as a second folder. It never gives the medium its title, its NFO
  state nor its images;
- once the recorded folder is gone, the next folder scanned that names the id becomes the medium's own;
- a folder whose NFO is corrected to another id is that medium's alone: the first one no longer records it.

A full scan attaches the files of every recorded folder to its medium, those another medium holds included
(`release_linker.link_recorded_folders`), after its item stage and again after its walk. The deletions take the folders
holding a medium's files, so a corrected folder's files never stay with the first medium. Until that scan has run,
a deletion does not trust the index: it reads each folder's NFO as the folder is about to go, and one that names
another medium stays (`personalscraper/indexer/folder_identity.py`). « Another » is the scan's own answer: the canonical id
decides (TVDB for a show, TMDB for a film), a stale id beside it does not; without a canonical id in common, a provider
both name with two different ids. A deletion also reads a film's NFO under any name, where the scan reads the
film's name or its folder's alone: such a folder is kept until its NFO is renamed and the library indexed. The step reads the index
alone, no disk and no stream, so the library says an id held twice without waiting for an enrich pass.

### Ghost items

A `media_item` is retired — hard-deleted, its children going with it by
`ON DELETE CASCADE`, after a `deleted_item` tombstone (`kind='item'`,
`reason='dispatch_path_gone'`, a JSON snapshot of the row) — when all of these
hold (`personalscraper/indexer/ghost_items.py`):

- its `dispatch_path` lies on a configured disk whose mount is verified: a live
  `verify_disk_mounted` answers `MOUNTED_AND_VERIFIED` (the disk's sentinel
  names it). Any other answer — unmounted, mismatched, or no readable sentinel —
  freezes the disk's pass: the strikes go on for a disk with no sentinel, a hard
  delete does not;
- that folder no longer exists: `stat` answers `FileNotFoundError`. Any other
  error (EIO, EACCES…) freezes the disk's pass rather than count the folder gone;
- none of its files is live (all tombstoned, or none at all) — its files being
  those of its releases and the files linked to no release under its folder. An
  item whose folder vanishes therefore retires only after the file strikes have
  tombstoned its files — the same N full scans a file waits;
- no `pending` / `running` `repair_queue` row names it, one of its releases or
  one of their files (`scope` `item`, `release` or `file`): `scope_id` is a soft
  reference the cascade would leave dangling, so such an item is kept
  (`pending_repair`).

The guards are judged a first time to list the candidates, then again for each
ghost inside the pass's `BEGIN IMMEDIATE` transaction, just before its delete: a
folder or a live file that appeared in between keeps the item. Any error rolls
the disk's pass back. The pass refuses a connection that already has a
transaction open rather than commit or roll back its caller's writes.

A `library-index --mode full` that walked to the end applies it per disk, under
a cap: when more than 10 % of a disk's items (`MAX_RETIRE_SHARE`) would go at
once, none go on that disk and `indexer.ghost_items.capped` is logged with the
count. The summary lists the retired items under `ghost_items`, the capped
disks under `ghost_items_capped` and the disks whose pass failed (rolled back,
logged with its traceback) under `ghost_items_failed`. With `--dry-run` it lists
the items that would go and deletes nothing — a lower bound
(`ghost_items_lower_bound: true`): a dry run applies no strikes nor
soft-deletes, so an item whose last live files this very run would tombstone is
not listed yet. A backlog over the cap is cleared by
`library-retire-ghost-items`, which applies every other guard with no cap.
`media_release` rows are never deleted on their own.

An item whose folder was moved to another medium's does not wait for the strikes: at its start the supervisor retires
the items whose folder is gone and whose every video is another item's live file, same `oshash` and size, still on the
disk (`retire_moved_items`, tombstone `videos_moved`). An item that holds no video row at all goes too. The mount and
open-repair guards are the same; there is no cap, since a failing disk never gives a file to another item.

### Gone folders

A deletion retires a folder's files and leaves their rows, and with them the folder's own `path` row, which no walk
visits again: `library-doctor` counted it missing (`phantom_paths`) for good. A `library-index --mode full` that walked
to the end takes such rows out (`repair.settle_gone_folders`), after the strikes, the ghosts and the pending deletions,
and so does the supervisor every hour, once no scan holds the index (`app/tunnels/corrected_index.py`): when the disk
is mounted and verified, before the listings and again after them, the folder is positively absent from
its parent's listing, none of its files is live (a file the walks stopped finding keeps its folder until the N strikes
retire it) and no open repair waits on one of them. A disk whose ghosts were over the cap keeps its folders too. Each
retired file leaves a `deleted_item` record (`subtree_pruned`). The summary counts the folders under `gone_folders`;
with `--dry-run` it counts those that would go.

### What a filing is owed

Four things follow a filing, each apart from the others: the index scan of what it touched, the show's catalogue, the
end of the acquisition it answers, the reading of its files' quality (`app/tunnels/filed_index.py`, for the tunnel, the
batch and `personalscraper dispatch`). They are written down in `<data_dir>/filed-refreshes/` before the copy
begins and leave it once done. While the process that files lives the record is its own; killed, or failed after the
move, it leaves it to the supervisor, and a tunnel resumed past its filing tells the index that folder at once
(`tell_at_once`), then asks for the rest again. A folder not there is waited for a day, the crash recovery may put it
back. The supervisor does what is left, that folder alone, at growing intervals (one minute, up to
six hours, then once a day after 12 failures), also after a restart; an index held by a scan counts for no failure.
`library-doctor` counts what has waited for more than a day (`filings_unindexed`), corrections included.

**The index part is done once the folder has its row with every file of it linked**, for the filing as for each try
after it (`filed_index._told`): the folder no medium records is staged from its NFO, its files are scanned and linked,
then `reidentify.missing_of` compares what the index holds with the videos on the disk (`_walker.videos_below`: those a
walk records, by its own rules), whatever the scan answered. What is missing is logged
(`tunnel.filing_not_in_the_library`: `row`, `files` or `links`) and stays owed. A folder no provider id names can be
given a row by no pass: the library page lists it as unidentified (`unidentified_folder`) and it is no longer owed,
until a person's correction tells the index of it. One whose NFO could not be read is tried again. A folder left with
files and no medium while nothing owes it is put right by the weekly full scan, which stages every folder, then links
its files.

**An act that puts files in a filed folder with no filing beside it owes the same record** (`owe_written`): an image or a
trailer the hourly pass obtained, « Rendre au dossier », a rescrape. The next cycle (one minute) reads that folder again,
files and images included, and the pages are told; a cycle settles for 60 s, the rest waits for the next one.
`tests/architecture/test_filed_folder_writers.py` names every act that takes a filed folder's lock and what tells the
index of it: a new one without its line fails there.

Once a day, and each hour while some are left, the supervisor also reads the files no pass has read
(`read_unread_files`): 30 s at most, no lock held, never while a filing or a pipeline runs.

`readMediaFiles` serves what was read (`copies.tracks_of`): each video's resolution, codec, audio tracks and subtitles,
those beside it included; `tracks` is null while no pass has read the file, or once it was replaced.
`unplacedSubtitles` are the subtitle files of a show that no episode is known to go with, `unplacedVideos` its videos
that are no known episode's. The sheet says it all, how many videos are empty, and how many folders could not be read.

### Hard-delete exceptions

Besides the ghost retirement above and the `library-merge-duplicate-items`
merge (both leave a `deleted_item` tombstone), one `DELETE FROM media_item`
site exists in production code:

1. **`item_repo.remove_by_id()`**: called by `MediaIndex.rebuild()` in
   `dispatch/media_index.py`. It operates on
   **dispatch-attributed** rows that serve as a transient filesystem cache: they
   carry no independently scraped metadata (no seasons, no episodes, no NFO data)
   and are fully rebuilt by walking the disk. Hard-delete is correct because:
   - A clean-slate rebuild (`rebuild()`) requires removing stale entries completely,
     not tombstoning them — soft-deleted rows would still appear as candidates
     and require filtering in every dispatch lookup.
   - `ON DELETE CASCADE` propagates to `item_attribute` child rows automatically.

   Soft-delete would require a schema migration adding `deleted_at` to
   `media_item` **and** `AND deleted_at IS NULL` guards in every dispatch query,
   for no benefit on a cache rebuilt on demand from the filesystem.

### The dispatch's own folders

A copy that runs keeps `.tmp_copy_*`, `.tmp_dispatch_*`, `.tmp_merge_*` and `.tmp_replace_*` at a disk's root, and `.merge_backup` in a
show's folder. No walk enters them, in any mode (`scanner/_exclusions.py`, names from `core/dispatch_marks.py`). The rows
a scan wrote for them before that rule leave at the start of the next full, incremental or quick scan, without the wait of
the N strikes (`drift.retire_dispatch_marks`): only rows under such a name go, on a disk that answers, and no file is
touched. They are deleted, not soft-deleted, and one soft-deleted before goes too: it is no medium that could come back. The marker that declares a disk root a sandbox's own
(`.tm-preprod-root`, `.tm-dev-root`, `conf/sandbox_guard.py`) is left out and retired the same way, as is
`.torrentmate-kept`, where a disk keeps what a correction moved out of a folder.

### Repair queue

Any rename ambiguity, or manual `library verify` finding is
inserted into `repair_queue`. The repair worker (`indexer/repair.py:
drain(conn, budget_seconds)`) processes rows oldest-first within a configurable
time budget. Items in the queue that have not been processed in 7 days trigger a
WARN exit from `library status`.

---

## Scan Modes

The scanner (`personalscraper/indexer/scanner/`) supports four production modes
plus one utility mode. The mode is chosen with `--mode` on the CLI.

| Mode          | What it reads                                                       | Typical use                                      |
| ------------- | ------------------------------------------------------------------- | ------------------------------------------------ |
| `quick`       | Only directories whose `dir_mtime_ns` changed since last walk.      | Cheapest; O(changed dirs).                      |
| `incremental` | All directories; stat every file; no content hash.                  | Weekly maintenance; catches slow drift.          |
| `enrich`      | Files never read or changed since, videos with no track or no known codec, and Matroska files whose unnamed track's title was never looked for. | Back-fill mediainfo + NFO + artwork after add.   |
| `full`        | Every file on every disk, regardless of cached mtimes.              | Cold rebuild; after disk replacement.            |
| `verify`      | Re-stat every file; enqueue a repair on mismatch; no soft-delete. | On-demand quality gate (wraps `library-verify`). |

A filing reads its own files at once (`dispatch/post_maintenance.py`, `read_filed_files`): the headers of the files below
the folder just filed or corrected, for 30 s at most, with no lock held while a file is read. What the budget leaves,
and what no filing brought, is the `index_enrich` job's.

A film's or a show's NFO status, artwork and trailer are read in its medium's folder, whichever of its files is enriched and
whatever folder below holds it (a season, `CD1`, `BDMV/STREAM`, a release folder left inside). A pass over a whole disk also reads
again the folder of every film and show recorded without a valid NFO or a poster, though none of its files is due.

`library-keep-best-copy` holds a video's tracks as out of date when its modification or change time is after its reading.
No pass takes it again for the change time alone: the command reads again, before judging, those it compares and no other
(`indexer/read_headers.py`), a trial included.

A video whose tracks cannot be read is never stamped `enriched_at`: the pass logs `indexer.enrich.tracks_unread` with the cause,
records it in `unread_video` and tries it again at the next passes, five times for one content (`indexer/unread_videos.py`,
`ENRICH_DUE_SQL`). The readers are handed an open file and never a path: libmediainfo spells a path in the process's locale, and
under the C locale refuses every one that holds an accent. A file pays the read ceiling
(`indexer.scan.read_rate_mb_per_sec`) for the bytes read of it, not for its size. `library-doctor` counts the videos with no track.

A track's language is `media_stream.lang`: the field its container writes, `NULL` when it is left out (`en` too, for a Matroska
file: a reader's default). What the file says of it elsewhere is kept beside it, in `lang_ietf` (Matroska's newer field, which
mkvmerge writes alone for English) and `title` (`''` when the track has none, `NULL` when nobody looked for it). **Those two are
shown and decide nothing**: the sheet and the figure of the files without French read `library_view.shown_language`, and what
deletes, keeps, refuses or searches a file reads `lang` alone, for which such a track names no language.

`--disk LABEL` narrows any mode to a single disk and forces `max_workers=1` to
prevent accidental parallel I/O on the USB hub.

`--budget SECONDS` caps wall-clock time; when exhausted the scanner writes a
checkpoint and exits cleanly. The next invocation resumes from the checkpoint.

### Item stage (pass 1 of `ScanMode.full`)

`library-index --mode full` is a **two-pass, single-invocation** scan. Pass 1 is
the _item stage_ (`personalscraper/indexer/scanner/_modes/_item_stage.py`): a
directory-metadata pass that writes the rich `media_item` rows (title, canonical
provider, seasons/episodes, artwork inventory, `item_issue` flags) before any
file is walked. Pass 2 is the recursive file walk (`_walker.py`) that populates
`media_file` and `media_stream` rows. No prior `library-scan` is required: there is no
separate « scan then index » step.

| Public function                                                                                                                                    | Purpose                                                                                                                                                                                                                                   |
| -------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `build_item_row(*, title, kind, year, category_id, tvdb_id, tmdb_id, imdb_id=None, nfo_default=None, nfo_status, artwork_json="{}", ratings=None)` | Build a `media_item` **column dict** from parsed NFO inputs (provider IDs → `external_ids_json`); resolves `canonical_provider` via the kind-deterministic SSOT `_canonical.derive_canonical_provider`.                                   |
| `upsert_item_with_attrs(conn, row, attrs, issues=None, *, now_s=None)`                                                                             | Write `media_item` (via `item_repo.upsert`) + `item_attribute` + `item_issue` (each with `detected_at`) rows; idempotent on `(kind, title)` (the `item_repo.upsert` conflict key); replaces the whole issue set each scan.                |
| `scan_and_stage_dir(conn, media_dir, disk_cfg, category_id, kind, now_s=None)`                                                                     | High-level: parse the dir name, resolve the NFO, detect hygiene issues, build the row, upsert. No-NFO dirs are still indexed (folder-name fallback) and flagged (`nfo_missing` / `nfo_incomplete` in `item_issue`).                       |
| `_ensure_disk_row(conn, disk_cfg, now_s) -> DiskRow`                                                                                               | SELECT-by-label, then insert the `disk` row if absent before any FK-bearing write (in `_item_stage.py`). |

The library-wide pass-1 driver is `stage_library_items(conn, config, now_s=None)`,
which iterates disks × categories × media dirs and delegates each directory to
`scan_and_stage_dir`.

`dispatch/media_index.py` is the **single `media_item` creator** on the dispatch
side: both of its write paths share the `_item_stage` primitives, so dispatch
never re-introduces the prior `canonical_provider=None` degradation (the provider
is always derived deterministically from the on-disk NFO's provider IDs):

- `rebuild()` (empty-DB auto-rebuild) delegates each media dir to
  `scan_and_stage_dir` — the **full** stage (rich row + seasons + episodes +
  `item_issue`), byte-identical to `library-index --mode full`.
- `add()` (per-dispatch incremental, called from `dispatch/_movie.py` /
  `dispatch/_tv.py` on every move into permanent storage) builds the row via the
  shared `build_item_row` (+ `_nfo_metadata_for_dir`) — rich `canonical_provider`,
  no seasons/issues (those are added by the next `--mode full` walk) — plus the
  three `dispatch_*` flex attributes that trailers / `release_linker` join on.

---

## Query Language

`personalscraper library-search QUERY` delegates to `indexer/query.py: execute()`; its `FIELD_REGISTRY` is the list of
native fields.

### Token syntax

| Form                              | Meaning                                         |
| --------------------------------- | ----------------------------------------------- |
| `field:value`                     | Equality (or LIKE for `title`).                 |
| `field:value*`                    | Prefix match (`LIKE 'value%'`).                 |
| `-field:value`                    | Negation of the above.                          |
| `field:>=N` / `<=N` / `>N` / `<N` | Numeric comparison (INT fields only).           |
| `"quoted phrase"`                 | Bare title fragment, exact LIKE (no auto-`%`).  |
| `bare term`                       | Title fragment, auto-wrapped with `%` for LIKE. |
| `-bare_key`                       | Flex-attr presence negation.                    |

Multiple tokens are combined with `AND`.

### Field registry

| Field      | Maps to                                | Operators                                  |
| ---------- | -------------------------------------- | ------------------------------------------ |
| `kind`     | `media_item.kind`                      | equality                                   |
| `title`    | `media_item.title` (LIKE)              | equality, prefix                           |
| `year`     | `media_item.year`                      | equality, comparison                       |
| `disk`     | JOIN `disk.label`                      | equality                                   |
| `category` | `media_item.category_id`               | equality                                   |
| `tmdb_id`  | `media_item.tmdb_id`                   | equality, comparison                       |
| `imdb_id`  | `media_item.imdb_id`                   | equality                                   |
| `nfo`      | `media_item.nfo_status`                | equality (`missing` / `invalid` / `valid`) |
| `codec`    | EXISTS on `media_stream.codec` (video) | equality                                   |
| `lang`     | EXISTS on `media_stream.lang` (audio)  | equality                                   |
| `quality`  | EXISTS on `media_release.quality`      | equality                                   |
| any other  | Flex attr `item_attribute(key, value)` | equality, presence                         |

### Examples

```bash
# TV shows on one disk without a valid NFO
personalscraper library-search "kind:show disk:drive_a -nfo:valid"

# Movies from 2024 missing a trailer
personalscraper library-search "kind:movie year:2024 -trailer_found"

# All HEVC files
personalscraper library-search "codec:hevc"

# Title fragment (case-insensitive)
personalscraper library-search "Lost Highway"

# Unknown field → treated as flex attr
personalscraper library-search "plex_watched:true"
```

`QueryError` is raised (exit 2) for unknown _native_ fields used with comparison
operators, for `nfo` values outside `{missing, invalid, valid}`, and for syntax
errors such as unclosed quotes.

---

## Cold-Rebuild Playbook

After a disk replacement, a `library.db` corruption or an unclean unmount that left the index inconsistent: the
procedure is in [`storage.md`](storage.md#indexer-cold-rebuild-playbook) (the quick path `library-index --rebuild`, the
manual path, the scoped rebuild of one disk, the relink that follows). Read the result with `library-status`.

---

## Scheduled Jobs

The indexer's scheduled passes are jobs of the supervisor's catalogue (`personalscraper/app/schedulers/jobs.py`), fired
by its scheduler, in every environment, while `schedules.enabled` is on; there is no PM2 cron for them. The catalogue
holds the default cron of each job on prod and on the other environments, and a job's `enabled` and `cron` can be set
in the `schedules` configuration (`SchedulesConfig`). The jobs that touch the index:

| Job | Role | Heavy |
| --- | --- | --- |
| `index_full` | A weekly full scan (`library-index --mode full`). | yes |
| `index_enrich` | The enrich pass (`--mode enrich`). | yes |
| `backfill_ids` | The cross-provider id and rating backfill (`library-backfill-ids`). | yes |
| `catalogue_refresh` | Refreshes the aired-episode catalogue of the shows that need it. | no |

A **heavy** job writes the index for a long time: two never run at once. The other jobs of the catalogue (follow
detection, search, grab, the health check, the seed sweep and purge, the suggestions refresh, the cross-seed sweep) are
the acquisition side, in [`architecture.md`](architecture.md#processes-stores-and-environments). Dispatch also runs the
index maintenance that keeps the index fresh after a move (`dispatch/post_maintenance.py`, off with
`--no-post-maintenance`). A pass can also be started by hand with the CLI, or from the interface's maintenance actions
(`app/maintenance/`).

---

## State machine: media_file lifecycle

A `media_file` row transitions through 6 states from discovery to tombstoning.
Each transition is triggered by a specific scanner mode or maintenance command.

    discovered  (oshash=NULL, Stage A — created by walker on first sighting)
        |
        | enrich step computes oshash + extracts metadata
        v
    enriched    (oshash set, Stage B — full mediainfo + NFO + artwork available)
        |
        | release_linker matches file → media_release on oshash + provider IDs
        v
    linked      (release_id set; the file is bound to a known release)
        |
        | verify / full scan re-stats and bumps last_verified_at
        v
    verified    (last_verified_at = current scan epoch)
        |
        | (file disappears from FS, but oshash is still in BDD)
        v
    missed      (miss_strikes++ each scan where the file is not seen)
        |
        | after N strikes (default 3, configurable per-disk)
        v
    tombstoned  (deleted_at set; deleted_item row inserted; file row kept for audit)
        |
        | (the file is seen again by any scan)
        v
    verified    (deleted_at NULL, miss_strikes 0: resurrected)

Sites in code:

- `discovered` → `enriched` : `personalscraper/indexer/scanner/_modes/enrich.py`
- `enriched` → `linked` : `personalscraper/indexer/release_linker.py`
- `linked` → `verified` : `personalscraper/indexer/scanner/_walker.py` (mode=full)
- `verified` → `missed` : `personalscraper/indexer/drift.py::mark_missed_files`
- `missed` → `tombstoned` : `personalscraper/indexer/drift.py::apply_soft_deletes`
- `tombstoned` → `verified` : the walk's upsert (`personalscraper/indexer/scanner/_db_writes.py`)
  and the incremental visitor (`personalscraper/indexer/scanner/_modes/incremental.py`)

A `library-reconcile` run inspects the entire chain and flags inconsistencies
(e.g. a `linked` row whose `release_id` no longer exists in `media_release`).

The `media_file.miss_strikes` counter is a soft-delete guard: a single missed
scan must not tombstone, since macFUSE / NTFS can briefly hide files during a
remount or directory listing. The counter is reset to 0, and a tombstone lifted,
the moment the file is observed again: the walk itself proves it is there.

---

## Failure Recovery

### Corrupted database

Symptom: `library status` or `library index` exits 1 with `IndexerCorruptError`
in stderr (`SQLITE_CORRUPT` or integrity-check failure).

Recovery:

```bash
personalscraper library-index --rebuild
```

The `--rebuild` flag renames the existing DB to
`<db_path>.corrupt-<unix_ts>` (e.g. `library.db.corrupt-1714567890` inside the configured `data_dir`)
and runs a full Stage-A rescan from scratch.

### Stale lock

Symptom: `library-index` exits 1 with « indexer locked by PID <n> ».

The writer lock is a kernel `flock` on `<db_path>.lock`, with a JSON sidecar `<db_path>.lock.json` (`pid`, `started_at`,
`hostname`) written once the lock is held. The kernel releases the flock when its holder dies, so a crashed run never
leaves it held: a sidecar left behind is judged stale only after the flock is taken, and `core.sqlite.lock.stale_recovered`
is logged. If the message persists, the holder is alive: read its pid in the sidecar, and wait for it, or use
`--wait-for-lock <seconds>`. Do not delete the lock files.

### Partial migration recovery

Symptom: `library status` or `library index` exits 1 with
`IndexerMigrationError`; schema version is behind the expected version.

Recovery:

```bash
# Re-run migrations (idempotent — already-applied migrations are skipped)
personalscraper library-index --mode quick
```

If the schema is corrupt beyond migration recovery, use `--rebuild`.

### Disk-swap edge case (Merkle-delta freeze)

When a disk is swapped and the Merkle root delta exceeds the configured threshold,
the scanner freezes drift processing to prevent mass false-deletes. Bypass for a
single invocation:

```bash
personalscraper library-index --mode full --disk <id> --confirm-bulk-change
```

A frozen walk leaves a `scan_event` named `indexer.scan.bulk_change_frozen` with its `scan_run` (marked `failed`); its
payload holds the disk and what the sample counted (`gone`, `changed`, `unreadable`, `asked`). The System page reads it:
the last scan's state is `frozen`, with those counts and the option that lifts it.

---

## Registry integration

The `backfill-ids` driver (`personalscraper/indexer/scanner/_modes/backfill_ids.py`, run by `library-backfill-ids` and
by the `backfill_ids` job) is the indexer's main consumer of the `ProviderRegistry`. It receives the registry from the
`AppContext` and passes it to `run_backfill_ids()`; the registry is the only metadata-dispatch entry point, and the
driver extracts no typed provider client.

### What `backfill_ids` does with the registry

Two needs go through two registry operations:

1. **Ratings aggregation: `fan_out(RatingProvider)`.** Every rating-capable provider contributes its own notations (IMDb,
   OMDb, Rotten Tomatoes), so the only correct semantic is `fan_out`. The driver iterates
   `registry.fan_out(RatingProvider).values`, skips the providers whose source the row already has
   (`gap.missing_rating_sources`), and serialises each call into the `media_item.ratings_json` payload
   (`_call_rating_provider`).
2. **Canonical details lookup: `chain(MovieDetailsProvider | TvDetailsProvider)`.** When a row lacks the canonical id of
   its media type, the driver iterates the chain of the right capability and keeps the canonical provider (TVDB for
   shows, TMDB for movies). This keeps the per-family canonical-source invariant and still gets the chain's
   circuit-eligibility filter and its fallback events.

### Failure semantics

- `fan_out` returns an empty `FanOutResult.values` when every rating provider's circuit is open. That is a **partial
  success**: no error, and `attempted` carries the `circuit_open` reasons for telemetry. `RegistryFanOutCompleted` fires
  unconditionally.
- `chain` raises `ProviderExhausted` when every provider failed for a classified reason (`circuit_open`, `network`). The
  driver catches it and records the row as a partial backfill, keeping the `last_exception` message in the audit trail.
- A `CircuitOpenError` raised between the `fan_out` eligibility check and the call itself is caught locally and counts as
  an empty contribution (`_call_rating_provider`).

### See also

- [`scraping.md`](scraping.md#capability-cookbook): examples 2 and 3 give the `chain(MovieDetailsProvider)` and
  `fan_out(RatingProvider)` shapes used here.
- [`external-ids-flow.md`](external-ids-flow.md): the cross-provider id flow at the pipeline level, the source of truth
  for which provider is canonical per media type.
- [`architecture.md`](architecture.md#provider-registry): the registry's module layout and boot sequence.

---

## CLI Reference Summary

The option documentation is in [`commands.md`](commands.md). The library commands are single words joined by hyphens.

| Command | Exit codes | Notes |
| --- | --- | --- |
| `library-index [--mode M] [--disk D] [--budget S]` | 0 ok / 1 error / 2 bad argument / 3 bulk change frozen | The main scan command. |
| `library-index --dry-run` | 0 | Suppresses every write to the index. |
| `library-index --rebuild` | 0 ok / 1 error | Quarantines the old database, then scans from scratch. |
| `library-index --confirm-bulk-change` | 0 ok / 1 error | Bypasses the Merkle-delta freeze. |
| `library-status` | 0 healthy / 1 warning | Warns on a repair queue older than 7 days or deeper than 1 000 rows, and on category orphans. |
| `library-verify [--disk D]` | 0 ok / 1 error / 2 unknown disk | No soft-delete: marks for repair only. |
| `library-search QUERY [--limit N]` | 0 ok / 2 bad query | The flex-attribute query language. |
| `library-repair [--budget S]` | 0 ok / 1 error | Drains the repair queue within the budget. |
| `library-reconcile [--scope S] [--enqueue-repairs]` | 0 ok / 1 error | Divergence detection between the index and the file system. |
| `library-show ITEM_ID` | 0 ok / 2 not found | Prints all the data stored for one item. |
| `library-retire-ghost-items [--dry-run] [--disk D]` | 0 ok / 1 error | Retires the ghost items, with no cap. |
