# Scraping Reference

The provider facts the scraper depends on, the NFO invariants, artwork recovery, the decision queue for uncertain
matches and the way the scraper calls the provider registry.

## Security

Never put an API key in a document: name the setting, and keep the value in the environment's `.env`.

## TMDB API

- The `year` search parameter is **not** a strict filter: it boosts relevance and still returns other years. Validate it
  client-side.
- Images: always send `include_image_language` with the configured language, its fallback, `en` and `null`
  (`api/metadata/tmdb.py`). Without it far fewer images come back, the backdrops especially.
- TMDB takes `fr-FR` / `en-US` style language codes.

## TVDB API

- API v4 is free for personal use under the provider's terms, and needs an application and an attribution.
- Two key types: a **negotiated contract** key (no PIN: the login body carries `apikey` only) and a **user
  subscription** key (needs a PIN). The pipeline uses the first. The login is deferred to the first real call, so the
  registry builds without a network.
- TVDB takes **three-letter** language codes (`fra`, `eng`): the pipeline converts between them and TMDB's (`fr-FR`) with
  `map_language`.
- TVDB has no « landscape » type. Its artwork types map as: posters (2, 7, 14, 27) to `poster`, or `season_poster` when a
  season is given; backgrounds (3, 8, 15) to `backdrop`; clear logos (23, 25) to `landscape`; any other type is dropped
  (`_tvdb_parsers.parse_artwork`).
- **No cross-provider id translation in the TVDB client**, and none in the registry (the `IDCrossRef` capability was
  removed: its only implementation returned an empty mapping). The foreign ids a provider's details carry
  (`external_ids`) are reconciled by the scraper (`scraper/_xref.py`). See [`external-ids-flow.md`](external-ids-flow.md).

## ffprobe Language Codes

ffprobe returns ISO 639-2/B codes (`fre`); a Kodi NFO expects 639-2/T (`fra`). Convert with `ISO_639_2_B_TO_T` in
`personalscraper/scraper/mediainfo.py` (twenty codes differ).

## NFO Invariants

- `is_nfo_complete()` (`nfo_utils.py`, imported as `_is_nfo_complete` in the scraper modules) is true when the file exists,
  parses as XML, and holds at least one `<uniqueid>` whose text is non-empty and is not a placeholder: `0` and `None`
  (written by older code when a provider id was missing) are refused, so such an NFO is scraped again. It drives the
  fast-skip and the detection of a truncated NFO.
