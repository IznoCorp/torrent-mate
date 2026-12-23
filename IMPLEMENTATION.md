# Where the product stands

The whole product, front and back, on one page. The method is `docs/reference/method.md`; the
operator's principles and rulings are `docs/reference/operator-method.md`; defects are `BUGS.md`; the
backend lots' vocabulary (K0–K9) is `docs/reference/backend-brief.md` § 6. The orchestrator rewrites
this page at each deployment of `develop` to `main` (`docs/reference/method.md`), not at each PR.
History: `git log -- IMPLEMENTATION.md`.
Rewritten on 2026-12-23 for the deployment of 12:08Z (`main` and `staging` at `e9ca9f201`), against `develop`
at `a893e5c0d` and the dispatch record read at 2026-12-23T13:05Z (14:05 Paris). It says what was read on the
screens, and names what was only proved on a test set; the readings it cites keep their own dates.

## 1. Environments and what each runs

Three environments, each a full instance (`docs/reference/operations.md`):

| Environment | Branch | Runs | State |
| --- | --- | --- | --- |
| **prod** | `prod` at `ad01bfab7` | **v0**, `__version__` `0.98.136.38` | Nothing of v1 reaches it before the switchover (K9 P21); v0 itself takes hotfix waves (below). |
| **preprod** | `staging` at `e9ca9f201`, version `0.98.224` | v1, holding the **rehearsal** | A copy of production's follows and library (1 030 media, 46 follows) loaded with every outside effect switched off (torrent client, trackers, Plex, schedules, push); its Plex sign-in rides torrent-mate#1427 (merged and served, R-741). `main` and `staging` were moved to `e9ca9f201` on 2026-12-23 (12:08Z) and follow each green `develop`, without the operator's word. |
| **dev** (tm-design) | `develop` at `a893e5c0d`, version `0.98.224` | v1: the interface (`webui/design/`) over the real v1 server for all 120 operations | Moves on every `develop` merge; its health route names the commit it serves. 21 media, 4 follows: a test set. |

Production specifics until the switchover:

- Production's live data is v0's data directory; no cleanup, worktree prune or scratch purge may touch it.
- v0's deploy restarts the web process only: a v0 hotfix that touches the watcher needs a hand restart of
  the watcher, at a quiescent minute (done for wave 1 on 2026-12-23, 11:31Z).
- A daily snapshot of the stores is installed and its restore proved; the weekly copy to the backup volume
  is installed.
- Three file-loss paths found on 2026-12-22 (`product-intent.md` § 7) were fixed on `develop`
  (`torrent-mate#1362`, `torrent-mate#1363`, `torrent-mate#1366`) and were present in production's v0
  code, as were the ones the readings of 2026-12-23 found (R-645 to R-648, and the paths of R-660, R-661,
  R-662 and R-664 that `BUGS.md` names as read on `origin/prod`). The operator decided on 2026-12-23
  (10:21Z) that v0 gets them: « Tu corrige tout par la voie la plus rapide possible » (`docs/reference/method.md`).
  The never-lose rules are ported to v0 in waves of hotfix pull requests into `prod`, each version's fourth
  component raised by one:
  - wave 1, torrent-mate#1426 (indexer, size-verified ingest move): merged and deployed, `0.98.136.37`;
  - wave 2, torrent-mate#1428 (reswitch, sort, enforce): merged as `ad01bfab7` on 2026-12-23 at 12:00:19Z and
    deployed, `0.98.136.38`;
  - wave 3, torrent-mate#1434 (dispatch guards; the destructive commands refuse): open at `0.98.136.39`, row 746, not yet merged nor deployed.
  The proofs of waves 1 and 2 are owed on production's real use (rows 744, 745); after the last wave `prod` is
  tagged and merged back into `develop` (row 747).

## 2. What `develop` holds beyond production

The whole of v1: `develop` is some 700 commits ahead of `prod` (`git log --oneline prod..develop`). v0 is deleted
from `develop`; the v1 frontend and the v1 backend are all that is left. `prod` holds hotfix commits that
`develop` does not (waves 1 and 2: `origin/prod` is not an ancestor of `origin/develop`): their merge-back is
owed after the last wave (row 747).

