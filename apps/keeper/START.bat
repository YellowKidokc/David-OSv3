@echo off
cd /d "%~dp0"
title David-OS v3 - Keeper GUI
echo Starting the Keeper GUI at http://127.0.0.1:8972/
start "" "http://127.0.0.1:8972/"
python -B src\server.py