- The verify step's `nfo_ids` check asks for both a TMDB and an IMDB id on a movie (one missing is a WARNING, the folder
  still passes; both missing is an ERROR) and for a TVDB or a TMDB id on a show (both missing is an ERROR, there is no
  WARNING tier). See [`pipeline-internals.md`](pipeline-internals.md#verify).

- A sheet names who made the medium: its first thirty actors with their role, all its directors, and its original title, all
  read in the answer the scrape already had (`_movie_convert.credits_of`). A show's creator is not written as its director.
- The directors and the creators are named in alphabetical order, the providers returning them in another from day to day.
  Someone TMDB names in another script than Latin (it answers the native name when it holds none in the language asked)
  takes the name of its English answer, asked for that medium alone (`TMDBClient._name_in_latin`); the native name stands
  when English has none. The media's own page reads this live, with no rescrape.
- A synopsis is in the configured language wherever one exists: TVDB's, else TMDB's (one call, only then), else the
  English one. Plex reads none of this: it asks its own providers. The sheets already filed keep what they hold until
  their medium is rescraped by itself; a rescrape of the whole library leaves a complete sheet alone.

## Corrected identity

A folder identified as another medium keeps nothing the application wrote for the former one. Each sheet, image,
`.plexmatch` and trailer written is remembered by the SHA-256 of its content with the medium its folder's own sheet named
(`written_file` in `app.db`, `personalscraper/written_files.py`). Once the new sheet is written, `remove_former` removes
the files recorded for another medium only, each journaled first. A file whose content is not recorded stays: a person's,
one a person edited, or one written before the record existed. A video or a subtitle is never a candidate.
What a release carried beside its video is left out before the scrape: `pipeline-internals.md`, « What a release carries
beside its video ».
A record that cannot be read stops the scrape with an error, before a file is judged; a `.plexmatch` that could not be
written is not recorded. The sheets an episode correction writes are recorded too.

**A medium nothing was recorded of** (filed by an earlier version, or put there by hand) is corrected too
(`app/library/folder_identity.py`): from its sheet by its provider id, every folder that holds it, or from the list of
the folders no id names. `readFolderIdentity` names the files whose name is one the application gives, and every
trailer whatever its name, that nothing proves it wrote (`personalscraper/former_files.py`); `correctFolderIdentity` gives back the state it showed (`seen`) and
is refused when a file changed since. Those files are neither deleted nor left to pass for the new medium's: once the
new identity is read whole from its provider, and right before the first file is written, each is renamed on its own disk
into `<disk>/.torrentmate-kept/<key>-<folder>/`, journaled first. A sheet that cannot be written gives them back, the
place first said not whole, so that a return cut short is taken up by the next pass; a process killed midway leaves the
rest to that pass too, by the same key. A sheet a person put there since the files were shown is kept apart as well: the
new one bears its name. A film's `poster.jpg` is a candidate whatever its title: it is the name an
accented one's poster has. When the files are given back, a poster and its copy both return, one under the poster's name
of today, the other under its second name (`_places_today`). A person's other files, the videos and the subtitles are never candidates; a film's are renamed
after its new title. A season the provider says it does not have (404) stops nothing; one it does not answer for does.
While something else works on the library the choice is taken and its scrape waits its turn. The one order of the locks of
every act on a kept place is `former_files.py`'s docstring.
However it ends once the new sheet is written (refused, broken off, stopped by a person, killed then refused by the next
pass), the library is told the medium the folder now is. What it is to be told, the rows to retire included, is written
down before the index is touched and forgotten once told: a worker stopped or killed leaves it to the supervisor
(`app/tunnels/corrected_index.py`). One broken off before that takes its former name back at once, under the library
folder's lock by both its names; while another act holds it, the next pass does. The ways back: `maintenance.md`,
« What a correction set aside ».

A film's subtitles are named after its video (`scraper/_film_subtitles.py`): the stem, the SDH mark, the language, then
« forced » (`Film.sdh.en.srt`, `Film.fr.forced.srt`), an idx/sub pair together, two of one language kept apart. The
language comes after `sdh`: Plex's reader of local files takes the last word for the language, and `sdh` is Southern
Kurdish's code; its server finds `sdh` between any two dots. A name given once is kept. Nothing is renamed over a file,
and a subtitle of another cut, year, title or video keeps its name. In the library, the subtitles follow the video only
when a correction renames it.

**The subtitles a release puts elsewhere** are brought beside their video while it is staged
(`scraper/_loose_subtitles.py`), a film's and an episode's alike: `Subs/2_English.srt`,
`Subs/<episode's release>/3_French.srt`, `<episode's release>/Subs/eng.srt`, `French/<release>.srt`. Whose one is, its
own name says, else the nearest folder that names an episode, else the only episode there is; the season its folders say
is the one that counts. IT IS MOVED ON A CERTAINTY ALONE (`scraper/_subtitle_episodes.py`): a season contradicted or not
read, a name of more episodes than one reading of it holds (« S01E01 & E02 »), folders that disagree, an episode a video
that was not placed may bear too, leave it where it is. Its language and its marks
come from its name wherever they stand, then from its folders, then from the file (`scraper/_subtitle_text.py`): an index
writes it down, a text is told by its script or its small words, and only when it is clearly ahead of each neighbour
(Czech and Slovak, Danish and Norwegian). The emptied folder goes, and it alone. Two of one
language are numbered. Two outcomes are said, as reasons of the scrape:

- `step.scrape.subtitle_left`: whose it is cannot be told, or it is another cut's or another year's. It stays where it is.
- `step.scrape.subtitle_language_unknown`: beside its video, without a language (images, or too short a text).

**Those already filed** are read by `library-name-subtitles` (`maintenance/subtitle_names.py`), with the same rules: it
proposes the names, and gives them when a person runs it for real. It is never run by itself: a torrent may seed from the
library's own files, and one renamed no longer seeds. A subtitle a torrent still owed its seeding seeds from keeps its
name, and so does one whose seeding cannot be read; nothing is renamed over a file, and no video is touched. The index and
Plex are told of each folder, and the outcome names a medium Plex could not be told of. A film's folder of two videos, and
a release's name of another year beside the video, are left as they are. The outcome says each subtitle left (its video is
not known, its language could not be read) and each folder that could not be listed, whose medium is not counted as read.

A featurette's and a sample's are not the medium's, and one beside a video the scrape did not place, under its name, waits
with it.
Before the scrape, the cleaning extracts the archives of a `Subs/` folder, and the archive of images one often holds.
A journey keeps these reasons, with every other problem a scrape that passed said, until its next scrape
(`app/tunnels/remarks.py`): its card says them in few words while it has one, its sheet names the files, and its line in
Système's history keeps them.

