@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist "data\server.pid" (
  set /p SH_PID=<data\server.pid
  echo [Kairoden Lab] Stopping server PID %SH_PID%...
  taskkill /PID %SH_PID% /F >nul 2>&1
  del /f /q "data\server.pid" >nul 2>&1
)
echo [Kairoden Lab] Stopped.