The computed register (`docs/reference/frontend-backend-demands-v1.md`, checked in CI): **120 operations
required, 120 served, 0 missing, 0 of a different shape, status or spelling**; 3 served values still empty
(§ 4). The register counts operations; it does not say the screens agree with each other (§ 3, `served-state`).

## 3. The lots

« Proved » below means proved on the preprod's test set of the time (7 media, 1 follow, no torrent). What
the rehearsal on the operator's real data showed is in § 4.

| Lot | State | What is left |
| --- | --- | --- |
| K0 foundation (`torrent-mate#701`) | merged, proved on the test set | — |
| K1 accounts and rights (`torrent-mate#1131`) | merged, proved on the test set | the rights of a non-admin account read on its own session |
| K2 library (`torrent-mate#794`) | merged, proved on the test set; read on the rehearsal | — |
| K3 acquisition model (`torrent-mate#949`) | merged, proved on the test set; read on the rehearsal, searches off | a real search, grab and seed in v1 on his follows |
| K4a supervisor alone (`torrent-mate#922`) | merged, proved on the test set | — |
| K4b tunnels (`torrent-mate#996`) | merged, proved on the test set and on dev's arrivals | — |
| K5 trackers and ratio (`torrent-mate#1042`) | merged, proved on dev's four torrents | his real torrents: not readable before the switchover (the rehearsal holds the client off) |
| K6 cross-seed (`torrent-mate#1174`) | P1–P18 merged, never exercised on a real pair | **P19**: a second tracker paired with C411 |
| K7 publication (`torrent-mate#1328`) | everything but P19 and P15 merged, inert by default | **P19** (C411's drafts, read then written), then **P15** (one real publication, on his day) |
| K8 Système and Maintenance (`torrent-mate#1114`) | merged, proved on the test set; read on the rehearsal | — |
| K9 reprise and switchover (`torrent-mate#1246`) | P1–P20 done, v0 deleted from `develop`; the rehearsal is up | **P21** the day, **P22** the way back given up, **P23** dev on the shared client |
| `served-state` (dispatch row 643) | DESIGN and PLAN accepted by the audit and amended; P1 (`torrent-mate#1404`), P2 (`torrent-mate#1416`, `65105042e`) and P33, the read-only meter `scripts/check-served-agreement.py` (`torrent-mate#1410`), merged; no phase in flight | the lot from P3 (below), P3 to P13, P15 to P21 and P25 before the switchover; P14, P22 to P24, P26 and P27 after it; rows 704 (a library folder's id) and 643 (its table owed before P5) come first |

The frontend lots L01–L24 and `maquette-blocked` are all landed; the freeze was reached at L24's close.

**`served-state`, the lot the audit of 2026-12-22 asks for.** The screens contradict each other because
« where does this medium stand » is written nowhere: where the server does not serve the answer (the
current rung, the tab a card belongs to, the counters, an episode's state, « is it followed », « is it in
the library »), each surface recomposes it with its own rule, and several acts and addresses are keyed by a
title instead of an id. That is the reverse of `product-intent.md` § 13 (one derivation per question, the
interface holds no state of its own). The lot: the server serves each of those answers once, the client
rule is deleted, every act carries an id, « which episodes aired » has one source, and the three stores
(library index, acquisition, tunnels) are reconciled. R-582 and R-583 fold into it, with what the
readings of 2026-12-23 found of the same kind (three derivations of « is this obligation met, and until
when », three rules for « the library holds it », an obligation's state read six ways by the interface).

**The readings of 2026-12-23** (accounts and configuration, the acquisition engine, the indexer with the
trailers and the library service, the interface outside Acquisition and Media, the file-loss paths:
`.claude/orchestration/briefs/report-audit3-*.md`) opened nine rows, R-645 to R-653 of `BUGS.md`. Four are
file loss or a tracker fault and go before everything else: dispatch (645), sorter and enforce (646), ingest
and the reswitch (647), the index losing a disk (648).

**The later readings of the same night** (the zones the first left unread: the staging clean-up, the scraper's
renames, the library clean-up and deletion, the index repair, the library rescrape, the locks and the
admission, the acquisition engine's remainder, the interface's shell and settings:
`report-audit4-*.md`, `report-audit5-*.md`, `report-audit6-*.md`) opened ten more rows, R-659 to R-668 of
`BUGS.md`. Of them the fixes of rows 659 (a disk that cannot be read is not an empty disk), 660 (the staging
clean-up) and 662 (the library clean-up and deletion) are merged, their readings owed; rows 661 (the scraper),
663 (the index repair), 664 (the library rescrape), 665 (the writer exclusion) and 667 (the acquisition
engine) are not dispatched: no row holds them, they wait their turn in the auditor's queue, which is § 6. The readings that followed opened defect rows 670 to 684 (`report-audit8-*.md`, `report-audit9-*.md`,
`report-audit10-*.md`); three go before the switchover: the episodes kept aside that the next dispatch merges over
(677), the structure check deleting on a name or a failed read (682), both file loss, and the partial
cross-volume ingest move (680), a possible file loss established by its red test first; the three are merged, their
readings owed. One standing rule
for every destroying row: the intent line is written before the act. The auditor reads the pull request of
each of rows 645 to 648 and 659 to 665 before it is armed. The readings' reports, the audit's report and its
orders are kept in the review archive under `audits/2026-12-22-torrentmate/`.

Deferrals, in his words:

- **K9 P21**: no date. His answer of 2026-12-22 (16:17 Paris): « Répétition sur vos vraies données
  d'abord : une copie des suivis et de la médiathèque de la prod est chargée dans un environnement v1 sans
  téléchargement réel, je lis tous les écrans dessus, vous l'essayez, et la bascule se fait quand vous n'y
  voyez plus rien d'incohérent. » The rehearsal is up on the preprod; his trial is the gate. P22 waits on
  his word; P23 waits on P21. The day's checklist is the dispatch record's row 222.
- **K7 P19**, then P15: deferred by him on 2026-12-21 to 2026-12-28 — « La publication c'est pas la
  priorité, on prouvera P19 quand l'app fonctionnera correctement déjà sur le reste ».
- **K6 P19**: not a deferral of his — it cannot run before a second tracker is paired with C411.

## 4. What works, what was read, and what is carried

Read on tm-design signed in, at 390 (2026-12-23, `0bf30b1f5`; at 1440 the design host draws the same
phone screen inside a frame, so no desktop layout was read): the sign-in door, Acquisition's
three tabs with their panels, the library and its three lenses, a followed show's sheet against the
server's completeness (they agree), Trackers, Découvrir, Système, Maintenance and its journal, Réglages and
the ranking editor, Comptes with the account and role forms, Profil, the Run page, the not-found page. No
request failed during the reading. What it showed false is R-651 and R-652.

Read on the rehearsal (2026-12-22, `8e40561b2`): 1 030 media; 42 of his 44 followed shows serve their
seasons and their cards, panels and sheets agree. What was then wrong there (the card of a search whose
releases are all rejected, the search hours announced while the search is off, « 0 recherche », planners read
« inactif », year-numbered seasons counted as not held) is fixed on `develop`, and `staging` has carried it since
`e9ca9f201`: the auditor read it there on 2026-12-23 (rows 616 and 632 closed on it; the other readings are in
`BUGS.md`). The same day the preprod's screens at 390 still contradicted each other (one figure per media, inert
controls, Système against the other screens, wording): entered as R-754 to R-762, R-763 having closed into R-719.

Not like the real day, and not provable before the switchover: real torrents and their obligations on his
trackers, cross-seed, a real search and grab, the Plex check, Découvrir (no recommending provider is
configured on any environment). On dev the C411 seed floor is set to zero by his ruling of 2026-12-11, so
dev reads « Obligation terminée » long before the tracker's own rule (72 h or ratio 1) is met.

Carried, not started:

- **Admin impersonation** « se connecter en tant que »: never designed; after the switchover, with a
  design and his word (row 21).
- **Legacy torrent labels**: ruled A by him on 2026-12-08, built by K9 P6, applied on the day (step D9).
- **Retire `pipeline.lock`**: merged and proved on dev and preprod; left, the proof in production's real use.
- **The rejected releases of a search**: keep each rejected candidate with the rule that rejected it and
  offer to take one anyway (row 626); its design is his to see.
- **Synopses in English**: 152 of his library's synopses are English and 10 are empty in a French
  interface (row 621, closed on 2026-12-23 and merged into row 762).
- **Deleting an account**: an administrator cannot (no contract operation, no CLI); `product-intent.md` § 17
  rules the deletion of roles only. After the switchover, no code now (row 767).
- **The queued seasons' demand** (`features/media/queued-seasons.ts`): « En file — pipeline en cours » is
  kept in the client's cache only; it joins `served-state` (row 551).
- **Three served values still empty** (`frontend-backend-demands-v1.md` § 5): `readStaging`'s
  `acquisitionId` and `poster`, and `continueStagedMedia`'s `choice`.
- **Production's ranking overlay** still weights a tracker that no longer exists (R-652 cleans dev's and
  the preprod's): to clean with the day's checklist.

## 5. Known defects

Counts read on 2026-12-23 at 13:05Z (14:05 Paris). The dispatch record holds 773 rows, 172 of them open: 121
defect, 15 fix, 10 investigation, 9 feature, 6 behaviour-phase, 3 ops, 3 planned, 2 docs, and one each of
addition, chore and other. `BUGS.md` holds each open defect with its reporter's words and its dispatch row, in
four tables: 73 entries with no fix merged, 39 whose fix is merged or in flight and whose reading is owed, 16
that wait for a case production has not produced or for a date, 5 awaiting their reporter's confirmation (rule 6
of `BUGS.md` gives the figure against the record). What a reader of this page needs:

