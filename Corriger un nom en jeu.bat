@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Python du tracker introuvable.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -m application.tools.repair_game_name
pause
