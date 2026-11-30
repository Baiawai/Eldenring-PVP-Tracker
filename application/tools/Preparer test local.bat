@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0..\.."
".venv\Scripts\python.exe" -m application.tools.prepare_local_test --destination "%USERPROFILE%\Elden Ring PvP Tracker - Test local"
echo.
pause
popd
endlocal
