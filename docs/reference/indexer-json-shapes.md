# Indexer JSON Column Shapes

Every JSON column in the indexer schema (DESIGN §6.5) has a Pydantic
shape model in `personalscraper/indexer/schema.py`. This document provides
the canonical shape and a concrete example for each column.

> **Validation status:** `ArtworkInventory` is the only model
> that is genuinely instantiated at write time. The write sites are
> `personalscraper/indexer/scanner/_modes/_item_stage.py`
> (`_artwork_inventory_movie` / `_artwork_inventory_tvshow`, used during the
> item stage of `--mode full`) and
> `personalscraper/indexer/scanner/_modes/enrich.py` (`_inventory_artwork`,
> used during the enrich pass). The other models — `OutboxPayload`,
> `RepairPayload`, `ScanStats`, `ScanEventPayload`, `DeletedSnapshot`
> — currently serve as **documentation only**: production writers do
> `json.dumps` directly from a raw `dict` and readers parse with
> `json.loads` + `payload.get(key)`. The shapes below remain the
> contract; they are simply not enforced by the runtime today.

---

## `media_item.artwork_json`

**Pydantic model**: `ArtworkInventory` (`personalscraper/indexer/schema.py`)

Tracks which artwork types are present on disk for a media item. All fields
default to `false` so a freshly-indexed item can be written without probing the
filesystem.

```json
{
  "poster": true,
  "fanart": true,
  "landscape": false,
  "banner": false,
  "clearlogo": false,
  "clearart": false,
  "discart": false,
  "characterart": false
}
```

| Field          | Type    | Meaning                     |
| -------------- | ------- | --------------------------- |
| `poster`       | boolean | `poster.jpg` present.       |
| `fanart`       | boolean | `fanart.jpg` present.       |
| `landscape`    | boolean | `landscape.jpg` present.    |
| `banner`       | boolean | `banner.jpg` present.       |
| `clearlogo`    | boolean | `clearlogo.png` present.    |
| `clearart`     | boolean | `clearart.png` present.     |
| `discart`      | boolean | `discart.png` present.      |
| `characterart` | boolean | `characterart.png` present. |

Schema: `extra="forbid"` — unknown keys are rejected.

Generated virtual columns `has_poster` and `has_fanart` are computed directly
from this JSON via `json_extract()` and indexed for fast WHERE queries.

---

## `index_outbox.payload_json`

**Pydantic shape model (documentation only)**: `OutboxPayload`
(`personalscraper/indexer/schema.py`). The runtime apply functions in
`personalscraper/indexer/outbox/_apply.py` parse the dict directly — they do
not instantiate `OutboxPayload` — so the _real_ payload contract is
the set of `payload[...]` accesses inside each `_apply_*` function, not
the envelope fields on the Pydantic class. The shapes below mirror
those accesses verbatim.

### `op: "move"`

Apply function: `_apply_move` — UPSERTs a `media_file` row.

```json
{
  "disk_id": 1,
  "dst_rel_path": "films/Inception (2010)",
  "filename": "Inception (2010).mkv",
  "size_bytes": 8589934592,
  "mtime_ns": 1700000000000000000
}
```

`size_bytes` and `mtime_ns` may be omitted/null; in that case the row
is left to be reconciled by the next dir-mtime walk (DESIGN §17.1) and
the outbox row is still marked `'done'`.

A folder's deletion (`indexer/deletion.py`) sends an empty `dst_rel_path`
and the folder in `src_rel_path`:

```json
{
  "disk_id": 1,
  "src_rel_path": "films/Inception (2010)",
  "dst_rel_path": "",
  "filename": "Inception (2010)",
  "size_bytes": null,
  "mtime_ns": null
}
```

`_apply_removal` then retires, each with its `deleted_item` tombstone
(reason `folder_deleted`), the live `media_file` rows under that folder
whose file the mounted disk answers « no such file » for; a file still
there, or one whose stat answers another error, stays live. It then deletes
the folder's `path` rows and its subfolders' (`_prune_gone_paths`) that hold
no `media_file` row, live or retired, and whose folder a listing shows absent,
the disk's mount read a second time before the first delete; a parent or a
sibling row is never touched, and a failure of that step undoes it alone
without failing the row. Such a row is deduplicated on its `src_rel_path`.

### `op: "nfo_write"`

