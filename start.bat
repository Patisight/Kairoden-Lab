@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [Kairoden Lab] Starting Kairoden Lab...
python -u server.py --port 8787 --open
pause
