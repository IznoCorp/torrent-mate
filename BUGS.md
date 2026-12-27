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

- **The library's list still gives an NFO's English synopsis** (code). A medium's sheet says the provider's text in
  the configured language first, but `LibraryItem.overview` (`GET /api/v1/library/items`) is the index's copy of the
  NFO, English where the medium was scraped before the translation existed. The media sheet shows it for the second
  before its own read lands. Not a wording fix: nothing stored says which language an NFO's text is in, and the list
  cannot ask the provider for each row. It takes a stored synopsis per medium in the configured language (a column of
  `library.db`) and a pass that fills it, one provider request per medium. A rescrape rewrites the NFO of one medium.
- On dev the interface cannot restart the server: `torrentmate-v1-dev` runs without `PERSONALSCRAPER_PM2_NAME` and
  `PERSONALSCRAPER_PM2_SUPERVISOR`, and no committed PM2 declaration holds that app. The interface now says so and offers
  no button; the two variables are set by hand on the machine (`docs/reference/operations.md`).
- **The address of a reassignment panel reopens nothing.** `?panel=reassign:…`, reloaded, draws the
  page alone: `app/addressed-panels.ts` lists no `reassign`, and the panel's subject carries a title,
  which that table refuses by ruling. It needs a subject made of served ids. Code, 2026-12-26.

- **A page reloaded while a settings save waits for the network shows the file's value.** The write kept on the device
  still carries what was typed and leaves with the network; only the setting's row reads the old value until then.
  Code, 2026-12-26.
- **A line of the journal written before the record names no kind.** A filing older than torrent-mate's
  « rewritten » record reads « fichiers d'accompagnement réécrits »: what it wrote was never kept. Code, 2026-12-26.

## 5. Not defects: not built

Listed in `IMPLEMENTATION.md` § 5, with what the operator asked and is still owed.
