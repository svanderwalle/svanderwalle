#!/usr/bin/env bash
# Sets up whatever is missing, then starts the app at http://localhost:8000 (demo mode until .env says otherwise).
set -euo pipefail
cd "$(dirname "$0")/.."
[ -f .env ] || cp .env.example .env
[ -x .venv/bin/python ] || python3 -m venv .venv
if ! cmp -s backend/requirements.txt .venv/requirements.installed; then
  .venv/bin/python -m pip install -q --require-hashes -r backend/requirements.txt
  cp backend/requirements.txt .venv/requirements.installed
fi
if [ ! -f frontend/dist/index.html ] || [ -n "$(find frontend/src frontend/package-lock.json -newer frontend/dist/index.html -print -quit)" ]; then
  (cd frontend && npm ci --no-audit --no-fund && npm run build)
fi
cd backend
exec ../.venv/bin/python -m app.cli serve
