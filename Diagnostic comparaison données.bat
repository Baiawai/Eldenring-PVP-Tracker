@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
"%~dp0.venv\Scripts\python.exe" -m application.tools.diagnostic_data_comparison
echo.
pause
endlocal
