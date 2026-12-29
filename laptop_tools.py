"""Things Jarvis can do on your Windows laptop.

Every function returns a short sentence that Jarvis reads aloud on the phone.
Windows-only libraries are imported inside the functions, so a missing one only
breaks that one command.
"""
import datetime
import glob
import os
import re
import subprocess
import time
import urllib.parse
import webbrowser
from pathlib import Path

HOME = Path.home()

# Filled in by agent.py
LOOK = None  # agent.py sets this to Ollama's look(png_base64, question)
GEMINI_CLIENT = None
GEMINI_MODEL = ""
EXTRA_SEARCH_FOLDERS: list = []
# agent.py sets this to a function(question, action) that stores an action
# waiting for the user's "yes".
REQUEST_CONFIRMATION = None
OPEN_WINDOW = None  # agent.py sets this to a function that shows the Jarvis desktop window


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _start(target: str) -> None:
    """Open a file, folder, URL, protocol (ms-settings:) or program name."""
    try:
        os.startfile(target)  # type: ignore[attr-defined]  (Windows only)
    except (OSError, AttributeError):
        subprocess.Popen(["cmd", "/c", "start", "", target], shell=False)


# ---------------------------------------------------------------- apps

APP_ALIASES = {
    "chrome": "chrome", "googlechrome": "chrome", "browser": "chrome",
    "edge": "msedge", "microsoftedge": "msedge",
    "notepad": "notepad", "calculator": "calc", "calc": "calc",
    "fileexplorer": "explorer", "explorer": "explorer", "files": "explorer", "mycomputer": "explorer",
    "settings": "ms-settings:", "taskmanager": "taskmgr",
    "commandprompt": "cmd", "cmd": "cmd", "terminal": "wt", "powershell": "powershell",
    "vscode": "code", "visualstudiocode": "code", "code": "code",
    "paint": "mspaint", "word": "winword", "excel": "excel", "powerpoint": "powerpnt",
    "spotify": "spotify:", "whatsapp": "whatsapp:", "camera": "microsoft.windows.camera:",
    "store": "ms-windows-store:", "microsoftstore": "ms-windows-store:", "clock": "ms-clock:",
    "snippingtool": "ms-screenclip:", "photos": "ms-photos:", "mail": "outlookmail:",
}

PROCESS_ALIASES = {
    "chrome": "chrome.exe", "googlechrome": "chrome.exe", "edge": "msedge.exe", "microsoftedge": "msedge.exe",
    "notepad": "notepad.exe", "calculator": "CalculatorApp.exe", "vscode": "Code.exe",
    "visualstudiocode": "Code.exe", "word": "WINWORD.EXE", "excel": "EXCEL.EXE",
    "powerpoint": "POWERPNT.EXE", "spotify": "Spotify.exe", "whatsapp": "WhatsApp.exe",
    "paint": "mspaint.exe", "taskmanager": "Taskmgr.exe", "androidstudio": "studio64.exe",
    "vlc": "vlc.exe", "discord": "Discord.exe", "telegram": "Telegram.exe",
}

NEVER_CLOSE = {"svchost", "csrss", "winlogon", "lsass", "services", "system", "smss", "wininit",
               "dwm", "explorer", "python", "pythonw", "py"}


_SHORTCUT_CACHE = {"time": 0.0, "items": []}


def warm_up() -> None:
    """Builds the app list in the background at start-up, so the first "open ..." is quick."""
    try:
        _shortcuts()
    except Exception:
        pass


def _shortcuts() -> list:
    if time.time() - _SHORTCUT_CACHE["time"] < 600:
        return _SHORTCUT_CACHE["items"]
    items = _scan_shortcuts()
    _SHORTCUT_CACHE.update(time=time.time(), items=items)
    return items


def _scan_shortcuts() -> list:
    roots = [
        os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), r"Microsoft\Windows\Start Menu\Programs"),
        os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs"),
        str(HOME / "Desktop"),
        os.path.join(os.environ.get("PUBLIC", r"C:\Users\Public"), "Desktop"),
        str(HOME / "OneDrive" / "Desktop"),
    ]
    found = []
    for root in roots:
        if root and os.path.isdir(root):
            for ext in ("*.lnk", "*.url"):
                found += glob.glob(os.path.join(root, "**", ext), recursive=True)
    return [p for p in found if "uninstall" not in p.lower()]


