#!/usr/bin/env bash
# Install the two launchd agents, substituting this checkout's real paths.
#   ./scripts/install_launchd.sh            install / reinstall
#   ./scripts/install_launchd.sh --uninstall
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$(command -v python3)"
AGENTS="$HOME/Library/LaunchAgents"
LABELS=(com.jobagent.daily com.jobagent.server)

mkdir -p "$AGENTS" "$DIR/logs"

for label in "${LABELS[@]}"; do
  launchctl unload "$AGENTS/$label.plist" 2>/dev/null || true
done

if [ "${1:-}" = "--uninstall" ]; then
  for label in "${LABELS[@]}"; do rm -f "$AGENTS/$label.plist"; done
  echo "uninstalled: ${LABELS[*]}"
  exit 0
fi

for label in "${LABELS[@]}"; do
  sed -e "s|__JOBAGENT_DIR__|$DIR|g" -e "s|__PYTHON__|$PY|g" \
      "$DIR/scripts/$label.plist" > "$AGENTS/$label.plist"
  plutil -lint "$AGENTS/$label.plist" >/dev/null
  launchctl load "$AGENTS/$label.plist"
  echo "loaded $label"
done

echo
echo "daily run : 05:30"
echo "queue     : http://127.0.0.1:8765"
launchctl list | grep jobagent || true
