@echo off
setlocal
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
if not exist "%~dp0.venv\Scripts\python.exe" (
    echo Python du projet introuvable. Consultez le README du tracker.
) else (
    "%~dp0.venv\Scripts\python.exe" -m application.tools.diagnostic_classement
)
echo.
echo Vous pouvez copier le texte ci-dessus pour le communiquer.
pause
