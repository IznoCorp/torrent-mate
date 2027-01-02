# Where the product stands

The whole product on one page: what runs where, what works, what comes next, what he asked and is
still owed. The method is `docs/reference/method.md`; what is known broken is `BUGS.md`. History:
`git log -- IMPLEMENTATION.md` (the page of the previous method, with its lots K0–K9 and its dispatch
rows, is this file at `b085e2bb0`).

What it says of the code was read in the code or in the pull request that brought it; what it
says of the application is marked « played » only when a journey was run on the real application since
2026-12-25.

## 1. Environments

| Environment | Branch | Runs | State |
| --- | --- | --- | --- |
| prod (`tm`) | `prod` at `6fddba725` | v0, the previous application | in service; its last two hotfixes (`e0fd6e8dd`, `6fddba725`, of 2026-12-24) are merged back into `develop`, whose own code guards both cases |
| preprod (`tm-staging`) | `staging` | v1 | takes `develop` at each delivery; emptied on the operator's order on 2026-12-28, he fills it by his own requests |
| dev (`tm-design`) | `develop` | v1 | follows `develop` at every merge; the size ceilings are the code's (3, 15 and 50 GB); a list of trackers taken in freeleech only is set in its overlay |

The commit v1 serves is read on the environment itself, `buildCommit` of `/api/v1/health`; what waits for the next
delivery is `git log origin/staging..origin/develop`.

`develop` is v1 whole: v0 is deleted from it. Production moves to v1 by the switchover, on the
operator's word, under the conditions of § 4.

## 2. What v1 holds

Everything is built except what § 5 lists. The contract (`contract/openapi.json`) describes 175
operations and the server serves them all. This is what a person can do on `develop` and on the preprod.

**Ask for a medium.**

- Follow a film or a show, or ask for one season, from the search, a suggestion or a media sheet. Every
  tracker is searched before a search concludes, under the spellings a release name uses.
- Choose for one title what it changes in the quality profile: minimum resolution, sources, codecs and
  French tracks it keeps to, what comes first, a VOSTFR exception. The change holds for that title alone; the
  general profile (1080p or better, every source, H.265 then H.264) is edited in « Réglages ».
- Pick a release by hand, with its ratio cost shown. A film whose releases state no year is kept for a pick
  when another film bears its title.
- Read why a request waits: a tracker silent, a key refused, no seeders, the size ceiling, freeleech only,
  only the copy already held.
- Follow a show after asking one of its seasons: the request joins the follow, and « Abandonner la demande »
  never ends a follow. A request left by a removed follow is ended from its card.
- Follow what somebody else follows: one follow, several followers, one copy in the highest quality asked.
  It pauses once all of them paused it, and who leaves takes only themselves off.
- Have a season with no pack taken episode by episode, in the same search.
- Leave the follows without an act: an ended show held whole leaves, and so does one between two seasons, a
  month after its last episode when none is announced. Its new season is proposed once, in « Découvrir ». A
  follow silent for two years asks, in « À traiter », whether to keep it.

**Find something to watch.**

- « Découvrir », as a list, posters or a pile of cards: suggestions drawn from what the account watched on
  Plex, from the library and from its own follows, its Plex list apart, the new seasons apart. « Passer »
  goes to the next title and refuses nothing, « Pas intéressé » takes the title away for that account alone.
- Open a person, a studio, a channel or a saga from a media sheet: its titles, those held marked, with their
  filters. Only a medium is followed from there.

**See what Plex plays.**

- « Lecture »: what plays now and its history, for who holds `playback.view` (the Admin by default).
- The remote control of the televisions, on by default, for who holds `playback.command` (the household and the
  Admin by default): play, pause, seek, volume, language and subtitles, the next episode, a queue, « Lire sur »
  from a sheet. No command has yet been given to a real television (§ 5).

**Follow a medium to its place.**

- Read each step on its card, the copy to the disk included: how much, onto which disk, the time left, and
  « nothing copied since » when it stalls.
- Act without being told « busy »: a deletion, an act on a staged medium, its undo, an abandon and the answer
  to a Plex match say « En file », can be taken back while they wait, and say how they ended.
- Answer what stopped a journey, with its reason: choose the identity, type the year of a film no source
  dates or correct the one typed, relaunch, set aside. « Relancer » says whether something keeps it from
  starting. A step cut short by a restart finds its folder again.
