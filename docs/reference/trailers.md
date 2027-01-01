# Trailers Reference

Trailer discovery, download, placement, state and the CLI commands.

## Overview

The trailers feature discovers and downloads trailers for the media of the staging area. It runs as step 8 of 9 of the
pipeline, between verify and dispatch (`personalscraper/trailers/`, step in `trailers/step.py`).

It is off by default (`trailers.enabled = false`).

### Which addresses are tried

`TrailerFinder.candidates` names them one by one, each asked for only once those before it failed:

1. What TMDB `/videos` holds, in each language of `languages`, then in the medium's original language: the trailers
   (official first), then the teasers. A clip, a featurette or a making-of is not a trailer. A medium known by TVDB or
   IMDb alone has its TMDB id asked first. TMDB says neither what a video is called nor how long it is, and files under
   « trailer » reviews, prize speeches and whole films: each is judged once read, before anything of it is downloaded
   (`TrailerFinder.refusal`). It is refused outside 20 seconds to 5 minutes, on a word that says it is something else, or
   when it neither calls itself a trailer nor bears the medium's title; another language, another script or another year refuses nothing.
   One that bears none of the medium's titles, in any language, is refused when TMDB knows another film or show by the very
   name it gives (« Blue Planet II » listed under « Planet Earth II »).
   A word of the medium's own title, in any language TMDB knows it by, is not held against it. TMDB not answering that is
   an outage: the medium is asked for again, never recorded without a trailer.
   Of 96 media TMDB lists a video for (2026-12-30), 13 had such an entry first: 11 now get their real trailer, 2 go on
   to the search.
2. The uploads a YouTube search answers, with the medium's title, then its original one. The search goes through the
   YouTube Data API with `YOUTUBE_API_KEY`, else through yt-dlp. An upload is taken only when it is the medium's trailer
   (`discovery/upload_judge.py`): the title stands whole, the year agrees, it calls itself a trailer, it is no review,
   reaction nor fan edit, and it lasts from 20 seconds to 5 minutes. Without a year in the upload, the title must have
   three words, or two that no other film or show of TMDB bears. Two media of the same title and year cannot be told
   apart there.

A YouTube Short or a video taller than wide is never a trailer, whoever names it: it is read, not downloaded, and a
medium that has only those has none. One refused, private or removed goes to the next; six at most, and none is started once a medium has taken 180 seconds.
A source that did not answer (the network, a timeout, a status, an open circuit) is a trailer to come, tried again later,
never « no trailer », and no item in error. Anything else raised is a crash of the application: an item in error.

Vimeo entries of TMDB are followed. TVDB's trailers add nothing: measured on 30 media, every one was on YouTube and
already held by TMDB.

### Which trailers a medium already holds

One rule, `find_trailer` in `core/media_types.py`, answers every reader: the download, the scan, the audit, the purge, the
sheet, the owed work, a replacement, a correction. A film's trailers are the videos at its folder's root whose name ends
with `-trailer`, whoever wrote them (v0 wrote `{title}-trailer` and `{folder} - trailer #1 -trailer`, several to a film),
the film's own video excepted; a show's are the files of its `Trailers/` folder, in either case. None is renamed. A film
replaced by a copy without a trailer keeps them all. A folder corrected into another medium keeps none: those the
application wrote are removed, the others are moved out with the former sheet, and come back when asked.

### Refusals

- **403 on the data**: it comes and goes on the same video (five refused in one night all came at the next try). The
  address is extracted afresh and tried once more, inside the same 180 seconds.
- **« Not a bot », 429**: said to the machine, not to the video. Every trailer pauses (`youtube_pause.json` beside the
  state file) for 15 minutes, then 1, 6 and 24 hours if it lasts; the first trailer that comes ends it. The media met
  meanwhile are `deferred`, their attempts not spent. Nothing here tries to pass as someone else.
- **Private, removed, age-restricted**: that video's own.

### Keeping yt-dlp current

YouTube outgrows an old yt-dlp. Dependabot opens its update every week in a pull request of its own, checked by CI
(`.github/dependabot.yml`). The scripts that solve YouTube's challenges (`yt-dlp-ejs`) are updated with it: each yt-dlp
names the version it runs, and refuses another one. They are run by the first JavaScript runtime found on the PATH (deno,
node, bun or quickjs). The extra `yt-dlp[default]` is not installed: it brings a GPL package trailers have no use for.
The supervisor says once, when it starts, if the scripts or a runtime are missing (`trailers_solver_missing`), and if there is no `YOUTUBE_API_KEY` (`trailers_youtube_api_key_missing`).
When fewer than 60 % of the media tried in the last 7 days (8 at least) got their trailer, one ERROR line a day says it,
`trailers_mostly_refused`, with the causes: the health check reports and pushes the log's errors. A vertical trailer already in the library is named in a
warning when the supervisor starts (`trailers_vertical_in_library`); `trailers remove-vertical` moves it out.

