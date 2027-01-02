#!/usr/bin/env bash
# Wrapper: run the cached Playwright CLI (playwright-core/cli.js cli ...)
set -euo pipefail
CLI=$(ls "${LOCALAPPDATA:-$HOME/AppData/Local}"/npm-cache/_npx/*/node_modules/playwright-core/cli.js 2>/dev/null | head -1 || true)
if [ -z "${CLI:-}" ]; then
  echo "playwright-core cli.js not found in npm-cache/_npx; run: npx -y @playwright/mcp@latest --version" >&2
  exit 1
fi
exec node "$CLI" cli "$@"
