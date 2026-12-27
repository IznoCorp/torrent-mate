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

Nothing known.

## 3. Seen, or to be seen, on a main journey

Nothing known.

## 4. Rare or cosmetic — fixed in groups by module, after the journeys

- A TVDB show of more than 500 episodes reads all its pages again for each season on a scrape and in the aired catalogue:
  TVDB's translated list ignores the season asked. More calls than needed, no wrong data. A show of more than 3000
  episodes says every season's airing unknown. Code, 2026-12-27.
- An add made from a suggestion or a sheet, then looked for on « + » before the server has answered, can read « Déjà
  suivi »: only the adds of the « + » screen itself are tracked while they are out. Code, 2026-12-27.
- A folder deletion that stopped part-way reads « dossier supprimé de la médiathèque » in « Journal des modifications »: the
  reader ignores the row's `partial:` detail. Code, 2026-12-27.
- Two films of the very same title cannot be told apart by a release that states no year (« Mulan », « Superman »): the name
  holds nothing more. Seen when the matcher was crossed with 614 library films, 2026-12-27.

## 5. Not defects: not built

Listed in `IMPLEMENTATION.md` § 5, with what the operator asked and is still owed.
