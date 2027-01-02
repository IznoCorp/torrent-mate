# RWK, the Ratio Warm Keeper: design

Status: steps 0 to 4 are written in the server (the separation, the read tab, the trial and the downloads). **It all
arrives off**: nothing searches and nothing downloads until a person with `trackers.control` turns it on or taps, in
the page. RWK is the ratio module's form C (`IMPLEMENTATION.md`, « The ratio module »).

## What the operator said

2026-12-31, verbatim:

> Les téléchargements du système de ratio ne doivent pas se mélanger avec le reste des téléchargements (ne pas être vu
> dans les suivis, ni entre les environnements ils leurs faut un tag particulier et différents par environnement. Et un
> module de suivis des téléchargements pour ratio RWK (Ratio Warm Keeper) ?

> Profitez au max du freeleech des trackers pour mettre en place le warm keep. Et définir une limite d'espace disque
> utilisable par le module tout trackers confondu. Qu'on fixe a 100Go pour l'instant (configuration dans le module RWK
> de torrentMate)

What this settles: freeleech first, one disk ceiling for all trackers together, 100 GB, changed in the RWK module;
its own tag per environment; its own screen.

2027-01-02, asked whether it stops once a tracker stands at its target, verbatim:

> On s'arrête pas y'a pas de limite haute au ratio, plus on à de ratio mieux c'est !

So nothing but the room and the daily number ends a pass (torrent-mate#173, closed).

The same day, to « may steps 1 and 2 be written before the switchover, arriving switched off? »:

> 1. Oui 2. Il ne sont pas dans la documentation du projet TorrentMate ? J'ai deja tout fournit

So steps 1 and 2 are written now, and merged after the switchover. The trial and the downloads (steps 3 and 4) keep his
rulings of 2026-12-25 and 2026-12-26: after the switchover, on his word.

2027-01-01, noon, verbatim:

> Draupnirr et v3x sont en freeleech. Est-ce que tu le vois bien ? Il faut en profiter et le rentabilisé pour les tests
> (tu peux télécharger sur les 2 trackers ce que tu veux pour tes test) et pour tester/rentabilisé le ratio (via le
> nouveau module RWK)

What this settles: v3x and draupnirr come first; RWK is turned on for them soon after it reaches the preprod. The
trial and the downloads no longer wait for the switchover (the same day he asked for everything he can test on the
preprod, RWK named).

## What it does

RWK downloads small, rarely seeded releases that are free at that moment, and keeps them seeding for the points and
the upload they bring. Its torrents are never media: never filed, never sent to Plex, never matched to a follow.

## Separation

Two protections, so that losing one is not enough to file an RWK torrent.

1. **The tag.** One per environment, set in the torrent scope and never written in code: `rwk-prod`, `rwk-preprod`,
   `rwk-dev`, beside the instance's own tags. It is not `seed-only`, which cross-seeds carry. Until v1 replaces v0 in
   production, `seed-pure` is added too: it is the only mark v0 skips.
2. **The folder.** An arrival folder of its own (`rwk.download_dir`). The configuration refuses one that meets the
   completed downloads or the staging area.

`triage_skip_reason` (`api/torrent/_base.py`) gains one reason, `ratio`. That covers the ingest, the sort, the
watcher, the deferred listing, the cross-seed sources and the publication. These readers do not go through it and are
changed one by one, each with a test:

| Reader | What holds |
| --- | --- |
| `app/supervisor/watching.py` | not counted among the moving downloads; the rates event stays, for RWK's own tab |
| `app/tunnels/kernels.py`, `read_model.py` | never taken up as a journey: kept for seeding |
| `acquire/_reswitch.py` (`_KEPT_MARKS`) | a slow one is never replaced nor counted |
| `acquire/obligation_backfill.py` | its obligation is written; its files are never tied to a library folder |
| `acquire/preprod_purge.py` | the purge of the preprod's downloads leaves it |
| `app/trackers/downloads.py` | on the Trackers page, with the origin `ratio`; the « Torrents » tab leaves it out |
| `app/handover/carry.py` | the preprod's are not carried to production, and the handover says so |

With no `ratio_tag` set and no `rwk-*` torrent in the client, every reader answers as before. A torrent whose tags
cannot be read is never taken for RWK's.

**Never separated:** the seeding obligations and the deletion authority. An RWK torrent owes its seed time like any
other; hidden from a screen never means missing from the register.

## Taking the freeleech

- **The rule.** A release is taken only when its tracker states that it costs nothing: its row states a factor of
  exactly 0. A factor that is absent, or 0.5, is not free. A freeleech of the whole site or account that only an
  account answer states is not read: such a tracker's rows state the factor themselves.
- **Checked twice**: at the search, and again right before the download is added, by listing the tracker again. A
  release no longer listed, or no longer free, is not added.
- **Free is not without debt.** v3x asks 48 h of seeding within 14 days, freeleech included, and three failures
  block every download; draupnirr and digitalcore also keep their rule under freeleech. The obligation is written in
  the register **before** the client is given the torrent, and the torrent is added with no ratio or time limit, so
  the client's global limits never pause or remove it. A tracker with a broken obligation not yet seen gives nothing
  more (« Vu » on its card lifts it). A tracker with no written rule gives nothing.
- **Nothing automatic removes or pauses it.** The triage, the cross-seed, the publication, the dead-download
  replacement and the preprod's purge all leave a `rwk-*` torrent alone (« Separation »); only a person removes it.
- **What it costs is recorded as 0**, stated.

## Choosing

A pass asks each switched-on tracker for its newest releases, **one request per tracker**: v3x, up to 500 rows;
draupnirr and c411, 100 asked. Each take asks one more listing (the second check) and the `.torrent` file. The
requests go through the trackers' own clients, so the same rate limits and breakers as every search. Trackers are
read in the order v3x, draupnirr, c411.

Among the free releases that pass the bounds, by the points a take is expected to earn per day, then the fewest
seeders, then the smallest. Per take and not per GiB (2027-01-01): a tracker is allowed few takes a day, and the
smallest releases, the best per GiB, earn next to nothing each. One that does not fit the room left is passed over:

| Tracker | Largest | Most seeders | Yield | Why |
| --- | --- | --- | --- | --- |
| v3x | 2 GiB | 3 | its published formula | the formula grows with the size, and has a floor under 0.4 GiB |
| draupnirr | 8 GiB | 3 | none published: fewest seeders first | 10 torrents at the full rate: **no more than 10 held** |
| c411 | 8 GiB | 10 | an estimate of its unofficial weight | the weight is nearly flat above 4 GB |
| digitalcore | none | | | its bonus rests on old testimony; to be measured |

The size bound comes before the ordering. The trackers' figures do not compare, so the list takes one of each in
turn.

Never taken: a release without a seeder, one the library holds, one a follow wants or holds (by TMDB id or title,
erring towards leaving it), one already in the client.

Left for later: splitting the ceiling between trackers by what each is measured to earn.

## Switches and limits

| Setting | First value | Meaning |
| --- | --- | --- |
| `rwk.mode` | `off` | `off`: nothing searches, nothing downloads. `trial`: a pass says what it would take and why, and takes nothing. `on`: it takes |
| `rwk.trackers.<name>.enabled` | off | a tracker off is neither searched nor taken from (`c411`, `v3x`, `draupnirr`) |
| `rwk.trackers.<name>.batch` | 10 | the most torrents taken from it in any 24 hours, by this environment |
| `rwk.disk_ceiling_gb` | 100 | all trackers and environments together; the full size of every RWK torrent, unfinished ones included |
| `rwk.free_space_floor_gb` | 150 | nothing is taken if the disk would fall under it, what the held torrents have still to write counted |

Sizes are in GiB, the unit of every size shown. All are written by the settings page with its right and read without
a restart. `off` stops every new take at once, a running pass at its next item; what seeds goes on. The counted cost
allowed is 0 and is not a setting.

## The pass

A request of its own kind in the supervisor's acquisition lane, one at a time, after every ordinary pass waiting
there. Asked every four hours (`schedules.jobs.rwk`), only while `mode` is not `off` and a tracker is on, or by
hand (« Chercher maintenant »). « Prendre » takes one candidate of the last pass, in `trial` or `on`, through every
check above. The last 20 passes are kept; the page reads the latest, and an event moves it without a reload.

**One ceiling for the three environments.** Every action works in each of them (operator, 2026-12-12), so each may
run RWK, and each arrives switched off. They share one client: the ceiling counts every torrent carrying any
`rwk-*` tag, whichever environment added it. The screen shows the environment's own torrents and, as one figure, the
space the others hold.

**A place is reserved before a torrent is added.** One lock file of the machine
(`~/.cache/personalscraper/rwk-room.lock`), shared by the environments, is held from the count to the client's
confirmation that the torrent is there; from then on the count sees it. A lock that cannot be taken: nothing is taken.

**What cannot be read means nothing is taken**, and the reason is said: a client that does not answer, a held
torrent with no size, the library's index, no folder or one that is not there, no ratio tag, a sandbox folder
outside its marked roots. Never « 0 used ».

**An add that fails** leaves no obligation only when the client refused it **and** a read of the client does not
list the torrent (the rule the grab uses, `add_refused`). A broken connection, a client that cannot be read back, or a
crash between the two, leaves the obligation marked unconfirmed: the obligation sweep reads the client and keeps or
withdraws it (`acquire/grab_obligation.py`).

## A torrent that never ends

A release with one source that leaves may never finish. It counts towards the ceiling, and towards draupnirr's ten,
until a person removes it: nothing is removed by itself. **It owes nothing**, whatever it received: v3x and draupnirr
count the seeding of a *completed* download only, c411 has no hit-and-run since 2026-02-12, and the application judges
the same (`acquire/obligations.py` `owed_now`: a download never completed breaks nothing when removed). The tab lists
it among what may be removed, with its age and percent, from `readDownloads` (`provenance` `ratio`, `progress` under
1, `addedAt`, `downloadedBytes`).

## A follow that wants what RWK holds

The follow never takes that torrent: its grab passes to the next ranked release (`ratio_hash`), so it is neither
recorded as grabbed and never filed, nor downloaded twice. With no other release, the row says the release is
already in the client for another use.

## When it is full

RWK stops taking and removes nothing. The torrents whose obligation is met are listed as such, and the operator
removes them with the existing act. A replacement without a gesture deletes files by itself: it is a later step, on
his word, and it goes through the deletion authority.

## The screen

The third tab of the Trackers page, « RWK », read with `trackers.view`. What step 2 draws: the space used out of the
ceiling, the free space and its floor, the three settings, the tag, what each tracker holds, sent lately and still
owes, and the torrents. The rest comes with the trial. The whole of it:

A module of its own, « RWK », with: its switch; the space used out of the ceiling, and the ceiling's setting; by
tracker, what is held, what it earned over 7 days and what is still owed; the list of its torrents with size, seeders,
time owed and yield; and why nothing was taken when nothing was (« aucune version gratuite », « plafond atteint »,
« obligation rompue »). Points are read as the Trackers page reads them.

## Order of building

0. The sites' rules (done, from `docs/reference/`). None of the four forbids a client that picks torrents by itself:
   c411 serves Torznab, and v3x, draupnirr and digitalcore serve autobrr or RSS as normal use. None says anything of a
   choice made for the points. What binds RWK: c411 charges nothing for hit-and-run since 2026-02-12, though its public
   terms still say it does; v3x asks 48 h within 14 days, freeleech included; draupnirr asks 48 h in all and bans for
   good whoever falsifies a ratio; digitalcore asks 5 days or 1:1, freeleech not exempt.
1. The tag, the folder and every reader above. Nothing downloads; a torrent tagged by hand proves the separation.
2. The screen and its settings, reading those torrents.
3. The trial (`rwk.mode` = `trial`): real searches on the operator's accounts, started by a person in the page.
4. The downloads (`rwk.mode` = `on`, or « Prendre »): they fill his disk and create obligations, turned on by a
   person in the page.

## To settle

- What a tracker counts when a freeleech ends while the torrent is still downloading: not documented for any of the
  four; until known, RWK takes only what finishes quickly.
- v3x's and draupnirr's listing with an empty query is proved on stand-ins only here.