### What the journey says

A filing never waits on its trailer nor fails for it. When none came, the medium's journey reads « bande-annonce
récupérée : en attente », and the run's trailers step « skipped »
with its reason (`step.trailers.missing`): why none came, and when it is asked for again, as the hourly retry last left it
(`owed.cause`: a silent source is `unanswered`, a full disk `blocked`, neither is a failed download). A film and a show may
bear one number: the journey's kind tells them apart, and one that cannot be told is still said to be asked again. Once
the trailer is there the step reads as done, with no reason.

### Where yt-dlp works

yt-dlp works in a folder of its own under the system's temporary directory (`tm-trailer-*`), removed on every way out:
its fragments, `.part` files and unmerged streams never reach the media folder. The media folder receives the finished
trailer alone, created exclusively: a file already at the trailer's place is never overwritten.

## Configuration

All keys sit under `trailers` in `config/trailers.json5` and are strict (an unknown key is refused). Most have defaults
(`personalscraper/conf/models/trailers.py`); `config.example/trailers.json5` shows the minimal set.

### Top-level keys

| Key | Type | Default | Description |
| --- | --- | --- | --- |
| `enabled` | bool | `false` | Master switch. |
| `languages` | list | `["fr-FR", "en-US"]` | TMDB video languages, in the order they are tried. |
| `search_query_format` | str | `"{title} {year} bande annonce"` | YouTube search query; placeholders `{title}`, `{year}`. |
| `state_file` | str | `paths.data_dir/trailers_state.json` | Path of the state JSON. |
| `retry_after_days` | list | `[1, 7, 30]` | Back-off ladder, in days, after a failed attempt. |
| `fallback_youtube_search` | bool | `true` | Search YouTube once every TMDB video failed. A medium with none is always searched. |

### trailers.filters

| Key | Type | Default | Description |
| --- | --- | --- | --- |
| `min_file_size_bytes` | int | `102400` | Smallest valid trailer (100 KiB). |
| `max_filesize_mb` | int | `500` | Hard cap handed to yt-dlp. |
| `allowed_extensions` | list | `["mp4","mkv","webm"]` | Extensions the audit accepts (lower-case, no dot). |

### trailers.ytdlp

| Key | Type | Default | Description |
| --- | --- | --- | --- |
| `format` | str | `bestvideo[height<=1080]+bestaudio/best[height<=1080]` | yt-dlp format selector. |
| `socket_timeout_sec` | int | `30` | Socket timeout. |
| `retries` | int | `3` | Retries on a transient error. |

### trailers.step

| Key | Type | Default | Description |
| --- | --- | --- | --- |
| `max_duration_sec` | int | `1800` | Time budget of the step (30 minutes). |

### trailers.circuit_breakers

The breaker of the YouTube calls, apart from the TMDB breaker the scraper uses.

| Service | `errors_threshold` | `cooldown_sec` |
| --- | --- | --- |
| `youtube` | 5 | 3600 (60 min) |

### trailers.youtube_api

| Key | Type | Default | Description |
| --- | --- | --- | --- |
| `daily_quota_units` | int | `10000` | The daily quota Google allocates. |
| `search_list_cost_units` | int | `100` | Quota cost of one `search.list` call. |

### trailers.seasons

Opt-in discovery per season, off by default (most shows have no season-level trailer on TMDB): `enabled` (bool, `false`).

### trailers.library_check

Library-aware idempotence per media type: `movies` (`false`: films are rarely ingested again) and `tv_shows` (`true`: new
episodes arrive often).

### trailers.pipeline

| Key | Type | Default | Description |
| --- | --- | --- | --- |
| `skip` | bool | `false` | The same as `--skip-trailers`. |
| `continue_on_error` | bool | `false` | The same as `--continue-on-trailer-error`. |

## Environment Variables

| Variable | Required | Description |
| --- | --- | --- |
| `YOUTUBE_API_KEY` | optional | YouTube Data API v3 key. Without it only the yt-dlp search runs. |
| `YOUTUBE_COOKIES_FILE` | optional | Path of a Netscape cookies file (mode 600). |
| `YOUTUBE_COOKIES_FROM_BROWSER` | optional | Browser name for `--cookies-from-browser` (for instance `chrome`). |

`YOUTUBE_COOKIES_FILE` wins over `YOUTUBE_COOKIES_FROM_BROWSER`. Keys live in the environment's `.env`, never in a config
file.

## Pipeline Step

