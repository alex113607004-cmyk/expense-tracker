#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${PORT:-8000}"
HOST="${HOST:-0.0.0.0}"

if [[ ! -f "$ROOT_DIR/frontend/dist/index.html" ]]; then
  echo "Building frontend..."
  (cd "$ROOT_DIR/frontend" && pnpm build)
fi

cd "$ROOT_DIR/backend"
exec .venv/bin/uvicorn app.main:app --host "$HOST" --port "$PORT"
