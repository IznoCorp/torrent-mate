# Pipeline Internals

The circuit breaker, the step contract, the fast-skip rules, how dispatch moves a folder and how verify judges it.
The module map and the processes around the pipeline are in [`architecture.md`](architecture.md).

## Circuit Breaker

`core/circuit.py`. It sits **above** tenacity: tenacity retries a transient error (a 429, one timeout), the breaker
detects a durable outage.

- Trip: a number of consecutive 5xx, timeouts or connection errors opens the circuit for a cooldown. The default policy
  is 5 failures and 300 seconds (`CircuitPolicy`); the notification provider's is 10 and 60 seconds.
- Only 5xx, timeouts and connection errors count: never a 429 (tenacity's) nor a 4xx (a client error that retrying
  later does not mend).
- States: `CLOSED`, then `OPEN` after the failures, `HALF_OPEN` when the cooldown has elapsed, which lets one test call
  through: a success closes it, a failure reopens it.
- The providers' registry that serves web requests holds an open circuit one minute at most
  (`REQUEST_COOLDOWN_S`, `app/composition.py`), so a page is not told « not answering » long after the provider is
  back.
- TVDB signs in before its first read, on a circuit of its own (`tvdb-bootstrap`) kept from one try to the next.
- A provider held off by its open circuit was not asked: a scrape the others answer nothing to ends as « providers
  unavailable », never as an unknown medium, and its journey waits for that provider (`provider_unreachable`).
- `guard()` is the check-then-raise (`CircuitOpenError`) the clients call, in place of `can_proceed()` plus a
  hand-built exception.
- Every breaker is built with an `EventBus` and emits `CircuitBreakerOpened`, `CircuitBreakerClosed` and
  `CircuitBreakerHalfOpened`; the `correlation_id` of the run in progress is captured when the event is built. The HTTP
  transport (`api/transport/_http.py`) owns two breakers per provider, the search circuit and a `<provider>-download`
  circuit, so a download's 5xx never opens the search circuit.

## Step Contracts

The orchestrator (`pipeline.py`) runs `PipelineStep` objects (`pipeline_protocol.py`): a `name` and a call taking one
immutable `StepContext` (`app`, `run_id`, `dry_run`, `interactive`, `verbose`, `upstream`, `extras`) and returning a
`StepReport`, or a `(StepReport, extras)` pair. The nine production steps are registered in
`pipeline_steps.DEFAULT_STEPS`, with their `StepSpec` in `STEP_SPECS`: `critical` (a crash aborts the run: ingest and
sort), `extras_key` (verify hands its verified paths on as `"verified"`), `skip_when` (dispatch is skipped when nothing
passed verify) and the typed payload class. Tests may pass plain callables through `step_overrides`;
`apply_step_overrides` wraps each in a `LegacyCallableStep`.

A `StepReport` carries the counters, the `details` lines the CLI and the HTML report render, the coded reasons
(`StepReason`, one code and its parameters per item: the reasons leave the wire as codes, and the interface words them),
and `details_payload`, the typed payload. `reports.STEP_REPORT_CONTRACT` maps the nine step names to their `*Details`
dataclass and `validate_details_payload` refuses a report whose payload is not the declared one.

## Fast-Skip (idempotence)

The steps are idempotent: running again over what is already processed changes nothing. Two of them also decide cheaply
that there is nothing to do.

### Scrape fast-skip

`scraper/run.py` checks before opening any provider: `_has_unscraped_items()` walks the staged movie and show
folders, and `_needs_repair()` looks for structural repairs. When every folder holds a complete NFO and its essential
artwork (the poster and the landscape) and no repair is due, the step returns an empty report and logs
`scrape_fast_skip`. A folder with a valid NFO but missing artwork is not skipped: only its artwork is downloaded again,
with no new match. An `OSError` while checking repairs counts as « repair needed », so a doubt never skips.

### What a release carries beside its video

The clean leaves out of a staged medium what its release carried beside the video, after the archives are extracted and
before the scrape (`process/release_files.py`): a release's `cover.jpg` was the poster Plex showed. What may go is a
short closed list (`brought_files.LEFT_OUT_EXTENSIONS`): texts and links, images, and an NFO that was read whole and
names no provider in any form (`nfo_utils.may_name_a_provider`). Every other kind stays, an unknown one first of all.

