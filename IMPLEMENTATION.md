# Where the product stands

The whole product on one page: what runs where, what works, what comes next, what he asked and is
still owed. The method is `docs/reference/method.md`; what is known broken is `BUGS.md`. History:
`git log -- IMPLEMENTATION.md` (the page of the previous method, with its lots K0–K9 and its dispatch
rows, is this file at `b085e2bb0`).

Written on 2026-12-25, late, against `develop` at `efddeb257`, by the session that took the work over
that day, and brought to `1bc8ed66e` on 2026-12-26, after the journeys were played. What it says of
the code was read in the code; what it says of the application is marked « played » only when a
journey was run on the real application since 2026-12-25.

## 1. Environments

| Environment | Branch | Runs | State on 2026-12-26 |
| --- | --- | --- | --- |
| prod (`tm`) | `prod` at `6fddba725` | v0, the previous application | in service; its last two hotfixes (`e0fd6e8dd`, `6fddba725`, of 2026-12-24) are merged back into `develop`, whose own code guards both cases |
| preprod (`tm-staging`) | `staging` at `1bc8ed66e` | v1 | `main` at the same commit; torrent client, four trackers, schedules and supervisor active; no follow, test torrents of earlier agents left seeding until their obligation is met |
| dev (`tm-design`) | `develop` at `1bc8ed66e` | v1 | follows `develop` at every merge; both cost limits are set in its overlay (a 1.5 GB ceiling; c411 and digitalcore in freeleech only); it holds the film of the journey of 2026-12-26, its torrent left seeding until its obligation is met, and a test set left by earlier agents |

`develop` is v1 whole: v0 is deleted from it. Production moves to v1 by the switchover, on the
operator's word, under the conditions of § 4.

## 2. What v1 holds

Everything is built except what § 5 lists: accounts and rights, the library and its index, the
acquisition model (follows, requests, search, grab), the supervisor and its pipeline (ingest, sort,
scrape, verify, dispatch, Plex check), trackers with ratio readings and seeding obligations,
cross-seed, Système and Maintenance, notifications, the reprise tool for the switchover. The contract
(`contract/openapi.json`) describes 122 operations and the server serves the 122.

Merged on 2026-12-25 after the takeover: torrent-mate#1516 (double-encoded provider texts),
torrent-mate#1460 (a journey its own triage skips is closed), torrent-mate#1494 (a withheld
replacement is said), torrent-mate#1528 (the three file-loss paths), torrent-mate#1527 (seeding
obligations judged and stamped on what is true), torrent-mate#1529 (the quality profile saves,
Réglages), torrent-mate#1533 (Système, library, add and follow-engine screens).

Merged on 2026-12-26: torrent-mate#1536 (a complete download the triage leaves alone is said),
torrent-mate#1538 and torrent-mate#1539 (what the journeys played on dev found false, by area),
torrent-mate#1537 (« Remplacer » a film the library holds, behind a confirmation), torrent-mate#1540
(the cost limits: a size ceiling and freeleech-only trackers), torrent-mate#1541 and
torrent-mate#1542 (what the second reading of the preprod found false, by area).

## 3. The journeys

The product is done when each works end to end on the preprod (§ 4, « Done »). « Played » means run
for real on the application since 2026-12-25. The ten were played end to end on dev between
2026-12-25 and 2026-12-26; « add a film » was played again on 2026-12-26 under the cost limits, from
the tap on « Ajouter » to Plex's agreement in 3 min 01 s, with one download. The preprod's screens
were then read at phone width, on 2026-12-25 at `5336d1d64` and again on 2026-12-26, once the fixes
merged until then were deployed. What these found is fixed (§ 2) or listed in `BUGS.md`; a journey's
state below is what `BUGS.md` still lists for it. Playing a journey on dev and reading the preprod's
screens is not the operator's test of the preprod, which is still to come (§ 4).

