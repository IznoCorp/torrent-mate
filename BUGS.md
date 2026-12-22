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
4. History: a closed entry's full text is in git — cite `BUGS.md@bf159e854` (the register as it stood with its 264 rows and its closed section; `BUGS-CLOSED.md@bf159e854` for the first closures). The rows that left at the promotion of 2026-12-22 (read against the record at `b91d9a42f`) are in `BUGS.md@b91d9a42f`: B-674 and B-694 (confirmed on the reporter's iPhone through TM Bugs, 2026-10-03 and 2026-10-05, rows 566 and 570), B-477 (row 565), B-329 (row 561), B-324 (row 560), B-032 and B-345 (mock-only, rows 558 and 563: the data-scenario dial and the mock seeds belong to the old maquette, not to the v1 interface or backend), R-528 and R-552 (rows 528 and 552).
5. A row reads `| ID | Defect | Reported | Status | Dispatch |`: the defect in one sentence, `Reported` counts how many times the reporter had to say it (`2×`) or names who found it, `Dispatch` is its dispatch row (`to open` until one is opened). The ID is the old register id (`B-nnn`) or `R-nnn`, the record row, for a defect the record found.
6. Control figures, read at each promotion to `main` and stated apart: (a) the rows under `Open` that carry a
   dispatch row = the open product defect rows of the record, the exclusions of rule 1 named in the promotion's
   note (row 577, this register's own promotion row, at this writing); (b) the rows still `to open`, each waiting for its
   dispatch row; (c) the TM Bugs reports received since a date, each a row entered here the same day or a report
   already confirmed and gone under rule 3, listed in that note; (d) rows with a status other than the three above
   = 0. Figures at 2026-12-22, against the record at `b91d9a42f`: (a) 40 = 40 (row 577 left out), (b) 0,
   (c) none since 2026-10-07 in the store, as read at the previous promotion (B-674 and B-694, confirmed by
   their reporter, left today under rule 3), (d) 0.
7. A requested evolution (`E-nnn`) stays in its table while a file of the tree cites it, and goes when none does.

## Open

| ID | Defect | Reported | Status | Dispatch |
| -- | ------ | -------- | ------ | -------- |
| B-154 | `staleTime: Infinity` with no focus or reconnect refetch (`lib/query-client.ts:56-68`): a query that misses its invalidation stays stale until the page is reloaded. | audit | `open` | row 554 |
| B-319 | `fanout.py` holds the invalidation map against itself: a key dropped from the declaration is invisible to it, and the key-coverage reading the rule pointed to was retired with #654. STOP: rebuilding it is the operator's call, put to him after K9 P21 (no new harness rule until the switchover). | 1× | `open` | row 559 |
| B-339 | A disabled panel action drawn like an enabled one (« ✓ Ajouté » on the add screen's panel is `disabled` and full yellow, « nothing happens »). Read on tm-design 2026-12-22: after « Ajouter » the reopened « ✓ Ajouté » is disabled and dimmed (opacity 0.5) at 390 and 1440; it still shows the pointer cursor (R-574). | operator 1× | `fixing` — merged, auditor's sample owed | row 562 |
| B-476 | A show is followed under a title no sheet carries and its follow totals are not its seasons' sums (one show, three answers). Same repair as B-477 (closed: v1 keys holdings by media reference, not by title); read on tm-design 2026-12-22, one follow's total equals its seasons' sum on the card and on the sheet at both widths, with the totals staged by the worker and the reading holding only while the follow is active (a retired follow's sheet reads « inconnu »). | review | `fixing` — repair read on dev, auditor's sample owed | row 564 |
| B-676 | « Supprimer, garder le suivi » does not keep the follow, « il me propose malgré mon choix de suivre la série à nouveau » (TM Bugs 20261002-115213-16). Pressed on tm-design 2026-12-22 at 390 and 1440: files gone, follow row kept and paused, listed in « En pause ». | tester | `fixing` — merged, auditor's sample owed | row 567 |
| B-682 | The « En pause » fold's cards touch each other, « les cards n'ont pas la même séparation que sur le reste elle se colle » (operator, 2026-10-02). Read on tm-design 2026-12-22: three paused follows, 8 px between cards at 390 and 1440. | operator | `fixing` — merged, auditor's sample owed | row 568 |
| B-689 | « Supprimer et arrêter le suivi » stops nothing, « il me confirme que le suivi est arrêté » (TM Bugs 20261002-193245-49). Pressed on tm-design 2026-12-22 at 390 and 1440: files gone, follow removed, absent from « Suivis ». | tester | `fixing` — merged, auditor's sample owed | row 569 |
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
| R-534 | The sheet's identification is an earlier copy's scrape decision, and a re-scrape's index write waits for the next pipeline run. | audit | `fixing` — merged #1332, proof owed | row 534 |
| R-543 | Media sheet and arrival panel (dev audit 2 E4, E5, E6, E7, D14): a sheet leaving after a confirmed film deletion refetched `/media/tmdb/<id>/files` and got a 404 with a console error. E5 (an open arrival panel left stale) and E6 read fixed on tm-design 2026-12-22 (#1351, zero 404 and zero console error at 390 and 1440); the other items are merged. | review | `fixing` — merged, auditor's sample owed | row 543 |
| R-544 | The dev web process keeps writing to the rotated log file after midnight while the supervisor writes the current one. | audit | `fixing` — merged #1340, proof owed after the next midnight | row 544 |
| R-546 | `promote.sh` reads v0's `/api/version`, a 404 under v1; the deploy check reads `/api/v1/health`. | audit | `fixing` — merged #1346, proof owed at the first real promotion | row 546 |
| R-553 | The v1 deploy ends green when an app its ecosystem file declares is not online from the clone: it must end red naming the app. | audit | `fixing` — merged #1349, effect not read; proof on the preprod (supervisor stopped, the deploy ends red; started, green) once the operator lets staging move | row 553 |
| R-556 | The harness scratch folders per checkout on the scratch volume are never removed, « TMScratch n'est pas nettoyé régulièrement, c'est un défaut à corrigé. On doit néttoyé, ça fait parti de tes directive. » (operator, 2026-12-22). | operator | `fixing` — merged #1350 and #1352 (R-571), proof owed: a week on, one folder per live checkout plus the served copy (2026-12-29) | row 556 |
| R-557 | Dev pass 2026-12-22 N2–N4: Maintenance « État de la bibliothèque » prints raw epochs and wraps a long hash at 390; the arrival panel reads « Série · — épisodes » with a thumbnail unlike the card's; « Retour » keeps an orange focus ring after pointer navigation. Fixed by #1351 and read on tm-design at 390 and 1440; N5 (the sheet title over the poster) is R-576. | review | `fixing` — merged, auditor's sample of two owed | row 557 |
| R-571 | Follow-up of R-556, the auditor's reading of #1350: `prune_idle_scratch` skips any folder holding `served/` beside `tmp/` and `logs/` (2 of 18 on the volume), so review checkouts are never pruned, and a `tmp/run.<pid>` left by a SIGKILLed run stays until the checkout idles 3 days. | audit | `fixing` — merged #1352, proof owed with R-556 | row 571 |
| R-572 | The dev design host (tm-design): `torrentmate-dev-lots` restarted by `cron_restart` ticks twice and takes a SIGINT (« live double tick + SIGINT in pm2.log », B-680), and serve-head's rsync leaves dead packages' `__pycache__` in the serve tree. The fix is in the host's ops repository, outside this one (auditor's ruling 2026-12-22: this repository's part is dropped). | audit | `open` | row 572 |
| R-573 | Dev pass F1: the manual identification toast says « identifié … le scrape reprend » while `POST /staging/media/{id}/continue` logs `http_v1.staging.choice_not_applied` and applies nothing (the next scrape asks again): a false confirmation. | audit | `open` | row 573 |
| R-574 | Dev pass F2, F4, F7 (acquisition follows): `createFollow` on a removed film follow returns it live, then it is removed again 1–2 s later; a followed film's Suivis panel GETs `/media/tmdb/<id>/seasons?kind=movie` six times, each a 404; the disabled « ✓ Ajouté » keeps `cursor: pointer`. | audit | `open` | row 574 |
| R-575 | Dev pass F5, F6 (pipeline): `POST /pipeline/run` is swept (`supervisor.swept opened=[]`) and does nothing while a staged folder sits blocked at verify, and says nothing; an empty `Trailers` folder left by a yt-dlp failure blocks the dispatch (verify blocked `no_empty_dirs`). Open question: F5 is by design (O-7 A) with a UX gap, F6 to be fixed at its cause and docs and `test_fix_policy.py` made to say what the code does (`verify` fix=False since `259799fac`). | audit | `open` — the worker stopped on two questions | row 575 |
| R-576 | Dev pass N5: the media sheet's title overlaps the poster art's own text. Fixed only if the maquette's validated design gives the title a scrim; otherwise say so and stop. | review | `open` | row 576 |

## Requested evolutions

| ID | Evolution | His words | State |
| --- | --- | --- | --- |
| E-001 | Médiathèque sort inversion (2026-08-15) | every sort type must be reversible — A→Z and Z→A each way | drawn, `harness/library_sort.py` (R78) |
| E-002 | The menu closes on a leftward swipe from its right edge (2026-08-28) | dictated as a hand-drawn mark on a screenshot | confirmed by the operator on a device 2026-08-29 — `harness/gestures.py` (R98) |
| E-003 | The sheet closes on a downward swipe from a widened top edge (2026-08-28) | same mark: four times the 22 px grab band | confirmed by the operator on a device 2026-08-29 — `harness/gestures.py` (R98) |
| E-004 | The 240 ms dead delay on `data-next` (« Passer à la suivante ») (2026-08-16) | flagged to the operator: he may want it dropped | open |
