# Jarvis.exe

A tiny program that starts `agent.py` without a black window, or runs `start_jarvis_laptop.bat` the first time.
GitHub builds the one on the Releases page from this folder. To build it yourself with MinGW, run this in the main folder:

    windres launcher/app.rc -O coff -o app.res
    gcc -Os -s -municode -mwindows launcher/launcher.c app.res -o Jarvis.exe
