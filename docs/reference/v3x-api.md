# V3x API Reference

Tracker: **v3x.club** (private French tracker, multi-content).
Site: `https://v3x.club` — API: `https://api.v3x.club`.
Client: `personalscraper/api/tracker/v3x.py` (`V3xClient`), a small JSON client over the shared
`HttpTransport` (phase 3 of `docs/features/backend-bricks/trackers-t1/DESIGN.md@b657c5957`, § 3.2). It ships
**inert**: `enabled: false` in `config.example/tracker.json5`, and no activation without `V3X_API_KEY`.
Its tests read the captures below (`tests/unit/test_v3x_client.py`); no tracker was called to build it.
The client also reads the account statistics (`GET /api/me`, phase 5) and claims `AccountStatsReadable`.
The publisher (`personalscraper/api/tracker/v3x_publish.py`, K7 P16) ships just as inert: `accepts_uploads: false`
in `config.example/tracker.json5`, no key, no publication; its tests serve every answer, none calls v3x.
Source: the tracker's members' wiki, read 2026-10-04 (slugs cited per section), plus one
redacted capture of the search endpoint recorded the same day
(`docs/reference/_samples/v3x/`). The upload rules (§ « Upload ») were read again on 2026-12-21 in the wiki's
articles, which the site serves with its front-end code: no sign-in, and no request to the API. Shape and
economy section follow `c411-api.md`.

**Captures.** `GET /api/me` is captured in `_samples/v3x/account-stats.json` (2026-12-03,
allow-listed figures only). The wiki documents Torznab, not the `/indexer/search` path the capture script
calls; that path is known from the capture alone.

---

## Scope

