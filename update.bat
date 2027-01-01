@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [Kairoden Lab] Checking remote Git updates (data/ and browser_profile/ are ignored and safe)...
git status --porcelain | findstr . >nul && (
  echo [ERROR] Working tree has uncommitted changes. Please commit or stash first.
  pause
  exit /b 1
)
git fetch --tags origin
git pull --ff-only
echo [Kairoden Lab] Update complete. Restart the platform via start.bat.
pause
