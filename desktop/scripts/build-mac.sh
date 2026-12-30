#!/usr/bin/env bash
set -euo pipefail

DESKTOP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_ROOT="$(cd "$DESKTOP_DIR/.." && pwd)"

echo "==> [1/4] Cleaning stale sidecar staging & verifying app icon"
rm -rf "$DESKTOP_DIR/build/sidecar"

if [[ ! -f "$DESKTOP_DIR/build/icon.icns" || ! -f "$DESKTOP_DIR/build/icon.png" ]]; then
  PYTHON_BIN="$REPO_ROOT/backend/.venv/bin/python"
  if [[ ! -x "$PYTHON_BIN" ]]; then
    PYTHON_BIN="python3"
  fi
  "$PYTHON_BIN" "$DESKTOP_DIR/scripts/generate-icon.py"
fi

echo "==> [2/4] Ensuring Electron desktop dependencies are installed"
(
  cd "$DESKTOP_DIR"
  if [[ ! -d node_modules ]]; then
    npm install
  fi
)

echo "==> [3/4] Packaging lightweight macOS .app / .dmg"
(
  cd "$DESKTOP_DIR"
  rm -rf release
  npx electron-builder --mac
)

echo "==> [4/4] Build complete. Artifacts:"
find "$DESKTOP_DIR/release" -maxdepth 2 \( -name "*.dmg" -o -name "*.app" \) -print0 | while IFS= read -r -d '' item; do
  SIZE="$(du -sh "$item" | awk '{print $1}')"
  echo "  - $item ($SIZE)"
done
