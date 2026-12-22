# Where the product stands

The whole product, front and back, on one page. The method is `docs/reference/method.md`; the
operator's principles and rulings are `docs/reference/operator-method.md`; defects are `BUGS.md`; the
backend lots' vocabulary (K0–K9) is `docs/reference/backend-brief.md` § 6. The orchestrator rewrites
this page at each promotion to `main`, not at each PR. History: `git log -- IMPLEMENTATION.md`.
Read at `develop` `b91d9a42f`, 2026-12-22.

## 1. Environments and what each runs

Three environments, each a full instance (`docs/reference/operations.md`):

| Environment | Branch | Runs | State |
| --- | --- | --- | --- |
| **prod** | `prod` at `4b475deed` | **v0**, `__version__` `0.98.136.36` (the 0.98.136 release plus 36 hotfixes) | Nothing of v1 reaches it before the switchover (K9 P21). |
| **preprod** | `staging` at `bf159e854` | v1 (`develop` as of the last promotion) | One day of preprod running was ruled by the operator on 2026-12-22 (the preprod re-read opens 2026-12-23); `main` and `staging` do not yet hold the seven commits below. |
| **dev** (tm-design) | `develop` at `b91d9a42f`, version `0.98.224` | v1: the interface (`webui/design/`) over the real v1 server for every operation v1 serves (all 120), mocks only for what it does not yet | Moves on every `develop` merge; the dev-interface fixes of 2026-12-22 were read there at 390 and 1440. |

Production specifics until the switchover:

- Production's live data is v0's data directory; no cleanup, worktree prune or scratch purge may touch it.
- v0's deploy restarts the web process only. A v0 hotfix that touches the watcher needs a hand restart of
  the watcher (the operator's gesture, which the host refuses to sessions): the 2026-12-21 deploy left it on
  the pre-hotfix code until that restart on 2026-12-22. v1's deploy has no such gap since `#1349`: it ends
  red when an app its environment declares is not online from the clone.
- A daily snapshot of the stores is installed and its restore proved (2026-12-21); the weekly copy to
  the backup volume is installed and trialled, its first real pass read after 2026-12-23 01:00.

## 2. What `develop` holds beyond production

`develop` is 630 commits ahead of `prod` and 7 ahead of `main` = `staging` (`bf159e854`). Those seven:
the deploy check reads v1's health route (`#1346`), the deploy ends red when a declared app is down
(`#1349`), the harness scratch prune (`#1350`, `#1352`), five dev interface defects of the proof pass
(`#1351`), and two docs rewrites (`#1347`, `#1348`). v0 is deleted from `develop`; the v1 frontend and
the v1 backend are all that is left. `prod`'s five hotfix commits beyond `develop` (`torrent-mate#1306`,
`#1314`, `#1318`, `#1319`, `#1320`) are all backported by hand into `develop` (`torrent-mate#1307`, `#1315`,
`#1321`, `#1323`): nothing is owed.

The computed register (`docs/reference/frontend-backend-demands-v1.md`, checked in CI and re-checked
at this head): **120 operations required, 120 served, 0 missing, 0 different shape, status or spelling**;
3 served values still empty (§ 4).

## 3. The lots

| Lot | State | What is left |
| --- | --- | --- |
| K0 foundation (`torrent-mate#701`) | done, proved on preprod | — |
| K1 accounts and rights (`torrent-mate#1131`) | done, proved on preprod | — |
| K2 library (`torrent-mate#794`) | done, proved on preprod | — |
| K3 acquisition model (`torrent-mate#949`) | done, proved on preprod | — |
| K4a supervisor alone (`torrent-mate#922`) | done, proved on preprod | — |
| K4b tunnels (`torrent-mate#996`) | done, proved on preprod | — |
| K5 trackers and ratio (`torrent-mate#1042`) | done, proved on preprod | — |
| K6 cross-seed (`torrent-mate#1174`) | P1–P18 merged | **P19**: a second tracker paired with C411 (blocks nothing) |
| K7 publication (`torrent-mate#1328`) | everything but P19 and P15 merged; P16's three trackers are in, inert by default | **P19** (C411's drafts, read then written), then **P15** (one real publication, on his day) |
| K8 Système and Maintenance (`torrent-mate#1114`) | done, proved on preprod | — |
| K9 reprise and switchover (`torrent-mate#1246`) | P1–P20 done, v0 deleted from `develop` | **P21** the day, **P22** the way back given up, **P23** dev on the shared client |