**A filed film's correction that fails** gives the folder, the video and the subtitles their former names back until the
new sheet is written, the seeding records with the folder. The library lists a film by the sheet bearing its folder's
name: under its former name it stays listed as the film its sheet names, and « Relancer » or « Corriger » starts from a
whole film. The former sheet goes only once there is a new one. The folder keeps the new name when the former one was
taken meanwhile, when its seeding records cannot follow it back, or when the failure came after the new sheet; the
journey and its decision then stand on that name.
A video whose rename is refused keeps its name and gives the subtitles theirs back, and the correction goes on: the
folder keeps the new one.
A process killed in between is caught up at the next run: the journey keeps the folder's mark (`folder_mark.py`) before
it scrapes, and a folder proved by it is named as its sheet says (`EngineKernels._cut_short`). One not found blocks the
journey, which is never closed on files said absent. A correction an earlier version closed that way waits again at the
supervisor's next cycle (`TunnelService.take_up_stranded_corrections`). The card of a refused correction closes with
its film.

**A deleted medium's decision** gives its library folder up (`DecisionWriter.release_deleted_folders`, at the deletion
and at each look of the supervisor), so the medium filed there again can be corrected. The proof is the journal: a
completed deletion of that folder later than the decision's last move, whatever the disk shows. The row keeps its choice
and where its folder was (`core/decision_port.py`, `ReleasedFolder`). A folder removed outside the application is not in
the journal: its decision keeps it.

The index is told of a corrected folder once the write has ended (`app/tunnels/corrected_index.py`). When a scan holds
the index, what is owed is kept in `<data_dir>/index-refreshes/` and the supervisor tells it on its next cycles; after
ten failures it waits longer after each, a day at most, and never gives up (`library-doctor` counts it past a day).
The medium the folder no longer is leaves the index with it. One an earlier version left there goes too, once for each
start of the supervisor (`docs/reference/indexer.md` « Ghost items »).

Which medium a folder holds has one answer, `ProvenanceRow.folder_ref`: the medium a correction or a chosen candidate
recorded (`dispatch.record_folder_medium`), else the one its download was grabbed for. The full run, `scrape-resolve` and
`acquisition-rescrape` all take it. The deletion permit alone reads both: a download that names no torrent holds back
the files of the medium it was grabbed for and those of the medium it was corrected to.

**What a torrent is named.** A torrent is named by what it holds, its request said beside it (`askedFor`). Two reads say it
in one place, `CorrectedMediaRead` (`app/trackers/corrected.py`), for its card, its obligations and their origin, the
broken ones, a lost seed and the pushes. A folder corrected once filed has the last word: a finished correction gives the
medium chosen, a stopped one what the folder's own sheet names. Before that, a journey identified as another medium than the
one asked for is that medium, named by its folder's sheet, staged or filed (`identified_otherwise`,
`app/tunnels/read_model.py`, which En cours reads too).

**What is published of it** follows the library's row of the medium held (`app/trackers/sheet_medium.py`). Nothing is
sent, not even a draft, while its correction is not finished (`correction_unfinished`) or when the release's own name says
another title, year or part (`other_medium_named`). The worker reads the medium once more just before it sends.

The same proof holds for every sheet and image a staging step used to remove by its name (`WrittenFiles.remove_own`): a
film's extra sheet and second image of a type, the poster of an absent season (`enforce`, which removes nothing without
a journal), the sheets that are not the medium's own (the repair of a folder already scraped), what an episode's or a
title's rename leaves behind. Only a file whose exact content is recorded goes, journaled first; when the record or the
journal does not answer, it stays. A video or a subtitle under a former title goes only when the one under the new title
holds the same bytes. A release's subfolder goes once it holds nothing but its own-named sheet, a sample, a checksum
list, a system's junk or files recorded as the application's: an image, another sheet or a file of an unknown kind keeps
it. What stays blocks no filing: the verification reads an episode's sheet only when its video stands beside it.

A show whose sheet no longer agrees with its folder is searched again. Its `tvshow.nfo` is first renamed
`tvshow.nfo.former`: a search that fails, or waits for a decision, leaves the show with no sheet, and the verification
holds it back instead of filing it under the identity in doubt. Once the new sheet is written, the one set aside goes if
the application wrote it; a person's stays.

Every reader of a film's identity takes the folder's own sheet first (`glob_nfo_candidates`, `own_sheet_first`), so a
sheet that stays does not name the medium.

