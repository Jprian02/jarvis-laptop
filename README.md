# Jarvis for Windows

A voice assistant for your laptop: say **"Jarvis"**, then what you want. Simple commands work offline, and harder questions go to [Ollama](https://ollama.com) on your own laptop. No account needed.

![The Jarvis window](docs/window.png)

## What it does

| | Say or type |
|---|---|
| **Laptop** | "Open Chrome", "volume 40", "take a screenshot", "search my laptop for resume", "lock the laptop" |
| **Music** | "Pause", "next song", "play lofi on YouTube" |
| **College** | "DBMS assignment due Friday", "on Monday I have maths at 9 and physics at 11", "study for 45 minutes" |
| **Every day** | "Remind me to study at 9 PM", "good evening" for a briefing, "check my email" |
| **Questions** | Anything else goes to Ollama |
| **Jarvis himself** | "Go offline" hides him, "wake up Jarvis" brings him back |

It works with **[Jarvis for Android](https://github.com/Jprian02/jarvis-android)**: say "laptop open Chrome" to your phone.

## Install

You need Windows 10 or 11, a microphone, and [Python 3.10 or newer](https://www.python.org/downloads/).

1. Download **Jarvis-Laptop.zip** from [Releases](../../releases) and unzip it into a folder you'll keep.
2. Open **Jarvis.exe**. The first start sets itself up in a black window; this takes a few minutes. Windows may warn about an unknown app, because the program isn't signed. You can open **start_jarvis_laptop.bat** instead.
3. For questions, install [Ollama](https://ollama.com) and run `ollama pull qwen3.5:2b` (suits a 4 GB graphics card).

The first start also downloads two speech models: Vosk (40 MB) and Whisper (about 480 MB).

## The window

- Click the orb to talk, or type at the bottom. **Ctrl+Alt+J** works anywhere.
- The outer marks count the seconds. The three arcs are battery, processor and memory.
- Settings has your name, the wake word, start with Windows, how see-through the window is, and phone pairing.
- Close the window whenever you like. The small orb at the corner keeps working; right-click it for its menu or to quit.

## Connect your phone

Phone and laptop must be on the same Wi-Fi. In **Settings > Show phone pairing details** you'll find an address and a code. Type both into Jarvis settings on the phone. If it can't connect, allow Python on **private** networks in Windows Firewall.

**The phone link isn't encrypted.** Anyone with the code on the same network can control your laptop, and on public Wi-Fi the code could be read by others. Use it at home, or set `"phone_link": false` in `config.json` to switch it off.

## Privacy

- **Voice:** listening for "Jarvis" happens on your laptop. The command after it is sent to Google's speech recognition, which is more accurate for Indian English. Untick **Listen online with Google** in Settings to keep your voice on the laptop.
- **Questions** stay on your laptop with Ollama. They go to Google's Gemini only if you add your own key.
- **Email and calendar** are optional (`connect_google.bat`). Passwords go in Windows Credential Manager. Jarvis can read mail and save drafts; it has no code to send or delete mail.
- **Saved in the folder:** `config.json` (your codes and any key), `jarvis_log.txt` (what was said), `last_command.wav` (your latest command only), and your reminders and classes. Never share these. `.gitignore` keeps them out of Git.

Shutting down and restarting always ask first, and the AI can't use the laptop's power commands unless your own words ask for it.

## Known limits

- Made and tuned for Indian English. Noise and strong accents still cause mistakes.
- Listening for the name uses about 5% of one processor core. Switch it off in Settings while gaming.
- Small AI models make mistakes. Check anything important.
- Google's free speech recognition has no guarantee and may stop working; Jarvis then uses the one on your laptop.

## For developers

    py -3 -m venv .venv
    .venv\Scripts\python -m pip install -r requirements.txt -r requirements-voice.txt
    .venv\Scripts\python -m unittest discover tests
    .venv\Scripts\python agent.py

`agent.py` starts everything, `laptop_tools.py` is what Jarvis can do, `voice_ui.py` listens and speaks, `desktop_ui.py` and `desktop.html` are the window, and `ollama_brain.py` talks to Ollama. `launcher/` is the source of Jarvis.exe.

MIT licence. See [NOTICE.md](NOTICE.md) for other people's work used here.