Apply function: `_apply_nfo_write` — UPDATEs `media_item.nfo_status`,
`tmdb_id`, `imdb_id`.

```json
{
  "disk_id": 1,
  "rel_path": "films/Inception (2010)/Inception (2010).nfo",
  "item_kind": "movie",
  "tmdb_id": 27205,
  "imdb_id": "tt1375666"
}
```

`rel_path` points at the `.nfo` file; the apply function resolves the
owning directory via `Path(rel_path).parent`. `item_kind` is
producer-only metadata — `_apply_nfo_write` never reads it. `tmdb_id` /
`imdb_id` are merged with `COALESCE`.

### `op: "artwork_write"`

Apply function: `_apply_artwork_write` — flips a boolean in
`media_item.artwork_json` via SQLite `json_set`.

```json
{
  "disk_id": 1,
  "rel_path": "films/Inception (2010)/poster.jpg",
  "kind": "poster"
}
```

The `kind` field is whitelisted by `_ALLOWED_ARTWORK_KINDS` in
`personalscraper/indexer/outbox/_apply.py` (DESIGN §9.6 defensive depth);
unknown values raise `OutboxPayloadError` before any DB UPDATE.

### `op: "trailer_download"`

Apply function: `_apply_trailer_download` — UPSERTs
`item_attribute(key='trailer_found')`.

```json
{
  "disk_id": 1,
  "rel_path": "films/Inception (2010)/Trailers/Inception (2010)-trailer.mp4",
  "trailer_path": "/path/to/drive_a/films/Inception (2010)/Trailers/Inception (2010)-trailer.mp4"
}
```

`rel_path` is the trailer FILE path; the apply function resolves the
owning directory via `Path(rel_path).parent` because the `path` table
stores directories, not individual files.

---

## `pending_op.payload_json`

**Shape model (documentation only)**: `OutboxPayload` — same shape model
as `index_outbox.payload_json`, same caveat that the runtime parses the
dict directly without instantiating the model.

`pending_op` rows are created when a write-through event targets an
**unmounted disk**. The payload is identical in shape to
`index_outbox.payload_json` (matching the apply-function dict accessors
listed above) — it is replayed into the outbox when the disk remounts.

```json
{
  "disk_id": 2,
  "dst_rel_path": "films/Dune (2021)",
  "filename": "Dune (2021).mkv",
  "size_bytes": 8589934592,
  "mtime_ns": 1700000000000000000
}
```

---

## `repair_queue.payload_json`

**Shape model (documentation only)**: `RepairPayload`
(`personalscraper/indexer/schema.py`). Not instantiated by the
runtime; each producer dumps its own dict (or `NULL`) into the
column.

The `RepairPayload` Pydantic model defines a `{context, discovered_at,
evidence}` envelope, but it is **documentation-only** — the runtime
never instantiates it. Each producer dumps its own dict (or `NULL`)
directly. The trigger reason is in the sibling `reason` text column on
the same `repair_queue` row; the discovery time is in the `enqueued_at`
column. `payload_json` carries detector-specific evidence only.

### Producer: `library-verify` (scanner `verify` mode)

```python
# personalscraper/indexer/scanner/_modes/verify.py — file missing on disk
payload_json=None
```

```json
// personalscraper/indexer/scanner/_modes/verify.py — size or mtime drift detected
{
  "expected_size": 4294967296,
  "actual_size": 4294967100,
  "expected_mtime_ns": 1714300000000000000,
  "actual_mtime_ns": 1714399999000000000
}
```

### Producer: `library-reconcile`

```json
// indexer/reconcile.py ~L423 — typical detector payload
{
  "detector": "merkle"
}
```

The `DivergenceItem.payload` field accepts `dict[str, object]`;
each detector chooses its own keys and is expected to keep them
forward-compatible.

---

## `scan_run.stats_json`

**Shape model (documentation only)**: `ScanStats`
(`personalscraper/indexer/schema.py`). The runtime serialises a raw
`dict[str, int]` directly via `json.dumps` in
`personalscraper/indexer/scanner/_scan_orchestrator.py` (the
`UPDATE scan_run SET stats_json` writes); the `ScanStats` Pydantic
class is documentation, not enforcement.

