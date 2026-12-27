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

- **A double folder corrected by hand stays its first medium's until the next full scan.** When two folders hold one id
  and one's NFO is changed outside the app (MediaElch), the index still lists both under the first medium: deleting that
  medium before « Indexer la médiathèque » has run takes the corrected folder too. The deletion says how many folders
  go. A full scan settles it; the deletion does not read the NFO again. Code, 2026-12-27.

## 2. Can spend his ratio or lie about a seeding obligation

Nothing known.

## 3. Seen, or to be seen, on a main journey

Nothing known.

## 4. Rare or cosmetic — fixed in groups by module, after the journeys

- « Retirer de la liste » seen once to do nothing: the button dimmed under two taps 200 ms apart, no request left, the
  panel stayed open (played on dev, 2026-12-26, right after another act and the panel opened; nine more tries removed
  the follow). Not reproduced. What the code can do there: `lib/tap-guard.ts` refuses a tap while the panel slides, and
  one at the place of an act less than a second old, and a refused tap still dims the button. No proof it was that.
- « Voir la fiche » and a card's poster, on a follow, a suggestion, a card of the queue and a torrent, still name their
  medium by its title alone: with two media of one title in the lists read, the sheet opened is the first one's. The
  « + » screen's results carry their identifier and kind (`identityTarget`, `webui/design/src/lib/held-identity.ts`);
  these do not. Code, 2026-12-27.
- Retour from a sheet opened from a panel brings the panel back over a list drawn at its top: the « + » screen left 361 px
  down came back at 0. `webui/design/src/app/scroll-restoration.ts` neither keeps nor restores an offset across a
  panel's entry, even when the screen under it was left meanwhile. Seen in the harness, 2026-12-27.
- On dev a restart kills the work under way: `torrentmate-supervisor-dev` runs with PM2's default `treekill`, on, where
  the committed declaration of the preprod's and production's supervisors turns it off, and no committed declaration
  holds dev's. A running maintenance command, pass or job is settled `killed` and nothing starts it again. The question
  asked before the restart now names it and says so (`readRestartEffects`); the setting is made by hand on the machine.
- « Retour » from the creation of a role or of an account drops what was typed without asking: the two forms do not hold
  their fields as a draft of the screen (`webui/design/src/lib/screen-draft.ts`), as a follow's quality and the ranking
  do. A provisional password is typed there, and a draft outlives its screen: it must not be kept so. Code, 2026-12-26.

- **A page reloaded while a settings save waits for the network shows the file's value.** The write kept on the device
  still carries what was typed and leaves with the network; only the setting's row reads the old value until then.
  Code, 2026-12-26.
- **A line of the journal written before the record names no kind.** A filing older than torrent-mate's
  « rewritten » record reads « fichiers d'accompagnement réécrits »: what it wrote was never kept. Code, 2026-12-26.

## 5. Not defects: not built

Listed in `IMPLEMENTATION.md` § 5, with what the operator asked and is still owed.
