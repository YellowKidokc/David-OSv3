@echo off
REM Startup-folder launcher: starts the Keeper hidden (pythonw) and exits immediately.
set "PY=C:\Users\David\AppData\Local\Programs\Python\Python313\pythonw.exe"
if not exist "%PY%" set "PY=pythonw"
start "" "%PY%" -B "D:\GitHub\David-OSv3\scripts\desktop_keeper.py" --loop
exit /b 0
