@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if not exist "%~dp0.venv\Scripts\python.exe" (
    echo Python du tracker est introuvable dans .venv.
    pause
    exit /b 1
)
"%~dp0.venv\Scripts\python.exe" -m application.tools.development_launcher
if errorlevel 1 pause
endlocal
