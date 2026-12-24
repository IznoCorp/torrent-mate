#!/usr/bin/env bash
#
# deploy-staging.sh — build `staging` in THIS (staging) clone and restart the
# preprod's v1.
#
# The git flow (docs/features/git-flow/DESIGN.md): `staging` moves only through
# scripts/promote.sh, by fast-forward from `main`, when a user story is complete
# — it is no longer a playground a feature branch is checked out on. This
# script serves `staging` alone, clean and equal to origin/staging; the stamp
# records "branch @ sha" so what is live on staging is always verifiable via
# GET /api/v1/health.
#
# Staging is the PREPROD (k2-prep DESIGN): its apps run in the `staging`
# environment on their own overlay, secrets, data_dir and disk roots — see
# ecosystem.config.js. This script restarts those apps alone, never one of prod's,
# and fails unless the health route answers this build and, when the preprod's
# jobs are started, a new supervisor holds its lease.
#
# Run this INSIDE the staging clone with the staging venv (TM_STAGING_VENV).
#
# The deploy then ends RED unless every app ecosystem.config.js declares for the preprod (the
# supervisor first) is online in PM2 from this clone: jobs left off by an unmet precondition, or a
# supervisor that is stopped, make a deploy that did not finish. One exception besides --first-run: a
# supervisor held on purpose by its marker, .supervisor-held (scripts/start-preprod.sh), excused for that run only.
#
# Usage:  ./scripts/deploy-staging.sh [--first-run]
#   --first-run      the preprod's first deploy: the check that every app is online is SKIPPED, and said.
#   TM_HEALTH_TRIES  health route tries, 2 s apart (default 15).
#   The supervisor's waits: see scripts/start-preprod.sh.
#
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && git rev-parse --show-toplevel)"
cd "$REPO"

# Per-clone staging venv (isolation from the dev editable install and from the
# prod clone). Override with TM_STAGING_VENV if relocated.
VENV="${TM_STAGING_VENV:-$HOME/staging/torrentmate-venv}"
PORT=8711
HEALTH_URL="http://127.0.0.1:${PORT}/api/v1/health"

fail() { printf '\n❌ STAGING DEPLOYMENT REFUSED: %s\n' "$*" >&2; exit 1; }

first_run=false
for arg in "$@"; do
  case "$arg" in
    --first-run) first_run=true ;;
    *) fail "unknown argument '$arg' (usage: deploy-staging.sh [--first-run])." ;;
  esac
done

# ── Guard 1: only ever serve committed code (dirty tree refused) ──────────────
if [ -n "$(git status --porcelain)" ]; then
  git status --short >&2
  fail "working tree not clean — commit first (only committed code is tested)."
fi

# ── Guard 2: must be `staging`, equal to origin/staging ───────────────────────
branch="$(git rev-parse --abbrev-ref HEAD)"
[ "$branch" = "staging" ] || fail "branch '$branch' is not staging. ONLY staging is deployed here."
timeout 30 git fetch --quiet origin staging || fail "git fetch origin staging failed (network?)."
sha="$(git rev-parse HEAD)"
remote_sha="$(git rev-parse origin/staging)"
[ "$sha" = "$remote_sha" ] \
  || fail "local staging ($sha) ≠ origin/staging ($remote_sha). Run 'git pull --ff-only origin staging' first."

# ── Guard 3: the staging venv must exist (per-clone isolation) ────────────────
[ -x "$VENV/bin/python" ] \
  || fail "staging venv not found: $VENV (expected $VENV/bin/python). Create it first (python -m venv \"$VENV\") or export TM_STAGING_VENV."

# ── Guard 4b: uv must be reachable and the lock must exist and match pyproject.toml (checked BEFORE the build wipes anything) ──
# The backend is installed from uv.lock, never re-resolved from pyproject.toml. PM2's PATH may lack
# Homebrew's bin, hence the explicit fallback; override with TM_UV.
UV="${TM_UV:-$(command -v uv || true)}"
if [ -z "$UV" ] && [ -x /opt/homebrew/bin/uv ]; then UV=/opt/homebrew/bin/uv; fi
{ [ -n "$UV" ] && [ -x "$UV" ]; } || fail "uv not found (install it, or export TM_UV=/path/to/uv)."
[ -f uv.lock ] || fail "uv.lock missing — the backend installs from the lock."
"$UV" lock --check >/dev/null 2>&1 \
  || fail "uv.lock is out of date with pyproject.toml (run 'uv lock' and commit it)."

