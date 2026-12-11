#!/usr/bin/env sh
# Every check CI runs except the Playwright browser suites.
# Usage: scripts/check.sh [size|backend|frontend|mcp]   (default: all four)
set -eu
cd "$(dirname "$0")/.."
part="${1:-all}"

if [ "$part" = all ] || [ "$part" = size ]; then
  echo "== size"
  scripts/check-size.sh
fi

if [ "$part" = all ] || [ "$part" = backend ]; then
  echo "== backend"
  (cd backend && uv run ruff check . && uv run ruff format --check . && uv run python -m pytest -q)
fi
if [ "$part" = all ] || [ "$part" = mcp ]; then
  echo "== mcp"
  # The folder is named like the SDK package; -P keeps it off sys.path.
  (cd mcp && uv run --no-project --with "mcp>=1.9,<2" --with httpx --with pytest \
    python -P -m pytest -q -p no:cacheprovider --rootdir=. .)
fi
if [ "$part" = all ] || [ "$part" = frontend ]; then
  echo "== frontend"
  (cd frontend && npm run lint && npm run format:check && npm run build && npm run test:unit)
fi
echo "check: all passed ($part)"
