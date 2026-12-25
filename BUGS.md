# What is known broken

The one list (`docs/reference/method.md` « One list »). An entry is here because it was seen on the
application, or because the code shows it can lose a file, spend the operator's ratio or break a
seeding obligation. An entry leaves this file in the pull request that fixes it, with a regression
test seen red. History: `git log -p -- BUGS.md`.

Written on 2026-12-25 against `develop` at `b085e2bb0`. It replaces the register of the previous
method and its dispatch record of 296 open rows: each row was checked in the code that day; 89 were
already fixed and are gone, 43 were tooling or process and are gone, the rest is below. The number in
brackets is the old row, kept only to find its history (`BUGS.md` at `b085e2bb0`). An entry read in
the code and never seen on the application says « code ».

A defect the operator or a tester reports enters here the same day, in their words.

## 1. Can lose a file

| Defect | Where |
| --- | --- |
| A frame size in a file name (« Show - 04 [1920x1080] ») is read as an episode number by the readers that decide which library episodes a staged file replaces; a release group ending in `E` and digits gives a false marker [966, 969] | code: `scraper/episode_manager.py:43`, `dispatch/_item.py:489-491`, `scraper/existing_validator_repair.py:306` |
| « Nettoyer la médiathèque › orphelins » deletes a folder whose only video is named sample, trailer, teaser or extra, whatever its size [697] | code: `maintenance/disk_cleaner.py:59-63`, `:416-428` |
| A library show's rescrape runs the episode pass on a trailer and journals its overwrites after the act: sheets and thumbnails at risk, never the video [664] | code: `maintenance/rescraper.py:207-213`, `:391-406` |

## 2. Can spend his ratio or lie about a seeding obligation

| Defect | Where |
| --- | --- |
| A release can be grabbed twice when the tracker publishes no hash: the grab intent is skipped [708] | code: `acquire/orchestrator.py:1538` |
| A torrent removed while its obligation is owed is never stamped broken: Trackers, the push and the journal never say it [1017] | code: `acquire/store.py:1629` has no caller |
| An obligation whose tracker rules are not written is served « met » on the downloads list, and reads « free » to the reswitch, which then deletes a dead download's files [990, 989] | code: `app/trackers/downloads.py:532`, `acquire/_reswitch.py:813` |
| A dispatch replacement over a known unmet obligation replaces anyway and stamps a breach [985] | code: `dispatch/_item.py:1233` |
| Removing a tracker's torrent, and the sandbox purge, delete on a listing of their own scope, the journal written after [667] | code: `app/trackers/removal.py:181`, `:226`, `acquire/preprod_purge.py:307` |
| Switching a tracker's cross-seed off with « stop running » releases obligations not yet met [672] | code: `app/trackers/cross_seed.py:338-367` |
| A release named after a spin-off may be taken for the followed parent show [798] | not established: needs a test on a real pair of names |

## 3. Seen, or to be seen, on a main journey

| Journey | Defect | Where |
| --- | --- | --- |
| Settings | The quality profile screen says « Profil enregistré » and saves nothing [651, 859] | `features/releases/quality-screen.tsx:316`; no contract write for the profile |
| Settings | « Ajouter » on a list setting writes the text « valeur N » into the configuration [666] | `features/settings/verbs.ts:73` |
| Add | « Remplacer » on a film the library holds says « remplacement en file » and sends nothing [1012] | `features/acquisition/add-verbs.ts:203`; a server half sits in the draft torrent-mate#1524 |
| Follow | An episode of a followed show, acquired then deleted, is never asked again [1018] | code: `acquire/detect.py:855` |
| Follow | A search a tracker outage left inconclusive waits its whole tier (a day, seven days) before the next try [1014] | code: `acquire/cadence.py:97` |
| Follow | A catalogue that comes back shorter than the cache is taken as whole, and a season can be abandoned in silence [727] | code: `acquire/_season_fallback.py:110` |
| Follow | A search refused by the resolution floor, 3D or the seeders minimum names no cause (language and title do) [857] | code: `acquire/refusals.py:29` |
| Acquisition | A download kept for seeding whose follow was removed stays « En cours » [866] | fix in torrent-mate#1460, open |
| Acquisition | A withheld replacement of a blocked download is said on no screen [954] | fix in torrent-mate#1494, open |
| Acquisition | A pending one-off request with no card cannot be cancelled [1016] | code: `app/tunnels/read_model.py` |
| Acquisition | A title-suspect Plex card offers a « Corriger » that changes nothing [721] | code: `app/tunnels/plex.py:255` |
| Acquisition | Several acts still travel by a title: with two media of one title they reach the first [736, 643] | `routes/releases.tsx:22`, `routes/quality.tsx:24`, `follow-actions.ts:226`, `plex-verbs.ts:62` |
| Library | A medium whose id sits in two folders cannot be deleted from the screen [750] | code: `app/library/deleting.py:575` |
| Library | A library rescrape would write double-encoded episode names (« lÃ¨vres ») [1007] | fix in torrent-mate#1516, open |
| Library | A rescrape or restore refuses a real folder on a title or year differing only in form (« & » against « et », brackets) [962] | code: `scraper/_film_identity.py:44` |
| Library | A library folder with no identity is counted and shown nowhere [749] | code: no read serves it |
| Maintenance | A run that only deferred reads « Échouée » [824] | code: `app/_runner_engine.py:695` |
| Maintenance | The journal says « en ligne de commande » for a removal made by the scrape step or the reswitch [1009, 838] | code: `app/system/reads.py:102`, `:456` |
| Système | « Détection des nouveautés : jamais lancée » is read from the first history page only [651] | `features/system/watch.tsx:83` |
| Système | Its figures against Réglages and the library (counts, jobs active or not) [760] | to read on the application |
| Ingest | Every run counts one error when the torrent client is switched off [1003] | code: `ingest/ingest.py:1238` |
| Sign-in | Plex sign-in on the preprod; an unconfigured server reads « ne répond pas » [741] | to play on the preprod |
| Découvrir | Empty on the preprod: its overlay lists no recommendation source [944] | `~/.torrentmate/config-staging/providers.json5` |