| Capability               | Endpoint                                         | Used by                                                  |
| ------------------------ | ------------------------------------------------ | -------------------------------------------------------- |
| Search (JSON)            | `GET /indexer/search`                            | `V3xClient.search()` → `list[TrackerResult]`             |
| Account stats            | `GET /api/me`                                    | `V3xClient.account_stats()` → `TrackerAccountStats`      |
| `.torrent` download      | `GET /torznab/download?id=<uuid>&apikey=<key>` (the row's `download` URL) | `resolve_source`, from the URL the search returned (see Download) |
| Torznab search           | `GET /torznab/api?t=search\|movie\|tvsearch`     | documented, not wired                                    |
| Categories tree          | `GET /api/categories`                            | documented, not wired                                    |
| Upload                   | `POST /api/torrents`                             | `V3xPublisher.send()` (§ Upload)                         |
| Exists by info-hash      | `GET /api/torrents/exists?infohash=<hex>`        | `V3xPublisher.ask_by_hash()`, for an unanswered upload   |
| The site's `.torrent`    | `GET /torrents/<id>/download`                    | `V3xPublisher.fetch()`, when the site's hash is not ours |
| Check a `.torrent`       | `POST /api/torrents/check`                       | documented, not wired                                    |
| Drafts                   | `POST /api/drafts`, `GET /api/drafts`, …         | documented, not wired (publish only until their answers are read) |
| NFO fix, presentations   | `PATCH /api/torrents/<id>/nfo`, `…/description`  | documented, not wired                                    |

---

## Hosts

| Role              | URL                                          | Note                                                           |
| ----------------- | -------------------------------------------- | -------------------------------------------------------------- |
| Site              | `https://v3x.club`                           | Fallback site domain `v3x.tw` (redirects to `v3x.club` today). |
| API               | `https://api.v3x.club`                       |                                                                |
| Announce          | `https://announce.v3x.club/announce/<passkey>` | Carries the passkey — never written in any file.             |
| Announce, reserve | `https://tk.v3x.tw/announce/<passkey>`       | Same tracker, same passkey, same stats.                        |

Every `.torrent` generated since 2026-08-20 carries both announce routes, so a client
keeps seeding if one host is unreachable. (wiki: `plan-de-secours`, `passkey-announce`)

---

## Auth

Two secrets exist and they are **not** interchangeable.

| Secret               | Env var         | Role                                                                                                     |
| -------------------- | --------------- | -------------------------------------------------------------------------------------------------------- |
| **Scoped API key**   | `V3X_API_KEY`   | Authenticates API calls (search, `/api/me`, download). **Gates activation** of the client.       |
| **Announce passkey** | `V3X_PASSKEY`   | Embedded in `.torrent` files and announce URLs; identifies the account to the tracker. Never authenticates the API. |

- API keys are created in « Réglages ▸ Intégrations » (« Clés API à droits limités »; one
  wiki page says « Réglages ▸ API »). A key is shown once and is revocable.
- Three scopes: `torznab` (search and read), `upload`, `drafts`.
- `Authorization: Bearer <key>` works for **every** scope and is the recommended form.
  `?apikey=<key>` is accepted **only** for the `torznab` scope. `X-Api-Key` and an
  `apikey` header are **not read**. (wiki: `api`, `api-upload`)
- The passkey lives in « Réglages ▸ Connexion au tracker » and can be regenerated;
  regenerating invalidates every `.torrent` already downloaded. Seeding from several
  machines with one's own passkey is allowed (upload is counted per machine); sharing a
  passkey with another person is a ban offence. (wiki: `passkey-announce`)
- `GET /api/me` accepts a key of **any** scope, so no scope beyond `torznab` is needed to
  read account stats.

Capture facts (2026-10-04): `/indexer/search` took the key as `?apikey=`; a bad key (or one
without the `torznab` scope) returned **HTTP 401** with the JSON body
`{"error":"Invalid API Key or missing 'torznab' scope"}` (`_samples/v3x/error-auth.json`).

---

## Search — `GET /indexer/search`

Known from the capture only (the wiki does not document this path).

```
GET https://api.v3x.club/indexer/search?q=<query>&cat=<2000|5000>&limit=100&apikey=<key>
```

Response: JSON `{"results": [ … ]}`, one object per torrent. Fields seen on every item of
`search-movie.json` (12 items) and `search-tv.json` (17 items):

| Field                  | Meaning / observed value                                                              |
| ---------------------- | ------------------------------------------------------------------------------------- |
| `title`                | Release name, kept as released (not normalised: `Inception.{2010}.MULTi…`, `The Office`). |
| `details`              | `https://v3x.club/torrents/<uuid>` — the torrent's page; the id is a UUID.            |
| `download`             | `https://api.v3x.club/torznab/download?id=<uuid>&apikey=<key>` — **carries the key** (redacted in the capture). |
| `size`                 | Bytes, integer.                                                                       |
| `seeders`, `leechers`, `grabs` | Integers.                                                                     |
| `infohash`             | 40-char lowercase hex.                                                                |
| `category`             | Newznab family: `2000` / `5000` in the capture.                                       |
| `pubdate`              | **ISO 8601 UTC with milliseconds** (`2026-10-03T08:18:36.751Z`).                      |
| `tmdbid`               | TMDB id; present on every item.                                                       |
| `tvdbid`               | TVDB id or `null` (always `null` on movies; `null` on one TV item whose `tmdbid` differs from the show's). |
| `language`             | A label, not a title token: `Multi (FR inclus)` or `VOSTFR` in the capture.           |
| `downloadvolumefactor` | `1` (counted) or `0` (freeleech). `0` seen on two full-series packs.                  |
| `uploadvolumefactor`   | `1` on every item.                                                                    |

Observations that bear on the client:

- The `download` URL embeds the API key, so a client must treat it as sensitive (redact in
  logs) and never persist it.
- `tmdbid` is not always the show's: an item titled `The Office` carries `tmdbid` 573134,
  and the UK version (`tmdbid` 2996) also answers the query.
  The TMDB identity hard-filter is therefore needed on this tracker too.
- Full-series packs (`iNTEGRALE`) coexist with per-season torrents (see Catalogue).
- The `cat` filter accepted a single family per call in the capture; combining families
  (`2000,5000`) was not exercised.

The wiki's Torznab API (below) also exposes `tmdbid` / `tvdbid` search parameters; the
client searches by title as `c411` does (DESIGN § 2.2).

### Torznab (documented, not wired)

```
GET https://api.v3x.club/torznab/api?apikey=<key>&t=search|movie|tvsearch[&cat=…]
```

RSS 2.0. `t=movie` and `t=tvsearch` accept `tmdbid`; `t=tvsearch` also `tvdbid` (resolved
through TMDB; both ids are exposed per result). In Prowlarr the Generic Torznab URL is
`https://api.v3x.club/torznab` **without** `/api`. v3x is an official indexer in Jackett
(≥ v0.24.2434) and Prowlarr. (wiki: `torznab-categories-rss`, `prowlarr-v3x`,
`jackett-v3x-custom`)

---

## Account stats — `GET /api/me`

**Answers DESIGN T-1 for v3x.** Any key scope, `Authorization: Bearer <key>`:

```
GET https://api.v3x.club/api/me
```

Captured shape (`_samples/v3x/account-stats.json`; leaves outside the allow-list are written
`DROPPED`, and one key holding a dropped text is written `DROPPED_KEY16`): a flat object with the
wiki's `uploaded`, `downloaded`, `ratio`, `buffer`, `bonusPoints`, `freeleechTokens`,
`invitesLeft`, `seeding`, `leeching`, `hitAndRun`, plus fields the wiki does not show: `id`,
`role`, `createdAt`, `lastLoginAt`, `lastVisitDay`, `downloadedReal`, `pointsPerHour`,
`seedTimeSeconds`, `level`, `xp`, `nextLevelXp`, `prestige`, `hitAndRunMax`, `hitAndRunExempt`,
`ratioFloor{floor, warnAt, level}`, `warnings`, `freeleech`, `freeleechUntil`,
`globalFreeleech`, `globalFreeleechUntil`, `releaseFreeleech[]`, `appearance{theme, accent}`.

Volumes (`uploaded`, `downloaded`, `buffer`) are in **bytes**. `ratio` is the figure the
tracker recognises, which is what the Trackers page needs (NE-DOIT-PAS-1: never a locally
computed figure). `hitAndRun` is the account's unresolved H&R count: an integer in the
capture (`0`). `ratioFloor` carries the tracker's own ratio floor and warning level (values
not captured: outside the allow-list).
(wiki: `api`)

`V3xClient.account_stats()` sends the key as `Authorization: Bearer` only and maps `uploaded`, `downloaded`,
`ratio`, `bonusPoints` (the token balance), `pointsPerHour` (what the account earns an hour; the capture dropped its value, so one that is no
number stays absent) and `hitAndRun` (the H&R count). A `null` ratio stays absent; a missing figure is an `ApiError`.

---

## Download

Two routes exist:

| Route                                                             | Auth             | Source             |
| ----------------------------------------------------------------- | ---------------- | ------------------ |
| `GET https://api.v3x.club/torrents/<id>/download`                 | Bearer           | wiki `api`         |
| `GET https://api.v3x.club/torznab/download?id=<id>&apikey=<key>`  | query `apikey`   | the search capture |

Both return a personalised `.torrent` (the passkey is embedded). `<id>` is the UUID that
ends the `details` URL. The client downloads from the search result's own `download` URL, the
one the capture proves to exist: `resolve_source` hands it to `HttpTransport.get_bytes`, which uses an
absolute URL verbatim and does not append the key a second time. That URL carries the key, so the
structured logger redacts it. The Bearer route would keep the key out of the URL; it is not used because no
capture proves it. Neither route has a downloaded-file capture yet.

---

## Upload — `POST /api/torrents`

**R7 (K7 DESIGN § 1.5), read 2026-12-21.** The rules below are the wiki's (`api-upload`, `api`, `premier-upload`,
`prerequis-publication`, `creer-torrent`, `nommer-release`, `regles-films-videos`, `description-nfo`,
`outils-nfo-mediainfo`, `devenir-uploadeur`, `pratiques-interdites`, `teams-interdites`, `catalogue-v3x`, `rate-limit`).
**No upload and no answer was ever captured**: every shape is the wiki's words, and the publisher reads a 2xx it does not
understand as « accepted, no site id », never as a refusal. What the wiki does not say is listed at the end (« Not read »):
none of it is guessed.

