# Bug register

## Rules of this file

1. The dispatch record (`.claude/orchestration/dispatch.jsonl`) is the source: this table holds every open
   product defect of the record, one sentence each. A defect the operator or a tester (TM Bugs) reports
   enters it the same day with the reporter's own words (a TM Bugs report names its id) and its dispatch
   row. The whole table is re-read against `dispatch-record.sh summary --open` at each promotion to `main`,
   the moment `IMPLEMENTATION.md` is rewritten. A row leaves when its record row closes.
2. An entry is closed by its fix and a regression test seen red before the fix; the fix repairs the cause of the family, no instrument is built for it.
3. Status: `open` (no fix merged) · `fixing` (an agent holds it, or its fix is merged and its real-use proof is owed) · `to confirm` (proved, awaiting the reporter). A row whose fix is merged and confirmed, or that needs no confirmation, LEAVES the file the same day: there is no `fixed` and no `closed` status here.
4. History: a closed entry's full text is in git — cite `BUGS.md@bf159e854` (the register as it stood with its 264 rows and its closed section; `BUGS-CLOSED.md@bf159e854` for the first closures).
5. A row reads `| ID | Defect | Reported | Status | Dispatch |`: the defect in one sentence, `Reported` counts how many times the reporter had to say it (`2×`) or names who found it, `Dispatch` is its dispatch row (`to open` until one is opened). The ID is the old register id (`B-nnn`) or `R-nnn`, the record row, for a defect the record found.
6. Control figures, read at each promotion to `main`: the open product defect rows of the record = the rows under `Open`; rows with a status other than the three above = 0; reports received in TM Bugs since a date = rows entered here since that date.

## Open

| ID | Defect | Reported | Status | Dispatch |
| -- | ------ | -------- | ------ | -------- |
| B-154 | `staleTime: Infinity` with no focus or reconnect refetch (`lib/query-client.ts:56-68`): a query that misses its invalidation stays stale until the page is reloaded. | audit | `open` | row 554 |
| B-339 | A disabled panel action drawn like an enabled one (« ✓ Ajouté » on the add screen's panel is `disabled` and full yellow, « nothing happens »). The variant now dims it (`disabled:opacity-50`); the add act itself was not replayed on dev. | operator 1× | `fixing` — merged, proof owed | to open |
| B-573 | A TVDB-only follow on prod named in its original language is not found by a search. The heal (#638) is in prod's tree; re-read on prod's real acquire database (read only): the follow is active with its localized title and each of its 3 seasons grabbed a season pack (all `done`, their episodes absorbed). | operator | `to confirm` | row 555 |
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
| R-516 | `pyproject.toml` guessit floor admits a version under which a publication test fails. | review | `fixing` — merged #1321, proof owed | row 516 |
| R-519 | A tracker moderation asked for the media info and the poster in a publication's presentation; the poster is fixed in the code. | audit | `fixing` — merged #1322, proof owed with the publication proof (deferred to 2026-12-28) | row 519 |
| R-528 | A TV dispatch that merges a season into the show folder marks every unmet seed obligation under that show breached. | audit | `fixing` — merged #1330, proof owed | row 528 |
| R-529 | An À traiter arrival whose folder is gone blocks forever as `step_error`; the arrival panel labels a season pack « Film ». | audit | `fixing` — merged #1334, proof owed | row 529 |
| R-530 | Anime show indexed with no poster; `http://` poster urls served; Système « joignable depuis » kept across a restart; the deletion journal lists each delete twice. | audit | `fixing` — merged #1331, proof owed | row 530 |
| R-532 | Media sheet facts invented by maquette arithmetic (delete confirmation sizes and counts, file name); the header shows the raw address; a film's sheet retries a 404. | audit | `fixing` — merged #1336, proof owed | row 532 |
| R-533 | `/media/tmdb/{id}` for a film the library does not hold answers the show sharing the TMDB number. | audit | `fixing` — merged #1337, proof owed | row 533 |
| R-534 | The sheet's identification is an earlier copy's scrape decision, and a re-scrape's index write waits for the next pipeline run. | audit | `fixing` — merged #1332, proof owed | row 534 |
| R-536 | Système « Vérifier maintenant » says « 196 détectés » for 196 already owned; a queued run's history answers 404; a Maintenance command shows no outcome. | audit | `fixing` — merged #1338, proof owed | row 536 |
| R-537 | Réglages « Classement des releases » opens the global quality filter; the ranking preview 400s on size strings; a provider shown active with no key; stale CLI owner sessions listed « Appareil inconnu ». | audit | `fixing` — merged #1339, proof owed | row 537 |
| R-540 | Maintenance: a writing command that offers a dry run can never run for real; the panel output is the CLI's raw log. | audit | `fixing` — merged #1341, proof owed | row 540 |
| R-541 | One Réglages save commits the whole config directory under an opaque message, and putting back a default writes it explicitly. | audit | `fixing` — merged #1343, proof owed | row 541 |
| R-542 | Système « Tunnels en parallèle › Régler » cannot be saved from Système; the restart banner reads a bare file name; Services « depuis » never resets after a quick PM2 restart. | audit | `fixing` — merged #1344, proof owed | row 542 |
| R-543 | Trailers query labelled as the tracker query; an arrival panel stays stale while its journey closes; a sheet leaving after its deletion asks `/files` (404); « 1 fichiers ». | audit | `fixing` — merged #1342, proof owed | row 543 |
| R-544 | The dev web process keeps writing to the rotated log file after midnight while the supervisor writes the current one. | audit | `fixing` — merged #1340, proof owed after the next midnight | row 544 |
| R-545 | Autodeploy's « depuis » stays stale after a restart quicker than 3 × `every_s`. | audit | `fixing` — merged #1345, proof owed | row 545 |
| R-546 | `promote.sh` reads v0's `/api/version`, a 404 under v1; the deploy check reads `/api/v1/health`. | audit | `fixing` — merged #1346, proof owed at the first real promotion | row 546 |
| R-552 | The v0 deploy restarts only the web process: the watcher keeps the pre-deploy code until a reboot or a hand restart. | audit | `open` | row 552 |
| R-553 | The v1 deploy ends green when an app its ecosystem file declares is not online from the clone: it must end red naming the app. | audit | `fixing` — an agent holds it | row 553 |

## Requested evolutions

| ID | Evolution | His words | State |
| --- | --- | --- | --- |
| E-001 | Médiathèque sort inversion (2026-08-15) | every sort type must be reversible — A→Z and Z→A each way | drawn, `harness/library_sort.py` (R78) |
| E-004 | The 240 ms dead delay on `data-next` (« Passer à la suivante ») (2026-08-16) | flagged to the operator: he may want it dropped | open |