**Runtime keys differ from model fields.** The `ScanStats` Pydantic
class declares `files_walked`, `items_added`, `items_updated`,
`items_deleted`, `bytes_read`, `budget_exhausted` — but the runtime
writes different keys (`files_visited`, `dirs_visited`,
`disks_skipped`). The JSON and table below document the **runtime
shape**; the model fields are listed in the Notes section.

Written at scan completion (or on budget-exhaustion checkpoint). The
two write sites differ slightly in which counters are populated:

```json
{
  "files_visited": 8421,
  "dirs_visited": 312,
  "disks_skipped": 0,
  "disks_unfinished": []
}
```

| Field           | Type | Written by                                                   | Meaning                                                                                      |
| --------------- | ---- | ------------------------------------------------------------ | -------------------------------------------------------------------------------------------- |
| `files_visited` | int  | both branches (success + budget-exhausted)                   | Total files visited by the walker across all disks.                                          |
| `dirs_visited`  | int  | both branches                                                | Total directories visited.                                                                   |
| `disks_skipped` | int  | success branch only (omitted by the budget-exhausted branch) | Disks short-circuited by the Merkle root check (mode=quick) or unreachable-strikes guarding. |
| `disks_unfinished` | list | success branch only (omitted by the budget-exhausted branch) | `{"id", "label"}` of each disk the config lists that the scan did not finish (no mount, open breaker, unmounted, wrong sentinel, aborted walk); `id` is `null` for a listed disk with no `disk` row. Empty when every listed disk was read. Rows written before this key existed lack it. |

Notes:

- The `ScanStats` Pydantic class declares fields
  (`files_walked`, `items_added`, `items_updated`, `items_deleted`,
  `bytes_read`, `budget_exhausted`). Those are reserved for future
  runtime bookkeeping; today's writers do not populate them. Reader
  code treats missing keys as `0`/`False`.
- The budget-exhausted path writes `files_visited` + `dirs_visited`
  only (no `disks_skipped`); the post-mortem viewer should default
  the missing key.

---

## `scan_event.payload_json`

**Shape model (documentation only)**: `ScanEventPayload`
(`personalscraper/indexer/schema.py`). Permissive (`extra="allow"`),
not instantiated by the runtime.

**Current writers:** two call sites insert a `scan_event`. The scan orchestrator
(`indexer/scanner/_scan_orchestrator.py`) writes one row per scanned disk with
`event = "indexer.scan.disk_done"`, the payload below. The outbox drain (`indexer/outbox/_drain.py`) writes one row per
applied operation with `event = "outbox.<op>"` (`outbox.move`, `outbox.nfo_write`, …) and a minimal payload:
`disk_id`, `rel_path` and `filename` when the operation has them.

```json
{
  "disk_id": 1,
  "label": "drive_a",
  "files_visited": 3140,
  "dirs_visited": 122,
  "merkle_root": "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0"
}
```

**Reserved events** — the original DESIGN listed several other event
types (`indexer.scan.checkpoint`, `indexer.drift.tier1`,
`indexer.drift.rename`, `indexer.drift.oshash_collision`,
`indexer.fs.invalid_mtime`) which are emitted to the **structured
log** (structlog) but are _not_ persisted to the `scan_event` table.
Future work may move them into `scan_event` for queryable audit; for
now grep the log file for those event names if you need them
post-mortem.

---

## `deleted_item.payload_json`

**Shape model (documentation only)**: `DeletedSnapshot`
(`personalscraper/indexer/schema.py`). **Warning**: the Pydantic model declares
`kind: str` and `snapshot: dict`, which do NOT match most runtime payloads, so `model_validate_json()` on a real row
fails. Each writer builds its own dict with `json.dumps`; the `kind` and the `reason` are separate columns of the row.

**Writers**, by `kind`:

- `kind = 'file'`, reason set by the caller (the n-strikes soft-delete): `indexer/drift.py`, the soft-delete of a file
  not seen for N scans. The payload is a **flat snapshot** of the `media_file` row:

  ```json
  {
    "id": 305,
    "path_id": 47,
    "filename": "Inception (2010).mkv",
    "oshash": "a3f2e1d0c9b8a7b6",
    "size_bytes": 4294967296,
    "mtime_ns": 1714300000000000000,
    "miss_strikes": 3
  }
  ```

