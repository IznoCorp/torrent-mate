# C411 API Reference

Tracker: **C411** (private French tracker, multi-content).
Site and API: `https://c411.org`.
Client: `personalscraper/api/tracker/c411.py` (`C411Client`), the first named config of the generic
Torznab client (`api/tracker/torznab.py`), which holds all the protocol logic and is shared with
[`draupnirr-api.md`](draupnirr-api.md). The C411 module declares a descriptor and its credential only.

## Sources

| Name used below  | What it is                                                                                      |
| ---------------- | ----------------------------------------------------------------------------------------------- |
| **guide**        | C411's own integration guide and keys page (« Intégrations API »), as read 2026-12-07.          |
| **validator**    | The naming validator of C411's upload page, read in its public front-end code on 2026-12-10.   |
| **panel**        | The site's « Marge de téléchargement » panel, read 2026-12-07.                                  |
| **wiki**         | C411's wiki page « Ratio & Seedtime », read 2026-10-03.                                         |
| **TorrentMaker** | The TorrentMaker project's `docs/C411/` notes (undated, outside this repository).               |
| **capture**      | Live Torznab responses of 2026-05-07, `docs/reference/_samples/c411/`.                          |
| **client**       | What this repository's code does.                                                               |

Where sources differ, a capture wins for what it shows, then the guide, then TorrentMaker; the
difference is named where it appears. What no source says is written « not documented ».

---

## Scope

| Capability           | Endpoint                                        | Used by                                                       |
| -------------------- | ----------------------------------------------- | ------------------------------------------------------------- |
| Search (Torznab)     | `GET /api?t=search\|movie\|tvsearch`            | `C411Client.search()` → `list[TrackerResult]`                 |
| Capabilities         | `GET /api?t=caps`                               | `C411Client.get_categories()`; the probe when the profile is refused |
| `.torrent` download  | `GET /api?t=get&id=<infohash>&apikey=<key>`     | `resolve_source`, from the URL a search result carries        |
| Music, book search   | `GET /api?t=music\|book`                        | documented, not wired                                         |
| Lookup by TMDB id    | `GET /api/torrents/by-tmdb`                     | documented, not wired                                         |
| Account statistics   | `GET /api/user/profile`                         | `C411Client.account_stats()` → `TrackerAccountStats`          |
| Categories, options  | `GET /api/categories`, `…/{subcategoryId}/options` | options: `C411Publisher`, which nothing builds yet            |
| Upload               | `POST /api/torrents`                            | `C411Publisher`, which nothing builds yet                     |
| Upload drafts        | `/api/user/drafts`, `/api/user/drafts/{id}`     | documented, not wired                                         |
| Presentation templates | `GET /api/presentation-templates` (« Presentation templates » below) | the series template's id, named by a draft |
| Spending a free download | not documented (a key scope exists)          | not wired                                                     |

---

## Hosts

| Role              | URL                                          | Note                                                   |
| ----------------- | -------------------------------------------- | ------------------------------------------------------ |
| Site and API      | `https://c411.org`                           |                                                        |
| Announce          | `https://c411.org/announce/<passkey>`        | Carries the passkey — never written in any file.       |
| Announce, reserve | `https://tk.c411.tw/announce/<passkey>`      | Same tracker, on a domain distinct from the site's.    |

(guide)

- A `.torrent` downloaded from the site carries a signed announce URL bound to that torrent. A
  torrent **created** to be uploaded or cross-seeded uses the unsigned base URL above.
- `.torrent` files downloaded since the reserve address was set up (date not documented) carry both
  addresses and fail over by themselves; older ones know the primary only.
- If the primary address stops answering, the reserve must be added to the older torrents, without
  downloading them again. qBittorrent's interface can add it, to C411's torrents only: the address
  carries the passkey. The site's headless qBittorrent procedure is deliberately not copied here: it
  needs « Bypass authentication for clients on localhost », which this machine must never enable
  ([`qbittorrent-api.md`](qbittorrent-api.md)).
- TorrentMate recognises an untagged client entry as C411's when its announce host is the host of
  the client's base URL, `c411.org`, or the reserve one, `tk.c411.tw` (`app/trackers/entry_tracker.py`).

**Indexer URL for third-party tools** (guide): Prowlarr, Sonarr and Radarr take `https://c411.org`
**without** `/api` (they append it); Jackett takes `https://c411.org/api`. TorrentMate drives the
`/api` path itself.

---

## Auth

Three secrets exist and they are **not** interchangeable.

| Secret               | Env var        | Role                                                                                              |
| -------------------- | -------------- | ------------------------------------------------------------------------------------------------- |
| **API key**          | `C411_API_KEY` | Authenticates the API. **Gates activation** of the client.                                        |
| **Announce passkey** | `C411_PASSKEY` | Identifies the account in announce URLs and `.torrent` files. Optional: the client never sends it. |
| **Upload key**       | `C411_UPLOAD_API_KEY` | A key of its own, made with the scopes « Torznab/RSS (lecture) », « Upload de torrents » and « Brouillons d'upload (lecture/écriture) »; sent by the publisher and the drafts probe only. Optional. |

| Surface                                  | How the key travels                        |
| ---------------------------------------- | ------------------------------------------ |
| Torznab (`/api?t=…`)                     | query parameter `apikey=<key>`             |
| Every other API endpoint below           | header `Authorization: Bearer <key>`       |

Whether the Torznab path also accepts the header, or the other endpoints the query parameter, is not
documented. `/api/torrents/by-tmdb` also accepts a signed-in user session.

### Key scopes

Keys are created on the keys page; its counter shows up to **5** per account. A key's scopes are
chosen **at its creation and cannot be changed afterwards**: delete the key and create another.
(guide)

