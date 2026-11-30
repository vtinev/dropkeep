#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")/.."
for tool in uv npm; do
  command -v "$tool" >/dev/null 2>&1 || { echo "Install $tool before running setup." >&2; exit 1; }
done
(cd backend && uv sync --locked --group dev && uv run pricewatch init)
(cd frontend && npm ci && npm run build)
printf '\nReady. Start with: cd backend && uv run pricewatch serve\n'