- Have the episodes that verified filed while the others stay in the staging with their own card, an
  episode nothing knows included, whether a torrent brought them or a folder dropped by hand.
- Identify a show by hand beside a staged folder of the same show: the two are joined, no file replaced.
- Be told that Plex has not recognised a film, rather than that it matched another one, and check again,
  confirm or correct from the card. A check under way says since when, and when its answer comes at the latest.
- Leave the page after a choice, a check or a relaunch: a choice said taken is sent all the same, and the
  outcome is said on return.
- See, before a staged show is deleted or set aside, every video its folder holds. An account that may not see
  the others' acquisitions is told that some are theirs, and is refused the act.

**Look after the library.**

- Browse it with an index beside each long list (a table with sortable columns on a desktop), open any
  medium's sheet, delete one after a confirmation.
- Correct a film or a show wherever it stands, staged, under way or filed. Only the choice changes anything;
  a refused or failed correction says why and can be made again. The sheet, the images, the folder, the subtitles, the
  index, Plex, its torrent and what is published of it then name one medium, and a file a person put there stays.
- Read a download by what it holds when it is not what was asked for, the request said beside it.
- Pause or resume a show's follow from its sheet.
- Read the quality of a medium as soon as it is filed, so that « Remplacer… » compares with it.
- Settle the ids several folders hold.
- In Maintenance, answer « Épisodes hors catalogue »: say a file is right, or rename it as another episode
  of its show or of another one, every new name shown first, with an undo for thirty days. A file that holds
  several episodes keeps them all. A video filed under its raw name is listed there.
- Empty the quarantine, each entry with its size, its origin and what keeps it.
- Read a maintenance run in words, a trial and a check that found something told apart from a failure.

**Keep the ratio.**

- Read each tracker's ledger, room and forecast, the cost of each release and the yield of each torrent.
- Read every seeding obligation: kept, met, or broken with its cause. Files deleted by hand break it until
  the client seeds them again.
- Rely on the obligation following its torrent when a staged folder is renamed, merged in part, or was
  added by hand: the library folder is then refused to a deletion while its seeding is owed. A cross-seed
  owes nothing of its own, and says where it comes from.
- Let RWK (Ratio Warm Keeper) download free releases to seed them, tracker by tracker, under a disk ceiling:
  off, in trial (it says what it would take), or automatic.

**Run the server.**

- Sign in by password or with Plex, under a role whose rights are set on the Comptes page. What an account
  may not do is not drawn for it.
- Read and pilot the runs and schedules in Système, and pause the filing.
- Change the settings from Réglages, told of a restart only when one is owed.
- Receive a push: a filing, an item that waits for a hand (« À traiter »), an obligation broken, a job
  that fails. From 22:00 to 8:30 only three emergencies ring; the rest arrives grouped at 8:30.

## 3. The journeys

The product is done when each works end to end on the preprod (§ 4, « Done »). « Played » means run
for real on the application since 2026-12-25. The ten were played end to end on dev between
2026-12-25 and 2026-12-26, then rehearsed there at phone width on 2026-12-27, slow and refused answers
included, and read on the preprod the same day. Replays on dev and on isolated copies of the preprod's data
followed on 2026-12-28, and dev was replayed whole on 2027-01-02 as the Admin, a member and a guest, at 390 and
1440, without a download, a search or a grab; what they found is fixed, save what `BUGS.md` and § 4 name. None
of this is the operator's own test of the preprod (§ 4). The table says what no session is recorded to have played for
real. Where it says « on stand-ins », the act is played by `tests/app_e2e` from the tap to what every screen says at
its end, on the built application and the real server, with invented stores, torrent client, trackers, providers and
Plex (2027-01-02).

