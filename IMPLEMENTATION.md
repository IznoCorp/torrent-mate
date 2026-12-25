# Where the product stands

The whole product on one page: what runs where, what works, what comes next. The method is
`docs/reference/method.md`; what is known broken is `BUGS.md`. History: `git log -- IMPLEMENTATION.md`
(the page of the previous method, with its lots K0–K9 and its dispatch rows, is this file at `b085e2bb0`).

Written on 2026-12-25, against `develop` at `b085e2bb0`, by the session that took the work over that
day. What it says of the code was read in the code; what it says of the application is marked
« played » only when a journey was run on the real application since that date.

## 1. Environments

| Environment | Branch | Runs | State on 2026-12-25 |
| --- | --- | --- | --- |
| prod (`tm`) | `prod` | v0, the previous application | in service; two hotfixes of 2026-12-24 (`e0fd6e8dd`, `6fddba725`) are on `prod` and not merged back into `develop`, whose own code already guards both cases |
| preprod (`tm-staging`) | `staging` at `5336d1d64` | v1 | deployed that evening; torrent client, four trackers, schedules and supervisor active; no follow, four test torrents of earlier agents left seeding until their obligation is met |
| dev (`tm-design`) | `develop` | v1 | follows `develop` at every merge; a test set left by earlier agents |

`develop` is v1 whole: v0 is deleted from it. Production moves to v1 by the switchover, on the
operator's word, once the journeys below work on the preprod and he has tested it.

## 2. What v1 holds

Everything is built except what § 5 lists: accounts and rights, the library and its index, the
acquisition model (follows, requests, search, grab), the supervisor and its pipeline (ingest, sort,
scrape, verify, dispatch, Plex check), trackers with ratio and seeding obligations, cross-seed,
Système and Maintenance, notifications, the reprise tool for the switchover. The contract
(`contract/openapi.json`) describes 120 operations and the server serves the 120.

## 3. The journeys

The product is done when each works end to end on the preprod. « Played » means run for real on the
application since 2026-12-25; until then a journey's state is what the code and the earlier sessions'
traces say, which is not a proof.

| Journey | State |
| --- | --- |
| Sign-in: password, Plex | not played; Plex sign-in on the preprod depends on its environment file |
| Add a film: search, download, filing, Plex | not played; earlier agents' downloads on dev were filed |
| Follow a show and receive its episodes | not played |
| Acquisition's three tabs tell the truth | not played; several fixes merged 2026-12-24 and 25 |
| Library: browse, sheet, delete | not played |
| Trackers, ratio, seeding obligations | not played; known defects in `BUGS.md` |
| Settings: quality profile, ranking, trackers | broken: the quality profile screen saves nothing (`BUGS.md`) |
| Système and Maintenance | not played; known defects in `BUGS.md` |
| Notifications | not played |
| Accounts | not played |

## 4. What comes next, in this order

1. The file-loss and the ratio defects of `BUGS.md` (two pull requests).
2. Each journey played on dev with tiny releases (1 to 2 GB in all, his allowance); what breaks is
   fixed, by area, in few large pull requests; the visible defects of `BUGS.md` go with them.
3. The preprod deployed, its screens read at phone width, then told ready: he tests.
4. While he tests: the rare and cosmetic defects of `BUGS.md`, in groups by module; what he reports
   goes first.
5. The harness is deleted (`webui/harness/`, 323 files, about 85 000 lines, and `harness-full.yml`),
   once the mocks the unit tests share with it are told apart: after his test of the preprod, his
   word of 2026-12-25 (« note le pour pas l'oublier »). Until then no time goes into it; `harness-full` is no longer a required check of `develop`
   nor of `prod` (removed from both branch rulesets on 2026-12-25, on the operator's answer).
6. The switchover, on his word: `scripts/` and `personalscraper/app/reprise/` hold the tool; its
   checklist is `docs/reference/operations.md`.

## 5. Not built, and not owed before he tests

- Publication on a tracker (C411's drafts, then one real publication): deferred by him on 2026-12-21,
  « La publication c'est pas la priorité ».
- Cross-seed across two trackers: needs a second tracker paired with C411.
- Admin impersonation, deleting an account, pausing or stopping one download from a screen, recent
  searches on the add screen, a push when an item enters « À traiter ».
- Removing the Transmission client (his ruling of 2026-12-23: removed after the switchover).
- Dead code (about 1 700 lines with no caller): after the switchover.