The frontend lots L01–L24 and `maquette-blocked` are all landed; the freeze was reached at L24's close.

Deferrals, in his words:

- **K9 P21**: ruled B on 2026-12-22 — `main` and `staging` moved to `bf159e854` that day, preprod runs one
  day and is re-read, the switchover no earlier than 2026-12-24, on the day and hour he gives. Whether
  `staging` moves again to this page's head before the day is his open question. P22 waits on his word and
  the delay of K9 DESIGN O-4; P23 waits on P21. The day's checklist lives in the dispatch record's row 222.
- **K7 P19**, then P15: deferred by him on 2026-12-21 to 2026-12-28 — « La publication c'est pas la
  priorité, on prouvera P19 quand l'app fonctionnera correctement déjà sur le reste ».
- **K6 P19**: not a deferral of his — it cannot run before a second tracker is paired with C411.

## 4. What works, and what is carried

What works, read in real use on dev or preprod (the proofs are in the dispatch record; what still owes one is `fixing` in `BUGS.md`):

- The whole v1 contract: sign-in and rights, the library and its sheets, the acquisition model (follows,
  searches, grabs, the seed obligation), the supervisor and its tunnels (ingest → sort → scrape → dispatch
  → verify), trackers and ratio, cross-seed, Système and Maintenance, push notifications (the sign-out and subscription path still owes its proof on a real device, R-459).
- The interface is the maquette (`webui/design/`): every operation it needs is served, at 390 and 1440.
- The deploy path: promotion by `scripts/promote.sh`, a deploy check that reads `/api/v1/health` and ends
  red on a declared app that is down.

Carried, not started:

- **Admin impersonation** « se connecter en tant que »: never designed; after the switchover, with a
  design and his word.
- **Legacy torrent labels**: which tags prod's existing and legacy torrents get under the seed-only
  tag; ruled A by him on 2026-12-08, built by K9 P6, applied on the day (step D9).
- **Retire `pipeline.lock`** for the designed exclusions: P7–P10 merged, P11 proved on dev and
  preprod; left, the proof in production's real use once v1 runs there.
- **The queued seasons' demand**: `webui/design/src/features/media/queued-seasons.ts:20-28` keeps
  « En file — pipeline en cours » in the client's cache only and says the server must answer it;
  neither the contract nor the register carries that demand.
- **Three served values still empty** (`frontend-backend-demands-v1.md` § 5): `readStaging`'s
  `acquisitionId` (null), its `poster` (null on every card), and `continueStagedMedia`'s `choice`
  (logged, never applied: defect R-573 in `BUGS.md`, a manual identification that says it resumes the
  scrape and does not).

## 5. Known defects

`BUGS.md` holds each open defect with its reporter's words and its dispatch row: 40 rows at this head.
The ones a reader of this page needs:

- **Not fixed**: R-573 (a false « identifié » confirmation), R-574 (a removed film follow comes back live,
  six 404 reads in a followed film's panel, a disabled button with a pointer cursor), R-575 (a requested
  pipeline run does nothing while a folder sits blocked at verify, and an empty `Trailers` folder blocks
  dispatch), R-576 (the sheet title over the poster's own text), R-572 (the dev design host's cron
  double tick), R-370, R-212, B-154 (query cache `staleTime: Infinity`, after the switchover), B-319
  (the invalidation map's key coverage, the operator's call after P21).
- **Fixed, proof owed**: most of the others (`fixing`): the fix is merged and the real-use proof waits on
  the auditor's sample, the next prod pass, or the switchover.

## 6. After the switchover

- **Dead-code lot, after P21**: the dead copy of `verify`'s checks in `verify/checker.py`; the second
  `pipeline_run` reaper in `run_reaper.py`; configuration keys no code reads; the seams only tests use
  (`pipeline_steps.py`, `cron_align.py`).
- **`app/reprise/`** (the reprise tool and its scripts), after P22.
- **The harness and the mocks**: no new rule and no new mock for a served operation until the
  switchover; what becomes of them is his decision after it.
- **The query cache** (`B-154`): refetch or resync after a reconnect gap or on focus, frontend only.
