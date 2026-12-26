# Where the product stands

The whole product on one page: what runs where, what works, what comes next, what he asked and is
still owed. The method is `docs/reference/method.md`; what is known broken is `BUGS.md`. History:
`git log -- IMPLEMENTATION.md` (the page of the previous method, with its lots K0–K9 and its dispatch
rows, is this file at `b085e2bb0`).

Written on 2026-12-25, late, against `develop` at `efddeb257`, by the session that took the work over
that day. What it says of the code was read in the code; what it says of the application is marked
« played » only when a journey was run on the real application since that date.

## 1. Environments

| Environment | Branch | Runs | State on 2026-12-25, late |
| --- | --- | --- | --- |
| prod (`tm`) | `prod` at `6fddba725` | v0, the previous application | in service; two hotfixes of 2026-12-24 (`e0fd6e8dd`, `6fddba725`) are on `prod` and not merged back into `develop`, whose own code already guards both cases |
| preprod (`tm-staging`) | `staging` at `efddeb257` | v1 | deployed on 2026-12-25 at 23:05 (Paris), `main` at the same commit; torrent client, four trackers, schedules and supervisor active; no follow, test torrents of earlier agents left seeding until their obligation is met |
| dev (`tm-design`) | `develop` at `efddeb257` | v1 | follows `develop` at every merge; a test set left by earlier agents |

`develop` is v1 whole: v0 is deleted from it. Production moves to v1 by the switchover, on the
operator's word, under the conditions of § 4.

## 2. What v1 holds

Everything is built except what § 5 lists: accounts and rights, the library and its index, the
acquisition model (follows, requests, search, grab), the supervisor and its pipeline (ingest, sort,
scrape, verify, dispatch, Plex check), trackers with ratio readings and seeding obligations,
cross-seed, Système and Maintenance, notifications, the reprise tool for the switchover. The contract
(`contract/openapi.json`) describes 121 operations and the server serves the 121.

Merged on 2026-12-25 after the takeover: torrent-mate#1516 (double-encoded provider texts),
torrent-mate#1460 (a journey its own triage skips is closed), torrent-mate#1494 (a withheld
replacement is said), torrent-mate#1528 (the three file-loss paths), torrent-mate#1527 (seeding
obligations judged and stamped on what is true), torrent-mate#1529 (the quality profile saves,
Réglages), torrent-mate#1533 (Système, library, add and follow-engine screens).

## 3. The journeys

The product is done when each works end to end on the preprod (§ 4, « Done »). « Played » means run
for real on the application since 2026-12-25; until then a journey's state is what the code and the
earlier sessions' traces say, which is not a proof. A reading of the preprod's screens at phone width
was made on 2026-12-25 at `5336d1d64` (before the last five merges): what it confirmed and is still
true is in `BUGS.md`.

