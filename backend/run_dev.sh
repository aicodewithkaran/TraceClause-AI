#!/usr/bin/env bash
# TraceClause AI - Local Development Runner
# Restricts Uvicorn reload watching to app/ and excludes tests, caches, and .env files
# This prevents mid-job server restarts and "Network Error" connection drops.

set -e
cd "$(dirname "$0")"

echo "Starting TraceClause AI FastAPI Backend (Local Dev)..."
exec ./venv/bin/uvicorn app.main:app \
  --reload \
  --reload-dir app \
  --reload-exclude "tests/*" \
  --reload-exclude ".pytest_cache/*" \
  --reload-exclude "*.pyc" \
  --reload-exclude ".env*" \
  --host 0.0.0.0 \
  --port 8000

