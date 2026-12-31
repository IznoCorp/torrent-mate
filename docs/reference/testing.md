# Testing Reference

Three-tier test taxonomy, decision tree, runtime budgets, run commands, and fixture reference.

## Three-Tier Taxonomy

| Tier            | Location             | What it tests                                                      | Mocking strategy                                    |
| --------------- | -------------------- | ------------------------------------------------------------------ | --------------------------------------------------- |
| **Unit**        | `tests/<module>/`    | Single function or class, pure logic                               | All I/O mocked (no disk, no network, no subprocess) |
| **Integration** | `tests/integration/` | Module interactions, real filesystem, real subprocesses            | Network and external services mocked                |
| **Manual E2E**  | `tests/e2e/`         | Full pipeline with real qBit, real torrents, real APIs, real disks | Nothing mocked — requires live environment          |

Unit and integration tests run automatically in CI (related tests on a pull request, the whole suite at the entry into `develop`; see [CI: the related tests](#ci-the-related-tests)) and via `make test`.
Manual E2E tests are excluded from the default suite — they require a live qBittorrent instance and API keys.

## Decision Tree — Where Does My New Test Go?

```
What does the test touch?
│
├── Single function or class, pure logic only
│   └─→ UNIT  (tests/<module>/)
│
├── Multiple modules together, real filesystem, OR real subprocess
│   but network/external APIs are mocked
│   └─→ INTEGRATION  (tests/integration/)
│
└── Real qBittorrent, real .torrent files, real TMDB/TVDB API,
    or real storage disks
    └─→ MANUAL E2E  (tests/e2e/)
        requires: qBit running + API keys in .env
```

Rule of thumb: mock **network** → integration.
Mock **everything** → unit. Mock **nothing** → manual E2E.

**No test reaches what it does not serve.** `tests/_stay_home/` refuses every connection and every name lookup to anything but a
port the tests themselves opened on this machine, with an error that names the address. The attempt is written down too: when the
application catches the error, the test still fails at its end, told the address and who asked. The Python processes a test starts are
guarded alike; another program (`git`, `node`) is not. A test that meets it lacks a double: give it one. Only the markers of the tests
run by hand on a real service (`network`, `e2e`, `e2e_torrent`, `e2e_idempotence`, `app_e2e`) let a test out.

## Runtime Budget per Tier

| Tier                                  | Budget                         | Enforced by                                  |
| ------------------------------------- | ------------------------------ | -------------------------------------------- |
| Unit                                  | ≤ 10 s                         | Budget (advisory)                            |
| Integration                           | ≤ 20 s                         | Budget (advisory)                            |
| **Total default suite** (`make test`) | **≤ 30 s**                     | CI hard limit                                |
| Manual E2E (per test)                 | `ceil(GB) × 3 min, min 10 min` | computed in `wait_for_completion` (see note) |

> **E2E timeout is not a pytest marker.** There is no `timeout` marker in
> `pyproject.toml` (the registered markers are listed under
> [Markers](#markers) below). For torrent E2E, the budget is computed
> dynamically from the total torrent size in
> `TorrentSetup.wait_for_completion` (`tests/e2e/setup_torrents.py`):
> `timeout_minutes = max(ceil(total_gb) * 3, 10)`. When the download exceeds
> that budget, `wait_for_completion` raises a `TimeoutError` — pytest itself
> imposes no per-test timeout.

## How to Run Each Tier

### Default suite — unit + integration (CI, everyday use)

```bash
make test                               # unit + integration, parallel
python -m pytest -v                     # same, verbose
python -m pytest tests/ -x -q          # stop on first failure
```

### Unit tests only

```bash
python -m pytest tests/ --ignore=tests/integration --ignore=tests/e2e -q
```

### Integration tests only

```bash
python -m pytest tests/integration/ -q
```

### Manual E2E — real qBittorrent + real torrents

Requires qBittorrent running and credentials configured in `.env`:

```bash
python -m pytest -m e2e_torrent -v -s   # 3 pipeline tests (movie, tvshow, mixed CLI)
```

Dispatch always runs in dry-run mode — storage disks are never modified.
All staging artifacts and qBit test torrents are cleaned up after each test.

### Roundtrip E2E — scrape accuracy

Requires TMDB/TVDB API keys in `.env`:

```bash
python -m pytest -m roundtrip -v -s    # 2 tests (movie + tvshow roundtrip matching)
```

## CI: the related tests

`scripts/choose-tests.py` plans the Python tests of a CI run (job `test-plan`); `test-shard` runs
each shard of the plan; `test`, the required check, is red unless every shard passed. The plan's line
in the log says which folders ran and why, or `whole suite: <path>`.

- **Whole suite**: every push to `develop`, save « One run per tree » below (eight shards at most, balanced on
  `scripts/test-durations.json`), a pull request into `prod` or `main`, the label `every-test`,
  the label `full-suite`, an empty diff, and any path the map cannot answer for (below).
- **The switch**: the repository variable `CI_WHOLE_SUITE` set to `true` (Settings → Secrets and
  variables → Actions → Variables) puts the whole suite back on every run, with no pull request;
  delete it, or set anything else, to narrow again.
- **Related** (a pull request): for each changed path —
  - `personalscraper/<pkg>/…` (or `personalscraper/app|api/<sub>/…`): `tests/<key>/`,
    `tests/unit/<key>/`, and every test file importing that package (directly, or through a
    non-root conftest or a `tests.*` helper), plus the entry tests (`tests/cli/`,
    `tests/commands/`, `tests/app_e2e/` and the files importing the CLI or the composition root);
  - a test file: itself (a root test file) or its directory; any other file of a test folder: its
    top folder;
  - `docs/`, `*.md`, `webui/`, `contract/`: the test files naming the path or its folder in a string;
  - plus the pins: `tests/architecture/`, `tests/enforce/`, `tests/reports/`, `tests/unit/i18n/` and
    the contract and rights tests (about 40 s).
- **Fail-closed** (whole suite): a deleted or renamed path, a top-level `personalscraper` module,
  `core/`, `conf/`, `i18n/`, a namespace `__init__`, the packages the root conftest imports, a
  conftest, `tests/_doubles/`, `tests/fixtures/`, a root helper of `tests/`, `pyproject.toml`,
  `uv.lock`, `Makefile`, `.github/`, `scripts/`, `hooks/`, `config.example/`, any path the map does not
  know, every module that deletes, moves over or replaces files (the list `DESTROYING`, kept honest by
  a test that greps for those calls), and any failure of the chooser itself.
- **The accepted limit**: imports are read directly, not transitively — a change to a package reaches
  the tests that import it, not those that reach it only through another package. A test that only
  reaches code through a subprocess, `importlib` or the HTTP app is covered by the entry tests and by
  `develop`'s whole run, which `scripts/promote.sh` requires before any deployment.
- **A draft** runs the CI when it is asked: at the label `run-ci-on-draft`, or at `full-suite` or
  `coverage-rollback` added while that one stands; never at a push. To ask again, remove the label and
  put it back.
- **Leaving draft** waits for the head's run, then relies on it like « Any other label » below, when
  that run was asked the same thing (its step « Asked … » records the two labels that change the CI, the base branch and `CI_WHOLE_SUITE`).
- **A label that changes what the CI must do** (`full-suite`, `coverage-rollback`, and on a draft
  `run-ci-on-draft`, added or removed; on a draft a removal starts nothing) replaces the head's run: `ci.yml`'s concurrency cancels the run in progress and the
  new one runs with the new label set, like a push.
- **Any other label** starts one job, not a run. Its run waits in the pull request's concurrency group
  for the head's run, then the `changes` job looks the proof up once (`scripts/ci-label-proof.py`) and
  every other job of `ci.yml` carries `needs.changes.outputs.relied != github.run_attempt` in its
  job-level `if`, so it is skipped with no runner (« The label gate » in `ci.yml`;
  `tests/scripts/test_ci_label_job_standdown.py` pins the clause on every job). It cannot start no job at
  all: a required check reads the latest check suite of the workflow at the head, and a skipped job
  counts as passed, so a label's run skipped on the event alone would turn a red head green. Any doubt
  (no proof, a red or cancelled run, a re-run) leaves `relied` empty or stale and every job runs.

### Proofs: what need not run again

A test file runs again only when something it really executed or read changed since it last passed.

- **The record** (`-p scripts.impact_plugin --impact-record <file>`, every CI shard): per test file, the functions it
  executed under `personalscraper/` and `scripts/` (`sys.monitoring`), the modules it imports, directly or through
  another, the files it opened or asked about, the folders it listed, and the Python processes it started, which
  record themselves. What a worker ran at a module's import, or to compute a memoised value, joins every file
  that uses it.
- **The fingerprint**: the whole content of the test, its helpers and `conftest.py`s; each executed function's body;
  each imported module's top level with function bodies left out; each data file; each listing; and the run-wide
  inputs (`uv.lock`, `pyproject.toml`, the Python version, `ci.yml`, `nightly.yml`, `.github/actions/`, the
  recorder). Only what git does not ignore is an input.
- **The store** (`impact-store.json.gz`, GitHub's cache): a green file of a job that passed is proved; a red one
  loses its proof. A pull request reads develop's store and its own; it cannot write develop's, and a fork cannot
  either. Missing or unreadable: everything runs.
- **Opaque** files, run every time: one that starts a program whose reads nothing tells (`git`, a shell script) in
  the repository or with a path of it.
- **No proof read**: a pull request into `prod` or `main`, the label `every-test`, `CI_WHOLE_SUITE`, and
  `.github/workflows/nightly.yml`, every night on `develop`. The nightly run is red, naming the file, when one fails
  while its proof held: a dependency the recorder misses.
- **Coverage** is computed only when every planned file ran (nightly, a pull request into `prod`, `every-test`, no
  proof yet); a run that skipped proved files says it left the threshold to them.
- **The browser lane** is proved whole or not at all: it is skipped when no file git holds, save `docs/`, the root
  Markdown files and the other tests, changed since it passed (`scripts/impact.py lane`).
- **« Whole suite »** (`scripts/promote.sh`, « One run per tree ») therefore means: every test file of the tree is
  green, run in that run or proved by an earlier one on the same inputs.
- **On this machine**: `make test-impact` runs, of the files in relation with the diff, those the local store
  (`.impact/`) does not prove; `ALL=1` takes every file. A CI proof does not count here: the platform differs.

#### The nightly run

`.github/workflows/nightly.yml`, every night on `develop` (and by hand: `gh workflow run nightly.yml`), runs every test
with no proof read.

- **Who reads it**: a session that promotes. `scripts/promote.sh` prints « last nightly run of every test: … » and says
  `TO READ` for a red one, one older than 36 h, or none; it refuses nothing on it. The session opens the run and
  repairs, or reports, before going on. GitHub also mails a failed scheduled run to the account that last changed its
  cron.
- **Seconds**: it keeps the seconds of each test file over the last five nights in the store, and every plan balances
  its shards on their mean, `scripts/test-durations.json` being the fallback. Nobody rewrites that file by hand.
- **Slowness**, in the job's summary: each test over 30 s, each file that took twice its mean. The run is red for a
  test over 60 s that `scripts/slow-tests.json` does not name with its reason. A pull request's run only warns.

**What the record does not see**, left to the nightly run: a file read by compiled code that was neither opened from
Python nor asked about; an ignored file (a local `.env`); a tool's version on the runner (`ffmpeg`); a value kept by a
memo that is neither a `functools` cache nor declared. A memo of `conftest.py` or of the product that runs repository
code or reads a repository file is a `functools` cache (emptied between files), or says
`scripts.impact_recorder.computing` around the computation and `used` at each answer.

### One run per tree

Work gathers on a wave branch, drafts run no CI, and the wave gets one whole CI: its pull request
into `develop` carries `full-suite`, which makes it run every test and read every scope, as a push
does. The push to `develop` then stops after `changes` when `scripts/ci-tree-proof.py` finds that
this very git tree already passed it (the run is named in the log), still writing the shared caches.
It runs whole otherwise: no merged pull request, a tree that differs from the head or from what the
run tested, no label, a job skipped or red, a later red run, an answer it cannot read, a re-run, or
`CI_WHOLE_SUITE`. `scripts/promote.sh` reads the same proof again before a deployment.

`python3 scripts/choose-tests.py plan --out /tmp/plan --base origin/develop --head HEAD` prints the plan
of a branch; `durations --out scripts/test-durations.json junit-*.xml` rewrites the table from a whole
run's junit artefacts.

## On this machine: the tests of a diff

`python3 scripts/choose-tests.py near [--base origin/develop] [--run]` lists the few tests truly related to this checkout's
diff, uncommitted files included: the tests it changes, the test files importing a changed module (past 6 importers, only
the ones named after it), and a changed script's namesake test. `--run` runs them, through `scripts/heavy.sh` as soon as
there is more than one short file. It is no gate: what it leaves out, CI runs.

`python3 scripts/check-no-french.py --base origin/develop` reads only what changed since the fork (the whole package for
the backend's counts, when a module changed; everything, when the guard itself changed). CI runs it whole.

The shards are balanced on the nightly runs' seconds (« The nightly run » above), `scripts/test-durations.json` being
the fallback for a file no night has measured.

## The screen lane's list

`.github/screen-lane.txt` lists, one glob per line, every file of `webui/design/src` (tests, mocks
and the generated contract types left out) that calls an operation that can delete,
move, replace or publish files or data, start a download, lock an account out, or cut running work.
`tests/scripts/test_screen_lane.py` classifies every mutating operation of `contract/openapi.json` (a
new one fails until its author classifies it), and fails on a caller missing from the list or on a
glob that no longer covers a file. Its reader is the github plugin's screen lane. Two limits:

- a pull request stacked on another pull request keeps its review;
- the list is read on the BASE branch: absent, empty or unreadable there, it covers nothing, so it
  must be on `develop` before the lane is first used.

## Fixture Reference

- **`tests/conftest.py`** — root-level conftest. Patches **`tenacity` sleep at
  import time** (module-level `_patch_tenacity_sleep()`): it overrides
  `tenacity.Retrying.__init__` to inject a no-op sleep, so `@retry`-decorated
  code runs its retries instantly without touching the global `time.sleep`.
  This patch must apply before any test module imports retry-decorated code,
  hence it runs at import, not inside a fixture.
- **`tests/integration/conftest.py`** — integration-tier fixtures: temporary staging directory,
  mock qBittorrent client, patched Config, scraper stubs.
- **`tests/fixtures/config.py`** — shared Config factory used by both unit and integration tests.
  Produces a minimal in-memory Config without touching disk.
- **`tests/fixtures/settings_stub.py`** — a real, typed `Settings` stub carrying
  dummy credential values, used by CLI E2E tests so `ProviderRegistry` boots
  through `build_app_context` without a `MagicMock` (which is not
  JSON-serialisable and breaks `TransportPolicy`).

When writing a new test, import fixtures from the nearest `conftest.py` in the hierarchy rather
than duplicating setup logic.

## The release corpus

`tests/fixtures/acquire/release_corpus.json` holds the release names four trackers answered for 25 media, each with
the verdict the identity, audio and content filters must give it (`tests/acquire/test_release_corpus.py`). A wrong
release accepted or a right one refused in production is added there first, with the verdict it must have, and seen
red. It holds names, tracker, language label and category only: no link, no hash, no account figure.

## Feature Map

`tests/feature_map/<codename>.json` maps `test_design_*.py` tests to the design sections they cover.
The files are **generated, never hand-edited**: the pre-commit hook runs
`scripts/update_feature_map.py` when a `test_design_*.py` file is staged, and CI's required
`design-gaps` job runs `update_feature_map.py --check` (drift) and `scripts/audit_design_coverage.py`
(stale anchors and uncovered design sections).

## Golden Files

Each golden file lives in its own per-torrent subdirectory under
`tests/e2e/golden/torrents/expected/<slug>/` (e.g. `jumanji_1995/`,
`malcolm_in_the_middle_s01/`). A subdirectory holds up to four JSON documents,
each adding exact validation on top of the smoke-test assertions:

- `expected_nfo.json` — NFO invariants
- `expected_artwork.json` — artwork existence / minimum sizes
- `expected_structure.json` — directory structure (required files/dirs, forbidden)
- `expected_dispatch.json` — dispatch expectations (action, eligible disks)

E2E tests match a torrent to its golden subdirectory by **fuzzy name match**:
`match_torrent_to_golden` (`tests/e2e/golden.py`) normalizes the torrent name
(stripping release tags, codecs, resolution labels) and scores it against each
slug with `rapidfuzz.fuzz.WRatio`. A match requires a score **≥ 80**; the
best-scoring slug above that threshold is loaded. If no slug scores ≥ 80
(or `expected/` is empty), `match_torrent_to_golden` returns `None` and only
the smoke-test assertions run.

## Lint & Format

```bash
make lint            # ruff check
make format          # ruff format + fix
```

## Markers

All custom pytest markers are registered in `pyproject.toml` under
`[tool.pytest.ini_options]`:

| Marker            | Meaning                                                         |
| ----------------- | --------------------------------------------------------------- |
| `e2e`             | End-to-end tests requiring storage disks and/or live APIs       |
| `roundtrip`       | Torrentify disk media, re-match via API, compare                |
| `e2e_torrent`     | Pipeline E2E with real torrent downloads (manual; costs ratio)  |
| `e2e_idempotence` | E2E idempotence tests on real staging data (manual)             |
| `network`         | Opt-in network tests (gated by `TRAILER_INTEGRATION_TESTS=1`)   |
| `slow`            | Slow perf-regression tests, off by default — run with `-m slow` |
| `darwin_only`     | macOS-only smoke tests (skipped on Linux/Windows CI)            |
| `multifs`         | Filesystem-capability tests using faked mount/stat fixtures     |
| `integration`     | Cross-module characterization / integration tests (not unit)    |

The default suite excludes most of these via `addopts`:

```
addopts = "-m 'not e2e and not e2e_torrent and not e2e_idempotence and not slow and not network'"
```

### Trailers network marker

The `network` marker gates opt-in network integration tests. It is **excluded
by default** via the `addopts` selector above, so the default suite never hits
the network.

To actually run the network tests you need **both**:

1. set `TRAILER_INTEGRATION_TESTS=1` (the env gate is enforced inside the
   fixtures — without it, the tests skip even if you pass `-m network`), and
2. pass `-m network` (to override the default `not network` exclusion):

```bash
TRAILER_INTEGRATION_TESTS=1 python -m pytest tests/trailers/test_integration_network.py -m network -v
```

Requires `TMDB_READ_ACCESS_TOKEN` in environment. Uses a stable Blender Foundation clip (ID aqz-KE-bpKQ, also used in tests/trailers/test_ytdlp_downloader.py).

Hermetic E2E (tests/trailers/test_integration_hermetic.py) runs by default: yt-dlp is mocked to copy
a fixture MP4. Covers the full TrailerFinder -> placement -> state stack without any network call.

## Testing Requirement

Every bug fix MUST have a test reproducing the bug, shown to FAIL against the code before the fix. No exception.
