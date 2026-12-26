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
code at `1bc8ed66e`, and what is still true of it is below, under its old number ([664] was fixed
by torrent-mate#1544).

A defect the operator or a tester reports enters here the same day, in their words.

## 1. Can lose a file

Nothing known.

## 2. Can spend his ratio or lie about a seeding obligation

| Defect | Where |
| --- | --- |
| A release that puts words BEFORE the followed show's title is still taken for it (« Fear the Walking Dead » for « The Walking Dead »): a spin-off and a studio's prefix (« Marvel's Daredevil ») read alike there. The other direction, the parent's title followed by a subtitle (« NCIS Sydney » for « NCIS »), is refused, a country (« Top Chef France ») or a subtitle opening with a French article (« Pékin Express : La Route des tribus ») aside; a season's subtitle that opens otherwise (« True Detective Night Country » for season 4 of « True Detective ») is refused with the spin-offs, and a spin-off named by a country or a French article is taken [798] | code: `acquire/_filters.py` (`_adds_distinct_words` reads the words added after the title only, by their spelling); telling a spin-off from a season's subtitle or a studio's prefix needs the provider's list of a show's own titles and seasons |

## 3. Seen, or to be seen, on a main journey

| Journey | Defect | Where |
| --- | --- | --- |
| Acquisition | Two screens are still addressed by a title: with two media of one title the releases screen's take and the resolution screen's Plex answer reach the first; so does the media sheet's own « Re-scraper » button [736, 643] | `routes/releases.tsx:22` (`features/releases/verbs.ts` crosses the title to a key), `features/acquisition/plex-verbs.ts:62`, `features/media/media-details.tsx` |
| Acquisition | A download complete whose torrent the triage keeps (seeding only, or not this instance's) is said in « À traiter », but no act of the interface ends its request: only the mark lifted in qBittorrent does | code: `features/acquisition/request-drop.ts:64` refuses a grabbed request; no operation abandons a grabbed wanted row |
| Acquisition | A download complete the arrival watch will not take for another cause than the triage (the ingest record already lists its hash, or its tunnel is done or closed « superseded ») and no open tunnel carries stays « En cours » at « arrivée » with no reason | code: `app/tunnels/arrivals.py:550` (`is_ingested`, `_free`), not seen on the application |
| Acquisition | A film filed leaves the three tabs while its Plex check is still owed: about 50 s of « Rien en cours. » and « Aucun suivi. », with nothing saying the check is pending [film journey] | seen on dev: the engine removes the film's follow at the filing, before Plex agrees (log `tunnel.waiting` `rung=plex`, then `tunnel.plex_agrees`) |
| Acquisition | A release a person picks and a cost limit refuses says nothing of the limit on screen: the row keeps `chosen_release_failed` and the cause stays in the log; and when the picked release is the only one offered, the grab's own search ends `all_filtered` and the row records `chosen_release_gone` [film journey] | code: `acquire/_grab_pass.py:199-209`, `:235`; the wording needs a contract field |
| Sign-in | Plex sign-in on the preprod, never played end to end [741] | to play on the preprod with a Plex account: the door's refusals are tested, an unconfigured server now says so, but no session was opened through plex.tv by an agent (2026-12-26: it holds no Plex account to claim a PIN with) |

## 4. Rare or cosmetic — fixed in groups by module, after the journeys

Acquisition engine: [986] grab-pass status writes unguarded · [928] a hand-blocked tunnel ended on one
client read · [732] a short client outage before a pass · [706] season airing rules · [709] a partly
unreadable search · [863] a release whose French is said by its tracker's label alone, or by no mark at
all, scores no language in the ranking (a mark the map does not hold now scores its `FRENCH` entry) ·
[994–998] quarantined-store and reswitch states said nowhere · [reading of torrent-mate#1527]
the sandbox purge journals and releases after the client's delete, with no intent row before it, and
lists the whole client once per torrent it decides on (`acquire/preprod_purge.py:331`, `:339`) ·
[reading of torrent-mate#1527] a release whose payload yields no hash is answered retryable
`hash_underivable` with no bound: every pass fetches the same payload again
(`acquire/orchestrator.py`, « hash_underivable »; read on 2026-12-26: the release has no hash to put in
the row's `tried_hashes`, so excluding it needs a memory keyed by tracker and release id) · [preprod reading] the release picker and the size ceiling of a search still count in decimal
« Go » (`http_v1/models/acquisition_reads.py` `size_gigabytes`, `screens.releases.goUnit`), as the
setting `max_release_size_gb` they are compared with does; every other size is binary (« Gio ») · [film journey] the film sheet does not say the release taken was
freeleech: `Download.freeleech` serves it and the torrent card and its panel say it, but the sheet
reads no download.

Files and index: [694] a film the sorter
parked tells no screen · [699] the name cleaner eats title words · [725] a left ingest source is never
cleaned · [688] a second library folder after a staging rename (not established) · [650] trailer
intermediates in the media folder · [728, 804, 815, 951, 752, 789] index edge cases on a
new, small or copied disk · [preprod reading] a scanner move whose source path is
written in decomposed Unicode stays pending in `index_outbox` (preprod row 10, « Le Règne animal
(2023) »; cause not established, `indexer/outbox/_drain.py:698`), and Système cannot say since when
a write waits: the contract serves no age of the oldest pending write (a field on `IndexFact`).

Screens and words: [895] « À jour » beside a pending
ask · [811, 813] two titles for one medium, no date
on an announced film · [886] no refusal cause per request · [987] the rescrape
toast when the guard skips (the toast is said when the ask is accepted, `features/media/media-verbs.ts:94`;
the guard skips the item later, inside the run, and no event carries that outcome to the sheet) · [551] « En file » on a season is kept in the
browser only (`features/media/queued-seasons.ts`): the server serves no queued state of a season's ask,
so the mark is lost on a reload; needs a contract field, not built on 2026-12-26 · [554] a read no
stream event names stays as first read until a reload: no refetch on focus (`lib/query-client.ts:56-68`);
a reconnection replays the missed events by cursor (`lib/relay.ts`), and no false screen was
established from it on 2026-12-26 · [765] the journey panel may keep an empty answer under the infinite
stale time (the old `panel-journey.ts:230`; the file has moved since and the case was not reproduced on
2026-12-26) · [850] a write the outbox holds is announced as done by the verbs that do not read the held
answer; the system levers and « Vu » now say it, the other call sites of `send` were not read again ·
[preprod reading] two posters for
one film: the library tile draws the folder's poster file, taken in the artwork language (English by
default, `conf/models/scraper.py:38`), the torrent card the follow's French poster.

Settings and accounts: [887] no economy fields for a tracker without its block: the block's required keys
(`target_ratio`, `min_seed_time`) must be written together, which one setting's editor cannot do
(`app/configuration/catalogue.py` `_walk`) · [868] the delete permit reads the tracker rules once at start
(`app/composition.py`, `tracker_economies(config.tracker.providers)` at composition; the live re-read
covers the cross-seed switches only, `app/configuration/switches.py`) · [947, 948, 888] a refused provider or tracker key said as an outage, but on the add screen's search, an identifier's lookup and a media sheet, which now answer `provider.key_refused`: Système's card and the push still say a provider that refuses its key « ne répond pas » (`app/tunnels/probes.py:139`, no key-refused state in the component watch), the run row carries the provider's raw English text, TVDB alone refusing is silent on the add screen, and a tracker's refusal is said only on Trackers after its switch-off, the blocked card giving no reason and the follow the outage's sentence (the served `lastSearchOutcome` is read by no screen) · [976] an obligation no sweep reads (its torrent in another category of the client, or left it less than
half an hour ago) is freed by the delete permit's wall clock on its writing while the panel says it owed
(`acquire/obligations.py` `judge`; a row the sweep reads is now judged on that reading by both) · [849] a
ratio deferral serves neither the floor compared nor the ratio observed (a dead path while
`ingest.min_ratio` is 0 everywhere) · [914] a deletion veto no screen lifts · [212] a dead push token on a real device: not established without one (tried 2026-12-26: the dev store holds no failed nor revoked `push_subscription`, and the re-registration after `device.token_dead` is covered by `lib/push-registration.test.ts`; what a real device's SDK hands back after its token died is the part no test reaches).

## 5. Not defects: not built

Listed in `IMPLEMENTATION.md` § 5, with what the operator asked and is still owed.
