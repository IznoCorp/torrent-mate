# Maintenance

The upkeep of the permanent library: what repairs it, what cleans it, and how the interface asks for those runs. The
index it reads and corrects is described in [`indexer.md`](indexer.md), the analysis commands in
[`insights.md`](insights.md), the commands themselves in [`commands.md`](commands.md).

## Two layers

| Layer | Operates on | Surfaced by |
| --- | --- | --- |
| `personalscraper/maintenance/` | The permanent library's files, and the metadata providers and Plex. | `library-clean`, `library-rescrape`, `library-rescrape-item`, `plex-guard` |
| `personalscraper/indexer/repair.py` and the other index tools | The database only: the repair queue, the tombstones, the phantom rows. | `library-verify`, `library-repair`, `library-reconcile`, `library-gc`, the `library-fix-*` and `library-*` index commands |

The first layer edits files (writes NFOs and artwork, renames episodes, deletes folders) and only notifies the indexer of
the resulting change through the best-effort outbox. The second never touches a file on a disk.

Every command of both layers is **dry-run by default** or has a dry-run mode, and the destructive ones refuse to run for
real from the interface without a recent preview (see [Asking a run](#asking-a-run-from-the-interface)).

## `disk_cleaner.py`

`clean_library(config, apply=False, only=None, disk_filter=None, category_filter=None, permit=..., run_uid=None, *,
journal)` cleans the media folders of every configured disk. Nothing is deleted unless `apply=True` (`--apply` on the
command). It visits each mounted disk, each category folder it holds (the folder name comes from the category's
`folder_name`) and each media folder in it (a dot-directory is skipped; an unmounted disk or a missing category folder is
skipped), and applies the selected modes:

| Mode | Removes |
| --- | --- |
| `actors` | The `.actors/` thumbnail folder. |
| `junk` | Junk files (the names in `text_utils.JUNK_FILE_NAMES`) and the macOS `._*` resource forks. |
| `empty` | Folders that are empty or hold only junk. |
| `release` | Empty release-group folders (a dotted name with an upper-case group suffix). |
| `orphans` | A whole stale release folder that holds no main video: the usual residue of a manual video delete (`.actors/`, a trailer, the NFO, the artwork). |

`only` picks one mode; `None` runs every mode **except `orphans`**, which is opt-in (`--only orphans`) because it deletes
whole folders. The result is a `CleanResult`: `dry_run`, `deleted_count`, `error_count`, `freed_bytes`, `skipped_by_obligation`,
the per-item `details` and `errors`, and `unread` (the disks and folders the pass could not read).

**Orphan detection is conservative.**

- A folder is an orphan only when every file of its whole subtree, at every depth, is read as *residue*: an NFO,
  artwork (`jpg`, `png`, `tbn`, …), subtitles (`srt`, `sub`, `idx`, …), text, a junk file, or a video named as a trailer
  AND weighing under 100 MB (the sample threshold of the clean step).
  A video is named as a trailer when its stem is `trailer`, `teaser`, `sample` or `extra`, or ends on one of them after
  `-`, `.`, `_` or a space (`Film-trailer.mp4`, `sample.mkv`); a marker inside a word counts for nothing
  (`Extraction.mkv` is a film). The name alone never decides: a film titled « Extra », an episode whose title ends in
  « Trailer », weighs a film and keeps its folder, and a video whose size cannot be read keeps it too.
- Any other file keeps the folder: a film split in `CD1/`, a `BDMV/` or `VIDEO_TS/` structure, a disc image (`.iso`),
  episodes in a release-named sub-folder.
- A category whose content is not video (`audiobooks`) is never scanned in this mode.
- A folder or sub-folder that cannot be listed, or an entry whose type cannot be read (a ghost dirent), keeps the
  folder, so an unreadable folder is never deleted.

**Every deletion goes through `delete_media_folder`** (`indexer/deletion.py`), which:

- consults the **delete permit** (the seed-obligation guard: a file a tracker still requires to be seeded is vetoed and
  counted in `skipped_by_obligation`; the consult also runs in a dry run, so a preview shows what would be kept). A
  consult that raises (the seed obligations cannot be read) refuses the entry: an error naming it and the cause, never a
  skip, and the clean goes on. The `library-clean` command builds the permit from the acquisition store; when it cannot,
  `--apply` names the cause and deletes nothing, and a dry run still lists. An authority with no store refuses
  every consult, and one whose store could not be opened refuses every later consult of its run;
- refuses while the **destructive journal** (`destructive_op`, in `app.db`, through the `DestructionPort` the composition
  root gives) does not answer: nothing is deleted and the entry counts as an error (a dry run needs no journal). The
  `library-clean --apply` command brings `app.db` up before it cleans, as the application does at boot;
- writes an **intent** row (`intent: …`) before the first unlink, with the actor `disk-clean` and the run's uid;
- removes the tree with `_scandir_rmtree`, a bottom-up walk over `os.scandir` entries that unlinks symlinks without
  following them and tolerates **ghost dirents** (an entry the directory lists but the kernel cannot stat or unlink, the
  known NFC/NFD inconsistency of NTFS through macFUSE): a ghost is recorded and skipped so the rest is still freed, and
  when one blocks the final `rmdir` the item gets a precise error naming it, with the fix (unmount, then `ntfsfix`);
- closes the intent: the act's row once the folder is gone; a `failed: …` row when the removal failed before anything
  went; a `partial: …` row naming how many entries went and what was left when it failed after some entries went (the outcome is then `PARTIAL`,
  never `DELETED`, and the web deletion keeps the medium);
- publishes a best-effort outbox event (`op = "move"`, a source path and an empty destination, the drainer's convention for
  "removed"), also after a partial removal: the drain retires, tombstoned, the folder's files the disk answers « no such
  file » for, and leaves the others to the next scan;
- refuses, through the sandbox guard, a path outside the environment's own marked roots when the environment is a sandbox;
  that counts as an error, not a deletion.

**A medium's deletion whose process dies half way is settled by what the disks show** (`app/library/cut_short.py`). The
page's deletion, « garder ce dossier » and `library-keep-best-copy` write a line (`begun_deletion`, `app.db`) with the
folders and their videos, and what Plex will be owed, before the first unlink; it is forgotten once the index rows are
gone. The supervisor at each watch cycle, and the web process as it starts, take a line whose folder locks are free:

- a folder with no video of the medium left loses its leavings, listed one by one, each folder with its journal line,
  and its index row goes with the last; leavings that stay are tried again every ten minutes, five looks in all, then
  the act names the folder that stays;
- the gone files of a medium with videos left leave the index, Plex is told, and NO VIDEO IS DELETED: an act
  `interrupted` (`library.deletion_cut_short`) says how many remain, a week or until they are gone or the medium filed
  again; a large file of an unknown kind (a disc image) is named by its folder, to be looked at by hand;
- « garder ce dossier » is one line over all its index rows: what it had not begun on is said to remain, and its act
  names the folder kept, never a deletion of the medium;
- `library-keep-best-copy` run from Maintenance keeps its own end: what remains is told by an act of whoever asked it;
- a deletion that ran under an act keeps its line until the act has said its end: a process that dies in between is read
  back, nothing touched. The act is done when the journal's last line of each folder says it whole and neither the disks
  nor the index hold a former file; else it stays `interrupted`, with what remains or `library.deletion_unproven`;
- a disk away or a folder that cannot be read settles nothing; a file that came since leaves the folder as it is, and
  the former videos still beside it are said.

A replacement cut short is the dispatch's own (`dispatch/crash_recovery.py`).

## `rescraper.py`

Targeted repairs of items already in the library. For each item it detects what is needed, resolves a provider id, fetches
the provider's data **once**, and applies only the fixes needed. It reuses the scraper's components (`NFOGenerator`,
`ArtworkDownloader`, the episode manager, the confidence matchers).

`rescrape_library(config, conn=None, disk_filter=None, category_filter=None, item_id=None, only=None, interactive=False,
dry_run=True, max_items=None, *, event_bus, registry, run_uid=None, doomed=None, unread=None, journal=None) ->
LibraryRescrapeResult`.

**Candidates.**

- With `item_id` and an open `conn`, exactly that item, with the "needs a rescrape" predicate bypassed.
- Otherwise a **walk of the disks** (`config.disks`, the category folders, the media folders; a show or a movie by the
  category's family), which is what `library-rescrape` does.
- With a `conn` and no `item_id`, the index's own query (`item_repo.find_items_needing_rescrape`: an NFO that is not
  valid, or a metadata never refreshed). No command passes that combination today.

**Per item.**

1. Detect the needs: the NFO (missing or incomplete), the artwork (any image missing, broken
   or taken from the video, by the rule the medium's sheet reads, `scraper/lacks.py`: poster, landscape, seasons' posters,
   episodes' images), the episodes (a show's video with no
   `SxxExx` marker). `only` (`nfo`, `artwork`, `episodes`) narrows it to one.
2. Nothing needed: the item is reported skipped as `already_conforming`.
3. Resolve the provider id: from the existing NFO first (`extract_nfo_metadata`, no confidence gate), else by matching again
   through the registry's clients. A match under `HIGH_CONFIDENCE` is refused (`low_confidence_match`) unless
   `interactive` is set, where the operator is asked; no match at all is `no_match`.
4. Apply the fixes independently: regenerate the NFO (and the episodes' NFOs), download the missing artwork, rename the
   episodes to the canonical `SxxExx` form (season folders are created only for a season that receives a file).

**A recorded id must name the folder** (`scraper/_film_identity.py`). What the id of the sheet or of the index answers
must carry the folder's title, word for word and numbers included, and its year (±1), or nothing is written
(`id_mismatch`). The provider answers one title, in one language: when the title alone differs, it is asked every title
it knows under that id (`titles_of`, TMDB or TVDB, one request), and one that names the folder is the same medium. A
sequel, another film, another year, and a sheet and an index holding two ids stay refused; titles that cannot be read are
a failure to read (`step.scrape.details_failed`), never a wrong id. The film restore asks TMDB the same of a filed sheet
and its row.

**A rescrape never removes information** (`scraper/nfo_carry_over.py`). The regenerated NFO says what the provider
answered; what the NFO it replaces held and the provider does not answer is carried into it: the trailer's address, the
category, the watched state, a set, an element another tool wrote, and every entry of a list (genres, actors, pictures)
no longer listed. An NFO about another medium gives its category alone: the ids decide (`<uniqueid>`, or the older
`<id>tt…</id>`, `<imdbid>`, `<tmdbid>`, `<tvdbid>`), and with no provider in common, the years and the titles. Every root
of a Kodi multi-episode NFO stays; Latin-1 with no declaration and an NFO followed by the provider's address are read
too. One that is XML in none of these shapes is replaced as before; one that cannot be read is not written over. An
episode's NFO and thumbnail are copied under its new name before anything of it moves: when that copy fails, the episode
stays whole under its old name, the error is reported, and the next ones go on.

The event bus reaches the providers' transports, so a circuit breaker that trips during a long rescrape is seen by the
subscribers of the run ([`pipeline-internals.md`](pipeline-internals.md#circuit-breaker)). One item's failure (an API
error, a write error) is recorded in its record and counted, never raised.

**Result.** `LibraryRescrapeResult`: `fixed_count`, `skipped_count`, `error_count`, the filters, `dry_run`, and a
`RescrapeAction` per item (path, title, type, disk, category, `actions_taken`: `nfo_regenerated`,
`episode_nfo_regenerated`, `artwork_downloaded`, `image_taken_from_video`, `episodes_renamed`; `actions_skipped`, `errors`, the id, its source
`nfo` or `api_match`, the confidence and a timestamp). It is also the shape of `library_rescrape.json`.
A rescrape of one item records on its run why each part failed, with the scrape's reason codes. An image that may exist
and did not come makes it an error; one no provider has is said and fails nothing. A run with
an item in error reads « incomplete » in the history, though its command exits 0. Plex then reads the folder again
whenever something was written in it, an image taken from the video included. An item that names no
folder ends in one of these ways, each said on its run and by the message its ask leaves: deleted by the application
meanwhile, a success with nothing done (`step.scrape.medium_gone`, known by the tombstone its deletion leaves); still in
the index with its folder or its disk out of reach, a failure (`step.scrape.folder_unreadable`); out of the index since
its folder left the disks, a failure (`step.scrape.folder_removed`, the tombstone of a scan); its row removed for another's,
merged or identified again, a failure (`step.scrape.row_replaced`); no trace of it, a failure that gives its number
(`step.scrape.row_unknown`). A medium left as it is is a success that says its cause, on the run and in the message:
its recorded id names another title (`step.scrape.identity_mismatch`), no match is sure enough
(`step.scrape.low_confidence`), none was found (`step.scrape.unmatched`), or no provider answered
(`step.scrape.providers_unavailable`).

**What is destructive.** The cleaner deletes, irreversibly on `--apply`. The rescraper deletes no medium, but it
overwrites an existing NFO and renames video files, which is why the interface counts it among the destructive actions.

## `plex_guard.py`

Plex's modern agents ignore the NFOs the pipeline writes and match on folder and file names alone, and the fuzzy match
has picked the wrong entry for films the pipeline had identified exactly. Names are never changed to carry a hint, so the
guard corrects the match over Plex's API:

- it locates the item's Plex entry by path (a movie through `Media/Part.file`, a show through the episode listing);
- it reads the entry's provider guids, and resolves the pipeline's canonical id (`tmdb-<id>` for a movie, `tvdb-<id>` for
  a show, the other provider's when it alone names the medium) through Plex's `matches` endpoint, acting **only on a resolution to exactly one candidate**;
- it applies the match with a `PUT …/match` (no prior unmatch, so a failed repair never leaves an item unmatched) and
  reads the item again: `repaired` is reported only when the canonical guid is there.

It is fail-soft: a Plex outage, a read-only token or an item Plex has not scanned yet is a per-item state
(`aligned`, `misaligned`, `repaired`, `repair_failed`, `not_found`, `no_ids`, `plex_error`, `no_candidate`, `ambiguous`,
`outside_sandbox`), never an exception.

Three callers use it:

- `plex-guard` (`commands/plex_guard.py`): `run_plex_guard` sweeps the dispatched items that have canonical ids (the index
  is required: both the dispatch path and the ids live there), or the items given by `--item-id`; it reports only, and
  repairs with `--repair`;
- the Plex subscriber ([`event-bus.md`](event-bus.md#subscribers-that-ship)): `align_dispatched_movie` and
  `align_dispatched_show` right after a dispatch, on the movie's TMDB id and the show's TVDB id, because the Movie agent
  does not read the `.plexmatch` hint and nothing else compares Plex's guid with the folder's id at that moment. They
  never replace a match a person may have made (`Filing`; states `kept` and `confirmed`);
- a tunnel's Plex check: `check_folder`, which compares one folder with the identity held, writing nothing. A folder no Plex
  section covers blocks it at once (`no_section`), and the card says so: no scan will ever show it.

## `recategorize.py`

`library-recategorize` lists the filed media whose category differs from the one today's rules choose, grouped by « from →
to », with their size and whether the target category is on their disk. It reads the index and the folders' sheets; a
provider is asked only where an animation's country is said nowhere
and the anime rule names a category of its own. A show is never listed for being in `anime` rather than
`tv_shows_animation`, or the reverse; a cartoon misfiled elsewhere goes to the latter. A medium it cannot judge is listed with the reason: no
sheet, no genre, a category a person chose, a rule on the source's path or on keywords (not kept), several folders.

`--only <provider:id>` (repeatable) selects, `--apply` moves, `--undo` takes the last move back. A move is one rename on one
disk (`app/library/refiling.py`): the record is written first (`<data_dir>/recategorized/`), then the seeding records and
the journeys, the index, the sheet's `<category source="personalscraper">`, the trailers' record and Plex follow. A process
killed at any instant leaves the folder where it was, or a record the next `--apply` finishes. Nothing is copied, merged or
deleted.

A scan run between a cut and its finish indexes the folder where it then lies, so the index describes its files twice.
The finish makes them one again (`indexer/refiled.py`): the former row is kept, with its id and streams, takes what the
scan read, and the scan's row goes. A file is proved the same by name, size and hashes, or by the inode and size written
down when the move began. Unproved, no row changes and the run says which files to set aside.

Refused, with words: a target on another disk, or a folder already there; a medium with a journey, a filing, a deletion or
an episode correction under way; index work still owed to the folder; a folder held by another operation, or shared with
another medium; a torrent seeding from the folder, and any case where that cannot be told (the client not answering, or
none configured). A writer running refuses the whole command, as for every hand command.

## `nfo_language.py`

`library-fix-nfo-language` repairs an old fault of the TVDB client, which read a locale such as `fr-FR` as English and
wrote English titles and summaries into the NFOs of shows. For each show whose `tvshow.nfo` names a TVDB id it asks
TVDB, in the configured language (`scraper.language`), in its default language, in English and in
`scraper.fallback_language`, and reads every NFO of the folder:

- `<title>`, `<showtitle>`, `<plot>` and `<outline>` are looked at, nothing else;
- a text equal to the provider's in the configured language, an empty one, or one the provider has no text for in that
  language is not named;
- a text equal to the provider's in one of the other languages is the fault's, and is rewritten;
- any other is taken for a person's edit: it stays, and is listed as left.

Only the content of a rewritten element changes; every other byte stays, and no file is moved or renamed. Before a file
is written its former bytes are kept in `<data_dir>/nfo_language/`, one record per run. `--undo` lists, and `--undo
--apply` puts back, what the last run wrote; a file changed since is left and said. A file's former bytes leave the record
(one appended line per file) only once it has them again, or is there and changed by somebody else: one whose disk is not
mounted, or that is missing, unreadable or held, keeps them and is said. A text the provider holds double-encoded is
never written. A show TVDB does not answer for is
not written and is named as not read, as are a disk, a folder or an NFO that cannot be read. A show with no TVDB id is
counted and not compared. Each show is written under its folder's lock, then the index owes it a reading and Plex is
told. A configured language TVDB cannot be asked in refuses the run.

## The video that stays is proved before anything goes

Both forms of `library-keep-best-copy`, and « keep this folder », ask one check of every video that stays
(`app/library/kept_video.py`), on the disk, under the folders' locks, just before the others go: a regular readable
file, of the indexed size and modification time, not changed since its streams were read (the change time the disk
gives now), and sound (`core/video_length.damage_of`). Any doubt keeps every copy. A trial makes the same reading and
says the same. A video whose change time moved is read again first and judged on what it holds now.

Per file it reads its header, up to 200 blocks of 4 KiB spread over it (about 1 MiB more around each block of zeros),
and for a Matroska or an MP4 the packets of its last 30 seconds, about 40 MB at 10 Mbit/s. It is never read whole: a
hole of zeros that falls between two sampled blocks is not seen, and bytes overwritten by others than zeros are not seen
either, however many, unless they stop the header or the last pictures from being read.

Any other container (`.ts`, `.m2ts`, `.avi`) announces only what it holds, so a file of it cut short is only said
shorter: when the video that would stay is one and runs more than 30 s under one that would go, `library-keep-best-copy`
keeps every copy (`durations_differ`), in both forms and in the trial. « Keep this folder » does not compare durations:
the person chooses.

## Several videos of one episode inside one folder

`library-keep-best-copy` compares folders; `--in-folder` compares the videos of one episode lying in one directory of a
show's folder (`app/library/episode_copies.py`). A command of the hand only: the interface asks neither option. Without
`--apply` it lists, per episode, the file kept, the files to go, their sizes, why, and the total. `--show <title or
provider id>` (repeatable) limits the listing and the deletion to those shows and says what the others hold.

Two files are copies only when their names say the very same episodes (`episode_names.episodes_read`).

- **One content** (same size and OSHash, read on the disk; each file going on that ground is compared byte for byte
  with the file it is the same as): one stays, the one bearing the library's name (`S01E01 - Title`). Under two
  titles (« A (1) » and « A (2) » are two, « A » and « A (2) » one), the one the show's catalogue gives; unknown, all
  stay. No stream needs to have been read.
- **Different content**: chosen as between two folders (`copies.settle`): the configured ranking, no audio language or
  French subtitle lost, never a heavier file deleted, durations within 5 %.
- **All stay, with the reason said**, when the ranges differ (`S01E01-E02` beside `S01E01`), a name is unsure, a part
  is named (`part`, `pt`, `cd`, `disc`, `partie`) and not the same on each, different contents bear different titles or
  numbers in brackets (« A » and « A (2) » may be two episodes), a fact is unread (a stream the command cannot read is
  « facts missing »), a file differs from the index, or the file that would stay is not proved (below).
- A show's folder that owes seeding, or may, keeps every file of it: the deletion authority is asked of the whole
  folder, since an obligation may name it rather than the file.

A video under a bonus folder is not looked at. `--show` refuses a name two shows bear.

The deleted video goes with its own companions only (NFO, subtitles, thumbnail: its exact name, followed by no more
than a language, a flag or a picture's word, and owned by no other video lying there), read once it is gone, under
the folder's lock, with no writer running, the sandbox's guard and two journal lines a file; its index row is
tombstoned and the folder stays the show's.

A file listed as having the kept one's content is read byte for byte before it goes: one that differs stays, said « the
contents differ, kept ».

**Exit codes**, of both modes: 0, and 1 when the command is refused, or when with `--apply` a file that should have gone
did not (refused by the sandbox, not removable, or found to differ), as for `trailers remove-vertical`.

**A supervisor is stopped first.** `--in-folder --apply` is refused while a supervisor holds its lease: a queued request
does not carry `--in-folder`. The dry run is not refused. Stop the environment's supervisor, run the command, start it
again, since a deploy never starts a supervisor that is not running:

| Environment | Supervisor |
| --- | --- |
| prod | `torrentmate-supervisor` |
| preprod | `personalscraper-preprod-watch` |
| dev | `torrentmate-supervisor-dev` |

```bash
pm2 stop <supervisor>
torrentmate library-keep-best-copy --in-folder --apply
pm2 start <supervisor>
```

## Asking a run from the interface

The interface runs the maintenance commands as **actions**: the same commands as the terminal, started by the supervisor.

### The catalogue

`app/maintenance/actions.py` builds v1's catalogue (35 actions) from the shared registry (`app/maintenance/registry.py`,
one `MaintenanceAction` per `library-*` command) less the actions with a mandatory option, which no request carries, plus
two acquisition commands (`acquisition-follow-duplicates`, `acquisition-follows-reproject`). An entry carries:

- an `id`, the CLI command it runs;
- a **group**: `query`, `scan`, `repair`, `clean`, `fix`, `analyze`;
- a **risk**: `ro` (reads only), `write`, or `destructive`;
- whether it is long-running, and whether it offers a dry run.

`library-reconcile` is treated as read-only in v1 (it sends no option, so its writing flag is never passed). The destructive
actions are `library-clean`, `library-validate`, `library-rescrape`, `library-fix-nfo`, `library-fix-nfo-language`,
`library-dedup-titles`, `library-keep-best-copy`, `library-remove-phantom-rows`, `library-merge-duplicate-items` and
`library-retire-ghost-items`. `library-fix-orphan-files` is a write: its two purge flags are the command line's alone
(no option is served), so the run the interface asks for re-links rows and deletes none. `library-name-subtitles` is a write too: it renames
subtitles, and deletes none. `library-recategorize` is a write as well: it renames folders, and from the interface it
only lists (the selection is the command line's). An entry carries no wording: the interface words the id.

### Asking

`MaintenanceRuns` (`app/maintenance/runs.py`) lists the actions and asks the supervisor for a run, over `GET
/api/v1/maintenance/actions` and `POST /api/v1/maintenance/actions/{actionId}/run`. The list gives, for each action, why it
cannot run now: `maintenance.duplicate` (every mode it offers already waits or runs) or `instance.forbidden_write` (this
instance refuses writes). An ask is refused in this order:

1. the right (`pipeline.control`, and `library.delete` for a destructive action run for real);
2. an identical request already waiting or running (`maintenance.duplicate`);
3. a destructive real run without a **successful dry run of the same action in the last 30 minutes**
   (`maintenance.dry_run_first`), measured against the moment of the ask so a run that waited in the queue is not refused
   for its wait;
4. an action that deletes files (`library-clean`, `library-keep-best-copy`) while the deletion journal does not answer
   (`maintenance.journal_unavailable`).

A busy machine is never a refusal: the request waits, `queued`. Another action, or the same one in another mode, queues
behind the first.

### Running

The supervisor admits the request ([`architecture.md`](architecture.md#concurrency-the-writer-hold-and-the-lease)) and its
worker runs `app/maintenance/execution.py`: it builds the command's argv from the catalogue, runs it as a child process
(the same code path as the terminal, not a re-implementation), keeps its output and finalizes the run's `pipeline_run` row
(`kind = 'maintenance'`).

- **The dry-run flag** follows the command's own convention (`_DRY_RUN_STYLE` in `app/maintenance/execution.py`): `--dry-run`
  for the scans and repairs, the absence of `--apply` for the `clean`, `fix` and `library-validate` families (which also
  needs `--fix`).
- **The exclusion.** The request's admission is the exclusion: it holds off every other writer of the staging and the
  library for the child's whole life, and no lock file is taken. Once started, the worker checks the item locks (a
  resolve, a tunnel, a deletion): one live makes it exit `3` with no child started and no row written.
- **The output** is streamed to the Redis stream as it is produced and kept: a dry run's whole output, a real run's last
  64 KiB (`RING_BUFFER_BYTES`), on the row.
- **A stop.** A SIGTERM of the worker stops the child's process group first (then kills it after a grace period), closes
  the row `killed`, and leaves.
- **A refusal on the row.** An action outside the catalogue, a dry run the command has no flag for, a live write the
  supervisor did not admit, and a destructive real run whose ask had no fresh dry run are refused on their row, with no
  child started. In a sandbox the engine's own root guard still holds the command.

### Reading the state

Five read-only routes serve the maintenance panel: `GET /api/v1/maintenance/disks`, `/index-health`, `/locks`,
`/schedulers` and `/destructive-log` (the destructive journal). The runs themselves are the engine's run history, with
`kind = maintenance`.

## An id several folders hold, settled from the Médiathèque

`GET /api/v1/library/duplicates` (`app/library/same_id.py`, right `library.delete`) lists each provider id that several
folders, or several library entries, hold. The screen draws them above the listing and offers two acts per folder:

- **the same medium, keep this one**: the other folders, and the entries that hold no file, go through the ordinary
  deletion (folder locks, seed obligations, sandbox guard, journal, index, Plex). All of them go or none does: a folder that
  still owes its seeding keeps them all, and so does a kept video that is not proved (above), refused
  `library.kept_video_unsound` (`params.file` names it). A kept folder of several videos takes the act's turn: no
  request is held open while they are read, and its refusal is the queued act's end, which names the code and no file; a
  folder of one video is answered at once. `library-keep-best-copy` remains the hand command, which chooses by quality;
- **another medium**: the folder's identity waits for a decision, the wrong id left out of its candidates. Choosing one
  scrapes the folder in place and the index follows: `indexer/reidentify.py` gives the folder its own entry and removes the
  entry it left empty. Dismissing the decision leaves the folder as it was. The folder keeps what it owes: its seeding
  obligations and its filing records take its new path in the same transaction as the rename, and it keeps its name when they
  cannot. Whatever identity is chosen, it is never merged into another library folder: when one already has the name it would
  take, the scrape is refused (`library_folder_taken`) and no file moves. The act asks `pipeline.control`, `library.delete`
  and `acquisition.see.others`, so that only an account able to settle the decision opens it.

Both acts carry the fingerprint of the folders as they were shown (every file on the disk, and what the page says of each
video: picture, codec, sound, subtitles, duration, episodes) and are refused `library.folders_changed` when it differs, before the locks and again under them. A folder whose disk
is not mounted, that cannot be read, whose videos are not the index's, or that another entry shares, refuses « keep this
one » (`library.folder_unreadable`).

## The episodes the catalogue does not know

`GET /api/v1/library/off-catalogue` (`app/library/off_catalogue.py`, right `library.rescrape`) lists the episode files whose
number the provider's catalogue lacks, by show, with the catalogue's nearest episodes. A show with no TVDB nor TMDB id, or whose
catalogue was never read or is empty, is not listed, and is counted (`uncompared`). Maintenance draws the list under
« Épisodes hors catalogue », as a fact and never as an error (B-475), with the day the catalogue was last read.

A person says a file is right (`POST /api/v1/library/off-catalogue/accept`): the numbers, by the show's provider id, enter
`off_catalogue_accepted` (`app.db`) and the queue never asks them again, whatever file bears them later. The answer names every
file as it was shown (name and size) and is refused whole (`library.folders_changed`) when the list changed since. It is listed
apart (`accepted`), and can be taken back there. No file is touched. The answer settles this queue only:
« hors catalogue (n) » under a season of the show's page still counts the number, as a fact (B-475).

A person says it is another episode of the same show (`app/library/episode_correction.py`, whose documentation holds the table of the
act's states, where each failure lands and what protects a file): every new name is shown first (`previewEpisodeCorrection`),
then `correctEpisode` renames the video and its companions (subtitles, NFO, images: `app/library/episode_moves.py`), writes the
episode's NFO again, and makes the index (`indexer/episode_files.py`), the seeding records, the journal and Plex follow. A file
of another show is moved to that show, in the library or new to it (`app/library/new_show.py` makes its folder).

- What goes along is of a known kind only. What is of the episode but may be another video's stays, and is named in the preview
  (`left`). Hidden files (macOS's `._`) count for nothing. Names are compared in one Unicode form: HFS+ lists them decomposed.
- Where the disk supports it (APFS, HFS+), the rename itself refuses a name somebody bears; elsewhere the name is looked for
  right before.
- A correction is listed (`corrections`) and undone for thirty days (`episode_correction`, `app.db`). Its state is read on the
  disk: `under_way`, `corrected`, or `stopped`, which stays listed whatever its age, with where each file is (`stays`, null when
  the disk cannot be read). One whose undo cannot go says why (`block`); when it will not go by itself (`closable`: the video
  replaced or gone, the old name or number taken), `dismissEpisodeCorrection` closes it: no file is renamed, a show folder a
  stopped act made goes only when it holds nothing but what the act put there, the former NFO's text is dropped, and the
  journal says so (`correction-closed`), with the correction's own files. An NFO that came after the correction stays at the
  undo (`leaves`).
- An NFO that stands alone under a corrected name (its video went, or an undo left it) refuses the next correction to that
  episode, `name_taken`, and is named (`takenBy`): it is never overwritten. One that an earlier correction wrote, letter for
  letter, as the digest in the journal's intent proves, gives way to the video's own NFO (`replacesNfo`), or becomes the NFO of
  a video that has none.
- Where other files bore the former number when the file was corrected, they are kept with the correction (`twins`: place and
  size) and do not hold its undo; one that came since does (`episode_held`), and so does a name that is taken. A video
  another correction's undo put back is added to them.
- With no torrent client configured, the seeding records decide, asked of the show's folder, as a dispatch records it: a show
  that owes, or records that cannot be read, refuse (`seeding_unknown`).
- The span is the file's own, read from its name: two files that start at one episode hold two releases in the index, and a
  file of several episodes is said to be as many (`other_span`).
- An id is never given twice, and an undo or a closing gives back what its line showed (`seen`): a page left open is refused
  (`library.folders_changed`) rather than acting on another file's correction.
- An act refused at its turn in the queue carries its reason (`correctionBlock`).
- The corrected NFO keeps only the file's own technical facts until the show is next rescraped.

## What the filed media still miss

`app/owed/` (migration 045, tables `owed`, `owed_lane`, `owed_look`), run hourly by the `owed-retry` job. A medium filed
without its trailer, a show filed under another language's episode titles, or a poster filed in another language than the
medium's because a provider was down, is tried again where it is filed until it comes or its tries end.

- **A kind** (`OwedKind`, listed in `kinds.py`) says how to obtain one thing, and how the disk shows that it is missing. What
  the disk does not show is noted at the filing (`personalscraper/owed.py`, `note_owed`). Adding a kind is one entry: the job,
  the sheet, the list of Maintenance (`readOwedMedia`) and the health check then have it.
- **Not shown by Plex** (`poster_untold`, `episode_images_untold`): an image the folder holds and Plex failed to take is in the
  same list and the same health check, and is no `OwedKind`: `docs/reference/plex-api.md`.
- **Found**: the whole library is looked at once a day, what was just filed at each pass. A medium filed more than two days
  before it is found is of the backlog.
- **Tried**: four tries a pass at most, two of them for the backlog, spaced (about 48 a day for the backlog). The medium's
  folder is held as a filing holds it (tunnel lock, then library lock), for the writes alone when the kind downloads (trailer,
  images): a filing never waits behind a download, and what is missing is looked at again once the folder is held. Nothing is
  tried while a writer runs or the folder is in use, nor when the folder's own sheet names another medium. A real file there is never replaced,
  but the poster the filing itself noted (`poster_language`), told by its content.
- **Refused by its disk** (`BLOCKED`: no room, no right, folder or disk away): the medium waits an hour, no try is spent and its
  place in the pass goes to the next. After a disk with no room, the other media it holds are left for the next pass. A folder
  that went away during a try is never taken for one that lacks nothing.
- **Kept** by the medium's provider id: a restart and a renamed folder change nothing; a medium deleted, or corrected into
  another, is owed nothing any more, from the pass that follows (the index's tombstones say it left). An index that lists
  nothing, or a disk away, drops nothing.
- **A failure** goes along the kind's ladder; **nothing exists** has its own, longer one; **an outage** is a wait of an hour and
  no try. **A refusal of the machine** (YouTube's bot check, TVDB down) closes the lane for every medium, 1 h then 3, 6, 12 and
  24 h, and spends no try.
- **Waits count from the start of the pass**, not from the end of its work, and a pass takes what falls due within the half
  hour after it: nothing misses its pass by a minute. A closed lane opens in time
  for the pass its wait is meant for; a pause the source gave (YouTube's) is kept to the second.
- **Told**: the medium's sheet and Maintenance say what is missing and when it is tried again: the time of the
  pass that will try it, at the job's own minute. The health check reports what
  has been failing for more than a day, or a lane refused for as long; never what exists nowhere, nor what is tried no more.

The same job tells Plex again what was deleted and it still lists ([`plex-api.md`](plex-api.md) « What left the disks »).

A trailer that comes also closes its line of the journeys that filed the medium without it, read on their folders after a
pass that obtained something, and once a day for one a person put there.
The trailer: 3 h, 12 h, then `trailers.retry_after_days`; when none was found, the same days and 8 at least, the finder
remembering its answer for 7. One downloaded while a filing took the folder is not placed: the next pass asks again. The titles: TVDB's list is read again and, when a filed name differs, the item's rescrape is
asked; it renames the episodes of a show owed its titles, which no other rescrape does.

**Before the first pass** the sheet reads the folder itself: what it lacks is said to come, at the date the retry will keep.

**The daily look opens no image that did not change** (`image_marks.py`, table `image_mark`, migration 047): each is remembered
by its size and date. One never seen is judged by its two ends (128 bytes) and read whole only when they do not settle it; one
that changed is read whole.

**A sheet does not wait for its folder** (`app/library/folder_look.py`): it is read on a thread of its own, one reading at a
time, the sheet waits half a second for it, then opens and says `folderBeingRead`; the page asks again every four seconds
until it says what the folder lacks. A sheet is told only what a reading begun after its own request found: whatever was
written before is then seen. The long first reading leaves its judgements (also in `image_mark`, like the daily look's), and
the next one only lists the folder. A reading that judges no image for two minutes, or whose thread does not start, says the
folder unread; the next opening tries again.

**An open sheet** is read again when a trailer comes (`TrailerDownloaded`) and after each try, whatever it gave (`OwedTried`),
both relayed without their fields: the image that came shows, or the date of the next try.

The images (`images.py`): one kind a part (poster, landscape, seasons' posters, episodes' images), over the reading the
sheet shows (`scraper/lacks.py`) and the scraper's own repair (`scraper/missing_images.py`). An image of the video that
stands in for a real one is still owed. An episode's image is found by its numbers, whatever title it bears, and judged by its
content as the others are. A missing episode sheet asks the show's rescrape, which writes it; a special's is not asked for,
since no rescrape writes one. One try asks for twelve images at most, and begins none after two minutes; the next pass goes on
after the last one (`owed.progress`, migration 047) and the ladder counts the whole round as one try. A provider lists a
season once a try. The providers are asked and the video is read without the folder's locks, which each write takes for
itself: when a filing has the folder, the try stops there and goes on at the next pass. The library block of the sheet says
when each is asked for again.

**A follow's poster** is remembered in the same table (`follow_poster`, `app/acquisition/follow_poster_asks.py`) but is no kind
of the pass: reading the follows has a missing one asked outside the request, once, and shows the follow meanwhile. The page is told
by `AcquisitionChanged` when it comes. A failure waits 1, 3, 12 then 24 h, « no poster » 7 days. The creation of a follow waits
five seconds at most for its providers.

A trailer the correction of a medium finds is removed with the former medium's other files when the application recorded
writing it (`written_file`, migration 039); one filed before that migration is set aside with them.

## What a correction set aside

The files a correction moved out of a library folder without knowing whose they were (`scraping.md`, « Corrected
identity ») are listed in Maintenance's quarantine beside the staging's entries (`former` true), from every disk's
`.torrentmate-kept`. They stay on their disk because the staging's quarantine is on another volume: reaching it would be a
copy then a deletion, never a rename. A disk that is away is named (`disksAway`): what it keeps is not known. An entry is
deleted as the others are, but asks `library.delete` too: its files go one by one, those shown and no other, and one that
came meanwhile stays with the entry. Or it is given back (`returnQuarantined`): each
file returns under the name its medium bears today, in exchange for what the correction put there, which is deleted when
the application is proved to have written it and kept in its stead otherwise. A sheet that names another medium than the
folder's stays kept (`names_another`): correct the folder first; so does a file the disk refused to move (`not_moved`).
Both acts wait their turn behind a run or another work on the folder. The folder moved to another disk, or gone, is refused
(`quarantine.folder_gone`). A place whose record cannot be read is listed and cannot be given back.

## The push of an arrival

A filing that puts a medium, or an episode, in the library is announced once (`acquisition.arrived`), to who asked for it
and to who reads every acquisition. « … est disponible » waits for Plex: the journey that filed it ends on a check that
Plex shows it, and the supervisor reads how that check stands each minute (`app/notifications/arrivals.py`,
`PushRelay.tell_arrivals`); nothing more is asked of Plex. The announcement says instead that the medium is filed and not seen
in Plex yet (`acquisition.arrived.filed`) when Plex does not answer, when it shows another title, when half an hour went by,
or at once for a pass over the whole staging, which checks nothing in Plex. A medium deleted meanwhile is not announced.

What waits is kept in the environment's push memory (`app.pushed.json` beside `app.db`): a supervisor stopped and started
again announces it, and announces nothing twice. A push that may have left as the process died is sent again in the
former's place, without ringing. The episodes one filing brings make one push, once Plex shows them all.

Obligations met in one pass make one push that counts them, those released another; one alone keeps its name, and a
breached one is always named. They are told once none followed for thirty seconds, or as the process that swept ends. A
process killed within these seconds does not tell them: « Trackers » shows them all the same.

## The push of « À traiter »

`app/notifications/to_handle.py` (`ToHandleWatch`, run by the supervisor) pushes `acquisition.to_handle` when an item waits for a
person's hand. An item is announced once it has waited five minutes, which leaves out what resolves by itself; those that
arrive together make one notice, at most fifteen minutes after the first. An item is announced once, ever; the first reading
of an instance announces nothing of what already waited; an account whose preference is off is not caught up when it turns
it on. The tap opens the item, or the list when there are several. A request whose every release was refused by a demand of
its quality profile, or by a cost limit, is announced too, by the demand (`acquisition.to_handle.refused_<demand>`): at
once when it was asked by hand, two days after a follow asked for it.