`api/tracker/v3x_publish.py` (`V3xPublisher`) builds this request. Its keys are the optional `V3X_UPLOAD_API_KEY` (scope `upload`) and
`V3X_PASSKEY`; without either it publishes nothing and the search is untouched. The example configuration keeps
`accepts_uploads: false`, so nothing is sent until the operator turns it on.

### Request

`POST https://api.v3x.club/api/torrents`, `multipart/form-data`, `Authorization: Bearer <key>` **only**: the write scopes refuse
`?apikey=`, and `X-Api-Key` or an `apikey` header are not read. The key's scope is `upload`; the site's own route
`/torrents/upload` takes a session cookie and answers `unauthenticated` to a key. A key is made in « Réglages ▸ Intégrations ».

| Field | Rule | What TorrentMate sends |
| --- | --- | --- |
| `file` | the `.torrent`, mandatory, 32 MiB at most (413 `file_too_large`) | the torrent built for the pair, named `<release>.torrent` |
| `categoryId` | the id of a **sub-category**, mandatory; a root id is refused (400 `invalid_category`); the tree is `GET /api/categories` | read from the tree just before the sending, by the sub-category's name (§ Categories) |
| `rightsDeclared` | `true`, mandatory (400 `rights_not_declared`) | `true`: the declaration of the right to share the content, made in the account's name; nothing leaves without the person's gesture |
| `tmdbUrl` or `tmdbId`, and `nfo` | mandatory for a film or a series; `api-upload` says « `tmdbUrl` (lien TMDB/IMDB) OU `tmdbId` », and `prerequis-publication` « un lien TMDB ou IMDB valide » | `tmdbUrl`: `https://www.themoviedb.org/movie/<id>` or `/tv/<id>` (the wiki's example form), else `https://www.imdb.com/title/<id>/` when the library holds only an IMDb id. A medium with neither id is the `medium_unidentified` issue: nothing is sent |
| `noTmdb` | `true` lifts the TMDB link for content absent from TMDB: « sport, émission, vidéo amateur » (`api-upload`); then a clean `title` and a description are given | not sent: the sub-categories TorrentMate takes are a film, a series and a documentary, which carry a TMDB record. The wiki does not say whether « émission » covers the library's `tv_programs`, `standup` or `theater`, which have no documented sub-category either |
| `nfo` | text; **for a video it must hold a real dump** (MediaInfo text, FFProbe json/xml or BDInfo), else 400 `mediainfo_required`; a name-only NFO is refused. For a pack, one episode's MediaInfo is enough | the release's own NFO, with MediaInfo's report of the main video appended when the NFO holds none; the report alone when there is no NFO |
| `description`, `descriptionFormat` | `standard` (BBCode) or `html` (reserved to members who may); 300 000 characters at most | the sheet's BBCode, `standard` |
| `title` | the clean displayed title; for a film or a series the TMDB reference fills it (`nommer-release`: « rien à mettre dans `title` pour un film/série ») | not sent |
| `releaseName` | the release name shown when the `.torrent` carries another; empty means the torrent's own name, the default | not sent: the torrent's name is the release's |
| `posterUrl`, `backdropUrl` | direct links; **an untrusted host refuses the whole upload** (400 `image_host_untrusted`, `field`); a film's or a series' poster comes from TMDB by itself | not sent |
| `language` | optional; its values are not documented | not sent: the name carries the tag |
| `anonymous`, `teamRelease` | optional; `teamRelease` absent means the team badge when the account is in a team | not sent |
| `exclusive`, `teamAccord` | ignored by the site (since 20 Nov and 3 Oct 2026) | not sent |
| `virusTotalUrl` | software and PC games only (20 links at most) | not sent: no video needs it |
| `customSources`, `customSourcesUnknown`, `fanEdit`, `generateDescription`, `musicStyles` | optional: remux customs, fan edits, generated descriptions, music | not sent |

`GET /api/torrents/exists`, `POST /api/torrents/check` and an image host (`POST /images/upload`, 16 MiB, 1 000 a day) take the
same key.

### The torrent

- **v3x rewrites the `.torrent` at upload**: it forces the private flag, injects `source = "V3X"` (the tracker's own info-hash)
  and removes other trackers' house keys. It **never** changes the content (tree, extras, split, byte for byte). The announce in
  the torrent does not matter: v3x regenerates the file with the account's passkey when it is downloaded.
- A torrent created on the site's own page already carries the site's hash and seeds as it is. TorrentMate builds its torrent
  with `source = "V3X"` and the private flag, so the hash it computes is expected to be the site's; the answer's `infoHash` is compared
  all the same, and the site's own file is downloaded when they differ (`GET /torrents/<id>/download`, `Authorization: Bearer`,
  available « even before validation » to the uploader).
- Piece size: **not stated** anywhere (§ Not read). A file still downloading (zeros, `.!qB`, `.part`) is refused.
- Seeding order: nothing asks the torrent to be shared when it is submitted (unlike C411): the page tells the uploader to seed right
  after the publication, from the site's file. An account's own uploads are exempt from HIT AND RUN.

### Naming and content rules (what the sheet must already respect)

(wiki: `nommer-release`, `regles-films-videos`, `pratiques-interdites`, `teams-interdites`)

- **The release's original name stands**, as it circulates: not normalised, not reordered, the spaces and brackets of an original name
  kept, no extension at the end (the site removes it). v3x never renames a release; its naming format
  `Title.Year.Language.Resolution.Source.Audio.Codec-GROUP` applies only to a name the uploader makes. TorrentMate makes none
  for v3x (no `ReleaseNamer`).
- A language tag (`MULTI`, `VFF`, `VFQ`, `VOSTFR`, `VO`) is mandatory when the uploader names the release; an original group name
  without it is kept and the language is read on the sheet (5 Dec 2026).
- Markers a name must carry: `AI.UPSCALED` (an AI upscale, SD or 720p to 1080p at most, always reviewed), `AI.DUB`, `AI.SUB`, `BONUS`;
  `INTEGRALE` or `COMPLETE` only for a pack of all the seasons aired.
- Refused sources: CAM, TS, TC, HDCAM, every screener (SCR, DVDSCR, BDSCR, WEBSCR), an MD recording, anything under 480p, a transcode
  (an encode of an encode), rips of DDL or public sites (Wawacity, YTS…: 400 `ddl_source`, with the word and `where` = `name`, `file` or `nfo`).
- A team in « on request » or « refused » policy refuses a re-upload of its tag (`team_reupload_ask`, `team_reupload_forbidden`). The
  list of banned teams is live on the site, not in the wiki's text. A release with a second tag after another group's
  (`…-Mjc-Dread-Team`) is refused.
- Removing or changing a tag, or the NFO, to pass a filter is a forbidden practice (detag).
- A series: one episode or one whole season per torrent, never mixed. An episode published beside a pack of the same release that has
  a seeder is a duplicate (20 Dec 2026).

### Duplicates

The site refuses the same info-hash (after its normalisation) **and** the same content (same files, same sizes) under another
piece size or packaging. Several encodes of one title coexist.

### Answers

JSON body, `{ "error": "<code>", … }` on an error: the code is what a client branches on.

| Status | Body | Meaning |
| --- | --- | --- |
| 201 | `{ id, status, infoHash, uploadBonus }` | taken. `status` is `active` (published directly) or `pending_review` (Team Pending) |
| 200 | `{ id, status, resubmitted: true }` | the account's own earlier, refused release, reactivated |
| 200 | `{ id, enriched: true, updated, ignored }` | the account's own sheet already existed; only its poster metadata was updated |
| 409 | `{ error: "duplicate", id, infoHash }` | same info-hash; `id` is the existing sheet. Two simultaneous uploads of one torrent: the loser gets this, never a 500 |
| 409 | `{ error: "duplicate_content", id, name }` | same content under another hash |
| 400 | `validation`, `invalid_category`, `rights_not_declared`, `mediainfo_required`, `nfo_required` (music), `image_host_untrusted` (+ `field`), `ddl_source` (+ `mark`, `where`), `nfo_wrong_file` (+ `file`), … | a field missing or invalid |
| 401 | `unauthenticated` | key absent or invalid |
| 403 | — | a key of the wrong scope; `upload_blocked`: the staff suspended the account's sending, drafts included |
| 413 | `file_too_large` | the `.torrent` is over 32 MiB |
| 429 | `review_quota` | too many uploads waiting for review (§ Moderation) |

K7 reads them as DESIGN § 2.6 says. A 2xx is accepted, the site's `id` and `infoHash` kept when the answer holds them
(`Published(site_id, info_hash)`). **Every 4xx is a refusal, a 409 and a 429 included**: the row says `duplicate` or `review_quota`, and
whether to reuse the existing sheet is a person's choice (the wiki's « treat a 409 as present » is the official import tool's). A
timeout, a lost connection, a 3xx and a 5xx are *unanswered*.

### The question by hash

`GET /api/torrents/exists?infohash=<hex>` with the upload key (scope `upload` or `torznab`), case-insensitive:
`{ "exists": true, "id", "name", "slug", "status": "active" }` or `{ "exists": false }`. K7 asks it of an **unanswered** upload
(DESIGN § 2.6): « it is there » makes the publication `sent`. Anything else (not there, not understood, no answer) proves nothing, and the
person's word decides (O-2). `POST /api/torrents/check` (the `.torrent` itself, with the content hash too) is documented and not used.

### Moderation and limits

(wiki: `devenir-uploadeur`, `prerequis-publication`, `rate-limit`)

- A member's upload goes through **Team Pending**, a reviewer who validates or refuses (a refusal opens a thread on the sheet, and the
  same torrent corrected is resubmitted). A **Certified** uploader (75 validated publications) publishes directly; an AI upscale is always reviewed.