Step **8** of 9. The step blocks the run only on a catastrophic failure (status `error`) unless
`--continue-on-trailer-error` is given; per-item failures (status `partial`) never block dispatch.

- `--skip-trailers`: skip the step for this run.
- `--continue-on-trailer-error`: go on to dispatch when the step errors.

The time budget is `trailers.step.max_duration_sec`.

## After the filing

A medium filed without its trailer is asked for again, in its library folder, by the hourly `owed-retry` job: the dates, the
ladder and the locks are in [`maintenance.md`](maintenance.md) « What the filed media still miss ». The state file below only
paces the pipeline's own tries: the job clears a medium's entry before each of its own.

## CLI Commands

All of them are under `personalscraper trailers`.

### trailers scan

Dry run: lists the media without a trailer. Options: `--disk`, `--category`, `--since YYYY-MM-DD`, `--limit N`,
`--level show|season|both`, `--season N`, `--no-refresh`. Exit codes: 0 (ok), 2 (a bad `--since` date or `--level`).

### trailers download

Discovers and downloads the missing trailers. Options: `--dry-run`, `--disk`, `--category`, `--since`, `--limit`,
`--level`, `--season`, `--no-refresh`. Exit codes: 0 (ok, or no error), 1 (a download error), 2 (a bad `--since`,
`--level` or `--season`).

### trailers audit

Audits the trailer files that exist (size, extension, a picture taller than wide, and with `--deep` an ffprobe pass). Options: `--disk`,
`--category`, `--deep`, `--since`, `--level`, `--season`, `--no-refresh`. Exit codes: 0 (all valid), 2 (a functional check
failed, or a bad argument), 4 (an ffprobe error).

### trailers remove-vertical

No trailer rather than a vertical one: takes out of their folders the vertical trailers `trailers audit` names. A trial
that lists each one, unless `--apply` is given. The index names the candidates; each is then read again from its file
(`ffprobe`: size, pixel shape, rotation), and only one shown taller than wide goes. A doubt keeps it, said « unknown »:
a shape that cannot be read, a folder that cannot be listed, a video named `…-trailer` that is not proved to be beside
its film. A file the index reads as wide is not looked at, even one a rotation shows upright.

It is not deleted: it moves to its disk's kept place (`.torrentmate-kept/`), one journal line each, where the
maintenance page's quarantine gives it back (under its own name
or a free one: no trailer in place is moved or removed) or deletes it (the space is freed by that deletion only). The
journal names the command line (`cli`) and « vertical trailer », never a correction. The other
trailers stay, and so does every other file. The folder is held as by the hourly job: a writer of the library, a journey
or another act on it leaves it (« folder in use »). The index is told at once, and what the
hourly job kept of the medium's trailer is forgotten, its tries spent included.

The hourly `owed-retry` job then asks for a trailer where none is left, at its next whole look (once a day). A season is
owed one while its `Saison NN/Trailers/` folder is there and holds none, whatever `trailers.seasons.enabled` says: the
command leaves that folder, so deleting it ends the debt. A vertical video found again is refused at download.
Exit codes: 0, 1 when one that should have gone did not (in use, refused by the sandbox, or not movable).

### trailers purge

Removes the orphan trailers, those whose media's video is gone, on the disks and in the staging's movie and show folders.
**A doubt deletes no video.** The folder is asked, never a name alone (`core/clips.py`, `judge_videos`), by every act that
deletes or moves away a video named as a trailer, a sample or an extra: the purge, the removal of the library's leftover
folders and of the lesser copies, the staging's samples and emptied release folders, the sort, a correction. Such a video
is a clip:

- in a `Trailers/` folder, or in a `Sample/` one under 100 MB;
- beside its film: a trailer named after the film or the folder at any size, any other up to 500 MB; a sample or an extra
  under 100 MB;
- with no film left, only when it is named after the folder and under 100 MB (`{title}-trailer`, punctuation and accents
  aside), or `{folder} - trailer #1 -trailer` at any size.

An episode number makes an episode, unless another video holds that episode. Any other may be the film: it stays with the
rest of its folder and the purge lists it, « left: may be the film », on a trial as on a real run. A folder that cannot be
read is said too, and nothing of it goes. Options: `--dry-run`, `--disk`, `--since`,
`--include-state`, `--level`, `--season`. Exit codes: 0 (ok), 1 (error), 2 (a bad `--since`, `--level` or `--season`).

### personalscraper run flags

| Flag | Description |
| --- | --- |
| `--skip-trailers` | Skip the trailers step entirely. |
| `--continue-on-trailer-error` | Go on to dispatch even when the trailers step has errors. |

## State File

