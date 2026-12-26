# What is known broken

The one list (`docs/reference/method.md` « One list »). An entry is here because it was seen on the
application, or because the code shows it can lose a file, spend the operator's ratio or break a
seeding obligation. An entry leaves this file in the pull request that fixes it, with a regression
test seen red. History: `git log -p -- BUGS.md`.

Written on 2026-12-25 against `develop` at `b085e2bb0`, and brought to `efddeb257` late that day. It
replaces the register of the previous method and its dispatch record of 296 open rows: each row was
checked in the code that day; 89 were already fixed and are gone, 43 were tooling or process and are
gone, the rest is below. The number in brackets is the old row, kept only to find its history
(`BUGS.md` at `b085e2bb0`). An entry read in the code and never seen on the application says « code ».
« [preprod reading] » marks a defect seen on the preprod's screens at phone width on 2026-12-25 (the
preprod was at `5336d1d64`) and still true in the code at `efddeb257`.

At `efddeb257` the entries of §§ 1 to 3 were each read again in the code. Those of § 4 were read
again where a pull request merged on 2026-12-25 touched their module; the others stand as read that
morning.

Brought to `1bc8ed66e` on 2026-12-26. « [film journey] » marks what the journey « add a film » met on
dev that day, played end to end under the cost limits; what the pull requests merged since already
fixed of it is not here. Five rows of the old record noted « before the switchover » had been neither
fixed nor carried over on 2026-12-25 ([651], [664], [665], [666], [668]): each was read again in the
code at `1bc8ed66e`, and what is still true of it is below, under its old number.

A defect the operator or a tester reports enters here the same day, in their words.

## 1. Can lose a file

Nothing known.

## 2. Can spend his ratio or lie about a seeding obligation

| Defect | Where |
| --- | --- |
| A release named after a spin-off may be taken for the followed parent show [798] | not established: needs a test on a real pair of names |
| The date a refused deletion names (« owed until ») is the obligation's writing plus its seed time, not the deadline the card and the dialog serve from the sweep's reading; and the client's seed counter of an idle torrent jumps (3 249 s in 1 019 s on the preprod), cause not established on qBittorrent [preprod reading] | code: `acquire/delete_authority.py:1010` (`added_at + owed`) against `app/trackers/downloads.py` (`_met_by_time_at`) |

## 3. Seen, or to be seen, on a main journey

