@echo off
title Connect Jarvis to Google
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Open Jarvis.exe once first, then run this again.
  pause
  exit /b
)
echo Getting ready...
.venv\Scripts\python -m pip install -q keyring icalendar recurring-ical-events tzdata
.venv\Scripts\python connect_google.py
pause