| Journey | State |
| --- | --- |
| Sign-in: password, Plex | played on dev. Left: a whole Plex sign-in played by him on the preprod; the password door answers « Identifiants invalides » to a proxy's 502 [666] |
| Add a film: search, download, filing, Plex | played on dev, the last time under the cost limits: searched, taken, downloaded, filed and confirmed by Plex. Left: the follow kept until Plex confirms is built and not played; nothing on screen says the size ceiling refused other releases, nor that the release taken was freeleech; the limits' refusal card and the freeleech-only filter are not played; « Remplacer » a held film is built (torrent-mate#1537) and not played |
| Follow a show and receive its episodes | played on dev. Left: a spin-off's release may be taken for its parent show [798]; the server still queues a search for a paused follow; the season airing rules [706] |
| Acquisition's three tabs tell the truth | played on dev. Left: two screens still addressed by a title [736, 643]; a complete download the triage keeps is said, and no act of the interface ends its request; a complete download the arrival watch will not take stays « En cours » with no reason (code, not seen); a hand pick a cost limit refuses says nothing of the limit |
| Library: browse, sheet, delete | played on dev. Left: a failed first read is drawn as an empty library [651]; the delete dialog says before the act only the seeding debts the client shows; a rescrape refuses a title differing only in form [962] |
| Trackers, ratio, seeding obligations | played on dev. Left: the date a refused deletion names is not the deadline the card serves (`BUGS.md` § 2); the ratio margin has no figure on the tracker's panel; « 0 h partagées » under an hour of seeding |
| Settings: quality profile, ranking, trackers | played on dev; both cost limits were set from Réglages and read back in the overlay. Left: a path setting is not checked where typed; a category rule's empty pattern [668]; the rubric « Comment ils sont nommés » |
| Système and Maintenance | played on dev. Left: Système's figures against Réglages and the library [760]; a prime that found nothing reads « code de sortie 1 »; what « Erreurs de code » counts (a decision); the levers and the restart say nothing, or too early [666]; the token « DRY-RUN » in a command's French output |
| Notifications | played on dev: the filing of the film of 2026-12-26 pushed to one device. Left: a scheduled job that fails pushes nothing; a push the health check sent is kept nowhere readable; a push received on his phone for a filing on the preprod (§ 5) |
| Accounts | played on dev. Left: a password change keeps sessions open [653]; « Comptes » offers a right's switch the server refuses [651] |

## 4. What comes next

The operator's rulings of 2026-12-25 (night), given in one decision round he asked for: « il nous faut
une définition of done, il faut qu'on avance, qu'on avance vite et qu'on ai un objectif de
livraison ». They are the plan; nothing is announced « ready » without the proof page below.

### Done, in two waves

His word: « 2 vagues, A puis C ».

- **Wave 1 — Saturday 2026-12-26, evening.** The ten journeys of § 3 played end to end by the session
  on dev, then read on the preprod at phone width; no known defect that loses a file or touches the
  ratio; a short list of what is left. Standing on 2026-12-26: the ten are played and the preprod
  read (§ 3); `BUGS.md` § 1 is empty; its § 2 holds two entries, one not established and one a date
  wrongly said, neither shown to spend ratio; the short list is § 3's « Left ».
- **Wave 2 — Tuesday 2026-12-29, evening.** `BUGS.md` emptied, cosmetics included.

### The proof page, at each delivery

One page per delivery: the ten journeys, each with a phone-width screenshot taken on the preprod, what
was really played, and what is left. He validates, or sends back the faulty journey.

### The switchover

His word: « B puis C, bascule dès B en production vers la v1, C dans la foulé pour finir le
travail ». No date is set: he decides once he has tested the preprod and judged it satisfactory (his
ruling of 2026-12-26: « on se fixe pas de date pour la prod »). His test of the preprod is on Sunday
2026-12-27 at 20:00, Paris. Production moves to v1 on his word, once these are delivered:

