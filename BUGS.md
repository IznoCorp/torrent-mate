# What is known broken

The one list (`docs/reference/method.md` « One list »). An entry is here because it was seen on the
application, or because the code shows it can lose a file, spend the operator's ratio or break a
seeding obligation. An entry leaves this file in the pull request that fixes it, with a regression
test seen red. History: `git log -p -- BUGS.md`.

The register of the previous method is `BUGS.md` at `b085e2bb0`.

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

- A match made by hand in Plex on a medium just filed, before its journey's Plex check has ended, can be replaced by the
  one of the id held: Plex does not say who made a match, and an item the filing brought is put right. A match made
  once the check has ended, or confirmed on the card, stands. Code, 2026-12-29.
- A film's request answered by a file corrected since into another film stays closed and is not searched again: the film
  asked for is neither held nor sought. Opening it again would take a release, so it is the operator's decision, not a
  display fix.
- A torrent already published on a tracker when its film is corrected is not reported: what is online describes the
  former film. Only a draft says so (`corrected_since`, `app/trackers/pairs.py`).

## 4. Takes something away from the person — before section 5

What is done, read or attached less than the person was given to expect, however rare.

- A subtitle of a film or a show filed before its release's folders were read stays in its `Subs/` folder in the library,
  or beside its video without its language: only the staging is read (`scraper/_loose_subtitles.py`). Moving a filed file
  asks the index and Plex to follow.
- Plex drops the SDH mark of a subtitle when the film's title has an accent; the subtitle and its language are read. The
  name the application gives is right. Plex keeps the video's name composed and the library's disks list every name
  decomposed (`docs/reference/plex-api.md`, « A name with an accent »): that this is the cause here too is not proved.

## 5. Late or cosmetic — fixed in groups by module, after the journeys

Nothing is lost by it: it comes late, or shows nowhere.

- The card of what a partly placed pack left in the staging comes about a minute late: the filing ends the pack's
  journey, and the files left get a new one from the arrivals watch, once their folder has been still for the settling
  time. Seen on dev, 2026-12-28.
- A release that names its show before a special's number (`Show.S00E03…`) is given the provider's title of that
  number, which may be another special's: its words, in the release's language, tell nothing for sure. At the
  filing it then replaces the special of that title in the library, as the same one.
- A binary frame sent on `/api/v1/events` would end the socket with a `KeyError` logged as a server error: the route
  reads text frames alone. The interface sends none. Read in the code, not reproduced.
- A sheet left open is not redrawn when the retry of what a filed medium misses fails, or puts an image in place: only a
  trailer that comes sends an event (`TrailerDownloaded`). The new date, or the image, shows at the next read. It takes one
  event sent by the retry after each try, with the medium's id and the kind, its line in `http_v1/event_rights.py` and one
  rule in `features/media/live.ts`.

- A season whose every episode is undated at TVDB is never asked, though its show ended: the catalogue keeps no number
  for an undated episode, so nothing could say what is held nor when the request is met. 21 seasons in 6 of 421 shows:
  Père Castor S2 to S9, « SAV des émissions » (6, no date in the whole show), T'choupi et Doudou S2 to S4, T'Choupi et
  ses amis (2, no date in the whole show), Didou S2, Mini-Loup S2. Replay, 2026-12-30.
- A season with few dated episodes of an ended show is judged on those alone: Père Castor S1 has 1 dated of 15,
  T'choupi et Doudou S1 1 of 66, Mini-Loup S1 1 of 78, Père Castor S10 1 of 17. A lone S01E01 can pass for the whole
  season, and close its request. Replay, 2026-12-30.
- The title search misses a film TMDB does not return under the words typed, when it returns a lesser one called so:
  « les intouchables » gives a namesake and not « Intouchables », « le problème à trois corps » the Chinese show and not
  « Le Problème à 3 corps ». A provider that lists one show twice, each entry with a text, shows it twice, which is
  rare (2026-12-30).

## 6. Not defects: not built

Listed in `IMPLEMENTATION.md` § 5, with what the operator asked and is still owed.
