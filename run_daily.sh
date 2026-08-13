#!/usr/bin/env bash
# Nightly driver. Point cron or launchd at this file.
set -euo pipefail

cd "$(dirname "$0")"

# Keys live here, not in the repo. Copy .env.example to .env and fill it in.
if [ -f .env ]; then
  set -a; . ./.env; set +a
fi

mkdir -p logs
LOG="logs/$(date +%Y-%m-%d).log"

python3 -m jobagent.cli run >>"$LOG" 2>&1
echo "queue rebuilt $(date)" >>"$LOG"

# macOS desktop notification when the morning queue is ready.
if command -v osascript >/dev/null 2>&1; then
  COUNT=$(python3 -c "from jobagent import db; db.init(); print(db.stats()['pending'])" 2>/dev/null || echo "?")
  osascript -e "display notification \"$COUNT roles waiting in the queue\" with title \"jobagent\"" || true
fi