1. the two waves;
2. his test of the preprod, and his returns fixed;
3. what the switchover needs (detail in § 5, « The switchover's own needs »):
   - the encrypted backup of the secrets: **done** on 2026-12-26, an archive made on the machine and
     opened by him with his private key;
   - the settings validated on dev and the preprod carried to production's overlay, `config-prod`: the
     command is built, it runs on the day; he takes every key but c411's cross-seed and publication,
     off on the day (his ruling of 2026-12-26);
   - the data take-over's run of the day (`docs/reference/operations.md`, « The data take-over »); it was
     rehearsed on copies of his real data on 2026-12-26;
4. the measures of the ratio module's form B (§ 5, « The ratio module »): **merged**. The cost limits
   (`acquire.max_release_size_gb`, `acquire.freeleech_only_trackers`, torrent-mate#1540), the ledger and
   forecast per tracker (torrent-mate#1559), the cost of each release and the yield of each torrent
   (torrent-mate#1560). The switchover does not wait for the cost-aware ranking: his ruling of
   2026-12-26. It is turned on afterwards, tuned on production's real grabs.

Everything else he asked and is not delivered is built afterwards, on v1 in production (§ 5).

### Test downloads

- The agents' tests (1 to 2 GB in all) take first on draupnirr or v3x, and on c411 only in freeleech.
  His own tests on the preprod are free. On dev the cost limits now hold the engine to it (§ 1).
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
earlier plans; what torrent-mate#1527, #1528, #1529 and #1533 delivered since is taken out, and on
2026-12-26 what torrent-mate#1536 to #1542 delivered. A goal that is delivered, or that a later word
of his replaced, is not here.

### Before the switchover

- **v1 replaces the shipped application** — « TOUS les écrans sont à redessiner. Tous. »
  (2026-08-19). Missing: the switchover itself, and his test on Mac and Android of a working
  application; the journeys of § 3 are played on dev, not yet by him.
- **The follow module** (a followed list, detection, automatic grab of new episodes on every tracker)
  — asked on 2026-06-01. Built and wired, and its journey played on dev (§ 3); missing: the same on the
  preprod, by him (follow a show, an episode airs, it is grabbed, filed, seen in Plex).
- **Plex sign-in** — « je peux pas me connecté avec le SSO plex, c'est un bug » (2026-12-23). Missing:
  one whole sign-in played by him on the preprod. (A Plex server that is not configured is said in
  its own words since torrent-mate#1550.)
- **A push on his phone for a real filing on the preprod** — « quand ce sera prêt, pour le test, sur
  staging, tu pourrais m envoyer une notification à travers justement l app de staging, une
  notification push » (2026-12-23). The sender is merged (torrent-mate#1445); missing: the push
  received, which needs the FCM service-account file in the preprod's environment.
- **Three isolated environments, each wholly functional** (delete, add, pipelines, watcher, purge) —
  his order of 2026-12-12. Missing: the dev supervisor declared in a committed PM2 file; the journeys
  played on the preprod.
- **The pipeline's states readable per medium, each with a clear French label.** Built: each of the ten
  steps has its words on the run's page and stands under exactly one word of the card's ladder (a test
  reads the steps from the engine). The final name is given by the identification step, so the ladder's
  rung reads « identifié et renommé ». Missing: each state read on the real application at phone width.
- **Nothing silent**: every skip, wait, deferral and error shown with its reason. Built: the follow and
  the card say why a request still waits after a grab that took nothing (torrent file not downloaded,
  client that refused it, identifier refused, nobody sharing it…), after a download that disappeared, and
  after a stalled one replaced; a paused follow says only its pause. Left: a request whose stored criteria
  cannot be read goes back to the queue with a log line alone (a damaged store, never seen).
- **The interface reflects the real state of the data**, with an executable cross-check at zero
  anomaly. Two read-only checks: `scripts/check-acquisition-coherence.py` (requests) and
  `scripts/check-library-coherence.py` (staging area and library). Both read zero anomaly on the dev's
  and the preprod's stores on 2026-12-26. Nothing schedules them; missing: one run on the preprod right
  before he tests.
- **A confirmed replacement of a film the library holds.** The act is built, contract, server and
  screen (torrent-mate#1537); missing: it played on the running application. A film's follow ends once
  the film is confirmed in Plex (his ruling of 2026-09-15), its card staying visible until then; the
  same wait is still to be seen on the real application.
- **The manual check of new episodes says « X détectés, Y disponibles, Z récupérés » or the real
  error.** Built: a tap detects, then searches and takes at once what it has just detected and nothing
  else (his ruling of 2026-12-26), under the scheduled passes' own limits; the figures fill in while it
  goes and its end says why something was not taken. The scheduled detection only detects. Missing: a tap
  played on the running application.
- **No library medium without a provider id; delete by id only; a duplicated id refused until
  settled.** Built: the Médiathèque lists the ids several folders hold and settles each (« keep this
  one » through the ordinary deletion, or « this is another medium »). Missing: production's one such id
  settled by him; the repair command (`library-idless`) on production's library, which waits for v1 there
  (its rows, read on 2026-12-26, all carry an id; its dry run on dev finds none without one).
- **Accounts, profiles and rights.** Built: an account reads and settles its own acquisitions only, in the
  lists, the counts, the suggestions and the pushes, an Admin all of them; an Admin deletes an account.
  Missing: the journey played with an account that is not Admin.
- **French-only releases** (ruling of 2026-12-23): the filter is built, and a VOSTFR exception is asked
  for one acquisition on its quality screen, French releases still ranked first; its card says it.
  Missing: a one-off season request of a show nobody follows has no quality screen, so no exception.
- **The switchover's own needs:**
  - *Settings carried to production* — his word of 2026-12-23, as recorded: the dev configuration
    follows on staging, and on to prod at the switchover. Built: `scripts/switchover_settings.py` shows
    each key that differs and checks the secrets file by name, and carries them on the day alone; the
    day's table of steps, with `torrents adopt --apply` for the tags of his legacy torrents (his ruling A
    of 2026-12-08), is in `docs/reference/operations.md`, « The switchover ». c411's cross-seed and
    publication stay off on the day; the cross-seed engine is tried on the preprod right after, then
    proposed (his ruling of 2026-12-26). Missing: the run of the day.
  - *What stands in the way of the promotion* (read on 2026-12-26): v1's clone is built on an older
    commit than `staging`'s; the day's order rebuilds it.
  - *Data take-over* (follows with their profiles, open and abandoned asks with the releases tried,
    seeding obligations and ratio states, cross-seed history, the destructive journal; the index
    rebuilt by a full scan). Rehearsed on 2026-12-26 on copies of production's stores: the six families
    carried, save the closed requests for media the library owns or that no follow asks for, which stay
    behind; a second run changes nothing, a killed run is run again, the undo and the way back come
    back; `reprise --verify` checks it and `--undo` takes it back. Missing: the run of the day, whose
    order is in `docs/reference/operations.md`, « The data take-over ».
  - *Backup* (daily snapshots, weekly copy, an encrypted archive of the secrets — his ruling B of
    2026-12-21). The snapshots and the weekly copy run on the machine. The scripts are versioned
    (`tm-data-snapshot.sh`, `tm_snapshot_check.py`, `tm_secrets_backup.py`; `operations.md`, « The
    backups »). The first archive of the secrets was made and opened with his key on 2026-12-26.
  - *digitalcore in production* — « 2 nouveaux trackers : https://torr9.net/ et
    https://digitalcore.club/ » (2026-06-01). On in dev and on the preprod; it reaches production
    with v1. His later word (2026-10-04) says its releases rarely hold French audio, so the language
    filter refuses most of them.
- **The ratio module, form B** — below: its parts 1, 2 and 4 are merged; its part 3, the cost-aware
  ranking, is not awaited.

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
These cost limits (torrent-mate#1540) are the module's first brick. The ceiling was seen at work on a
real search on dev on 2026-12-26; the freeleech-only filter and the limits' refusal card were not
(`BUGS.md` § 3).
The ledger per tracker is the second (`personalscraper/app/trackers/ledger.py`): `acquire.db` keeps
one row per tracker and Paris day (`tracker_day`, migration 053), folded from the hourly readings before
they are pruned at thirty days. The account's volumes are never presented as one environment's: the
three environments and the torrents added by hand share it.
The ratio cost of each release and the yield of each torrent are measured and shown (form B, points 2
and 4 below); they decide nothing. Nothing downloads to seed. The module left the plans
on 2026-12-15 (torrent-mate#1304); the issues torrent-mate#173, torrent-mate#175 and torrent-mate#176
are still open.

- **Form B** — pilot, and spend less. Parts 1, 2 and 4 are merged (torrent-mate#1559,
  torrent-mate#1560); part 3 comes after the switchover:
  1. built: the ledger per tracker — upload and download by day, the trend with the period it rests on,
     the room before each threshold (his alert, the account's floor, the target) and the date each is
     crossed at the present rate; on the tracker's panel (`readTrackerLedger`) and by `seed ledger`.
     Missing: its reading on the preprod against real accounts;
  2. the ratio cost of each release (its size times the tracker's download factor), stored on the
     candidate and on the grab, and shown; the counted download by environment (prod, preprod, dev).
     **Built**: the factor each tracker states (digitalcore states a flag only), unknown where it states
     none; fixed on the grab at the take (`grab_cost`, migration 054); on the release picker, the
     journey, the torrent's panel; the counted download of the environment's own grabs over 7
     and 30 days on the tracker's panel, dated from the start of the recording;
  3. **after the switchover** (his ruling of 2026-12-26: the switchover does not wait for it): the
     ranking that counts the cost (freeleech first, the most comfortable tracker, the smallest release
     the quality profile accepts), tuned on production's real grabs as part 2 records them, then turned
     on;
  4. the yield of each held torrent (upload gained per GiB kept), sampled by the seed sweep and kept
     after the torrent's removal. It sees production's torrents only once v1 runs there. **Built**: one
     figure a day per torrent (`torrent_upload`, `torrent_upload_day`, migration 054; the days kept 90
     days, a removed torrent two years), the yield since the add and over the last 7 days on the
     torrent's panel, « pas assez de relevés » under a day of history.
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
- **Not asked by him, listed by the earlier sessions:** admin impersonation,
  pausing or stopping one download from a screen.
