# Bug register

## Rules of this file

1. The dispatch record (`.claude/orchestration/dispatch.jsonl`) is the source: this table holds the open
   product defects of the record (class defect or fix), one sentence each. A defect the operator or a tester
   (TM Bugs) reports enters it the same day with the reporter's own words (a TM Bugs report names its id) and
   its dispatch row. The whole table is re-read against `dispatch-record.sh summary --open` at each promotion to
   `main`, the moment `IMPLEMENTATION.md` is rewritten. A row leaves when its record row closes. Left out of the
   record's count: the proof batches, the machine's own rows (a full disk, a log rotation on the host), and the
   ops, plugin, investigation and docs rows.
2. An entry is closed by its fix and a regression test seen red before the fix; the fix repairs the cause of the family, no instrument is built for it.
3. Status: `open` (no fix merged) · `fixing` (an agent holds it, or its fix is merged and its real-use proof is owed) · `to confirm` (proved, awaiting the reporter). A row whose fix is merged and confirmed, or that needs no confirmation, LEAVES the file the same day: there is no `fixed` and no `closed` status here.
4. History: a closed entry's full text is in git — cite `BUGS.md@bf159e854` (the register as it stood with its 264 rows and its closed section; `BUGS-CLOSED.md@bf159e854` for the first closures).
5. A row reads `| ID | Defect | Reported | Status | Dispatch |`: the defect in one sentence, `Reported` counts how many times the reporter had to say it (`2×`) or names who found it, `Dispatch` is its dispatch row (`to open` until one is opened). The ID is the old register id (`B-nnn`) or `R-nnn`, the record row, for a defect the record found.
6. Control figures, read at each promotion to `main` and stated apart: (a) the rows under `Open` that carry a
   dispatch row = the open product defect rows of the record, the exclusions of rule 1 named in the promotion's
   note (row 550, the machine's disk, at this writing); (b) the rows still `to open`, each waiting for its
   dispatch row; (c) the TM Bugs reports received since a date, each a row entered here the same day or a report
   already confirmed and gone under rule 3, listed in that note; (d) rows with a status other than the three above
   = 0. Figures at 2026-12-22: (a) 30 = 30 (row 550 left out), (b) 13, (c) none since 2026-10-07 in the store, (d) 0.
7. A requested evolution (`E-nnn`) stays in its table while a file of the tree cites it, and goes when none does.

## Open

| ID | Defect | Reported | Status | Dispatch |
| -- | ------ | -------- | ------ | -------- |
| B-032 | The harness's data-scenario dial selects the wrong one (tooling). | review | `to confirm` | to open |
| B-154 | `staleTime: Infinity` with no focus or reconnect refetch (`lib/query-client.ts:56-68`): a query that misses its invalidation stays stale until the page is reloaded. | audit | `open` | row 554 |
| B-319 | `fanout.py` holds the invalidation map against itself: a key dropped from the declaration is invisible to it, and the key-coverage reading the rule pointed to was retired with #654. STOP: rebuilding it is the operator's call. | 1× | `open` | to open |
| B-324 | The backend's own mirror of the PM2 crons named three of the seven the machine runs and nothing read it against `pm2 jlist`; the v1 scheduler's catalogue now holds 12 jobs (`conf/models/schedules.py` `JobId`), but no guard reads it against the machine. | backend brief | `open` | to open |
| B-329 | The generated contract did not declare the `409` a route raises. It declares `409` on 115 of 120 operations; that every route raising it declares it is not shown. | backend brief | `open` | to open |
| B-339 | A disabled panel action drawn like an enabled one (« ✓ Ajouté » on the add screen's panel is `disabled` and full yellow, « nothing happens »). The variant now dims it (`disabled:opacity-50`); the add act itself was not replayed on dev. | operator 1× | `fixing` — merged, proof owed | to open |
| B-345 | The seeded data does not show every state a surface can take (« à prendre » for « Récupérer maintenant »), the operator's ruling being that the test data always hold enough simulated states to exercise every case by hand: the library half is satisfied and guarded, the other surfaces' share stays open. | 1× | `open` | to open |
| B-476 | A show is followed under a title no sheet carries and its follow totals are not its seasons' sums (one show, three answers); the seeds copy the backend's title-keyed identity, the repair is the backend's keying by provider id. | review | `open` | to open |
| B-477 | Followed shows read « à jour » while their sheets answer `owned: false`, the holdings keyed under titles the sheet's identity does not name; same repair as B-476. | review | `open` | to open |
| B-674 | The caret of a search field sits below the field on iPhone, « le petit curseur bleu dans la zone de recherche est plus bas que la zone de recherche » (TM Bugs 20261002-100835-9). Fixed by `app/viewport-offset.ts`; no engine reproduces the device's offset. | tester | `fixing` — merged, proof owed on the reporter's device | to open |
| B-676 | « Supprimer, garder le suivi » does not keep the follow, « il me propose malgré mon choix de suivre la série à nouveau » (TM Bugs 20261002-115213-16). Fixed by one `followedAs` reading; the dialog reads right on dev, its two confirmations were not pressed. | tester | `fixing` — merged, proof owed | to open |
| B-682 | The « En pause » fold's cards touch each other, « les cards n'ont pas la même séparation que sur le reste elle se colle » (operator, 2026-10-02). Fixed by `foldedCards`; dev holds no paused follow to read it on. | operator | `fixing` — merged, proof owed | to open |
| B-689 | « Supprimer et arrêter le suivi » stops nothing, « il me confirme que le suivi est arrêté » (TM Bugs 20261002-193245-49). Fixed by a `stopFollow` door; its confirmation was not pressed on dev. | tester | `fixing` — merged, proof owed | to open |
| B-694 | The « + » search no longer capitalises its first letter, « la première lettre en majuscule aussi et ça c'est dommage » (TM Bugs 20261003-133923-78). The three title fields ask `autocapitalize=sentences`, read on WebKit with the iPhone SE profile; the keyboard itself is the reporter's to confirm. | tester | `to confirm` | to open |
| R-212 | A stored push token older than 7 days is PATCHed by `getToken`; on an FCM error the SDK keeps the dead token and « Activer » fails forever (conditional on FCM's answer, unmeasured). | review | `open` | row 212 |
| R-360 | Cross-seed: an adopted entry is not said as such by the contract and the cut's words; the engine's switch and a removed tracker are read during a pass. | review | `fixing` — merged #1186, proof owed on prod after the switchover | row 360 |
| R-370 | Torrent panel: an adopted pair's line says « injecté le … » although nothing injected it. | review | `open` | row 370 |
| R-407 | A batch run whose dispatch rsync was killed by a supervisor restart is adopted and settled `success`; Système then says « réussi · rien de nouveau ». | audit | `fixing` — merged #1225, proof owed | row 407 |
| R-408 | The dev design host restarts the supervisor on every develop merge, even mid-dispatch, and a large partial copy restarts from zero. | audit | `fixing` — merged #1235, proof owed | row 408 |
| R-434 | Plex matched a film to the wrong one although its folder holds a `.plexmatch` and an NFO, and nothing caught the guid mismatch after dispatch. | audit | `fixing` — merged #1245, proof owed (mismatch path not yet exercised) | row 434 |
| R-439 | Cross-seed panel: a draft found after a worker kill has no recorded draft id, « Supprimer le brouillon » is offered and refused with `cross_seed.no_draft`. | review | `fixing` — merged #1261, proof owed on prod after the switchover | row 439 |
| R-444 | The grab pass's reswitch classifies a torrent added seconds earlier as stalled-dead and deletes it with its files. | audit | `fixing` — merged in prod, proof owed | row 444 |
| R-445 | Acquire filters and query: a release outside the season's air years is taken as the season; title identity rejects case and apostrophe variants; the search query keeps the apostrophe. | audit | `fixing` — merged in prod, proof owed (identity half proved) | row 445 |
| R-448 | Library rescrape deletes the episode NFO it just wrote on accented titles (NFD against NFC), and a refresh keeps moved files on their old episode. | audit | `fixing` — merged in prod, proof owed | row 448 |
| R-451 | Sort ignores a grab's provenance kind: a movie grab whose file name has no movie marker is sorted into the TV folder. | audit | `fixing` — merged in prod, proof owed | row 451 |
| R-452 | Reswitch has no minimum-age grace before the early dead-swarm exit: a fresh upload whose tracker answers `complete=0` is deleted. | review | `fixing` — merged in prod, proof owed | row 452 |
| R-454 | Acquire identity guard: a spin-off matches its parent show (`acquire/_filters.py:801`). | review | `fixing` — merged in prod, proof owed | row 454 |
| R-459 | v1 sign-out swallows a failed logout request, shows the sign-in page and never deletes the push token: a signed-out iPhone kept its session and push subscription. | audit | `fixing` — merged #1259, proof owed on a real device | row 459 |
| R-463 | Scrape trusts TMDB's external `tvdb_id` without checking TVDB still serves it, and writes a dead id into the NFO. | audit | `fixing` — merged #1272 in prod, proof owed | row 463 |
| R-466 | A follow whose episodes are all future must read « Annoncé » with the first episode's date (operator ruling 2026-12-13): contract, server state and the card's words. | operator | `fixing` — merged #1269, proof owed | row 466 |
| R-478 | Media sheet: for 8–15 s after a season is filed its count still reads 0/6 and « Récupérer la saison N » is offered for episodes already on disk. | audit | `fixing` — merged #1287, proof owed | row 478 |
| R-512 | Prod acquisition is invisible: a followed episode deferred hours on `insufficient_space` raised no alert, and an `all_filtered` search names neither its raw hits nor the emptying filter. | audit | `fixing` — merged in prod #1320, proof owed (the watcher process kept the old code) | row 512 |
| R-513 | Prod scrape: TVDB-canonical scrapes never call `TMDBClient.validate_id`, yet the NFO keeps a TMDB uniqueid. | audit | `fixing` — merged in prod #1318, proof owed | row 513 |
| R-519 | A tracker moderation asked for the media info and the poster in a publication's presentation; the poster is fixed in the code. | audit | `fixing` — merged #1322, proof owed with the publication proof (deferred to 2026-12-28) | row 519 |
| R-528 | A TV dispatch that merges a season into the show folder marks every unmet seed obligation under that show breached. | audit | `fixing` — merged #1330, proof owed | row 528 |
| R-534 | The sheet's identification is an earlier copy's scrape decision, and a re-scrape's index write waits for the next pipeline run. | audit | `fixing` — merged #1332, proof owed | row 534 |
| R-543 | A sheet leaving after a confirmed film deletion refetches `/media/tmdb/<id>/files` and gets a 404 with a console error (`media-screen.tsx:200`), still there after #1342 (dev pass 2026-12-22); the other items of the row are merged. | review | `fixing` — held with row 557 in one change | row 543 |
| R-544 | The dev web process keeps writing to the rotated log file after midnight while the supervisor writes the current one. | audit | `fixing` — merged #1340, proof owed after the next midnight | row 544 |
| R-546 | `promote.sh` reads v0's `/api/version`, a 404 under v1; the deploy check reads `/api/v1/health`. | audit | `fixing` — merged #1346, proof owed at the first real promotion | row 546 |
| R-552 | The v0 deploy restarts only the web process: the watcher keeps the pre-deploy code until a reboot or a hand restart. | audit | `open` | row 552 |
| R-553 | The v1 deploy ends green when an app its ecosystem file declares is not online from the clone: it must end red naming the app. | audit | `fixing` — merged #1349, proof owed | row 553 |
| R-556 | The harness scratch folders per checkout on the scratch volume are never removed, « TMScratch n'est pas nettoyé régulièrement, c'est un défaut à corrigé. On doit néttoyé, ça fait parti de tes directive. » (operator, 2026-12-22). | operator | `fixing` — merged #1350, proof owed | row 556 |
| R-557 | Dev pass 2026-12-22: Maintenance « État de la bibliothèque » prints raw epochs and wraps a long hash at 390; the arrival panel reads « Série · — épisodes » with a thumbnail unlike the card's; « Retour » keeps an orange focus ring after pointer navigation; the sheet title overlaps the poster art's own text. | review | `fixing` — held with row 543 | row 557 |

## Requested evolutions

| ID | Evolution | His words | State |
| --- | --- | --- | --- |
| E-001 | Médiathèque sort inversion (2026-08-15) | every sort type must be reversible — A→Z and Z→A each way | drawn, `harness/library_sort.py` (R78) |
| E-002 | The menu closes on a leftward swipe from its right edge (2026-08-28) | dictated as a hand-drawn mark on a screenshot | confirmed by the operator on a device 2026-08-29 — `harness/gestures.py` (R98) |
| E-003 | The sheet closes on a downward swipe from a widened top edge (2026-08-28) | same mark: four times the 22 px grab band | confirmed by the operator on a device 2026-08-29 — `harness/gestures.py` (R98) |
| E-004 | The 240 ms dead delay on `data-next` (« Passer à la suivante ») (2026-08-16) | flagged to the operator: he may want it dropped | open |
