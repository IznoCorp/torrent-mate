# Where the product stands

The whole product, front and back, on one page. The method is `docs/reference/method.md`; the
operator's principles and rulings are `docs/reference/operator-method.md`; defects are `BUGS.md`; the
backend lots' vocabulary (K0–K9) is `docs/reference/backend-brief.md` § 6. The orchestrator rewrites
this page at each promotion to `main`, not at each PR. History: `git log -- IMPLEMENTATION.md`.

## 1. What production runs

Production (`~/deploy/torrentmate`, tracking `prod` at `4b475deed`) runs **v0**, `__version__`
`0.98.136.36`: the 0.98.136 release plus 36 hotfixes. Nothing of v1 reaches it before the
switchover (K9 P21).

## 2. What `develop` holds beyond production

`develop` (`bf159e854`, version `0.98.224`) = `main` = `staging` (the preprod serves it): v0 deleted, the
v1 frontend (`webui/design/`) and the v1 backend, 623 commits ahead of `prod`. `prod`'s five hotfix
commits beyond `develop` (`torrent-mate#1306`, `#1314`, `#1318`, `#1319`, `#1320`) are all backported by hand
into `develop` (`torrent-mate#1307`, `#1315`, `#1321`, `#1323`): nothing is owed. The computed register (`docs/reference/frontend-backend-demands-v1.md`, checked in CI):
**120 operations required, 120 served, 0 missing**; 3 served values still empty (§ 4 below).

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
| K6 cross-seed (`torrent-mate#1174`) | P1–P18 merged | **P19**: a second tracker paired with C411 |
| K7 publication (`torrent-mate#1328`) | P1–P16 merged | **P19**, then **P15** (one real publication, on his day) |
| K8 Système and Maintenance (`torrent-mate#1114`) | done, proved on preprod | — |
| K9 reprise and switchover (`torrent-mate#1246`) | P1–P20 done, v0 deleted from `develop` | **P21** the day, **P22** the way back given up, **P23** dev on the shared client |

The frontend lots L01–L24 and `maquette-blocked` are all landed; the freeze was reached at L24's close.

Deferrals, in his words:

- **K9 P21**: ruled B on 2026-12-22 — one day on the preprod on `bf159e854`, the switchover no earlier
  than 2026-12-24, on his day. P22 waits on his word and the delay of K9 DESIGN O-4; P23 waits on P21.
- **K7 P19**, then P15: deferred by him on 2026-12-21 to 2026-12-28 — « La publication c'est pas la
  priorité, on prouvera P19 quand l'app fonctionnera correctement déjà sur le reste ».
- **K6 P19**: not a deferral of his — it cannot run before a second tracker is paired with C411.

## 4. Carried, not started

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
  (logged, never applied).

## 5. After the switchover

- **Dead-code lot, after P21**: the dead copy of `verify`'s checks in `verify/checker.py`; the second
  `pipeline_run` reaper in `run_reaper.py`; configuration keys no code reads; the seams only tests use
  (`pipeline_steps.py`, `cron_align.py`).
- **`app/reprise/`** (the reprise tool and its scripts), after P22.
- **The harness and the mocks**: no new rule and no new mock for a served operation until the
  switchover; what becomes of them is his decision after it.
