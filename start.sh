#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ ! -f "$ROOT_DIR/backend/.env" ]; then
  cp "$ROOT_DIR/backend/.env.example" "$ROOT_DIR/backend/.env"
  echo "[init] Created backend/.env from .env.example (edit it to add Telegram token)"
fi

echo "[start] Starting FastAPI backend on http://127.0.0.1:8000 ..."
(
  cd "$ROOT_DIR/backend"
  .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
) &
BACKEND_PID=$!

# Wait until FastAPI is ready before launching Vite so the proxy never logs ECONNREFUSED on boot
for _ in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8000/api/health >/dev/null 2>&1; then
    break
  fi
  sleep 0.3
done

echo "[start] Starting Linux Web UI on http://localhost:5173 ..."
(
  cd "$ROOT_DIR/frontend"
  npm run dev -- --host 127.0.0.1 --port 5173
) &
FRONTEND_PID=$!

cleanup() {
  echo ""
  echo "[stop] Shutting down backend ($BACKEND_PID) and frontend ($FRONTEND_PID)..."
  kill "$BACKEND_PID" "$FRONTEND_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo ""
echo "=================================================="
echo "Crypto Spot Desk (Dry-Run) siap di:"
echo "  UI Linux : http://localhost:5173"
echo "  API Docs : http://127.0.0.1:8000/docs"
echo "Tekan Ctrl+C untuk berhenti."
echo "=================================================="

wait
