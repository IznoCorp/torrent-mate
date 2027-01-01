# Insights

The read-only analytics, reporting and recommendation layer over the library index (`library.db`).

## Overview

`personalscraper/insights/` powers `library-analyze`, `library-recommend` and `library-report`, and the maintenance
actions of the same names (the `analyze` category of the maintenance registry, see [`maintenance.md`](maintenance.md)). It
turns the rows the indexer persisted into a health summary, a per-file codec, audio and subtitle analysis, re-download
recommendations and a readable report.

The package is strictly **read-only**: it never walks the filesystem, never runs ffprobe and never writes to the database.
Every figure comes from rows the scan and enrich passes already wrote ([`indexer.md`](indexer.md)); the stream-level data
(codec, audio, subtitle, HDR, Atmos) is read only from the `media_stream` rows the enrich pass fills. The files the
commands produce (`library_recommendations.json`, the CSV) are written by the command layer, not by the package.

| Module | Purpose |
| --- | --- |
| `analytics.py` | The aggregate health summary (`analyze`) and the per-file stream analysis (`analyze_from_index`). |
| `reporter.py` | `generate_report` and `format_report_text`: the analysis plus other commands' JSON outputs, as a report. |
| `recommender.py` | `generate_recommendations`: the analysis crossed with the preferences. |
| `models.py` | The dataclasses the three modules produce and consume. |

## What it reads

The column shapes are in [`indexer.md`](indexer.md) and [`indexer-json-shapes.md`](indexer-json-shapes.md).

| Table | What is read |
| --- | --- |
| `media_item` | The totals, `kind`, `title`, `category_id`, `nfo_status`, `artwork_json`, `date_metadata_refreshed`. |
| `media_stream` | Per file: `codec`, `lang`, `channels`, `width`, `height`, `duration_ms`, `bitrate`, `hdr_format`, `is_atmos`, `is_default`, `forced`, `format`. (`title` and `lang_ietf` are only shown: no recommendation reads them.) |
| `media_file` | `filename`, `size_bytes`, `path_id`, `release_id`, and `deleted_at` (a soft-deleted file is left out). |
| `media_release`, `episode`, `season` | The link from a file to the movie or the show it belongs to; `season.has_poster` for the season poster gaps. |
| `item_attribute` | `dispatch_disk` and `dispatch_path`: the disk distribution, the item paths and the disk filter. |
| `item_issue` | The directory-hygiene issues of the report (`actors_dir_present`, `junk_files`…). |
| `path`, `disk` | The path to disk joins of the per-disk sizes. |

`analyze` needs a finished scan; `analyze_from_index` needs a finished enrich pass (`library-index --mode enrich`): an item
with no `media_stream` row is skipped.

## `analytics.py`

### `analyze(conn) -> AnalysisResult`

The aggregate summary, from the database alone:

- the totals: items, movies (`kind = 'movie'`), shows (`kind = 'show'`) and the total size in GB;
- the NFO breakdown (`valid`, `invalid`, `missing`, a null status counting as missing);
- the poster coverage (`json_extract(artwork_json, '$.poster')`, a null `artwork_json` counting as missing) and
  `seasons_missing_poster`;
- the per-category breakdowns: items, invalid NFOs, missing posters;
- `items_needing_rescrape`: items whose NFO is not valid, or never refreshed (`date_metadata_refreshed IS NULL`);
- the per-disk distribution: `items_per_disk` (from `dispatch_disk`) and `size_per_disk_gb`;
- `top_largest`: the 20 biggest `(title, size_gb)`, resolved through `media_release` or, for an item with no release,
  through its `dispatch_path`;
- `scan_issues` and `actors_dir_count`, counted from `item_issue`, so the report flags a dirty folder without walking
  the disks.

### `analyze_from_index(conn, disk_filter=None, category_filter=None, max_items=None) -> LibraryAnalysisResult`