Of the list itself, a file stays when it lies in a disc's structure (`VIDEO_TS`, `BDMV`, or any folder holding `.ifo`,
`.bup`, `.vob`, `.m2ts` or `.mpls`), when it is empty or of 32 MiB or more, when it is a text of timed lines (a
subtitle), and when a file that stays names it.

Neither a name nor a content tells a release's image from a person's. The ingest records each such file as it lands in
the staging (`brought_file` in `app.db`), and so does the extraction of an archive: its release, its place in it, its
content, its identity on the disk, which a rename of the folder keeps and a copy never has. Only that very file, at that
place, is removed, from the staged copy alone, journaled first. What stays and is of no kind media are made of is said
(`step.clean.unknown_kept`): a person's file, or one staged before the record existed. A file that cannot be judged or
removed, whatever went wrong, stays and is said (`step.clean.leave_out_failed`): neither its folder nor the batch stops.

A source a move left behind counts as filed without the files left out, once each of its other files is found in the
library (`ingest._uncovered_by`).

### An archive named as a sample

An archive named or placed as a sample is not extracted: it is the clip its name says. It is the release itself only when
nothing else can be, and is then extracted as any other (`process/extract.py`, `_is_the_release`): outside a `Sample/` or
`Proof/` folder, every other file of its medium is one of its volumes, or a small file of a kind known to be no film
(texts, links, images, NFO, checksums, subtitles). Any other kind, an unknown one, a file of 32 MiB or more, or a linked
folder keeps it packed: a disc image or a split film beside it is the release.

A run cut short is taken up again. What it brought out counts as no other film once the archive's own list proves it: a file
put down by its size and its CRC32 (byte for byte at the extraction, for a set that gives none), one in the set's hidden
landing by its place and a size no greater. A video the list does not prove is somebody's: the archive stays packed.

### Clean fast-skip

`process/run.py` calls `_has_polluted_folders()` on the movie and show category folders of the staging area
(`process/reclean.py`). When no folder name is still polluted (`is_title_polluted`), the re-clean is skipped. The dedup
runs anyway: it is a light fuzzy comparison.

## Dispatch

Dispatch files the verified staged folders on the disks. The rules of what replaces, what merges and which disk is
chosen are in [`storage.md`](storage.md); this section is the machinery.

### Layout

`dispatch/dispatcher.py` is the `Dispatcher`; `run.py` is the step runner; `_movie.py` and `_tv.py` hold the replace and
the merge; `_item.py` holds the template both share (`_dispatch_item`, parameterised by a `DispatchSpec`); `_transfer.py`
holds rsync, the size verification and the removal primitives; `_identity.py` the identity guard; `disk_scanner.py` the
disks' status; `media_index.py` the index write-through; `crash_recovery.py` the orphan sweep; `post_maintenance.py` the
maintenance after a move; `filing_progress.py` what is read of a copy while it runs; `events.py` the `ItemDispatched` and
`FilingProgressed` events.

### rsync flags

