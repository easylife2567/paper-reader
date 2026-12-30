#!/usr/bin/env bash
set -euo pipefail

DESKTOP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_ROOT="$(cd "$DESKTOP_DIR/.." && pwd)"
FRONTEND_DIR="$REPO_ROOT/frontend"
BACKEND_DIR="$REPO_ROOT/backend"
BUILD_VENV="$BACKEND_DIR/.venv-build"
SIDECAR_DIST="$BACKEND_DIR/dist/paperreader-backend"
SIDECAR_STAGE="$DESKTOP_DIR/build/sidecar/paperreader-backend"

echo "==> [1/6] Building frontend bundle (frontend/dist)"
(
  cd "$FRONTEND_DIR"
  if [[ ! -d node_modules ]]; then
    npm ci
  fi
  npm run build
)

echo "==> [2/6] Preparing isolated Python packaging venv & building PyInstaller sidecar (onedir)"
if [[ ! -x "$BUILD_VENV/bin/python" ]]; then
  if command -v uv >/dev/null 2>&1; then
    uv venv "$BUILD_VENV"
  else
    python3 -m venv "$BUILD_VENV"
  fi
fi

if command -v uv >/dev/null 2>&1; then
  uv pip install --python "$BUILD_VENV/bin/python" "$BACKEND_DIR" pyinstaller
else
  "$BUILD_VENV/bin/pip" install --upgrade pip
  "$BUILD_VENV/bin/pip" install "$BACKEND_DIR" pyinstaller
fi

(
  cd "$BACKEND_DIR"
  rm -rf build dist
  "$BUILD_VENV/bin/pyinstaller" --noconfirm --clean paperreader-backend.spec
)

if [[ ! -x "$SIDECAR_DIST/paperreader-backend" ]]; then
  echo "ERROR: PyInstaller sidecar binary missing at $SIDECAR_DIST/paperreader-backend" >&2
  exit 1
fi

echo "==> [3/6] Smoke-testing frozen PyInstaller sidecar binary"
SMOKE_DATA_DIR="$(mktemp -d)"
SMOKE_PORT="$("$BUILD_VENV/bin/python" -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')"
SMOKE_LOG="$SMOKE_DATA_DIR/sidecar.log"
SMOKE_PID=""

cleanup_smoke() {
  if [[ -n "${SMOKE_PID:-}" ]] && kill -0 "$SMOKE_PID" 2>/dev/null; then
    kill -TERM "$SMOKE_PID" 2>/dev/null || true
    for _ in $(seq 1 30); do
      kill -0 "$SMOKE_PID" 2>/dev/null || break
      sleep 0.1
    done
    if kill -0 "$SMOKE_PID" 2>/dev/null; then
      kill -KILL "$SMOKE_PID" 2>/dev/null || true
    fi
  fi
  rm -rf "$SMOKE_DATA_DIR"
}
trap cleanup_smoke EXIT

PAPERREADER_DATA_DIR="$SMOKE_DATA_DIR" \
PAPERREADER_STATIC_DIR="$FRONTEND_DIR/dist" \
PAPERREADER_HOST="127.0.0.1" \
PAPERREADER_PORT="$SMOKE_PORT" \
"$SIDECAR_DIST/paperreader-backend" >"$SMOKE_LOG" 2>&1 &
SMOKE_PID=$!

READY=0
for _ in $(seq 1 100); do
  if ! kill -0 "$SMOKE_PID" 2>/dev/null; then
    echo "ERROR: Sidecar exited unexpectedly during smoke test:" >&2
    cat "$SMOKE_LOG" >&2
    exit 1
  fi
  if curl -fsS "http://127.0.0.1:$SMOKE_PORT/api/health" >/dev/null 2>&1; then
    READY=1
    break
  fi
  sleep 0.15
done

if [[ "$READY" -ne 1 ]]; then
  echo "ERROR: Sidecar failed to become ready within timeout:" >&2
  cat "$SMOKE_LOG" >&2
  exit 1
fi

curl -fsS "http://127.0.0.1:$SMOKE_PORT/api/health" | grep -q '"status":"ok"'
curl -fsS "http://127.0.0.1:$SMOKE_PORT/api/auth/status" | grep -q '"initialized":false'
curl -fsS "http://127.0.0.1:$SMOKE_PORT/api/settings/venues" | grep -q '"venues"'
curl -fsS "http://127.0.0.1:$SMOKE_PORT/" | grep -q '<div id="root">'
curl -fsS "http://127.0.0.1:$SMOKE_PORT/tree" | grep -q '<div id="root">'

kill -TERM "$SMOKE_PID"
wait "$SMOKE_PID" || true
SMOKE_PID=""
rm -rf "$SMOKE_DATA_DIR"
trap - EXIT
echo "    Sidecar smoke test passed."

echo "==> [4/6] Staging sidecar & generating app icon if needed"
rm -rf "$SIDECAR_STAGE"
mkdir -p "$(dirname "$SIDECAR_STAGE")"
cp -R "$SIDECAR_DIST" "$SIDECAR_STAGE"

if [[ ! -f "$DESKTOP_DIR/build/icon.icns" || ! -f "$DESKTOP_DIR/build/icon.png" ]]; then
  "$BUILD_VENV/bin/python" "$DESKTOP_DIR/scripts/generate-icon.py"
fi

echo "==> [5/6] Installing desktop dependencies & packaging macOS .app / .dmg"
(
  cd "$DESKTOP_DIR"
  if [[ ! -d node_modules ]]; then
    npm install
  fi
  rm -rf release
  npx electron-builder --mac
)

echo "==> [6/6] Build complete. Artifacts:"
find "$DESKTOP_DIR/release" -maxdepth 2 \( -name "*.dmg" -o -name "*.app" \) -print0 | while IFS= read -r -d '' item; do
  SIZE="$(du -sh "$item" | awk '{print $1}')"
  echo "  - $item ($SIZE)"
done