- `kind = 'file'`, `reason = 'subtree_pruned'`: `indexer/repair.py`, when a repair prunes a directory subtree and
  hard-deletes its file rows. The snapshot adds `release_id`, `disk_id` and `rel_path`, so that a prune that turns out
  wrong can be read back.
- `kind = 'item'`: a removed `media_item`. `phantom_rows.tombstone_item` (used by the phantom-row removal, the library
  deletion in `indexer/deletion.py` and `library-dedup-titles`) writes a wrapper, `{"kind": "item", "snapshot":
  {<columns of the row>}}`, with a caller reason such as `phantom_row_removed`. The ghost-item retirement
  (`indexer/ghost_items.py`, `reason = 'dispatch_path_gone'`) writes the row's columns **flat**, plus `dispatch_path`.
- `kind = 'release'` is reserved: no code path writes it.

---

## `scrape_decision.candidates_json`

**Pydantic model**: `DecisionCandidate`
(`personalscraper/scraper/decision_candidate.py`)

The `scrape_decision` table is in the environment's `app.db`, not in `library.db`. Each row stores a top-5 scored-candidate snapshot in
`candidates_json`. The column is a JSON array where every element
conforms to the `DecisionCandidate` model. Writers validate via
`model_dump` / `model_validate` before persisting.

```json
[
  {
    "provider": "tmdb",
    "provider_id": 27205,
    "title": "Inception",
    "year": 2010,
    "score": 0.92,
    "poster_url": "https://image.tmdb.org/t/p/w500/abc123.jpg",
    "overview": "A thief who steals corporate secrets through dream-sharing technology."
  },
  {
    "provider": "tvdb",
    "provider_id": 78901,
    "title": "Inception",
    "year": 2010,
    "score": 0.85,
    "poster_url": null,
    "overview": null
  }
]
```

| Field         | Type                 | Meaning                                                             |
| ------------- | -------------------- | ------------------------------------------------------------------- |
| `provider`    | `"tmdb"` or `"tvdb"` | The metadata provider that returned this candidate.                 |
| `provider_id` | int                  | Numeric identifier assigned by the provider.                        |
| `title`       | str                  | Candidate title as returned by the provider.                        |
| `year`        | int \| null          | Release year, or `null` when the provider did not return one.       |
| `score`       | float                | Confidence score (0.0–1.0) assigned by the matching engine.         |
| `poster_url`  | str \| null          | Provider poster URL, or `null` when no poster is available.         |
| `overview`    | str \| null          | Short plot summary, or `null` when the provider did not return one. |

Notes:

- The array length is at most 5 (top-5 candidates). A degenerate case
  (only one candidate returned by the provider) produces a single-element
  array.
- The model explicitly sets `extra="forbid"` via
  `model_config = ConfigDict(extra="forbid")` — unknown keys in
  the JSON are rejected at validation time.
- `year`, `poster_url`, and `overview` are nullable; they default
  to `None` when omitted.

---

## `scrape_decision.resolution_json`

**Written by**: `DecisionWriter.resolve`
(`personalscraper/scraper/decision_writer.py`), and by the engine's own identification (`record_engine_match`, `via =
"auto_match"`)

Populated when the operator resolves a decision (the interface's pick or search, or the CLI `scrape-resolve`). Stays
`NULL` for `pending`, `dismissed` and `superseded` rows; an engine-settled row keeps its choice here.

```json
{
  "provider": "tmdb",
  "provider_id": 27205,
  "via": "pick"
}
```

| Field         | Type                            | Meaning                                                                                                                       |
| ------------- | ------------------------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| `provider`    | `"tmdb"` or `"tvdb"`            | The metadata provider chosen for the re-scrape.                                                                               |
| `provider_id` | int                             | Numeric identifier assigned by the chosen provider.                                                                           |
| `via`         | `"pick"`, `"search_override"` or `"auto_match"` | `"pick"` when the operator selected an existing candidate; `"search_override"` when a live search returned a different match; `"auto_match"` when the engine settled the match itself. |

Notes:

- This is a **flat dict** written via `json.dumps` — there is no Pydantic
  model enforcing the shape at write time. The interface's
  response models (`personalscraper/http_v1/models/decisions.py`) read it as a choice with a `provider`, a
  `provider_id` and a `via`.
- `via` says how the choice was reached; the resolve machinery does not branch on it, and the interface reads it back.