- Quota of uploads waiting for review at once: **5** (Novice), **15** (Apprentice, 5 validated), **40** (Confirmed, 15 validated); over it,
  429 `review_quota`. Drafts do not count.
- Rate limit: the general API is 200 requests a minute per key; the site's manual upload, 20 per 10 minutes, is not the API's.
- The API does not announce a reviewer's decision, and whether `exists` answers another status than `active` for a sheet awaiting review
  is not documented.

### Categories

`GET /api/categories` (any key, `Authorization: Bearer`) answers `{ categories: [ { id, name, slug, subcategories: [ { id, name, slug } ] } ] }`.
**No capture of the tree exists and the wiki names three sub-categories only**: « Film » for a film, « Série TV » for a series, « Documentaire »
for a documentary with its own TMDB record (`regles-films-videos`, « Bonus »). TorrentMate maps only what those sentences say and resolves the
id from the tree at sending time, by the name; a name found twice or not at all means the rules are unread, and nothing is sent.

| Library category | v3x sub-category |
| --- | --- |
| `movies`, `movies_animation` | Film |
| `tv_shows`, `tv_shows_animation`, `anime` | Série TV |
| `movies_documentary` | Documentaire |
| `tv_shows_documentary`, `tv_programs`, `standup`, `theater` | none documented: `category_unknown` |