def open_app(name: str) -> str:
    """Opens an app or program on the laptop, for example 'chrome', 'notepad', 'vs code', 'android studio', 'spotify'."""
    want = _norm(name)
    if not want:
        return "Which app should I open?"
    links = _shortcuts()
    by_name = [(Path(p).stem, p) for p in links]
    exact = [p for n, p in by_name if _norm(n) == want]
    if exact:
        _start(exact[0])
        return f"Opening {Path(exact[0]).stem}."
    if want in APP_ALIASES:
        _start(APP_ALIASES[want])
        return f"Opening {name}."
    partial = sorted([(n, p) for n, p in by_name if want in _norm(n)], key=lambda x: len(x[0]))
    if partial:
        _start(partial[0][1])
        return f"Opening {partial[0][0]}."
    import difflib
    import shutil
    close = difflib.get_close_matches(want, [_norm(n) for n, _ in by_name] + list(APP_ALIASES), n=1, cutoff=0.8)
    if close:
        hit = next((x for x in by_name if _norm(x[0]) == close[0]), None)
        _start(hit[1] if hit else APP_ALIASES[close[0]])
        return f"Opening {hit[0] if hit else close[0]}."
    if shutil.which(name):
        _start(name)
        return f"Opening {name}."
    return f"I couldn't find an app called {name} on the laptop."


def close_app(name: str) -> str:
    """Closes an app on the laptop by name, for example 'chrome' or 'notepad'. Asks the app to close normally, like clicking X."""
    import psutil
    want = _norm(name)
    if not want:
        return "Which app should I close?"
    exe = PROCESS_ALIASES.get(want)
    names = set()
    for p in psutil.process_iter(["name", "pid"]):
        pname = (p.info.get("name") or "")
        base = _norm(pname.rsplit(".", 1)[0])
        if p.info["pid"] == os.getpid() or base in NEVER_CLOSE:
            continue
        if (exe and pname.lower() == exe.lower()) or base == want or (len(want) >= 4 and want in base):
            names.add(pname)
    if not names:
        return f"{name} doesn't seem to be open."
    for n in names:
        subprocess.run(["taskkill", "/IM", n], capture_output=True)
    return f"Closing {name}."


# ---------------------------------------------------------------- web

def open_website(url: str) -> str:
    """Opens a website in the default browser on the laptop, for example 'youtube.com' or 'https://github.com'."""
    if not re.match(r"^[a-z]+://", url):
        url = "https://" + url.strip()
    webbrowser.open(url)
    return "Opening it on your laptop."


def search_web(query: str) -> str:
    """Searches Google for something on the laptop's browser."""
    webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote_plus(query))
    return f"Searching for {query} on your laptop."


def search_laptop(query: str) -> str:
    """Searches the laptop's files with Windows search, like typing in the File Explorer search bar."""
    _start("search-ms:query=" + urllib.parse.quote(query) + "&crumb=location:" + urllib.parse.quote(str(HOME)))
    return f"Searching your laptop for {query}."


