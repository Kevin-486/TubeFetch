@echo off
setlocal
cd /d "%~dp0"
if not exist "runtime\python\pythonw.exe" (
  echo The bundled Python runtime was not found.
  echo Please extract or copy the complete TubeFetch folder.
  pause
  exit /b 1
)
start "" "runtime\python\pythonw.exe" "app.py"
endlocal
