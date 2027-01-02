# Storage Reference

The permanent disks: how they are configured, how dispatch chooses one, how the filesystem a disk carries changes the
transfer and the scan, and how to rebuild the index of a disk.

## Storage Disks

The disks are configuration, never code: `config/disks.json5` lists them, and every disk names the categories it
accepts. Nothing in the code knows a disk's name, its size or its brand.

```json5
{
  disks: [
    {
      id: "drive_a", // the label every command and every index row uses
      path: "/path/to/drive_a", // the mount point, or a folder under it
      categories: ["movies", "tv_shows", "anime", "audiobooks"],
      // fs_type: "hfsplus", // optional override of the detected filesystem, see below
    },
  ],
}
```

- A category is one of the eleven built-in ids (`movies`, `movies_animation`, `movies_documentary`, `tv_shows`,
  `tv_shows_animation`, `tv_shows_documentary`, `anime`, `audiobooks`, `standup`, `theater`, `tv_programs`) or a custom
  id declared in `config/categories.json5`, which also carries each category's folder name on the disks.
- `tv_shows_animation` and `anime` are one for the reader and the rules: a new animated series takes the first, a show
  held under the second stays there ([ruling of 2026-12-31](rulings/one-animated-category-2026-12-31.md)).
- A medium already held joins its folder, whatever category it would take today: a show is never split between two
  categories, and the index keeps the category of the folder. No scrape, rescrape nor correction moves a folder
  from one category to another.
- A category may sit on several disks; a disk may take several categories.
- Paths may contain spaces: quote them in a shell. The macOS file system is case-insensitive: rename a file whose case
  changes in two steps.
- `personalscraper info` prints each disk with its mount state and free space.

**On the machine that serves TorrentMate** the media disks are HFS+ and the backup disks exFAT. No NTFS
disk is left since 2026-11-02, and macFUSE is uninstalled. What this page says of NTFS is what the code does on a
machine that has such a disk, and for a filesystem it does not recognise.

## Move Rules (dispatch)

- **Movies** (category ids `movies`, `movies_animation`, `movies_documentary`, `standup`, `theater`): when a folder
  for the same title already exists on a disk, **replace it** with the staged version.
  Only a whole copy replaces, an episode too: a bonus, one disc of two or a video far shorter than the one held stays in
  the staging and is said ([`pipeline-internals.md`](pipeline-internals.md)).
- **TV shows** (`tv_shows`, `tv_shows_animation`, `tv_shows_documentary`, `anime`, `tv_programs`): when a folder
  already exists, **merge** the new episode files into it, replacing the episodes that exist. A double episode
  (`S01E05-E06`) replaces the single ones it names when it lasts long enough to hold them all, added up; otherwise, a
  length nobody could read included, it replaces none (`dispatch/doubles.py`).
- **A release's bonus videos** (`Featurettes/`, `Bonus/`…) are filed directly under the medium's folder, a show's named
  after their season when they do not say it (`process/bonuses.py`). None takes the place of another: one whose name is
  taken by a different file is numbered, in the staging and before a show is merged (`dispatch/bonuses.py`). A disc's
  structure moves whole. A release's fonts are left out like its other extra files.
- **The last arrival is the one kept**, for both, even when its quality is lower or it has fewer tracks: wanted by the
  operator, not a defect ([ruling of 2026-12-29](rulings/last-arrival-kept-2026-12-29.md)). It is said of the videos: a
  real image the library holds stays, the staged one gives way (`scraping.md`, « Images: where they come from »).
- **New media** (no folder on any disk): move to the eligible disk with the **most free space**.

**Matching an existing folder.** « Already exists » is resolved against the index (`library.db`) in three passes:
(1) the exact normalised folder name; (2) the **canonical provider id**: the staged item's NFO id (`<uniqueid>`: TVDB for
shows, TMDB for movies, the same provider-family separation as scraping) against the on-disk entry's
`external_ids_json`; (3) a fuzzy name. The id pass sits between exact and fuzzy so a title already on disk under another
folder name (a localised title, a wrong year, such as `Rick et Morty (2006)` and `Rick and Morty (2013)`, both TVDB
`275274`) is recognised as the same item and merged or replaced into its existing folder, not filed as a duplicate. The
on-disk folder keeps its own name. An item whose `external_ids_json` is empty falls through to the fuzzy pass, which
never answers another part or another year (`namesakes.names_contradict`): the item is then filed as new. The id pass
never overrides an exact-name hit and never crosses provider families.

## Disk Space Threshold

```
free_space_gb >= max(min_free_gb, item_size_gb * 1.5)
```

