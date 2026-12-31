# Naming Conventions

Folder and file naming conventions for movies and TV shows.

## TL;DR — Two Distinct Artwork Conventions

The project uses **two artwork-naming conventions** and any tool / agent /
script that walks the library MUST recognise both. Mixing them up is the
single biggest source of false-positive "missing artwork" findings.

| Type     | Layout           | Examples                                   |
| -------- | ---------------- | ------------------------------------------ |
| Movies   | MediaElch suffix | `<Title>-poster.jpg`, `<Title>-banner.jpg` |
| TV shows | Kodi canonical   | `poster.jpg`, `fanart.jpg`, `tvshow.nfo`   |

The split is not arbitrary:

- A movie folder holds **one** main video file plus its sidecars; suffixing
  every artwork file with the basename is the only way to prevent
  collisions when the folder eventually accumulates extras (`-trailer`,
  `-deleted-scene`, etc.).
- A TV show folder holds **N** episodes (under `Saison NN/`) plus
  show-level artwork at the root; the canonical Kodi names (`poster.jpg`)
  apply at the show root, and per-season variants are `seasonNN-poster.jpg`.

The artwork-detection helper `_inventory_artwork`
(`personalscraper/indexer/scanner/_modes/enrich.py`) accepts both layouts; new
consumers must do the same.

## Movie Folders

```
Title (Year)/
  Title.mkv
  Title.nfo
  Title-poster.jpg
  fanart.jpg         # the background, bare: Plex reads it whatever the title
  Title-banner.jpg
  Title-clearlogo.png
  Title-clearart.png
  Title-discart.png
  .actors/           # Actor thumbnail images
```

**A title with an accent: the poster is `poster.jpg`**, not `Title-poster.jpg` (`NamingPatterns.accented_movie_poster`).
Plex finds the second by the bytes of the video's name, and they never match on an HFS+ disk:
`plex-api.md`, « A name with an accent ». Every other file keeps its name.

**The background is `fanart.jpg`**, a film's as a show's (`NamingPatterns.background`). A `Title-landscape.jpg` or a
`landscape.jpg` is a frame of the video standing in for it, or a real one an earlier version wrote: Plex reads neither.

## TV Show Folders

```
Show Name (Year)/
  tvshow.nfo
  poster.jpg, fanart.jpg, banner.jpg, clearlogo.png, etc.
  season01-poster.jpg
  .actors/
  Saison 01/
    S01E01 - Episode Title.mkv
    S01E01 - Episode Title.nfo
    S01E01 - Episode Title-thumb.jpg
  Saison 02/
    ...
```

- Season folders use **French** naming: `Saison 01`, `Saison 02`, etc.
- **Specials are season 0**: `Saison 00/S00E01 - Title.mkv`, the folder and the number Plex reads as « Specials ».
  They are scraped, named and verified as any season's episodes. Their poster is written `season00-poster.jpg`;
  `season-specials-poster.jpg`, which other tools write and Plex reads alike, counts as it. A special its provider
  does not list keeps its name: it is never taken for the same number of another season. One filed under words of its
  own (`S00E03 - Opening.mkv`) that are not the title the provider gives that number keeps them, and takes neither its
  sheet nor its image (`own_special_title`, `scraper/episode_manager.py`): nobody numbers the specials alike, and a
  title in another language cannot be told from another special. A release's name (`Show.S00E03.1080p…`) is read by its
  number. So is a file of several (`S00E01-E02 - Opening.mkv`). The image of a special is asked of the provider that
  lists it under its number and its title; another one's is never taken.
- **Two specials of one number are copies only when their names say the same words** (`may_be_another_special`,
  `scraper/episode_manager.py`): everything that replaces a video or removes one as a copy asks it (the repair of the
  staging, the merge and the precedence at the filing, `library-keep-best-copy`). Otherwise both stay, each under its
  own name, and the step says so (`special_kept`). A name with no words is a doubt, and a doubt deletes nothing; only
  the very same file name is one file at the filing, whatever it says. An ordinary episode is its number: the last
  arrival replaces the one filed.
- **The title must be its own.** The provider's title of a number, given to a release that names its show first, may be
  another special's. The sheet of such a special keeps the name it was released under (`<original_filename>`, season 0
  alone). At the filing (`part_doubtful_specials`, `dispatch/specials.py`), where the library holds the special of that
  title, the staged one takes its place only when both are known to be the same: one release, two releases that give the same
  words (a new version: the last arrival replaces), or, for one in place whose sheet does not keep its release, the
  title said by the staged one's. A sheet that is there and cannot be read says nothing, so it is a doubt.
  Otherwise the staged one is renamed first, with its sheet, its image and its subtitles, after its release's own words
  (`S00E03 - The Making Of`) or, without any or with that name taken, after the title and the next free number
  (`S00E03 - The Bride (2)`): both stay, and `special_kept` says so. A rename the disk refuses holds the show, and
  `special_not_renamed` names the file. A staged special whose sheet does not keep that name (scraped before it was
  written) is a doubt too: it is filed beside. One that arrives already named by its title (`S00E03 - The Bride.mkv`, no
  sheet) was released under that very name, which its new sheet says; one already in its season's folder with no sheet
  may bear the title the application gave it, and stays a doubt. One kept under its own words is filed as before.
- After a correction, a special takes the right show's title only when the sheet beside it proves that the application
  had given it the wrong show's (an id and that very title); otherwise it keeps its words.