| Journey | Defect | Where |
| --- | --- | --- |
| Acquisition | Two screens are still addressed by a title: with two media of one title the releases screen's take and the resolution screen's Plex answer reach the first; so does the media sheet's own « Re-scraper » button [736, 643] | `routes/releases.tsx:22` (`features/releases/verbs.ts` crosses the title to a key), `features/acquisition/plex-verbs.ts:62`, `features/media/media-details.tsx` |
| Acquisition | A download complete whose torrent the triage keeps (seeding only, or not this instance's) is said in « À traiter », but no act of the interface ends its request: only the mark lifted in qBittorrent does | code: `features/acquisition/request-drop.ts:64` refuses a grabbed request; no operation abandons a grabbed wanted row |
| Acquisition | A download complete the arrival watch will not take for another cause than the triage (the ingest record already lists its hash, or its tunnel is done or closed « superseded ») and no open tunnel carries stays « En cours » at « arrivée » with no reason | code: `app/tunnels/arrivals.py:550` (`is_ingested`, `_free`), not seen on the application |
| Acquisition | A film filed leaves the three tabs while its Plex check is still owed: about 50 s of « Rien en cours. » and « Aucun suivi. », with nothing saying the check is pending [film journey] | seen on dev: the engine removes the film's follow at the filing, before Plex agrees (log `tunnel.waiting` `rung=plex`, then `tunnel.plex_agrees`) |
| Acquisition | The cost limits' refusal card and the freeleech-only filter were never seen on a real search: the one film played was taken, and every release offered was stated freeleech [film journey] | to play on dev: a search whose every release a limit refuses, and a counted release on a tracker of `acquire.freeleech_only_trackers` |
| Acquisition | A release a person picks and a cost limit refuses says nothing of the limit on screen: the row keeps `chosen_release_failed` and the cause stays in the log; and when the picked release is the only one offered, the grab's own search ends `all_filtered` and the row records `chosen_release_gone` [film journey] | code: `acquire/_grab_pass.py:199-209`, `:235`; the wording needs a contract field |
| Library | A library whose first read failed, or is still out, is drawn as an empty library under « 0 affichés sur 0 »: the list reads the harness's phase, always ready on a served build, not its own query [651] | code: `features/library/library-list.tsx:160-184`, `app/arrival.ts:47` |
| Library | A show's library rescrape ignores `allow_synthetic_rename_on_unmatched`: a special, or an episode the provider does not list, is renamed to another episode's identity or to a made-up title, and its NFO and thumbnail are deleted (journalled); no video is lost [664] | code: `maintenance/rescraper.py:1126` (`match_episode_files` left at its default `True`) |
| Library | A medium whose id sits in two folders cannot be deleted from the screen [750] | code: `app/library/deleting.py:572` |
| Library | A rescrape or restore refuses a real folder on a title or year differing only in form (« & » against « et », brackets) [962] | code: `scraper/_film_identity.py:44` |
| Library | The delete dialog says before the act only the seeding debts the client's entries show: a folder owed by a torrent that left the client, or one whose seeding state is not recorded, is still said kept only after the press | the exact verdict needs a dry-run deletion operation the contract does not hold; `features/library/delete-dialog.ts` (`readOwed`), `app/library/deletion.py:234` |
| Système | Its figures against Réglages and the library (counts, jobs active or not) [760] | to read on the application |
| Notifications | A scheduled job that fails pushes nothing: « Pipeline en échec » is sent on a step error of the batch pipeline only, so a search, a detection or a health check that dies is said by no push [preprod reading] | code: `app/notifications/push_events.py:485`, sole emitter `pipeline.py:856` |
| Sign-in | Plex sign-in on the preprod; an unconfigured server reads « ne répond pas » [741] | to play on the preprod |
| Notifications | A push the health check sent is kept nowhere readable: « Avis » lists no push, and a full-disk warning leaves no trace once the disk is back over its floor (journeys of 2026-12-25) | needs a new read: `app/jobs/health_check.py:225-300` persists nothing a screen serves |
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
lists the whole client once per torrent it decides on (`acquire/preprod_purge.py:331`, `:339`) ·
[reading of torrent-mate#1527] a release whose payload yields no hash is answered retryable
`hash_underivable` with no bound: every pass fetches the same payload again
(`acquire/orchestrator.py:1577`) · [film journey] a search that takes a release stores none of its
refusals, so no screen says the size ceiling refused the others: `wanted.last_search_refusals_json` is
written only when nothing was kept (`acquire/_search_pass.py:363`) · [film journey] neither the
torrent card nor the film sheet says the release taken was freeleech, though
`wanted_candidate.freeleech` holds it: `Download` serves no such field.

Files and index: [690] an archive extraction overwrites a same-named file · [694] a film the sorter
parked tells no screen · [699] the name cleaner eats title words · [725] a left ingest source is never
cleaned · [688] a second library folder after a staging rename (not established) · [689] a folder
renamed outside the index reads deleted · [840] two-folder deletion answers « kept » when one went ·
[831, 835] restore edge cases · [650] trailer intermediates in the media folder · [649] two-digit
seasons in `enforce/structure_validator.py:307` · [728, 804, 815, 951, 752, 789] index edge cases on a
new, small or copied disk · [799, 800, 953, 963] unreadable NFO rewritten, journal write swallowed,
`chmod` through a link, non-atomic `.bak` · [preprod reading] a scanner move whose source path is
written in decomposed Unicode stays pending in `index_outbox` (preprod row 10, « Le Règne animal
(2023) »; cause not established, `indexer/outbox/_drain.py:698`), and Système cannot say since when
a write waits: the contract serves no age of the oldest pending write (a field on `IndexFact`) ·
[665] a pid-file lock can be held twice: a second claimant reads the file the first has just created,
still empty, as corrupt and unlinks it; the release never checks its owner; and a lock is judged held
by the process number alone (`lock.py:83-117`, `:167-173`; a window two system calls wide).

Screens and words: [895] « À jour » beside a pending
ask · [811, 813] two titles for one medium, no date
on an announced film · [886] no refusal cause per request · [762] held English synopses · [987] the rescrape
toast when the guard skips · [551, 554] « En file » kept in the
browser only, no refetch on focus or reconnect · [765, 850, 864] panel and outbox follow-ups · [716] a
stale comment · [preprod reading] a finished download's rung reads « téléchargé fait » with no date
before any tunnel carries it (`app/tunnels/read_model.py:2021`) · [preprod reading] two posters for
one film: the library tile draws the folder's poster file, taken in the artwork language (English by
default, `conf/models/scraper.py:38`), the torrent card the follow's French poster · [preprod reading]
Système's « Erreurs de code » counts every failed passage, a refused configuration and a health
check's findings included: its latest failure now says its own cause, but the block is either renamed
(the harness rule `machine.py` finds the list by that heading) or made to count crashes alone — a
decision · [666] four acts say nothing, or the wrong thing: « Service redémarré » is said of a restart
only held while the network is down (`features/settings/panel-setting.ts:343`); pause, resume and the
automatic-processing switch say nothing on a refusal (`features/system/lever-verbs.ts:34`); nor does
« Vu » on a broken obligation (`features/trackers/verbs.ts:139`); and the sign-in answers
« Identifiants invalides » to a proxy's 502 with no coded body, as while the service restarts
(`app/gate.ts:521`; a request never answered is now said as such) · [film journey] a torrent's reading
says « 0 h partagées » after 50 minutes of seeding: the hours are rounded down
(`features/trackers/panel-torrent.ts:114`) · [film journey] at phone width a setting's panel says
« Fermez ce panneau » and shows no close control that can be tapped, only its handle; a tap outside
closes it · [film journey] the « ajouté à votre liste » toast covers the add screen's search field
and the top of its type tabs until dismissed.

Settings and accounts: [887, 909] no economy fields for a tracker without its block · [preprod reading]
the tracker panel says a torrent is freed above its ratio floor « d'une marge » without the figure: the
margin is served on an obligation only (`requiredRatio`), not on the roster · [868] the delete permit reads the tracker rules once at start · [653] a
password change keeps sessions open, a requester reads every requester's decisions · [947, 948, 888] a
refused provider or tracker key said as an outage · [982] a failed first read of a sentence catalogue
cached for the process's life · [976, 922, 919, 988, 849] obligation edge cases (byte-exact hash, ratio before triage when `ingest.min_ratio` is above 0) · [914]
a deletion veto no screen lifts · [917, 926] migration restore
and numbering · [212] a dead push token on a real device · [preprod reading] Réglages › « Comment ils
sont nommés » announces renaming patterns and the encoding of file names, where the rubric holds the
transit's subfolders and the video, audio and subtitle norms (`app/configuration/catalogue.py:59`,
`i18n/fr.json` `nommage.line`) · [preprod reading] a path setting is not checked where typed: an
emptied required path waits for the save to be refused, and a relative `staging_dir` is resolved
against the project root instead of refused (`conf/models/paths.py:40`; whether a relative path is
refused is a decision) · [651] « Comptes » offers a right's switch the server refuses: the offer is
judged on that one right, the server on the role's whole list
(`features/account/roster-panels.ts:192`, `app/accounts/roles.py:156-158`) · [668] a category rule
holding an empty-string pattern beside its real one passes the validator, which reads it unset, and
matches every medium, since the matcher reads it set (`conf/models/categories.py:147` against
`conf/classifier.py:291`).

## 5. Not defects: not built

Listed in `IMPLEMENTATION.md` § 5, with what the operator asked and is still owed.
