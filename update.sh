#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
echo "[Kairoden Lab] Checking remote Git updates (data/ and browser_profile/ are ignored and safe)..."
if [ -n "$(git status --porcelain)" ]; then
  echo "[ERROR] Working tree has uncommitted changes. Please commit or stash first."
  exit 1
fi
git fetch --tags origin
git pull --ff-only
echo "[Kairoden Lab] Update complete. Restart the platform via ./start.sh."
