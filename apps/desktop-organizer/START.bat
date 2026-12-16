@echo off
setlocal
cd /d "%~dp0"
set "PY=python"
if exist "..\..\.venv\Scripts\python.exe" set "PY=..\..\.venv\Scripts\python.exe"

rem Prefer the River FIS prototype default port 8420; step up if busy.
set "PORT="
for /l %%p in (8420,1,8430) do (
  if not defined PORT (
    netstat -ano | findstr /r /c:":%%p .*LISTENING" >nul
    if errorlevel 1 set "PORT=%%p"
  )
)
if not defined PORT set "PORT=8420"

echo River FIS - Desktop Organizer  (port %PORT%)
echo Opens the Scan ^& Pick page. Nothing is renamed without approval.
start "" "http://127.0.0.1:%PORT%/"
"%PY%" -m src.server --port %PORT% --no-browser