### Drafts (R15)

`POST /api/drafts` (same fields as the upload, a **complete** sheet), `GET /api/drafts`, `POST /api/drafts/{id}/submit`,
`POST /api/drafts/submit-batch` (`{ "ids": [...] }`, 100 at most) and `DELETE /api/drafts/{id}`; scope `drafts`, `Authorization: Bearer`
only. A draft is inert on the tracker and does not count in the review quota. **Not read**: the body's encoding (the wiki says only « same
fields »), what `POST /api/drafts` answers, the shape of the list, the limit, whether the draft shows in any form, and what `submit`
answers. Until then the publisher is not a `DraftKeeper`, and v3x offers « publier » alone.

### Not read

A rule the wiki does not say is not guessed; each is a gap, with what TorrentMate does meanwhile.

| Gap | Meanwhile |
| --- | --- |
| The tree of sub-categories (ids, names, roots) | Only « Film », « Série TV » and « Documentaire », by name; any other library category is `category_unknown` |
| The piece size v3x wants (none is stated) | C411's table, ours; the site compares content across piece sizes (`duplicate_content`) |
| The NFO's size limit | The 3 MB bound C411 states, ours: no text report is larger |
| The values of the `language` field | Not sent |
| The key scope that downloads `/torrents/<id>/download` (the wiki shows a Bearer key without naming the scope) | The upload key is used; a 401 or 403 stops the download of the site's file, which only a hash different from ours ever asks |
| The shape of an `exists` for a sheet awaiting review or refused | Only `active` and `pending_review` count as « there » |
| The banned teams' list (live on the site) | The site refuses the tag at upload (400, its words kept) |
| The tracker's rule for a medium TMDB does not know (a film or a series with no TMDB or IMDb record), and for which sub-category `noTmdb` stands | `medium_unidentified`: the sheet says it and the person settles it; `noTmdb` is never sent |
| What a TVDB-only series is for v3x (the library holds a TVDB id and no TMDB id) | `medium_unidentified`; the wiki states the TVDB id for search only |
| The drafts' body and answers (R15) | Publish only |
| How long a review takes, and how its decision is announced | Nothing is followed from the API |

