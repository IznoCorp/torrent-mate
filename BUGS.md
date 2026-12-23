# Bug register

## Rules of this file

1. The dispatch record (`.claude/orchestration/dispatch.jsonl`) is the source: the tables below hold the open
   product defects of the record (class defect or fix), one sentence each. A defect the operator or a tester
   (TM Bugs) reports enters this file the same day with the reporter's own words (a TM Bugs report names its id)
   and its dispatch row. Left out: the proof batches, the machine's and the CI's own rows (a flaky test, a
   harness rule, a host script), and the ops, plugin, investigation, feature and docs rows.
2. An entry is closed by its fix and a regression test seen red before the fix; the fix repairs the cause of
   the family, no instrument is built for it.
3. Status: `open` (no fix merged) · `fixing` (an agent holds it, or its fix is merged and its proof is owed) ·
   `to confirm` (proved, awaiting the reporter). A row whose record row closes LEAVES the file the same day,
   with one exception: a defect a tester or the operator reported stays `to confirm`, its record row closed,
   until that reporter confirms it. A merged fix is not a proof: the row stays `fixing` until the corrected
   screen (or log) has been read in real use, and the table it sits in says which reading it waits for.
4. History is git: `git log -p -- BUGS.md`. The register with its 264 rows and its closed section is
   `BUGS.md@bf159e854`; the register before this rewrite is `BUGS.md@0bf30b1f5`.
5. A row reads `| ID | Defect | Reported | Status | Dispatch |`: the defect in one sentence, `Reported` names
   who found it and counts how many times a reporter had to say it (`2×`), `Dispatch` is its dispatch row
   (`to open` until one is opened). The ID is the old register id (`B-nnn`) or `R-nnn`, the record row.
6. Control figures, read at each promotion to `main`: (a) the dispatch rows cited under the three `Open`
   tables = the open defect and fix rows of the record, the rows left out under rule 1 named; (b) the rows
   still `to open`; (c) the TM Bugs reports received since the last reading, each entered here; (d) rows with a
   status other than the three of rule 3 = 0. At this writing (record read 2026-12-23, `develop` at
   `28bef5ee4`): (a) 77 = 78 open defect and fix rows less the one left out (608, a harness timing rule; R-684, a
   harness row too, is entered on the auditor's order because it is the method's blind spot, and R-711, a CI row, on the same order because no merge was tested together); R-575b
   is a second entry of row 575, R-578 carries rows 578 and 595, R-556 rows 556 and 571, R-647 rows 647 and
   658; apart, 5 entries `to confirm` whose record rows are closed; (b) 0; (c) 0
   received since 2026-11-22 (store read 2026-12-22; it keeps closed reports 30 days); (d) 0.
7. A requested evolution (`E-nnn`) stays in its table while a file of the tree cites it, and goes when none does.

## Open — no fix merged

Rows 645 to 653 come from the architecture readings of 2026-12-23 (`.claude/orchestration/briefs/report-audit3-*.md`,
each finding re-read in the code by the auditor). The first four are file loss or a tracker fault and go first;
all four are also in production's v0 code.

Rows 659 to 668 come from the readings that followed the same night, of the zones the first left unread
(`report-audit4-*.md`, `report-audit5-*.md`, `report-audit6-*.md` of the same folder, archived in the review
archive under `audits/2026-12-22-torrentmate/`). Each sentence below states only what an auditor probed in the
code; the row's other findings are a reader's word, which the row's worker establishes by a red test first. Rows
659 to 664 are file loss or a false index and go right after rows 645 to 648, in this order: 659, 660, 661, 662,
663, 664, then 665. Read on `origin/prod` at `4b475deed`, so in production's v0 code too: of R-660 the dedup
merge (`process/dedup.py:111`), the sample-folder removal (`process/extract.py:257-271`) and the re-clean's rename
on the disks (`process/reclean.py:26`); of R-661 its first four paths (`scraper/movie_service.py:509`,
`scraper/rename_service.py:25-73` and `:244-288`, `scraper/existing_validator.py:128-181`); of R-662 the orphans
judgment (`maintenance/disk_cleaner.py:55-59`, `:406-479`); R-664 (`maintenance/rescraper.py:824`).
The other paths of these rows, and R-659, R-663 and R-665, are not yet checked on production.