The file is `trailers_state.json` in the data folder (`paths.data_dir`, or `trailers.state_file`). It is an **attempt
ledger**: it records failures, cooldowns and bot detections, never a claim that a trailer exists. The filesystem is the
truth for existence: a successful download, or the detection of a trailer already on a disk, clears the entry.

### Composite key format

| Pattern | Example | When |
| --- | --- | --- |
| `movie:tmdb:{id}` | `movie:tmdb:550` | A movie with a TMDB id. |
| `tv:tmdb:{id}` | `tv:tmdb:1396` | A show's trailer. |
| `tv:tmdb:{id}:season:{N}` | `tv:tmdb:1396:season:2` | A season's trailer. |
| `manual:{hash}` | `manual:abcd1234…` | No TMDB id: a SHA-256 of the normalised title, the year and the type. |

### TrailerStatus values

| Value | Meaning |
| --- | --- |
| `no_trailer_available` | No usable URL found; carries a cooldown. |
| `bot_detected` | YouTube refused the machine, or the trailers were paused for it; no attempt spent. |
| `http_error` | An HTTP error (403, 404); respects `retry_after_days`. |
| `ytdlp_error` | A generic yt-dlp failure; respects `retry_after_days`. |
| `skipped_by_filter` | Excluded by a configured filter. |
| `orphan` | The media folder is gone; set by `trailers purge`. |
| `downloaded`, `already_present_on_disk` | Legacy: no longer written. Kept so an older state file still loads; the garbage collector reclaims a legacy `downloaded` row. |

### Retry policy

- An entry whose `next_retry_at` is in the future is skipped.
- `bot_detected` has no cooldown of its own: the pause of all the trailers stands for it.
- An entry with no `next_retry_at` is never skipped: the disk is asked.

## Placement Convention

Plex-conformant naming, which depends on the media type:

**Movies** (Plex local media assets, flat): `{media_dir}/{media_name}-trailer.{ext}`, for instance
`Fight Club (1999)/Fight Club (1999)-trailer.mp4`.

**TV shows, show level** (the Plex TV series agent's extras, subfolder only): `{show_dir}/Trailers/{show_name}.{ext}`,
for instance `Breaking Bad (2008)/Trailers/Breaking Bad (2008).mp4`.

**TV shows, season level** (opt-in, `trailers.seasons.enabled`): `{show_dir}/Saison {NN}/Trailers/{show_name} - Saison
{NN}.{ext}`.

The Plex TV series agent requires the `Trailers/` subfolder for show and season extras: the flat `-trailer` suffix at
those levels produces an unrecognised orphan video in Plex. Accepted extensions, in priority order: `.mp4`, `.mkv`,
`.webm`. The NFO's `<trailer>` tag is filled with the YouTube URL, as a remote-trailer fallback for Plex and Kodi.

**Two spellings on disk.** Plex matches the subfolder name without regard to case, and a library written by an earlier
release holds a lowercase `trailers/` (with file names such as `{show} - Saison 1 - trailer.{ext}`, some with no
extension at all, a yt-dlp artefact). Plex serves that layout, so it needs no migration. The storage volumes may be
case-sensitive, where the two spellings are two folders, while the staging volume may not be, so a presence check must
not depend on the filesystem. `core.media_types.find_trailer_in_media_dir` is the single rule, shared by the download
decision, the derived `trailer_found` attribute (`core.completeness`), `trailers audit` and the orphan collector: a file
answers when it is neither a sidecar nor an interrupted download, and a name with no extension is not a sidecar (the size
floor keeps junk out). Every **write** stays canonical.

### Library-aware idempotence

With `trailers.library_check.tv_shows = true` (the default) the orchestrator asks the index once, before it processes
the TV items (`TrailersOrchestrator._build_library_index`). A show
that is already indexed and has a valid trailer on a disk is marked and no network call is made. The movie check is off
by default.

## Security

- A cookies file must be mode 600: yt-dlp refuses looser permissions.
- `.env` is never committed. `YOUTUBE_API_KEY` and the TMDB token belong in `.env` only.

## ToS Note

Downloading YouTube content is a grey area under YouTube's terms of service (section 5). Personal offline viewing only:
do not redistribute downloaded trailers.

## Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| Many `bot_detected` items | Rate limiting, or expired cookies | Refresh `YOUTUBE_COOKIES_FILE`. |
| Quota exhausted | The daily API limit | Wait a day, or raise `youtube_api.daily_quota_units`. |
| yt-dlp format errors | An outdated yt-dlp | Upgrade yt-dlp (`uv sync` takes the locked version). |
| `ffmpeg` not found | A missing dependency | Install ffmpeg. |
| Trailer placement fails on NTFS | A long file name | Keep the folder name within 255 characters. |
| State file locked | A concurrent process | Wait for it to finish. |