def play_on_youtube(query: str) -> str:
    """Searches YouTube on the laptop for a song or video to play."""
    webbrowser.open("https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query))
    return f"Here's {query} on YouTube."


# ---------------------------------------------------------------- sound and media

def _press(key: str, times: int = 1) -> None:
    import pyautogui
    for _ in range(times):
        pyautogui.press(key)


def set_volume(percent: int) -> str:
    """Sets the laptop's speaker volume to a percentage from 0 to 100."""
    percent = max(0, min(100, int(percent)))
    try:
        import comtypes
        comtypes.CoInitialize()
        try:
            from pycaw.pycaw import AudioUtilities
            speakers = AudioUtilities.GetSpeakers()
            vol = getattr(speakers, "EndpointVolume", None)
            if vol is None:  # older pycaw
                from ctypes import POINTER, cast
                from comtypes import CLSCTX_ALL
                from pycaw.pycaw import IAudioEndpointVolume
                vol = cast(speakers.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None), POINTER(IAudioEndpointVolume))
            vol.SetMute(0, None)
            vol.SetMasterVolumeLevelScalar(percent / 100.0, None)
        finally:
            comtypes.CoUninitialize()
    except Exception:
        # Fallback: each volume key press moves 2 percent.
        _press("volumedown", 50)
        _press("volumeup", percent // 2)
    return f"Laptop volume set to {percent} percent."


def change_volume(direction: str) -> str:
    """Turns the laptop volume 'up' or 'down' a bit, or 'mute' / 'unmute' it."""
    d = direction.lower()
    if "mute" in d:
        _press("volumemute")
        return "Done."
    _press("volumeup" if "up" in d or "louder" in d else "volumedown", 5)
    return "Turning it " + ("up." if "up" in d or "louder" in d else "down.")


async def _media(action: str) -> str:
    import asyncio
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager
    PLAYING = 4
    manager = await Manager.request_async()
    sessions = list(manager.get_sessions())

    def is_playing(s):
        info = s.get_playback_info()
        return info is not None and int(info.playback_status) == PLAYING

    playing = [s for s in sessions if is_playing(s)]
    if action == "pause":
        if not playing:
            return "Nothing is playing."
        results = [await s.try_pause_async() for s in playing]
        # Make sure it stays paused: another app may start it again.
        for _ in range(2):
            await asyncio.sleep(1.0)
            again = [s for s in playing if is_playing(s)]
            if not again:
                break
            print("  (music) it started again, pausing:", ", ".join(s.source_app_user_model_id or "?" for s in again))
            for s in again:
                await s.try_pause_async()
        return "Done." if all(results) else "I couldn't pause it."
    if action == "play" and playing:
        return "It's already playing."
    # Resume Spotify first if it's open, otherwise whatever was used last.
    spotify = [s for s in sessions if "spotify" in (s.source_app_user_model_id or "").lower()]
    current = manager.get_current_session()
    target = (playing or spotify or ([current] if current else []) or sessions or [None])[0]
    if target is None:
        return "There's no music open. Open Spotify first."
    if action == "next":
        ok = await target.try_skip_next_async()
    elif action == "previous":
        ok = await target.try_skip_previous_async()
    else:
        ok = await target.try_play_async()
    return "Done." if ok else "The music app didn't respond."


def media_control(action: str) -> str:
    """Controls music or video already open on the laptop: 'play' (also resume), 'pause' (also stop), 'next' or 'previous'."""
    a = action.lower()
    if "next" in a or "skip" in a:
        a = "next"
    elif "prev" in a or "back" in a or "last" in a:
        a = "previous"
    elif "unpause" not in a and any(w in a for w in ("pause", "stop", "drop")):
        a = "pause"
    else:
        a = "play"
    try:
        import asyncio
        return asyncio.run(_media(a))
    except Exception as e:
        print("Windows media control isn't available, using the media key:", type(e).__name__, e)
        _press({"next": "nexttrack", "previous": "prevtrack"}.get(a, "playpause"))
        return "Done."


def get_volume():
    """The speaker volume now (0 to 100), or None if Windows doesn't say. For the desktop window."""
    try:
        import comtypes
        comtypes.CoInitialize()
        try:
            from pycaw.pycaw import AudioUtilities
            speakers = AudioUtilities.GetSpeakers()
            vol = getattr(speakers, "EndpointVolume", None)
            if vol is None:  # older pycaw
                from ctypes import POINTER, cast
                from comtypes import CLSCTX_ALL
                from pycaw.pycaw import IAudioEndpointVolume
                vol = cast(speakers.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None), POINTER(IAudioEndpointVolume))
            now = 0 if vol.GetMute() else round(vol.GetMasterVolumeLevelScalar() * 100)
            del vol, speakers  # let go before Windows audio is closed below
            return now
        finally:
            comtypes.CoUninitialize()
    except Exception:
        return None


async def _now_playing():
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager
    manager = await Manager.request_async()
    sessions = list(manager.get_sessions())

    def is_playing(s):
        info = s.get_playback_info()
        return info is not None and int(info.playback_status) == 4

    current = manager.get_current_session()
    target = next((s for s in sessions if is_playing(s)), current)
    if target is None:
        return None
    about = await target.try_get_media_properties_async()
    if not about or not about.title:
        return None
    return {"title": about.title[:120], "artist": (about.artist or "")[:80], "playing": is_playing(target)}


def now_playing():
    """The song or video open on the laptop, or None. For the desktop window."""
    try:
        import asyncio
        return asyncio.run(_now_playing())
    except Exception:
        return None


# ---------------------------------------------------------------- keyboard

def type_text(text: str) -> str:
    """Types text into whatever box is active on the laptop. Never use this for passwords."""
    import pyautogui
    if text.isascii():
        pyautogui.write(text, interval=0.01)
    else:
        import pyperclip
        pyperclip.copy(text)
        pyautogui.hotkey("ctrl", "v")
    return "Typed it."


def press_keys(keys: str) -> str:
    """Presses a key or shortcut on the laptop, for example 'enter', 'ctrl+s', 'alt+tab', 'win+d', 'space'."""
    import pyautogui
    parts = [k.strip().lower() for k in re.split(r"[+ ]+", keys) if k.strip()]
    aliases = {"windows": "win", "control": "ctrl", "escape": "esc", "return": "enter"}
    parts = [aliases.get(p, p) for p in parts]
    if not parts:
        return "Which keys?"
    if len(parts) == 1:
        pyautogui.press(parts[0])
    else:
        pyautogui.hotkey(*parts)
    return "Done."


