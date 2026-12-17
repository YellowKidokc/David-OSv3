@echo off
cd /d "%~dp0"
title David-OS v3 - The Keeper
echo Starting the Keeper (foreground; the scheduled task runs it hidden at startup).
python -B scripts\desktop_keeper.py --loop
