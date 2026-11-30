@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if not exist "%~dp0.venv\Scripts\python.exe" (
    echo Python du tracker est introuvable dans .venv.
    pause
    exit /b 1
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0store\run_store_upgrade_simulation.ps1"
set "simulation_result=%errorlevel%"
echo.
pause
exit /b %simulation_result%