- File loss first: the fixes of R-645 to R-648, R-659, R-660, R-662, R-677, R-680, R-682, R-691, R-693, R-702,
  R-703, R-712, R-717 and R-722 are merged on `develop`; their readings are owed, most of them on the first
  scheduled dev pass that ingests and dispatches a real download (the auditor rules again on 2026-12-24, 09:00
  Paris, if none has). Not dispatched: R-661, R-663, R-664, R-665 and R-667. Established and not fixed: R-766
  (enforce deletes an artwork a name collision kept) and R-764 (the outbox replays refused destroying writes:
  torrent-mate#1432 in review). What the hotfix waves do for production's v0 (§ 1): wave 1 ports the indexer's never-lose rule
  (R-648) and a size-verified ingest move, wave 2 the reswitch's positive readings (rows 702 and 705) and the sort,
  enforce and process guards (R-646, R-682, R-660's library rename), wave 3 (torrent-mate#1434, open), the dispatch guards
  (R-645, R-659) and the refusal of v0's three destructive commands (`library-clean --apply`, the disk cleaner, the
  library delete), which are refused, not ported (R-662's paths). R-661 and R-664 are in no wave: the paths of
  them read on `origin/prod` stay in v0 until the switchover.
- Two writers can hold the same lock, and a live worker's lane can be freed under it (R-665).
- Episode 100 and above of a season, and a year-numbered season, cannot be filed (R-649).
- A merged fix is not a proof: the 39 entries of the « reading owed » table wait for the corrected screen or
  log to be read; of them R-741, R-754 and R-764 are not fully merged. On the rehearsal, which `staging` now
  carries, R-615's third point, R-628 and R-633 are owed; R-611 and R-615's third point are read
  in the screen lane's pull request (§ 6).
- The defects the operator reported on 2026-12-22 (« Comment un truc "En vol" peut-être non suivi ? »,
  the five captures of Acquisition and Trackers) are read corrected and wait for his confirmation.
- Open with no fix: the entries of the first table of `BUGS.md` (R-649 to R-769, R-582 and R-583 of
  `served-state`, R-212, B-154, B-319). R-681 is ruled: Transmission is removed after the switchover (the operator's answer A of 2026-12-23).

## 6. What comes next, and before the switchover

The queue the auditor ruled on 2026-12-23, in this order:

1. In flight: the third wave of v0 hotfixes into `prod` (row 746, torrent-mate#1434), and the corrections of the
   one-figure-per-media and never-held-writes pull requests (rows 754, 764).
2. The harness failure in `ladderOf` (row 768), dispatched ahead of everything that waits: it can redden
   `develop` at random and hold every deployment.
3. The never-lose groups, in this order: the scraper (661) and the index repair (663) side by side, then the library
   rescrape (664). Then the search pass's season-years resolver (769) and the reswitch pull request (729 with 721
   and 751), before the acquisition engine. Then the writer exclusion (665), carrying the staging move-back (733)
   and the family of the staging reclass (691). The acquisition engine (667) is last.
4. The rows the ruling does not place follow as slots free: the enforce pass deleting a kept artwork (766, whether
   it rides row 661 is decided at that row's brief), a film on disk with no item (749), the rule for « gone from the
   client » (705, then 708) and the episode-to-season escalation (713, then 727).
5. The screen lane (row 774), under the operator's answer A of 2026-12-23: display defects go by one agent and one
   pull request, CI green, no review round, and whatever can destroy a file keeps the complete method. Rows 716
   and 718 are out of the lane, and so is row 739: they keep the complete method.
6. The `served-state` phases from P3, with rows 704 and 643 first.

What the switchover still waits for:

1. The file-loss fixes merged and read, the five groups of step 3 included, and R-680 read or closed
   « not established » by its red test: the switchover does not carry a known file-loss path nor two writers on
   one folder.
1. The `served-state` phases the audit placed before the switchover (§ 3): his answer of 2026-12-22 makes
   the switchover wait until he sees nothing incoherent, and this lot is the remedy of that incoherence.
1. Every served answer agrees for every medium, proved against the real server on the rehearsal's data (the
   tab a card belongs to, each counter equal to its list's length, followed, held and rung the same on every
   operation that serves them): a read-only walk of the API, a phase of the `served-state` lot whose text the
   auditor reads first. The harness cannot prove it: it reads the mock only (R-684).
1. `staging` moved on 2026-12-23 (`e9ca9f201`) and follows each green `develop`; the rehearsal is read a third
   time, every page at 390 and 1440.
1. `library-relink --dry-run` was read on the rehearsal at `e9ca9f201` (2026-12-23, 12:41Z: nothing to link, row 632
   closed); step D7 of the day stays: on production's data, the dry-run, the per-show list read, then the apply.
1. His trial of the rehearsal; what he finds enters the lot in flight.
1. The v0 hotfix waves deployed and `prod` merged back into `develop` (§ 1, row 747).
1. The day: row 222's checklist, the reprise refusing while a v0 process is online (R-578).

## 7. After the switchover

- **Dead-code lot** (`.claude/orchestration/briefs/report-audit3-dead-code.md`, 1 699 lines verified with no
  source caller, in eight removals ordered safest first): the dead copy of `verify`'s checks in
  `verify/checker.py`; `indexer/repos/release_repo.py` and the unused repository functions of the indexer;
  the unused readers of the acquisition stores; `reserve_run_row` in `app/_runner_engine.py`; one interface
  module and the live exemptions nothing reads; the configuration keys no code reads, each one a line of
  Réglages that changes nothing (`web.port`, `web.host`, the tracker result caps, `hit_and_run_grace`, the
  metadata priorities but the episodes'), after each overlay is checked for them. Kept, because called: the
  second `pipeline_run` reaper (`run_reaper.py`, by `health-check`) and `cron_align.py` (at every CLI start);
  they are duplicates to merge, not dead code. Three rules are written and called by nothing, to wire or
  remove on evidence: `_is_aired`, `remint_absorbed_episodes`, `mark_done_by_hash`. The maquette's dials left
  in served code and in the contract (`scenario`, `state.fault`, `state.phase`) share the harness's fate.
- **`app/reprise/`** (the reprise tool and its scripts), after P22.
- **The harness and the mocks**: the rules that cannot fail or contradict each other (R-684) are fixed or
  removed first; no new rule and no new mock for a served operation until the
  switchover; what becomes of them is his decision after it. Its planner rule compares the drawn
  schedulers to v0's mechanism and passes on nothing (row 623).
- **The query cache** (B-154): refetch or resync after a reconnect gap or on focus, frontend only.