A correction accepted is always scraped before anything is filed. A run reads the folder's decision before each rung past
its scrape, and once more inside the dispatch, its locks held and nothing copied (`DecisionRecords.asked_since`): a choice
made since the scrape sends it back there, and a folder sent to arbitration by hand (trigger `manual`) stops it on
`identity_pending`, which no clean match of the engine's settles. A tunnel paused past its scrape goes back to it too
(`steps._start_rung`). From the dispatch's entry to the filing, « Corriger » and the choice are refused
`decision.filing`: the medium is corrected from its sheet once filed. A journey the pause stopped between two rungs is
corrected as one at rest: it keeps the state of a run, and its request waiting says no worker is on it
(`service.climbs`). Opening « Corriger » on a filed medium writes
nothing: the screen shows the settled decision's candidates and a search's, and the choice (`correctFolderIdentity`) alone moves the
decision to the library folder, settles it and sends its correction to the scrape, or gives everything back when it is
refused. One an earlier version re-opened on opening, never answered or left as it was, is given its verdict back by the
watch cycle (`DecisionService.end_left_corrections`). The settled decision keeps the chosen title in `scrape_decision.resolution_json`; one settled before says the provider and its id.

## Images: where they come from

One chain for films, shows, seasons and episodes (`scraper/artwork.py`, `scraper/image_sources.py`):

1. the images the medium's own details carry;
2. each `ArtworkProvider` of the settings, in their order, asked once and only when needed. TVDB finds a film by the TMDB
   or IMDb id it bears (`TVDBClient.find_movie_id`); a sheet with an IMDb id alone is resolved by TMDB. An image in a language of the settings, or with no text, at any
   provider comes before one in another language;
   This holds for a medium's poster and landscape. A season's poster and an episode's image are asked only to the
   provider its details come from: no other is tried for them.
   With `scraper.artwork_language` at `original`, a **poster** in the medium's own language (`original_language` of its
   details) comes before all of these, at any provider: a details read carries French, English and textless images alone,
   so the provider's whole list is asked for any other language. When there is none, or no provider says the language,
   the order is the settings' of before: English, French, no text, any other. A season takes its own poster in that
   language, then the provider's pick for it, then the show's. Backgrounds are not concerned. The codes of the two
   providers are folded onto one (`image_sources.one_language`): `fra`, `cn` (Cantonese, whose posters TMDB lists as
   `zh`), `nb`, `xx` (no language). A provider that does not answer at that moment leaves a poster in another language:
   the medium, or the season, is owed its own (`poster_language`, `app/owed/poster_language.py`), which takes the place of
   that very file once it comes. A poster in place before, or put there since, never moves;
3. a frame of the video (`scraper/video_frame.py`, ffmpeg), which carries the application's mark in a JPEG comment: a real
   image replaces it at the next scrape or repair.

