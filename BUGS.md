# What is known broken

The one list (`docs/reference/method.md` « One list »). An entry is here because it was seen on the
application, or because the code shows it can lose a file, spend the operator's ratio or break a
seeding obligation. An entry leaves this file in the pull request that fixes it, with a regression
test seen red. History: `git log -p -- BUGS.md`.

Brought to `develop` at `8552b98ee` on 2026-12-28. The list was emptied that morning (torrent-mate#1584); the
defects the replays on dev found since are fixed by the pull requests that followed, each with its regression
test, save the two below. The register of the previous method is `BUGS.md` at `b085e2bb0`.

A defect the operator or a tester reports enters here the same day, in their words.

## 1. Can lose a file

Nothing known.

## 2. Can spend his ratio or lie about a seeding obligation

- A torrent added by hand and filed before torrent-mate#1614 has no protection, unless the filing recognised it by the
  name and the size of its folder, which a renamed folder no longer bears: its seeding obligation names no library
  folder and nothing says which one it was filed in, so the deletion authority answers that this folder is free. What
  is filed since is recorded; migration 058 fills nothing in for the past. The seeding is really at risk only when the
  torrent seeds from the library folder itself, since the ingest copies a torrent whose seeding is owed. The query
  that finds these rows is in torrent-mate#1614. Code, 2026-12-28.

## 3. Seen, or to be seen, on a main journey

Nothing known.

## 4. Rare or cosmetic — fixed in groups by module, after the journeys

- The card of what a partly placed pack left in the staging comes about a minute late: the filing ends the pack's journey,
  and the files left get a new one from the arrivals watch, once their folder has been still for the settling time. Seen on
  dev, 2026-12-28.

## 5. Not defects: not built

Listed in `IMPLEMENTATION.md` § 5, with what the operator asked and is still owed.
