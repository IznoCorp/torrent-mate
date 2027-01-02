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
download then enters the pipeline like any other. Most of it is done in the interface ([Acquisition](#acquisition-1)); the
command line does the same:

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
in with Plex, or with the e-mail and password of your account; the Plex server's owner is the first Admin and gives the
others their rights. It is a progressive web application: it can be installed on a phone or a computer, updates itself when
the server's version changes, and sends push notifications once you allow them on that device. From 22:00 to 8:30 (Paris)
none rings, save three emergencies (the engine stopped, a broken sharing obligation, a sign-in to your account); what waited
arrives grouped at 8:30.

**What your account may not do is not drawn for it.** An act, a page or a menu entry you do not see is one your role does not
hold; a right withdrawn while you read takes its page away.

**The same gestures everywhere.** A tap on a poster opens the medium's sheet; a tap on the rest of its card opens its panel,
and so does a long press or a right click on any poster. No card carries a button: the acts are in the panel, the one that
answers the state first. Each list has one pill to filter and one to sort. An act that must wait for another says « En file »,
can be taken back while it waits, and says how it ended.

### Acquisition

- **« Suivis »**: what you follow, and where each title stands. « Ajouter » searches a title to follow; a show may be followed
  whole or asked by the season. Several accounts may follow one title: there is one follow and one copy, it pauses once every
  follower paused it, and whoever leaves takes only themselves off. A show whose every episode is held leaves the list by
  itself once it is ended, or a month after its last episode when no other is announced.
- **« En cours »**: what is being searched, downloaded, identified, copied and checked in Plex, each on its step.
- **« À traiter »**: what waits for a person, each with its reason: an identity to choose, a year to type, a Plex match to
  confirm or correct, a search the quality profile refused, a release to pick by hand, a journey stopped. « Pour vous » shows
  what you can answer, « Tout » the rest. A follow nothing has come of for two years asks there whether to keep it: « Garder »
  or « Ne plus suivre ».

A panel leads to the releases found, to what this title alone changes in the quality profile, and to its journey, step by step.

Every acquisition starts from one general quality profile, by default 1080p or better, every source, H.265 first then
H.264. What a title changes in it holds for that title alone; the general one is edited in « Réglages ».

### Découvrir

Suggestions, as a list, as posters or as a pile of cards to swipe. They come from what you watched on Plex, from the library
and from your own follows, never from what another account does. « Suivre » follows the title, « Passer » goes to the next one
and refuses nothing, « Pas intéressé » takes it away, for you alone. The filter holds « Nouvelles saisons » (a season after the
last one the library holds, from a month before it starts to six months after, to who saw three episodes of the show at
least and a tenth of what the library holds: « Relancer le suivi », « Plus tard » or « Pas intéressé ») and « Ma liste Plex ».

### Médiathèque

What the disks hold, with an index beside each long list: « Médias », « Récents », « Incomplets ». On a desktop the list is a
table whose columns sort. A medium's sheet says what is held, its quality, its people and its trailer; from there you may
correct its identity, refresh its metadata, replace its copy or delete it, each confirmed first. A show held and no longer
followed offers « Relancer le suivi ». The folders with no identity, and the identifiers several folders share, are listed for
who may settle them.

### Exploring

On a sheet, a person, a studio, a channel and a saga are links. Each opens its titles, those the library holds marked with a
small tick, with the same pills as every list: « Disponibles », « Non disponibles », the year, the job. « À venir » is a row
of its own over the list. Only a medium is followed from there, never a person nor a studio.

### Lecture

What plays on Plex now, on which device and how it is sent, and the history of what was watched. Reading who watches what asks
the right `playback.view`, which the Admin holds and others do not unless it is given to them. Without it, « Lecture » is
the remote control alone: nobody's playbacks, nobody's history, not even one's own.

The remote control commands the televisions from a phone, for who holds `playback.command` (the household and the Admin by
default): play, pause, seek, stop, volume, language and subtitles, the next episode, a queue of what comes after, and « Lire
sur » from a medium's sheet. It lists the Plex players found on the Plex server's local network, and says so under it: only
the Plex applications that accept a remote appear. A button a television cannot obey is not drawn; ending a playback asks
`playback.stop`. It is on unless `playback.remote` is switched off, and `playback.remote_devices` narrows the devices that may
be commanded ([`CONFIGURATION.md`](CONFIGURATION.md#playbackjson5)). Still missing: no command has been given to a real
television.

### Trackers

- **« Torrents »**: every torrent of the client, with its obligation (kept, met, or broken with its cause) and what it
  yields. A cross-seed says where it comes from and owes nothing of its own.
- **« Trackers »**: each account's ratio, volumes, points and room before its thresholds, its switch and its cross-seed.
- **« RWK »** (Ratio Warm Keeper) downloads free releases and seeds them so that the ratio stays up. It is « Éteint » until
  somebody turns it on; in « Essai » it searches and says what it would take; in « Automatique » it takes. You choose the
  trackers, how many a day on each, the disk ceiling, the space to leave free and the folder. Every torrent it takes must be
  seeded by its tracker's rules like any other.

### Système and Maintenance

« Système » shows the services, the schedulers, the pipeline (with its pause), the runs, the disks, the library index and the
dependencies; a run opens on its steps, its figures and its failure in words. « Maintenance » holds the library's commands
by topic: read, index, check and repair, clean, correct, analyse. A command that deletes is run as a trial first, and for
real within thirty minutes of it. The quarantine and « Épisodes hors catalogue » are there.

### Réglages, Comptes and your profile

« Réglages » edits the configuration, the quality profile, the ranking and the secrets, and says when a restart is owed.
Editing the configuration through the interface keeps your comments where it can (see
[`config-overlay-layout.md`](config-overlay-layout.md#writes-by-the-application)). « Comptes » gives each account its role and
each role its rights.

Several people may watch on one Plex profile they share, beside their own. An Admin says so on an account's panel in
« Comptes », which offers the profiles of the owner's Plex Home that are no account's own: « Ajouter le profil », or
« Retirer le profil ». What is watched on that profile then counts as watched by the person, for the new seasons
proposed, the suggestions drawn from viewings and the titles already seen. One profile may be given to several accounts.
It changes nothing of who sees what in « Lecture », of the remote or of the notifications. The suggestions a newly
shared profile brings arrive with the next refresh of the suggestions.

Your profile holds your language, the notifications you receive, and your open
sessions, each of which you may end. « Accès pour un assistant » there creates a key with which an assistant
(an MCP client) does what your account does, read only unless you say otherwise; you see your accesses and revoke
one at once, and an Admin every account's ([`mcp-server.md`](mcp-server.md)). The theme, light, dark or the device's, is in the menu.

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
