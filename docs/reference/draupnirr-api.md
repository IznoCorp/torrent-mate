# Draupnirr Reference

Tracker: **draupnirr.xyz** — a private French-language BitTorrent tracker, multi-content (formerly Yggrasil).
Base URL: `https://draupnirr.xyz`

This is the complete reference of the site as TorrentMate needs to know it: what it is, how its keys work, every
endpoint of its API, the upload (every field), the review bot that verifies what is uploaded, the rules and the
nomenclature a release follows, and the economy. It is the document to build on.

- **Search client**: `personalscraper/api/tracker/draupnirr.py` — a named config of the generic Torznab client
  (`api/tracker/torznab.py`), plus the account statistics (`GET /api/me`). Its tests read the captures of
  `docs/reference/_samples/draupnirr/` (`tests/unit/test_draupnirr_client.py`).
- **Publisher**: `personalscraper/api/tracker/draupnirr_publish.py` — K7 P16 (R9, R10). Publish only.
- Both ship **inert**: `enabled: false` and `accepts_uploads: false` in `config.example/tracker.json5`, and no activation
  without `DRAUPNIRR_API_KEY`.

## Sources and what they cover

| Source | Read on | Covers |
| --- | --- | --- |
| The members' wiki, 21 pages, read signed in by the operator and pasted whole | 2026-12-21 | everything marked « wiki » below |
| The members' wiki, slugs `a-propos`, `api`, `clients-annonce`, `hit-and-run`, `ratio-economie`, `regles-generales`, `creer-son-torrent` | 2026-10-04 | the first version of this document, superseded by the 2026-12-21 reading where they differ |
| Five redacted captures, `docs/reference/_samples/draupnirr/` (`caps.xml`, `error-auth.xml`, `search-movie.xml`, `search-tv.xml`, `index.json`) | 2026-10-04 | the Torznab surface; where a capture and the wiki disagree, **the capture wins** |
| `account-stats.json`, `GET /api/me`, allow-listed figures only | 2026-12-03 | the account statistics |
| Read-only requests with no account and no key | 2026-12-21 | `GET /api/upload` answers 405 (« Supported methods: POST »); `GET /api/categories` answers 401 without a key |

Each section below names the wiki page it comes from (« wiki: *Page* »). The facts are paraphrased; the French words of the
site (field values, vocabulary tokens, category names) are quoted as written. No secret of any kind is in this document:
`<passkey>` is a placeholder.