# ---------------------------------------------------------------- screen

def _grab_png() -> bytes:
    from io import BytesIO
    from PIL import ImageGrab
    img = ImageGrab.grab(all_screens=True)
    img.thumbnail((1600, 1600))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def take_screenshot() -> str:
    """Takes a screenshot of the laptop screen and saves it in Pictures/Jarvis."""
    from PIL import ImageGrab
    folder = HOME / "Pictures" / "Jarvis"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"screenshot_{datetime.datetime.now():%Y%m%d_%H%M%S}.png"
    ImageGrab.grab(all_screens=True).save(path)
    return "Screenshot saved in Pictures, Jarvis folder."


def look_at_screen(question: str) -> str:
    """Looks at what is on the laptop screen right now and answers a question about it, for example 'what is on my screen' or 'solve the question on screen'."""
    if LOOK is not None:
        try:
            import base64
            answer = LOOK(base64.b64encode(_grab_png()).decode(),
                          question + " Answer in two or three short spoken sentences, plain text.")
            return answer.strip() or "I couldn't make that out."
        except Exception as e:
            print("Ollama couldn't look at the screen:", e)
            return "My Ollama model couldn't look at the screen."
    if GEMINI_CLIENT is None:
        return "I need a Gemini key on the laptop to look at the screen."
    from google.genai import types
    resp = GEMINI_CLIENT.models.generate_content(
        model=GEMINI_MODEL,
        contents=[types.Part.from_bytes(data=_grab_png(), mime_type="image/png"),
                  question + " Answer in two or three short spoken sentences, plain text."],
    )
    return (resp.text or "I couldn't make that out.").strip()


# ---------------------------------------------------------------- system

def system_status() -> str:
    """Tells the laptop's battery, whether it's charging, CPU and memory use, and free disk space."""
    import psutil
    parts = []
    b = psutil.sensors_battery()
    if b is not None:
        parts.append(f"battery {int(b.percent)} percent{', charging' if b.power_plugged else ''}")
    parts.append(f"CPU {int(psutil.cpu_percent(interval=0.5))} percent")
    parts.append(f"memory {int(psutil.virtual_memory().percent)} percent used")
    try:
        free = psutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\").free / 1e9
        parts.append(f"{free:.0f} gigabytes free on C")
    except Exception:
        pass
    return "Laptop: " + ", ".join(parts) + "."


def set_brightness(percent: int) -> str:
    """Sets the laptop screen brightness to a percentage from 0 to 100."""
    percent = max(0, min(100, int(percent)))
    cmd = f"(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods).WmiSetBrightness(1,{percent})"
    r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0:
        return "I couldn't change the brightness on this screen."
    return f"Laptop brightness set to {percent} percent."


def get_brightness():
    """The screen brightness now, or None (external screens don't report it). For the desktop window."""
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command",
                            "(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightness).CurrentBrightness"],
                           capture_output=True, text=True, timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return int(r.stdout.split()[0])
    except Exception:
        return None


# While the AI is answering, this holds what the user really said and whether it came from the phone.
# The AI may only use the power tools if those words ask for it; it must never guess (None = not the AI).
AI_WORDS = None
POWER_REFUSED = "I left the laptop alone. To turn me off, say go offline. To turn off the laptop, say shut down the laptop."


def _power_ok() -> bool:
    if AI_WORDS is None:
        return True
    text, phone = AI_WORDS
    t = text.lower()
    verb = re.search(r"\b(shut ?down|(turn|switch|power|shut)\b.*\b(off|down)|power off|sleep|hibernate|suspend|restart|reboot|lock)\b", t)
    return bool(verb) and (phone or re.search(r"\b(laptop|pc|computer|system|windows|screen)\b", t) is not None)


def lock_laptop() -> str:
    """Locks the laptop screen."""
    if not _power_ok():
        return POWER_REFUSED
    subprocess.run(["rundll32.exe", "user32.dll,LockWorkStation"])
    return "Laptop locked."


def sleep_laptop() -> str:
    """Puts the laptop to sleep."""
    if not _power_ok():
        return POWER_REFUSED
    subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
    return "Putting the laptop to sleep."


def _confirm(question: str, action) -> str:
    if REQUEST_CONFIRMATION is None:
        return "I can't confirm that right now."
    REQUEST_CONFIRMATION(question, action)
    return question


