#!/usr/bin/env bash
#
# deploy.sh — the ONLY sanctioned way to build + serve TorrentMate (PROD).
#
# The git flow's rule (docs/features/git-flow/DESIGN.md):
#
#     ONLY `prod` IS DEPLOYED. If it is deployed, it is on `prod`.
#     `prod` moves only through scripts/promote.sh, on the operator's word.
#
# Run this INSIDE v1's production clone (~/deploy/torrentmate-app, tracks `prod`) with its venv
# (TM_VENV). Why the guards: a build from a dirty or non-prod tree would serve non-committed code.
# This script refuses unless the tree is a clean `prod` in sync with origin/prod, builds the
# application, publishes and stamps it (scripts/build-app.sh), restarts the web and the supervisor
# — the supervisor between two works — and fails unless the health route answers the commit just
# deployed and a new supervisor holds its lease.
#
# Usage:  ./scripts/deploy.sh
#   TM_SUPERVISOR_IDLE_WAIT  seconds waited for the work in progress (default 1800).
#   TM_SUPERVISOR_BACK_WAIT  seconds waited for the new supervisor (default 120).
#   TM_HEALTH_TRIES          health route tries, 2 s apart (default 15).
#
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && git rev-parse --show-toplevel)"
cd "$REPO"

# Per-clone venv (isolation from the dev editable install — avoids the
# stale-editable-finder incident class). Override with TM_VENV if relocated.
VENV="${TM_VENV:-$HOME/deploy/torrentmate-app-venv}"
CONFIG="$HOME/.torrentmate/config-prod"
PORT=8710
HEALTH_URL="http://127.0.0.1:${PORT}/api/v1/health"
# The PM2 apps of v1's production (ecosystem.config.js).
APPS="torrentmate-app,torrentmate-supervisor"
SUPERVISOR_APP="torrentmate-supervisor"

fail() { printf '\n❌ DEPLOYMENT REFUSED: %s\n' "$*" >&2; exit 1; }

# ── Guard 0: production's overlay must exist if this clone's apps pin it ──────
# A boot without it is a silent no-op (no stores, no state).
if grep -q '.torrentmate/config-prod' ecosystem.config.js 2>/dev/null; then
  [ -d "$CONFIG" ] || fail "production's overlay $CONFIG does not exist — v1's production is not prepared"
fi

# ── Guard 1: must be on `prod` ────────────────────────────────────────────────
branch="$(git rev-parse --abbrev-ref HEAD)"
[ "$branch" = "prod" ] || fail "branch '$branch' is not prod. ONLY prod is deployed."

# ── Guard 2: working tree must be clean (no uncommitted code can be served) ────
if [ -n "$(git status --porcelain)" ]; then
  git status --short >&2
  fail "working tree not clean — commit or stash first. Uncommitted code is NEVER deployed."
fi

# ── Guard 3: local prod must equal origin/prod (no un-pushed / diverged code) ──
timeout 30 git fetch --quiet origin prod || fail "git fetch origin prod failed (network?)."
local_sha="$(git rev-parse HEAD)"
remote_sha="$(git rev-parse origin/prod)"
[ "$local_sha" = "$remote_sha" ] \
  || fail "local prod ($local_sha) ≠ origin/prod ($remote_sha). Run 'git pull --ff-only origin prod' first."

# ── Guard 4: the prod venv must exist (per-clone isolation) ───────────────────
[ -x "$VENV/bin/python" ] \
  || fail "prod venv not found: $VENV (expected $VENV/bin/python). Create it first (python -m venv \"$VENV\") or export TM_VENV."

# ── Guard 4b: uv must be reachable and the lock must exist and match pyproject.toml (checked BEFORE the build wipes anything) ──
# The backend is installed from uv.lock, never re-resolved from pyproject.toml. PM2's PATH may lack
# Homebrew's bin, hence the explicit fallback; override with TM_UV.
UV="${TM_UV:-$(command -v uv || true)}"
if [ -z "$UV" ] && [ -x /opt/homebrew/bin/uv ]; then UV=/opt/homebrew/bin/uv; fi
{ [ -n "$UV" ] && [ -x "$UV" ]; } || fail "uv not found (install it, or export TM_UV=/path/to/uv)."
[ -f uv.lock ] || fail "uv.lock missing — the backend installs from the lock."
"$UV" lock --check >/dev/null 2>&1 \
  || fail "uv.lock is out of date with pyproject.toml (run 'uv lock' and commit it)."

printf '✓ prod clean and in sync @ %s — building the SPA…\n' "$local_sha"

# ── Build, install, publish, stamp ────────────────────────────────────────────
TM_UV="$UV" "$REPO/scripts/build-app.sh" "$VENV" "$local_sha" || fail "the build failed — nothing was restarted."

# ── Restart the web and the supervisor, the supervisor between two works ──────
supervisor() {
  PERSONALSCRAPER_ENV=prod PERSONALSCRAPER_CONFIG="$CONFIG" "$VENV/bin/python" scripts/supervisor_watch.py "$@"
}
supervisor idle --timeout "${TM_SUPERVISOR_IDLE_WAIT:-1800}" \
  || printf '⚠ a work is still running — restarting anyway: it goes on, and the new supervisor adopts it.\n' >&2
old_pid="$(supervisor pid "$SUPERVISOR_APP" || true)"

# startOrRestart (not restart): a deploy must START an app that is not running. Uses this clone's
# own tracked ecosystem.config.js (absolute-path entries).
if ! out="$(pm2 startOrRestart ecosystem.config.js --only "$APPS" --update-env 2>&1)"; then
  printf '⚠ pm2 startOrRestart --only %s failed:\n%s\n' "$APPS" "$out" >&2
fi

failed=false

# ── Post-check: the public health route answers THIS commit ───────────────────
# The route answers the commit read at boot, so a process that did not restart is caught.
# Retry loop: pm2 restart is async — the new process may not be listening yet.
served_sha=""
tries="${TM_HEALTH_TRIES:-15}"
for i in $(seq 1 "$tries"); do
  served_sha="$(curl --connect-timeout 5 --max-time 10 -sf "$HEALTH_URL" \
    | "$VENV/bin/python" -c 'import json,sys; print(json.load(sys.stdin).get("buildCommit",""))' 2>/dev/null || true)"
  [ "$served_sha" = "$local_sha" ] && break
  [ "$i" -lt "$tries" ] && sleep 2
done
if [ "$served_sha" != "$local_sha" ]; then
  printf '\n❌ Deployed (prod): %s — but %s answers buildCommit="%s".\n   Check: pm2 logs torrentmate-app\n' \
    "$local_sha" "$HEALTH_URL" "$served_sha" >&2
  failed=true
fi

# ── Post-check: a new supervisor holds its lease ──────────────────────────────
if ! supervisor back "$SUPERVISOR_APP" --old-pid "$old_pid" --timeout "${TM_SUPERVISOR_BACK_WAIT:-120}"; then
  printf '\n❌ Deployed (prod): %s — but %s did not come back.\n   Check: pm2 logs %s\n' \
    "$local_sha" "$SUPERVISOR_APP" "$SUPERVISOR_APP" >&2
  failed=true
fi

$failed && exit 1

printf '\n✅ Deployed (prod): %s\n   %s answers this commit · %s holds its lease\n' \
  "$local_sha" "$HEALTH_URL" "$SUPERVISOR_APP"