printf '→ build staging: %s @ %s — building the SPA…\n' "$branch" "$sha"

# ── Build, install, publish, stamp "branch @ sha" ─────────────────────────────
stamp="$branch @ $sha"
TM_UV="$UV" "$REPO/scripts/build-app.sh" "$VENV" "$stamp" || fail "the build failed — nothing was restarted."

# ── Start-or-restart the preprod's PM2 apps ───────────────────────────────────
# The web always; the supervisor only when the preprod is set up — the step says
# loudly which precondition is missing (scripts/start-preprod.sh).
# Its status 3 is not a failure: the supervisor is held by its marker, the web is up.
failed=false
held=false
start_status=0
"$REPO"/scripts/start-preprod.sh "$VENV/bin/python" || start_status=$?
case "$start_status" in
  0) ;;
  3) held=true ;;
  *) printf '⚠ scripts/start-preprod.sh failed — see above\n' >&2; failed=true ;;
esac

# ── Post-check: the public health route answers THIS build ────────────────────
# Retry loop (mirrors deploy.sh): startOrRestart is async and the app rebuilds
# its context (provider registry, …) on boot.
served=""
tries="${TM_HEALTH_TRIES:-15}"
for i in $(seq 1 "$tries"); do
  served="$(curl --connect-timeout 5 --max-time 10 -sf "$HEALTH_URL" \
    | "$VENV/bin/python" -c 'import json,sys; print(json.load(sys.stdin).get("buildCommit",""))' 2>/dev/null || true)"
  [ "$served" = "$stamp" ] && break
  [ "$i" -lt "$tries" ] && sleep 2
done
if [ -z "$served" ]; then
  # Nothing served, or no commit in the answer: the web is down or still booting (a boot that
  # applies a store migration listens later), which is not « another commit ».
  printf '\n❌ staging deployed: %s — but the web did not answer within %s s (%s).\n   Check: pm2 logs torrentmate-web-staging\n' \
    "$stamp" "$((tries * 2))" "$HEALTH_URL" >&2
  failed=true
elif [ "$served" != "$stamp" ]; then
  printf '\n❌ staging deployed: %s — but %s answers buildCommit="%s".\n   Check: pm2 logs torrentmate-web-staging\n' \
    "$stamp" "$HEALTH_URL" "$served" >&2
  failed=true
fi

# ── Last word: every app the ecosystem declares for the preprod is online from this clone ──
# The supervisor first. Only a first run, by its explicit flag, is excused.
if $first_run; then
  printf 'ℹ --first-run: the check that every app of ecosystem.config.js is online from this clone is SKIPPED.\n'
elif $held; then
  # The supervisor is held on purpose (a marker, see above): excused for this run, the web is not.
  printf 'ℹ the supervisor is held by the .supervisor-held marker (see above): it is EXCUSED from the check that every app is online, for this run only.\n'
  if ! "$VENV/bin/python" scripts/supervisor_watch.py online staging "$REPO" --without-supervisor; then
    printf '\n❌ staging deployed: %s — but an app ecosystem.config.js declares for the preprod is not online from %s.\n   Check: pm2 list\n' \
      "$stamp" "$REPO" >&2
    failed=true
  fi
elif ! "$VENV/bin/python" scripts/supervisor_watch.py online staging "$REPO"; then
  printf '\n❌ staging deployed: %s — but an app ecosystem.config.js declares for the preprod is not online from %s.\n   Check: pm2 list\n' \
    "$stamp" "$REPO" >&2
  failed=true
fi

$failed && exit 1

printf '\n✅ staging deployed: %s\n   %s answers this build · UI on 127.0.0.1:%s (preprod, its own config)\n' \
  "$stamp" "$HEALTH_URL" "$PORT"
