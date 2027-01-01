@echo off
setlocal enabledelayedexpansion
chcp 65001 >nul
cd /d "%~dp0"

set "PID_FILE="
if defined KAIRODEN_HOME (
  if exist "%KAIRODEN_HOME%\data\server.pid" set "PID_FILE=%KAIRODEN_HOME%\data\server.pid"
)
if not defined PID_FILE (
  if exist "%~dp0data\server.pid" set "PID_FILE=%~dp0data\server.pid"
)
if not defined PID_FILE (
  if exist "%LOCALAPPDATA%\KairodenLab\data\server.pid" set "PID_FILE=%LOCALAPPDATA%\KairodenLab\data\server.pid"
)

if not defined PID_FILE (
  echo [Kairoden Lab] No server.pid found. Server does not appear to be running.
  exit /b 0
)

set /p SH_PID=<"%PID_FILE%"
set "SH_PID=!SH_PID: =!"
if "!SH_PID!"=="" (
  echo [ERROR] PID file "%PID_FILE%" is empty.
  exit /b 1
)

echo [Kairoden Lab] Checking PID !SH_PID!...
powershell -NoProfile -Command "$p = Get-CimInstance Win32_Process -Filter \"ProcessId=!SH_PID!\" -ErrorAction SilentlyContinue; if (-not $p) { exit 3 }; if ($p.CommandLine -notlike '*server.py*') { Write-Error ('Refusing to stop non-Kairoden process PID ' + $p.ProcessId); exit 4 }; Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop; exit 0"
set "RC=%ERRORLEVEL%"
if "!RC!"=="0" (
  del /f /q "%PID_FILE%" >nul 2>&1
  echo [Kairoden Lab] Stopped PID !SH_PID! successfully.
  exit /b 0
)
if "!RC!"=="3" (
  del /f /q "%PID_FILE%" >nul 2>&1
  echo [Kairoden Lab] Process !SH_PID! was already gone; cleaned stale PID file.
  exit /b 0
)
echo [ERROR] Failed to stop server PID !SH_PID! (exit code !RC!).
exit /b !RC!