The per-file analysis. For each `media_item` it collects the video files reachable through `media_release` (a movie's
releases, an episode's), leaves out the non-video extensions and the soft-deleted files, and builds one `MediaFileAnalysis`
per file:

- HDR comes from `media_stream.hdr_format`: `VideoInfo.hdr` is true only when the column is set.
- Dolby Atmos comes from `media_stream.is_atmos`; a row with no value falls back on the codec and the channel count
  (`eac3` with eight channels or more).
- A subtitle's `format`, `forced` and `is_default` fall back on `"unknown"`, `False`, `False`.
- The subtitle files of a video's folder, as the index lists them, add their language to `subtitle_languages`
  (`core/sidecar_subtitles.py`, the reading of the file's name); a forced one and one naming no language add none.
- The audio profile comes from `deduce_audio_profile`.

`disk_filter` matches `item_attribute.dispatch_disk`, `category_filter` matches `media_item.category_id`, and `max_items`
caps the items in title order.

### `deduce_audio_profile(audio_tracks, subtitle_tracks) -> str`

Languages are compared once folded (`fr`, `fre`, `fra` and `fr-FR` are one language):

- `multi`: two audio tracks or more in different languages;
- `vf`: one audio language, French;
- `vostfr`: one audio language that is not French, with a French subtitle;
- `vo`: one audio language that is not French, without a French subtitle; also the answer for no audio track at all.

## `reporter.py`

`generate_report(analysis_result=None, validation_data=None, recommendation_data=None, disk_statuses=None,
rescrape_data=None) -> LibraryReport`: every argument is optional, and the report holds what is given.
`analysis_result` (from `analyze`) is the source of the totals, the NFO and artwork status, the disk distribution, the
largest items and the scan issues. The other inputs are what other commands wrote:

- `validation_data`: `library_validation.json` (`library-validate`): the valid, fixable and issue counts;
- `recommendation_data`: `library_recommendations.json` (`library-recommend`): the count, the estimated savings, the
  priorities;
- `disk_statuses`: the live free space of each disk;
- `rescrape_data`: `library_rescrape.json` (`library-rescrape`): the fixed, skipped and error counts.

`format_report_text(report)` renders the report as sectioned text (overview, disks, categories, scan issues, validation,
recommendations) with, for each issue, an explanation and the command that fixes it (`library-clean --only junk --apply`,
`library-rescrape --only nfo`). The words come from the interface's strings; `--format json` emits the report's fields.

## `recommender.py`

`generate_recommendations(items, prefs, id_lookup=None) -> LibraryRecommendationResult` crosses the analysis with the
`library` block of `config/encoding.json5` (`LibraryPrefs`, `conf/models/preferences.py`):

- `video.preferred_codec` (`hevc`), `video.fallback_codecs` (`["av1"]`), `video.rejected_codecs`
  (`["mpeg2", "mpeg4"]`), `video.preferred_resolution` (`1080p`), `video.max_size_movie_gb` (`4.0`),
  `video.max_size_episode_gb` (`2.0`);
- `audio.profile_priority` (`["multi", "vf", "vostfr", "vo"]`);
- `subtitles.required_languages` (`["fra"]`);
- `encoding_rules`: per-media overrides. A rule's `criteria` is a `tmdb_id` (exact), a `title` (case-insensitive substring)
  or a `genre`, and it asks for a `resolution`, a `codec` or a `max_size_gb`. The first matching rule wins and makes the
  recommendation `high`. Genre matching is not done yet (it needs the NFO's genres), and there is no `imdb_id` criterion.

The logic:

- **A movie**: the rule override, a rejected codec (`high`) or a non-preferred one (`medium`), an oversize against
  `max_size_movie_gb` (`medium`, `high` beyond twice), an audio profile ranked below the best (`medium`), a missing
  required subtitle language (`low`). The saving is the file's size less the target, or about 40 % of its size for a codec
  change.
- **A show**: disparate codecs across the episodes (`medium`), rejected codecs (`high`), non-preferred codecs (`medium`),
  oversized episodes (`medium`). The saving is the total size less the estimated target.

A conforming item gets no recommendation. Priorities are `high`, `medium`, `low` (`PRIORITY_*`). The result carries
`generated_at`, `total_recommendations`, `estimated_total_savings_gb` and the `items`, each a `Recommendation`: the
`current` and `target` states, the non-empty `reasons`, the `priority`, `estimated_savings_gb`, the ids, and
`matched_rule_index`. A sort (`priority`, `size`, `codec`) is applied by the command.

## `models.py`

| Dataclass | Role |
| --- | --- |
| `NfoStatusCounts`, `ArtworkCounts` | The NFO and poster breakdowns. |
| `AnalysisResult` | The summary `analyze` returns. |
| `VideoInfo`, `AudioTrack`, `SubtitleTrack` | One stream of a file. |
| `MediaFileAnalysis`, `LibraryAnalysisItem`, `LibraryAnalysisResult` | A file, a movie or show with its files, and the whole result of `analyze_from_index`. |
| `CurrentState`, `TargetState`, `Recommendation`, `LibraryRecommendationResult` | A recommendation and its container (also the shape of `library_recommendations.json`). |

## Commands

The three commands are in `personalscraper/commands/library/analyze.py` (together with `library-rescrape`, which belongs to
[`maintenance.md`](maintenance.md)); the catalogue of every command is [`commands.md`](commands.md).

| Command | Reads | Writes |
| --- | --- | --- |
| `library-analyze` | `analyze_from_index` | Nothing: it prints the codec and audio-profile distributions. Options `--disk`, `--category`, `--max-items`. |
| `library-recommend` | `analyze_from_index`, then `generate_recommendations` | `library_recommendations.json` in `paths.data_dir`, and a CSV with `--export csv`. Options `--sort priority\|size\|codec`, `--export`, `--disk`, `--category`. |
| `library-report` | `analyze`, then `generate_report` and `format_report_text` | Nothing: it prints the report, from `library_validation.json`, `library_recommendations.json` and `library_rescrape.json` when they exist, with the live free space of each disk. `--format json` prints the fields. |

`library-analyze` does not keep its result: `library-recommend` runs the analysis again inline. `--from-index` is a
no-op kept for the old invocations; the database is the only source. Both need a prior `library-index --mode enrich`,
and say so when no `media_stream` row exists.
