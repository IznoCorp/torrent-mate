# User Manual

How to use TorrentMate day to day: the pipeline that triages the downloads, the library tools, the automatic acquisition and
the interface. It is a guide by task: the reference of every command is [`commands.md`](commands.md), the installation is
[`INSTALLATION.md`](INSTALLATION.md), the configuration keys are [`CONFIGURATION.md`](CONFIGURATION.md), and how the
processes are deployed is [`operations.md`](operations.md).

## The pipeline

```
completed torrents  →  staging  →  storage disks
                  personalscraper run   (9 sequential steps)
```

| # | Step | What it does |
| --- | --- | --- |
| 1 | `ingest` | Copies the completed torrents of the download client into the ingest folder of the staging area; what was already ingested is skipped. |
| 2 | `sort` | Sorts the files into the category folders and sanitises their names. |
| 3 | `clean` | Re-cleans the folder names and removes fuzzy duplicates. |
| 4 | `scrape` | Fetches the metadata and the artwork from TMDB and TVDB, writes the `.nfo` files, renames the episodes. |
| 5 | `cleanup` | Removes the empty folders the earlier steps left. |
| 6 | `enforce` | Sanitises the file names and validates the structure; it removes `.DS_Store` files inside the staging items only, never on the disks. |
| 7 | `verify` | The quality gate before dispatch: valid NFO and ids, artwork, naming. Fixes what it can, blocks what it cannot. |
| 8 | `trailers` | Downloads the trailers. Off by default; see [`trailers.md`](trailers.md). |
| 9 | `dispatch` | Files the verified media on the right disk: a movie replaces the one already there, a show merges into its folder, a new title goes to the disk with the most free space ([`storage.md`](storage.md)). |

**The golden rule:** run a step with `--dry-run` first, read the output, then run it again without. Every step supports it.

