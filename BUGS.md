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

Nothing known.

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
| Add | A film the library holds cannot be replaced from the interface: the « + » screen says it is held and offers no act, where the product intent asks a confirmed replacement (DOIT-8) [1012] | no server operation replaces a held film; a server half sits in the draft torrent-mate#1524 |
| Acquisition | A withheld replacement of a blocked download is said on no screen [954] | fix in torrent-mate#1494, open |
| Acquisition | Two screens are still addressed by a title: with two media of one title the releases screen's take and the resolution screen's Plex answer reach the first; so does the media sheet's own « Re-scraper » button [736, 643] | `routes/releases.tsx:22` (`features/releases/verbs.ts` crosses the title to a key), `features/acquisition/plex-verbs.ts:62`, `features/media/media-details.tsx:132` |
| Library | A medium whose id sits in two folders cannot be deleted from the screen [750] | code: `app/library/deleting.py:575` |
| Library | A library rescrape would write double-encoded episode names (« lÃ¨vres ») [1007] | fix in torrent-mate#1516, open |
| Library | A rescrape or restore refuses a real folder on a title or year differing only in form (« & » against « et », brackets) [962] | code: `scraper/_film_identity.py:44` |
| Système | Its figures against Réglages and the library (counts, jobs active or not) [760] | to read on the application |
| Sign-in | Plex sign-in on the preprod; an unconfigured server reads « ne répond pas » [741] | to play on the preprod |
| Découvrir | Empty on the preprod: its overlay lists no recommendation source [944] | `~/.torrentmate/config-staging/providers.json5` |
| Notifications | A push the health check sent is kept nowhere readable: « Avis » lists no push, and a full-disk warning leaves no trace once the disk is back over its floor (journeys of 2026-12-25) | needs a new read: `app/jobs/health_check.py:225-300` persists nothing a screen serves |
| Add | The release picker names the tracker but not whether a release is freeleech, a bonus of the score it shows (journeys of 2026-12-25) | `acquire/_search_pass.py:435` drops `is_freeleech`; `wanted_candidate` has no column for it |
| Follow | The server queues a search for a follow that is paused or holds no open ask, and the idle pass tells nobody; the interface no longer offers that search (journeys of 2026-12-25) | code: `app/acquisition/triggers.py:147`; a refusal needs its own problem code |
| Système | A prime whose search concluded nothing is worded « code de sortie 1 »: its step now reads failed, but no code names the cause (journeys of 2026-12-25) | code: `app/supervisor/worker.py:620`; needs a `RunErrorCode` |
| Maintenance | A command's French output keeps the token « DRY-RUN » (journeys of 2026-12-25) | `personalscraper/i18n/fr/cli_library.json:28`, `:60`, and the same token across the CLI catalogues |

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

Screens and words: [895] « À jour » beside a pending
ask · [811, 813] two titles for one medium, no date
on an announced film · [886] no refusal cause per request · [762] held English synopses · [987] the rescrape
toast when the guard skips · [551, 554] « En file » kept in the
browser only, no refetch on focus or reconnect · [765, 850, 864] panel and outbox follow-ups · [716] a
stale comment.

Settings and accounts: [887, 909] no economy fields for a tracker without its block, defaults drawn as
written values · [868] the delete permit reads the tracker rules once at start · [653] a
password change keeps sessions open, a requester reads every requester's decisions · [947, 948, 888] a
refused provider or tracker key said as an outage · [982] a failed first read of a sentence catalogue
cached for the process's life · [976, 922, 919, 988, 849] obligation edge cases (panel without the
wall clock, byte-exact hash, ratio before triage when `ingest.min_ratio` is above 0) · [914]
a deletion veto no screen lifts · [917, 926] migration restore
and numbering · [212] a dead push token on a real device.

## 5. Not defects: not built

Listed in `IMPLEMENTATION.md` § 5.