**No upload was ever made or captured**: the upload, the analysis and the quarantine are read, not observed. What the
wiki does not say is gathered in [§ What the wiki does not say](#what-the-wiki-does-not-say).

---

## What the site is

*(wiki: À propos de Draupnirr)*

- A private, community BitTorrent tracker for indexing content. It hosts **no file**: only the `.torrent` metadata is
  stored. Access is by invitation or application. One account per person; each account has one personal **passkey**, and the
  ratio is counted **at the source**, on the announce gateway.
- The name: Yggdrasil is the world-tree; Draupnirr is Odin's ring, which drips eight new identical rings every ninth night.
  The rest of the machinery carries the names of the tree's inhabitants, and each does its namesake's job:
  - **Ratatosk** — the review bot. Reads the files and reports what they really contain (§ [Ratatosk](#ratatosk-the-review-bot)).
  - **Heimdall** — watches the chat: first holds back an announce key or personal data before it goes public, then sanctions.
  - **Mímir** — keeps the catalogue's memory and re-seeds what was about to die. Also the **service account whose seedbox
    downloads to probe** a quarantined release.
  - **Bifröst** — the upload tool (§ [Bifröst](#bifröst-the-upload-tool)).
- Principles that shape the API: the economy pays **long seeding**, not speed; the facets of a release (resolution, codecs,
  HDR…) are **read in the media** by Ratatosk and shown as unverified until it has ruled; duplicates are detected and ranked on
  written criteria; a request carries a work and a specification, not a title. Rules are public wiki pages, every change of
  the site is in its changelog, and decisions are taken by member polls.
- Four golden rules: one account per person (ratio cheating means a permanent ban); keep torrents seeding the time asked
  (§ [Hit & Run](#hit--run)); respect the members; upload only content that follows the charter (clean files, releases
  named by the nomenclature).

---

## Authentication

*(wiki: Documentation API, Clients passkey & API)*

**One key, the passkey.** It is the API key everywhere: announce, Torznab, upload and the JSON reads. It is personal: every
`.torrent` downloaded from the site carries it in its announce URL, which is why a downloaded `.torrent` is never shared. It
is shown and rotated on the profile page; a rotation kills the old value at once and every `.torrent` already downloaded must be
fetched again. A revoked key or a disabled account is rejected everywhere, immediately.

| Item        | Value                                                                                         |
| ----------- | --------------------------------------------------------------------------------------------- |
| Env var     | `DRAUPNIRR_API_KEY` — the same value as `DRAUPNIRR_PASSKEY` (both names hold the one secret)  |
| Other env   | `DRAUPNIRR_API_URL`, `DRAUPNIRR_ANNOUNCE_URL` (operator notes, consumed by no code)           |
| Activation  | `PROVIDER_CREDS["draupnirr"] = ["DRAUPNIRR_API_KEY"]`; no optional secret                      |
| Search      | `ApiKeyAuth(key, param="apikey", location="query")`                                           |
| Publisher   | the key in the `X-Api-Key` header, on a transport of its own                                  |

Accepted forms, per surface:

| Surface                          | Query `?apikey=` | Header `X-Api-Key` | Form field `apikey` |
| -------------------------------- | :--------------: | :----------------: | :-----------------: |
| Torznab (`/torznab/*`), RSS      | yes              | not documented     | —                   |
| JSON reads (`/api/*`)            | yes              | yes                | —                   |
| Upload and analysis (`POST /api/upload*`) | —       | yes                | yes                 |
| Announce (`/announce/<passkey>`) | the key is the last path segment | —  | —                   |

### Device API tokens

A token can replace the passkey on **every `/api/*` route** (upload, analysis, reads):

- Created in *Profil › Sécurité › Jetons API* (the account password is asked), **one per device**, at most **ten** active; the
  date of last use is shown on the profile.
- Starts with **`drp_`**, shown **once**, at creation (only its fingerprint is kept).
- Used exactly like the passkey: `apikey` field or `X-Api-Key` header. Revoking it never touches the torrent clients.
- **It never opens the announce, Torznab or RSS.** Those stay on the passkey. Bifröst asks for one at first launch.

TorrentMate's `DRAUPNIRR_API_KEY` must therefore be the **passkey**: the search is Torznab, and the publisher's torrents announce
with it. A `drp_` value is refused by the publisher (`upload_key_missing`).

### A wrong key

| Surface | Wrong key                                                     | Evidence |
| ------- | ------------------------------------------------------------- | -------- |
| Torznab | **HTTP 200**, body `<error code="100" description="Invalid API key"/>` | `error-auth.xml` (captured with a bad key on `t=tvsearch`) |
| JSON    | HTTP **401** `{"error": "invalid api key"}`                   | wiki     |
| Announce | bencoded `failure reason` (§ Announce)                       | wiki     |

The Torznab case is the one that bites: the status is 200, so a client that trusts the status reads an empty result. The
generic engine classifies a root `<error/>` by its code (100–102 → `TrackerAuthError`) whatever the status; the tests prove it
on `error-auth.xml` through a real `HttpTransport`.

---

## Endpoint map

*(wiki: Documentation API)*

| Method + path                                       | Purpose                                                                  | In TorrentMate |
| --------------------------------------------------- | ------------------------------------------------------------------------ | -------------- |
| `GET /announce/<passkey>`                           | BitTorrent announce (the client's)                                       | never called by hand |
| `POST /api/upload`                                  | Scriptable upload, multipart                                             | **the publisher** |
| `POST /api/upload/analyze`                          | The wizard's analysis: name, files, warnings, Ratatosk's verdict          | documented, not wired |
| `POST /api/upload/preview`                          | Render a description (`content`, `format=bbcode\|html`) as on the sheet   | documented, not wired |
| `GET /api/tmdb?q=&type=movie\|tv`                   | Work search (TMDB key server-side, cache 12 h)                           | documented, not wired |
| `GET /api/tmdb-images?id=&type=&episode=`           | Images of a work for a description (12 at most)                          | documented, not wired |
| `GET /api/me/presentations`                         | The account's description templates                                      | documented, not wired |
| `GET /api/torrents/match?sizes=1,2,3`               | Catalogue releases of exactly these sizes (500 at most) — first criterion of a cross-seed | documented, not wired |
| `GET /api/me`                                       | Account: ratio, credits, seed time, H&R, badges                          | **used** (`account_stats()`) |
| `GET /api/me/missions`, `GET /api/me/badges`        | Missions and badges                                                      | documented, not wired |
| `GET /api/shop`                                     | Shop items and prices                                                    | documented, not wired |
| `GET /api/categories`                               | `[{slug, name, requires_moderation}]` — the valid upload slugs           | documented, not wired |
| `GET /api/torrents`                                 | JSON catalogue (`q`, `category`, `limit`, `offset`, and the slot filters) | documented, not wired |
| `GET /api/torrents/{id\|infohash}`                  | One release; **the duplicate check and the question by hash**            | **the publisher** (`ask_by_hash`) |
| `GET /api/torrents/{id\|infohash}/download`         | Personalised `.torrent`                                                  | **the publisher** (`fetch`) |
| `GET /api/slots`, `GET /api/works/{movie\|tv}/{tmdb_id}/slots[/{code}]` | The slot reference and a work's slot map                 | documented, not wired |
| `GET /torznab/api?t=caps\|search\|tvsearch\|movie\|music\|book` | Torznab                                       | **used** (caps, search, movie, tvsearch) |
| `GET /torznab/download/{id}?apikey=`                | Personalised `.torrent`, the Torznab item's `enclosure`                   | **used** (`resolve_source`) |

IRC announces (`irc.p2p-network.net:6697`, channel `#draupnirr-announces`) are not used by TorrentMate.

### Identifiers

The torrent `id` is an **opaque public sqid** (`Xk3Qm9`-shaped; letters and digits), never an integer: numeric ids are refused
on purpose (anti-enumeration, `422`). An **infohash** (40 hexadecimal characters) is accepted wherever an id is. The sqid is
what `POST /api/upload` returns and what `/api/torrents/{id}` and `/download` take.

### Rate limits

*(wiki: Documentation API.)* `429` means slow down.

| Surface                                             | Limit                                                                        |
| --------------------------------------------------- | ---------------------------------------------------------------------------- |
| Torznab                                             | 120 req/min per key, and 300/min per IP (shared seedboxes)                   |
| JSON reads (`/api/*`)                               | 120 req/min per key and 300 req/min per IP, the IP bucket **shared with Torznab** |
| Upload (`POST /api/upload`)                         | 30 req/min per IP                                                            |
| Analysis (`POST /api/upload/analyze`)               | 30 per minute                                                                |
| Announce                                            | 60/min per key + IP (a client announces about every 5 minutes per torrent)   |

The client's transport stays well under them: timeout 15 s, 3 attempts, circuit 5 failures / 300 s cooldown, **0.5 req/s**
(30/min). The publisher's transport: one attempt, 0.5 req/s, its own circuit.

---

## Announce

*(wiki: Documentation API, Clients passkey & API)*

`GET /announce/<passkey>` — for BitTorrent clients only; never called by hand. Upload and download are counted here (the single
source of the ratio), then the announce is relayed to the tracker, which answers the peer list. The answer is bencoded (BEP 3);
a refusal carries `failure reason`, e.g. `d14:failure reason25:unregistered announce keye`.

Refusals: unknown key, account disabled, invalid request, client not allowed (`client not allowed on this tracker`), tracker
unavailable, ratio too low (`ratio too low`), and **`release awaiting media verification`** — the release is quarantined while
Ratatosk checks its media; only its author, the staff and the bot can join its swarm. Leaving the swarm (`event=stopped`) always
passes.

The announce URL of a torrent made to be uploaded is `https://draupnirr.xyz/announce/<passkey>` (wiki: Créer son torrent).
Counting is at each announce (~5 min); seed time feeds the missions, badges, credits and the Hit & Run rule. Recommended clients:
qBittorrent, Deluge, Transmission — any standard client that respects private trackers.

---

## Upload — `POST /api/upload`

*(wiki: Documentation API › Upload scriptable, Guide de l'upload, Créer son torrent, Règles d'upload par catégorie)*

The **same validation pipeline as the web upload** (private torrent, source tag `DRAUPNIRR`, duplicates, Ratatosk's verdict), in
one multipart request. Key in `X-Api-Key` or the `apikey` field. **30 requests/min per IP.** Answers are always JSON, even with
no `Accept` header.

### The torrent file

| Rule | Value |
| --- | --- |
| Size | **10 MB** at most |
| `private` | **1** — the torrent only talks to this tracker, never the DHT |
| `info.source` | **`DRAUPNIRR`** (capitals) — it makes the infohash unique to the site |
| Without both | the upload is refused |
| Duplicate | the **same infohash is refused**; a release already present **in the same quality goes to moderation** |
| Piece size | the wiki states no table: qBittorrent's « Automatique » is advised; its `mktorrent` example uses `-l 22` (4 MiB) for big files |
| Announce | the account's personal URL (`https://draupnirr.xyz/announce/<passkey>`) |

The site does **not** rewrite the torrent: the source tag is what makes the hash the site's own, so the hash TorrentMate
computes is the hash the site lists (§ Cross-seed). The site's `.torrent` of a release is personalised with the downloader's
passkey; that changes the announce, not the infohash. A downloaded `.torrent` is never shared. Do not rename files after the
torrent is created, and never re-download a release already owned to upload it: cross-seed it.

### Fields

| Field | Required | Value |
| --- | --- | --- |
| `torrent` | **yes** | the `.torrent` file, 10 MB at most |
| `category` | **yes** | a **category or sub-category slug**: `films` · `series` · `vo` · `musique` · `jeux` · `logiciels` · `livres` · `formations` · `impression-3d` · `autres`, or a sub-category such as `films-film` (« Films › Film »). The exact list is `GET /api/categories` |
| `nfo` | recommended | an NFO **file**, 512 KB at most. The API **never** requires it; on `films`, `series` and `vo` Ratatosk writes one from the media it read when it is missing, and keeps an uploaded one **as it is** |
| `description` | optional | BBCode or HTML, 20 000 characters at most |
| `description_format` | optional | `bbcode` (default) or `html` |
| `mediainfo` | recommended | MediaInfo's report of the main file, as text (`mediainfo file.mkv`) or JSON (`mediainfo --Output=JSON file.mkv`) |
| `meta[work_title]` | recommended | the work's title; **without it there is no canonical name** and the release keeps the `.torrent`'s name |
| `meta[facets][source]` | recommended | `Bluray`, `WEB.DL`, `HDTV`… (a probe cannot guess it); a closed vocabulary (§ Nomenclature) |
| `meta[facets][group]` | recommended | the team |
| `meta[facets][edition]` | optional | `EXTENDED`, `IMAX`, `AD`…; several joined by dots (`CUSTOM.EXTENDED`) |
| `meta[episode]` | series | `S01E01`, or `S01` for a whole season |
| `meta[episode_title]` | optional | the episode's title |
| `meta[year]` | optional | an integer, 1900–2100 |
| `meta[tags][]` | optional | 20 tags at most, 50 characters each |
| `meta[tmdb_id]`, `meta[tmdb_type]` | optional (the rules ask a TMDB association on films and series) | a TMDB id and `movie` or `tv` |
| `meta[poster_url]` | optional | a poster URL |
| `meta[synopsis]` | optional | 4 000 characters at most |
| `meta[isbn]` | books | ISBN-10 or -13, **mandatory on the `livres` family**; its check digit is verified (a typo is refused, on the site and on the API); stored as ISBN-13 |
| `meta[virustotal]` | executables | the VirusTotal **file** report link (`virustotal.com/gui/file/…`, not a URL report); **mandatory as soon as an executable is in the release**; outside `logiciels` and `jeux` the executable itself is refused (`422`) |
| `meta[tmdb_collection_id]` | optional | an integer: the saga. For a film the server derives it from `meta[tmdb_id]` |
| `meta[tmdb_pack]` | box sets | the works of a **COFFRET**, at least two: `meta[tmdb_pack][]=105` repeated, or a comma list `105,196`. With no `meta[tmdb_id]` the first part is the anchor |
| other facets: `resolution`, `video_codec`, `audio_codec`, `channels`, `bit_depth`, `hdr`, `languages` | optional | accepted, but **the probe replaces them with what it reads**: no use lying |

**Any other `meta[…]` key is ignored.** There is **no anonymity field** on the API: the web wizard has an « Uploader
anonymement » box (the staff always sees the author) and a profile default, but the API field list holds none, so the upload is
under the account's name.

Without `mediainfo`, a release's facets are **deduced from its name** and shown as **unverified** until Ratatosk has ruled.
Providing it does not exempt from the verification: it only avoids showing unverified facets while waiting for the verdict.
Without `meta[work_title]` the canonical name cannot be written. The vocabulary of every facet is the one of
§ [Nomenclature](#nomenclature).

### Example

```text
curl -X POST https://draupnirr.xyz/api/upload \
  -H "X-Api-Key: <passkey>" \
  -F "torrent=@A.Release.2026.1080p.WEB.x264-GRP.torrent" \
  -F "category=films" \
  -F "nfo=@release.nfo" \
  -F "mediainfo=$(mediainfo --Output=JSON /path/to/film.mkv)" \
  -F "meta[work_title]=A Release" \
  -F "meta[year]=2026" \
  -F "meta[facets][source]=WEB.DL" \
  -F "meta[facets][group]=GRP"
```

A film of a saga is an ordinary upload (`category=films-film`, `meta[tmdb_id]=105`, `meta[tmdb_type]=movie`). A complete box set
gives only `meta[tmdb_collection_id]`: the server counts the torrent's main video files (samples and bonuses set aside) and,
when there are as many as released parts, deduces the parts. A partial box set declares its parts with `meta[tmdb_pack]`; the
list is the truth, **never corrected by the server**. Announced but unreleased sequels never count. A single work in
`tmdb_pack` is not a box set but a film.

### The answers

| Status | Body | Meaning |
| --- | --- | --- |
| **201** | `{"id": "<sqid>", "infohash": "<40 hex>", "status": "approved\|pending", "awaiting_validation": true\|false}` | taken. `id` is the opaque sqid. `status` is `pending` when the upload goes to **human moderation**. `awaiting_validation: true` means the release is in Ratatosk's **quarantine** |
| 401 | `{"error": "invalid api key"}` | wrong or revoked key |
| 403 | `{"error": "uploads disabled"}` | uploads suspended globally |
| 422 | `{"error": "<reason>"}` | a missing field, or a pipeline violation: duplicate, torrent not private, source tag missing… |
| 422 | `{"error": "🐿 Ratatosk a refusé…"}` | the bot's static refusal (§ Ratatosk) |
| 429 | — | rate limit (a bucket is exhausted; back off) |

**A duplicate is a `422`**, with its reason in `error`; the wiki advises treating it as no failure: the release is already there
(it gives no distinct code or key for it, § What the wiki does not say). The wiki's body key for every refusal is `error`.

---

## The upload wizard by API

*(wiki: Documentation API › Assistant d'upload par API)*

The web wizard's brain is open to tools: a scripted client gets the same technical sheet, the same canonical name and the same
warnings before it publishes.

| Route | Purpose |
| --- | --- |
| `POST /api/upload/analyze` | multipart: `torrent` (required), `category` (slug), `facets[source\|edition\|group…]`, `mediainfo` (text or JSON), `work_title`, `year`, `tmdb_id`, `tmdb_type`, `episode`, `episode_title`. Answers `name`, `infohash`, `files`, `warnings` (duplicate, private, source), `bot` (Ratatosk) and `nomenclature {facets (with provenance), built_name, nfo, media, missing, vocabulary}`. **30 analyses per minute** |
| `GET /api/tmdb?q=&type=movie\|tv` | search a work (TMDB key held by the server, cache 12 h) |
| `GET /api/tmdb-images?id=&type=&episode=` | images of the work for a description (12 at most) |
| `POST /api/upload/preview` | `content` + `format=bbcode\|html` → HTML rendered as on the sheet |
| `GET /api/me/presentations` | the account's description templates |
| `GET /api/torrents/match?sizes=1,2,3` | catalogue releases of exactly these sizes (500 at most): the first criterion of a cross-seed |

Advised flow: `analyze` with the MediaInfo of the main file → show `nomenclature.built_name` and `bot` → fix what `missing` lists →
`POST /api/upload` with the same fields in `meta`.

### The web wizard

*(wiki: Guide de l'upload)*

Four steps. **1 Source**: *Mes fichiers* (the `.torrent` and MediaInfo are made **in the browser**, the files never leave the
disk; afterwards open the downloaded `.torrent` in the client and point it at the folder that holds the files), *Fichier
.torrent* (it must be private and carry the source tag `DRAUPNIRR`, else refused), or *Depuis ma seedbox* (the site lists the
complete releases of the client that are not yet in the catalogue; **Adopter** fetches the `.torrent` from the client,
re-sources it for Draupnirr, and after publication sends the Draupnirr `.torrent` back to the box as a cross-seed, which seeds at
once with no re-download). The analysis is immediate: size, files, a possible duplicate and Ratatosk's verdict; a warning sends
the upload to moderation, a *danger* blocks it. **2 The work**: the category; a TMDB association is **mandatory on Films/Séries**,
the ISBN on books, a MusicBrainz edition is optional on albums. **3 The technical sheet**: for a film or a series it replaces
typing the name — paste the MediaInfo; resolution, codecs, depth, HDR, channels and languages fill themselves and arrive
**verified**; declare what no probe can guess (source, edition, team), which stays **unverified**. A manual fallback lists every
choice, shown unverified until Ratatosk has passed. A shield means read in the file, an amber question mark declared without
proof. **4 Description and NFO**: BBCode or HTML; the site's template applies when none is set. NFO: a file, or composed from the
sheet; for a film or a series it may be left empty — Ratatosk writes it from what it **saw**. Tags are suggested from the name.

---

## Ratatosk, the review bot

*(wiki: Documentation API › Ratatosk, Guide de l'upload étape 5, Hit & Run)*

The bot acts in two steps, both readable in the `201` answer.

### 1. At upload — a static, synchronous check, before the answer

Three verdicts **block**: `422`, message prefixed with the squirrel emoji:

- an executable (`.exe`, `.scr`, `.bat`…) in a family where it has no business — only `logiciels` and `jeux` may hold one;
- a double extension such as `film.mkv.exe`;
- executable content with no `meta[virustotal]`.

The others **warn**: the upload passes, but `status` is `pending` and a moderator rules. Parasitic files (`.DS_Store`, `Thumbs.db`,
`desktop.ini`), empty files, archives not extracted, CAM/TELESYNC quality, a year that contradicts TMDB, a mandatory facet
missing, a probable duplicate — and **any executable content, VirusTotal or not**: the bot never publishes a binary on its own.
Every executable goes through a moderator whatever the category chosen.

### 2. After the upload — verification of the real media, asynchronous

It targets the **`films`, `series` and `vo` families**, **up to 64 GB**, deposited **less than 7 days ago**. It is what
`awaiting_validation: true` says. The release is **quarantined**: it exists, but is invisible to the catalogue, the search, the RSS,
Torznab and the API of the other members, and its swarm is closed to them. Only the author, the staff and **Mímir** (the service
account whose seedbox downloads to probe) can reach it. The announce answers `release awaiting media verification` and the
`/download` answers `403 awaiting media verification` to everyone else.

Ratatosk's seedbox fetches only **the header of each video file (32 MiB, plus the last piece)** and MediaInfo inspects it, so a
verdict takes minutes. It fetches it **from the uploader, who is the only seeder**.

> **The script must leave the release seeding.** A torrent removed from the client right after the upload freezes its own
> verification and the tracker sanctions it: a reminder after **6 hours** without a seeder, then a **hit-and-run strike 24 hours
> later**, which lifts itself as soon as the release is seeded again. Any seeder will do, not necessarily the uploader; but while
> the media is unverified nobody else can take over. The client need not be reachable (it is the client that calls the bot), but it
> must be online.

| Verdict | Meaning | Result |
| --- | --- | --- |
| `verified_head` | the header matches the announced tags | the release **leaves quarantine** |
| `passed` | the deep pass ended (real bit rate, duration) — optional | — |
| `mismatch` | the media contradicts the tags | human moderation |
| `failed` | verification impossible | human moderation |

**Nothing leaves without a verdict**: neither an outage nor an expired delay publishes a release silently. After **12 hours** with no
verification started, the case goes to the staff, the only ones who may override. The uploader is notified when the verdict
falls; **the quarantine flag is not yet exposed by the read API.**

If the announced name said something else than the file, Ratatosk **corrects the published name itself** and tells the uploader;
the `.torrent` and the files on disk do not move and the swarm is kept. If it cannot decide (release never seeded, an
inconsistency a rename cannot fix) the case goes to human review. The uploader can still correct the description, NFO and tags:
before validation the button is *Corriger* and sends the release back to validation; after, *Modifier la fiche* keeps the verdict.
The technical sheet is **never editable by hand**: the probe establishes it. An unusable disc image has no probe at all (§
Nomenclature › disc images).

---

## Reads

*(wiki: Documentation API › Lectures JSON, Catalogue JSON)*

JSON reads authenticate with `?apikey=<passkey>` or `X-Api-Key`; a bad key answers `401 {"error": "invalid api key"}`. Limit: 120/min
per key, 300/min per IP (shared with Torznab).

### `GET /api/me` — the account

Captured 2026-12-03 in `_samples/draupnirr/account-stats.json`: `ratio` is `null` while `downloaded` is `0` (the infinite case), and
the leaves outside the capture's allow-list are written `DROPPED` (a redaction marker, not a type). All volumes are in **bytes**.

| Field                | Meaning                                                                    |
| -------------------- | -------------------------------------------------------------------------- |
| `name`, `class`      | Account name and user class                                                |
| `credits`            | Credit balance (the site's « gouttes »)                                    |
| `invites`            | Invitations left                                                           |
| `freeleech_until`    | End of a personal freeleech (bought in the shop), when active              |
| `freeleech_global`   | Whether the site-wide freeleech is on                                      |
| `uploaded`           | Raw uploaded volume                                                        |
| `downloaded`         | Downloaded volume                                                          |
| `bonus_upload`       | Upload volume bought in the shop, counted in the ratio                     |
| `buffer`             | `uploaded + bonus_upload − downloaded`, in bytes (negative = debt)          |
| `ratio`              | **`(uploaded + bonus_upload) / downloaded`**; `null` means infinite        |
| `seedtime_seconds`   | Cumulated seed time (the capture also has `seedtime_cumulative_seconds`)   |
| `uploads_count`      | Torrents uploaded                                                          |
| `hnr_count`          | Torrents currently marked HIT AND RUN                                      |
| `badges[]`           | `{slug, name, awarded_at}`                                                 |

The capture also carries `source_tag` and `site_url`. `DraupnirrClient.account_stats()` sends the key in `X-Api-Key` only and
maps `uploaded`, `downloaded`, `ratio`, `credits` (the bonus) and `hnr_count`. Two traps it avoids: the ratio is **not**
`uploaded / downloaded` (it includes `bonus_upload`), so the tracker's own figure is reported and never recomputed; and `null` is a
valid ratio meaning infinite (`ratio=None`, `infinite=True`), not « unknown ». A missing figure is an `ApiError`.

### Other account reads

- `GET /api/me/missions` → a list of `{code, period (daily|weekly|monthly), title, goal_type, goal_value, reward_credits, progress, completed}`.
- `GET /api/me/badges` → every active badge with the account's state: `{slug, name, description, earned, awarded_at}`.
- `GET /api/shop` → `[{slug, name, description, price}]`. (The wiki's example shows a `+10 Go` pack at a price that differs from the
  `100` credits of the economy page: the example payload is illustrative.)
- `GET /api/categories` → `[{slug, name, requires_moderation}]`, the valid slugs for `POST /api/upload`.

### `GET /api/torrents` — the catalogue

The JSON counterpart of the Torznab search: approved torrents, newest first.

| Parameter | Meaning |
| --- | --- |
| `q` | search terms (spaces match anything between the words) |
| `category` | a category slug (`films`, `series`…) |
| `limit` | 50 by default, **100 max** |
| `offset` | pagination |
| `slot`, `tier`, `slot_state` | slot filters, e.g. `slot=CODE&tier=1080p-light&slot_state=occupant` |

Each entry: `id`, `infohash`, `name`, `category`, `status`, `size_bytes`, `seeders`, `leechers`, `uploader` (`null` if anonymous),
`created_at`, `download_url`. A sheet also carries a `slot` field.

### `GET /api/torrents/{id|infohash}` — a release, **the duplicate check, the question by hash**

| Status | Meaning |
| --- | --- |
| **200** | the release exists: the catalogue summary **plus** `file_count`, `description`, `meta {tags, year, tmdb_id, tmdb_type, synopsis}` |
| **404** | unknown to the catalogue — « upload! » |
| **422** | `{"error": "invalid id or infohash"}`: the opaque sqid the API returned, or a 40-character hex infohash, is expected; numeric ids are refused |

It is the wiki's own check **before** an upload (cross-seed, adoption). TorrentMate uses it as the **question by hash** of an
unanswered sending (K7 DESIGN § 2.6). The infohash of one's own `.torrent` is the site's (the source tag), so the question is
meaningful; an *other* tracker's hash cannot match, since the hash differs per tracker.

### `GET /api/torrents/{id|infohash}/download` — the personalised `.torrent`

`GET …/download?apikey=<passkey>` (or the header) returns the `.torrent` with **the caller's** key in its announce. Two refusals:

| Status | Body | Meaning |
| --- | --- | --- |
| 403 | `{"error": "ratio too low"}` | the ratio is under the floor — seed |
| 403 | `{"error": "awaiting media verification"}` | the release is in Ratatosk's quarantine |

---

## Torznab

*(wiki: Documentation API › Torznab; the captures)*

`GET /torznab/api` — the standard API for autobrr, Prowlarr, Radarr, Sonarr (indexer « Generic Torznab », URL
`https://draupnirr.xyz/torznab`, API path `/api`; the site states it is **not** a Jackett indexer, because Jackett cannot subscribe to a
tracker's feed). **The path the client uses is `/torznab/api`.**

| Parameter | Meaning |
| --- | --- |
| `t` | `caps` · `search` · `tvsearch` · `movie` · `music` · `book` |
| `q` | search terms (spaces match anything between the words) |
| `cat` | Torznab ids, comma-separated: 2000 Films · 5000 Séries · 3000 Musique · 4050 Jeux · 1000 Consoles · 4000 Logiciels · 7000 Livres · 8000 Autres; the tracker's sub-categories carry ids from **100000**, announced by `t=caps`; films and series are also tagged by resolution (2040/2045 HD/UHD, 5040/5045). A release in « Films › Film » answers `cat=2000`: each item carries its family's id besides its own |
| `limit` | 50 by default, 100 max |
| `offset` | pagination |
| `qp` | a quality profile identifier (§ Slots): only the releases matching one of the account's profiles |

Every result carries `/torznab/download/{id}?apikey=<passkey>`, the `.torrent` personalised with the caller's key. **Torrents in
moderation, and quarantined ones, never appear.** Errors are XML: `<error code="100" description="Invalid API key"/>`,
`<error code="202" description="Unsupported function"/>`. Limit: 120/min per key and 300/min per IP.

### Search response

Standard Torznab RSS (`newznab:response offset= total=`), verified against `search-movie.xml` (3 items, `t=movie&q=Inception`) and
`search-tv.xml` (4 items, `t=tvsearch&q=The Office`).

| Field                                | Mapped to                                                   |
| ------------------------------------ | ----------------------------------------------------------- |
| `<title>`                            | `title` (+ quality tokens by regex)                         |
| `<guid isPermaLink="false">`         | `tracker_id` — the text is `ygrasil-<infohash>` (see quirks) |
| `<size>` / `<enclosure length=>`     | `size`                                                      |
| `<enclosure url=>` / `<link>`        | `download_url` (carries the key)                            |
| `<comments>`                         | `source_url` (`https://draupnirr.xyz/torrents/{id}`)        |
| `<pubDate>`                          | `upload_date` (RFC 2822, `+0000`)                           |
| `torznab:attr[seeders]` / `[peers]`  | `seeders`, `leechers = max(0, peers − seeders)`             |
| `torznab:attr[downloadvolumefactor]` | `is_freeleech` (=0), `is_silverleech` (=0.5)                |
| `torznab:attr[category]`             | `category`                                                  |
| `torznab:attr[infohash]`             | `info_hash`                                                 |
| `torznab:attr[tmdbid]`               | `tmdb_id` → the TMDB identity hard-filter (anti-remake)     |

Also published and not read: `files`, `grabs`, `leechers`, `uploadvolumefactor` (`1` on every captured item), `minimumseedtime`.

**Descriptor quirks — read from the captures** (the descriptor sets them from this, not from a guess):

| Quirk                   | Verdict | Evidence                                                                                          |
| ----------------------- | ------- | ------------------------------------------------------------------------------------------------- |
| `item_category_element` | `False` | Items carry no `<category>` element; categories are `torznab:attr name="category"`, repeated 2–3 times (e.g. `2040`, `2000`, `100002`: resolution sub-tag, root, site sub-category). |
| `guid_is_infohash`      | `False` | `<guid isPermaLink="false">ygrasil-b9e291bf…</guid>` — the infohash with a legacy `ygrasil-` prefix, not a raw hash. The raw hash is `torznab:attr name="infohash"`, present on all 7 captured items. |
| `tmdbid`                | partial | Present on 6 of 7 items; a result without it must fall back to the title parser, not be dropped. |
| `minimumratio`          | absent  | Never emitted in the captures.                                                                    |
| `minimumseedtime`       | `172800`| Every item: 172 800 s = 48 h, matching the Hit & Run rule.                                        |

Two behaviours worth knowing before writing tests: every captured item had `downloadvolumefactor` `0` (all freeleech at capture time,
a fact of that day, not a rule), and the `t=tvsearch&q=The Office` capture returned a **film-category** item (`2040`) among series —
the site classifies by its own taxonomy, so the category of a result must come from its attrs, not be assumed from the search
function used.

### Torznab categories

Root ids from `caps.xml`: **2000** Films, **5000** Séries, 3000 Musique, 4000 Logiciels, 4050 Jeux, 7000 Livres, 8000 Autres.
Sub-categories come in two families:

- **Resolution sub-tags** (standard Newznab ids): films `2030` SD / `2040` HD / `2045` UHD; series `5030` / `5040` / `5045`, plus
  `5060` Sport and `5070` Animation.
- **Site sub-categories**, ids from `100000` up, read from `t=caps` and not stable to hard-code. For the two roots the pipeline
  cares about: films `100002` Film, `100003` Documentaire, `100004` Animation, `100005` Concert / Spectacle, `100012` Film VO,
  `100043` Disques complets; series `100007` Série TV, `100008` Série animée, `100009` Émission, `100010` Séries › Sport,
  `100013` Série VO, `100044` Disques complets. (The labels are the site's French UI names.)

Search capabilities from `caps.xml`: `limit` max 100, default 50; `search` takes `q, cat`; `tvsearch` takes `q, season, ep, imdbid,
tmdbid`; `movie` takes `q, imdbid, tmdbid`; no `tvdbid`. `caps` lists `cat` for `t=search` only, so narrowing is by `t=` alone and
`search_categories` stays empty (an invented `cat=` is exactly the kind of guess that silently returns nothing). TorrentMate keeps
search by title (an id search is out of scope), so `imdbid` / `tmdbid` stay unused.

---

## Slots and quality profiles

*(wiki: Catalogue & Slots, Documentation API › Profils de qualité et slots)*

A **slot** is a place of the catalogue for a work: one resolution, one source family, one codec. Each film has a set of slots (one per
edition: theatrical, Extended, IMAX…); each season of a series has one for its packs and one per episode. **Nothing is ever removed**:
a release that arrives in an occupied slot enters its **stack**, behind the occupant, and stays downloadable in the list, the RSS and
Torznab. **« Meilleure version seulement »** in the catalogue shows only the head of each stack.

- **Automatic demotion is not active yet.** Existing releases were ranked once; a new one enters **behind** the occupant even if
  it is better, nobody is notified, and it takes the head only if the slot is empty. Moderators can rule a conflict by hand. The
  automatic ranking and its notifications will be switched on later and announced in the site's news.
- **Who holds the slot**: releases of a slot are compared criterion by criterion, in this order: language, resolution, source,
  lossless audio, video codec, channels, audio codec, HDR. The first criterion that separates them decides; **what Ratatosk
  verified beats what is only declared**; on a tie the first arrived keeps its place.
- **Coexistence**: a VFF and a VFQ, an HDR10 and a Dolby Vision, a lossy and a lossless audio (where the slot accepts both) hold the
  same slot side by side.
- **Corrective releases** (`PROPER`, `REPACK`…) take exactly the place of the release they correct, designated in the wizard, NFO
  as evidence.
- **Complete discs** (a `BDMV` folder, an ISO image): the probe reads nothing, so nothing is compared; they rank by **arrival
  order**, a moderator can promote one. Remuxes follow the criteria above.
- **Novelty window**: with « Meilleure version seulement », a release that entered a stack stays visible a few days as new.
- **Quality profiles**: up to five per account (resolutions, codec, languages, HDR, audio, maximum size). In the search a matching
  release goes first, then a separator, then the rest; « Seulement ce profil » hides the rest. A profile also serves alerts, and RSS
  or Torznab with **`&qp=<identifier>`** shown on the profile (a profile that is not the account's answers an error).
- **Where to see them**: a work's sheet shows its slots by tier; a free slot offers a pre-filled upload link; the wizard announces
  the targeted slot and the planned rank before publishing, **never blocking**.
- **API**: `GET /api/slots` (the reference: code, tier, label, criteria, bit-rate bounds), `GET /api/works/{movie|tv}/{tmdb_id}/slots`
  (a work's map; without `?episode=`, a summary per season), `GET /api/works/{movie|tv}/{tmdb_id}/slots/{code}` (one slot: free or held,
  by what, and its stack), `GET /api/torrents?slot=CODE&tier=…&slot_state=occupant`.

**The 8 tiers**: `720p` · `1080p-light` · `1080p-web` · `1080p` · `2160p-light` · `2160p-web` · `2160p` · `remux`. A tier never overwrites
another (a 4K remux never takes an 1080p encode's place); a release with no declared source sits in the *Allégé* tier, behind those
that declare one; in *HC Optimisé* a `WEB.DL` has its own `WEB` slots and is never compared to the `WEBRip` and `HDLight`
re-encodes. The overall bit rate separates *HC Optimisé* from *Optimisation*: 3 000 kb/s in 1080p, 10 000 kb/s in 4K.

| Tier | Slots (code · codec · sources · constraints) |
| --- | --- |
| `720p` | `COMPAT-720` · AVC or HEVC · any source · lossy audio · ≤ 5.1 |
| `1080p-light` | `OPTI-1080-HDR` · HEVC · Bluray, UHD.Bluray, BDRip, HDLight · lossy · ≤ 5.1 · HDR · bit rate ≤ threshold; `OPTI-1080-SDR-BD` · HEVC · Bluray, UHD.Bluray, BDRip · SDR; `OPTI-1080-SDR-WR` · HEVC · HDLight, WEBRip, WEB.DL, WEB · SDR; `COMPAT-WR` · AVC · HDLight, WEBRip, WEB.DL, WEB · ≤ 2.0 · SDR; `HCOPT-1080-WR-H265`, `HCOPT-1080-WR-AV1`, `HCOPT-1080-WR-H264` · HDLight, WEBRip |
| `1080p-web` | `HCOPT-1080-WEB` · WEB.DL, WEB |
| `1080p` | `COMPAT-01` · AVC · Bluray, UHD.Bluray, BDRip · ≤ 2.0 · SDR; `HCOPT-1080-BD-H265`, `HCOPT-1080-BD-AV1`, `HCOPT-1080-BD-H264` |
| `2160p-light` | `OPTI-2160-HDR`, `OPTI-2160-HDR-4KL` (`Bluray.4KLight`), `OPTI-2160-SDR-BD`, `OPTI-2160-SDR-WR`; `HCOPT-2160-4KL-H265`, `HCOPT-2160-WR-H265-HDR`, `HCOPT-2160-WR-H265`, `HCOPT-2160-4KL-AV1`, `HCOPT-2160-WR-AV1-HDR`, `HCOPT-2160-WR-AV1` |
| `2160p-web` | `HCOPT-2160-WEB` · WEB.DL, WEB |
| `2160p` | `HCOPT-2160-BD-H265`, `HCOPT-2160-BD-AV1` · Bluray, UHD.Bluray, BDRip |
| `remux` | `PURE-UHD-REMUX` · Bluray.Remux · lossless audio; `PURE-BD-VC1` · VC1; `PURE-BD-REMUX`; `PURE-UHD-BDMV`, `PURE-BD-BDMV` · BDMV folder · arrival order; `PURE-UHD-ISO`, `PURE-BD-ISO` · ISO image · arrival order |

The 33 slots in all; the table lists the codes the wiki gives. `MediaInfo` stays optional at upload.

---

## Creating the torrent

*(wiki: Créer son torrent, Bifröst)*

A private tracker cannot reuse another site's `.torrent`: it needs its own infohash. Two settings are mandatory: **private
(`private=1`)** and **source tag `DRAUPNIRR`**. Without them the wizard refuses the upload — to stop exchanges leaking out of the tracker.

- **The common case: the release is already owned** (downloaded elsewhere). It is a **cross-seed**: the same data, a second
  `.torrent`. Three ways: *Adopt* from a registered seedbox (recommended: the site re-sources the `.torrent` and sends it back to
  the client after publication); qBittorrent by hand (*Tools › Torrent Creator*: source path the real folder, nothing renamed;
  tracker URL = the personal announce URL; **private**; **Source: `DRAUPNIRR`**; pieces « Automatic »; start seeding at once; then
  *Définir l'emplacement* if files seem missing); or the command line:
  `torf <path> --private --source DRAUPNIRR --tracker https://draupnirr.xyz/announce/<passkey> -o Name.torrent`, or
  `mktorrent -p -l 22 -a https://draupnirr.xyz/announce/<passkey> -s DRAUPNIRR -o Name.torrent <path>`
  (`-p` private, `-s` source tag, `-l 22` = 4 MiB pieces for big files). Then add the `.torrent` to the client pointing at the existing
  folder, skipping the check if offered.
- **Check before uploading**: the torrent is private and the source tag is `DRAUPNIRR`. A duplicate (same infohash) is refused, and a
  release already present in the same quality goes to moderation.
- **The folder's name does not matter for a film or a series**: Ratatosk writes the published name from the technical sheet. The folder
  and files are never renamed. For **other categories the name given is the published one**: follow the category's nomenclature.
- **Do not**: re-download a release to upload it; rename files after the torrent is made; share a Draupnirr `.torrent` (it holds
  the passkey — each member downloads their own from the sheet).

### Bifröst, the upload tool

A free program (Windows, macOS, Linux; or a Docker image on a seedbox, port 8790) that makes the `.torrent` (with the right source tag,
or takes the one of a release already in qBittorrent with no re-hash), reads the MediaInfo, finds the work on TMDB, writes the
description from a template, publishes, and puts the release back into the client. **The release name is never typed**: the site
computes it exactly as in the wizard. Three modes: *Uploader* (one release), *Cross-seed* (re-seed what is already seeded elsewhere
and exists here, file by file after verification), *Lot* (a folder; publishes what is certain — sure work, complete sheet, no
duplicate — and sets the rest « à revoir »; dry run by default). It connects with a **device token** (`drp_`, created per device in the
profile) and talks to qBittorrent, rTorrent/ruTorrent, Transmission or Deluge by their web interface; seedbox credentials, paths and
client contents stay local. It updates itself after verifying the signature; the code is public.

---

## Upload rules by category

*(wiki: Règles d'upload par catégorie, Règles générales)*

Common to **every** upload: private torrent, source tag `DRAUPNIRR`, complete description, right category, **no duplicate**. The **NFO
is mandatory except on films and series**, where Ratatosk writes it. **Archives (ZIP, RAR, 7z) are proscribed**: content is shared as
direct folders and files so that it can be previewed (exception: very many small files, such as resource libraries).

| Category | Rules |
| --- | --- |
| 🎬 **Films & VO** | MediaInfo recommended; **TMDB association mandatory**; NFO optional (written by Ratatosk). Formats MKV, MP4, AVI, ISO (Blu-ray only); codecs x264, x265 (HEVC), AV1. **Forbidden**: CAM, TELESYNC, HDTS, HDCAM, WORKPRINT, watermarked releases (except HDTV captures). Resolution in the name, **never an upscale**. **VO = no French track (neither audio nor subtitle)** |
| 📺 **Séries** | Same as films, plus the **`SxxExx`** marker (or `S02 COMPLETE` for a finished season). **Forbidden**: uploading episode by episode a season that is already complete (allowed for a season still airing) |
| 🎵 **Musique** | Lossless FLAC, ALAC, WAV, CD quality at least (16 bit / 44.1 kHz); lossy MP3 320 kbps or V0, AAC 192 kbps at least. **Forbidden**: transcodes (MP3 → FLAC, bit-rate upscale) |
| 💿 **Logiciels** | **VirusTotal link mandatory** — without a report Ratatosk refuses the upload; the link is the **file** report (`virustotal.com/gui/file/…`), not a URL report. Every executable goes through a moderator. **Forbidden**: malware, ransomware, miners, adware (immediate ban) |
| 🎮 **Jeux** | Complete, working games, no malware; platform as a tag `[Win] [Mac] [Linux]`. Prefer DRM-free (GOG, Itch.io) or Scene; trusted repacks only (FitGirl, DODI). Readme / instructions mandatory; VirusTotal link mandatory as soon as an executable is present (installer, crack, patch), and a moderator reads it before publication. **Forbidden**: unofficial mobile games, downloaders, fake cracks |
| 📚 **Livres** | Formats EPUB (preferred), PDF, CBZ/CBR, MOBI; state the source: `RETAiL`, `SCAN` or `HYBRiD`. **ISBN mandatory** (10 or 13 digits, hyphens and spaces tolerated, check digit verified, stored as ISBN-13, indexed in both forms; it fetches the cover). **Forbidden**: unreadable scans |
| **Coffrets de films** | The TMDB association stays mandatory: a box declares **every work it holds**, the first is the anchor |

« Un doute ? Uploade proprement : au pire la modération te fera un retour. » No one is sanctioned for a good-faith upload.

General rules (wiki: Règles générales): no malware, no hacking or phishing (immediate ban; report bugs to the staff), no doxxing, no
scams or fakes, **one account per person** (a multi-account closes every linked account), **no ratio cheating** (RatioMaster, modified
clients, anything inflating the upload — counted at the source, a permanent ban), zero tolerance for harassment and hate speech,
respect for the moderators. Sanctions range from a warning to a definitive ban.

---

## Nomenclature

*(wiki: Nomenclature des fichiers, and its six sub-pages)*

A release name follows the scene convention: words separated by dots, no spaces, no accents. **For a film or a series nobody types the
name**: Ratatosk writes it from the technical sheet, verifies it on the real file and corrects it if it finds otherwise. The name
format and the allowed values below describe what it produces. **For the other categories (music, software, games, books) the
name stays the member's.** Proscribe everywhere: spaces and accents, parasitic files (`Thumbs.db`, `.DS_Store`), useless archives, executables
outside software and games.

### Films (also documentaries, animation, concerts, shows, VO — the same format, only the category changes)

```text
Title.Year.[Edition].Language.Resolution.[Source].[BitDepth].[HDR].AudioCodec.Channels.VideoCodec-Group
```

Square brackets are optional. Examples: `The.Dark.Knight.2008.MULTi.VFF.1080p.Bluray.10bits.HDR10.TrueHD.Atmos.7.1.x265-DRAUPNIRR`,
`Inception.2010.FRENCH.1080p.WEB.DL.EAC3.5.1.x264-GRP`, `Dune.Part.Two.2024.TRUEFRENCH.2160p.UHD.Bluray.10bits.DV.HDR10.TrueHD.Atmos.7.1.x265-GRP`.

**The vocabulary is closed**: a value outside the list is refused rather than copied. Fields are written in the format's order, from the
most specific to the most general (`REMUX` before `Bluray`, `DTS-HD MA` before `DTS`, `WEB-DL` before `WEB`).

| Field | Required | Allowed values |
| --- | --- | --- |
| Language | yes | `MULTi.VFF` · `MULTi.VFQ` · `MULTi.VFI` · `MULTi.VF2` · `MULTi` · `TRUEFRENCH` · `VOSTFR` · `FRENCH` · `VFF` · `VFQ` · `VFI` · `VF2` · `ENGLISH` · `VO` |
| Resolution | yes | `2160p` · `1080p` · `720p` · `576p` · `480p` · `SD` |
| Video codec | yes | `x265` · `H265` · `x264` · `H264` · `AV1` · `XviD` |
| Audio codec | yes | `TrueHD.Atmos` · `EAC3.Atmos` · `Atmos` · `TrueHD` · `DTS.HD.MA` · `DTS.X` · `DTS.HD` · `DTS` · `EAC3` · `AC3` · `FLAC` · `AAC` · `Opus` · `MP3` |
| Channels | | `7.1` · `5.1` · `2.0` · `1.0` |
| Source | | `COMPLETE.UHD.Bluray` · `COMPLETE.Bluray` · `COMPLETE.DVD` · `HDLight` · `UHD.Bluray` · `Bluray.Remux` · `Bluray` · `BDRip` · `WEB.DL` · `WEBRip` · `WEB` · `HDTV` · `DVDRip` (the slot table adds `Bluray.4KLight`) |
| HDR | | `DV.HDR10+` · `DV.HDR10` · `HDR10+` · `DV` · `HDR10` · `HLG` · `HDR` |
| Bit depth | | `12bits` · `10bits` |
| Edition | | `CUSTOM` · `EXTENDED` · `UNRATED` · `THEATRICAL` · `REMASTERED` · `IMAX` · `HYBRID` · `PROPER` · `REPACK` · `AD` — cumulative, in that order (`CUSTOM.EXTENDED.REMASTERED`); `AD` = audio description |

- **`x265` or `H265`?** `x265` and `x264` name the **software encoder**, `H265` and `H264` the **codec**. Ratatosk tells them apart by the encoding
  library written in the file (which is also how a hardware encode — NVENC, QSV — sold as x265 is spotted). When that library is absent
  (a remux, or a muxer that removed it) it does not decide: the declared value stays, shown unverified.
- **Complete discs (ISO, BDMV)**: a disc image is **not** uploaded in « Films › Film »; it has its own category, **« Films › Disques complets »**
  (and the equivalent in series). `mediainfo` identifies the image's file system and stops there, so **no probe can confirm anything and a
  moderator validates**. Consequences: the **BDInfo report is mandatory** (for a DVD, paste the MediaInfo of the main VOB); the source carries a
  dedicated token (`COMPLETE.Bluray`, `COMPLETE.UHD.Bluray`, `COMPLETE.DVD`); the video codec is `H265` or `H264`, never `x265` or `x264`
  (the disc's stream is carried as is). Example: `Retour.vers.le.futur.1985.MULTi.2160p.COMPLETE.UHD.Bluray.10bits.DV.HDR10.TrueHD.Atmos.7.1.H265-GRP`.
  A **remux in `.mkv`** uploads in « Films › Film », is verified by Ratatosk in minutes, and leaves without moderation.
- **Never**: name a streaming service (Netflix, Disney+…: not a source); upscale (announce 2160p for an enlarged 1080p — Ratatosk reads the true
  resolution and corrects the name); announce a track or an HDR the file does not hold.
- **Box set** (several films in one torrent): the name comes from the saga, with a year range and the marker `COFFRET`:
  `Retour.vers.le.futur.1985-1990.COFFRET.MULTi.VFF.1080p.BluRay.x264-TEAM`. If the files do not share the same characteristics, the name is
  not rewritten and the case goes to human moderation.

### Series (TV series, animated series, manga, shows, sport)

```text
Show.Name.SxxExx.[Episode.Title].Language.Resolution.[Source].VideoCodec-Group
```

`Breaking.Bad.S01E01.FRENCH.1080p.WEB.DL.x264-GRP`, `The.Last.of.Us.S02E03.Endure.and.Survive.MULTi.2160p.WEB.DL.x265-GRP`. `SxxExx` is always
at least two digits (`S01E01`, never `S1E1`); `S01E01E02` (multi-episode) · `S01` (complete season) · `Complete` (finished series); a series with no
seasons numbers only the episode (`E01`). The episode marker is **the one thing no probe can guess of a series**, so it is the member's. The
technical vocabulary is the films'. **Season disc sets** have their own category « Séries › Disques complets » (BDInfo mandatory, a moderator
validates, the season marker is required, the source carries `COMPLETE.Bluray`): `Breaking.Bad.S01.MULTi.1080p.COMPLETE.Bluray.DTS.HD.MA.5.1.H264-GRP`.

TV programmes: `Show.Name.YYYY.MM.DD.Language.Resolution.Source.VideoCodec.Group`. Sport:
`Competition.YYYY.MM.DD.Event.Name.Language.Resolution.Source.VideoCodec.Group`. Never put the channel's name in the title; a channel watermark is
tolerated on HDTV/WEB sources; never upscale.

### Music

- MP3: `Artist.Album.Title.[Type].Source.YEAR-GRP` — LAME 3.100, `-b 320` (CBR 320) for WEB sources, preset V0 (VBR) for physical sources; ID3 v1.1 + v2
  tags mandatory; 44.1 or 48 kHz only.
- FLAC: `Artist.Title.[Type].BitDepth.[KHZ].Source.FLAC.YEAR-GRP` — `BitDepth` `16BIT` · `24BIT`; `KHZ` only outside 44.1 kHz, rounded (`96KHZ`, `88KHZ`,
  `48KHZ`); `Source` `WEB`, `CD` (keep the rip's `.log`) or `VINYL`; `FLAC` in capitals, before the year and the group.
- Podcast: `Show.Name.YYYY.MM.DD.[Episode.Title].Language.Format-Group`.
- Common: `VA` for compilations; `Type` = `OST` · `SINGLE` · `EP` · `LIVE` · `2CD` · `BOOTLEG` · `Deluxe.Edition` · `Remastered`; a two-letter language when not English. No lossy-to-lossy
  transcode. In the wizard the name is computed from the album's tracks and the chosen MusicBrainz edition: the member declares only the source (`WEB`,
  `CD`, `VINYL` — `CD` outright if a `.log` or `.cue` is there), the type and the team. **One album = one torrent**; a discography is published album by album.

### Software, games, books

- Software: `App.Name.vVersion.Platform.[Architecture].[Language]-Group` — `Platform` `Windows` · `Linux` · `macOS` · `Android` · `iOS`; `Architecture` `x64` · `x86` · `ARM64`;
  VirusTotal link mandatory for executables.
- Games: `Game.Name.[Version].[Language].[MULTIx].[Platform]-GRP` (`MULTI8` = `MULTI` plus the number of languages, detailed in the NFO); consoles add `PS4`, `PS5`,
  `XBOX360`, `Switch`, `Wii`…; region tags (`EURO`/`USA`/`ASIA`) are forbidden on PlayStation (region-free); `NTSC`/`PAL` on Xbox/Nintendo if not region-free.
- Books: `Author.Title.[Edition].Year.[Language].Source.[Format].eBOOK-Group` (`Format` if not PDF: `ePUB` · `CBZ` · `MOBI` · `AZW` · `KF8`); comics
  `Title.[Vol.XX].[No.XX].[Date].[Language].Source.COMiC.[Format].eBOOK-Group`; manga `Title.[Vol.XX].[Language].Source.MANGA.[Format].eBOOK-Group`; press
  `Magazine.Name.IssueNo.Year.[Language].Source.MAGAZINE.eBOOK-Group`; audiobooks `Author.Title.Year.[Language].AUDIOBOOK.Format-Group`. `Source` is `RETAiL`, `SCAN` or `HYBRiD`.

---

## Hit & Run

*(wiki: Hit & Run)*

A hit and run is downloading a torrent then disappearing without seeding it. The rule: after **completing** a torrent, **seed it 48 hours
cumulated** (the hours add up, they need not be consecutive). The client announces every ~5 minutes; seed time per torrent is counted
automatically, **server-side** (a client reinstall does not reset it), and shown on the profile.

- A completed torrent under 48 h of seed **and** absent from the swarm for **7 days** is marked H&R on the profile. The mark lifts itself as soon as
  the torrent is seeded again up to 48 h.
- **No automatic sanction exists today**: the staff sees the marks, and an accumulation may limit downloads in the future.
- **Freeleech spares the ratio, not the seed.**
- **One's own uploads**: after publishing a video release, keep it seeding until Ratatosk has passed (it fetches its probe from the swarm). With no
  seeder left, after a few hours a reminder (« Ratatosk attend ta release »), and **the next day an H&R is marked on that torrent**, which lifts itself when the
  release is seeded again — like any other. The verdict timings of the API page read 6 h for the reminder and 24 h later for the strike.

---

## Ratio and economy

*(wiki: Ratio & économie)*

- **Ratio = (upload + shop bonus) / download.** Under **0.4 with more than 5 GB downloaded**, downloading new torrents **may be blocked** — only when the
  enforcement is switched on, which the wiki presents as a toggle, not a permanent state. (`minimumratio` is not emitted per torrent in the captures.)
- **Credits** (the « gouttes »): seeding earns about **0.5 to 3 credits per hour per torrent** (more for a big, rare — 3 seeders or fewer — or older, over 7 days,
  torrent; the **top 10** torrents pay full rate, each further one a bit less); **+25 per approved upload**; missions daily (+10 to +15), weekly (+100 to +150),
  monthly (+500 to +600).
- **Shop**: upload packs **+10 GB (100 credits)**, **+50 GB (450)**, **+200 GB (1600)** — they count in the ratio (`bonus_upload`); personal freeleech **24 h (150)** or
  **7 days (1500)**.
- **Classes**: New → Member → Power User → Elite → Guardian, automatically, by activity (what the member keeps seeding, not the years since registration);
  each rank unlocks invitations and advantages. An invitation is earned by rising in class, not bought.
- **Badges**: automatic milestones (seed hours, uploads, ratio…); never lost.

For the config's `economy` block (DESIGN T-4): `min_seed_time` = 48 h and a ratio floor of 0.4 are the wiki's figures; `minimumseedtime` is also emitted per
Torznab item (172 800 s in every capture).

---

## Requests and bounties

*(wiki: Demandes & primes)*

A request is **a work and a specification**, not a title. It carries the work (chosen on TMDB, with its poster and its season or episode) and a specification
written in the same nomenclature as the releases.

- **Three levels per facet** (languages, resolution, source, video codec, depth, HDR, audio codec, channels, edition): *Indifférent* (not in play), *Souhaité* (a
  preference that breaks ties, refuses nothing), *Exigé* (non-negotiable: a release that does not meet it is not matched). Resolution also accepts « or better »
  (asking 1080p accepts a 2160p). Setting everything to *exigé* is the best way never to get anything.
- **A requirement is proven, not declared**: a required facet validates only if Ratatosk probed it in the media, or confirmed it after a declaration. Writing
  « 2160p DV.HDR10 » in a file name is not enough.
- **The bounty is escrowed, not spent**: credits put on a request leave the balance but stay attached to it; they are paid to whoever fills it, and **returned
  in full** — to the author and to each contributor — if the author cancels, the deadline is reached, or the staff finds the work was already in the catalogue.
  The author of a request cannot fill it nor collect its bounty, and a release already linked to a request cannot fill a second.
- **« Je m'en occupe »**: declaring oneself on a request warns the others, with what one supplies (the source, the encode, an audio track, a remux) and a
  deadline. It is **not a lock**: anyone may publish the same release and is only warned; the bounty goes to the **first confirmed answer**. One may withdraw any time with
  no penalty, extend once, and the deadline frees the request itself.
- **Answering**: publish normally. If the release carries the same work and meets the required facets, it is **proposed automatically** to the request and both
  parties are notified; the wizard shows, as soon as the TMDB work is associated, the open requests waiting for it and the credits at stake. The **author accepts or
  refuses**, with a reason; if they do not answer and every required facet is probed, the proposal is **confirmed automatically after a few days**.
- **A release that was not proposed**: automatic matching misses it as soon as a required facet is missing or could not be probed. Then the uploader proposes it from the request's
  page, or the author keeps it from « Déjà au catalogue » (*Retenir et verser*). A release published after the request by another member can no longer be closed as « already
  available ».
- A French work has no `MULTi.VFF`: its VO is the VF, so a `FRENCH` release answers a `MULTi.VFF` request. A box set fills each of its parts; an unreleased part of a saga
  cannot be requested (the request would expire and the bounty would be lost).

---

## Sagas and box sets

*(wiki: Sagas & coffrets, Documentation API › Sagas et coffrets)*

A **saga** is a TMDB collection (Star Wars, Harry Potter, Back to the Future): the site reflects TMDB, it decides nothing.

- **The three counters of a sheet** are never merged: **completeness** (« 9/9 » — released parts the catalogue holds; an announced sequel is not a gap), **with seeders**
  (« 6/9 » — those that really download), and **upcoming** (announced sequels, with neither download nor request button).
- **Downloading a whole saga**: a `.zip` of every `.torrent` already personalised with the passkey, or directly to a seedbox of the vault. A resolution is offered only if every
  part has it with a seeder, else the batch is mixed (the best release per part). Each part counts as an individual download: the ratio is checked once at entry, but the
  H&R of each torrent runs separately; a 2160p batch can weigh over 100 GB.
- **Publishing a saga**: **one torrent per film** (recommended, the normal form: each film keeps its duplicate detection, its request, its facets; a dead part can be replaced
  alone) — four doors: from the seedbox, by dropping several `.torrent` into the wizard, from the saga's sheet, or **by the API (one call per film)**. Or **a box set** (one
  `.torrent`, several films): accepted but a special case — it declares **every** work it holds, its name comes from the saga (`COFFRET`, a year range), a mixed-characteristics
  box goes to human moderation (not a refusal), and **a box is compared only to boxes with exactly the same films**: it can never replace a single film, nor the reverse.
- **No completeness is required**: publish what you have; the sheet shows « 3/5 » without reproach, and the missing parts become requests others can bounty.

---

## Cross-seed

*(wiki: Créer son torrent; the captures)*

- Every torrent on the site is **private** with the source tag **`DRAUPNIRR`**, so its infohash is its own: a torrent cross-seeded from another tracker is a **new `.torrent`
  with this source tag**, never the original file. The site welcomes cross-seeding, by *adoption* from a registered seedbox or by creating the `.torrent` by hand with source
  `DRAUPNIRR`. File layout is never renamed, and neither are the files after publication.
- **The release-name caveat.** For films and series the **published name is rewritten by Ratatosk** from the media's technical sheet, not taken from the torrent or folder name. The
  same release can therefore exist on draupnirr under a different name. The captures show names of very different styles for one work (`Inception.2010.HYBRID.VOSTFR.…-HiDt`,
  `Inception (2010) MULTi VFF … - QTZ.mkv`, `The Office US`), so no single scene-style name can be assumed.
- **What that means for TorrentMate's search.** The cross-seed engine searches each tracker **by release name** (`registry.search_candidates(item.name, media_type)`) and verifies
  a candidate by fetching its `.torrent` and comparing the file layout. On draupnirr a name search can **miss an identical release**: a false negative that looks like « not on this
  tracker ». The verification step is unaffected (layout is never renamed); only candidate discovery is. The info-hash shortcut does not help either: the hash differs per tracker, so
  `GET /api/torrents/{infohash}` cannot match another tracker's hash. `GET /api/torrents/match?sizes=…` (catalogue releases of exactly these sizes) is the site's own first criterion
  for a cross-seed and a way around, but the DESIGN keeps search by title, so for draupnirr the expectation is a lower cross-seed hit rate than on c411, not an error to chase.
  Before an upload, the same lookup (`GET /api/torrents/{infohash}` → 404) is the site's duplicate check.

---

## The publisher

`personalscraper/api/tracker/draupnirr_publish.py` — `DraupnirrPublisher`, a `TorrentPublisher`, a `CategoryNamer` and a `HashAsker`. **Publish only**: the site documents no
draft, so it is no `DraftKeeper`; it renames nothing (`ReleaseNamer`: Ratatosk does).

| Subject | What it does |
| --- | --- |
| Key | `DRAUPNIRR_API_KEY`, the passkey, as `X-Api-Key`, on a transport of its own (no retry, its own circuit, no tracker health written). The torrent announces with `https://draupnirr.xyz/announce/<passkey>`. A `drp_` device token is refused (`upload_key_missing`): it never opens the announce |
| Guard | `accepts_uploads`, off in `config.example/tracker.json5` |
| Rules | source tag `DRAUPNIRR`; torrent ≤ 10 MB; NFO ≤ 512 KB; description in BBCode, French; `seeds_first` false. The piece sizes are C411's table: the wiki states none (ours) |
| Category | movies → `films-film`; the other film kinds (animation, documentary, stand-up, theatre) → `films`; every series kind → `series`. A **disc image** (`COMPLETE.Bluray`, `COMPLETE.UHD.Bluray`, `COMPLETE.DVD`, `BDMV`, `ISO`) has its own category, whose slug is not stated: `category_unknown`. (`S01.COMPLETE` is a series marker, not a disc.) A **`VO`** release is refused as well: `vo` **is** a stated slug, but the wiki does not say whether it also takes VO series, so none is sent there until the operator rules: `category_unknown` |
| Medium | the work's TMDB id is **mandatory** on films and series (`medium_unidentified`): `meta[tmdb_id]`, `meta[tmdb_type]` (`movie` or `tv`). A series with no season is `kind_unsupported` |
| What is sent | `torrent`, `category`, `description` + `description_format=bbcode`, `mediainfo` when read, `nfo` when the release has its own (never the report passed off as one), `meta[tmdb_id]`, `meta[tmdb_type]`, `meta[poster_url]`, `meta[episode]` for a series, `meta[facets][source]` when the release's source is a word of the closed vocabulary, `meta[facets][group]` when the name ends with `-GROUP` |
| What is not | `meta[work_title]` (the library holds no title of the work, and a guessed one would be wrong; the wiki says that without it the canonical name cannot be written and the release keeps the name of its `.torrent`, which is ours), `meta[year]`, `meta[tags][]`, `meta[isbn]`, `meta[virustotal]`, the collection fields (a film is sent alone), any anonymity (none exists) |
| Answer | 2xx with an object: `id` (an opaque sqid) and `infohash` read when well-formed, the rest ignored; 2xx not understood: accepted with nothing read. 4xx (401, 403, 422, 429): `Refused` with the `error` words, cleaned; no connection: `NotSent`; timeout, 3xx, 5xx: `Unanswered` |
| Question by hash | `GET /api/torrents/{infohash}`: **200** with a status `approved` or `pending` → listed; **404** → the site has none; any other status or shape is not understood (an exception proves nothing) |
| The site's torrent | `fetch` downloads `/api/torrents/{id}/download` with the key in the header; it is called only when the answer's hash is not ours. The site does not rewrite the torrent, so it normally is not |

---

## What the wiki does not say

The following are **not** in the wiki as read on 2026-12-21; this document does not say them and the publisher guesses none of them.

- The **exact list of category slugs** and sub-category slugs. Only the families (`films` · `series` · `vo` · `musique` · `jeux` · `logiciels` · `livres` · `formations` ·
  `impression-3d` · `autres`) and one sub-category (`films-film`) are written. Whether `vo` also holds a VO series, whether a VO film is refused in `films`, the slugs of
  « Disques complets », « Documentaire », « Animation », « Série TV » and the like: unread. `GET /api/categories` answers 401 without a key.
- Whether a **top-level slug** (`films`, `series`) leaves the release without sub-category or lets the site choose one.
- A **piece-size table**, a bound of the **MediaInfo report**, and whether the 10 MB and 512 KB are decimal or binary multiples.
- The **words, key and status of a duplicate refusal**: only « 422 `{"error": "<reason>"}` ».
- Whether the **question by hash** (`GET /api/torrents/{infohash}`) shows the uploader's own release **while it is quarantined or `pending`**: the wiki says a quarantined release is
  invisible to *other members'* API and that the author can reach it, and that `awaiting_validation` « is not yet exposed by the read API ». The publisher treats a 404 as « no answer »,
  never as a refusal.
- The **values `status` takes** beyond `approved` and `pending`.
- Who may upload, from which rank an upload skips moderation (the `requires_moderation` flag of each category says it per category), and any daily upload limit.
- The exact text and number of the **notifications**, and the **Ratatosk reminders' delays** beyond the 6 h / 24 h of the API page and the « few hours » / « next day » of the
  Hit & Run page, which are not worded identically.
- The shop's prices: the wiki's own two figures differ (see § Reads).

---

## Errors, in short

| Symptom                                   | Cause / fix                                                                    |
| ----------------------------------------- | ------------------------------------------------------------------------------ |
| Torznab 200 with `<error code="100"/>`    | Wrong key.                                                                      |
| JSON 401 `invalid api key`                | Wrong or revoked key; a rotation kills the old value at once.                   |
| Download 403 `ratio too low`              | Account ratio under the floor — see Ratio and economy. Not an API fault.        |
| Download 403 `awaiting media verification`| The release is quarantined by Ratatosk. Retry later.                            |
| Upload 403 `uploads disabled`             | Uploads are suspended globally.                                                 |
| Upload 422                                | A field missing, or a pipeline violation (duplicate, not private, source tag absent); read `error`. |
| `429`                                     | A bucket is exhausted; back off.                                                |
| `404` on `/api/torrents/{id}`             | Unknown torrent — which is also how the site tells you « safe to upload ».      |
| `422` on `/api/torrents/{id}`             | Malformed id (a numeric id is refused).                                         |
| Old `.torrent` stops announcing           | The passkey was rotated; re-download.                                           |
| A torrent stays at 0 %                    | Almost never the tracker's fault: nobody can open a connection (port forwarding, CGNAT, firewall — « Être joignable »). |

Reachability (wiki: Être joignable): a BitTorrent connection must be initiated by someone; two unreachable peers never meet. Forward a fixed listening port (TCP and UDP),
open it in the local firewall, or ask the operator for a dedicated IPv4 / use a VPN with port forwarding if behind CGNAT. **Never expose the client's web interface to the Internet**:
whoever reaches it drives the downloads, reads the disk paths and gets the `.torrent` files, hence the passkey. Ratatosk's probe works from behind a NAT, since the uploader's client calls the bot.

Seedbox vault (wiki: Clients, passkey & API): qBittorrent, Transmission and Hydra can be driven from the site's vault (credentials encrypted by the member's master password); the vault's
*Test* button validates access. IRC announces are in a stable format (`[NEW] [Films] <name> | <size> | Freeleech | <url>`).

---

## Not in this repo

- No secret of any kind: this document quotes **no** passkey, API key or announce URL carrying one.
- Samples: `docs/reference/_samples/draupnirr/` — `caps.xml`, `error-auth.xml`, `search-movie.xml`, `search-tv.xml` and the `index.json` listing request, status and auth of each; recorded
  2026-10-04 by `scripts/capture-tracker-sample.py draupnirr`, every `apikey=` replaced by `REDACTED`. They are the fixtures `tests/unit/test_draupnirr_client.py` parses, and the
  evidence behind the quirk verdicts above. `account-stats.json`: `GET /api/me`, recorded 2026-12-03, allow-listed figures only.
- **Not captured yet**: every JSON endpoint other than `GET /api/me`, and any upload, analysis or quarantine answer.