| Journey | Not played for real |
| --- | --- |
| Sign-in: password, Plex | nothing: he played and validated the Plex sign-in on the preprod on 2026-12-26 |
| Add a film: search, download, filing, Plex | played whole on dev; « Remplacer » a held film; on stand-ins only: a film refused by the size ceiling or the freeleech-only list |
| Follow a show and receive its episodes | played on dev; an episode that airs, is taken, filed and seen in Plex on the preprod (on stand-ins only) |
| Acquisition's three tabs tell the truth | « Vérifier maintenant » against real trackers; on stand-ins only: the removal of a running download |
| Library: browse, sheet, delete | played on dev; on stand-ins only: a deletion after an NFO corrected outside the application |
| Trackers, ratio, seeding obligations | on stand-ins only: a change of a tracker's switch or threshold from its panel |
| Settings: quality profile, ranking, trackers | on stand-ins only: a secret written or removed from its panel |
| Système and Maintenance | on stand-ins only: the maintenance commands other than « Indexer la médiathèque » |
| Notifications | a push received on his phone for a filing on the preprod (§ 5) |
| Accounts | read on dev as a member and as a guest (2027-01-02); a real person's sign-in with such a role on the preprod |
| « Découvrir », explorations, « Lecture » | read on dev; a person's own Plex list (empty there); a saga's page |
| RWK | read on dev, off there; on stand-ins only: a take, by hand and by the automatic pass, to the end of its seeding |

## 4. What comes next

The operator's rulings of 2026-12-25 (night), given in one decision round he asked for: « il nous faut
une définition of done, il faut qu'on avance, qu'on avance vite et qu'on ai un objectif de
livraison ». They are the plan; nothing is announced « ready » without the proof page below.

### Done, in two waves

His word: « 2 vagues, A puis C ».

- **Wave 1 — delivered on Saturday 2026-12-26.** The first ten journeys of § 3 played end to end by the session
  on dev, then read on the preprod at phone width; no known defect that loses a file or touches the ratio.