| Scope (site's label)                   | Grants                                                                                  | Granted by default |
| -------------------------------------- | --------------------------------------------------------------------------------------- | ------------------ |
| « Torznab/RSS (lecture) »              | Catalogue search and `.torrent` download; the by-TMDB lookup. Required by the *arr apps. | yes                |
| « Upload de torrents »                 | Creating torrents through the API. A stolen key can publish under the account.          | not documented     |
| « Brouillons d'upload (lecture/écriture) » | Reading, creating, changing and deleting upload drafts.                             | not documented     |
| « Modèles de présentation (lecture) »  | Listing one's and the site's presentation templates, and generating a presentation.     | not documented     |
| « Profil (lecture) » (`profile:read`)  | `GET /api/user/profile`.                                                                | **no**             |
| « DL gratuits (dépense) »              | Spending a free download on a torrent. Every call may consume one.                      | not documented     |

The identifiers of the scopes other than `profile:read`, and the scope that
`GET /api/categories…` requires, are not documented.

---

## Search (Torznab)

```
GET https://c411.org/api?t=search&q=<query>&apikey=<key>
GET https://c411.org/api?t=movie&q=<query>&apikey=<key>
GET https://c411.org/api?t=tvsearch&q=<query>&apikey=<key>
```

### What the capabilities document advertises (capture, `caps.xml`)

| `t=`                   | Supported parameters                  |
| ---------------------- | ------------------------------------- |
| `search`               | `q`                                   |
| `movie`                | `q`, `imdbid`, `tmdbid`               |
| `tvsearch`             | `q`, `season`, `ep`, `tmdbid`, `imdbid` |
| `music`, `book`        | `q`                                   |

- `limit`: maximum 100, default 25. Retention: 3650 days. Pagination by `offset`: not documented.
- `cat` is advertised on **no** endpoint, and `tvdbid` is not advertised either.
- The guide confirms `tmdbid` on `t=movie` and `t=tvsearch`. The `movie-imdbid.xml` capture was
  requested with `imdbid=tt1375666`.

### What the client sends

`t`, `q`, `limit=100` (the maximum; the default of 25 cut the season packs off a loose query) and `apikey`, nothing else: `t=movie` or `t=tvsearch` from the media type, `t=search`
otherwise; the year is appended to `q` for a movie search only. It sends no `cat` and no id parameter.

### Response (capture)

RSS 2.0 with `torznab:attr` elements:

```xml
<item>
  <title>Inception.2010.MULTi.VFF.2160p.BluRay.4KLight.HDR.10bit.DTS.5.1.x265-QTZ</title>
  <guid>b08b70d0855318efa71aeccce0ae42b3e4493113</guid>
  <link>https://c411.org/torrents/b08b70d0855318efa71aeccce0ae42b3e4493113</link>
  <comments>https://c411.org/torrents/b08b70d0855318efa71aeccce0ae42b3e4493113</comments>
  <pubDate>Tue, 13 Jan 2026 13:35:54 +0000</pubDate>
  <size>7396633907</size>
  <description></description>
  <enclosure url="https://c411.org/api?t=get&amp;id=…&amp;apikey=REDACTED"
             length="7396633907" type="application/x-bittorrent" />
  <torznab:attr name="category" value="2030" />
  <torznab:attr name="size" value="7396633907" />
  <torznab:attr name="seeders" value="141" />
  <torznab:attr name="peers" value="141" />
  <torznab:attr name="grabs" value="1" />
  <torznab:attr name="infohash" value="b08b70d0855318efa71aeccce0ae42b3e4493113" />
  <torznab:attr name="imdbid" value="tt1375666" />
  <torznab:attr name="tmdbid" value="27205" />
  <torznab:attr name="downloadvolumefactor" value="1" />
  <torznab:attr name="uploadvolumefactor" value="1" />
</item>
```

- `<guid>` is the **infohash** (40 hexadecimal characters), also in `torznab:attr[infohash]`.
- No `<category>` element on items: only `torznab:attr[category]`.
- `imdbid` and `tmdbid` are not on every item (2 of the 18 in `search-inception.xml` have neither).
- An empty result is a `<channel>` with its metadata and no `<item>` (`search-empty.xml`).
- `enclosure[@url]` **carries the API key**: sensitive, redacted in logs, never persisted in a file.

### Field mapping → `TrackerResult` (client)

| Torznab field                                              | `TrackerResult` field                                           |
| ---------------------------------------------------------- | --------------------------------------------------------------- |
| —                                                          | `provider` = `"c411"`                                           |
| `<guid>`                                                   | `tracker_id`                                                    |
| `<title>`                                                  | `title`                                                         |
| `<size>`, else `attr[size]`, else `enclosure[@length]`     | `size`                                                          |
| `attr[seeders]`                                            | `seeders`                                                       |
| `max(0, attr[peers] − attr[seeders])`                      | `leechers`                                                      |
| `attr[category]`                                           | `category`                                                      |
| `enclosure[@url]`                                          | `download_url`                                                  |
| `attr[infohash]`, else `<guid>`                            | `info_hash`                                                     |
| `<comments>`, else `<link>`                                | `source_url`                                                    |
| `<pubDate>` (RFC 2822)                                     | `upload_date`                                                   |
| `attr[downloadvolumefactor]` = `0` / `0.5`                 | `is_freeleech` / `is_silverleech`                               |
| `attr[tmdbid]`                                             | `tmdb_id` (feeds the TMDB identity filter)                      |
| parsed from `<title>` (`api/tracker/_quality.py`)          | `format`, `codec`, `source`, `resolution`, `audio`, `language`  |

### RSS (guide)

The Torznab API includes an RSS feed of new releases: 5 min server cache, `ETag` conditional
requests supported, recommended sync interval 15–60 min. TorrentMate does not use it.

---

## Lookup by TMDB id — `GET /api/torrents/by-tmdb`

Documented by the guide only (a duplicate check before an upload). Not wired, not captured.

```
GET https://c411.org/api/torrents/by-tmdb?tmdbId=<positive integer>&tmdbType=<movie|tv>
```

- Both parameters are required.
- Auth: Bearer key with the « Torznab/RSS » scope, or a user session.
- Returns the **approved** releases of that TMDB id, **10 at most**; **30 requests per minute**.

Response: `{"tmdbId", "tmdbType", "count", "releases": […]}`. Each release:

| Field                           | Note                                                  |
| ------------------------------- | ----------------------------------------------------- |
| `id`, `infoHash`, `name`        |                                                       |
| `size`                          | Bytes in the guide's example.                         |
| `seeders`, `leechers`, `completed` |                                                    |
| `resolution`, `codec`, `source` | « if available ».                                     |
| `createdAt`                     | ISO 8601 UTC.                                         |
| `url`                           | The torrent's page, a path (`/torrents/<infohash>` in the example). |

Errors: not documented.

---

## Account statistics — `GET /api/user/profile`

`C411Client.account_stats()` claims `AccountStatsReadable`: the poll of `seed sweep` reads it once
per pass. Not captured: the shape is the guide's.

```
GET https://c411.org/api/user/profile
Authorization: Bearer <key>
```

- **Scope** « Profil (lecture) » (`profile:read`), **not granted by default**; an existing key's
  scopes cannot be changed, so a new key is needed.
- **Limits**: 30 requests per minute per key on this endpoint; these requests also count in the
  120 per minute the key shares with Torznab. The data is refreshed at most every 30 seconds.
- **Errors**: `401` key absent or invalid; `403` the key lacks `profile:read`; `429` limit reached,
  retry in a minute.

### What the client does with it

| Answer field              | `TrackerAccountStats` field                                           |
| ------------------------- | --------------------------------------------------------------------- |
| `transfer.uploaded.total` | `uploaded` (bytes)                                                    |
| `transfer.downloaded.total` | `downloaded` (bytes)                                                |
| the two totals            | `ratio` = uploaded / downloaded; a download of 0 is `infinite=True`   |
| `zen.balance`             | `bonus`, the Zen balance; absent when the answer gives none           |
| `zen.totalEarned`         | `bonus_earned`, the Zen ever earned; absent when the answer gives none |
| —                         | `hnr_count` and `bonus_per_hour` stay absent (not published)          |

- `401` raises `TrackerAuthError`. `403` raises a plain `ApiError`, « the key lacks the profile
  scope »: the key still searches, and two auth errors would switch the tracker off.
- On that `403` both the sweep's poll and the switch-on probe ask `t=caps`, and its answer is what
  the tracker's health records (`app/trackers/stats_poll.py`, `app/trackers/activation.py`).
- Measured 2026-12-21 with the dev key (one read-only request): `403`, body
  `{"error": true, "statusCode": 403, "message": "Cette clé API n'a pas le scope requis : profile:read."}`.
  The path, the `Authorization: Bearer` header and the host are right; the fix is on the tracker: create a key
  with the « Profil (lecture) » scope and put it in `C411_API_KEY`.
- The poll keeps the refusal beside the health (`tracker_health.stats_refusal`, migration 039: `scope` here, else
  the failure's kind), and the tracker's card says why its ratio is unknown from it
  (`Tracker.ratioUnknownReason`, `keyLacksScope`): `docs/reference/frontend-backend-demands-v1.md` and the contract
  hold the other codes.

### Example answer (guide)

The guide's own example, its values invented by the guide:

```json
{
  "id": 48213,
  "username": "membre",
  "avatarUrl": "/avatars/48213.webp",
  "memberSince": "2025-03-14T09:12:44.000Z",
  "level": { "level": 37, "xp": 18420, "xpIntoLevel": 310, "xpToNextLevel": 239 },
  "class": {
    "slug": "team_mainstream",
    "effectiveSlug": "team_resident_mainstream",
    "foundation": "seed",
    "treeBonusBp": 250,
    "progress": { "questsCompleted": 23, "questsTotal": 40, "stars": 2, "grade": { "tier": "argent", "level": 2 } },
    "voies": {
      "seed": { "star": true, "questsCompleted": 8, "questsTotal": 8 },
      "upload": { "star": false, "questsCompleted": 5, "questsTotal": 11 },
      "specialization": { "star": true, "questsCompleted": 6, "questsTotal": 6 },
      "competitivity": { "star": false, "questsCompleted": 4, "questsTotal": 15 }
    }
  },
  "team": { "name": "Example Team", "slug": "example-team", "tag": "EXT", "role": "member" },
  "zen": { "balance": 1840, "totalEarned": 12650, "totalSpent": 10810 },
  "transfer": {
    "uploaded": { "actual": 5497558138880, "credit": 107374182400, "total": 5604932321280 },
    "downloaded": { "actual": 3298534883328, "credit": 53687091200, "total": 3244847792128 }
  },
  "download": { "allowed": true, "blockedReason": null },
  "freeleech": { "active": true, "sources": ["campaign"] },
  "silverLeech": false,
  "leechBonuses": []
}
```

### Fields

| Field                      | Meaning                                                                                  |
| -------------------------- | ---------------------------------------------------------------------------------------- |
| `id`, `username`, `avatarUrl`, `memberSince` | The member's identity; not described further.                          |
| `level.level`, `.xp`, `.xpIntoLevel`, `.xpToNextLevel` | Level and experience; not described further.                 |
| `class`                    | `null` while no class is chosen.                                                         |
| `class.slug`, `.effectiveSlug`, `.foundation` | Not documented.                                                       |
| `class.treeBonusBp`        | The tree's bonus in basis points (`250` = +2.50 %).                                      |
| `class.progress.questsCompleted`, `.questsTotal`, `.stars` | Progress of the class; not described further.            |
| `class.progress.grade`     | The emblem's tier (`bronze`, `argent`, `or`) and level (1 to 4).                         |
| `class.voies.seed`, `.upload`, `.specialization`, `.competitivity` | The four paths, always all present; a path with no active quest is 0 / 0. |
| `class.voies.*.star`       | At most one star per path, kept even if an added quest reopens it.                       |
| `class.voies.*.questsCompleted`, `.questsTotal` | Quests of the path.                                                 |
| `team`                     | `{name, slug, tag, role}`, or `null` outside a team.                                     |
| `zen.balance`, `.totalEarned`, `.totalSpent` | The Zen balance, the Zen ever earned and ever spent; see « Zen » below. |
| `transfer.uploaded.actual` | Bytes uploaded, as measured by the tracker.                                              |
| `transfer.uploaded.credit` | Bytes of credit bought or offered.                                                       |
| `transfer.uploaded.total`  | `actual + credit`.                                                                       |
| `transfer.downloaded.actual` | Bytes downloaded, as measured.                                                         |
| `transfer.downloaded.credit` | Bytes of download credit.                                                              |
| `transfer.downloaded.total`  | `actual − credit`, never below 0.                                                      |
| `download.allowed`         | Whether downloading is allowed.                                                          |
| `download.blockedReason`   | `insufficient_balance` when downloading is blocked, else `null`.                         |
| `freeleech.active`         | Whether a freeleech applies.                                                             |
| `freeleech.sources`        | `personal`, `campaign` (a site event) or `window` (a freeleech window).                  |
| `silverLeech`              | A boolean; not documented.                                                               |
| `leechBonuses`             | A list; its content is not documented.                                                   |

### The ratio and the margin

**The API publishes volumes but no ratio field.** The ratio the site displays equals
`transfer.uploaded.total / transfer.downloaded.total` (checked against the site's own panel,
2026-12-07): the site's formula over the site's totals. The client computes exactly that, for C411
alone: the one tracker whose ratio TorrentMate divides itself. The panel also shows a margin,
**upload / 0.8 − download**, and downloading blocks when upload falls under 80 % of download
(panel). The API publishes no margin field. The panel labels its upload « Upload (crédit de
téléchargement inclus) »; how that wording maps onto the API's two `credit` fields, and what the
site displays when `downloaded.total` is 0, are not documented.

### Zen

Two kinds of source, never to be mixed.

**Read from the API or on the site:** the profile gives the balance, the total earned and the total spent. The
site credits Zen once a night, after midnight (its home page, « Versé chaque nuit après minuit »,
2026-12-31), and shows no hourly rate. TorrentMate reads the profile it already asks for the ratio, once per
poll, and never makes a request for Zen alone. What was earned over the last 7 days is the difference between two
`totalEarned` readings, never between two balances: a balance falls when Zen is spent.

**Unofficial, a community calculator's estimate** (<https://zen.c411.tools>, read 2026-12-31). C411 does not
document it, TorrentMate computes nothing with it, and it may change without notice:

- Zen per day and per torrent = (1 + rarity + age) × weight ÷ 7 × (1 + class bonus + tree bonus).
- `weight` is size ÷ 4 up to 4 GB, then nearly flat: about 1.26 at 25 GB, 1.40 at 60 GB, 1.64 at 200 GB. Per GB kept,
  4 GB torrents therefore earn the most.
- `age` adds 0.10, 0.25, 0.35 then 0.50 after 7, 30, 90 and 180 days of seeding.
- A class must be chosen for Zen to be paid; 1 Zen buys 1 GB of upload credit.

---

## Download

```
GET https://c411.org/api?t=get&id=<infohash>&apikey=<key>
```

- Known from the captures: it is every item's `enclosure[@url]`. The download itself has no capture.
- The client fetches the result's own URL (`HttpTransport.get_bytes`, which uses an absolute URL
  verbatim), checks that the body is a `.torrent` and that its info-hash is the result's.
- A download through the *arr / Torznab path is **counted at the normal rate**: free downloads stay
  in stock. They are spent from the site, or by a tool holding a « DL gratuits (dépense) » key,
  before the download starts; nothing is spent when the torrent stays free for the account for at
  least one more day. The API endpoint that spends one is not documented. (guide)
- Whether this file carries the reserve announce address, and what the call answers when
  downloading is blocked, are not documented.

---

## Categories

C411 has two numberings: **Torznab** ids (search results, capabilities) and **native** ids
(`categoryId` / `subcategoryId`, upload and options). They do not correspond number to number.

### Torznab ids

`get_categories()` reads `GET /api?t=caps` and flattens the tree to `French label → id`. Several
labels repeat under two parents (`Audio`, `Windows`, `Linux`, `Divers`, `VR`…): such a sub-category
is keyed `<parent> > <label>`, every other entry by its bare label. Many sub-categories also share
one id, so neither the id nor the label alone identifies a category: the pair (parent, label) does.

The guide's table of ids for the *arr apps (TorrentMaker gives the same):

| Content        | Id   | App     |
| -------------- | ---- | ------- |
| Films          | 2000 | Radarr  |
| Series TV      | 5000 | Sonarr  |
| Anime (films)  | 2060 | Radarr  |
| Anime (series) | 5070 | Sonarr  |
| Documentaries  | 2070 | Radarr  |
| Music          | 3010 | Lidarr  |
| Audiobooks     | 3030 | Readarr |
| eBooks         | 7020 | Readarr |
| Comics, manga  | 7030 | Readarr |
| PC games       | 4050 | —       |
| Applications   | 4000 | —       |

The capture differs for films: `2000` is the parent « Films & Vidéos », and the film items carry
**`2030`** (sub-category « Film »). Series items carry `5000`. The video sub-categories under `2000`:
`2060` Animation, `5070` Animation Série, `2090` Concert, `2070` Documentaire, `2000` Série
Documentaire, `5080` Emission TV, `2030` Film, `5000` Série TV, `2080` Spectacle, `5060` Sport,
`2050` Vidéo-clips, `2010` Collection. The other branches are in `_samples/c411/caps.xml`. The
capabilities also declare one tag, `freeleech`.

### Native ids — `GET /api/categories`

Returns every category with its sub-categories (Bearer; response shape not documented). The guide
says the ids are the site's own and that a script reads them there rather than hardcoding them.

| `categoryId`      | `subcategoryId`                                                                                                                   |
| ----------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| 1 Films & Vidéos  | 1 Animation, 2 Animation Série, 3 Concert, 4 Documentaire, 5 Emission TV, 6 Film, 7 Série TV, 8 Spectacle, 9 Sport, 10 Vidéo-clips, 54 Collection, 57 Série Documentaire |
| 2 Ebook           | 11 Audio, 12 BDs, 13 Comics, 14 Livres, 15 Manga, 16 Presse, 59 Partitions & Tablatures, 60 Revues & Manuels techniques, 61 Publications scientifiques |
| 3 Audio           | 17 Karaoké, 18 Musique, 19 Podcast Radio, 20 Samples                                                                              |
| 4 Applications    | 21 Autre, 22 Formation, 23 Linux, 24 MacOS, 25 Smartphone, 26 Tablette, 27 Windows                                                |
| 5 Jeux Vidéo      | 28 Autre, 29 Linux, 30 MacOS, 31 Microsoft, 32 Nintendo, 33 Smartphone, 34 Sony, 35 Tablette, 36 Windows, 55 VR                    |
| 6 Emulation       | 37 Émulateur, 38 ROM/ISO                                                                                                          |
| 7 GPS             | 39 Applications, 40 Cartes, 41 Divers                                                                                             |
| 8 XXX             | 42 Ebooks, 43 Films, 44 Hentai, 45 Images, 46 Jeux, 56 VR                                                                         |
| 9 Nulled          | 47 Divers, 48 Mobile, 49 Scripts PHP & CMS, 50 Wordpress                                                                          |
| 10 Imprimante 3D  | 51 Utilitaire, 52 Décoration, 53 Jeux                                                                                             |

Differences: TorrentMaker lists none of 54–57 and 59–61, names 49 « Scripts PHP », and names 51–53
« Objets », « Personnages », « Pack » (as the 2026-05-07 capabilities label that branch).

---

## Options — `GET /api/categories/{subcategoryId}/options`

Returns the option types a sub-category takes (Bearer):

```json
{ "data": [ { "id": 1, "name": "Langue", "slug": "langue", "allowsMultiple": true,
              "isRequired": true, "sortOrder": 1,
              "values": [ { "id": 1, "value": "Anglais", "slug": "anglais", "sortOrder": 1 } ] } ] }
```

An upload sends them as JSON in `options`: keys are option type ids, values are value ids (a list
for a multiple type): `{"1": [2, 4], "2": 25, "7": 121, "6": 96}`.

| Type id | Name                                        | Multiple | Applies to     |
| ------- | ------------------------------------------- | -------- | -------------- |
| 1       | Langue                                      | yes      | Films & Vidéos |
| 2       | Qualité                                     | no       | Films & Vidéos |
| 3       | Système                                     | yes      | Films & Vidéos |
| 6       | Épisode                                     | no       | TV series      |
| 7       | Saison                                      | no       | TV series      |
| 23      | Genre Jeux                                  | no       | Games          |
| 24–26   | Consoles (Microsoft / Nintendo / Sony)      | no       | Games          |

The guide's music example also sends types `15` and `16`, which no source names.

**What the endpoint answered on 2026-12-09** (captures `drafts-options.json`, series sub-category 7, and
`drafts-options-film.json`, film sub-category 6, which lacks Saison and Épisode) differs from the guide above: there is **no « Qualité » type**
(nor « Système ») in either, and the upload follows the catalogue it reads, so an upload sends nothing for a type C411 dropped, and the language slugs are longer. The slug is the key an engine
matches on, so the guide's table is not to be trusted:

| Type id | Name   | Multiple | Required | Values (id slug)                                                                                                                                                                   |
| ------- | ------ | -------- | -------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1       | Langue | yes      | yes      | 1 `anglais`, 2 `francais-vff-truefrench`, 3 `muet`, 4 `multi-francais-inclus`, 422 `multi-vf2`, 5 `multi-quebecois-inclus`, 6 `quebecois-vfq-french`, 7 `vfstfr`, 8 `vostfr`      |
| 4       | Type   | no       | no       | `2d`, `3d`                                                                                                                                                                         |
| 5       | Genre  | yes      | no       | 58 genres                                                                                                                                                                          |
| 6       | Épisode| no       | no       | 96 `saison-complete`, 97–116 = episodes 01–20 (id = 96 + number), 117 `non-communique-ep`; `episode-21`… further                                                                  |
| 7       | Saison | no       | no       | 118 `serie-integrale`, 119 `hors-saison`, 120 `non-communique-saison`, 121–150 = `saison-01`…`saison-30` (id = 120 + number); `saison-31`… further                                |

---

## Upload — `POST /api/torrents`

`api/tracker/c411_publish.py` builds this request; nothing builds the publisher yet. No answer was captured.

```
POST https://c411.org/api/torrents
Authorization: Bearer <key>            (scope « Upload de torrents »)
Content-Type: multipart/form-data
```

| Field               | Required | Content                                                                                 |
| ------------------- | -------- | --------------------------------------------------------------------------------------- |
| `torrent`           | yes      | The `.torrent` file, 10 MB at most (TorrentMaker's piece-size page says 16 MB).         |
| `nfo`               | yes      | The NFO file, 3 MB at most (TorrentMaker says 5 MB).                                    |
| `title`             | yes      | 3–200 characters.                                                                       |
| `description`       | yes      | BBCode or HTML, 20 characters at least.                                                 |
| `categoryId`        | yes      | Native category id.                                                                     |
| `subcategoryId`     | yes      | Native sub-category id.                                                                 |
| `descriptionFormat` | no       | `standard` (default, BBCode) or `html`.                                                 |
| `options`           | no       | JSON, see « Options ».                                                                  |
| `uploaderNote`      | no       | Note to the moderators.                                                                 |
| `slotJustification` | no       | **Mandatory** (30 characters at least) when no video slot matches.                      |
| `tmdbData`          | no       | JSON of TMDB metadata (`id`, `imdbId`, `type`, `title`, `year`, `genres`, `cast`…).     |
| `rawgData`          | no       | JSON of RAWG metadata (games).                                                          |
| `tpdbData`          | no       | XXX films and VR only; `{"id": "<uuid>", "kind": "scene"}` is enough.                   |

One example of the fields: `title=Inception.2010.MULTi.2160p.UHD.BluRay.x265-GROUPE`,
`categoryId=1`, `subcategoryId=6`, `options={"1": [4], "2": 10}`, plus the two files and the
description. The response's shape is not documented.

**Description** (guide): `standard` converts BBCode (`b i u s url img color size quote code list
youtube spoiler center left right font hr h1`–`h5 table`). `html` needs the permission
`torrent:use_html_prez` (`403` without it); it forbids `script style link iframe svg canvas form
input button select textarea math dialog template object embed video audio`, the attributes `class`,
`id`, `data-*` and `on*`; images only from allow-listed domains (TMDB, RAWG…); links only `https`,
`http`, `mailto`.

**After the upload** (guide): same validation as the web form; the torrent is converted to private
and waits for moderation (« Team Pending »), except for a certified uploader (approved at once).
Upload rate limits depend on the account's tier (figures not documented). Presentation templates
have a key scope of their own (« Presentation templates » below).

**The MediaInfo report** (C411's upload page, public front-end code read on 2026-12-10). For a video
category the page asks a technical report: a MediaInfo report, or an NFO that holds its General, Video
and Audio sections; with neither it warns « Rapport technique manquant ». The page sends the report as
a multipart **file** `mediainfo` (plain text, `mediainfo.txt` when pasted,
`c411-generated-mediainfo.txt` when the page made it from local files) with `mediainfoOrigin`
(`uploader`, or `generated` for the page's own). It takes 3 MiB of report at most, the NFO's limit
too. TorrentMate sends the main video's report (`MediaInfoWrapper.text_report`, its folders removed)
as `mediainfo.txt`, origin `uploader`, beside the NFO, which is the release's own when it ships one.

**The poster** (C411's upload page, public front-end code read on 2026-12-21; a moderator asked
« l'affiche manque » of an upload that had none). The page's presentation checklist says « La présentation montre un visuel qui
s'affiche, hébergé en lien direct, et un résumé ». The page's own presentation is rendered from a TMDB record
(`tmdbData`, `POST /api/presentation-templates/render`); with no TMDB record it warns « Cover manquante » and offers
a direct link to an image, `customPosterUrl` (HTTPS, JPG, PNG, WebP or GIF, 5 MB at most, checked by
`POST /api/torrents/poster/preview`), a field of the upload's multipart body and not of a draft's. TorrentMate
writes its own description, so it has to carry the poster itself: the sheet takes the poster link the library's
NFO names when it is a TMDB one (`image.tmdb.org`, the allow-listed host; `original` reduced to `w500`), shows it
first in the description (`[center][img]…[/img][/center]`, the draft's too) and sends it as `customPosterUrl`
with an upload. The library's NFO often names TVDB artwork (the library is TVDB-first): the sheet's reader then asks TMDB, through the
application's own client, for the medium's poster by its TMDB id (the first poster TMDB lists, at `w500`); with no TMDB
id, no poster or no answer from TMDB, the description has no poster block. A published
torrent's cover is changed by `POST /api/torrents/<infohash>/poster` (`{customPosterUrl}`), its description,
title, options and NFO by `PATCH /api/torrents/<infohash>` (`title`, `description`, `descriptionFormat`,
`categoryId`, `subcategoryId`, `options`, `nfoContent`), both with the page's session CSRF token; whether an
API key is taken there is not documented.

**What the publisher reads of an answer** (success and refusal shapes from TorrentMaker's client, not
captured): a 2xx is accepted, `data.id` kept when present; a 4xx is a refusal, `message` its words; a
3xx or a 5xx is unanswered. It sends `torrent`, `nfo` (named after the title sent), `title`,
`description`, `categoryId`, `subcategoryId` and `options`, and `mediainfo` with `mediainfoOrigin` when
the main video's report could be read.

**Moderation and content rules** (TorrentMaker):

- Seed until at least one leecher has the whole torrent.
- A torrent nobody seeds when it is submitted is refused: it is shared **before** it is sent
  (TorrentMaker, `guide/prerequis.md` and `guide/evaluation-statut.md`).
- A release taken from elsewhere keeps its original name (TorrentMaker, `guide/prerequis.md`), **as far as
  the naming rules allow**: the API refuses a name the validator refuses (« Naming »), so a repost
  named `FRENCH` or with no audio codec is renamed.
- A moderator validates, asks for a correction (48 h), refuses or bans (malicious content).
  Refusal grounds include non-conformity, duplicate, removed or replaced team tag.
- Pending uploads allowed by uploader status: Novice 1, Apprenti (5 validated) 3, Confirmé (15) 10,
  Certifié (30) unlimited and no moderation, Vétéran (100) the same.
- Set the piece size by hand, never « Auto »: under 1 GB 1 MB, under 2 GB 2 MB, under 3 GB 4 MB,
  under 8 GB 8 MB, else 16 MB.
- Video: MKV, MP4, M4V, AVI, TS, M2TS, BDMV, ISO, VIDEO_TS; no RAR/ZIP/7z; no CAM, TS, SCR,
  upscale, AI filter, GPU encode or re-encode of an encode; no film still in cinemas.
- Banned or exclusive teams, whose releases are rejected: k0RE, TFA, Firesoul64, Amen, BOUC, BOUBA
  (reuploads made before 2026-03-14 stay).

---

## Drafts — `/api/user/drafts`

| Method and path                 | Action |
| ------------------------------- | ------ |
| `GET /api/user/drafts`          | List   |
| `POST /api/user/drafts`         | Create |
| `GET /api/user/drafts/{id}`     | Read   |
| `PATCH /api/user/drafts/{id}`   | Change |
| `DELETE /api/user/drafts/{id}`  | Delete |

Scope « Brouillons d'upload ». **15 drafts at most** per user. A draft stores the upload's fields.
The bodies are JSON only (a multipart body is a `400 Invalid JSON body`).

**Create** — `POST /api/user/drafts` with `Authorization: Bearer <upload key>`. The upload's names
work: `title`, `description`, `categoryId`, `subcategoryId`, `options` (as above). Answer
`200 {"success": true, "message": "Brouillon créé", "data": {"id": <int>}}`. A field the body
leaves out is stored as `null`; no title is needed beyond `title` (the draft's own `name` is set by
the site to « Brouillon sans titre »).

**List** — `GET /api/user/drafts`: `{"success", "data": [{"id", "name", "title", "category",
"subcategory", "hasTorrentFile", "hasNfoFile", "createdAt", "updatedAt"}], "count", …}` (the list
gives `id` as an integer, a string once TorrentMate reads it).

**Read** — `GET /api/user/drafts/{id}`: `data` holds `id`, `name`, `title`, `description`,
`categoryId`, `subcategoryId`, `options` (types and values by id, as sent), `uploaderNote`,
`templateId`, `isAutosave`, `createdAt`, `updatedAt`, the nested `category` and `subcategory`, and
the metadata slots `tmdbData`, `tpdbData`, `rawgData`, `bookData`, `musicData`, `ebookMetadata`,
`identifiers`, `mediainfo` (all `null` after an API creation), then `torrentFile` and `nfoFile`
(`null`, or `{name, data}` once attached).

**Change** — `PATCH /api/user/drafts/{id}`; a body that changes nothing answers
`200 {"success": true, "message": "Aucune modification"}`. TorrentMate changes `title`,
`description`, `uploaderNote` and `mediainfo`, the `.torrent`, the NFO and `templateId`. A draft keeps
the NFO's name it was given: a renamed release sends its NFO again under the new name.

**Drafts TorrentMate saves** carry the NFO named after the title sent (`nfoFileName`), the main video's
MediaInfo report as text (`mediainfo`, which the page restores as its report), and for a series
`templateId` 2469 (« Presentation templates » below).

**The files** travel under the names C411's own upload page sends (read from its public front-end
code on 2026-12-09): `torrentFileName`, `torrentFileData`, `nfoFileName`, `nfoFileData` (the data is
plain base64, no data URI), and `mediainfo` (the report's text). The upload page also sends `name`
(the draft's label, the release name), and `title`. The guide's `torrent` and `nfo`, a data URI, and
eight other spellings answer `200` yet are kept by no one (`hasTorrentFile: false`). With the page's
names both a `POST` (a creation through `save_draft`, 2026-12-09, `drafts-read-created.json`) and a
`PATCH` (« Brouillon mis à jour ») answer `200`, and the list says
`hasTorrentFile: true`, `hasNfoFile: true`, and the read gives `torrentFile` and `nfoFile` as
`{"name", "data"}`, the data the bytes sent. The page's own autosave is `/api/user/drafts/autosave`.

**Page address.** No per-draft page is documented; TorrentMate points at the upload page.

### Presentation templates — `GET /api/presentation-templates`

Answered to the upload key on 2026-12-10 (`?category=films-videos` filters by the parent category's
slug): `data` is a list of `{id, name, description, content, categorySlug, isActive, isDefault,
isFavorite, isPersonal, previewUrl, sortOrder, usageCount, createdAt}`. For « Films & Vidéos »:
2468 « C411 Film (auto) », 2469 « C411 Série (auto) », 82, 138 and 190 (members' templates); none is
`isDefault`. The upload page lists the parent category's templates only (no sub-category filter) and
takes the person's favourite, else the default, else the first: « C411 Film (auto) », whatever the
sub-category. A draft's `templateId` is restored when the list holds it, and ignored otherwise. The
template is the page's presentation generator's: an upload names it (`presentationTemplateId`) only
with `descriptionGenerated=true`, a description the page generated. TorrentMate writes its own
description, so its upload names none, and its series drafts name 2469 so that the page shows the
series template.

`scripts/probe-c411-drafts.py` reads drafts: the operator runs it with the upload key. `--read` asks
the list, one draft and one sub-category's options; `--round-trip` creates two copies of a draft
under other titles, reads each back and deletes it by the id its creation gave. It records field
names, types, lengths and allow-listed values in `_samples/c411/` (`drafts-list.json`,
`drafts-read.json`, `drafts-options.json` are the 2026-12-09 captures), and never calls the upload.
A refusal's words are kept as the site wrote them, URLs and known secrets removed: read them
before committing the file.

---

## Rate limits

| Surface                          | Limit                                                          |
| -------------------------------- | -------------------------------------------------------------- |
| Torznab and the profile, per key | **120 requests per minute**, shared                            |
| `GET /api/user/profile`          | 30 per minute per key, also counted in the 120                 |
| `GET /api/torrents/by-tmdb`      | 30 per minute                                                  |
| Upload                           | by account tier, figures not documented                        |
| Other endpoints                  | not documented                                                 |

(guide) Whether the `.torrent` download and the by-TMDB lookup count in the 120 is not documented.
A Torznab `429` carries no `Retry-After` header: its XML `<error/>` body says « Retry in N seconds »
(seen on prod, 2026-12-12). Measured on prod: Torznab answers the **16th query inside a 60 s
window** (the window opens at the first of the 15) with that `429` — 15 per 60 s, not 15 per 30 s
(a 16th call at 31 s naming 29 s is the same 60 s window), well under the guide's 120.

The client's own settings (`TorznabDescriptor` defaults, not tunable in `tracker.json5`):

| Setting      | Value                                                                                               |
| ------------ | --------------------------------------------------------------------------------------------------- |
| Throttle     | 0.2 request/s (one every 5 s = 12 per 60 s, under the measured 15); searches and downloads each have their own limiter |
| Attempts     | 3, with exponential backoff, on `429`, `500`, `502`, `503`, `504`, timeouts and connection errors; a `429` naming its delay (`Retry-After`, or « Retry in N seconds » in the body) waits that delay plus 1 s instead, up to 60 s — a longer one is not retried |
| Circuit      | opens after **5** consecutive failed calls (`5xx`, timeout, connection); 300 s cooldown; searches and downloads have separate circuits |
| Timeout      | 15 s                                                                                                |

Both limiters together stay at or under 24 requests per minute, per process.

---

## Economy

These are the site's rules; the API returns only the account figures of « Account statistics ».

- **Account ratio gates downloading.** The block falls when upload (credit included) is under
  **80 %** of download; the margin shown by the site is upload / 0.8 − download (panel). The wiki
  states the same gate as a global ratio of at least 0.8. The API reports a block as
  `download.allowed: false`, `blockedReason: insufficient_balance`.
- **The displayed ratio** is `transfer.uploaded.total / transfer.downloaded.total`: no API field
  carries it.
- **Hit and run is disabled** (wiki: a banner since 2026-02-12). The site's public terms
  (`c411.org/terms`, last updated 2025-12-28, read 2026-10-02) still say hit and run is penalised.
- **If it is re-enabled** (wiki), each torrent owes **72 h of seeding OR a ratio of 1.0**, with a
  **24 h grace** before the counter starts. The grace is slack on the deadline, never added to the
  72 h.
- **Freeleech**: the download is not counted; `downloadvolumefactor=0` on search results,
  `freeleech` on the profile. Free downloads: see « Download ».
- **Silver leech**: the client reads `downloadvolumefactor=0.5` as such; C411's rule for it is not
  documented.

In TorrentMate: the `economy` block of `tracker.json5` holds the values the operator sets
(`min_seed_time: "72h"`, `min_ratio: 1.0` for the per-torrent obligation). An obligation is met on
seed time or on ratio; the scheduled sweep asks 0.1 over `min_ratio` (1.1) as a safety margin and
adds no grace to the seed time (`acquire/obligations.py`). The commented example in
`config.example/tracker.json5` shows the wiki's 24 h grace.

---

## Cross-seed

**Allowed**: seeding on C411 the same files obtained elsewhere (wiki).

- TorrentMate injects onto C411 only with `tracker.providers.c411.cross_seed: true` (default
  `false`). It searches by the local release name, downloads each candidate `.torrent`, requires a
  strict match of the file layout, injects on the existing data and rechecks
  (`acquire/cross_seed.py`).
- A C411 release name may differ from the same files' name elsewhere (see « Naming »): the site
  asks for the French exploitation title and strips special characters from team tags.
- A torrent made by hand for C411 uses the unsigned announce URL (see « Hosts ») and is private.
- TorrentMate holds that a cross-seed owes nothing (`docs/reference/rulings/cross-seed-owes-nothing-2027-01-01.md`);
  what C411 would ask of one if hit and run returned is not documented.
- Whether C411 writes its own `source` field in its torrents is not documented.

---

## Client rules

- Torrents are private; an uploaded torrent is converted to private (guide). C411's rule on DHT,
  PeX and LSD is not documented.
- Never expose a passkey: announce URLs, and the `enclosure` URL with its `apikey=`, are secrets.
- The fallback address goes on C411's torrents only: on another tracker's torrent it produces a
  refused announce, an error line in the client, and travels with a re-export. (guide)

---

## Naming (bears on a grab and a cross-seed)

(TorrentMaker `nommage/` and `regles/films-videos.md`; the validator below.)

**The validator.** The upload page checks the name before it sends anything, and the API applies the
same rules: on 2026-12-10 `POST /api/torrents` refused a name the validator flags, with a 4xx whose words
are its two messages, « Erreur de nommage : Le tag FRENCH n'est pas autorisé. Utilisez un tag précis :
VFF (France), VFQ (Québec), VFI (Internationale). | Le codec audio est obligatoire (AAC, AC3, EAC3, DTS,
TrueHD, FLAC, etc.) ». The site's wiki page is `/wiki/nommage` (behind the login). It splits the name
into its team (`-TAG` at the end) and the rest, the rest into dot-separated tokens, upper-cased, the
title's words included. Its rules for a video release, **error** (refused) or *warn*:

| Rule (validator's code)                    | What it asks                                                                                   |
| ------------------------------------------ | ---------------------------------------------------------------------------------------------- |
| `french_not_allowed` **error**             | No `FRENCH` token: `VFF` (France), `VFQ` (Québec) or `VFI` (international).                    |
| `vf_not_allowed` **error**                 | No `VF` alone: `VFF`, `VFQ` or `VFI`.                                                         |
| `multi_requires_vf_type` **error**         | `MULTI` is followed by `VFF`, `VFQ`, `VFI` or `VF2`.                                          |
| `multi_vf_type_position_invalid` **error** | The French tag comes after `MULTI`.                                                            |
| `multi_vf_type_multiple` **error**         | One French tag after `MULTI`; `VF2` says France and Québec together.                           |
| `vf_type_multiple_forbidden` **error**     | Without `MULTI`, two French tags are refused: `MULTI.VF2`.                                     |
| `multi_with_vo_forbidden` **error**        | No `VO`, `ENGLISH` or `VOSTFR` with `MULTI`.                                                   |
| `subfrench_not_allowed` **error**          | `SUBFRENCH` is `VOSTFR`.                                                                       |
| `language_english_should_be_vostfr` **error** | `VO` or `ENGLISH` alone is refused: `VOSTFR` with French subtitles.                         |
| `language_missing` **error**               | A language tag.                                                                                |
| `audio_codec_missing` **error**            | An audio codec token: `AAC`, `AC3`, `EAC3`, `DDP`, `DTS`, `DTSHD`, `DTS-HD`, `DTS-HDMA`, `DTS-X`, `DTSX`, `TRUEHD`, `FLAC`, `MP3`, `OPUS`, `VORBIS`, `PCM`, `LPCM`. `DDP5` (from `DDP5.1`) is none of them. |
| `audio_codec_missing_atmos_only` **error** | `ATMOS` alone is no codec: `TrueHD.Atmos`, `EAC3.Atmos`.                                       |
| `audio_channels_missing` *warn*            | The channels after the codec: `AC3.5.1`, `DTS.7.1`, `AAC.2.0`.                                 |
| `video_multiple_audio_codecs_forbidden` *warn* | One audio codec in the name.                                                               |
| `video_audio_codec_slot_invalid` *warn*    | The audio codec after the source.                                                              |
| `order_mismatch` *warn*                    | `Title.SxxExx.Language.Resolution.Source.(Details).AudioCodec.VideoCodec-TAG`.                 |
| `video_codec_missing` **error**            | A video codec: `x264`, `x265`, `H264`, `H265`, `HEVC`, `AVC`, `AV1`, `XVID`, `DIVX`, `VP9`, `MPEG2`, `VC1`. |
| `source_missing` **error**                 | A source: `BluRay`, `WEB`, `WEBRip`, `HDTV`, `DVDRip`…                                         |
| `webdl_not_allowed` **error**              | `WEB-DL` and `WEBDL` are `WEB`.                                                                |
| `bdrip_not_allowed`, `hdrip_not_allowed` **error** | `BDRip`/`BRRip` are `BLURAY`; `HDRip` is no source.                                    |
| `video_4k_not_allowed` **error**           | `4K` is `2160p`.                                                                               |
| `resolution_missing_hd` **error**          | A resolution for an HD source.                                                                 |
| `year_missing` **error**                   | A year, for a film.                                                                            |
| `tag_missing` **error**                    | A team tag at the end; `-NOTAG` when the origin is unknown.                                    |
| `video_team_tag_invalid_chars` **error**   | The team tag is alphanumeric.                                                                  |
| `accent`, `space_separator`, `special_chars`, `separator_noise`, `double_dot_separator` **error** | No accent, no space, no underscore, no `..`; dots only.  |
| `video_brackets_not_allowed` **error**     | No `[` `]`.                                                                                    |
| `extended_wording_required` **error**      | `VERSION.LONGUE` and `VL` are `EXTENDED`.                                                      |
| `integrale_wording` **error**              | `COMPLETE` is `INTEGRALE` for a series.                                                        |
| `video_uhd_*`, `dvdrip_*`, `vc1_source_required` **error** | `UHD` with `REMUX`/`BDMV`/`ISO` only, a 2160p disc says `UHD`; DVDRip is SD; VC-1 on a disc only. |

**What the publisher enforces** (`api/tracker/c411_naming.py`): the precise French tag and the audio
codec, the two rules a repost most often breaks. The sheet proposes the release's name with those two
written in, read from the main video's audio tracks: the French tag from each French track's language
tag region (`fr-FR` `VFF`, `fr-CA` `VFQ`, `fr-BE` `VFB`), else from its title (`VFF`, `VFQ`, `VFI`,
`France`, `Québec`…), `VF2` for a `MULTI` with both France and Québec; the codec and its channels from the
first audio track (`EAC3.5.1`), before the video codec; `SUBFRENCH` becomes `VOSTFR`; `DDP5.1` is
written `DDP.5.1`; behind `MULTI` only `VFF`, `VFQ`, `VFI` or `VF2` is written (`MULTI.TRUEFRENCH` becomes
`MULTI.VFF`). What the tracks do not say is never guessed: the name keeps it, and the check says
`language_unknown` (an imprecise French tag, or `MULTI` without one of those four after it) or
`audio_codec_unknown` (no audio codec) before any draft or sending. Neither stops a draft: its title is
edited on the site, and the draft keeps the source and resolution the sheet read. Unlike the site's
validator, TorrentMate reads the tags after the medium's title, as the rest of the sheet does: a title
word (`The.French.Dispatch`) is not taken for a tag. The other rules are not checked by TorrentMate.

- Words are separated by **dots**; no accents. The origin team tag is kept on a repost; adding
  one's own is forbidden; `-NOTAG` when the origin is unknown. Team tags lose their special
  characters (Tsundere-Raws keeps its hyphen).
- A **modified** release (added audio or subtitles, re-encode) drops the source team's tag; the
  original name goes in the NFO or the description.
- Titles use the **French exploitation title**.

| Content       | Format                                                                |
| ------------- | --------------------------------------------------------------------- |
| Film          | `Name.Year.Language.Resolution.Source.AudioCodec.VideoCodec-TEAM`     |
| Episode       | `Name.SXXEXX.Language.Resolution.Source.AudioCodec.VideoCodec-TEAM`   |
| Season        | `Name.SXX.…`                                                          |
| Full series   | `Name.INTEGRALE.…`                                                    |
| Film pack     | `Name.COLLECTION.Year.…`                                              |
| Documentary   | `Name.Year.DOC.Language.…`                                            |
| TV programme  | `Name.SXXEXX.DATE.Language.…`                                         |

- A series carries its year only when it has a namesake or a reboot. The resolution may be omitted
  below 720p.
- **Series packs**: one episode, one season, or the full series once it has officially ended —
  never several seasons otherwise, never an incomplete season. All files of a pack share the same
  quality, languages and team.
- **Language tags**: `VOF`, `TRUEFRENCH`, `VFF`, `VFI`, `VFB`, `VFQ`; `MULTI` plus the French tag
  when other languages are present; `MULTI.VF2` with both VFF and VFQ; `VOSTFR` when there is no
  French audio (full French subtitles then required); `MUET`.
- **Codec tags**: `AVC` / `HEVC` for untouched disc streams (REMUX, BDMV, ISO), `H264` / `H265` for
  untouched WEB-DL, `x264` / `x265` for encodes.
- **Source tags**: `BluRay`, `UHD.BluRay`, `REMUX`, `BDMV`, `ISO`, `WEB`/`WEB-DL`, `WEBRip`,
  `HDTV`, `DVDRip`. HDR is tagged after the source (`HDR`/`HDR10`, `HDR10PLUS`, `DV`); SDR is not.
- **Corrections** replace the first release: `PROPER`, `REAL PROPER`, `FIX`, `RERIP`, `v2`.
- **Duplicates**: of two identical releases the older stays; otherwise several versions of one
  title coexist, one per quality « slot » (compatibility, home cinema pure, home cinema optimised,
  size-optimised), so a search returns several encodes.

---

## Known errors

| Symptom                                                        | Cause / behaviour                                                                          |
| -------------------------------------------------------------- | ------------------------------------------------------------------------------------------ |
| HTTP `401` + `<error code="100" description="Invalid API Key"/>` | Wrong key on Torznab (capture `error-auth.xml`). The client raises `TrackerAuthError` on `401`/`403`. |
| `<error>` root in a successful HTTP answer                     | The client raises: `TrackerAuthError` for codes 100–102, `ApiError` otherwise. Which codes C411 sends besides 100 is not documented. |
| Profile `401` / `403` / `429`                                  | Key absent or invalid (`TrackerAuthError`) / no `profile:read` (`ApiError`) / limit reached. |
| Upload `403` with `descriptionFormat=html`                     | The account lacks `torrent:use_html_prez`.                                                 |
| Upload `4xx` « Erreur de nommage : … »                         | The name breaks the validator's rules (« Naming »), each broken rule's message after the colon, joined by « \| ». |
| Prowlarr, Sonarr, Radarr or Jackett connection test fails      | Wrong URL form (see « Hosts ») or wrong key.                                               |
| Downloads refused                                              | Upload under 80 % of download (`insufficient_balance`).                                    |
| Announce refused                                               | A C411 announce address set on another tracker's torrent.                                  |
| A client download that is not a `.torrent`                     | The client raises `TorrentFetchError`.                                                     |

The error bodies of the non-Torznab endpoints are not documented.

---

## Not in this repo

- No secret and no account data: examples use `<key>` and `<passkey>`.
- Samples: `docs/reference/_samples/c411/` — `caps.xml`, `search-inception.xml`
  (`t=search&q=Inception`), `search-empty.xml`, `tvsearch.xml` (`t=tvsearch&q=Breaking Bad`),
  `movie-imdbid.xml` (`t=movie&imdbid=tt1375666`), `error-auth.xml`. Recorded 2026-05-07, keys
  redacted. Not captured: the `.torrent` download, by-TMDB, profile, categories, options, upload,
  drafts.
- Not copied: the site's qBittorrent and Transmission shell procedures, the Docker Compose of the
  *arr apps, the full upload examples, the NFO field lists, and the rules and naming of audio,
  games, eBooks, applications and other non-video content (TorrentMaker `docs/C411/`).