**One poster on every screen.** Once the folder holds its poster file, the one Plex shows, the library's tile, the sheet,
the torrent, the follow and the queue card all draw that file (`app/library/poster.py`), whatever address the follow kept.
Before, they draw the follow's address, chosen when the poster is asked by the same rule as the file
(`artwork.poster_to_file`: one more request at most, when the details carry no poster in the medium's language). An
address already kept is never asked again. Search results and the suggestions draw the poster their provider lists.

- An image is judged, written beside its place, then renamed onto it (`core/image_file.py`, no imaging library). A reader of
  many (a sheet, the fast check of an existing folder) reads the structure alone: signature, size, end. One about to be
  written, replaced or carried is decoded by `ffmpeg` too, which alone would accept a JPEG cut short. One in place that is
  broken is replaced; a real one never is. When `ffmpeg` cannot run, or the format is not JPEG, PNG or WebP, the image is
  unknown: nothing is replaced on a doubt. One of more than 200 million pixels, or 64 MiB, is refused or left unknown.
  A JPEG that lacks only its end marker is real when `ffmpeg` decodes its data whole, broken when it was cut in it. A GIF
  and an animated WebP are unknown whatever the `ffmpeg` installed can show.
- Every write to an image's place goes through `take_place` (`core/image_file.py`), which judges the place again right
  before the rename: a real image that came during the download or the reading of the video, a symbolic link (its disk may
  be unplugged) and what cannot be judged are left, and the reason says which. `ArtworkDownloader(holding=...)` holds the
  medium's folder for that write alone, and raises `FolderBusy` when it cannot.
- An image written over is journaled first (`destructive_op`, `overwrite`, actor `scrape`). When the journal does not
  answer, the image in place stays and the cause is `untraced`.
- An image is of its place's shape: never a banner as a poster, never an upright image as a landscape or an episode's.
  One of the wrong shape already in place is replaced only when the application wrote it.
- An episode's sheet carries the plot and the air date the provider gives.
- What is not there is one reason an image: `step.scrape.image_missing` or `step.scrape.image_stand_in`, with its `part`
  (`MissingPart`), its `season` and `episode`, and its `cause`: `none` is said only when a provider answered, `unasked`
  when none could be. One that is there and cannot be judged is `step.scrape.image_unread`, never complete. The journey keeps them (`tunnel.lacks_json`, `QueueCard.lacks`);
  the medium's sheet reads the library folder itself (`app/library/lacks.py`, `MediaSheet.lacks`), so a repair clears it, and says a folder it cannot
  read. Once filed, a journey keeps only what its library folder still lacks (`still_lacking`).
- What a folder holds is found by what it shows (`scraper/held_images.py`): every name Plex reads a poster under, a season
  and an episode by their numbers, whatever the title. Season 0's poster is looked for as any
  season's and written `season-specials-poster.jpg`, the name Plex documents for it
  (<https://support.plex.tv/articles/200220717-local-media-assets-tv-shows/>); a `season00-poster.jpg` in place counts.
- A medium's background is written `fanart.jpg`, a film's as a show's (`NamingPatterns.background`): bare, Plex reads it
  whatever the title's accents. Only a real one is: a frame of the video keeps the name `landscape`, which Plex does not
  read, so it never hides one Plex has of its own. A real `landscape`, which an earlier version wrote, is still a
  background held (`background_names`, `core/artwork_naming.py`): nothing says it missing, and no pass touches it. A
  rescrape writes it again as `fanart.jpg`, beside the first, with nothing fetched (`give_found_background`,
  `scraper/found_poster.py`).
- A medium with no poster is filed: `poster_present` is a warning.
- A film whose title has an accent has its poster under `poster.jpg`: Plex finds no other (`plex-api.md`, « A name with an
  accent »). One already there under the title is written again under that name instead of being fetched.
- **A real image the library holds stays when its medium is filed again** (`dispatch/real_images.py`), a film replaced
  or a show merged, under any name Plex reads: poster, season poster, landscape, episode image, and the other kinds of
  `core/artwork_naming.py`. The staged one gives way, real or not; it takes an empty place, a broken image's or a frame
  of the video's. A film's images follow its new copy, a show's stay, an episode's follows its new file. An image that
  cannot be judged stays, and one that cannot be read stays where it is. An image put in the library while a merge ran
  comes back from the merge's backup over the one the merge brought; when it cannot, the backup stays. « The last
  arrival is the one kept » is said of the videos. Another medium's folder never comes here: `dispatch/_identity.py`
  refuses it first. A folder corrected into another medium loses at its scrape the images the application wrote for the
  former one (`WrittenFiles.remove_former`).
- `scraper.missing_images.repair_missing_image(folder, part, ...)` tries one image of a filed medium again, and answers
  `None` only when the disk then holds a real one. Its caller holds the folder's lock and decides when.

## Artwork Recovery

When the NFO is valid and the artwork is missing, broken or only the video's, the scraper reads the provider id from the NFO and downloads the
artwork again, **without scraping again** (the step's `artwork_recovered` outcome).

## TMDB /videos Endpoint

- `GET /movie/{id}/videos` or `/tv/{id}/videos`, with `language`; a season has `/tv/{id}/season/{n}/videos`.
- Each result has `id`, `iso_639_1`, `iso_3166_1`, `key`, `name`, `official`, `published_at`, `site`, `size` and `type`.
- `trailer_finder.py` keeps the YouTube results only (Vimeo and the others are ignored: the URL is
  `https://www.youtube.com/watch?v=<key>`), then prefers, in this order: an official Trailer, any Trailer, an official
  Teaser, any Teaser, any other YouTube video. The first configured language that yields one wins.
  See [`trailers.md`](trailers.md).

## MediaElch

An external scraper kept as the operator's manual fallback. The pipeline does not drive it.

## Batch Confidence & Decision Queue

An uncertain match is not accepted silently. The batch scraper files it in a decision queue that the operator drains in
the interface (the Decisions page) or with `personalscraper scrape-resolve`. The queue is the `scrape_decision` table of
the environment's `app.db`: the scraper writes it through the `DecisionPort` of `core/` (its four writes are fail-soft by
contract: a failure to write is logged and never aborts a run), and the operator's verdicts (resolve, dismiss, reopen,
unresolve) belong to the application's tunnel (`app/tunnels/decisions.py`).

### Threshold constants

All in `personalscraper/scraper/confidence.py`:

| Constant | Value | Meaning |
| --- | --- | --- |
| `LOW_CONFIDENCE` | `0.5` | Below it the item is skipped; a decision row is filed beside. |
| `HIGH_CONFIDENCE` | `0.8` | At or above it the match is accepted (unless ambiguous). |
| `AMBIGUITY_DELTA` | `0.05` | A runner-up within this gap of the winner makes the match ambiguous. |

### What a match must be to need no question

Only **the same title** reaches `HIGH_CONFIDENCE` (`_match_score.is_same_title`): equal letters and digits once accents,
case, punctuation, spaces and « and » are set aside, on the title, the original title or an alias. Whatever a candidate
shares with the local title otherwise, it stays under 0.79 and a person is asked. A country the local name states
(« The Office (US) ») matches only a title that states it; the sorter reads one only where it closes the title, before
the season's mark (`NameCleaner.country`). « œ » is « oe », and « Alien³ » is « Alien 3 ». A show found by a part of the
local title (« Rome » in « Les Secrets de Rome ») is not certain for that.

- **The year** decides between the holders of one title: the stated year or one year off scores 1.0, a film of another
  year or with no year 0.75, a show begun before the stated year 0.87 (a release states a season's year too).
  The search goes five years around the stated one; for a season above the first that no show of that year
  has, it goes back to any show of the title whose season TVDB dates that year (`Top.Chef.2025.S16E01`, a show of 2010),
  and that show is taken without a question. When the show's first staged folder has no sheet yet, the journey of the
  second waits inside its scrape (`app/tunnels/first_folder.py`) and goes on by itself once the sheet is written or the
  first is filed; a person is asked only when no journey is left to write that sheet.
- **Namesakes** (`_score_results`, `outvotes`): a film a year off gives way to the one of the exact year when that one
  has as many votes; one of the same year gives way when it is unknown beside it (40 votes at least, twenty times the
  other's). With no year stated, a better known film whose title holds the local one stands level with it. TVDB gives no votes: a
  namesake a year off whose title states its year or country gives way to the show of the exact year.
- **Shows**: TVDB is canonical and never overridden when it holds the title. When it does not, TMDB says which show it
  is and TVDB is asked again with TMDB's spelling (`match_tvshow_through_tmdb`). Several shows of one title are told
  apart by the seasons of the folder, then by TMDB's votes (`settle_namesakes`); failing both, a person is asked.
  The votes never name a show of another year than the stated one, nor one that lacks the season. A person is asked
  too when the year points to one show and the seasons to another.
- **The other titles** (`_other_titles.py`): a search shows two titles of a film. When none found bears the local one, the
  best known film of the stated year is read once for every title TMDB gives it (« Spirited Away », « The Intouchables »);
  without a year nothing is read. The same read is made when the film that bears the title came out a year off and a better
  known one of the exact year was found beside it: it is taken if it bears the title, else a person is asked. A show TVDB
  does not know gets one such read of TMDB's likeliest. « X AKA Y » is matched whole, then by each side, and two sides
  that name two media are asked; two titles of one medium side by side are that medium.
- **What the library holds** (`LiveTitles`, read once a run) is never outvoted: when TMDB's votes would set aside a show
  or a film that is held, or a show that is followed, a person is asked, and every candidate held says so
  (`DecisionCandidate.held`). A show held does not settle the tie by itself either. A library that cannot be read
  leaves the votes of shows without effect.
- **A provider that does not answer** proves nothing: with the seasons of one namesake unread, a person is asked, unless
  a show began the very year the name states and the folder holds its first season. TVDB failing the second question is told as its first failure is
  (`ProviderFallbackTriggered`), and TMDB's match stands.
- **What a person follows** is never dropped: a film or a show set aside by its year or its namesake's votes
  (`SET_ASIDE`) is the one meant when it is followed; one set aside by its seasons is offered beside the match
  (`level_with_followed`).

`tests/scraper/test_identification_panel.py` holds public names with what the providers answered of them and the medium
each must give, or the question it must ask.

### Three triggers

`classify_decision_trigger` (`scraper/decision_triage.py`) is called by the movie and the TV service:

| Trigger | Condition | Batch behaviour |
| --- | --- | --- |
| `below_threshold` | best confidence `< 0.5`, or no match | Additive: the item keeps `skipped_low_confidence` (it stays in staging) and a `scrape_decision` row is filed so the operator can pick a provider id by hand. |
| `mid_band` | best confidence `>= 0.5` and `< 0.8` | `action="queued_for_decision"`: the item enters the queue for review and is not scraped alone. |
| `ambiguous` | best `>= 0.8`, runner-up `>= 0.5`, gap `< 0.05` | `action="queued_for_decision"`: two candidates too close to call; the operator breaks the tie. |
| _(clean)_ | best `>= 0.8`, no close runner-up | Accepted: the NFO and the artwork are written. |

### Detailed match variants

Each media kind has two matching functions in `confidence.py`:

- `match_movie` / `match_tvshow` return only the best `MatchResult` (or `None`), for the paths that do not need the list;
  its confidence is under 0.8 when another candidate stands level with it (`alone_or_unsure`).
- `match_movie_detailed` / `match_tvshow_detailed` return `(MatchResult | None, list[DecisionCandidate])`: the best match
  and a snapshot of the five best scored candidates, or of all those that bear the title, sorted by descending score. The batch enqueue stores it
  (`candidates_json`), and the interface's live search of a decision uses the same scoring (rapidfuzz WRatio plus year
  validation).

### Decision queue drain

Two surfaces drain the queue:

1. **The interface.** `GET /api/v1/decisions/` lists the pending and the settled decisions; `POST
   /api/v1/decisions/{decisionId}/resolve`, `/dismiss`, `/search` (a live provider search with a corrected title and
   year), `/reopen` and `/unresolve` act on one. A resolve fetches by the chosen provider id through the scraper's
   service paths and writes the NFO and the artwork into the staging folder.
2. **The CLI.** `personalscraper scrape-resolve <staging_path> --provider tmdb|tvdb --id <provider_id>` does the same
   from a shell, and marks the decision `resolved`. It takes the scrape-resolve lock, and `--via` records the provenance of the resolution: `pick` (the default, a candidate of
   the queue) or `search_override`.

On the next run a resolved folder holds a valid NFO and reads `skipped_already_done`: verify and dispatch go on as usual.

### Event emission

Each enqueued item emits `ItemProgressed(step="scrape", status="queued_for_decision", details={trigger, confidence,
candidates_count})` on the bus. The `StepReport` counts `queued_for_decision` apart and lists the enqueued paths with the
unmatched ones.
An item whose question could not be written waits for nobody: its event is `failed`, and the report counts it as an error,
with the reason `step.scrape.failed` whose `cause` is `question_unwritten`. The next run asks it again.

## The category of a series

`scraper/series_category.py` names it from the genres of the provider that matched the series, found by the
application or chosen by a person, by `genre_mapping` and `anime_rule` (`conf/classifier.py`). TVDB's genre ids travel
apart (`tvdb_genre_ids`): the two providers number other genres alike.

- **The other provider is asked** when these genres are missing (none at all, or, where the anime rule names a category of its own, an
  animation of no known country) or
  contradictory (a documentary that is also reality TV, reality TV that is also a drama, under such a rule, an « Anime » made outside its countries). Its
  answer is taken when it is clearer.
- **No genre at either**: the default category, with the reason `step.scrape.category_defaulted` in the step's report.
  Genres none of which names a category (a drama) are an answer: the default category is theirs, and nothing is said.
- **A rescrape finds the category again** when an earlier scrape found it. A category a person wrote in the sheet stays,
  through every rescrape after it: the sheet written over theirs is recorded with it (`written_file.category_by_person`).
  A sheet set aside because it had drifted is still read for it. Where the record cannot be read, the category stays.
- `tests/fixtures/series_categories/` holds what both providers answered for known series, and TVDB's list of genres.

## Three semantics (Provider Registry)

The registry fixes the semantic of each capability; configuration only orders the providers. See
[`architecture.md`](architecture.md#provider-registry) for the module layout, the boot validation and the events.

| Mode | Protocols | Behaviour | On exhaustion |
| --- | --- | --- | --- |
| chain | `Searchable`, `MovieDetailsProvider`, `TvDetailsProvider`, `EpisodeFetcher` | Try the eligible providers in configured order; the first usable result wins. | `ProviderExhausted` |
| fan_out | `RatingProvider` | Call every eligible provider and aggregate. | An empty result, no error |
| locked | `ArtworkProvider`, `KeywordProvider`, `VideoProvider`, `RecommendationProvider` | Use the provider that produced the match; if it lacks the capability, nothing comes back (no cross-provider translation). | `None` |
| direct | `IDValidator` | No semantic: dispatched by provider name, `registry.get("tmdb")`. | n/a |

### Fallback triggers (chain)

A provider is skipped in a `chain` iteration when:

1. **Its circuit is open.** The breaker is open (the registry logs `registry_provider_skip` at DEBUG with reason
   `circuit_open`).
2. **A network exception.** A timeout, a 5xx or a refused connection: the call site catches the `ApiError` or `OSError`.
3. **An empty result.** The provider answers 200 with no candidates (`registry_provider_skip` with reason `empty_result`).

A fuzzy score below the threshold and an incomplete field stay in the scrape layer, which owns the domain logic; the
registry's triggers are deterministic. `AttemptOutcome.reason` is the closed set `circuit_open`, `network`,
`empty_result`, `other`.

### Half-open eligibility

A `HALF_OPEN` circuit counts as **eligible** for `chain` and `fan_out` (probe semantics). The transport lets exactly one
request through; if it fails it raises an `ApiError`, which the call site catches and goes on to the next provider.
Never exclude half-open providers: it defeats the probe.

### Configuration reference

[`architecture.md`](architecture.md#provider-registry) holds the module layout; `config.example/providers.json5` holds
the shape of the user configuration.

## Capability Cookbook

Five call shapes, each traceable to a call site. They map onto the semantics above.

### Example 1 — `chain(Searchable)`: search a title across providers

Iterate the chain, classify the failure of each provider, and raise `ProviderExhausted` when every one failed.

```python
from personalscraper.api._contracts import ApiError, CircuitOpenError
from personalscraper.api.metadata._contracts import Searchable
from personalscraper.api.metadata.registry import AttemptOutcome, ProviderExhausted, RegistryProviderName

attempted: list[AttemptOutcome] = []
last_exception: Exception | None = None
for provider in registry.chain(Searchable):  # type: ignore[type-abstract]
    name = getattr(provider, "provider_name", "?")
    try:
        results = provider.search(title, year=year)
    except CircuitOpenError as exc:
        last_exception = exc
        attempted.append(AttemptOutcome(provider=RegistryProviderName(name), reason="circuit_open"))
        continue
    except (ApiError, OSError) as exc:
        last_exception = exc
        attempted.append(AttemptOutcome(provider=RegistryProviderName(name), reason="network", detail=type(exc).__name__))
        continue
    if not results:
        attempted.append(AttemptOutcome(provider=RegistryProviderName(name), reason="empty_result"))
        continue
    return results  # the first non-empty answer wins
raise ProviderExhausted(capability="Searchable", attempted=attempted, last_exception=last_exception)
```

`chain` is right when any one provider's answer is acceptable (a search, a details lookup). `fan_out` is for combining
answers, `locked` for an answer that must come from the provider of the match.

### Example 2 — `chain(MovieDetailsProvider)`: details with the source-of-match invariant

The same loop, with one rule: after a successful match, skip the providers whose `provider_name` is not the match's
`source`, because an id is scoped to its provider. Foreign ids are reconciled in the external-ids flow
([`external-ids-flow.md`](external-ids-flow.md)), not by iterating the chain again. A failing provider is reported with
`registry.emit_provider_fallback(capability=…, from_provider=…, reason="circuit_open" | "network" | "other", item={…})`,
the public hook for a chain iteration site. A call site: `indexer/scanner/_modes/backfill_ids.py` (the `backfill-ids`
scan mode, which keeps the canonical provider's details).

### Example 3 — `fan_out(RatingProvider)`: aggregate ratings

`registry.fan_out(RatingProvider)` returns a `FanOutResult` with `values` (the eligible providers in configured order)
and `attempted` (one `AttemptOutcome` per provider the circuit breaker filtered out). An empty `values` is not an
error, which is the defining contrast with `chain`. A circuit that trips between the eligibility check and the call
counts as an empty contribution and does not abort the loop. `RegistryFanOutCompleted` fires on every call, so a
subscriber can audit partial coverage. A call site: `backfill_ids.py`, the ratings pass.

### Example 4 — `locked(VideoProvider, match)`: an identity-locked fetch

```python
from personalscraper.api._contracts import MediaType
from personalscraper.api.metadata._contracts import VideoProvider
from personalscraper.api.metadata.registry import ProviderMatch, RegistryProviderName

match = ProviderMatch(provider=RegistryProviderName("tmdb"), id=str(tmdb_id), media_type=MediaType("movie"))
locked = registry.locked(VideoProvider, match)  # type: ignore[type-abstract, type-var]
if locked is None:
    return []  # LockedCapabilityUnresolved was already emitted by the registry
videos = locked.provider.get_videos(locked.bound_id, MediaType("movie"), language="fr-FR")
```

`locked` is for what must come from the same provider as the scraped match: artwork that matches the metadata's source,
keywords from its taxonomy, trailers from its `/videos`. `chain` would let another provider's id contaminate the result.
When the match's own provider lacks the capability the answer is `None`: there is no fallback. Call sites:
`trailers/discovery/trailer_finder.py`, `scraper/classifier.py` (keywords).

### Example 5 — `get("tmdb")`: direct dispatch

`registry.get("tmdb")` returns the raw provider instance. It is reserved for the `direct` capability (`IDValidator`) and
for a path that is specific to a provider and that no protocol models (`acquire/detect.py` reads TMDB's and TVDB's own
details this way). The circuit breaker still applies on the HTTP layer, but eligibility is **not** pre-filtered as it is
with `chain` and `fan_out`; prefer the three operations everywhere else, which carry the eligibility filter, the events
and the graceful fallback.

### See also

- [`indexer.md`](indexer.md#registry-integration): the `backfill-ids` walk, which combines `fan_out(RatingProvider)` and
  `chain(MovieDetailsProvider | TvDetailsProvider)`.
- [`external-ids-flow.md`](external-ids-flow.md): the cross-provider id flow at the pipeline level.
- [`architecture.md`](architecture.md#provider-registry): module layout and boot sequence.
