#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [[ ! -f "$ROOT_DIR/.env" ]]; then
  cp "$ROOT_DIR/.env.example" "$ROOT_DIR/.env"
  echo "Created .env from .env.example"
fi

echo "Starting demo Order API on http://localhost:8001 ..."
(
  cd "$ROOT_DIR/backend"
  source .venv/bin/activate
  uvicorn order_api:app --reload --port 8001
) &
ORDER_API_PID=$!

echo "Starting Sentinel API on http://localhost:8000 ..."
(
  cd "$ROOT_DIR/backend"
  source .venv/bin/activate
  uvicorn main:app --reload --port 8000
) &
BACKEND_PID=$!

echo "Starting frontend on http://localhost:5173 ..."
(
  cd "$ROOT_DIR/frontend"
  npm run dev
) &
FRONTEND_PID=$!

trap 'kill $ORDER_API_PID $BACKEND_PID $FRONTEND_PID 2>/dev/null || true' EXIT
wait

