# Digitalcore API Reference

Tracker: **digitalcore.club** (private English tracker, scene-oriented / 0-day, multi-content).
Base URL: `https://digitalcore.club` — official proxy: `https://prxy.digitalcore.club/`.
Client: `personalscraper/api/tracker/digitalcore.py` (`DigitalCoreClient`), a small JSON client of its own over the
shared `HttpTransport`, since the tracker does not speak Torznab (phase 4 of
`docs/features/backend-bricks/trackers-t1/DESIGN.md@b657c5957`, § 3.3). It ships **inert**: `enabled: false` in
`config.example/tracker.json5`, and no activation without `DIGITALCORE_API_KEY`. Its tests read the captures below
(`tests/unit/test_digitalcore_client.py`); no tracker was called to build it. It does not claim
`AccountStatsReadable` (§ Blocked).
The publisher (`personalscraper/api/tracker/digitalcore_publish.py`, K7 P16) ships just as inert: `accepts_uploads:
false`, and nothing is sent without the account's key and passkey (§ Upload).
Source: the tracker's rules and FAQ, read 2026-10-04 (sections « Ratio Rules », « Hit and Run », « Api », « VPNs »,
« IRC »), plus the four redacted captures of `docs/reference/_samples/digitalcore/` recorded the same day. Facts are
paraphrased. Where the FAQ and a capture disagree, the capture wins; where only the FAQ speaks, the fact is marked
"FAQ".

The website is hosted in Russia and VPN addresses are often blocked: a refused connection with a correct key is more
likely the network than the key. The official proxy above exists for that case.

---

## Scope

The pipeline consumes the **JSON search** and the **`.torrent` download** only.

| Capability | Endpoint                                  | Used by                                                   |
| ---------- | ----------------------------------------- | --------------------------------------------------------- |
| Search     | `GET /api/v1/torrents`                    | `DigitalCoreClient.search()` → `list[TrackerResult]`      |
| Download   | `GET /api/v1/torrents/download/{id}`      | `resolve_source()` for the grab and the cross-seed check  |
| Categories | none — a static table (§ Categories)      | `DigitalCoreClient.get_categories()`                      |
| Upload     | `POST /api/v1/torrents/upload`            | `DigitalCorePublisher` (§ Upload), K7                     |

Everything else is **documented, not wired** (§ Endpoints), but the film-data lookup the publisher makes. There is **no account-statistics endpoint** for a normal
key (§ Blocked), so the client does not claim `AccountStatsReadable` and the ratio is UNKNOWN in TorrentMate.

---

## Auth

Two secrets exist and they are **not** interchangeable.

| Secret               | Env var                | Role                                                                                       |
| -------------------- | ---------------------- | ------------------------------------------------------------------------------------------ |
| **API key**          | `DIGITALCORE_API_KEY`  | Authenticates API requests. **Gates activation.**                                          |
| **Announce passkey** | `DIGITALCORE_PASSKEY`  | Embedded in the `.torrent` files' announce; identifies the account. Authenticates nothing here. |

| Item       | Value                                                                              |
| ---------- | ---------------------------------------------------------------------------------- |
| Activation | `PROVIDER_CREDS["digitalcore"] = ["DIGITALCORE_API_KEY"]`                          |
| Non-gating | `PROVIDER_OPTIONAL_SECRETS["digitalcore"] = ["DIGITALCORE_PASSKEY"]`               |
| Transport  | `ApiKeyAuth(key, param="X-API-KEY", location="header")`                            |

The key is created on the account page (« Settings → Security → Generate a new API Key »), which also shows « How to
use it ». The tracker accepts it in **three forms**:

| Form                        | Notes                                                                                     |
| --------------------------- | ----------------------------------------------------------------------------------------- |
| Header `X-API-KEY: <key>`   | **Used by the capture** and by the client. Keeps the key out of every URL.        |
| `Authorization: Bearer <key>` | Accepted (account page).                                                                |
| Query `?apikey=<key>`       | Accepted (account page); avoid — a URL ends up in logs and in `source_url`-like fields.   |