## 4. Rare or cosmetic — fixed in groups by module, after the journeys

Acquisition engine: [986] grab-pass status writes unguarded · [928] a hand-blocked tunnel ended on one
client read · [732] a short client outage before a pass · [706] season airing rules · [709] a partly
unreadable search · [855] a marked torrent reswitched like another · [839] releases read empty for a
show key with no season · [834, 863, 670] audio and language tokens the ranking misses, ties with no
break · [994–998] quarantined-store and reswitch states said nowhere · [678] unknown hit-and-run count
stored as 0 · [816] a cross-seed request fired while cross-seed is off · [reading of torrent-mate#1527]
the sandbox purge journals and releases after the client's delete, with no intent row before it, and
lists the whole client once per torrent it decides on (`acquire/preprod_purge.py:331`, `:338`) ·
[reading of torrent-mate#1527] a release whose payload yields no hash is answered retryable
`hash_underivable` with no bound: every pass fetches the same payload again
(`acquire/orchestrator.py:1553`).

Files and index: [690] an archive extraction overwrites a same-named file · [694] a film the sorter
parked tells no screen · [699] the name cleaner eats title words · [725] a left ingest source is never
cleaned · [688] a second library folder after a staging rename (not established) · [689] a folder
renamed outside the index reads deleted · [840] two-folder deletion answers « kept » when one went ·
[831, 835] restore edge cases · [650] trailer intermediates in the media folder · [649] two-digit
seasons in `enforce/structure_validator.py:307` · [728, 804, 815, 951, 752, 789] index edge cases on a
new, small or copied disk · [799, 800, 953, 963] unreadable NFO rewritten, journal write swallowed,
`chmod` through a link, non-atomic `.bak`.

Screens and words: [889] a journey titled by its release name · [894, 895] « Vérification en cours »
over a paused follow, « À jour » beside a pending ask · [811, 813] two titles for one medium, no date
on an announced film · [886] no refusal cause per request · [762] a raw action id on a Maintenance
panel, held English synopses · [778] the journal says « Nettoyage disque » for a screen deletion ·
[810] quiet jobs missing from Exécutions · [848] no subject on an acquisition run · [987] the rescrape
toast when the guard skips · [1010] a long folder name at 390 · [551, 554] « En file » kept in the
browser only, no refetch on focus or reconnect · [765, 850, 864] panel and outbox follow-ups · [716] a
stale comment.

Settings and accounts: [887, 909] no economy fields for a tracker without its block, defaults drawn as
written values · [868] the delete permit reads the tracker rules once at start · [668] an invalid
category pattern accepted · [679] an empty body on a maintenance run asks the real run · [653] a
password change keeps sessions open, a requester reads every requester's decisions · [947, 948, 888] a
refused provider or tracker key said as an outage · [982] a failed first read of a sentence catalogue
cached for the process's life · [976, 922, 919, 988, 849] obligation edge cases (panel without the
wall clock, byte-exact hash, ratio before triage when `ingest.min_ratio` is above 0) · [921, 914]
pending requests of a removed follow, a deletion veto no screen lifts · [917, 926] migration restore
and numbering · [212] a dead push token on a real device.

## 5. Not defects: not built

Listed in `IMPLEMENTATION.md` § 5.