`conf.resolver.pick_disk_for()` selects the target disk for a new item. A disk is eligible only when it is mounted (see
[Mounted means a mounted volume](#mounted-means-a-mounted-volume)), accepts the item's category and satisfies the
formula: the 1.5 factor leaves room for rsync's temporary and partial files, and `min_free_gb` is an absolute floor.
What an interrupted filing already copied onto a disk counts as free there: the next attempt goes on from it.
`get_disk_status()` returns a `DiskStatus` with the free space. Movie and TV routing is inline in the dispatcher:
`dispatch_movie()` replaces, `dispatch_tvshow()` merges.

## Free space: one authority

`core/disk_space.py` is the only reader of a disk's free space (`tests/architecture/test_one_reader_of_free_space.py`
refuses another `disk_usage` or `statvfs`). What is **promised** is not free to everybody:

| Who asks | Counts on |
| --- | --- |
| Shown to a person, warned about, a database write | what the disk says now |
| A filing, an ingest, a wait and its lift, an episode correction | free, less what the other filings under way have still to write |
| The ratio module | free, less the filings and the downloads under way |
| The trailers, which read no download client | free, less the filings under way |

- **A filing goes first.** No download and no module's torrent is held against it. The ratio module keeps its floor
  (`rwk.free_space_floor_gb`) above what is left once the filings and every download of the client are taken off.
- **A filing under way** is one file in `~/.cache/personalscraper/disk-promises/`, shared by the machine's
  environments, held by its kernel lock for the time of the copy: a run that dies reserves nothing.
- **Bytes count once**: a promise is the size less what is already written, a download what it has still to receive.
- **An unreadable disk is unknown**, never zero nor endless. Promises that cannot be read hold the modules, never a
  filing.
- **The staging alert** says a disk is short only when it is: a torrent that the copies under way alone defer is told
  to nobody.
- A disk is matched by its volume: two folders of one volume share one free space. A download whose folder is not
  said counts on every disk.

## Filesystem capability layer

The transfer and the scan adapt to the filesystem of each disk through a `FilesystemCapability` strategy table
(`personalscraper/indexer/_fs_capability.py`). The same `resolve_capability(path, fs_type_override)` is read by the
transfer layer (`dispatch/_transfer.py`) and by the indexer's scanner, so a disk's filesystem is honoured the same way
end to end. An explicit `fs_type` in `disks.json5` wins and skips the probe; otherwise the type is detected with
`probe_mount`; an unmounted path or a non-Darwin host falls back to the restrictive `unknown` entry.

### Mounted means a mounted volume

A disk's `path` is usually a folder under `/Volumes/`. When the volume is not mounted (after a reboot, a failed mount) a
folder of that path can still exist on the system disk, so `path.exists()` does not say « mounted ».
`is_mounted(path)` (`personalscraper/core/sqlite/_fs_probe.py`) is true only when the path exists and its nearest mount
point, read live with `os.path.ismount`, is not `/`. Every place that means « the disk is there » goes through it: the
disk status, the dispatcher's existing-copy scan, the media index, the indexer's item stage, the library audit, the
disk cleaner, the tunnels' arrivals, the System page, the configuration load warning. It is read live, unlike
`probe_mount`, whose `mount` output is cached for the process. The crash-recovery sweep is the one place that does not
use it: its roots include the staging folder, which may legitimately live on the system disk.

A disk that is not mounted, or whose root cannot be listed, is never read as a disk without the medium. When the
existing-copy scan finds the medium on no disk it read and some configured disk could not be read, the dispatch
files nothing and skips the medium with `step.dispatch.existing_copy_unknown`, naming the disk. The medium stays
staged until that disk reads again. A copy found on a readable disk is a known answer, whatever the other disks.

### The probe

One cached `probe_mount(path)` (`core/sqlite/_fs_probe.py`; `indexer/_fs_probe.py` re-exports it) reads `mount` once
per process, with a 10 second timeout. `canonical_fs_type` matches the NTFS-via-macFUSE driver tokens by substring
(`ufsd_ntfs`, `fuse_osxfuse`, `osxfuse`, `macfuse`, `ntfs`, `fuse-t`).

### Capability table

| fs_type | rsync extra flags | Unix perms | Apple metadata | NTFS name check | ctime in tier-1 | mtime granularity |
| --- | --- | --- | --- | --- | --- | --- |
| `ntfs_macfuse` | `--no-perms --no-owner --no-group --no-times --omit-dir-times` | blocked | excluded | yes | yes | exact (1 ns) |
| `unknown` | the same as `ntfs_macfuse` (restrictive fallback) | blocked | excluded | yes | yes | exact (1 ns) |
| `apfs` | none beyond `-a --inplace --partial` | allowed | allowed | no | yes | exact (1 ns) |
| `hfsplus` | none beyond `-a --inplace --partial` | allowed | allowed | no | yes | 1 s |
| `exfat` | `--exclude=.DS_Store --exclude=._*` | allowed | excluded | no | no (no ctime) | 2 s |
| `ext4` | none beyond `-a --inplace --partial` | allowed | allowed | no | yes | exact (1 ns) |

`unknown` must equal `ntfs_macfuse`: a permissive default on an unrecognised filesystem could write Unix permissions or
AppleDouble files to a real NTFS disk. The complete `ntfs_macfuse` prefix is pinned in `_fs_capability.py::_NTFS_RSYNC_FLAGS`
and by a golden test (`tests/dispatch/test_transfer_argv.py`):

```
-a --no-perms --no-owner --no-group --no-times --omit-dir-times --inplace --partial --exclude=.DS_Store --exclude=._*
```

The flags that the table lists as perms and times are only part of it: the AppleDouble excludes apply to every
filesystem marked « excluded » (`ntfs_macfuse`, `unknown`, `exfat`).

**The drift comparison follows the capability.** The tier-1 comparison of the scanner (`fingerprint.normalize_tier1`,
`round_mtime_ns`, used by the `quick` and `incremental` modes) drops ctime on `exfat` and floors mtime to the
granularity of the filesystem. The same bucketing governs the gates of those modes: the Merkle root short-circuit, the
`compute_merkle_delta` bulk-change freeze guard (`DiskBulkChangeDetected`) and the dir-mtime subtree skip, so sub-bucket
jitter on a coarse filesystem cannot defeat the short-circuit nor trip the freeze on a healthy disk. For `ntfs_macfuse`,
`apfs` and `ext4` the bucketing is the identity. Every other consumer of a stored Merkle root buckets through the same
helper (`_build_disk_fingerprints`): the `library-doctor` drift check and the `library-repair` rewrite, so a stored root
is never compared against a raw recomputation.

### Operator override

To force a type, for instance when a driver token is not recognised, set `fs_type` on the disk in
`config/disks.json5` (`"hfsplus"` unlocks Unix permissions and disables the NTFS name check). Without it, the type is
detected.

### NTFS via macFUSE

No disk of that machine is concerned any more. A disk that probes as `ntfs_macfuse` has these constraints, each
already handled by the table above:

- **No Unix permissions.** `chmod`, `chown` and `chgrp` are no-ops or fail with `EPERM`; every file reads
  `rwxrwxrwx`. `rsync -a` would fail on times and permissions, hence `--no-perms --no-owner --no-group`.
- **Deletion failures are metadata failures.** `os.chmod()` before a retry has no effect: a failure on `.actors/` or
  `.DS_Store` is an NTFS metadata problem, not a permission problem.
- **Mount flags.** At the start of a scan the indexer checks the flags of the mount and emits the warning
  `indexer.disk.mount_flags_missing` when one is absent; a missing flag degrades I/O or lets macOS inject metadata
  files, and never aborts the scan: `noatime` (without it each sequential read of a scan writes back to the NTFS
  journal), `noappledouble` (no `._<name>` sidecar files), `noapplexattr` (no extended attributes stored in the volume),
  `defer_permissions` (unprivileged access without a SUID helper), `allow_other` (a daemon running as another user, such
  as Plex, can read the mount). `nodiratime` is Linux-only: `noatime` covers both on Darwin.
- **Ghost entries.** A deleted entry can linger in a directory listing; `library-ghost-audit` lists them and
  `library-retire-ghost-items` retires the index rows ([`indexer.md`](indexer.md#ghost-items)).

## Scan budgets

A full scan reads every file header of every disk, so it is bounded in time and resumable. `--budget <seconds>` on
`library-index` (or `indexer.scan.budget_seconds` in `config/indexer.json5`, 1800 by default) caps one run: when it is
spent the scanner writes a checkpoint and exits, and the next run resumes from it. `--no-budget` lifts the cap for a
run that must finish. The scheduled scans are jobs of the supervisor's catalogue (`app/schedulers/jobs.py`, marked
`heavy`: never two at once).

- `--mode quick` (Merkle short-circuit and dir-mtime skip) is the cheap, frequent scan; `--mode incremental` reads only
  what changed; `--mode full` walks every file and is kept for maintenance windows; `--mode enrich` reads the streams of
  the files not yet enriched; `--mode verify` re-stats every indexed file and escalates mismatches to the repair queue
  without soft-deleting.
- The I/O of a scan is shaped by `indexer.scan.max_workers_total` (2 by default, capped by the number of mounted disks)
  and `indexer.scan.read_rate_mb_per_sec` (80 by default; `null` is unlimited): the reader charges each video's whole
  size to that shared limit, so the limit, not the disks, sets the pace of the enrichment.
- Measure before you plan: the duration of a pass depends on the disks, the bus and the library. `scan_run` rows in
  `library.db` and `library-status` hold the durations of the earlier passes.

## Indexer cold-rebuild playbook

Use it after: `library.db` is corrupt (`library-status` fails with `IndexerCorruptError`) and no backup of it is at hand;
the database was lost with the data folder; an unclean unmount left the index inconsistent with the disks. **Every disk
must be mounted**: a fresh index holds no title of a disk that is away, and followed shows would be asked again. For a disk that
was replaced, see « One disk » below.

The database is `library.db` in `paths.data_dir`, with the environment's suffix outside production
(`library-staging.db`, `library-dev.db`); `indexer.db_path` overrides it.

**Quick path.**

```bash
# Quarantine the existing database and rescan from scratch.
personalscraper library-index --rebuild
personalscraper library-status
```

Only a corrupt database is set aside, renamed `<db_path>.corrupt-<unix_ts>`; a sound one is kept and scanned as it is.

**Manual path**, if `--rebuild` itself fails: move the database aside, run `personalscraper library-index --mode full`,
then `personalscraper library-status`.

**After a rebuild**, relink the files the scan left without a release (`media_file` rows whose `release_id` is NULL):
`personalscraper library-relink --apply` (without `--apply` it only reports), then check the index with
`personalscraper library-doctor`. Dispatch's post-maintenance runs the same relink after a move.

**One disk.** When only one disk changed, scope the scan: `personalscraper library-index --mode full --disk <id>`
(forces `max_workers=1`, so a neighbouring disk sees no parallel I/O). A disk replaced by another is refused, whatever
it holds, until it is said: add `--replaced`, which takes the new identity
([Back from a backup](operations.md#back-from-a-backup)). Add `--budget <seconds>` to cap a
session; the next invocation resumes from the checkpoint.

To rotate cold rebuilds over several disks, do one at a time: unmount the others to spare the bus, rebuild, read
`library-status` (the generation advanced, `unreachable_strikes` is back to 0, the run's `scan_run.status` is `ok`),
then move to the next.

## Acquire store quarantine

When `acquire.db` (`acquire-<env>.db` outside production, `acquire.db_path` overrides it) is found corrupt, its first
writable open renames it `<db_path>.corrupt-<unix_ts>` and raises `AcquireCorruptError` (log events
`core.sqlite.open.corrupt` or `core.sqlite.open.integrity_check_failed`). Only the main file is moved: its `-wal` and
`-shm` files stay beside it.

While a `<db_path>.corrupt-*` file sits beside the store, the store is a standing unknown (row 696):

- every writable open of the store raises `AcquireCorruptError` and creates no database, in every process;
- every deleter refuses (the seed obligations are unreadable), and a dispatch replacement keeps the folder in place
  (`step.dispatch.seed_obligations_unknown`);
- the supervisor refuses to boot with exit code 78 (`supervisor.acquire_quarantined`), writes the Admins'
  `system.supervisor.boot_refused` notice and pushes `system.supervisor_down`; PM2 leaves it stopped;
- `personalscraper library-doctor` fails its `acquire_quarantine` check, naming the files;
- the web keeps serving, but an acquisition route that opens the store answers 500 `internal`.

A data directory that cannot be listed (its read bit lost, a listing failing with `EIO` or `ESTALE`) cannot tell
whether a quarantine file lies in it, so it is the same standing unknown: the open raises `AcquireCorruptError`
(« cannot be listed »), the strict permit refuses, the supervisor exits 78 (`supervisor.acquire_folder_unlistable`)
and `library-doctor` fails `acquire_quarantine` naming the folder. Recovery: make the folder listable again, then
restart the supervisor.

**Recovery, by hand.**

1. Move `acquire-<env>.db.corrupt-<unix_ts>` out of the data directory (keep it for forensics), together with the
   corrupt file's leftover `acquire-<env>.db-wal` and `acquire-<env>.db-shm`.
2. Put the newest backup in its place and follow « Back from a backup »
   ([`operations.md`](operations.md#back-from-a-backup)).
3. Restart the environment's supervisor with PM2 (`pm2 restart <supervisor app>`): exit code 78 is in its
   `stop_exit_codes`. The web needs no restart: each call opens the store anew.

Moving the quarantine file away WITHOUT restoring a backup lets the next open create an empty store, which holds no
seed obligation: every deleter is refused until a sweep has read the client against it and written what its torrents
owe. What only the store knew (the follows, the requests, a break already stamped) is lost.

## Memory pressure during scans

A scan reads many file headers. Reads bypass the file cache where they can (`F_NOCACHE` on the oshash and xxh3-partial
paths in `fingerprint.py`, no prefetch hint in `mediainfo.py`), yet some growth under « Cached Files » in Activity Monitor
is normal and reclaimable. Distinguish it from a leak with `vm_stat`, `memory_pressure` and `top -l 1 -o mem`: growth
under « Wired » is the kernel's own, which only a restart gives back. The settings that bound the pressure are
`max_workers_total` and `read_rate_mb_per_sec` above.