def shutdown_laptop() -> str:
    """Shuts the laptop down. Jarvis will ask the user to say yes first."""
    if not _power_ok():
        return POWER_REFUSED
    return _confirm("Should I shut down your laptop? Unsaved work will be lost. Say yes to confirm.",
                    lambda: (subprocess.run(["shutdown", "/s", "/t", "5"]), "Shutting down the laptop in 5 seconds.")[1])


def restart_laptop() -> str:
    """Restarts the laptop. Jarvis will ask the user to say yes first."""
    if not _power_ok():
        return POWER_REFUSED
    return _confirm("Should I restart your laptop? Unsaved work will be lost. Say yes to confirm.",
                    lambda: (subprocess.run(["shutdown", "/r", "/t", "5"]), "Restarting the laptop in 5 seconds.")[1])


SETTINGS_PAGES = {
    "wifi": "ms-settings:network-wifi", "network": "ms-settings:network", "bluetooth": "ms-settings:bluetooth",
    "display": "ms-settings:display", "sound": "ms-settings:sound", "battery": "ms-settings:batterysaver",
    "power": "ms-settings:powersleep", "update": "ms-settings:windowsupdate", "apps": "ms-settings:appsfeatures",
    "storage": "ms-settings:storagesense", "notifications": "ms-settings:notifications",
    "nightlight": "ms-settings:nightlight", "hotspot": "ms-settings:network-mobilehotspot",
}


def open_windows_settings(page: str) -> str:
    """Opens a Windows Settings page on the laptop: wifi, bluetooth, display, sound, battery, power, update, apps, storage, notifications, night light or hotspot."""
    key = _norm(page)
    target = next((v for k, v in SETTINGS_PAGES.items() if k in key), "ms-settings:")
    _start(target)
    return f"Opening {page} settings."


# ---------------------------------------------------------------- files

KNOWN_FOLDERS = {
    "downloads": HOME / "Downloads", "documents": HOME / "Documents", "desktop": HOME / "Desktop",
    "pictures": HOME / "Pictures", "photos": HOME / "Pictures", "music": HOME / "Music",
    "videos": HOME / "Videos", "home": HOME,
}


def _search_roots() -> list:
    roots = [HOME / d for d in ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos")]
    roots += [Path(p) for p in EXTRA_SEARCH_FOLDERS]
    return [r for r in roots if r.is_dir()]


def _walk(want: str, folders_only: bool, limit: int = 10) -> list:
    hits = []
    deadline = time.time() + 6
    for root in _search_roots():
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in ("node_modules", "build", "__pycache__", ".gradle", "AppData")]
            names = dirnames if folders_only else dirnames + filenames
            for n in names:
                if want in _norm(n):
                    hits.append(os.path.join(dirpath, n))
                    if len(hits) >= limit:
                        return hits
            if time.time() > deadline:
                return hits
    return hits


def open_folder(name: str) -> str:
    """Opens a folder on the laptop in File Explorer, for example 'downloads', 'documents', or a folder's name like 'Assignments'."""
    key = _norm(name)
    if key in KNOWN_FOLDERS:
        _start(str(KNOWN_FOLDERS[key]))
        return f"Opening {name}."
    hits = _walk(key, folders_only=True, limit=5)
    if not hits:
        return f"I couldn't find a folder called {name}."
    best = min(hits, key=lambda p: (_norm(Path(p).name) != key, len(p)))
    _start(best)
    return f"Opening {Path(best).name}."


def find_files(name: str) -> str:
    """Searches the laptop's Desktop, Documents, Downloads, Pictures, Music, Videos and project folders for files whose name contains the given words. Returns up to 10 full paths."""
    hits = _walk(_norm(name), folders_only=False)
    if not hits:
        return f"No files found matching {name}."
    return "Found: " + " | ".join(hits)


def open_file(path: str) -> str:
    """Opens a file or folder on the laptop by its full path (use find_files first to get the path)."""
    p = Path(path)
    if not p.exists():
        return "That file doesn't exist."
    _start(str(p))
    return f"Opening {p.name}."


def write_note(text: str) -> str:
    """Saves a note to 'Jarvis notes.txt' in the laptop's Documents folder."""
    f = HOME / "Documents" / "Jarvis notes.txt"
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(f, "a", encoding="utf-8") as fh:
        fh.write(f"{datetime.datetime.now():%d %b %Y %I:%M %p}  {text}\n")
    return "Saved to your laptop notes."


TOOLS = [
    open_app, close_app, open_website, search_web, search_laptop, play_on_youtube,
    set_volume, change_volume, media_control, type_text, press_keys,
    take_screenshot, look_at_screen, system_status, set_brightness,
    lock_laptop, sleep_laptop, shutdown_laptop, restart_laptop, open_windows_settings,
    open_folder, find_files, open_file, write_note,
]
