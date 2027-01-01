#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
echo "[Kairoden Lab] Checking and applying channel-verified update..."
python3 -u updater.py --apply "$@"
echo "[Kairoden Lab] Update step finished. Restart via ./start.sh if updated."
