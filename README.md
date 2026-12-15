# TorrentMate

![CI](https://github.com/IznoCorp/torrent-mate/actions/workflows/ci.yml/badge.svg)
[![codecov](https://codecov.io/gh/IznoCorp/torrent-mate/badge.svg)](https://codecov.io/gh/IznoCorp/torrent-mate)

A media triage pipeline and its acquisition loop. Completed torrents are ingested, sorted, cleaned, scraped for metadata
(TMDB and TVDB), verified and filed on the right storage disk, ready for Plex and Kodi. A supervisor runs the pipeline when
downloads complete and fires the scheduled jobs; an installable web application (PWA) drives and watches all of it.

TorrentMate is the product; the Python package and the engine are named `personalscraper`. The command is
`personalscraper`, and `torrentmate` is the same entry point.

## The pipeline

```
download client  →  staging  →  storage disks
                 personalscraper run
```

`ingest` → `sort` → `clean` → `scrape` → `cleanup` → `enforce` → `verify` → `trailers` → `dispatch`. Every step runs on its
own and accepts `--dry-run`; `personalscraper run` chains them.

**Dispatch rules** ([`storage.md`](docs/reference/storage.md)):

- **Movies replace.** A folder of the same name already on a disk is replaced by the staging version.
- **Shows merge.** New episodes are merged into the existing folder, replacing any that exist.
- **A new title** goes to the eligible disk with the most free space.

## What it does

- **Triage pipeline**: idempotent, replayable, with `--dry-run` on every step.
- **Multi-provider scraping**: TMDB for movies, TVDB for shows, OMDb and Trakt for ratings and recommendations; Kodi/Plex
  NFO files and artwork.
- **Multi-disk storage**: routing by category and free space, crash-safe rsync transfers, NTFS-via-macFUSE aware.
- **Library index**: a SQLite database of what the disks hold, with scans, repair and reconciliation (`library-*`).
- **Acquisition**: follow a series, detect aired episodes, search the trackers, grab the best release, cross-seed, and keep
  the seeding obligations of each tracker.
- **Supervisor**: the one process that starts runs, tunnels, acquisitions and the scheduled jobs, under a lease.
- **Trailers**: TMDB → YouTube → `yt-dlp`, placed the way Plex expects.
- **The interface**: a PWA with Plex sign-in, accounts and rights, live events over a WebSocket, push notifications.

## Quick start

```bash
git clone <repository url> torrent-mate
cd torrent-mate

uv sync --locked --extra dev       # .venv from uv.lock; activate it, or prefix commands with `uv run`
./hooks/install.sh                 # once per clone: git hooks (never the global git config)

personalscraper init-config        # seeds config/ from config.example/
cp .env.example .env               # then fill in the credentials (TMDB, TVDB, the torrent client, …)

personalscraper run --dry-run      # preview
personalscraper run                # run
```

The requirements (Python 3.12+, Node 22, Redis, ffmpeg, MediaInfo, unrar, rsync, PM2) are in
[`INSTALLATION.md`](docs/reference/INSTALLATION.md). The gates: `make lint`, and `make check` for the lot-close gate; the
full pytest suite runs in CI.

## Environments

There are three, each a separate instance with its own configuration, secrets, data, disks and PM2 apps: **dev** (a working
checkout), **preprod** (`staging`) and **prod**. Code moves `feature → develop → main → staging → prod`, and `main`,
`staging` and `prod` move only through `scripts/promote.sh`. The topology, the deploy and the way back are
[`operations.md`](docs/reference/operations.md).

## Documentation

Everything lives in [`docs/reference/`](docs/reference/):

| Document | Contents |
| --- | --- |
| [`INSTALLATION.md`](docs/reference/INSTALLATION.md) | Requirements, installation, first configuration |
| [`MANUAL.md`](docs/reference/MANUAL.md) | Using the pipeline, the library, the acquisition and the interface |
| [`CONFIGURATION.md`](docs/reference/CONFIGURATION.md) | Every environment variable and configuration key |
| [`config-overlay-layout.md`](docs/reference/config-overlay-layout.md) | The configuration files, the merge rules, how the application writes them |
| [`commands.md`](docs/reference/commands.md) | The CLI, the scheduled jobs and their commands, the make targets |
| [`operations.md`](docs/reference/operations.md) | The environments, the processes, the deploy, monitoring, the way back |
| [`architecture.md`](docs/reference/architecture.md) | The module map and the contracts |
| [`storage.md`](docs/reference/storage.md), [`naming.md`](docs/reference/naming.md) | Disks, move rules, naming |
| [`scraping.md`](docs/reference/scraping.md), [`external-ids-flow.md`](docs/reference/external-ids-flow.md) | Metadata, NFO, artwork, cross-provider ids |
| [`indexer.md`](docs/reference/indexer.md), [`event-bus.md`](docs/reference/event-bus.md), [`logging.md`](docs/reference/logging.md) | The library index, the events, the logs |
| [`method.md`](docs/reference/method.md), [`testing.md`](docs/reference/testing.md) | How the work is done and tested |

`CLAUDE.md` holds the reference index with the rest (the provider APIs, the product's constitution, the interface's
architecture). The interface's prototype is `webui/design/`, with its developer notes in `webui/README.md`.

## Project layout

```
torrent-mate/
├── personalscraper/    the Python package: engine (ingest, sorter, process, scraper, enforce, verify, dispatch,
│                       indexer, trailers, acquire), application layer (app/) and the HTTP API (http_v1/)
├── webui/              the interface: the maquette (design/) and its harness
├── contract/           the OpenAPI contract between the interface and the server
├── tests/              unit, integration and end-to-end tests
├── docs/               reference/ (the documents above), features/ (designs of each feature)
├── scripts/            promote.sh, deploy scripts, guards, heavy.sh
├── config.example/     the configuration template (JSON5 overlays)
├── .env.example        the credentials template
├── ecosystem.config.js PM2 apps: web, supervisor and autodeploy of the deployed environments
└── Makefile            make test / lint / check / format / openapi
```

## Technologies

Python 3.12+ with Typer (CLI) and Pydantic; FastAPI and Uvicorn (the HTTP API); SQLite (three stores per environment);
Redis Streams (the live events); TypeScript, React and Vite (the interface, a PWA); `guessit` and `rapidfuzz` (names);
`rsync` (transfers); `structlog` and `rich` (logs and console); `pymediainfo` and `ffprobe` (stream analysis); `yt-dlp`
(trailers); `qbittorrent-api` and `transmission-rpc` (torrent clients); `tenacity` (retries); `json5` (commented
configuration).