---

## Categories

Newznab families only:

| Id   | Family   |
| ---- | -------- |
| 1000 | Console  |
| 2000 | Movies   |
| 3000 | Audio    |
| 4000 | PC       |
| 5000 | TV       |
| 7000 | Books    |
| 8000 | Other    |

There is **no anime and no documentary family**: the client maps every film kind to
`2000` and every series kind to `5000` (DESIGN § 3.5); `get_categories()` answers that static table with no request. `GET /api/categories` returns the
full tree `{categories:[{id, name, slug, subcategories:[{id, name, slug}]}]}` (documented,
not wired). (wiki: `torznab-categories-rss`, `api-upload`)

---

## Rate limits

Counted **per API key**, not per IP, for key-authenticated calls. Over quota the tracker
answers **HTTP 429** with a `Retry-After` header. (wiki: `rate-limit`)

| Surface                            | Limit             |
| ---------------------------------- | ----------------- |
| Torznab search + `.torrent` download | 200 req / 10 s  |
| General API                        | 200 req / min     |
| Login                              | 10 / min          |
| Announce                           | unlimited         |

Whether `/indexer/search` counts as Torznab or as general API is not stated by the wiki.
The client's 0.5 req/s profile (DESIGN § 3.2) stays far below both quotas.

---

## Economy

