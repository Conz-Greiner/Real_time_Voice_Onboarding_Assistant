#!/usr/bin/env bash
# Start the Next.js web UI on port 3000.
# Set NEXT_PRODUCTION=1 for a production build.
set -euo pipefail
cd "$(dirname "$0")/../web"

if [ "${NEXT_PRODUCTION:-0}" = "1" ]; then
  npm run build
  exec npm run start
else
  exec npm run dev
fi