A wrong or missing key answers **HTTP 401** with a JSON string body (`error-auth.json`): « Authentication Required:
No valid API Key, Passkey, or Login Cookie found. » — a bare string, not an object, and the same message whichever
secret is missing.

**The announce host.** The tracker rewrites `announce`, `source` and `private` server-side on upload, so a downloaded
`.torrent` never carries ours. The site's own profile page builds the announce URL as `<trackerUrl>/announce/<passkey>`,
and the public configuration its front-end ships names that `trackerUrl` (§ Upload, « The announce route »). No captured
`.torrent` confirms it. `DIGITALCORE_ANNOUNCE_URL` is read by no code. This document quotes no passkey.

---

## Endpoints

| Method + path                                   | Purpose                                                                                  | Status                  |
| ----------------------------------------------- | ---------------------------------------------------------------------------------------- | ----------------------- |
| `GET /api/v1/torrents`                          | Listing and search (parameters below)                                                    | **used**, captured      |
| `GET /api/v1/torrents/download/{id}`            | The personalised `.torrent`, by the numeric `id` of a search row                          | **used** (relative path, header key), not captured |
| `POST /api/v1/torrents/upload`                  | Multipart upload, the fields of § Upload. A duplicate answers **409** `{error: "Duplicate", torrent_id, torrent_name}` | **used** by the publisher, not captured (K7) |
| `GET /api/v1/moviedata/imdb/{tt}`               | Film data by IMDb id: the site's film id, which the upload carries                       | **used** by the publisher, not captured |
| `GET /api/v1/moviedata/guess?name=`             | Film data guessed from a release name                                                    | documented, not wired   |
| `GET /api/v1/moviedata/search?search=`          | Film data by text                                                                        | documented, not wired   |
| `GET /api/v1/moviedata/{id}`                    | Film data by site id                                                                     | documented, not wired   |

### Search parameters (as captured)

```
GET /api/v1/torrents?limit=100&index=0&page=search&section=all&sort=d&order=desc&dead=false
                    &searchText=<query>&categories[]=<ids>
```

| Parameter        | Value in the capture | Meaning                                                              |
| ---------------- | -------------------- | -------------------------------------------------------------------- |
| `searchText`     | `Inception`, `The Office` | Free text (the DESIGN notes an IMDb id may be prefixed into it) |
| `categories[]`   | see § Categories     | Category ids                                                         |
| `limit`, `index` | `100`, `0`           | Page size and offset; the TV capture returned exactly 100 rows, so it was **cut by the limit** |
| `page`           | `search`             | Constant                                                             |
| `section`        | `all`                | `new` \| `archive` \| `all`; both occur in the rows                  |
| `sort`, `order`  | `d`, `desc`          | By date, newest first                                                |
| `dead`           | `false`              | Hide torrents with no seeder                                         |

The rate limit is **not published**; the client uses the defensive profile of the family (15 s timeout,
3 attempts, circuit 5 failures / 300 s, 0.5 req/s).

---

## Search response

A plain JSON **array**, one object per torrent (`search-movie.json`: 20 rows; `search-tv.json`: 100 rows). Fields of
a row, as captured:

| Field                         | Meaning / mapped to                                                                              |
| ----------------------------- | ------------------------------------------------------------------------------------------------ |
| `id`                          | Numeric torrent id → `tracker_id`, and the `{id}` of the download path (read with `int()`: nothing else reaches the path) |
| `name`                        | The release name → `title` (the shared title parser reads quality tokens from it)                |
| `title`, `year`               | The work's title and year, as the site matched them (not the release name)                       |
| `category`                    | Category id (§ Categories)                                                                       |
| `size`                        | Bytes                                                                                            |
| `added`                       | `yyyy-MM-dd HH:mm:ss`, **no zone** → `upload_date` (zone assumed +02:00 by the DESIGN, unverified) |
| `seeders`, `leechers`, `times_completed` | Swarm counters                                                                |
| `frileech`                    | `1` = freeleech (34 of the 100 TV rows, 9 of the 20 movie rows) → `is_freeleech`                  |
| `imdbid2`                     | The `tt…` IMDb id; `imdbid` is the site's own numeric film id                                    |
| `type`, `numfiles`, `pack`    | `single` / `multi`, file count, pack flag (`pack` was `0` even in category 12 « PACKS » rows)     |
| `section`                     | `new` or `archive`                                                                               |
| `language`                    | Free text declared at upload (`english`, `polish`, `french`, …) or `null` — see § Language       |
| `cast`, `tagline`, `genres`, `rating`, `photo`, `firstpic` | Film metadata and artwork flags; unused                             |
| `p2p`, `unrar`, `3d`, `nuked`, `audioid`, `reqid`, `othergenre`, `preDate`, `comments` | Upload flags and counters; unused (`preDate` is `0000-00-00 00:00:00` when unset) |

