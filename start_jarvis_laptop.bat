@echo off
title Jarvis Laptop
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo First run: setting up Jarvis Laptop, this takes a minute...
  py -3 -m venv .venv || python -m venv .venv
  .venv\Scripts\python -m pip install --upgrade pip
  .venv\Scripts\python -m pip install -r requirements.txt
)
if not exist .venv\voice_ready5.txt (
  echo Adding voice support...
  .venv\Scripts\python -m pip install -r requirements-voice.txt && echo ok> .venv\voice_ready5.txt
)
.venv\Scripts\python agent.py
pause
