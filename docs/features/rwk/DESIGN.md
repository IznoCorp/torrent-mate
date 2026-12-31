# RWK, the Ratio Warm Keeper: design

Status: a proposal. Nothing here is built and nothing downloads. RWK is the ratio module's form C
(`IMPLEMENTATION.md`, « The ratio module »).

## What the operator said

2026-12-31, verbatim:

> Les téléchargements du système de ratio ne doivent pas se mélanger avec le reste des téléchargements (ne pas être vu
> dans les suivis, ni entre les environnements ils leurs faut un tag particulier et différents par environnement. Et un
> module de suivis des téléchargements pour ratio RWK (Ratio Warm Keeper) ?

> Profitez au max du freeleech des trackers pour mettre en place le warm keep. Et définir une limite d'espace disque
> utilisable par le module tout trackers confondu. Qu'on fixe a 100Go pour l'instant (configuration dans le module RWK
> de torrentMate)

What this settles: freeleech first, one disk ceiling for all trackers together, 100 GB, changed in the RWK module;
its own tag per environment; its own screen. His rulings of 2026-12-25 and 2026-12-26 (form C after the switchover,
on his word) have not been lifted.

## What it does

RWK downloads small, rarely seeded releases that are free at that moment, and keeps them seeding for the points and
the upload they bring. Its torrents are never media: never filed, never sent to Plex, never matched to a follow.

## Separation

Two protections, so that losing one is not enough to file an RWK torrent.

1. **The tag.** One per environment, set in the torrent scope and never written in code: `rwk-prod`, `rwk-preprod`,
   `rwk-dev`, beside the instance's own tags. It is not `seed-only`, which cross-seeds carry. Until v1 replaces v0 in
   production, `seed-pure` is added too: it is the only mark v0 skips.
2. **The folder.** An arrival folder of its own under the environment's root, outside the completed downloads the
   sort reads.

`triage_skip_reason` (`api/torrent/_base.py`) gains one reason, `ratio`. That covers the ingest, the sort, the
watcher, the deferred listing, the cross-seed sources and the publication. These readers do not go through it and are
changed one by one, each with a test:

| Reader | What must hold |
| --- | --- |
| `app/tunnels/facts.py` | absent from Acquisition's running downloads |
| `app/supervisor/watching.py` | absent from the live rates and moving downloads |
| `app/tunnels/kernels.py`, `probes.py` | never taken up again by its hash as a journey |
| `acquire/_reswitch.py` (`_KEPT_MARKS`) | a slow one is never replaced nor counted |
| `acquire/obligation_backfill.py` | never adopted as a request of the operator |
| `commands/seed.py` | knows the mark |
| `app/trackers/downloads.py`, `entries.py` | visible on the Trackers page, named RWK |
| `app/handover/carry.py` | the preprod's are not carried to production |

**Never separated:** the seeding obligations and the deletion authority. An RWK torrent owes its seed time like any
other; hidden from a screen never means missing from the register.

## Taking the freeleech

- **The rule.** A release is taken only when its tracker states that it costs nothing: a stated factor of 0
  (`freeleech_stated` and `is_freeleech`), or a freeleech of the whole account or site that the account answer
  states. A factor that is absent, or 0.5, is not free.
- **Checked twice**: at the search, and again right before the download is added.
- **Free is not without debt.** v3x asks 48 h of seeding within 14 days, freeleech included, and three failures
  block every download; draupnirr and digitalcore also keep their rule under freeleech. RWK takes only what the
  register can hold, and stops on a tracker at its first breached obligation.
- **When a site-wide freeleech opens**, RWK fills the space left on that tracker first, still by batches.

## Choosing

Among free releases, by the points expected per GB per day, then the fewest seeders:

| Tracker | Looked for | Why |
| --- | --- | --- |
| v3x | about 100 MB, 3 seeders or fewer | the published formula has a floor: tiny torrents earn the most per GB |
| c411 | about 4 GB, 10 seeders or fewer | the weight is nearly flat above 4 GB (unofficial formula) |
| draupnirr | 3 seeders or fewer, 10 torrents at most | only the first 10 earn at full rate |
| digitalcore | none at first | its bonus rests on old testimony; to be measured |

With 100 GB the first split proposed is v3x 20 GB and c411 80 GB. The c411 part rests on an unofficial formula: after
two weeks the split follows the points measured, not this table.

Never taken: a release without a seeder, one the library or a follow already holds or awaits, one already in the client.

## Limits

| Setting | First value | Meaning |
| --- | --- | --- |
| `rwk.enabled` | off | the one gesture that stops every new download; what is seeding goes on |
| `rwk.disk_ceiling_gb` | 100 | all trackers together; counts the full size of every RWK torrent, unfinished ones included |
| `rwk.free_space_floor_gb` | 150 | nothing is taken if the SSD would fall under it |
| `rwk.trackers.<name>.enabled` | off | tracker by tracker |
| `rwk.trackers.<name>.batch` | 10 | the most torrents taken in a day |

The counted cost allowed is 0 and is not a setting: a counted download is refused, whatever the space left.

**One ceiling for the three environments.** Every action works in each of them (operator, 2026-12-12), so each may
run RWK, and each arrives switched off. They share one client and one disk: the ceiling therefore counts every
torrent carrying any `rwk-*` tag, whichever environment added it. The screen shows the environment's own torrents
and, as one figure, the space the others hold.

**A place is reserved before a torrent is added.** Two environments counting at the same time would both pass under
the ceiling. A lock file they share, on the disk that receives the torrents, is held from the count to the client's
confirmation that the torrent is there; from then on the count sees it. A lock that cannot be taken: nothing is taken.

**An unreadable client is not an empty one.** When the client does not answer, or answers without the sizes or the
tags, the space used is unknown and nothing is taken, never « 0 used ».

## When it is full

RWK stops taking. It lists the torrents that bring the least among those whose obligation is met, and the
operator removes them from the screen. A replacement without a gesture deletes files by itself: it is a later step,
on his word, and it goes through the deletion authority.

## The screen

A module of its own, « RWK », with: its switch; the space used out of the ceiling, and the ceiling's setting; by
tracker, what is held, what it earned over 7 days and what is still owed; the list of its torrents with size, seeders,
time owed and yield; and why nothing was taken when nothing was (« aucune version gratuite », « plafond atteint »,
« obligation rompue »). Points are read as the Trackers page reads them.

## Order of building

0. The sites' rules, read before any code: does each tracker accept a client that picks torrents by itself for their
   points? One that forbids it leaves the module; one that does not say is asked, or stays off.
   What `docs/reference/` holds today answers for none of the four: v3x and digitalcore serve autobrr, a client that
   downloads by filter, which says nothing of a choice made for the points.
1. The tag, the folder and every reader above. Nothing downloads; a torrent tagged by hand proves the separation.
2. The screen and its settings, reading those torrents.
3. The trial: for a week RWK says what it would take and why, and takes nothing. It makes real searches on the
   operator's accounts, so it starts on his word, within each site's rate limits and after the ordinary searches.
4. The downloads, one tracker, one batch, then the measure; the other trackers follow. They fill his disk and create
   obligations: on his word alone.

## To settle

- Steps 0 to 2 ask nothing of a tracker's search and download nothing. They could be written before the switchover,
  arriving switched off and staying out of the last wave before it: the operator decides.
- What a tracker counts when a freeleech ends while the torrent is still downloading: not documented for any of the
  four; until known, RWK takes only what finishes quickly.