**An answer with no body.** Some searches are answered HTTP 2xx with an empty body instead of `[]` (seen on the
preprod on 2026-12-25; no capture records it, so its meaning is read and not captured). The client reads it as a search
that found nothing: the empty list, a success for the circuit breaker and for the tracker's health. A 2xx whose body is
not empty and is not JSON (a page a proxy put there) is an `ApiError` of the `api` kind — « il répond par une erreur »
on the screens — never a decoding exception; its body's first characters go to the log line
`tracker_answer_not_json`, never to the message. The client's own reader (`_read_answer`) does this: `HttpTransport.get`
still raises on such a body for every caller that passes no reader.

**There is no info hash** in a row, and no download URL: the client builds the **relative** path
`/api/v1/torrents/download/{id}` itself (DESIGN § 3.3), and `HttpTransport.get_bytes` joins it onto the base URL with
the session's `X-API-KEY` header. With header auth an absolute URL read from a response would send the key to
whatever host it names, so every `download_url` the client produces is relative (a unit test asserts it, hostile row
included). The grab's hash cross-check has nothing to compare and is a no-op; the hash comes from the downloaded file.

---

## Categories

Ids from the FAQ. The client searches the film and series sets only.

| Group  | Ids                                                                                                              |
| ------ | ---------------------------------------------------------------------------------------------------------------- |
| Movies | 1 DVDR, 2 SD, 3 BluRay, 4 2160p, 5 720p, 6 1080p, 7 PACKS, 38 Bluray/UHD                                         |
| TV     | 8 720p, 9 1080p, 10 SD, 11 DVDR, 12 PACKS, 13 2160p, 14 BluRay, 15 SPORTS                                        |
| Other  | 17 Unknown; Apps 18 0DAY, 20 PC, 21 Mac, 33 Tutorials; Music 22 MP3, 23 FLAC, 24 MTV, 29 PACKS, 39 DVD, 40 Bluray; Games 25 PC, 26 Consoles, 27 Mac, 42 XXX, 43 ROMS; 28 Ebooks, 44 Audiobooks; XXX 30–37, 41 |

There is **no anime and no documentary class**, and no per-kind split: every film kind maps to the movie ids, every
series kind to the TV ids (DESIGN § 3.5).

### What `index.json` shows for `categories[]`

`index.json` records the request line of each capture. It prints the category filter as **one bracketed value**:
`categories[]=[1, 2, 3, 4, 5, 6, 7, 38]` (movies) and `categories[]=[8, 9, 10, 11, 12, 13, 14, 15]` (TV) — a single
`categories[]` parameter whose value is the string `[1, 2, …]`, not one `categories[]=1&categories[]=2…` pair per id.

Whether the tracker applied it is **not proven**. Every 200 answer is consistent with a filter that worked: the movie
rows carry only categories 4, 5, 6, 38 and the TV rows only 8, 9, 10, 12, 13 — none outside the requested sets. But a
text search for « Inception » or « The Office » would land mostly in those categories anyway, so the capture cannot
tell « applied » from « ignored ». Reported, not fixed: `scripts/capture-tracker-sample.py` is out of this document's
scope. The client sends one `categories[]` per id, as the DESIGN's request shape says (a unit test pins the encoding on the
wire); whether the tracker honours it against a query that would otherwise match another category is still not proven
by a capture, and stays the operator's manual E2E.

