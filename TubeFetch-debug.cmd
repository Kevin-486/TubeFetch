@echo off
setlocal
cd /d "%~dp0"
title TubeFetch debug console
echo Starting TubeFetch with a console so that Python errors stay visible...
echo Close this window to stop debugging.
echo.
if exist "runtime\python\python.exe" (
  "runtime\python\python.exe" "app.py"
) else (
  python "app.py"
)
echo.
echo Exit code: %errorlevel%
pause
endlocal
