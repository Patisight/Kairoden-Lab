#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
echo "[Kairoden Lab] Starting Kairoden Lab..."
python3 -u server.py --port 8787 --open