---

## Upload

`POST /api/v1/torrents/upload`, multipart, the key in the `X-API-KEY` header (the profile page shows one key at a time,
« No API key active » or its id, and no scope). Written by K7 P16 (R8, R10); **no upload was ever
made or captured**, so everything below is read, not observed.

### What was read, and what could not be

| Source                                                                                                 | Read on    |
| ------------------------------------------------------------------------------------------------------ | ---------- |
| The FAQ's « Api » section (signed in, by the operator): the endpoint and its field names                | 2026-10-04 |
| The site's own front-end code, public static files with no account: the upload page, the profile page, the public configuration. The upload page names every field it sends and what it does with the answer | 2026-12-21 |

**Unread — the rules, the FAQ and the upload policy are served only to a signed-in account** (`GET /api/v1/rules`,
`/faq` and `/upload-policy` answer 401 without a key; the site's « uploading for beginners » guide is a forum topic).
So this document does **not** say, and the publisher guesses none of them: the lowest rank that may upload and the rank
from which an upload skips moderation (the page reads both from the policy), a daily or hourly upload limit, the
largest `.torrent`, the piece sizes, the bound of the NFO, the naming rules of a release, banned groups and sources, what
a moderator checks and how the answer tells it, and the exact value the site gives its rewritten `source`.

### What an upload carries

The upload page's form, as its code builds it. A field marked *always* is sent whatever the form holds.

| Field | Value | Used by the publisher |
| --- | --- | --- |
| `file` | the `.torrent` | yes |
| `category` | the id of § Categories; the page refuses an upload without one | yes |
| `anonymousUpload` | `true` or `false`, *always* | yes, **`false`** (the account's own name, as every other tracker) |
| `nfo` | one text box, « NFO, release notes, screenshots, and BBCode »: the description, in BBCode (`[b] [i] [u] [c] [color] [url] [img] [video] [nfo] [spoiler] [hr] [*]`, a table too), *always* | yes: the description, then the release's NFO in `[nfo]` |
| `imdbId` | the **site's film id** the page reads from `GET /api/v1/moviedata/imdb/{tt}` (`id`, else `internalId`, else the `tt…` itself), `0` when none; asked for categories 1–14 and 38 | yes |
| `mediainfo` | a MediaInfo or BDInfo text report | yes, when the report was read |
| `firstpic` | a direct preview image URL | yes, the poster, when the library has one |
| `language` | free-text tags (« e.g. english ») | **no**: the tags are the site's words and none is documented for a French library's tags |
| `othergenre` | tags and genres, for games, xxx and music | no |
| `reqid`, `p2p`, `unrar` | the request answered; flags | no (optional) |
| `section`, `frileech` | `new` or `archive`; freeleech: shown to the highest ranks only (class 75 and above) | no |
| `requestModQueue`, `modQueueMessage` | ask for the moderation queue, shown to the ranks that skip it | no |
| `gameId`, `gameUrl` | games | no |

The page sends **no title**: the sheet is named from the `.torrent` (its answer returns `name`). The site rewrites the
torrent it was given (`announce`, `source`, `private`), so the hash it serves is never ours and the cross-seed's step
12 (take the site's own torrent) always runs.

Step 12 needs the `id` of the answer to download the site's torrent. When the answer gives no usable id (a 2xx the code
cannot read, § The answer), there is nothing to download: the publisher's `fetch` raises `NotImplementedError`, the
engine keeps our entry, and the entry's hash is **ours, not the site's**. The pair ends `active` with no site id and the
publication is `sent` (DESIGN § 2.6 row 2). The site's rewritten torrent is then not taken, so that entry is not the one
the site lists.

What the page tells the uploader to include (its own text): MediaInfo of at least one file for a multi-file release,
screenshots of at least one file for movies, TV, games and xxx, the IMDb link for movies and TV, an NFO for a scene
release, the correct category, tags for games, xxx and music, a preview image; « Torrents missing required
information may be removed ». The publisher **cannot add screenshots**: the page uploads them to the site's image host
with a token of its own, which this repository does not use.

### The answer

- **Taken**: a 2xx whose body is a JSON **object**; the page then opens `/torrent/{id}/{name}`, so the object holds `id` and
  `name`. No info hash is read in the code, and none is assumed: the hash comes from the site's own `.torrent`, which
  `GET /api/v1/torrents/download/{id}` serves to the uploader.
- **Refused**: the page shows, for an answer that is not that object: a 409 `{error: "Duplicate", torrent_id,
  torrent_name}` as « The release '…' already exists on the site. Please check torrent ID: … »; otherwise the body when it
  is a string, else `data.message`, `data`, `message`. A 401 is a bare JSON string (§ Auth).
- A body that is the site's page (HTML) where JSON was expected is a routing fault of the site, which the page names.
- **Not settled**: the page also counts a 2xx whose body is a string as a failure and shows it. Its status code is not
  known. The publisher follows the design (K7 § 2.6): a 2xx that is not the object is *accepted, not understood*, never a
  refusal and never sent again.
- The page's wait is unbounded; the publisher's are 10 s to connect and 120 s to answer, with no retry.

### Categories chosen

The ids are the FAQ's (§ Categories). The publisher chooses by the release's own tags, which is how every release of the two
captures sits: a 2160p, 1080p, 720p or SD rip in the class of its line count (movies 4, 6, 5, 2; TV 13, 9, 8, 10), and a
whole season — `S06` with no episode, which is what the 41 rows of class 12 « PACKS » of the TV capture are — in 12.
**Left out**: the discs and remuxes, whose class the movie capture shows both ways (a UHD remux sits in 4 and in 38, a
COMPLETE UHD BLURAY in 38), and sports (15): a name with `COMPLETE`, `REMUX`, `BDMV` or `ISO` is `category_unknown`, and the
library has no sports category. Every film kind goes to the movie classes, every series kind to the TV classes (no anime,
documentary or stand-up class exists).

### The announce route

The profile page builds `<trackerUrl>/announce/<passkey>`; the public configuration of the front-end gives the
`trackerUrl` (the tracker's own host, under the site's domain). The torrent TorrentMate builds announces there and carries a
`source` of its own, only so that its hash differs from its origin's: the site rewrites both when it takes it.

### Who may upload, and what the key may do

Not read (above). A refusal says it (4xx, its words are kept), and a 401 or a 403 does not switch the tracker off.
The same key is the search's: no scope separates reading from writing, so the only guard is `accepts_uploads`, off in
`config.example/tracker.json5`.

### Drafts

None. The upload page keeps its draft in the browser's own storage (`upload-draft:v1:<account>`), with no call to the
site: the tracker documents no draft, so the publisher **publishes only**.

### Asking by hash

The site answers no question by hash: a search row carries none (§ Search response) and the torrent is rewritten, so an
unanswered sending cannot be asked of the site. It stays the operator's eyes (K7 O-2), as C411's does: the entry stays
and shares.

---

## Blocked for normal keys

The FAQ is explicit: a normal API key **cannot** reach torrent detail, comments, peers, the snatch log, **profile
data**, the mailbox, admin functions or edits.

Consequence, for the DESIGN's T-1: **no account-statistics endpoint exists for digitalcore.** The ratio, the volumes
and the Hit-and-Run count are UNKNOWN in TorrentMate (T-1 = A). The client does not claim `AccountStatsReadable`, and
the ratio is never computed locally or scraped from the site's pages unless the operator orders it for this tracker
(T-1 = B).

This is why digitalcore has **no account observation row**: the statistics poll (`app/trackers/stats_poll.py`) reads
only the clients that claim `AccountStatsReadable`, counts every other as unknown and writes nothing for it — no
`tracker_observation`. It is the tracker's limit, not a fault of the client.

---

## Economy

All from the rules and the FAQ; nothing here is verified by a capture.

- **Ratio** = uploaded / downloaded. **Required ratio 0.5**: below it, the account enters a **5-day ratio watch**; if
  it is not back above 0.5 by then, leeching is revoked (the account stays enabled).
- **HIT AND RUN**: a torrent downloaded to **10 % or more** must be seeded **5 days** *or* until its ratio reaches
  **1:1**, whichever comes first. A torrent not announced for an hour during that period shows as a HIT AND RUN.
  **Freeleech is not exempt.** Only successful announces count; the site's timer is the source of truth.
- **To fix**: **10 days** to seed it back; after that, the mark can still be removed at a price (points, upload
  credit or a donation).
- **Sanctions**: **5** marks ⇒ a warning; **more** ⇒ a **download ban** until they are fixed. The removal list is
  cleaned periodically.

For the config's `economy` block (DESIGN T-4): `account_min_ratio` = 0.5 (the account's required
ratio), `min_seed_time` = 5 days, `hit_and_run_grace` = 10 days are the site's figures; the ratio target stays the
operator's choice. `hit_and_run_min_downloaded` = 0.1 is the site's 10 %: a dead download at or above it stays in the
client until its obligation is met, instead of being replaced. These replace the older public hint
« ratio 1.0, seed 5 days » of the Jackett definition, which the site's own pages contradict.

Because TorrentMate cannot read this account's marks, the 5-day seed is a rule the engine must **respect by design**
(never remove a digitalcore torrent younger than 5 days or below 1:1), not a state it can check.

---

## Rules that affect grabbing

- **Cross-seed is explicitly allowed.** The tracker rewrites `announce`, `source` and `private` on upload, so a
  cross-seeded torrent is a new `.torrent` of the site's, never the original file. The DESIGN's cross-seed engine
  searches candidates by release name and verifies them by the downloaded `.torrent`'s file layout; with no info
  hash in the answer, that download is the only check, bounded by the engine's daily quota.
- **`.torrent` files are personal**: never shared, never re-hosted (debrid services included), and **no extra
  trackers, no DHT, no PEX** — a client adding one risks the account. One account per lifetime.
- **Scene-oriented**: English, 0-day, scene-style release names (`Title.Year.1080p.WEB-DL.DDP5.1.H.264-GROUP`).

### Language

« digitalcore n'est pas un tracker français » (the operator's word). Its releases **rarely carry French audio**:
French audio is **never assumed** from this tracker. The language is read from the **release name tags**
(`MULTi`, `FRENCH`, `VOSTFR`, `DUAL`, …) or from its **mediainfo**, as for any tracker. The row's `language` field
is free text declared by the uploader and was `null` on 12 of the 20 movie rows (`english` on the others); the
TV capture mixes `english`, `polish` and some `french` rows, so it is not a substitute for the name tags. The value
of this tracker for a French library is its VO and MULTI releases and its cross-seed.