- **Wave 2 — brought forward from Tuesday 2026-12-29 to Sunday 2026-12-27, 20:00**, for his test of the
  preprod in real conditions. `BUGS.md` was emptied, cosmetics included, on 2026-12-28 (torrent-mate#1584);
  what was found since and is still open is there.

### The proof page, at each delivery

One page per delivery: the journeys of § 3, each with a phone-width screenshot taken on the preprod, what
was really played, and what is left. He validates, or sends back the faulty journey.

### The switchover

His word: « B puis C, bascule dès B en production vers la v1, C dans la foulé pour finir le
travail ». No date is set: he decides once he has tested the preprod and judged it satisfactory (his
ruling of 2026-12-26: « on se fixe pas de date pour la prod »). A finished lot goes to the preprod at
once, without waiting for his test (`docs/reference/method.md`, « One replay for a group »). Production
moves to v1 on his word, once these are delivered:

1. the two waves;
2. his test of the preprod, and his returns fixed;
3. what the switchover needs (detail in § 5, « The switchover's own needs »):
   - the encrypted backup of the secrets: **done** on 2026-12-26, an archive made on the machine and
     opened by him with his private key;
   - the settings validated on dev and the preprod carried to production's overlay, `config-prod`: the
     command is built, it runs on the day; he takes every key but c411's publication, off on the
     day (his ruling of 2026-12-26), and cross-seed and RWK (Ratio Warm Keeper) go on with it if he has
     validated them on the preprod (his ruling of 2027-01-01);
   - the data take-over's run of the day (`docs/reference/operations.md`, « The data take-over »); it was
     rehearsed on copies of his real data on 2026-12-26;
4. the measures of the ratio module's form B (§ 5, « The ratio module »): **merged**. The cost limits
   (the size ceilings, `acquire.freeleech_only_trackers`, torrent-mate#1540), the ledger and
   forecast per tracker (torrent-mate#1559), the cost of each release and the yield of each torrent
   (torrent-mate#1560). The switchover does not wait for the cost-aware ranking: his ruling of
   2026-12-26. The cost-aware ranking is built and stays off (`acquire.prefer_low_ratio_cost`): a free release goes
   before a better counted one, within the quality profile
   ([his ruling of 2026-12-31](docs/reference/rulings/free-within-the-profile-2026-12-31.md)).

### What is left before the switchover

What the session still finishes before it proposes the switchover to him. His own
conditions are the four above; items 1 and 2 are of the groups he ordered after the switchover (below),
built ahead of it.

1. The play of the correction of an episode to another show, on tm-design.
2. The 22 duplicate groups of production's library.
3. The rehearsal of the switchover on a copy of production's data, replayed on the commit that will be
   deployed. The last one, with what the preprod holds carried along, is torrent-mate#1852's.

What he asked and is in neither list is built afterwards, on v1 in production (§ 5).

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

He ticked the four groups; none is dropped (detail in § 5):

- **A** — never « busy », and the dispatch readable during the copy: delivered; what a journey
  or a run holds waits its turn, the filing outside the media, its undo and the Plex answer included.
- **B** — the quality profile per acquisition: delivered (torrent-mate#1593), for a season asked once
  included.
- **C** — cross-seed and the publication on c411 played for real. The download-to-seed class is built: it is
  RWK.
- **D** — finishing: the scroll index and the queue of off-catalogue episodes are delivered
  (torrent-mate#1596, torrent-mate#1595, torrent-mate#1606). Owed: the 22 duplicate
  groups.

## 5. Asked by the operator, not yet delivered

One line per goal: the goal, his words with their date where a document quotes them, what is missing.
Read in the code at `143e3897b` on 2026-12-25 against every request found in his documents and in the
earlier plans; what was delivered since is taken out, last on 2027-01-02. A goal that is delivered, or that a later word
of his replaced, is not here.

### Before the switchover

- **v1 replaces the shipped application** — « TOUS les écrans sont à redessiner. Tous. »
  (2026-08-19). Missing: the switchover itself, and his test on Mac and Android of a working
  application; the journeys of § 3 are played on dev, not yet by him.
- **The follow module** (a followed list, detection, automatic grab of new episodes on every tracker)
  — asked on 2026-06-01. Built and wired, and its journey played on dev (§ 3); missing: the same on the
  preprod, by him (follow a show, an episode airs, it is grabbed, filed, seen in Plex).
- **A push on his phone for a real filing on the preprod** — « quand ce sera prêt, pour le test, sur
  staging, tu pourrais m envoyer une notification à travers justement l app de staging, une
  notification push » (2026-12-23). The sender is merged (torrent-mate#1445); missing: the push
  received, which needs the FCM service-account file in the preprod's environment.
- **Three isolated environments, each wholly functional** (delete, add, pipelines, watcher, purge) —
  his order of 2026-12-12. Missing: the journeys played on the preprod.
- **The pipeline's states readable per medium, each with a clear French label.** Built: each of the ten
  steps has its words on the run's page and stands under exactly one word of the card's ladder (a test
  reads the steps from the engine). The final name is given by the identification step, so the ladder's
  rung reads « identifié et renommé ». Each of the 66 states was read on the built application and the real
  v1 server at 390 and 1440 px, in French and English (2027-01-02, invented stores). Missing: nothing in the code.
- **Nothing silent**: every skip, wait, deferral and error shown with its reason. Built: the follow and
  the card say why a request still waits after a grab that took nothing (torrent file not downloaded,
  client that refused it, identifier refused, nobody sharing it…), after a download that disappeared, and
  after a stalled one replaced; a paused follow says only its pause. Left: a request whose stored criteria
  cannot be read goes back to the queue with a log line alone (a damaged store, never seen).
- **The interface reflects the real state of the data**, with an executable cross-check at zero
  anomaly. Two read-only checks: `scripts/check-acquisition-coherence.py` (requests) and
  `scripts/check-library-coherence.py` (staging area and library). The first learned four more anomalies on
  2026-12-28, found by hand on the preprod's data and fixed since (torrent-mate#1625,
  torrent-mate#1636). The nightly `coherence-check` job runs both and Système says what it found
  (`docs/reference/operations.md` « Scheduling »). It reads no library disk: the library check's rules
  about files and filed folders are only run by hand. Both were run on the preprod at each delivery of
  the night of 2027-01-02, with no anomaly.
- **A confirmed replacement of a film the library holds.** The act is built, contract, server and
  screen (torrent-mate#1537), played whole on the built application, from the tap to Plex's answer
  (`tests/app_e2e/test_replacement_played.py`). A film's follow ends once the film is confirmed in Plex (his
  ruling of 2026-09-15), its card staying visible until then, read in the same play. Missing: one real film
  replaced on the preprod.
- **The manual check of new episodes says « X détectés, Y disponibles, Z récupérés » or the real
  error.** Built: a tap detects, then searches and takes at once what it has just detected and nothing
  else (his ruling of 2026-12-26), under the scheduled passes' own limits; the figures fill in while it
  goes and its end says why something was not taken. The scheduled detection only detects. The tap is played
  on the built application, its figures and its real error read (`tests/app_e2e/test_act_check_now.py`).
  Missing: nothing in the code.
- **No library medium without a provider id; delete by id only; a duplicated id refused until
  settled.** Built: the Médiathèque lists the ids several folders hold and settles each (« keep this
  one » through the ordinary deletion, or « this is another medium »). Missing: production's one such id
  settled by him; the repair command (`library-idless`) on production's library, which waits for v1 there
  (its rows, read on 2026-12-26, all carry an id; its dry run on dev finds none without one).
- **Accounts, profiles and rights.** Built: an account reads and settles its own acquisitions only, in the
  lists, the counts, the suggestions and the pushes, an Admin all of them; an Admin deletes an account. Played
  on dev as a member and as a guest. Missing: the same by a real person on the preprod.
- **Shows between two seasons** — his rulings of 2027-01-02
  ([`shows-between-seasons-2027-01-02.md`](docs/reference/rulings/shows-between-seasons-2027-01-02.md)). Built.
  Missing: his answers on examples, which settle which seasons already out are worth proposing; until then the
  rule is the four constants of `new_seasons.py`.
- **The remote control of Plex** — « on lance maintenant ! » (2027-01-01). The drawing he chose is delivered
  (torrent-mate#1855), on by default (`playback.remote`), built against a fake server
  (`docs/reference/plex-playback-api.md`, « The remote »). Missing: a command given to a real television; dev and
  the preprod command none until their devices are listed (`playback.remote_devices`).
- **French-only releases** (ruling of 2026-12-23): the filter is built, and a VOSTFR exception is asked
  for one acquisition on its quality screen, French releases still ranked first; its card says it.
- **The switchover's own needs:**
  - *Settings carried to production* — his word of 2026-12-23, as recorded: the dev configuration
    follows on staging, and on to prod at the switchover. Built: `scripts/switchover_settings.py` shows
    each key that differs and checks the secrets file by name, and carries them on the day alone; the
    day's table of steps, with `torrents adopt --apply` for the tags of his legacy torrents (his ruling A
    of 2026-12-08), is in `docs/reference/operations.md`, « The switchover ». c411's publication
    stays off on the day; cross-seed and RWK, on in the preprod since 2027-01-01, are carried if
    he has validated them and says nothing else (his ruling of that day). Missing: the run of the day.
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

What exists: the hourly reading of each account (ratio, volumes, points, hit-and-run count), its points on the
Trackers page in the tracker's own unit (c411's Zen and what a week earned, v3x's tokens and their hourly
rate; shown, never spent), a standing per tracker (under the floor, under the target, comfortable), freeleech first between two
copies of one release, a ranking criterion on the tracker's standing that no configuration names.
Two hard limits bound what a grab may cost: a size ceiling for an episode, a film and a season (3, 15 and 50 GB,
[his ruling of 2026-12-30](docs/reference/rulings/size-ceilings-2026-12-30.md)) and the trackers taken in freeleech only
(`acquire.freeleech_only_trackers`); the stored candidate keeps whether its tracker states it freeleech.
These cost limits (torrent-mate#1540) are the module's first brick. The ceiling was seen at work on a
real search on dev on 2026-12-26; the freeleech-only filter and the limits' refusal card were not.
The ledger per tracker is the second (`personalscraper/app/trackers/ledger.py`): `acquire.db` keeps
one row per tracker and Paris day (`tracker_day`, migration 053), folded from the hourly readings before
they are pruned at thirty days. The account's volumes are never presented as one environment's: the
three environments and the torrents added by hand share it.
The ratio cost of each release and the yield of each torrent are measured and shown (form B, points 2
and 4 below); they decide nothing by themselves. What downloads to seed is RWK, form C below. The issues
torrent-mate#173, torrent-mate#175 and torrent-mate#176 are still open.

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
- **Form C** — his original request, a class « downloaded to seed »: **built**, ahead of the switchover, as RWK
  (Ratio Warm Keeper, `personalscraper/app/trackers/ratio_pass.py`, job `rwk`). It takes free releases alone, on
  c411, v3x and draupnirr, each switched on apart with its number a day, under a disk ceiling shared by every
  environment (100 GiB by default) and a floor of free space; each torrent is owed its tracker's seeding like
  any other. Off by
  default (`rwk.mode`); on in the preprod since 2027-01-01. Missing: its yield read over weeks on real
  accounts, then his word for production.

### After the switchover — B: the copy taken

- **« The copy taken »** — his ruling A of 2026-12-23: between two copies of one release his ranking
  chooses, and the preview shows exactly the copy that would be taken. Built (`CopyChoice`,
  `acquire/_dedup.py`): the ranking's own score, then freeleech, the shorter seeding time, the
  tracker's priority and the seeders; a copy nobody seeds comes last. Missing: nothing in the code;
  each environment's tracker weights are his (preprod still puts c411 first).

### After the switchover — C: cross-seed, publication, download-to-seed

- **Cross-seed visible and decidable, on by default, a switch per tracker.** Built, and on in the preprod for
  c411, draupnirr and v3x. Missing: one real injection and one real refusal read on the sheet and on
  Trackers; each tracker's default (off in the code, « activé par défaut » in his words) settled with him.
- **Publication on a tracker** to open a cross-seed (dictated 2026-09-27), deferred by him:
  « La publication c'est pas la priorité, on prouvera P19 quand l'app fonctionnera correctement déjà
  sur le reste » (2026-12-21). Built and unproven; missing: a draft written on c411 and read back,
  then one real publication. The act is reachable on the preprod, where uploads are switched on.
- **Download-to-seed** — RWK, the ratio module's form C, above.

### After the switchover — D: finishing

- **The correction of an off-catalogue episode to another show**: built (Maintenance, « Épisodes hors
  catalogue »), to a show the library holds or one it does not (its folder made by the filing's own
  functions), with its undo. Missing: its play on tm-design and the preprod.
- **The 22 duplicate groups** — « B, mais le noté pour pas l'oublier et on passera en automatique
  dessus en supprimant ce qui respecte le moins les critères de récupération de TorrentMate (format,
  qualité, langue, piste audio, encodage, ...) » (2026-10-03). The tool is built
  (`library-keep-best-copy`, a Maintenance action); missing: the pass on production's library.
- **Plex sharing**: the user's Plex token is kept, encrypted, for it. The watchlist is read and offered in the
  account's suggestions; following it by itself is not built.

### After the switchover — his earlier rulings and the rest

- **An analysis of the disk I/O load, prod and preprod** (noted by him for later, 2026-10). A report
  of 2026-10-02 exists outside the repository, measured on an unusual day and before the preprod
  existed; missing: a measurement on a normal day, and of the preprod.
- **An account's ratio kept up** (torrent-mate#173) — the account's figures are read and
  RWK takes free releases. Missing: his choice whether RWK stops once a tracker stands at its target, and whether
  each tracker gets its own disk ceiling besides the shared one; no reading from the client replaces a missing
  one from the tracker.
- **One disk budget for everything** (torrent-mate#174) — the library disks, the staging area and RWK each hold
  their own floor or ceiling. Missing: one authority that reads the free space for them all, a filing going
  before what downloads to seed.
- **RWK making room by itself** (torrent-mate#175) — nothing is removed before its seeding time, and nothing is
  removed by RWK at all. Missing: his word for a removal without a gesture, the least profitable first, through
  the deletion authority (`docs/features/rwk/DESIGN.md`, « When it is full »).
- **A page of the verify checks** (torrent-mate#187) — « Maintenance » runs the library's validation whole. Missing:
  the checks listed, one run by itself, its results read; a page he has not seen drawn.
- **A tracker or provider order changed without a restart** (torrent-mate#188, torrent-mate#191) — what only a
  search or a grab reads applies at the next pass; the web and the supervisor take the rest at a restart, asked
  from the settings. Missing: a swap inside a running process, and his word that the restart is not enough.
- **The library renewed by itself** (torrent-mate#194) — the recommendations of better copies are listed and
  downloaded by nothing. Missing: his choice that such a download may start alone, since it spends his ratio and
  replaces a file, and under what limits.
- **A model helping to settle what is left to a person** (torrent-mate#195) — an ambiguous match, an
  inconsistency, never acting alone. Missing: everything, and his choice of a model run here or elsewhere.
- **Not asked by him, listed by the earlier sessions:** admin impersonation,
  pausing one download from a screen.