The defect rows 670 to 684 come from the readings that followed (`report-audit8-*.md`, `report-audit9-*.md`,
`report-audit10-*.md` of the same folder, and the auditor's own readings of 2026-12-23). Before the switchover:
R-677 and R-682 (file loss), and R-680 (a possible file loss, established by its red test first); R-673 has its
pull request open. The others keep the place their dispatch row gives: R-670, R-672 and R-678 after R-667, R-671
after R-665, R-676 after R-673, R-679 after R-653, R-681 on the operator's word, R-684 after the switchover. A
sentence states a probed fact only where it says « probed »; the rest is a reader's or a worker's word, to be
established by a red test.

The rulings of the night that change behaviour, each on its row: a staged medium is never replaced on a name
collision (R-646); a disk that cannot be read makes the item wait, never filed as new (R-659); something kept
aside holds its show (R-677); a deletion whose obligation cannot be read refuses, a video's size decides
nothing, and the intent line is written before the act (R-662); the staging clean-up never renames a library
folder (R-660).

| ID | Defect | Reported | Status | Dispatch |
| -- | ------ | -------- | ------ | -------- |
| R-646 | The sorter replaces a staged film folder on a title match, with no id and no journal; enforce renames over or deletes a staged file on a name collision without comparing; the tunnels' staged move removes a target it did not create; an ingest copy check reads two unreadable trees as equal (T-9). Ruling: a name collision is refused and reported, never renamed over; the sorter replaces only on proven equal ids, the old folder parked. | audit | `fixing` — in torrent-mate#1403 | row 646 |
| R-649 | Episode file names are read by a dozen separate patterns: verify refuses `S01E100` and `S2024E05`, so episode 100 and above of a season and year-numbered seasons cannot be filed; dispatch and the index count a file's episodes differently. | audit | `open` | row 649 |
| R-650 | A trailer download writes its intermediates in the media folder: a failed one leaves a second video that blocks the film's filing, or deletes a trailer already there; the purge takes an unreadable folder for a medium that is gone. | audit | `open` | row 650 |
| R-651 | Screens that say what is not: a library whose read failed is drawn empty, « 0 affichés sur 0 »; the quality screen's « Enregistrer » sends nothing and says « Profil enregistré »; Système says « Détection des nouveautés : jamais lancée » under the detection's own last pass; « Comptes » offers a role's rights the server refuses; Profil offers two notification switches nothing sends. | audit | `open` | row 651 |
| R-652 | The ranking's tracker weights list a tracker that no longer exists and none of the three others configured; the Maintenance journal writes two lines for one deletion; the design host's « Avancement des lots » page shows the lots as of October under « Adresse introuvable ». | audit | `open` | row 652 |
| R-653 | The command-line password reset keeps the account's sessions open; the right to see « À traiter » is applied by the interface alone, the server still serves the cards; the rights readings add RT-1 to RT-9 (`report-audit8-rights-perimeter.md`; probed: a requester account reads every requester's decisions with their staging paths, a delegated manager can narrow a role's rights it does not hold, the password door counts failures per address only) and HR-6, HR-14, TC-20 (a passkey in an announce path can reach the log). | audit | `open` | row 653 |
| R-659 | Dispatch reads a disk that is unmounted, or whose root cannot be listed, as holding nothing: a show that lives on it is filed a second time on the disk with the most free space; the put-back of episodes set aside removes the aside folder after a listing that skips what it cannot read, with no journal line. Ruling: a disk that cannot be read makes the item wait with a reason, never filed as new. | audit | `fixing` — in torrent-mate#1401 | row 659 |
| R-660 | The staging clean-up can lose a download (`product-intent.md` § 7): the dedup merges two different films on a title likeness (« Harry Potter and the Deathly Hallows Part 1 (2010) » and « Part 2 (2011) » score 95.9 for a threshold of 90) and the scraper then deletes « the other video »; the sample removal deletes a whole medium staged under the name « Proof », « Sample » or « Samples », and an episode whose own title holds « sample »; the re-clean takes real titles for release debris and renames the staged folder and the library folder of the same name, with no journal line nor index update (four of the library's 1 034 folders would be renamed). Ruling: the staging clean-up never renames a library folder (the auditor's ruling: « one writer for the library, dispatch »); dedup merges only on proven ids. | audit | `fixing` — an agent holds it | row 660 |
| R-661 | The scraper can lose files (`product-intent.md` § 7): every write of a film deletes all the root videos but the newest with no id read (three two-part stand-up shows of the library would lose a part; « Corriger » on a filed medium reaches it); a folder is merged into another on its canonical name alone, the target deleted before the move; a filed episode is deleted because a root file carries the same `SxxExx`, a multi-episode file going for one episode; any non-season subfolder with no video is deleted with its content (73 such subfolders in the library); a file of a season the provider does not list is filed as the same-numbered episode of the last known season; « Corriger » on a filed medium checks neither the mount nor the folder. | audit | `open` | row 661 |
| R-662 | « Nettoyer la médiathèque › orphelins » judges « no real video » any film whose file name holds « extra », « trailer », « teaser » or « sample », or weighs under 50 MB, and deletes its folder (no title of the library is exposed today); a deletion names a medium by a TMDB number without its kind and prefers the film, so a show with no TVDB id whose number meets a film's deletes the film; a video whose size cannot be read makes its folder an orphan (T-4); a deletion whose obligation lookup fails is allowed (fail-open); a folder already gone from a mounted disk fails the deletion and keeps its rows (HR-7); a deletion that fails midway returns FAILED before any journal line (IX-1, probed, before the switchover). Rulings: an unreadable obligation refuses, reported as an error; a video's size decides nothing, a marker counts only as the whole name or its last word; the intent line is written before the act and a journal that does not answer deletes nothing. | audit | `fixing` — an agent holds it | row 662 |
| R-663 | The index repair trusts the index's own « mounted » column: `library-reconcile --enqueue-repairs` queues every path of a disk that is physically absent, and the repair, also run after each dispatch, deletes those rows without checking again; an index row whose path's existence test answers false on an error is re-pointed to the copy, and a folder whose `stat` answers « not found » on a ghost inode has its whole subtree dropped from the index; the outbox's `move` operation applies nothing and is recorded done. | audit | `open` | row 663 |
| R-664 | A library show's rescrape ignores the « no invented name » setting: a special `S00E06` can be renamed `S03E06` with another episode's title, an episode the provider lacks becomes « Episode 14 », and its NFO and thumbnail are deleted. | audit | `open` | row 664 |
| R-665 | « A writer excludes every other » has holes: a second claimant reads the lock file the first has just created, still empty, as corrupt and deletes it, so both hold the same tunnel or medium lock; a live worker silent for 90 s is settled « interrupted » without being killed and its lane is freed; a stale lease is taken on its age alone, its holder alive or not; a pid-file lock is judged held by the process number alone. | audit | `open` | row 665 |
| R-666 | Prototype remnants and silent acts in the served interface: « Ajouter » on a list setting writes the text « valeur 3 » into the configuration file; the add screen's recent searches are three constants; a torrent removal with its files, confirmed offline, is kept and run when the network returns, unsaid; a refused pause, resume or watch switch says nothing; an unreachable server answers « Identifiants invalides » at sign-in. | audit | `open` | row 666 |
| R-667 | Acquisition engine: `mark_grabbed` writes with no state guard, so an episode absorbed by a season ask during its grab is downloaded twice; a partial tracker outage is read only when the result list is empty, so one result elsewhere concludes « nothing » or « the chosen release is gone »; an unreadable library reads « nothing held » in detection and every held episode of a followed show is asked again; a stall mark keeps ageing while the torrent client is unreachable, so a download is switched on an outage (F-A2, `acquire/_reswitch.py`). | audit | `open` | row 667 |
| R-668 | A category rule whose pattern is invalid or empty is accepted on save (a reader's word, not probed by an auditor). | audit | `open` | row 668 |
| R-670 | The ranking, the filters and the dedup read a release title with three different tables: quality tokens such as `UHD`, `H.265`, `WEBDL` or a bare `WEB` match no weight (`api/tracker/_quality.py`, `_ranking.py`; cited against `config.example/ranking.json5`), so releases are ranked and filtered on a part of their title (RK-1 to RK-22, `report-audit8-ranking-dedup-query.md`). After R-667, not a file loss. | audit | `open` | row 670 |
| R-671 | Tests that cannot fail or never run: the exact reproduction of a production loss (`tests/scraper/test_rename_service.py:70`) and seven other macOS-only regression tests run on no CI job (all on Ubuntu); a non-strict xfail over an empty violations set can never go red (T-2, T-3 probed; T-5 to T-12, `report-audit8-test-suite.md`). | audit | `open` | row 671 |
| R-672 | Cross-seed and publication: a tracker switched off with « stop running » removes every running cross-seed entry and releases its obligation without reading whether a seed is owed (CS-1, TC-5 probed; CS-2 to CS-10, TC-4, TC-12, `report-audit8-cross-seed-publication.md`). | audit | `open` | row 672 |
| R-673 | A library disk that is not mounted was told to no one: the full-disk check reads it as nothing and the health check said nothing (J-9). | audit | `fixing` — in torrent-mate#1402 | row 673 |
| R-676 | Jobs answer success with everything failed: the catalogue refresh, and the suggestions, where one seed replaces the deck and an unreadable index reads as an empty library (J-12, `report-audit8-jobs-lane.md`). | audit | `open` | row 676 |
| R-677 | Episodes kept aside by dispatch are not respected by the next pass: a show whose aside is not empty is merged over it instead of waiting with a reason. Ruling: something kept aside, or a film parked and left, holds its show and is told on the run and on the staging screen. Before the switchover. | audit | `open` — after torrent-mate#1401 | row 677 |
| R-678 | Tracker answers read wrong: a tracker held off is neither queried nor counted as an error, so the pass concludes « no candidates » and burns an attempt (TC-13 to TC-16, TC-19, `report-audit9-torrent-client-trackers.md`, a reader's word). After R-667 unless a red test shows a loss. | audit | `open` | row 678 |
| R-679 | HTTP edges: an empty body on a maintenance run asks the real run, not the preview (`models/maintenance_runs.py:71`, HR-12 probed; HR-1, HR-4, HR-5, HR-8 to HR-13, P-1 to P-5, `report-audit9-http-route-bodies.md`). The destructive runs stay guarded. | audit | `open` | row 679 |
| R-680 | Ingest: a cross-volume move that fails midway leaves a partial destination that the next run takes as already ingested (a worker's word, to be established by a red test first). Before the switchover. | audit | `open` — after torrent-mate#1403 | row 680 |
| R-681 | The Transmission client does not hold the torrent client contract (TC-6 to TC-11, `report-audit9-torrent-client-trackers.md`, a reader's word). Keep it or remove it is the operator's word, asked. | audit | `open` — waits on the operator | row 681 |
| R-682 | The structure check deletes on a name or a failed read (`enforce/structure_validator.py`): an extra NFO that cannot be read is deleted as residual, losing a manual identification; a file whose name holds an artwork marker anywhere (« Film-landscape.mkv ») is deleted as duplicate artwork whatever its extension; a season poster is deleted when its season folder is named « Season NN » rather than « Saison NN », and a « seasonNN-… » file of any extension when no such folder exists. Before the switchover. | audit | `open` — after torrent-mate#1403 | row 682 |
| R-684 | The harness, the interface's quality control, cannot see two screens disagreeing about one real medium: its 296 rules read the mock build only, never the real v1 server, and a backend pull request runs none of them; some rules only print, some waits return at their ceiling unread, some rules duplicate or contradict each other, and two cite rule files that do not exist (HX-8 to HX-14, HX-17, HX-20 to HX-24, `report-audit10-harness-rules.md`; HX-10, HX-13, HX-24 probed). After the switchover; before it, the served-state lot proves the agreement against the real server. | audit | `open` | row 684 |
| R-711 | Every merge into `develop` cancelled the `develop` CI run of the merge before it: both workflows grouped a push by its ref and cancelled in progress, so from 2026-12-23 04:29 Paris (run 51238085892) seven merges were never tested together, and a pull request merges without being up to date. Fixed by a push group per commit, never cancelled; until one `develop` run completes on the last head, nothing more merges. | audit | `open` | row 711 |
| R-582 | « Épisodes diffusés » has two derivations, the follow's `aired_episode` through completeness and the library's `catalogue_episode` through `read_seasons`, against `product-intent.md` § 13: on the operator's real data every followed show read zero season until #1383 made completeness fall back to the catalogue. One source is owed; it belongs to the `served-state` lot. | audit | `open` | row 582 |
| R-583 | `RescrapeAccepted.queued` is true on every fresh ask (`app/supervisor/service.py`), contradicting the contract's « waiting on the pipeline »; the re-scrape toast says « en file — pipeline en cours » when nothing runs. | review | `open` | row 583 |
| R-370 | Torrent panel: an adopted pair's line says « injecté le … » although nothing injected it. | review | `open` | row 370 |
| R-212 | A stored push token older than 7 days is PATCHed by `getToken`; on an FCM error the SDK keeps the dead token and « Activer » fails forever (conditional on FCM's answer, unmeasured: it needs a real device holding a token FCM deleted). | review | `open` | row 212 |
| R-575b | An empty `Trailers` folder left in staging before #1356, or by a download killed mid-way, still blocks a dispatch on « blocked no_empty_dirs »; the pipeline's verify step and the tunnels' dispatch rung are read-only and the product does not say the way out (the standalone `personalscraper verify`). | audit | `open` | row 575 |
| B-154 | `staleTime: Infinity` with no focus or reconnect refetch (`lib/query-client.ts`): a query that misses its invalidation stays stale until the page is reloaded. After the switchover. | audit | `open` | row 554 |
| B-319 | `fanout.py` holds the invalidation map against itself: a key dropped from the declaration is invisible to it. Rebuilding the key-coverage reading is the operator's call, put to him after K9 P21. | 1× | `open` | row 559 |

## Open — fix merged or in flight, a reading owed

The reading is a screen (tm-design signed in, or the rehearsal on the preprod) or a log; each row says which.

| ID | Defect | Reported | Status | Dispatch |
| -- | ------ | -------- | ------ | -------- |
| R-576 | The media sheet's title sits over the poster art's own text, « le texte imprimé dans l'image passe sous le titre » (operator, The Cosby Mysteries). His choice B, a scrim behind the title alone (#1359), is merged; on Silo's sheet it veils the lower third of the art's letters only. | operator | `fixing` — waits on his answer (keep, stronger, remove) | row 576 |
| R-611 | Follow panel after the row 605 reading: seasons the server serves « non vérifié » were painted « En attente de torrent » with a two-state legend, and one show read two different « prochaine recherche » on its Suivis and En cours cards. | audit | `fixing` — merged #1382; point 3 read; points 1 and 2 owed on a show served unverified with the schedule on | row 611 |
| R-615 | Suivis announced search hours while the search is switched off, every follow read « 0 recherche », and « Résoudre → » on a blocked acquisition with no staged folder opened the identification screen. | audit | `fixing` — merged #1386; two points read on tm-design, three owed on the rehearsal once the preprod carries it | row 615 |
| R-616 | A search whose releases are all rejected by the quality profile (LOLA) read « attrape · 3 sur 8 »: the ladder must stand on « cherché » and name the cause. | audit | `fixing` — merged #1386; owed on the rehearsal (LOLA) once the preprod carries it | row 616 |
| R-632 | Files of a show whose seasons are years (`S1934E06`) never bound to episodes: Incomplets read « Looney Tunes 0/1076 », « Disney Animated Shorts 0/789 », « Tom and Jerry 0/161 » for shows the library holds. | audit | `fixing` — merged #1390; owed: `library-relink --dry-run` on the rehearsal, its per-show list read, then the apply | row 632 |
| R-633 | A follow with no catalogue and concluded searches says nothing of them (Unknown Serial Killers of America: 18 asks, « Non vérifié »): card and panel add a served count per outcome. | audit | `fixing` — merged #1392; not exercisable on dev (its four follows hold a catalogue): owed on the rehearsal once the preprod carries it | row 633 |
| R-628 | A count printed over a zero or unknown total, « 5/0 épisodes », « 5/? », at five places. | audit | `fixing` — merged #1392; read on tm-design for known totals (row 644); the unknown-total case owed on the rehearsal once the preprod carries it | row 628 |
| R-636 | A held medium's poster had two sources (tile and sheet) and no cache validator. | audit | `fixing` — merged #1394; reading owed on tm-design | row 636 |
| R-645 | Dispatch can lose library files (`product-intent.md` § 7): the crash sweep deletes a `.merge_backup` that holds the only copy of a library episode; the identity guard lets a replace through when the library folder has no id or its NFO cannot be read; the merge purge takes a multi-episode library file for its first episode alone; the destruction journal is written after the destruction. | audit | `fixing` — merged #1397; reading owed: a dispatch on dev, journal pairs and refusals read | row 645 |
| R-647 | Ingest moves a completed torrent's files, and removes it, when it does not know whether a seed is owed (a paused torrent with no readable obligation: a hit-and-run); the reswitch deletes a download and its files on one « stalled » reading timed from the grab, with no journal line; with the download root unmounted or full every download in flight reads « broken » and is deleted, its release marked tried. | audit | `fixing` — merged #1399; reading owed on tm-design | rows 647, 658 |
| R-648 | One I/O error during a library scan marks the disk unmounted in the index and nothing ever mounts it again: the disk is no longer scanned, what is filed on it never reads as held, deletions on it are refused; a disk whose walk aborted takes a strike on every file; a failed index event is never retried nor shown. | audit | `fixing` — merged #1398; reading owed: a scan on dev after a walk error | row 648 |
| R-641 | The media sheet draws its poster as a plain image, not the tiles' poster component with its fallback. | audit | `fixing` — merged #1395; reading owed on tm-design at 390 | row 641 |
| R-609 | Eleven engine refusals reach the Run page in English with no error code. | audit | `fixing` — merged #1388; owed on a refused rung recorded after the merge | row 609 |
| R-607 | The Run page shows the English engine error « the NFO of … names no id » with a null error code. | audit | `fixing` — merged #1380; owed on a Plex check refused for an NFO naming no id | row 607 |
| R-597 | A tunnel blocked by a step error at the Plex rung says « seule une relance ou un abandon la débloque » but « Résoudre → » opened the identification screen. | audit | `fixing` — merged #1368; owed on a tunnel blocked by `step_error` at the Plex rung | row 597 |
| R-573 | The manual identification toast said « identifié … le scrape reprend » while the server applied nothing: a false confirmation. | audit | `fixing` — merged #1358; owed on tm-design: a folder identified by hand, its decision settled with the id, the scrape not asking again | row 573 |
| R-574 | A followed film's Suivis panel asked `/media/tmdb/<id>/seasons` six times, each a 404, and the disabled « ✓ Ajouté » kept the pointer cursor. | audit | `fixing` — merged #1353; owed on tm-design | row 574 |
| R-575 | A failed trailer download left an empty `Trailers` folder that blocked the dispatch, and a pipeline run asked while a staged folder sat blocked at verify did nothing and said nothing. | audit | `fixing` — merged #1356; owed in dev's real use, not provoked | row 575 |
| R-581 | A show filed after the daily catalogue refresh read « Épisodes diffusés : inconnu », « 8/? » for up to 24 h. | audit | `fixing` — merged #1357; owed on tm-design: a show never seen before, its aired total on its sheet at once | row 581 |
| R-478 | Media sheet: for 8–15 s after a season is filed its count still reads 0/6 and « Récupérer la saison N » is offered for episodes already on disk. | audit | `fixing` — merged #1287; owed: a season filed on dev | row 478 |
| R-544 | The dev web process kept writing to the rotated log file after midnight. | audit | `fixing` — merged #1340; owed: the log files after a midnight | row 544 |
| R-553 | The v1 deploy ended green when an app its ecosystem file declares was not online from the clone. | audit | `fixing` — merged #1349; green leg seen on the preprod, red leg not exercised | row 553 |
| R-407 | A batch run whose dispatch rsync was killed by a supervisor restart was adopted and settled `success`. | audit | `fixing` — merged #1225; owed: an interrupted dispatch on dev | row 407 |
| R-408 | The dev host restarted the supervisor on every `develop` merge, even mid-dispatch, and a large partial copy restarted from zero. | audit | `fixing` — merged #1235; owed: a merge during a dispatch on dev | row 408 |
| R-459 | v1 sign-out swallowed a failed logout request and never deleted the push token: a signed-out iPhone kept its session and push subscription. | audit | `fixing` — merged #1259; owed on a real device | row 459 |

## Open — fix merged, waits for its case in production or on a date

Nothing here can be read before the case occurs; none of them blocks the switchover.

| ID | Defect | Reported | Status | Dispatch |
| -- | ------ | -------- | ------ | -------- |
| R-578 | The K9 reprise copied v0's live stores with nothing ensuring v0 is stopped. It now refuses while a v0 process is online in PM2 (#1355) and lets a sandbox read a snapshot while v0 runs (#1367). | audit | `fixing` — owed: the refusal on the real day (K9 P21) | rows 578, 595 |
| R-556 | The harness scratch folders per checkout on the scratch volume were never removed, « TMScratch n'est pas nettoyé régulièrement, c'est un défaut à corrigé. On doit néttoyé, ça fait parti de tes directive. » (operator, 2026-12-22). | operator | `fixing` — merged #1350 and #1352; owed 2026-12-29: one folder per live checkout plus the served copy | rows 556, 571 |
| R-519 | A tracker moderation asked for the media info and the poster in a publication's presentation. | audit | `fixing` — merged #1322; owed with the publication proof (K7 P19, deferred to 2026-12-28) | row 519 |
| R-512 | Prod acquisition was invisible: a followed episode deferred for hours on `insufficient_space` raised no alert, and an `all_filtered` search named neither its raw hits nor the emptying filter. | audit | `fixing` — merged in prod #1320; owed: the first deferred-for-space alert | row 512 |
| R-513 | Prod scrape: TVDB-canonical scrapes never validated the TMDB id they wrote into the NFO. | audit | `fixing` — merged in prod #1318; owed: the next TVDB-canonical show scrape | row 513 |
| R-434 | Plex matched a film to the wrong one although its folder holds a `.plexmatch` and an NFO, and nothing caught the mismatch after dispatch. | audit | `fixing` — merged #1245; ten dispatches read aligned, the mismatch path not exercised | row 434 |
| R-444 | The grab pass's reswitch classified a torrent added seconds earlier as stalled-dead and deleted it with its files. | audit | `fixing` — merged in prod; no stalled torrent met since | row 444 |
| R-452 | Reswitch had no minimum-age grace before the early dead-swarm exit: a fresh upload whose tracker answers `complete=0` was deleted. | review | `fixing` — merged in prod #1256; not exercised | row 452 |
| R-445 | Acquire filters and query: a release outside the season's air years taken as the season; title identity rejecting case and apostrophe variants; the search query keeping the apostrophe. | audit | `fixing` — merged in prod; the identity half read, the year window not exercised | row 445 |
| R-454 | Acquire identity guard: a spin-off matched its parent show. | review | `fixing` — merged in prod; no spin-off candidate met since | row 454 |
| R-448 | Library rescrape deleted the episode NFO it had just written on accented titles (NFD against NFC), and a refresh kept moved files on their old episode. | audit | `fixing` — merged in prod; no rescrape run since | row 448 |
| R-451 | Sort ignored a grab's provenance kind: a movie grab whose file name has no movie marker went to the TV folder. | audit | `fixing` — merged in prod; no such grab since | row 451 |
| R-463 | Scrape trusted TMDB's external `tvdb_id` without checking TVDB still serves it, and wrote a dead id into the NFO. | audit | `fixing` — merged in prod #1272; no TMDB-canonical show scrape since | row 463 |
| R-360 | Cross-seed: an adopted entry is not said as such by the contract and the cut's words; the engine's switch and a removed tracker are read during a pass. | review | `fixing` — merged #1186; observable only with real cross-seed pairs, after the switchover | row 360 |
| R-439 | Cross-seed panel: a draft found after a worker kill has no recorded draft id, « Supprimer le brouillon » is offered and refused. | review | `fixing` — merged #1261; observable only after the switchover | row 439 |

## To confirm — the reporter's word is owed

| ID | Defect | Reported | Status | Dispatch |
| -- | ------ | -------- | ------ | -------- |
| R-625 | « ici j'avais un bouton suivre, ça n'avais pas de sens ? Si ? Comment un truc "En vol" peut-être non suivi ? » (operator, 2026-12-22): a season already filed, still seeding, read « En vol », and a removed follow read « suivi par » its owner. Read corrected on tm-design 2026-12-23 at 390: the filed season is off « En cours », the removed follow reads « suivi retiré ». | operator | `to confirm` | rows 625, 627 (closed) |
| R-584 | « Est-ce que ces écrans te semble logique ? » (operator, 2026-12-22, five captures of Acquisition and Trackers on the preprod): a rung merely next read « attrape · 3 sur 8 », « En vol » held a search that found nothing, « Non vérifié » beside « 7 recherches » on one card. Read corrected on the preprod 2026-12-22 (rows 585–587). | operator | `to confirm` | rows 584–587 (closed) |
| B-682 | The « En pause » fold's cards touch each other, « les cards n'ont pas la même séparation que sur le reste elle se colle » (operator, 2026-10-02). Read on tm-design 2026-12-22: 8 px between cards at 390 and 1440. | operator | `to confirm` | row 568 (closed) |
| B-676 | « Supprimer, garder le suivi » does not keep the follow, « il me propose malgré mon choix de suivre la série à nouveau » (TM Bugs 20261002-115213-16). Pressed on tm-design 2026-12-22: files gone, follow kept and paused. | tester | `to confirm` | row 567 (closed) |
| B-689 | « Supprimer et arrêter le suivi » stops nothing, « il me confirme que le suivi est arrêté » (TM Bugs 20261002-193245-49). Pressed on tm-design 2026-12-22: files gone, follow removed. | tester | `to confirm` | row 569 (closed) |

## Requested evolutions

| ID | Evolution | His words | State |
| --- | --- | --- | --- |
| E-001 | Médiathèque sort inversion (2026-08-15) | every sort type must be reversible — A→Z and Z→A each way | drawn, `harness/library_sort.py` (R78) |
| E-002 | The menu closes on a leftward swipe from its right edge (2026-08-28) | dictated as a hand-drawn mark on a screenshot | confirmed by the operator on a device 2026-08-29 — `harness/gestures.py` (R98) |
| E-003 | The sheet closes on a downward swipe from a widened top edge (2026-08-28) | same mark: four times the 22 px grab band | confirmed by the operator on a device 2026-08-29 — `harness/gestures.py` (R98) |
| E-004 | The 240 ms dead delay on `data-next` (« Passer à la suivante ») (2026-08-16) | flagged to the operator: he may want it dropped | open |
