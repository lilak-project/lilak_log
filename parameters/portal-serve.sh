#!/usr/bin/env sh
# Portal entry point for the parameters managed service.
#
# Rebuilds the Vite app (src-lilak/ -> dist/) on a start when its sources
# changed since the last build (stale(), below), then runs the
# FastAPI backend (backend/main.py: shared per-project storage + static dist),
# so a portal "stop & start" picks up source changes without a manual build.
# The build is NON-FATAL (a failed build serves the existing dist/), but a
# missing python stops the start with a message in service.log — never a static
# server that answers health with 200 and has no /api.
#
# Invoked by data/parameters/service.json as: sh portal-serve.sh {port}
# The portal also injects PORTAL_PROJECT / PORTAL_PROJECT_DATA into the env.
set -u

ROOT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
# The stack (web_service/) holds lilak_ui/, service_manager/ and lilak_rack/
# (whose racklist/ this service is drawn with). This service sits in lilak_log/.
STACK=$(cd -P "$ROOT_DIR/../.." && pwd)
PORT="${1:-${PORT:-8040}}"
# A sandbox portal (its data root is not this stack's data/) builds into its own
# folder and leaves dist/ alone: dist/ is what the live portal serves.
DIST="$ROOT_DIR/dist"
_stack="${STACK:-$(cd -P "$ROOT_DIR/.." && pwd)}"
if [ -n "${PORTAL_DATA_ROOT:-}" ] && [ "$(cd -P "$PORTAL_DATA_ROOT" 2>/dev/null && pwd)" != "$(cd -P "$_stack/data" 2>/dev/null && pwd)" ]; then
  DIST="$PORTAL_DATA_ROOT/_dist/$(basename "$ROOT_DIR")"
fi

PATH="$PATH:/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin"
export PATH

# Build only when the app's sources — or the kit's — are newer than the last
# build: a start with nothing changed skips Vite's ~2 s (the portal starts
# several of these at once, and each waited on its own build).
KIT="${LILAK_UI_PATH:-$STACK/lilak_ui}"
stale() {
  [ ! -f "$DIST/index.html" ] && return 0
  [ -n "$(find "$ROOT_DIR/src-lilak" "$ROOT_DIR/index.html" "$ROOT_DIR/vite.config.js" "$ROOT_DIR/package.json" \
    "$KIT/src" "$STACK/lilak_rack/racklist" -newer "$DIST/index.html" -print 2>/dev/null | head -n 1)" ]
}
if command -v npm >/dev/null 2>&1 && stale; then
  LILAK_UI_PATH="${LILAK_UI_PATH:-$STACK/lilak_ui}" \
    npm --prefix "$ROOT_DIR" run build -- --outDir "$DIST" --emptyOutDir \
    || echo "[portal-serve] build failed; serving existing dist/" >&2
else
  echo "[portal-serve] npm not on PATH; serving existing dist/" >&2
fi
[ -f "$DIST/index.html" ] || DIST="$ROOT_DIR/dist"   # no build of its own yet: serve the live one

# The shared portal venv has fastapi/uvicorn + lilak_portal_auth.
VENV_PY="${PARAMETERS_PYTHON:-${PORTAL_PYTHON:-$STACK/service_manager/.venv/bin/python}}"   # PORTAL_PYTHON: the portal's own python (a native portal, atomx, runs its own venv)
if [ -x "$VENV_PY" ] && [ -f "$ROOT_DIR/backend/main.py" ]; then
  cd "$ROOT_DIR/backend"
  PARAMETERS_DATA_DIR="${PORTAL_PROJECT_DATA:-$ROOT_DIR/data}" \
  PARAMETERS_DIST_DIR="$DIST" \
    exec "$VENV_PY" -m uvicorn main:app --host 127.0.0.1 --port "$PORT"
fi

echo "[portal-serve] no backend python at $VENV_PY (set PORTAL_PYTHON) or no backend/main.py; not starting" >&2
exit 1
