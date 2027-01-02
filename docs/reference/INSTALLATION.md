# Installation

Setting up TorrentMate: the engine (`personalscraper`, the command `torrentmate` is its alias) and its interface. This page
covers a development checkout and the pieces a deployed environment needs; the deployed environments themselves (clones,
PM2 apps, deploy scripts) are in [`operations.md`](operations.md). See also [`MANUAL.md`](MANUAL.md) for the use and
[`CONFIGURATION.md`](CONFIGURATION.md) for the configuration.

## Requirements

### System

| Requirement | Version | Why |
| --- | --- | --- |
| **Python** | 3.12 or later | `requires-python = ">=3.12"`. `uv` fetches one if the machine has none. |
| **uv** | current | Installs the backend exactly from `uv.lock`; every command in this documentation can be prefixed with `uv run`. |
| **Node.js** | 22 | Builds the interface (`webui/design`) and runs the maquette's checks. |
| **Redis** | 5.0 or later | Relays the events of the engine to the interface (a Redis stream), one key per environment. |
| **PM2** | global (npm) | Keeps the web and the supervisor of a deployed environment running. |
| **ffmpeg** (with `ffprobe`) | current | Trailer handling, and the streams, codecs and languages read for the NFOs. |
| **MediaInfo** | current | The indexer's file analysis (`pymediainfo` needs the library). |
| **unrar** or **unar** | current | Extracts RAR archives before the scrape (`rarfile`'s backend). |
| **rsync** | the system's | Moves media to permanent storage. |
| **macFUSE** and **ntfs-3g** | optional | Only if the storage disks are NTFS volumes ([`storage.md`](storage.md)). |
| A reverse proxy | optional | TLS and the public host of a deployed web; the proxy's configuration is the operator's ([`operations.md`](operations.md)). |

On macOS with Homebrew:

```bash
brew install uv node redis ffmpeg media-info unrar
npm install -g pm2          # there is no Homebrew formula for PM2
brew services start redis
```

### External services

- **qBittorrent** with its web API enabled.
- A **TMDB** account with an API key — <https://www.themoviedb.org/settings/api>.
- A **TVDB** account with an API key (v4) — <https://thetvdb.com/dashboard/account/apikeys>.
- A **Plex** server, for the sign-in of the interface and the library refresh after a dispatch.
- Optional: an **OMDb** key (IMDb and Rotten Tomatoes ratings), a **Trakt** client id (recommendations), a **YouTube** key
  and cookies (trailers), a Healthchecks URL (heartbeat), a Firebase service account (push), and the tracker accounts you
  acquire from. Every credential is described in [`CONFIGURATION.md`](CONFIGURATION.md).

## Install the checkout

```bash
git clone <repository url> torrent-mate
cd torrent-mate

uv sync --locked --extra dev      # creates .venv from uv.lock; without activating it, prefix commands with `uv run`
source .venv/bin/activate         # the commands below are then found as written
./hooks/install.sh                # once per clone: sets core.hooksPath to hooks/ (never the global git config)
```

This installs the `personalscraper` package in editable mode, the commands `torrentmate` and `personalscraper` (the same
entry point), and the development tools. `make install-dev` runs the same `uv sync --locked --extra dev`.

`hooks/install.sh` is idempotent: it writes `core.hooksPath = hooks` (relative, so each worktree runs its own branch's hooks)
into the clone's `.git/config` and refuses to run outside a git repository. The `commit-msg` hook refuses a commit message
that is not in Conventional Commits form or carries a version prefix or an AI attribution.

## Create the configuration

```bash
personalscraper init-config          # copies config.example/ to ./config/, asking for the key values
```

`--yes` accepts the defaults, `--output PATH` names another directory, `--force` overwrites an existing one (the old
directory is kept beside it as `<name>.bak`) and `--dry-run` previews. The layout is in
[`config-overlay-layout.md`](config-overlay-layout.md). Three files hold what only you know:

| File | What to write |
| --- | --- |
| `config/disks.json5` | The disks you store media on: a name, the mounted path, the categories each takes. The template's disk is an example, and nothing is filed until yours replace it. |
| `config/torrent.json5` | qBittorrent's `host` and `port`, and its `production_scope` (next section). |
| `config/web.json5` | `plex_forward_url`, the address the interface is opened at. Opened without TLS, set `cookie_secure: false` too, or the browser may keep no session. |

## Choose the environment

Every command refuses to start until `PERSONALSCRAPER_ENV` names the environment, in `.env` or in the shell.

**`prod` is an installation of your own.** It asks for two settings more, without which `web` and `supervise` stop with the
reason: `web.plex_forward_url`, and a `production_scope` on the torrent client, which says which torrents are not its own.
With no other installation on the same qBittorrent, the template's names are right as they are:

```json5
qbittorrent: { enabled: true, host: "localhost", port: 8080, production_scope: {
  sandbox_categories: ["tm-preprod", "tm-dev"],
  instance_tags: ["tm-prod"],
  ratio_tag: "rwk-prod",
}},
```

**`dev` is for working on the code**, beside an installation or alone. It writes only where a marker says it may, and each
of these is refused with its reason while it is missing:

```bash
mkdir -p .data && echo dev > .data/.tm-environment    # paths.data_dir belongs to dev
touch "/path/to/your/disk/.tm-dev-root"               # on each mounted disk or staging folder it may write to
```

then, in the configuration, a `web.stream_key` of its own (`"personalscraper:events:dev"`) and a `scope` on the torrent
client in place of `production_scope` (the form is in `config/torrent.json5`).

**A deployed environment** keeps its configuration **outside every git working tree**, in a directory of its own
(`~/.torrentmate/config-<environment>`), named by `PERSONALSCRAPER_CONFIG` in its PM2 app; that directory is a local git
repository (no remote) in which the application commits each change it saves. After an update of the code,
`personalscraper init-config --sync` adds the keys the template gained, without ever changing a value.

## Credentials

```bash
cp .env.example .env
```

Name the environment and fill at least the credentials of the services you use. The first three are required: without them
a command stops and names the one that is missing.

```ini
PERSONALSCRAPER_ENV=prod
TMDB_API_KEY=<your TMDB key>
TVDB_API_KEY=<your TVDB key>
QBIT_PASSWORD=<your qBittorrent password>
PLEX_URL=http://localhost:32400
PLEX_TOKEN=<your Plex server's token>
```

`.env` holds credentials only; hosts and ports live in `config/torrent.json5` (`clients.qbittorrent.host` and `.port`). The
file is never committed. A deployed environment points `PERSONALSCRAPER_ENV_FILE` at its own secrets file instead, loaded
alone. The full list of variables is in [`CONFIGURATION.md`](CONFIGURATION.md).

## The staging area

On its first run the pipeline creates the staging tree under `paths.staging_dir` and logs one warning,
`staging_tree_created`, which is expected. No manual `mkdir` is needed. The layout is described in
[`MANUAL.md`](MANUAL.md#the-staging-layout).

## The first full scan

Run `personalscraper library-scan` (a full scan of every disk, to its end) before the first follow is served. The
acquisition engine answers « the library owns it » or « it does not » only from an index that holds a completed full
scan, so on a new install it enqueues, grabs and closes nothing until that first scan completes, and says
`ownership_unknown` with its reason (`index_missing`, `never_scanned`, `scan_running`, `disks_unfinished`). A full scan that could not read a disk the config lists (unmounted, wrong
volume, open breaker) completes without making the index known: mount the disk and scan again, or remove it from the
config when it is gone for good.

## Check the installation

```bash
personalscraper --version            # the CLI is reachable
personalscraper run --dry-run        # previews the pipeline, changes nothing; qBittorrent must answer
make lint                            # ruff check, ruff format --check, mypy
```

The tests of what you touch run with `pytest`; the suites and their markers are in [`testing.md`](testing.md). A heavy local
run goes through `scripts/heavy.sh`, which admits it against the machine's budget.

## Open the interface

Build it, publish it in a folder the server reads, then start the two processes, each in a terminal of its own:

```bash
(cd webui/design && npm ci && npm run build:app)
python scripts/publish-interface.py webui/design/dist .data/interface

personalscraper web --interface .data/interface       # http://127.0.0.1:8713
personalscraper supervise                             # starts the runs, the downloads' follow-up and the scheduled jobs
```

The interface asks for a sign-in. In `prod` it is through Plex: the owner of the Plex server becomes the first Admin. In
`dev`, where Plex may be absent, `personalscraper accounts create-owner EMAIL --name NAME --plex-id 1 --plex-uuid dev
--plex-username dev` makes that account with a password, asked twice and hidden (12 characters or more, with a capital, a
figure and a special character). The other accounts are made in the interface, « Comptes ».

The scheduled jobs (the search for what you follow, the nightly scans) stay off until `schedules.enabled` is true in
`config/schedules.json5`.

Assistants connect to `/mcp` on the same address ([`mcp-server.md`](mcp-server.md)). A reverse proxy that sends
the whole host to `web` needs nothing; one that routes by path must send `/mcp` to it too, pass the
`Authorization` header and keep `Host`, and its access log must not record that header.

## Run it

- **In development**, run a command directly (`personalscraper run`, `personalscraper library-scan`, …); the commands are in
  [`commands.md`](commands.md). `personalscraper web --port N` takes a port of your own; do not use one a
  deployed environment's proxy points to.
- **In a deployed environment**, PM2 keeps the web and the supervisor running, the poller keeps the clone current, and the
  supervisor starts the runs and the scheduled jobs. Setting that up (the clones, the venvs, the overlay and secrets files,
  the data directory's marker, the proxy, the first sign-in) is [`operations.md`](operations.md).
- **PM2 across a reboot.** After the apps are running, `pm2 save` stores the list and `pm2 startup` prints the command that
  restores it at boot (it needs `sudo`, run it yourself).

## Update

```bash
git pull
uv sync --locked --extra dev
personalscraper init-config --sync --dry-run   # what the new template adds to a configuration, if anything
```

A deployed clone updates itself: promoting `staging` or `prod` makes the autodeploy poller rebuild and restart it
([`operations.md`](operations.md#getting-code-to-an-environment)).

## Uninstall

```bash
pm2 delete torrentmate-app torrentmate-supervisor torrentmate-autodeploy   # the preprod's: torrentmate-web-staging personalscraper-preprod-watch
pm2 save
```

Then remove the clones, the venvs, the environment's configuration and secrets, and its data directory. The media on the
disks are never touched by an uninstall.
