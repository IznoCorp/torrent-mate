# Config Overlay Layout

The configuration of one environment is a directory of JSON5 files: a master that lists the overlays, one overlay per
concern, and an optional `local.json5` of machine overrides. This page is the layout, the merge rules, the key ownership
and the way the application writes the files. The meaning of each key is in [`CONFIGURATION.md`](CONFIGURATION.md); the
environments that each hold such a directory are in [`operations.md`](operations.md).

## Where the directory is

`resolve_config_path` (`personalscraper/conf/loader.py`) picks the directory, first match wins:

1. the `--config` option of the command;
2. the `PERSONALSCRAPER_CONFIG` environment variable;
3. `./config/` relative to the working directory;
4. `config/` at the root of the installed package, for a command run from another directory.

A deployed environment sets `PERSONALSCRAPER_CONFIG` (and `PERSONALSCRAPER_ENV`, `PERSONALSCRAPER_ENV_FILE`) in its PM2
app, so that each environment reads its own directory outside every working tree ([`operations.md`](operations.md)). The
repository carries the template `config.example/` only; `personalscraper init-config` seeds a directory from it.

## The files

```
<config dir>/
  config.json5       master: config_version and the ordered list of overlays
  paths.json5        paths
  disks.json5        disks
  categories.json5   custom_categories, categories, category_rules, anime_rule, genre_mapping
  patterns.json5     staging_dirs
  encoding.json5     library
  scraper.json5      scraper, ingest, sort, fuzzy_match
  trailers.json5     trailers
  indexer.json5      indexer
  acquire.json5      acquire
  thresholds.json5   thresholds
  metadata.json5     metadata
  providers.json5    providers
  torrent.json5      torrent
  tracker.json5      tracker
  ranking.json5      ranking
  notify.json5       notify, push
  watch_seed.json5   cross_seed, watch
  web.json5          web
  pipeline.json5     pipeline
  schedules.json5    schedules
  local.json5        optional, last-wins overrides of this machine
```

`config.example/` holds the master and the twenty overlays above, each commented. The master's `overlays` list names them
in the order they are merged. The `process_clean` section of the `Config` model is deliberately in no overlay: its one
flag is reserved and not enforced, so it stays at its model default.

## Merge rules

1. The master is read; its `overlays` key is **popped** and the rest (`config_version`) becomes the merge base.
2. Each overlay is merged onto that base, in the order of the list (`merge_overlays`, `conf/overlay.py`). The merge is
   shallow per top-level key: an overlay's value replaces a base value as a whole.
3. Two overlays must not define the same top-level key: `ConfigConflictError`. The check names both files.
4. `local.json5`, when present, is merged last. It wins over every overlay and never raises a conflict, which makes it the
   place for a value that differs on one machine. The application refuses to save a key that `local.json5` overrides
   (`overridden_locally`), since the saved value would have no effect.
5. A declared overlay that is missing is a `ConfigLoadError`; a master that is missing is a `ConfigNotFoundError`
   ("run `personalscraper init-config`"); a file that is not valid JSON5 or a merged result the model refuses is a
   `ConfigValidationError`. The model is strict: an unknown key is refused.
6. Warnings are non-blocking and logged: among them the category orphan check, which compares the categories the
   library index holds with the declared ones (`indexer.config.category_orphan`) and points to
   `personalscraper config migrate-category`.

## Key ownership

| Top-level key | File |
| --- | --- |
| `config_version`, `overlays` | `config.json5` |
| `paths` | `paths.json5` |
| `disks` | `disks.json5` |
| `custom_categories`, `categories`, `category_rules`, `anime_rule`, `genre_mapping` | `categories.json5` |
| `staging_dirs` | `patterns.json5` |
| `library` | `encoding.json5` |
| `scraper`, `ingest`, `sort`, `fuzzy_match` | `scraper.json5` |
| `trailers` | `trailers.json5` |
| `indexer` | `indexer.json5` |
| `acquire` | `acquire.json5` |
| `thresholds` | `thresholds.json5` |
| `metadata` | `metadata.json5` |
| `providers` | `providers.json5` |
| `torrent` | `torrent.json5` |
| `tracker` | `tracker.json5` |
| `ranking` | `ranking.json5` |
| `notify`, `push` | `notify.json5` |
| `cross_seed`, `watch` | `watch_seed.json5` |
| `web` | `web.json5` |
| `pipeline` | `pipeline.json5` |
| `schedules` | `schedules.json5` |

## Seeding and keeping a directory in step

- `personalscraper init-config` copies `config.example/` to `./config/` (interactive prompts for the key values; `--yes`
  accepts the defaults, `--output` names another directory, `--dry-run` previews, `--force` overwrites).
- `personalscraper init-config --sync` is the additive update of an existing directory (the one `PERSONALSCRAPER_CONFIG`
  or `--config` names): it adds the files and the keys the template gained, and **never** changes or removes an existing
  key or value (`conf/sync.py`). A conflict of types keeps the target value and is reported apart. `--sync` and `--force`
  are mutually exclusive.
- Secrets never sit in these files: they live in the environment's `.env` file (`PERSONALSCRAPER_ENV_FILE`), read by name.

## The tracker economy block

A provider of `tracker.json5` may carry an `economy` block:

```json5
c411: {
  enabled: true,
  economy: {
    target_ratio: 2.0,        // required, at least min_ratio
    min_ratio: 1.0,           // the deletion floor
    min_seed_time: "72h",     // "<N><unit>" with s, m, h, d or w, or an integer of seconds
    hit_and_run_grace: "0h",  // the grace before a hit-and-run counts
    // hit_and_run_min_downloaded: 0.1,  // optional: owed from this part downloaded, completed or not
  },
},
```

A duration that does not parse is refused at load. The announce passkeys are **optional secrets**: a missing
`<TRACKER>_PASSKEY` never deactivates a tracker (`resolve_optional_secret`, `api/_activation.py`; the variable names are in
`.env.example`).

## Writes by the application

The interface edits the files through the configuration endpoints under `/api/v1/config` (`http_v1/routes/configuration.py`,
`app/configuration/save.py`). A save runs seven steps, in order:

1. the account holds the `configuration.write` right (a read-only instance forbids it);
2. the file is one of this environment's overlays and resolves inside the directory. The master and `local.json5` are
   **not** writable this way (`configuration.file_unknown`);
3. under a file lock, the digest the caller read is compared with the file's: a different one writes nothing;
4. the candidate configuration is validated whole, the isolation rules included, and no address may carry a password;
5. a tracker the save switches on is probed first;
6. a backup, an atomic write, and a commit in the directory's own git repository (local only, no remote:
   `conf/config_git.py`, fail-soft, so a git failure never blocks a save). Only the changed values are written: comments
   and the rest of the file stay as they were (`conf/json5_edit.py`). When the rewrite cannot keep them, the file is
   written whole under the header `// Written by TorrentMate <ISO-8601 time> — hand-written comments are not preserved.`;
7. an overlay the master does not declare yet is created, then declared; if the second write fails, the first is undone.

The backup of the file goes to `<config dir>/.backups/<name>.<UTC timestamp to the microsecond>.json5` (mode 600); the ten
most recent per file are kept. A refusal names keys and codes, never a value. The secrets of the `.env` file have their
own endpoints and are written, never read back (`app/configuration/secrets.py`).