Everything below is the wiki's rule, not something the API returns, except the account
figures `/api/me` publishes. (wiki: `ratio-seedtime`, `comprendre-le-ratio`,
`hit-and-run`, `points-bonus-detaille`)

- **Ratio** = uploaded / downloaded; **buffer** = uploaded − downloaded. A new account
  gets a 150 GiB upload credit. The wiki advises **aiming for a ratio ≥ 1**.
- **Ratio floor**: a warning banner and notification at ratio **0.7**; below **0.5** AND
  more than 50 GiB downloaded, new downloads are refused except freeleech. The block lifts
  by itself once the ratio is back above 0.5. No ban.
- **Freeleech**: the download is not counted. Every torrent ≥ 100 GiB is permanently
  freeleech; staff and uploader boosts add more. Exposed on search as
  `downloadvolumefactor: 0`.
- **HIT AND RUN — exists on v3x** (unlike c411): every completed download must be seeded
  **≥ 48 h cumulated within 14 days** of completion.
  - Freeleech changes nothing; a partial seed does not count.
  - **Exempt**: own uploads, and cross-seeds (0 bytes received).
  - **Exempt members**: ≥ 1 TiB uploaded **and** a real ratio ≥ 1.
  - After 14 days short of 48 h the torrent is marked H&R and a notification is sent.
  - **≥ 3 unresolved H&R ⇒ all new downloads blocked, freeleech included.**
  - Fix: keep seeding to 48 h (clears by itself) or buy back with 5 000 tokens (1 per 30
    days).
  - Tracked only for torrents taken from **2026-09-11**.
- **Bonus points** accrue per hour and per seeded torrent:
  `0.7 × max(log2(1 + size_GiB), 0.5) × 1 / (1 + log2(1 + seeders) / 2)`, capped at
  15 / h / torrent, with a loyalty multiplier ×1.15 after 7 days and ×1.30 after 30 days
  seeded on that torrent. They buy upload credit, personal freeleech and invites (10 000).
  The shop calls them « jetons ». Its upload packs, read on the site 2026-12-31:

  | Pack | Tokens | Per GiB |
  | --- | --- | --- |
  | 10 GiB, « coup de pouce », once a week at most | 800 | 80 |
  | 10 GiB | 4 000 | 400 |
  | 25 GiB | 9 000 | 360 |
  | 50 GiB | 16 000 | 320 |
  | 100 GiB | 28 000 | 280 |
  | 250 GiB | 60 000 | 240 |
  | 500 GiB | 100 000 | 200 |
  | 1 000 GiB | 180 000 | 180 |
  | 10 000 GiB | 1 800 000 | 180 |

  TorrentMate shows the balance and the rate; it never buys.
- Jackett's public `minimumratio 0.8` is superseded by the wiki above (aim ≥ 1, floor 0.5,
  warning 0.7).

For the `economy` config block: `target_ratio` ≥ 1, `account_min_ratio` 0.5 (the account's floor, warning level
0.7), `seed_time_only: true` (every download is seeded 48 h whatever its ratio), `min_seed_time` 48 h, `hit_and_run_grace` 14 days. The operator fills it in his overlay.

