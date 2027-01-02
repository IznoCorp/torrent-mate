#!/usr/bin/env bash
#
# build-app.sh — this clone's v1, ready to be (re)started: the backend installed from uv.lock into
# <venv>, the application built, published into the folder the web process serves, and stamped.
# It starts and restarts nothing: scripts/deploy.sh and scripts/deploy-staging.sh do, and
# production's first build, made before the day on the rehearsed commit, needs no restart.
#
# The stamp and the published application sit side by side in personalscraper/build_stamp/ (git
# ignores it): GET /api/v1/health answers the stamp, `web --interface` serves the build.
#
# Usage:  ./scripts/build-app.sh <venv> <stamp>
#   <venv>   the clone's own virtual environment.
#   <stamp>  what is served: the commit, or "<branch> @ <commit>".
#   TM_UV    the uv to use (default: the one on PATH).
#
set -euo pipefail

VENV="${1:?usage: build-app.sh <venv> <stamp>}"
STAMP="${2:?usage: build-app.sh <venv> <stamp>}"
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO"
UV="${TM_UV:-uv}"
SERVED="personalscraper/build_stamp"

# The machine's one queue, when this machine has one: nine minutes at most, then the build goes on whatever it answered.
QUEUE="$HOME/.claude/deploys/lounisbou/current/plugins/orchestrator/hooks/machine-queue.sh"
if [ -f "$QUEUE" ]; then
  sh "$QUEUE" "$(date +%s)" 0 2 540 "targeted build-app $(basename "$REPO")" >/dev/null || :
fi

# The application: no mocks, checked. The build writes its sign-in pages with `python3`
# (webui/gate_pages.py): the venv's comes first, so PM2's PATH does not choose the interpreter.
(
  cd webui/design
  # `npm ci` removes node_modules and writes it whole again: only where the dependencies named, or the
  # node that installs them, differ from the last install that went through. The stamp is inside
  # node_modules, so an install that fails or is removed leaves none.
  wanted="$( { node --version 2>/dev/null || :; cat package.json package-lock.json; } | git hash-object --stdin)"
  if [ "$(cat node_modules/.installed 2>/dev/null)" != "$wanted" ]; then
    timeout 600 npm ci --no-audit --no-fund
    mkdir -p node_modules
    printf '%s\n' "$wanted" > node_modules/.installed
  fi
  PATH="$VENV/bin:$PATH" timeout 600 npm run build:app
  timeout 120 npm run check:app-bundle
)

# The backend, from the lock: exactly uv.lock (never re-resolved), an exact sync, no `dev` extra.
UV_PROJECT_ENVIRONMENT="$VENV" "$UV" sync --locked --python "$VENV/bin/python" >/dev/null \
  || { printf '❌ uv sync --locked failed (lock out of date with pyproject.toml? broken venv?)\n' >&2; exit 1; }

# Published whole, then stamped: nothing above has touched what is served.
mkdir -p "$SERVED"
"$VENV/bin/python" scripts/publish-interface.py webui/design/dist "$SERVED/interface"
printf '%s\n' "$STAMP" > "$SERVED/BUILD_COMMIT"
