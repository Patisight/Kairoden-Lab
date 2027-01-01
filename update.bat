@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
echo [Kairoden Lab] Checking and applying channel-verified update...
python -u updater.py --apply %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo [ERROR] Update failed or was refused (exit code %RC%).
  pause
  exit /b %RC%
)
echo [Kairoden Lab] Update step finished. Restart via start.bat if updated.
pause
exit /b 0