---

## Cross-seed

Allowed and encouraged. (wiki: `cross-seed`, `cross-seed-autobrr`)

- v3x **never renames a release**, so the same release name means the same files.
- Each private tracker injects its own `source` field, so the info-hash differs per
  tracker: matching is by name and file layout, not by hash. This is the engine's existing
  method (it searches candidates by release name and verifies the downloaded layout).
- The page `https://v3x.club/cross-seed` matches pasted hashes or names and returns a
  `.zip` of `.torrent` files (a human tool, not wired).
- A cross-seed receives 0 bytes, so it is **H&R-exempt** and costs no ratio.
- There is no IRC announce channel; autobrr works from the Torznab feed (a 1-minute poll
  is acceptable).

---

## Client rules

- **DHT, PeX and LSD must be OFF** — private-tracker rule number one. Torrents are private,
  with source tag `V3X`. (wiki: `configurer-qbittorrent`)
- Never expose a passkey: announce URLs and the `download` URL with its `apikey=` are
  secrets (redact in logs, none in any file).

---

## Catalogue and naming (bears on grab and cross-seed)

(wiki: `catalogue-v3x`, `nommer-release`, `regles-films-videos`)

- Duplicates are refused by info-hash **and** by content, yet **several encodes of one
  title coexist** (the Inception capture shows 1080p x264, HEVC, 2160p remux, 4KLight…).
- Release names are kept as released (scene-name fidelity); the capture confirms mixed
  styles (`Inception.{2010}.MULTi…`, `Inception (2010) Blu-ray…`).
- Series: **one episode or one full season per torrent, never mixed** — except the
  `iNTEGRALE` full-series packs seen in the TV capture, which the grab must size before
  committing (e.g. 213 GB).
- A **language tag is mandatory**: `MULTI`, `VFF`, `VFQ`, `VOSTFR`, `VO`. The search
  result also gives a `language` label.
- `AI.UPSCALED` marks upscaled releases.
- Refused sources: CAM, TS, TC, HDCAM, anything below 480p, and DDL or public-tracker rips.

---

## Known errors

| Symptom                                                   | Cause / fix                                                                   |
| --------------------------------------------------------- | ----------------------------------------------------------------------------- |
| 401 `{"error":"Invalid API Key or missing 'torznab' scope"}` | Wrong key, revoked key, or a key without the `torznab` scope.              |
| Key accepted as Bearer but rejected as `?apikey=`         | The key has a scope other than `torznab`: query auth is torznab-only.         |
| `X-Api-Key` header ignored                                | Not read by v3x — use Bearer.                                                 |
| 429 + `Retry-After`                                       | Per-key quota exceeded; wait the stated delay.                                |
| Downloads refused                                         | Ratio floor (< 0.5 and > 50 GiB downloaded) or ≥ 3 unresolved H&R (tracker-side gate, not an API error). |
| Old `.torrent` stops announcing                           | The passkey was regenerated.                                                  |
| Upload errors (wiki) — JSON `{"error":"<code>"}`          | See § Upload, « Answers »: `validation`, `invalid_category`, `rights_not_declared`, `mediainfo_required`, `nfo_required`, `nfo_wrong_file`, `ddl_source`, `image_host_untrusted`, `review_quota` (429), `upload_blocked` (403), `file_too_large` (413, > 32 MiB), 401 `unauthenticated`, 403 wrong scope; 409 `duplicate` / `duplicate_content`. No upload was ever captured. |

---

## Not in this repo

- No secret of any kind: this document quotes no API key, passkey or announce URL carrying
  one. Examples use `<key>` / `<passkey>`.
- Samples: `docs/reference/_samples/v3x/` — `search-movie.json` (`q=Inception&cat=2000`, 12
  items), `search-tv.json` (`q=The Office&cat=5000`, 17 items), `error-auth.json` (bad key,
  401) and `index.json` (the requests). Recorded 2026-10-04 with
  `scripts/capture-tracker-sample.py v3x`; every `apikey=` is `REDACTED`.
  `account-stats.json` (`GET /api/me`) was recorded 2026-12-03, allow-listed figures only.
  Not yet captured: a `.torrent` download.
