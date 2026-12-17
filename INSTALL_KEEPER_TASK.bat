@echo off
setlocal
set "PY=C:\Users\David\AppData\Local\Programs\Python\Python313\pythonw.exe"
if not exist "%PY%" set "PY=pythonw"
schtasks /create /tn "David-OSv3 Keeper" /tr "\"%PY%\" -B \"D:\GitHub\David-OSv3\scripts\desktop_keeper.py\" --loop" /sc ONSTART /delay 0002:00 /rl LIMITED /f
echo.
echo Registered: runs at every startup, 2 minutes after boot, as the logged-in user,
echo below-normal priority, hidden (pythonw). Manage with: schtasks /query /tn "David-OSv3 Keeper"
pause
