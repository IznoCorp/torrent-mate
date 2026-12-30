# Plex API — Reference

> Plex Media Server HTTP API — reference for `api/plex.py` (`PlexClient`) and
> `subscribers/plex.py` (`PlexSubscriber`).
> Scope: the post-dispatch library refresh, nothing else.
> The plex.tv ACCOUNT side (the Plex sign-in: PIN, identity, access to this server) and
> `PlexClient.machine_identifier()` are in [`plex-account-api.md`](plex-account-api.md).
> Last updated: 2026-07-28

---

## Table of Contents

- [Why this client exists](#why-this-client-exists)
- [Authentication](#authentication)
- [Base URL](#base-url)
- [Endpoints](#endpoints)
- [Section resolution — longest prefix](#section-resolution--longest-prefix)
- [Sections cache — lifetime](#sections-cache--lifetime)
- [Fail-soft contract](#fail-soft-contract)
- [Timeouts, attempts, and the no-circuit-breaker trade-off](#timeouts-attempts-and-the-no-circuit-breaker-trade-off)
- [Particularities](#particularities)
- [Configuration](#configuration)
- [Manual probe](#manual-probe)

---

## Why this client exists

This client was written when the storage disks were NTFS mounts through macFUSE.
They delivered **no filesystem events** to Plex, so Plex's own watcher never
noticed a new folder: the media stayed invisible until somebody triggered a scan
by hand. The disks are HFS+ since 2026-11-02. The scan is still asked for: a
filing does not rely on Plex noticing the folder by itself.

Proven by the Margin Call incident (2026-07-28): acquisition → dispatch →
indexation all succeeded, the film sat on disk with NFO and artwork, and Plex
showed nothing. A manual partial scan (HTTP 200) made it appear instantly.

`PlexClient` is that trigger, fired by `PlexSubscriber` on every
`ItemDispatched`. It is deliberately **not** a general Plex API wrapper: two
calls, one purpose.

---

## Authentication

**`X-Plex-Token` header. Never a query parameter, never logged.**

```
X-Plex-Token: <token>
```

Plex also accepts `?X-Plex-Token=` in the query string — this client does not
use it. A token in a URL ends up in server access logs, in `Referer` headers,
and in any exception whose text carries the URL. The header keeps it out of all
three.

Stored in `.env`:

```bash
PLEX_URL=http://localhost:32400   # server root, default when unset
PLEX_TOKEN=                       # empty ⇒ the subscriber is never wired
```

Guarantees, each pinned by a test (`tests/unit/test_plex_refresh.py`):

- the token never appears in a log record — asserted over five failure paths
  (server down, 401, refresh 403, refresh timeout, unparseable body), scanning
  `record.getMessage()`, `record.args`, `record.msg` and `caplog.text`;
- the token never appears in the **rendered console output** either — asserted
  against the formatter production actually installs, over the failure that
  used to leak it (see below);
- `repr(PlexClient)` prints the base URL only;
- `PLEX_TOKEN` is registered in `Settings._SECRET_FIELDS`, so `repr(Settings)`
  shows `plex_token=<masked>`;
- every request asserts `token not in url` and `token not in params`.

### Three rules that keep the header out of the output

A log record without the token is **not** sufficient: the console handler
(`logger.py`, `structlog.dev.ConsoleRenderer`) expands `exc_info` into a rich
traceback **with frame locals**, and every frame between `_get` and the socket
holds the header dict. Printing a traceback of a failed Plex call therefore
printed `X-Plex-Token: <token>` in clear on stderr — the operator's terminal,
PM2 log capture, cron mail. (The JSON file handler uses `format_exc_info`, which
has no locals, and was never affected.)

1. **Never `exc_info`, anywhere on this path.** Failures log
   `error=type(exc).__name__`, which is what an operator can act on anyway.
2. **Catch `Exception`, not `requests.RequestException`.** The narrow catch let
   a token-bearing stack escape to a caller that logged it with a traceback.
   The trigger is real, not theoretical: preparing a URL whose path carries a
   surrogate — an undecodable filename — raises
   `UnicodeEncodeError`, which is a `ValueError`.
3. **`allow_redirects=False`.** `requests` strips only `Authorization` when a
   redirect changes host; a custom header is forwarded, so a 302 would hand the
   token to whatever origin the response names.

Finding the token: Plex Web → any item → ⋯ → **Get Info** → **View XML**; the
`X-Plex-Token` query parameter of the opened URL is it.

---

## Base URL

`Settings.plex_url`, default `http://localhost:32400`. Trailing slashes are
trimmed at construction. The server is reached over plain HTTP on the local
host — no TLS assumption, no discovery, no plex.tv round-trip.

---

## Endpoints

| Call            | Endpoint                                           | Used by                    |
| --------------- | -------------------------------------------------- | -------------------------- |
| List sections   | `GET /library/sections`                            | `PlexClient.sections()`    |
| Partial refresh | `GET /library/sections/{id}/refresh?path=<folder>` | `PlexClient.refresh(path)` |
| Read an item again | `PUT /library/metadata/{ratingKey}/refresh`    | `PlexClient.read_again(folder)` |
| An episode's image | `/library/metadata/{ratingKey}/thumbs`, `/posters`, `/poster` | `PlexImages` (`api/plex_images.py`) |

Both send `Accept: application/json`; Plex otherwise answers XML.

### `GET /library/sections`

```json
{
  "MediaContainer": {
    "Directory": [
      {
        "key": "1",
        "title": "Films",
        "Location": [
          { "path": "/Volumes/Disk1/medias/films" },
          { "path": "/Volumes/Disk2/medias/films" }
        ]
      }
    ]
  }
}
```

Only `key`, `title` and `Location[].path` are read. Parsing is tolerant: a
missing or wrongly-typed field yields fewer sections, never an exception — a
malformed payload must degrade the trigger, not break a dispatch.

### `GET /library/sections/{id}/refresh?path=<folder>`

A **partial** scan: Plex walks that one folder instead of the whole section. Any
2xx means accepted. The response body is not read — Plex answers before the scan
finishes, so the status is the only signal available (and the only one needed).

`/library/sections/{id}/refresh` **without** `path` would rescan the entire
section: minutes of disk churn for one added folder. The `path`
parameter is what makes this cheap enough to fire on every dispatched item.

---

### `PUT /library/metadata/{ratingKey}/refresh` — a scan reads no image

A scan finds videos. An item Plex already knows keeps the images it read, whatever the folder now holds: a poster kept or
repaired on the disk never showed. `read_again(folder)` asks the item under a folder to read its sheets and images again;
`changed(folder)` scans, then does so. It is asked after each filing (once the match is right), after a rescrape that wrote
something, after the hourly retry obtained something, and once « Rendre au dossier » put files back. A medium Plex is still finding reads its images by itself.

### A name with an accent

Plex keeps the path of a file composed (NFC) and finds the image beside it by comparing its name, byte for byte, with
what the disk lists. HFS+ lists every name decomposed, whatever form was written: the driver leaves no choice. So
`Title-poster.jpg` is never read for an accented title. Read on the real server (1.43.5, 2026-12-29):

| Beside the video | Without an accent | With one |
| --- | --- | --- |
| A film's `Title-poster.jpg` | read | never read |
| A film's `poster.jpg`, `folder.jpg` | read | read, beside a `Title-poster.jpg` that is not |
| An episode's `S01E01 - Title-thumb.jpg` | read | never read |
| A show's and a season's poster, the folder's own name accented | read | read |
| A film's trailer | read | read |
| A subtitle, its language and « forced » | read | read |
| A subtitle's SDH mark (`Title.sdh.en.srt`) | read | never read: it shows as a plain « English » |

An earlier version named a season's images in French (« Saison01-poster.jpg »). Plex reads none of them: of the 46
seasons of production that have no other poster on the disk, 22 show one from its own sources and 24 none (read on
2026-12-30). The application reads them as the season's (`core/artwork_naming.py`), and writes such a poster a second
time under the name Plex reads (`season01-poster.jpg`, `season-specials-poster.jpg`), as an accented film's below.

The SDH mark is lost inside Plex, and no name of the subtitle avoids it. The language and « forced » are read by its
plug-in for local files, which composes both names before it compares them and reads the subtitle's from its end. The mark
is read apart, by the server: 1.43.5 looks for `hi` or `sdh` between two dots or at the start of what it is given
(`(?:\.|^)(?:hi|sdh)(?:\.|$)`, read in its program), which is what follows the video's name; that name composed on one side
and decomposed on the other, nothing follows. The last step is deduced, the program being closed: `Zodiac` and `Psycho`
show « English SDH », `Rashōmon` and `Collatéral` « English », all four named alike (dev, 2026-12-29). The one way round
is a video without an accent in its name, and a filed video is not renamed for it. What is lost is the mark on the
label: the subtitle shows, in its language. No subtitle beside a video of production bears the mark (2026-12-30); one
inside the video is not concerned.

So the poster of an accented film is named `poster.jpg` from its scrape on. One filed under its title is written a second
time under that name (`scraper/found_poster.py`) by the hourly retry, twenty media a pass, and Plex is told; the run
counts them (`posters_for_plex`). That Plex is to be told is kept in `app.db` (`owed`, « poster_untold ») from before the
poster is written, by the retry and by a rescrape alike: Plex away, or a process killed, leaves it to a later pass, after
an hour, three, twelve, then a day each time. Only a medium Plex took the word of is counted. A film's copy is `poster.jpg`
whatever the first one's ending. Nothing is renamed nor removed: a torrent may seed from the folder. Every medium is
looked at once a day, so one that comes back is repaired. The poster a person chose in Plex stays the one it shows.

An accent here is any character whose composed and decomposed forms differ: é, ç, ñ, and the Japanese voiced kana (グ).
Read beside an episode, one name each, like any plain letter: ’ œ æ – … « » “ ” ° ² ½, the no-break spaces (U+00A0,
U+202F), の, 一, U+F025. No other name is read for an accented episode: not its own unaccented (`Ete-thumb.jpg` beside
`Été.mkv`), not `S01E01-thumb.jpg`, `S01E01.jpg`, `Été.jpg`, nor a `.png`.

### An episode that shows a frame of its video

`app/owed/episode_images.py`, in the hourly `owed-retry`. Plex shows its agent's image for most episodes, whatever the
folder holds; without one, a frame of the video. Where it shows a frame and the folder holds a real image, that image is
given to it: sent as a body when the name has an accent, chosen in Plex's own list when it has none.

| Request | What it does (1.43.5) |
| --- | --- |
| `GET /library/metadata/{key}/thumbs` | the frames of the video alone; none of its online sources is asked |
| `GET …/posters` | every image, `selected` on the one shown; its online sources are asked, about half a second |
| `POST …/posters`, the image as the body | shown at once, listed `upload://posters/…/<SHA-1 of its bytes>`, kept once if sent twice |
| `PUT …/poster?url=<image>` | shows an image listed; 200 too for one it does not hold |
| `PUT /library/metadata/{key}?thumb.locked=0` | takes the lock off |
| `DELETE …/poster` | shows none; after the unlock and a refresh, a frame again |

- **Both ways of giving one lock the field.** Locked, it never changes. Unlocked, it stays through a refresh while the
  agent has none, stays when the video is replaced, and gives way to an image the agent finds. The lock is taken off at
  once, so that a better image wins later.
- **A locked image is a person's and is never touched**, nor is any image that is not a frame. The one lock taken off
  is that of an image just given, whatever Plex then shows: there was none just before, and what is asked is written
  down first. One left on by a stop or a refusal is taken off by a later pass, unless a third image is shown by then:
  a person chose it.
- **One try an image.** One that went back to a frame, or that Plex accepted and does not show, is logged
  (`owed.episode_image_not_kept`), counted by the run (`episode_images_not_kept`) and given again only when the folder's
  image changes.
- **An episode that becomes another keeps the image sent to it** when its show is corrected: the folder's new image
  replaces it, and the former is known as ours until Plex shows the new one. One renumbered, or moved to another show, is a new item in Plex.
- **An image sent belongs to the server, not to a section.** Plex keeps it in the matched show's bundle and lists it,
  not selected, for every item of that show, whatever its section. So production alone sends: `PlexImages.send_image`
  refuses in a sandbox, and the run counts there what production would send (`episode_images_production_only`).
- **An image chosen is the item's own**: no file is made and another item of the show keeps what it shows. A sandbox
  chooses too.
- **No refresh picks an image sent to another item**: a frame gives way to the folder's image or to the agent's, and
  stays when there is neither. A forced refresh does the same.
- **One image sent cannot be deleted through the API.** `DELETE …/poster` names none: it clears the one shown and locks
  the field, and the image stays listed ([Plex's API](https://developer.plex.tv/pms/)).
- **What a person chose outlives the application's notice** (`changed`: scan, then refresh of the medium): poster,
  background, title and summary, on a film, a show, a season and an episode, with new images put beside them.
- Twenty images a pass, given or failed, each show looked at once a day, a thousand episodes a pass.
- **What fails is said once and tried again after an hour, three, twelve, then a day each time**, until it succeeds. It
  holds nothing else: the pass goes past it, and a show is left after three episodes in a
  row Plex says nothing of. Only a Plex that no longer answers `GET /identity` ends the pass, and that is no failure of
  a medium.
- A show something fails for has its row in `owed` (`episode_images_untold`), as a medium whose poster Plex could not be
  told of has (`poster_untold`): Maintenance lists it once a try failed, and the health check says it past a day.
- What was given, asked and what fails is one row of `app.db` (`owed`, `episode_images_given`, under the medium `plex`).

### What a write to Plex reaches

| Write | What it reaches | What holds a sandbox |
| --- | --- | --- |
| `send_image` | every item of the matched show, server-wide | refused in the client itself |
| `match` | the item; **images it shows are copied to the new show's bundle**, listed server-wide, not selected | the folder must lie under the sandbox's own roots (`under_own_root`); the copy itself is not held |
| `clean_bundles` | the whole server | never asked in a sandbox (`PlexGone.tell`) |
| `empty_trash` | one section | asked only of a section whose every location is the sandbox's own |
| `choose_image`, `unlock_image` | the item | the folder must lie under its own roots before a choice |
| `refresh`, `read_again` | the section and the items a folder resolves to | the folder is one of the sandbox's own; the agent's images may be read again into the shared bundle |

### What left the disks

`app/library/plex_gone.py`. Plex drops a deleted medium when its section is scanned and its trash emptied, and the trash
is only emptied while every location of the section is there and every disk is mounted: a disk away looks like a deletion.

- **A category folder is never removed when it empties**: it is a location of a section, and its absence kept the trash
  for ever. One that lacks is made again before the scan, only on a disk really mounted, for a category the settings give
  it, when the index holds nothing in it (`app/library/category_folders.py`).
- **A location that is there and empty is a disk away to Plex**
  ([support](https://support.plex.tv/articles/201447966-why-does-content-i-deleted-on-my-drive-still-show-up/)): its scan
  marks nothing deleted in it, and an emptied trash then takes nothing out. So an emptied category folder holds an empty
  hidden file, `.tmp_plex_scan`, from just before its scan until the section is read idle. It is put on the proofs that
  let a folder be made again, the disk asked last. Every walk skips it (`core/dispatch_marks.py`); one left behind (a
  process stopped, a scan that outlasts the wait) is swept by the hourly job once it is ten minutes old.
  Measured on the server: without the file a scan of the category or of the vanished folder marks nothing; with it, the
  medium is marked and the trash takes it, while the section's other empty locations keep theirs, whole scan included.
- **Each deletion is written down before Plex is told** (`plex_gone`, migration 048) and forgotten only once Plex, asked,
  lists nothing under the folder. The `owed-retry` job tells it again after 1, 3, 6, 12 then 24 h, without end. A
  medium filed again is dropped at the next pass, and no screen says it deleted meanwhile.
- **Once a day and a disk, the job looks in the deletion journal** for one nobody wrote down: the whole journal the first
  time, then what it gained. A disk is noted as looked at (`owed_look`, `plex_gone:<disk>`) only once everything deleted
  from it was judged. A disk away, a folder no listing answers for, a Plex or a journal that does not answer have it
  read again an hour later, from the same moment; the run counts such disks (`plex_disks_unread`).
- **Told**: Maintenance lists what Plex still shows and why (`readOwedMedia`, `stillInPlex`); the health check reports it
  after a day. Each opens its sheet by the provider's id its deletion was journaled under, a film or a show by the
  category its folder was in; one whose deletion names no id has no link.
- A sandbox asks its own sections alone, and never cleans the server's bundles.

### `GET /library/metadata/{ratingKey}` — a key does not last

The refresh is asynchronous: Plex answers it, then scans, then matches. A folder whose files were renamed can come
back as a NEW item with a new `ratingKey`; every call on the former key, `/matches` included, then answers `404`.
That is Plex answering, not an outage: `lists_item()` tells the two apart, and « Corriger le match Plex » looks the
item up again by its folder.

`updatedAt` (epoch seconds) moves when Plex changes the item. After a medium was corrected in its library folder, the
Plex check (`app/tunnels/plex.py`) takes a disagreement as Plex's answer only once `updatedAt` is later than the
check's start (or 45 s have passed: a correction to a namesake of the same year renames nothing, so Plex has nothing
to read again), has not moved for 30 s, and every file the item lists is on the disk. Until then it waits, for 15
minutes at most.

A check asked again by hand (« Revérifier ») of the item it was blocked on, which Plex has left alone for 30 s, reads
it once more and ends: 45 s, then the supervisor's next look, a minute later at most. What Plex does change shows
within 10 to 35 s of the scan (read on the real server, 2026-12-29). A correction sent to Plex, a folder scraped
again and an item Plex did not show yet keep the 15 minutes (`app/tunnels/plex_wait.py`).

### The match is given by id, not left to the title

Plex matches by title and year. Its film agent does not read the `tmdbid` of a `.plexmatch` (« L'Odyssée »,
2026-12-12), and folder names never carry a hint. So the Plex check gives the match itself when Plex shows another
medium, or none: `GET /library/metadata/{key}/matches?manual=1&title=tmdb-<id>` (`tvdb-<id>` for a show), then
`PUT /library/metadata/{key}/match` with the one candidate. It looks again a minute later, sends again while Plex
does not show it, and ends once it does. A person is asked only when Plex resolves the id to no single medium, or
after 15 minutes. A sandbox does it under its own roots alone.

A person's choice wins. A match confirmed on the card passes at every later filing of the medium while Plex shows it.
Plex does not say whether a match was made by hand, so none is sent over an item that was there before the filing
(`addedAt`, which it keeps when the file is replaced), nor on « Revérifier »: the card asks. For an item the filing
brought, the check keeps how Plex first showed it, matched to nothing included (`tunnel.plex_first_match`, migration
050): another match since, that the application did not send, is taken for a person's, and the card asks too. One made
before that first look, about a minute after the item appears, is not told from Plex's own. A correction made in the application is the later choice, and is sent.

`dispatch`, and `run` with no supervisor, file outside the journeys: the same rule holds there. An item Plex dates from
before the command keeps its match, unless that date is its new file's; one confirmed on a card stands. No card asks, so
the command names, at its end, each folder Plex takes for another medium. `plex-guard --repair` replaces any match: it is
the operator's own act.

---

## Section resolution — longest prefix

The section id is **never hardcoded**. It is resolved from the server's own
`Location` paths, by the **longest matching prefix** of the dispatched folder:

```
Section 3 "Tout Disk3"  →  /Volumes/Disk3/medias
Section 2 "Séries"      →  /Volumes/Disk3/medias/series

/Volumes/Disk3/medias/series/Severance   → section 2   (longest match)
/Volumes/Disk3/medias/documentaires/X    → section 3   (only match)
```

Two reasons this is not a first-match:

1. **Nested roots are real here** — the four disks each carry several libraries,
   and a parent root (`…/medias`) can contain a child root (`…/medias/series`).
   First-match returns whichever section Plex happened to list first, which
   would scan the wrong library.
2. **Section ids differ per server** and change when libraries are recreated. A
   hardcoded map silently rots; resolution against live `Location` paths cannot.

Matching is done on a **path boundary** (`root` or `root/…`), so `/…/medias`
never matches `/…/medias-old` — a sibling naming pattern that exists on these
disks.

No matching section ⇒ `refresh()` logs `plex.no_section_for_path` and returns
`False`. That is the honest outcome for a library Plex does not know about.

### A folder in no section

Resolution can only work for roots Plex actually indexes: a medium filed in any
other folder never shows. The supervisor compares the sections with every
`(disk, category)` the configuration files films and shows into
(`folders_without_section`, `app/system/components.py`), at its start and every
five minutes. What it finds is logged (`component_watch.plex_no_section`) and
shown under Plex in Système, with the folders to add. Sections are changed in
Plex, by hand; the row leaves at the next look.

---

## Sections cache — lifetime

`sections()` fetches lazily and caches for the **process lifetime**. Sections
are stable configuration; re-reading them per dispatched item would be one HTTP
request per file for data that does not move.

Consequences, deliberate:

- a library added to Plex **mid-run** is invisible to the current process; the
  next pipeline run picks it up (the daemon paths are short-lived);
- a **failed** fetch is not cached — the empty list is returned for that call
  only, so a Plex that comes back up is used again without a restart;
- the cache is an **optimisation, not an invariant**. One daemon thread runs per
  dispatched item, so a burst can find the cache empty concurrently and fetch
  `/library/sections` more than once (measured: 10 simultaneous items ⇒ 10
  fetches). It is left unlocked on purpose — a lock would serialise the worker
  threads for a best-effort trigger, and the duplicate fetches all store the
  same answer. The shared `requests.Session` is likewise used concurrently,
  which `requests` does not guarantee; the cost of a lost race is one missed
  refresh, which the next dispatch repairs.

---

## Fail-soft contract

**Absolute.** The dispatch already happened; reporting it as a failure because
its notifier could not reach a media server would be a lie about what the
pipeline did (NE-DOIT-PAS-5 forbids the _silent_ failure, not the _survived_
one — hence a warning at every exit).

| Situation                       | Log                                                                | Result              |
| ------------------------------- | ------------------------------------------------------------------ | ------------------- |
| Server unreachable              | `plex.sections_unreachable` / `plex.refresh_unreachable` (warning) | `refresh → False`   |
| Bad token (401)                 | `plex.sections_http_error` with the status (never the token)       | `refresh → False`   |
| Refresh rejected (4xx/5xx)      | `plex.refresh_http_error`                                          | `refresh → False`   |
| Path in no section              | `plex.no_section_for_path`                                         | `refresh → False`   |
| Non-JSON / unparseable body     | `plex.sections_unparseable` with `error=<type>`                    | `refresh → False`   |
| Malformed `Location` shape      | parsed to a section with no roots                                  | `refresh → False`   |
| Transport raises a non-HTTP exc | `plex.refresh_unreachable` with `error=<type>`                     | `refresh → False`   |
| Section resolution raises       | `plex.section_resolution_failed` with `error=<type>`               | `refresh → False`   |
| Client raises anything          | `plex.refresh_failed` (subscriber, `error=<type>`)                 | dispatch unaffected |
| Success                         | `plex.refresh_triggered` (path, section, title)                    | `refresh → True`    |

`refresh()` is **total**: every caller of `_get` catches `Exception`, not just
`requests.RequestException`. That matters twice. Fail-soft is the obvious
reason; the other is the token — see below, a stack that escapes to a caller
which logs a traceback prints the credential.

The subscriber runs the call on a **daemon thread** (`plex-refresh`), per the
event-bus performance contract: subscribers return fast or hand the work off. Its
thread body catches `Exception` as a second belt, because an exception escaping a
daemon thread prints to stderr and would pollute an operator's run output.

Independently of both belts, `EventBus.emit` wraps every subscriber callback in
its own `try/except`, so even a failure to _start_ the thread cannot reach the
dispatcher.

An `ItemDispatched` whose `target_path` is `None` is skipped at DEBUG — the field
is additive (D1), so a `None` means "this emitter carried no folder", never
"guess one".

---

## Timeouts, attempts, and the no-circuit-breaker trade-off

```python
_TIMEOUT  = (2.0, 5.0)   # connect, read
_ATTEMPTS = 1
```

One attempt, short timeouts: this is a **trigger**, not a business API. A retry
loop against a dead server would multiply the delay the pipeline pays for
nothing, and the next dispatch (or the operator) retries naturally.

This client uses **raw `requests`**, not the shared `HttpTransport`. The reason
is the token: the transport logs URLs and wraps errors in messages this module
does not control, and the one hard guarantee here is that the credential appears
nowhere. Owning the HTTP call is what makes that provable.

The cost, stated plainly: **no circuit breaker**. A permanently-dead Plex is
paid at up to ~7 s per dispatched item, on a daemon thread — it never blocks the
bus, but a large batch against a dead server spawns one short-lived thread per
item. A failed `sections()` short-circuits before the second call, which bounds
most of it. If this ever hurts, the fix is a breaker around `sections()`, not a
move to the shared transport.

---

## Particularities

- **JSON only on request.** Without `Accept: application/json`, Plex answers XML
  for both endpoints.
- **`key` is a string** (`"3"`), not an int. It is interpolated into the refresh
  URL verbatim.
- **Refresh is asynchronous.** A 200 means _accepted_, not _scanned_. There is no
  completion signal short of polling the section, which this client does not do.
- **`Location` paths are server-side paths.** They match the pipeline's paths
  only because Plex and the pipeline run on the same host, against the same
  mounts. A containerised Plex with remapped volumes would need a translation
  layer — out of scope, and it would surface as `plex.no_section_for_path`
  rather than as a wrong scan.
- **Temporary sections (`097-TEMP`) are out of scope** — the staging area is not
  a Plex library.
- **A plex.tv user's picture needs no token.** `https://plex.tv/users/<uuid>/avatar`
  answers a 302 to the picture on `assets.plex.tv` (verified 2026-10-04 on the
  owner's uuid: 302, then 200 `image/png`). An account linked to Plex shows that
  address as its avatar (`personalscraper/app/accounts/avatar.py`, B-695); the
  browser fetches it, the server never does. An unknown uuid answers plex.tv's
  generic picture rather than a 404.

---

## Configuration

| Variable     | Default                  | Effect                                                                                                                           |
| ------------ | ------------------------ | -------------------------------------------------------------------------------------------------------------------------------- |
| `PLEX_URL`   | `http://localhost:32400` | Server root                                                                                                                      |
| `PLEX_TOKEN` | _(empty)_                | **Gates the feature.** Empty ⇒ the subscriber is never constructed, zero requests, one `plex_refresh_disabled` info line at boot |

Wiring goes through `subscribers.plex.build_plex_subscriber`, the **single
owner** of the gate, and both dispatch composition roots call it:

- `commands/pipeline.py::run` — the full pipeline;
- `commands/pipeline.py::dispatch` — the standalone step.

Both, not one: `personalscraper dispatch` emits `ItemDispatched` exactly like the
full run, so wiring only `run` left the documented step-by-step path dispatching
media that never reached Plex — the Margin Call bug, reproduced verbatim. Same
reasoning as `resolve_dispatch_authority` and
`maybe_run_post_dispatch_maintenance`, which are single owners for the same
parity reason.

The gate is the token alone and deliberately **outside** the `--headless` gate:
the other subscribers produce operator output a cron run may silence, while this
one makes the dispatched media visible — a headless run needs it exactly as
much. Construction is fail-soft too: a malformed `PLEX_URL` yields `None` and a
`plex_refresh_unavailable` warning rather than a failed boot.

---

## Manual probe

Read-only check that the server answers and the token is valid (never paste the
token into a shell history you keep — prefer the env var):

```bash
curl --connect-timeout 10 --max-time 30 -s \
  -H "X-Plex-Token: $PLEX_TOKEN" -H "Accept: application/json" \
  "$PLEX_URL/library/sections" | head -c 400
```

Triggering a real partial scan of one folder:

```bash
curl --connect-timeout 10 --max-time 30 -s -o /dev/null -w '%{http_code}\n' \
  -H "X-Plex-Token: $PLEX_TOKEN" \
  --get --data-urlencode "path=/Volumes/Disk2/medias/films/Margin Call (2011)" \
  "$PLEX_URL/library/sections/1/refresh"
```

`200` = accepted. This writes nothing to the media; it only asks Plex to look.