| Journey | State |
| --- | --- |
| Sign-in: password, Plex | not played; Plex sign-in on the preprod depends on its environment file |
| Add a film: search, download, filing, Plex | not played; earlier agents' downloads on dev were filed |
| Follow a show and receive its episodes | not played; the preprod holds no follow |
| Acquisition's three tabs tell the truth | not played; screens read on the preprod, fixes merged since |
| Library: browse, sheet, delete | not played; screens read on the preprod |
| Trackers, ratio, seeding obligations | not played; screens read on the preprod; the obligation defects are fixed (torrent-mate#1527) |
| Settings: quality profile, ranking, trackers | not played; the quality profile screen saves since torrent-mate#1529 |
| Système and Maintenance | not played; screens read on the preprod, fixes merged since |
| Notifications | not played; no push was received on his phone for a real filing |
| Accounts | not played |

## 4. What comes next

The operator's rulings of 2026-12-25 (night), given in one decision round he asked for: « il nous faut
une définition of done, il faut qu'on avance, qu'on avance vite et qu'on ai un objectif de
livraison ». They are the plan; nothing is announced « ready » without the proof page below.

### Done, in two waves

His word: « 2 vagues, A puis C ».

- **Wave 1 — Saturday 2026-12-26, evening.** The ten journeys of § 3 played end to end by the session
  on dev, then read on the preprod at phone width; no known defect that loses a file or touches the
  ratio; a short list of what is left.
- **Wave 2 — Tuesday 2026-12-29, evening.** `BUGS.md` emptied, cosmetics included.

### The proof page, at each delivery

One page per delivery: the ten journeys, each with a phone-width screenshot taken on the preprod, what
was really played, and what is left. He validates, or sends back the faulty journey.

### The switchover

His word: « B puis C, bascule dès B en production vers la v1, C dans la foulé pour finir le
travail ». Production moves to v1 once these are delivered, target mid-January 2027:

1. the two waves;
2. his test of the preprod, and his returns fixed;
3. what the switchover needs: the settings validated on dev and the preprod carried to production's
   configuration, the data take-over (`personalscraper/app/reprise/`), the backup (§ 5);
4. the ratio module in its form B: the per-tracker ledger and the stored ratio cost of each release
   (§ 5, « The ratio module »).

Everything else he asked and is not delivered is built afterwards, on v1 in production (§ 5).

### Test downloads

- The agents' tests (1 to 2 GB in all) take first on draupnirr or v3x, and on c411 only in freeleech.
  His own tests on the preprod are free.
- The agents' leftover torrents — his word: « A, et on trouve si y'a des trucs inutiles (non branché,
  oublié) qui traine sur le disque SSD pour faire de la place également. Et on privilégie pour les
  tests des choses qui vont avoir une forte demande et dont on va pouvoir rentabilisé en ratio (faire
  de l'upload) ». So: each test torrent is removed once its obligation is met, without asking each
  time; the SSD is inventoried and what is useless is shown to him before anything is deleted; test
  releases are picked among those in high demand.

### After the switchover, in his order

He ticked the four groups; none is dropped, and they are built in this order (detail in § 5):

- **A** — never « busy »: an act runs or is visibly queued; the dispatch is readable during the copy.
- **B** — the full quality profile per acquisition, follow rules by criterion, « the copy taken »
  chosen by his ranking.
- **C** — cross-seed on a second tracker and the publication on c411 played for real, then the
  download-to-seed class once measured.
- **D** — finishing: the Système index page, the scroll index, the off-catalogue « à vérifier »
  queue, the 22 duplicate groups, the Plex watchlist.

### The harness

`harness-full` is no longer a required check: it was removed from the rulesets of `develop` and of
`prod` on 2026-12-25, on his answer. The harness itself is deleted after his test of the preprod, his
word of 2026-12-25 (« note le pour pas l'oublier »): `webui/harness/` and `webui/design/src/harness/`
(365 files, about 90 000 lines) and `harness-full.yml`, once the mocks the unit tests share with it
are told apart. Until then no time goes into it: a rule that fails on an intended change is deleted
with its references, never repaired (`docs/reference/method.md`, point 6).

## 5. Asked by the operator, not yet delivered

One line per goal: the goal, his words with their date where a document quotes them, what is missing.
Read in the code at `143e3897b` on 2026-12-25 against every request found in his documents and in the
earlier plans; what torrent-mate#1527, #1528, #1529 and #1533 delivered since is taken out. A goal
that is delivered, or that a later word of his replaced, is not here.

### Before the switchover

- **v1 replaces the shipped application** — « TOUS les écrans sont à redessiner. Tous. »
  (2026-08-19). Missing: the switchover itself, and his test on Mac and Android of a working
  application; no journey of § 3 is played.
- **The follow module** (a followed list, detection, automatic grab of new episodes on every tracker)
  — asked on 2026-06-01. Built and wired; missing: the journey played on v1 (follow a show, an episode
  airs, it is grabbed, filed, seen in Plex).
- **Plex sign-in** — « je peux pas me connecté avec le SSO plex, c'est un bug » (2026-12-23). Missing:
  one whole sign-in played by him on the preprod, and the wording for a Plex server that is not
  configured (`BUGS.md` [741]).
- **A push on his phone for a real filing on the preprod** — « quand ce sera prêt, pour le test, sur
  staging, tu pourrais m envoyer une notification à travers justement l app de staging, une
  notification push » (2026-12-23). The sender is merged (torrent-mate#1445); missing: the push
  received, which needs the FCM service-account file in the preprod's environment.
- **Three isolated environments, each wholly functional** (delete, add, pipelines, watcher, purge) —
  his order of 2026-12-12. Missing: the dev supervisor declared in a committed PM2 file; Découvrir's
  recommendation sources in the preprod overlay (`BUGS.md` [944]); the journeys played on both.
- **The pipeline's states readable per medium, each with a clear French label.** Missing: a « renamed »
  state on the medium's ladder, or his word that sorting and identification cover it; each state read
  on the real application at phone width.
- **Nothing silent**: every skip, wait, deferral and error shown with its reason. Missing: the silent
  states `BUGS.md` still lists (a film the sorter parked, quarantined-store and reswitch states, no
  refusal cause per request).
- **The interface reflects the real state of the data**, with an executable cross-check at zero
  anomaly. The cross-check exists (`scripts/check-acquisition-coherence.py`) and nothing runs it;
  missing: one run at zero anomaly on the preprod's data before he tests, and its equivalent for
  staging and the library.
- **A confirmed replacement of a film the library holds.** Missing: the act itself (`BUGS.md` [1012],
  server half in the draft torrent-mate#1524). A film's follow also ends at the library scan after the
  filing, where his ruling of 2026-09-15 ends it once confirmed in Plex.
- **The manual check of new episodes says « X détectés, Y disponibles, Z récupérés » or the real
  error.** Missing: the manual run is a detection alone, so the last two figures never come.
- **No library medium without a provider id; delete by id only; a duplicated id refused until
  settled.** Missing: a way, from the screen, to settle an id two folders hold (`BUGS.md` [750]); the
  repair command (`library-idless`) run on production's library, which waits for v1 there.
- **Accounts, profiles and rights.** Missing: by default an account sees only its own cards, and a
  requester still reads every requester's decisions (`BUGS.md` [653]); the journey played with an
  account that is not Admin.
- **French-only releases** (ruling of 2026-12-23): the filter is built; missing: a VOSTFR exception
  asked from a screen for one acquisition (the default accepted audio is saved from Réglages since
  torrent-mate#1529).
- **The switchover's own needs:**
  - *Settings carried to production* — his word of 2026-12-23, as recorded: the dev configuration
    follows on staging, and on to prod at the switchover. Missing: a written step that shows the
    difference between the dev or preprod overlay and production's before applying it; the day's
    table of steps, which `docs/reference/operations.md` cites and no tracked file holds; the
    environment-file checklist (FCM file, push key, tracker keys, Trakt id, recommendation sources);
    the step `torrents adopt --apply` for the tags of his legacy torrents (his ruling A of 2026-12-08).
  - *Data take-over* (follows with their profiles, open and abandoned asks with the releases tried,
    seeding obligations and ratio states, cross-seed history, the destructive journal; the index
    rebuilt by a full scan). The tool is built and never ran against production; missing: a check that
    each of the six families has its carried line, and the run of the day.
  - *Backup* (daily snapshots, weekly copy, an encrypted archive of the secrets — his ruling B of
    2026-12-21). The snapshots and the weekly copy run on the machine; missing: the secrets archive,
    which waits for his public certificate; the scripts versioned; a paragraph in `operations.md`.
  - *digitalcore in production* — « 2 nouveaux trackers : https://torr9.net/ et
    https://digitalcore.club/ » (2026-06-01). On in dev and on the preprod; it reaches production
    with v1. His later word (2026-10-04) says its releases rarely hold French audio, so the language
    filter refuses most of them.
- **The ratio module, form B** — below.

### The ratio module

His request of 2026-06-01: « Module de gestion du ratio (téléchargement automatique des torrents les
plus propices au partage afin d'augmenter le ratio). Gestion tracker par tracker. » His ruling of
2026-12-25 on its form: « B avec pour objectif d'aller vers C quand on aura dimensionné honnêtement
avec les mesures néccéssaires ».

What exists: the hourly reading of each account (ratio, volumes, bonus, hit-and-run count), a
standing per tracker (under the floor, under the target, comfortable), freeleech first between two
copies of one release, a ranking criterion on the tracker's standing that no configuration names.
Two hard limits bound what a grab may cost, unset by default: a size ceiling
(`acquire.max_release_size_gb`) and the trackers taken in freeleech only
(`acquire.freeleech_only_trackers`); the stored candidate keeps whether its tracker states it freeleech.
Nothing keeps a ledger, a ratio cost or a yield; nothing downloads to seed. The module left the plans
on 2026-12-15 (torrent-mate#1304); the issues torrent-mate#173, torrent-mate#175 and torrent-mate#176
are still open.

- **Form B, before the switchover** — pilot, and spend less:
  1. a ledger per tracker: upload and download by day, the trend, the room before each threshold (his
     alert, the account's floor, the target) and the date each is crossed at the present rate; served
     on the tracker's panel and by one read command;
  2. the ratio cost of each release (its size times the tracker's download factor), stored on the
     candidate and on the grab, and shown; the counted download by environment (prod, preprod, dev);
  3. then, on about two weeks of recorded grabs: the ranking that counts the cost (freeleech first,
     the most comfortable tracker, the smallest release the quality profile accepts), switched on dev,
     then on the preprod;
  4. the yield of each held torrent (upload gained per GiB kept), sampled by the seed sweep and kept
     after the torrent's removal. It sees production's torrents only once v1 runs there.
- **Form C, after the switchover (group C), on his word only** — his original request: a « downloaded
  to seed » class, freeleech only, under a disk ceiling he sets, per tracker, switched on by him. It
  is sized on the measures of form B and brought back to him with figures before anything is built;
  only he spends his ratio.

### After the switchover — A: never « busy », the dispatch readable

- **A legitimate act never answers « busy »**: it runs, or it is visibly queued (« En file »).
  Runs and pipeline requests queue; missing: the queue for a library deletion, the staging acts and
  the abandon of a running journey, which are refused with a conflict while a writer runs.
- **The dispatch readable while it copies** — « Le pipeline en cours ne finit jamais. » (his symptom,
  undated). Missing: bytes copied against the total, the position in the queue, the destination
  before the end, an honest estimate; a progress read from the copy, its event, its contract field
  and the screen.

### After the switchover — B: the quality profile, the follow rules, the copy taken

- **A quality profile chosen for one acquisition, never an edit of the profile itself** — his words
  of 2026-08-30: « une surcharge propre à l'acquisition, jamais l'édition du profil lui-même ».
  Missing: only the resolution floor is carried per follow; codec, source, language and ranking have
  no write for one acquisition.
- **Follow rules by criterion** (studio, director, franchise, title, IMDb id), from the first roadmap
  under his « choix du meilleur torrent selon plusieurs critères (ratio, qualité, piste audio…) »
  (2026-06-01). Missing: all of it; issue torrent-mate#193 is open.
- **« The copy taken »** — his ruling A of 2026-12-23: between two copies of one release his ranking
  chooses, and the preview shows exactly the copy that would be taken. Missing: all of it; a fixed
  order chooses today (`acquire/_dedup.py`), before the ranking.

### After the switchover — C: cross-seed, publication, download-to-seed

- **Cross-seed visible and decidable, on by default, a switch per tracker.** Built, and never run on
  a real pair: cross-seed is on for c411 alone. Missing: a second tracker switched on beside it, one
  real injection and one real refusal read on the sheet and on Trackers; the switch's default (off in
  the code, « activé par défaut » in his words) settled with him.
- **Publication on a tracker** to open a cross-seed (dictated 2026-09-27), deferred by him:
  « La publication c'est pas la priorité, on prouvera P19 quand l'app fonctionnera correctement déjà
  sur le reste » (2026-12-21). Built and unproven; missing: a draft written on c411 and read back,
  then one real publication. The act is reachable on the preprod, where uploads are switched on.
- **Download-to-seed** — the ratio module's form C, above.

### After the switchover — D: finishing

- **Système as an index page**, like a phone's settings: one line per section with its badge, each
  opening its page. Missing: the page; the split of the sections is his to give.
- **The scroll index of long lists** (letters or months, by the sort). Missing: all of it.
- **The off-catalogue « à vérifier » queue**: the « hors catalogue (n) » line under a season is
  built; missing: the Maintenance queue and its correction act.
- **The 22 duplicate groups** — « B, mais le noté pour pas l'oublier et on passera en automatique
  dessus en supprimant ce qui respecte le moins les critères de récupération de TorrentMate (format,
  qualité, langue, piste audio, encodage, ...) » (2026-10-03). The tool is built
  (`library-keep-best-copy`, a Maintenance action); missing: the pass on production's library.
- **The Plex watchlist** (and Plex sharing): the user's Plex token is kept, encrypted, for it.
  Missing: the function; nothing reads a kept token.

### After the switchover — his earlier rulings and the rest

- **The Transmission client removed** — his ruling A of 2026-12-23: « Le retirer de la v1 […] une
  petite PR de suppression après la bascule ».
- **The harness deleted** after his test (§ 4), and the dead code (about 1 700 lines with no caller)
  after the switchover.
- **The offer to enable notifications at the opening of the installed application** (his « LES
  DEUX »: the offer and the line in Profil). The line in Profil is built; the offer is not drawn.
- **A push when an item enters « À traiter »**: the type is declared and nothing sends it.
- **An analysis of the disk I/O load, prod and preprod** (noted by him for later, 2026-10). A report
  of 2026-10-02 exists outside the repository, measured on an unusual day and before the preprod
  existed; missing: a measurement on a normal day, and of the preprod.
- **Everything he reports is noted and corrected, never forgotten** (2026-09-29). The rule is
  `BUGS.md`'s (« enters here the same day, in their words »); missing: the two testers' reports left
  « taken » since October closed or entered.
- **Not asked by him, listed by the earlier sessions:** admin impersonation, deleting an account,
  pausing or stopping one download from a screen.
