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

- The « Plex ne répond pas » card of a film deleted since stays for as long as Plex is down: a
  deletion closes the cards that wait for a person, and this one waits for Plex (`held_folder`, `app/tunnels/closures.py`).
- A filed film corrected to a namesake of the same title and year waits the whole 15 minutes for its Plex check: its
  folder keeps its name, so Plex has nothing new to read and never dates its item later (`app/tunnels/plex.py`,
  `_read_again`).
- A film's request answered by a file corrected since into another film stays closed and is not searched again: the film
  asked for is neither held nor sought. Opening it again would take a release, so it is the operator's decision, not a
  display fix.
- A torrent already published on a tracker when its film is corrected is not reported: what is online describes the
  former film. Only a draft says so (`corrected_since`, `app/trackers/pairs.py`).

## 4. Rare or cosmetic — fixed in groups by module, after the journeys

- The card of what a partly placed pack left in the staging comes about a minute late: the filing ends the pack's
  journey, and the files left get a new one from the arrivals watch, once their folder has been still for the settling
  time. Seen on dev, 2026-12-28.
- Système shows a changed schedule up to a minute late: the server reads the files again once a minute at most, and the
  page does not read its schedules again when a setting is saved.
- An act's end is not said after a reload for: a restart of the service (the wait itself stops with the page), a
  maintenance command (its run and outcome stay in Système's history, its panel forgets it), a season recovery and a
  cross-seed (the card and the torrent's panel follow them, no message ends them).
- A rescrape of a medium whose folder was removed by hand, once the index has dropped its row, is a failed run in Système
  without its cause: only a deletion made by the application leaves the trace that tells it (`_nothing_to_rescrape`,
  `app/supervisor/execution.py`).
- A tap made less than 450 ms after a panel starts to close is ignored, and nothing says so: no tap is taken while the
  panel slides, so that a double tap does not act on what it uncovers (`webui/design/src/lib/tap-guard.ts`).
- The buttons of a film's or a show's sheet move down when its « Identification » block arrives late.
- With reduced motion, the placeholder of a block still being read is almost invisible: its gradient stands still on the
  colour of a card, which is nearly the page's (`skeleton`, `ui/variants/surfaces.ts`).
- Plex drops the SDH mark of a subtitle when the film's title has an accent. The fault is on Plex's side, where the name
  the application gives is right; why is not proved.
- A binary frame sent on `/api/v1/events` would end the socket with a `KeyError` logged as a server error: the route
  reads text frames alone. The interface sends none. Read in the code, not reproduced.
- Subtitles in a `Subs/` folder of a film's release keep their name, so Plex does not attach them: only those beside the
  video are renamed (`scraper/_film_subtitles.py`).

- A trailer filed before 2026-12-27 was never recorded as the application's own: when its medium is corrected into another,
  it stays in the folder and passes for the new medium's, which is then owed none (`written_files.py`, `remove_former`).

- A sheet left open is not redrawn when the retry of what a filed medium misses fails, or puts an image in place: only a
  trailer that comes sends an event (`TrailerDownloaded`). The new date, or the image, shows at the next read. It takes one
  event sent by the retry after each try, with the medium's id and the kind, its line in `http_v1/event_rights.py` and one
  rule in `features/media/live.ts`.

## 5. Not defects: not built

Listed in `IMPLEMENTATION.md` § 5, with what the operator asked and is still owed.