- Episode files follow the pattern: `S{nn}E{nn} - {Episode Title}.{ext}`.
- Verify accepts the episode names dispatch reads (`personalscraper/verify/episode_names.py`): a
  season of two digits or four (a year-numbered season, `S1946E14`), an episode of two to
  four digits (`S01E148`, `S01E1015`, `S01E024`), a range `-Ezz` or a bare `-zz` whose end is above its start (a bare
  span no wider than dispatch's `MAX_BARE_SPAN`), an optional title. A number is read whole by
  every reader or not at all: `E1015` is never episode 101, and five digits name no episode.
- TV folder creation: sorter creates `Show Name/` (no year), scraper renames to `Show Name (Year)/` after API matching (idempotent).
- **Two works of one title never share a staging folder** (`personalscraper/namesakes.py`). Names contradict when they
  state another provider id, another part's number (`Kill Bill Volume 1` and `Volume 2`) or years more than one apart;
  a name that states nothing contradicts nothing. A show's release that states another year than the staged folder of
  its title goes into `Show Name (Year)/`; two grabs known for two ids are parted without any year
  (`Show Name [tvdb-<id>]/`), and two known for one id are joined whatever year they state. An undated release goes
  into `Show Name/`, as it always did.
- **What the year of a show's release says** (`stated_years`):

  | The name | Read as |
  | --- | --- |
  | `Doctor.Who.S01E01` | nothing: joins the title's folder |
  | `Doctor.Who.2005.S01E01`, `Chernobyl.S01.INTEGRALE.2019` | the show's year, one more or less |
  | `Doctor.Who.2005-2014.S01-S08`, `Breaking.Bad.2008-13.S01-S05` | the show began the first year; any year of the run is its own, and none stays in the title |
  | `Top.Chef.2025.S16E01` | the season's, or another show's: the sort keeps it apart, the scrape finds the show whose season aired that year and puts the folder into that show's |
  | `Long.Show.2024.S01E110` | the same doubt; the id it was grabbed for stands unless the provider's dates deny it |
  | `Fargo.S01E02.1979` | the episode's own title: nothing |
  | `1923.S01E01`, `Blade.Runner.2099.2026.S01E01` | the title's own number: nothing |
- **A file whose name contradicts its folder's work keeps that name** (`scraper/_other_works.py`,
  `step.scrape.names_another`): the scrape and its repair neither rename it, nor replace an episode with it, and a person
  is asked. The year a season aired in counts as the show's own (`Show.2025.S03E01` of a show of 2022).

## Works in several files

A film or an episode that came in several files (« CD1 »/« CD2 », « Part 1 »/« Part 2 ») is filed only when all its parts
are there, under the names Plex joins into one: `Amadeus - cd1.avi` and `Amadeus - cd2.avi`, each with its subtitles;
`S01E01 - Title - pt1.mkv` and `S01E01 - Title - pt2.mkv`. A word of the title is no part (« Kill Bill Vol. 1 », an
episode titled « Part 1 »).

## Filename Sanitization

`sanitize_filename()` (in `personalscraper/text_utils.py`) strips `<>:"/\|?*` and normalizes U+00A0→space. Applied:

- In `NamingPatterns.format()` — all artwork and NFO filenames
- In scraper `clean_name` — folder renames

A name the pipeline gives to a media folder, or to a file named after its medium, never starts with a
dot (`canonical_name()`, same module): « .45 » (2006) is filed as `45 (2006)/45.nfo`. A hidden folder is
skipped by the scraper, the enforcer and the dispatch. A title made of dots alone is refused by the
canonical rename, which says so in the item's error; a hidden file read from a disk keeps its dot.

TMDB titles often contain `:` (e.g. "Spirale : L'Héritage de Saw") and non-breaking spaces (French typography convention before `:`) — sanitization is mandatory for NTFS compatibility.

## Trailer File Naming

Plex-conformant placement — convention depends on media type.

**Movies** (Plex Local Media Assets — flat, same folder as the media file):

{media_dir}/{media_name}-trailer.{ext}
Fight Club (1999)/Fight Club (1999)-trailer.mp4

**TV shows — show level** (Plex TV Series agent extras — `Trailers/` subfolder required):

{show_dir}/Trailers/{show_name}.{ext}
Breaking Bad (2008)/Trailers/Breaking Bad (2008).mp4

**TV shows — season level** (opt-in via trailers.seasons.enabled):

{show_dir}/Saison {NN}/Trailers/{show_name} - Saison {NN}.{ext}
Breaking Bad (2008)/Saison 01/Trailers/Breaking Bad (2008) - Saison 01.mp4

Season path pattern: `{show_dir}/Saison {SS:02d}/Trailers/{show_dir.name} - Saison {SS:02d}.{ext}`

The Plex TV Series agent only recognises the `Trailers/` subfolder for show-level and
season-level extras. Using the flat `{show}-trailer.{ext}` suffix at show or season
level produces an unrecognised orphan video in Plex.

Accepted extensions in priority order: .mp4, .mkv, .webm.

NFO <trailer> tag: populated with the YouTube watch URL so Plex/Kodi can
display the remote trailer as a fallback when the local file is absent.

## Video Extensions

Handled across the pipeline:
`.mp4`, `.mkv`, `.avi`, `.mov`, `.wmv`, `.flv`, `.mpg`, `.mpeg`, `.m4v`, `.webm`, `.ts`, `.m2ts`, `.mts`, `.3gp`, `.vob`, `.ogv`, `.rmvb`

## FileMate Integration

FileMate's directory name mappings (001-MOVIES, 002-TVSHOWS, etc.) are defined in `~/dev/FileMate/.env` — update there if folder naming changes.