Run the whole pipeline with `personalscraper run`, or a step at a time (`personalscraper ingest`, `sort`, and so on) when
something needs watching. In a deployed environment the supervisor starts the runs itself (when a download completes, and
as a safety net), and `personalscraper run` then asks it through its queue and follows the run; see
[`commands.md`](commands.md#run).

The global options go before the command: `-v`, `-q`, `--version`, `-c/--config PATH`, `-f/--format rich|plain|json`.

### The staging layout

The staging area is the folder `paths.staging_dir`; its sub-folders come from `staging_dirs` in `config/patterns.json5`,
never from the code. A folder is named `<id as three digits>-<NAME IN CAPITALS>`. The shipped template:

| id | name | file type | Folder |
| --- | --- | --- | --- |
| 1 | movies | movie | `001-MOVIES` |
| 2 | tvshows | tvshow | `002-TVSHOWS` |
| 3 | ebooks | ebook | `003-EBOOKS` |
| 4 | audio | audio | `004-AUDIO` |
| 5 | apps | app | `005-APPS` |
| 6 | android | app | `006-ANDROID` |
| 97 | temp | the entry for new downloads (`role: "ingest"`) | `097-TEMP` |
| 98 | autres | other | `098-AUTRES` |

**The movie and show folders alone are watched.** A folder you drop in `001-MOVIES` or `002-TVSHOWS` is taken up by itself.
Anything you keep elsewhere (games, disc images, books, music, installers, a folder of your own) is never renamed, cleaned,
moved nor shown as on its way, even when it holds a video. A film left in `097-TEMP` or `098-AUTRES` therefore waits: put it,
in a folder of its own, in `001-MOVIES` or `002-TVSHOWS`. A download the application takes itself and recognises as neither a
film nor a show is told in « À traiter »; « Abandonner » closes its card and leaves the files where they are; when a request
brought it, another release is searched.

Exactly one entry carries `role: "ingest"`: the entry point of new downloads. Paths of the staging area and of the disks may
contain spaces: always quote them in a terminal.

### Naming

How the movie and show folders, the episodes, the artwork and the trailers are named, and which characters are removed, is
in [`naming.md`](naming.md). Movies are scraped from TMDB and shows from TVDB; the two families are never mixed in a match
([`external-ids-flow.md`](external-ids-flow.md)).

### When the scrape cannot decide

- **Resolve it by id.** A scrape that cannot choose leaves a pending decision (the interface lists them). Resolve one from
  the interface, or by hand:

  ```bash
  personalscraper scrape-resolve "<staging folder>" --provider tmdb --id 550
  personalscraper scrape-resolve "<staging folder>" --provider tvdb --id 275274
  ```

  It scrapes the folder by that id, writes the NFO and the artwork, renames, and marks the decision resolved. A movie needs
  `--provider tmdb`. Exit codes: 0 resolved, 1 a scrape error, 2 a bad configuration or no pending decision, 3 the lock is
  busy.
- **Fall back to MediaElch.** If neither finds the title, MediaElch, a desktop application, can fetch the metadata by hand
  and save the `.nfo` into the staging folder; the next steps carry on from there.

## The library

The index of what the disks hold is `library.db` ([`indexer.md`](indexer.md)). The usual tasks:

| I want to | Command |
| --- | --- |
| Index the disks (the first time, or after a manual change) | `personalscraper library-scan` (or `library-index --mode quick` for a fast pass) |
| See the state of the last scan | `personalscraper library-status` |
| Check the health of the index | `personalscraper library-doctor` (exit 0 when healthy) |
| Find divergences between the index and the disks | `personalscraper library-reconcile` (read-only), then `library-repair` |
| Clean `.actors/` folders, empty folders and junk on the disks | `personalscraper library-clean` (a preview), then `--apply` |
| Check the NFOs, artwork and naming of what is filed | `personalscraper library-validate` |
| Re-scrape what is broken | `personalscraper library-rescrape --dry-run` |
| Fill the missing cross-provider ids and ratings | `personalscraper library-backfill-ids` ([`external-ids-flow.md`](external-ids-flow.md)) |
| Search or show an item | `personalscraper library-search "<query>"`, `library-show <id>` |
| Re-index a folder I renamed or moved by hand | `personalscraper library-refresh-path "<folder>"` |

The data repairs (`library-fix-*`, `library-dedup-titles`, `library-merge-duplicate-items`, and others) print what they
would change and write only with `--apply`. After a long outage of a provider, run `library-backfill-ids` again: it only adds.

## Acquisition

Follow a series, and the system looks for its aired episodes, searches the trackers and adds the best torrent; the finished
download then enters the pipeline like any other.

```bash
personalscraper follow add --tvdb 121361 --title "<title>"
personalscraper follow list
personalscraper follow detect --dry-run   # what would be wanted
```

`search` and `grab` are the next two passes ([`commands.md`](commands.md#acquisition)); under the supervisor all three run on
their schedule ([`operations.md`](operations.md#scheduling)). Trackers are enabled in `config/tracker.json5` with their
credentials in the environment's secrets file; the ranking of the results is `config/ranking.json5`; the seeding obligations
of each tracker (ratio, minimum seed time, hit-and-run) are the `economy` block of its entry. A torrent marked `seed-pure`
is left alone by the triage.

## The interface

TorrentMate's interface is served by `personalscraper web` behind a sign-in, at the environment's public address. You sign
in with Plex; the Plex server's owner is the first Admin and gives the others their rights. The interface covers the
pipeline (runs, pausing, the decisions to settle), the library and its maintenance actions, the acquisition (follows, wanted
items, suggestions), the trackers, the accounts and their rights, the configuration editor with the secrets page, the
notifications and the system page. It is a progressive web application: it can
be installed on a phone or a computer, updates itself when the server's version changes, and sends push notifications once
you allow them on that device.

What the interface may do for a given account depends on its rights; a write the account lacks the right for is refused with
a message naming the missing right. Editing the configuration through the interface keeps your comments where it can (see
[`config-overlay-layout.md`](config-overlay-layout.md#writes-by-the-application)).

The design reference of the interface is the maquette under `webui/design/`; its developer notes are `webui/README.md`.

## Tests and development

The suites, the markers and the golden files are in [`testing.md`](testing.md); the gates a change must pass are in
`CLAUDE.md` and [`method.md`](method.md). The module map is [`architecture.md`](architecture.md).

## Things to remember

- **`--dry-run` first**, every time a step or a repair is about to write.
- **Quote the paths**: the disks' and the staging area's paths may contain spaces.
- **The filesystem of the machine is case-insensitive**: to change only the case of a file name in git, go through an
  intermediate name (`git mv FILE.md tmp.md && git mv tmp.md file.md`).
- **One provider family per match**: TVDB for shows, TMDB for movies; an id from one family is never written as the other's.
- **A long pipeline command runs in the foreground**; if it errors twice the same way, stop it and look for orphan processes,
  lock files and temporary folders before trying again.