---

## IRC announces

`irc.digitalcore.club`, TLS port 7000, channel `#announce` — read by autobrr. Not used by TorrentMate.

---

## Known errors

| Symptom                              | Cause / fix                                                                          |
| ------------------------------------ | ------------------------------------------------------------------------------------ |
| `401`, « Authentication Required: … » | No valid key sent, or a wrong one. The JSON body is a bare string.                  |
| Connection refused / times out       | The site is hosted in Russia and blocks many VPN addresses; use the official proxy.  |
| `409` `{error: "Duplicate", …}`      | Upload only: the torrent already exists (`torrent_id` and `torrent_name` name it).   |
| Downloads refused / leeching revoked | Ratio under 0.5 after the 5-day watch, or a download ban from HIT AND RUN marks.     |

---

## Not in this repo

- No secret of any kind: this document quotes **no** API key, passkey or announce URL.
- Samples: `docs/reference/_samples/digitalcore/` — `error-auth.json`, `search-movie.json`, `search-tv.json` and the
  `index.json` listing request, status and auth of each; recorded 2026-10-04 by
  `scripts/capture-tracker-sample.py digitalcore` with the key as header `X-API-KEY` (the key never appears in a
  URL, so nothing needed redacting there). They are the fixtures `tests/unit/test_digitalcore_client.py` parses.
- **Not captured**: the download endpoint (a `.torrent`), the answer with no body (§ Search response), the upload and the film-data lookup it
  makes (§ Upload), and every other endpoint but the search.