The flags come from the destination's `FilesystemCapability`; an NTFS-via-macFUSE or unknown volume gets `-a --no-perms
--no-owner --no-group --no-times --omit-dir-times --inplace --partial --exclude=.DS_Store --exclude=._*`. The table and
the reasons are in [`storage.md`](storage.md#capability-table).

### The progress of a copy

A tunnel's dispatch and a pipeline run's are followed (`filing_progress.reporting_filings`, a context); the
`personalscraper dispatch` command alone is not, and its rsync command is then exactly the one above.

- **Read from the copy itself.** rsync is given `--info=progress2` and writes its figures on a pipe one thread reads, about
  one line a second; neither disk is read again. The figures are grouped by the locale (`5.341.184`), so only their digits
  count; rsync 3.5 ends them with a `B`. rsync never counts the files a resumed copy skips: those already whole in the stage are added. macOS's own
  `openrsync`, and an rsync older than 3.1, refuse the option: the version is asked once per process, and without it the
  copy runs as before, its bytes said unknown.
- **The transfer is untouched**: the same command, its 3600 s limit, its kill and its exit code; the stage, the
  locks, the journal and the resume know nothing of it. A report that cannot be kept is logged and the copy goes on; the
  pipe is drained to its end whatever happens to what is read.
- **A copy taken up again.** rsync counts the start of a cut file while it checks it on the fast source, and its receiver
  then reads the same bytes on the slow disk: until its figure passes what was kept (and 4 MiB, more than its pipes hold),
  the copy is `resuming`, with no rate and no stall. A kept start found wrong is sent again whole, which rsync counts past
  the total: the copy is `copying` again, from what the other files hold.
- **States**: `waiting` (said by the lock itself when it finds the disk held; the destination is already known), `resuming`
  (what an interrupted copy left is being checked), `copying`, `stalled` (no byte for 60 s, dated from the last one), `finishing` (every byte is
  there: verified, put in place, the library brought up to date).
- **The time left** is the rate of the last two minutes over what is left, said only once 30 s of figures founded it, and
  forgotten at a stall.
- **The rate of the reports**: a change of state at once, else one every 10 s, and one every 2 s while the copy has
  just begun (its first 20 s): a film copied in under ten seconds stood at 0 % until it was whole. Each is kept in `filing_progress` (`app.db`,
  migration 034, one row per tunnel and one for the run), then said by `FilingProgressed`. A killed worker leaves its row:
  it is read only while its tunnel runs its dispatch, or when written since the running run began.

### Staging→commit pattern

- **New medium (`_move_new`).** rsync to a hidden stage, `<disk>/.tmp_dispatch_<len>_<category>_<name>`, which sits
  beside the category folders (never inside one: a library section scans a category folder, and a stage inside it was
  once indexed as a title), on the destination's volume so that the commit is one atomic `os.rename`. A stage left by an
  interrupted attempt is resumed, not deleted, for what is proven to be this copy's (below): rsync runs with
  `--append-verify`, never `--delete` (HFS+ spells accents its own way, and rsync would delete the half it is about to
  resume). An rsync that does not know the option (macOS's own) starts the copy over. The stage is measured against the
  source (`verify_transfer`: each source file exists there with the same size), then renamed; only then the source
  folder is removed. A failed verification removes the stage. The disk an interrupted attempt copied onto is judged with
  what it copied counted as free, so that the next attempt goes on there.
- **Movie replace (`_movie.replace`).** Three phases: the new copy is written to `.tmp_replace_new_*`; the swap parks the
  original as `.tmp_replace_old_*` and renames the new copy into place, restoring the original if that fails; the
  cleanup removes the parked original and the source, and only warns if it fails, the replace being complete. Before it,
  the trailers the original had are moved into the new folder, all of them, when that one came without any (`_carry_trailer`): never over
  a file, never beside another trailer. The orphan sweep never removes a
  `.tmp_replace_*` folder: a parked film no record names goes back to its place when that place is empty; beside a film
  in place it stays, and the next replacement of that film is refused with its path (`step.dispatch.merge_backup_left`).
- **None of these is a medium.** The names are written once, in `core/dispatch_marks.py`; the indexer skips them wherever
  it walks, and a scan retires the rows an earlier one wrote for them ([`indexer.md`](indexer.md#the-dispatchs-own-folders)).
- **One writer, one origin (`copy_hold.py`).** A copy has a record, `<disk>/.tmp_copy_<digest>`. Its `flock` is held by the
  worker and inherited by every process of its rsync, so a lock obtained proves that nobody writes the stage. A leftover
  rsync, its worker killed outright, keeps the lock: it is stopped (SIGTERM, SIGKILL after 20 s) only when the process
  found has the number, the start and the command recorded, and its worker is gone; anything less is waited for, up to
  65 minutes, then the filing fails with nothing touched. The record also gives the size, the modification time and the
  inode of each source file: a file of a leftover stage is kept only when it was written from the very file the source
  holds now; the rest is removed, and a stage without a record starts again. That costs one `lstat` per file, never a
  read. The sweep leaves a stage that a living rsync writes. The record goes with its copy; one left behind (an
  rsync still alive when its copy was brought to its end, a medium never filed again) goes at the end of the next filing
  (`drop_ended_records`), or at the batch's sweep.
- **A new medium's copy goes on where it was begun (`begun_copies.py`).** Before the disk with the most room is picked, a
  disk that holds a stage whose record names this very medium's videos is taken, when what is copied there and what is
  free make the room needed. Otherwise the medium is copied whole to the disk picked, and once a tunnel has filed it the
  stage left behind is removed, journalled, intent first. The proof is the record: every video it names is one a filing
  just took out of the staging, or one a filed journey brought (`Tunnel.brought_files`: inode, size, date) and whose
  size a file of its library folder still has, so a disk that was away is cleaned at the first filing after its return. A stage with no record, one being written, or one with
  a video nobody filed stays, counted in System; so does one a commit not over holds (`held_by_commits`).
- **A journey cut in its ingest or its sort goes on.** The ingest's copy keeps a note beside its temporary place,
  `.ingest_copy_<digest>`, locked while it runs: the next copy removes the place the note names and starts again, and
  leaves any other leftover, copying beside it. Killed after the ingest was recorded, the journey takes the folder
  recorded once it matches the torrent's files path by path, or, those moved away, once the provenance names it too
  (`landed_before`). Killed after the sort's rename, it finds its medium in the category folders by the mark it kept
  before the move (`folder_mark.py`), and the provenance and the ingest's record follow it (`follow_sorted`).
  A sibling's step on the same show's folder first says where such an episode is, on its journey and in the provenance
  (`_take_in_cut_sorts`), before it puts it in its season's folder or files it.
- **A tunnel's worker that ends before its work** (a settings file cut while it was written: each worker reads them
  again) is started again, each try waiting longer than the last (five minutes at most), for an hour; then its
  journey is blocked by hand, once, with the reason
  (`step.settings_unread`, `step.not_started`). A journey on its way that no request will run, left so by an earlier
  version, is asked again at the engine's start and at each look of the watcher (`ask_left_behind`).
- **TV merge (`_tv.merge`).** The show is copied to a hidden stage, `<disk>/.tmp_merge_<len>_<category>_<name>`, resumed
  and measured as a new medium's is: until it is whole the library is untouched, and no video ever bears its final name
  before that. Then the commit, renames alone (`_place`): the library files that give their place go to
  `.merge_backup/` in the show's folder, the staged ones take theirs. Those that give their place are the files of the
  same path, and those of the same `(season, episode)` key under another name, since a re-scrape can change the title
  part of a name; the latter only when the staged files cover every episode it covers (a double episode `S01E01E02` or a
  pack `S02E01-E10` met by a single `S01E01` stays). A rename the disk refuses undoes them all. The backup is removed
  last; a cleanup that fails then is logged, the merge stays a success. A merge refuses to start over a
  `.merge_backup/` no record proves (`step.dispatch.merge_backup_left`, which names it and says what to do): it may hold
  the only copy of a library episode.
- **A commit is written down (`commit_record.py`).** Before its first rename, each of the three moves writes its record in
  `<data_dir>/filings/`: what the stage held, which library files give their place, from which staged files it was
  copied (size, modification time, inode), for which journey, and what the dispatch has still to tell. The worker locks
  the file as long as it lives, and removes it once the journey has saved its filed folder and what tells of it (the
  person's notice, Plex's refresh) is over (`keeping_until_told`). A record whose worker is dead
  is settled by the next dispatch, whatever its medium, and by the sweep (`settle_cut_filings`), under the library
  folder's lock:

  | Cut | What is found | What is done |
  | --- | --- | --- |
  | during the copy | no record, a stage | the library is untouched; the copy is resumed |
  | record written, nothing renamed | the whole stage, the former files in place | the record goes; filed again from the stage |
  | within the renames | files in the stage, or former files in the backup | the renames go on to the last |
  | after them, before the journey knows | every video in place, of its size | the backup or the parked film goes, its images and trailer kept |
  | after the journey's save, before the notice is sent | the record, ended | the next tunnel's worker, whichever it is, says the filing again (`tell_untold_filings`) |
  | a video found nowhere whole | | nothing is removed: the backup stays and is said |
  | the disk is not mounted | | the record waits; the journey blocks `content_missing`, its staged folder whole or gone, and is resumed when the disk is back |
  | another worker has the record, or the disk answers errors | | the journey stays queued and tries again (`CutFilingWaits`); it is never closed « files absent » while its record is there |
  | anything raises once the files are placed (the library's database held by another writer) | the record | never a block: the index is owed (`dispatch.index_not_told`), anything else queues the journey again, and it goes on from its record (`EngineKernels._after_placed`) |
  | the videos are no more in the library when the journey comes | the record, settled | the record goes, the staged copy is filed again; nothing is removed nor said on the record's word (`is_filed`) |
  | a release chosen later has taken their place | the record, settled | that release keeps its files and its record: the film is `superseded`, the episode left to it (`kept_newer`) |

  The library side alone is settled for another journey. Its own dispatch (`Filing.taken_up`, asked by the tunnel before
  it reads the staged folder, `cut_filing_of`) then copies nothing: it removes the staged files the record proves, closes
  the journal's row, and tells the index, the bus and the journey, under the correlation id of the dispatch that was cut,
  so that a notice already sent is not sent twice. A journey's record waits for it without limit; one of the batch whose
  staged folder is gone has nobody to tell, and goes after thirty days, logged. Staged files that are not those of the
  record are another release, filed as usual.
- **A process stopped for good anywhere, the other steps.** Each is played by a test that kills it before each of its
  changes, then starts again.

  | Step | What the next start does |
  | --- | --- |
  | unpacking | the archives go only once the film is out whole and on the disk; what was half written goes, the set is taken out again |
  | identification, renaming | the rung runs again: an episode without its sheet is looked for before an image missing, so the seasons are gone through again; a film without its `.plexmatch` gets it |
  | « Ce n'est pas un film ni une série » and its undo | the journal's line says which way the files were moving (`moving`), written before the first move. Every watch cycle and every start end it (`settle_cut_filings`) |
  | « Abandonner » | a line is journaled before the move: the quarantine's page says where the medium came from |
  | a RWK pass | a take counts in the day's batch before the client is asked, and no more once the client refused it; a pass nobody is at is said `interrupted` |
  | a write of the settings | each file is replaced whole; an overlay the master does not declare yet holds nothing, and the next save declares it |

  NOTHING IS MOVED OVER WHAT CAME SINCE. An undo taken up again knows the whole folder by the disk's own number
  (`folder_id`): another folder at its place, or one at each place, leaves both where they are and the record with them,
  so that a person asks for it again.
- **The template.** `_dispatch_item` serves both families: it finds the existing folder, gates on free space and on the
  destination's capability (including its illegal-name check), consults the seed-obligation permit (a file a tracker
  still requires to be seeded is not destroyed: a filing over the very files an owed torrent seeds from waits,
  `step.dispatch.seed_owed`, and is filed by a later run once the seeding is met; a torrent seeding its own copy
  elsewhere does not hold the filing. The torrents asked are the veto's own: the owed rows under the folder, the
  path-less rows the provenance files there, those whose files may be there without it being known (`loose_filing`),
  and the torrents filed there that no row records. The filing goes on
  only when each is known to seed elsewhere: it waits `step.dispatch.seed_rules_unwritten` on a torrent whose
  tracker's rules are not written, a wait that ends once they are written or the torrent leaves;
  `step.dispatch.seed_client_unread` when the client cannot be read, lists the torrent nowhere or with no content
  path; `step.dispatch.seed_obligations_unknown` on a filed torrent with no row), refuses a positive identity conflict, transfers with the family's
  strategy, writes the index and the outbox through, and emits `ItemDispatched`. A destruction (an overwrite, a purge) is
  journalled by the template: an intent row (`intent: …`) before the transfer, then the act's row from the strategy's
  `TransferOutcome`, or a `failed: …` / `nothing destroyed: …` row when the act destroyed nothing. An intent with no
  later row on the same op, path and actor is an act the process stopped in the middle of; the served journal
  (`read_page`) shows the acts and the open intents, never a closed intent nor an act that destroyed nothing.
- **The identity guard.** A destructive overwrite is permitted only after a check by provider id: the right film by its
  id, not by its name. `_identity.py` compares the staged NFO's ids with the NFO already on the disk (the movie's
  `<title>.nfo`; the show's `tvshow.nfo`, TVDB first) and allows only a **proven** identity: at least one provider on
  both sides, equal on every provider they share. It blocks on a mismatch, and also when the identity cannot be proven:
  a side with no id, an NFO that cannot be read (never taken for « no id »), or no provider in common
  (`step.dispatch.identity_unverified`, whose `cause` says which: `old_style_nfo`, `no_id`, `unreadable`, `staged_no_id`,
  `no_common_provider`; no `cause` when none can be told, a merge landing to check by hand for one; `_identity.unverified_cause`, computed after the veto, never decides it). The medium stays staged.
- **Only a whole work replaces.** An identity proves WHICH work a release is of, never that its file IS that work: a
  bonus, a trailer, one disc of two carry the same ids. Two signs, and never the size nor the quality (the last arrival
  is kept). THE NAME, read by the scrape before it renames anything (`scraper/_pieces.py`): what follows the year or the
  episode's number, less what the work's own titles say, and corrected by the length (a « BONUS » as long as the film is
  the film with its extras). A piece keeps its name and stays in the staging (`step.scrape.piece_held`); the parts of a
  work are filed when all are there, under the names Plex joins (see [`naming.md`](naming.md#works-in-several-files)).
  THE LENGTH, read by both families' guard (`dispatch/_whole.py`, ffprobe): each arriving file on its own, against what
  it takes the place of (its fair share of a double, the parts of one work added up). Under 0.7 of it and of the sheet's
  runtime nothing is filed, both stay, and the card gives both lengths (`step.dispatch.shorter_kept`). A Matroska or MP4
  file about to replace another is also read near the end it announces: one that stops before is not whole. The
  length announced is that of its LONGEST track, and a dubbing may carry credits of its own past the last picture: when
  no byte is missing (the size the container says) and the pictures reach the end the file gives THEM, it is whole, by
  up to 120 seconds and 0.06 of the length where sounds go on, 300 seconds and 0.11 when one sound of several ends with
  the pictures, 90 seconds and 0.06 where subtitles alone do. A file that does not say its size, or where its tracks end,
  is held to that last rule by what lies at its end. An arrival whose sound or subtitles go on for more than ten seconds
  has its pictures compared too: it replaces no copy whose own go ten seconds further.
  Beyond that nothing says whether the end of the pictures was ever there (`Damage.OUTLASTED`): nothing is replaced, and
  an arrival asks a person, in words that do not say « cut ». A length
  nothing could read (no ffprobe, a slow disk) is a doubt, not a fact: nothing is replaced, unless the runtime judges the
  arrival (`step.dispatch.length_unread`). In the staging the same judgement (`doubt_of`) guards the second copy of a
  film or of an episode, a repair of a placed episode, and the joining of two folders. A whole episode takes the place of
  no part, nor a part that of a whole one. The rules and their one word list, shared with the automatic search, are
  `core/whole_work.py`. `library-doctor` finds what the library held before (`whole_videos`):
  the index points at a file, by a length its reader measured short of what the file announces or by a weight far under
  its season's or its film's, and the file alone proves: an empty part, a cut, a container that breaks on its way, a film
  under 0.6 of its runtime. An episode is never named for being short, save one of
  under 20 seconds, what is left of an episode (`NO_WORK_SECONDS`; a special and a season of clips apart): it says of how
  many minutes, and the whole video of the same episode beside it. What could not be read
  is counted, and a disk away named. `--read-videos` reads every file at 200 places and at its end, some hours; going
  through each from end to end would take two days, so a small damage in the middle may go unseen. Once the
  files are read again for their track titles (migration 022), their lengths are those of the headers: only the weight
  and `--read-videos` find an old damage.
- **Locks.** The batch dispatch runs as the writer its admission makes (`app/supervisor/hold.py`). A tunnel's dispatch (a filing started from the interface)
  holds the disk lock of the destination (`dispatch_disk_lock`) and the library folder lock of the folder it files into,
  so two tunnels onto one disk serialise and a library deletion waits for a tunnel filing into the folder it deletes. The
  lock order is in [`architecture.md`](architecture.md#concurrency-the-writer-hold-and-the-lease).
- **Crash recovery.** `crash_recovery.py` first settles the cut commits (above), then owns the single orphan sweep: `.tmp_dispatch_*` and `.tmp_merge_*` stages and the older
  `_tmp_dispatch_*` form, `.merge_backup/` snapshots, `.ingest_tmp_*` copy stages and a stale torrent-client lockout
  file. In the staging it looks into the movie and show folders alone. A `.merge_backup/` is never deleted with what it holds: each file goes back to its free place in the library;
  one whose place is taken stays, and the backup is left and reported (`merge_backup_left`). One that
  holds images alone is a finished merge's whose disk refused to give a real image back: the sweep and the show's next
  merge try again (`settle_image_backup`), and it goes once nothing real is left in it.
  A `<name>.case-rename-tmp`, a medium killed between the two halves of a case-only rename, is named back when its
  place is free and never deleted; its own journey and a re-scrape name it back too. Each removal is journalled,
  intent first. A standalone `personalscraper dispatch` runs it itself; in a full run the pipeline's boot-time recovery owns it.

### Disk selection

`conf.resolver.pick_disk_for()` considers only mounted disks that accept the category (« mounted »: the volume is a real
mount point, not a folder on the system disk: `is_mounted`, see [`storage.md`](storage.md#mounted-means-a-mounted-volume))
and have the room. If no disk has both, the item is skipped with an INFO log, and a reason code says the disk is full.

### Standalone invocation

`personalscraper dispatch` runs verify first to obtain the dispatchable list: there is no separate scan of the staging
area. `--no-post-maintenance` skips the index maintenance that follows a move.

## Verify

`verify/` judges each staged folder before dispatch. Its checks are registered in a `CheckRegistry`
(`verify/checks/registry.py`) keyed by stage and name, run in the explicit order of its `_ORDER` table, and each returns
`CheckResult`s of severity `ERROR` (blocks the folder) or `WARNING`. Two stages exist: `STAGING` (the enforce step,
post-sort, pre-scrape, read-only) and `DISPATCH` (the verify step, post-scrape, which only blocks: the pipeline runs it with `fix=False`).

- Movie `nfo_ids`: both a TMDB and an IMDB id are required for a pass. One missing is a WARNING (the check fails and does
  not block); both missing is an ERROR (blocks).
- TV show `nfo_ids`: a TVDB or a TMDB id is required (IMDB is not).
- `poster_present` is a WARNING: a medium nobody has a poster for is filed, and what it lacks is said.
- The other checks cover the files present, the naming, the NFOs and their ids, the artwork, the season structure, the
  episode naming and NFOs, empty folders, the category, duplicate videos and NTFS-safe names; `personalscraper verify
  --list-checks` prints the catalogue, and `--check <name>` runs one.

### The tracks a release really holds

A release is chosen on its name, so a journey reads its files before they are filed (`app/tunnels/real_audio.py`, called
by the « verify » rung and again just before the dispatch). Each video is judged against the audio its request accepts
(the follow's profile, else `acquire.accepted_audio`):

| Verdict | When | What follows |
| --- | --- | --- |
| present | a French track, or the original version is accepted | nothing |
| absent | every audio track names its language, none is French, and `VF` alone is accepted | the journey stops, `step.verify.audio_missing` |
| unknown | a track names no language, or a title contradicts its tag; the file is unreadable; French subtitles are accepted and none is found (they may be burned in) | nothing is held back, the card says it |

A video that is empty, unreadable, stops before its end, or lasts under 20 seconds and is no special (`core/video_length.damage_of_arrival`), or a Matroska
whose reader loses its way in it (it is gone through from end to end), asks the same
question first, `step.verify.video_broken`, whoever added the release and whether or not the library holds the medium:
nothing is filed nor announced before the answer. Its journey may be relaunched too, which reads the file again. Where
a part of a file is nothing but zeros (`empty_part`: a block of 4 KiB is read every megabyte, a run of 512 KiB of zeros being one, or a hundredth of the
blocks in runs of whole torrent blocks of 16 KiB: the padding of an MPEG-2 is of any length), its download was copied
before all of it had come: its size, its header and its end are right, and it is broken all the same, with its own
words. `library-doctor --read-videos` names those the library holds, and those cut before their end; one of them gives way to a whole arrival. Where
nothing could tell the length (no ffprobe, a disk that does not answer), the medium goes on. Each question has its own
answer: a broken video kept as it is does not settle its audio. Both are answered before anything moves, since looking
for another release closes a season's request: one act then does what the answers ask together. Where the library holds
the work of the broken video, « keep » is not offered (`held`): the filing would refuse it, and what came with it. A copy
that came after the answer has the question asked again.

A video cut on the disk after its download is told before that, at the ingest: a file the client lists as asked for and
whole, whose size on the disk is another, stops its journey (`step.ingest.size_differs`, `cut_video`) with nothing copied.
The lift watch resumes it once the torrent is complete and the client lists its videos with the sizes they have: a
client that checks the files again lists none, which proves nothing. « Abandon » ends such a journey, nothing being in the
staging yet. A client that gives no size, a file deselected or not
found, is no doubt.

For the audio, only a journey a request asked for stops: a medium added by hand is filed, and its card says what it holds. A resolution
lower than the one the name announces is said too, and never stops anything (a crop reduces one direction only, a smaller
frame both).

`answerJourneyAudio` answers the question. « Keep » files the medium as it is. « Replace » puts the request back to
pending with the release among its tried ones, in one transaction, then moves the files into the staging's `_quarantine`,
a journal line before and after each move, and leaves the torrent and its seeding obligation alone. The files gone, it
asks the search of `searchForFollow`, by the same service and in the name of the account that answered: an equal search
waiting is joined, and what refuses that button refuses this one. The journey's lifted block serves the run, or the code
of the refusal (`LiftedBlock.search`); the interface follows the run as that button's. Nothing is searched by itself.
Cut short, it is done again: a release grabbed since is left as it is. Of a season held in one release, only the episodes
named are set aside, and each is asked again by itself, the season's request closing as `fallback_episodes`; the season
waits whole for the answer. The question says why no other release can be looked for, and offers « keep » alone, when the
request is closed, when one of the wrong episodes is no longer awaited, or when a wrong file's name says no episode.
A film whose file the scrape finds far too short (`step.scrape.piece_held`, cause `short`) takes « replace » alone, at the
scrape (`AudioCheck.too_short`), by the same act. Its reason names the `release` only where that can be done: the file is
surely the journey's own and its film's request is open. In any other case, and where a length is unknown, the stop is
what it was.
The whole episodes of a pack never wait for its broken one: « replace » files them, and where no other release can be
looked for, « leave » does: the broken one goes to the quarantine, and the others are filed. An episode the library
holds already keeps its copy.

Whose file a video is, is read in one place (`app/tunnels/video_owners.py`), for this check and for what the filing
records: the identity of the file on the disk (inode, size, date), kept on the journey as it is sorted, then the
release's name, then the episodes covered, a copy of its own still unplaced ruling a journey out. A video several
journeys may have brought is neither moved nor filed: the question says so. Where several releases share a show's
folder, the filing of one first moves a wrong one apart, into `<show>/<release name>/`, and its own answer moves it back.
Two films in one folder are told apart the same way.

The languages are read as the container writes them: Matroska's default (« no language element means English ») is not
applied, since most files without one are no such thing. Maintenance counts the library's files that hold no French
track, from the index (`without_french` of the index's health), and apart those that name no language, among them a
Matroska track read as `en`: MediaInfo gives it to one that names none, the container's own reader writing `eng`. Trailers,
samples and extras are not counted.

## Event Bus

The pipeline broadcasts its lifecycle and each item's progress through an in-process typed bus
(`personalscraper.core.event_bus.EventBus`), the sole emit substrate: there is no parallel callback channel. The wiring,
the event catalogue, the subscriber recipes, the boundary-only `AppContext` rule, the `current_correlation_id` convention
and the serialisation contract are in [`event-bus.md`](event-bus.md); the emit sites of `Pipeline._run_step` go through
the API it documents.

---

## Behavioral nuances

Choices that have caused confusion. Do not change the behaviour without changing this section.

### ENFORCE `.DS_Store` cleanup scope

The enforce step's sanitiser deletes `.DS_Store` files (and AppleDouble `._*` files) **per item only**: inside the show
or movie folder being enforced. It does not sweep disks. For a disk-wide cleanup (Plex and Kodi compatibility) run
`personalscraper library-clean`: it walks every storage disk and removes `.DS_Store`, `.actors/`, empty folders and the
other configured junk, never a media file. The split exists because enforce runs before dispatch, on staging items only,
and does not know the storage disks, while `library-clean` works on permanent storage only.

### Scrape counters

The step's success count and the per-section log counters have different denominators.

- The **step report** counts as a success every outcome that left the folder complete: a fresh scrape (`scraped`), an
  `artwork_recovered` (the NFO was valid, the artwork was fetched again) and a `repaired` (the NFO fixed in place
  without querying a provider).
- The **per-section log lines** (`movies_done`, `tvshows_done`, field `scraped`) count only `action == scraped`: the
  fresh provider queries that wrote or replaced an NFO from scratch.

So the step's success count is greater than the sum of the sections' `scraped` by the number of repairs and artwork
recoveries, which is normal. The first number tells a throughput, the second an API use; unifying them would hide one.
