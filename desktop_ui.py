"""The Jarvis desktop window: a page shown in its own Edge window, talking to Jarvis on this laptop only.

Nothing extra to install: Microsoft Edge is already part of Windows. The window can be closed at any time;
the small orb and the phone link keep working. While it is closed it uses no memory at all.

Safety: this server only answers this laptop (127.0.0.1), never the Wi-Fi, and every request needs a secret key.
"""
import datetime as dt
import hmac
import json
import os
import secrets
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import laptop_tools as tools
import me

HERE = Path(__file__).parent
TITLE = "Jarvis Desktop"  # must match <title> in desktop.html


def _browser():
    """Edge, or Chrome if Edge was removed."""
    for base in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        for sub in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
            p = os.path.join(os.environ.get(base, ""), sub)
            if os.environ.get(base) and os.path.exists(p):
                return p
    return None


def _bring_to_front():
    """True if the window is already open."""
    try:
        import ctypes
        user32 = ctypes.windll.user32
        user32.FindWindowW.restype = ctypes.c_void_p
        found = user32.FindWindowW(None, TITLE)
        if not found:
            return False
        window = ctypes.c_void_p(found)
        if user32.IsIconic(window):
            user32.ShowWindow(window, 9)  # restore
        # Windows often refuses SetForegroundWindow from an app in the background, so raise it above the others first.
        for order in (-1, -2):  # on top of everything, then back to a normal window (it stays in front)
            user32.SetWindowPos(window, ctypes.c_void_p(order), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0040)
        user32.SetForegroundWindow(window)
        return True
    except (ImportError, AttributeError, OSError):
        return False


def _close_window():
    """Closes the desktop window, like clicking X. Jarvis itself keeps running."""
    try:
        import ctypes
        user32 = ctypes.windll.user32
        user32.FindWindowW.restype = ctypes.c_void_p
        found = user32.FindWindowW(None, TITLE)
        if found:
            user32.PostMessageW(ctypes.c_void_p(found), 0x0010, 0, 0)  # WM_CLOSE
    except (ImportError, AttributeError, OSError):
        pass


def _see_through(percent):
    """Lets the wallpaper show through the window. 100 = solid. Returns False if the window isn't open."""
    try:
        import ctypes
        user32 = ctypes.windll.user32
        user32.FindWindowW.restype = ctypes.c_void_p
        found = user32.FindWindowW(None, TITLE)
        if not found:
            return False
        window = ctypes.c_void_p(found)
        style = user32.GetWindowLongW(window, -20)
        if not style & 0x80000:
            user32.SetWindowLongW(window, -20, style | 0x80000)
        user32.SetLayeredWindowAttributes(window, 0, max(60, min(100, percent)) * 255 // 100, 2)
        return True
    except (ImportError, AttributeError, OSError):
        return False


class Desktop:
    def __init__(self, jarvis, cfg, save, address, voice=None, quit_all=None):
        self.jarvis, self.cfg, self.save, self.address = jarvis, cfg, save, address
        self.voice, self.quit_all = voice, quit_all
        if voice:
            voice.on_offline = _close_window
        self.boot = secrets.token_hex(4)
        self._brightness = None
        self._brightness_asked = False
        if not cfg.get("desktop_key"):
            cfg["desktop_key"] = secrets.token_hex(24)
            save()
        handler = type("DesktopHandler", (_Handler,), {"ui": self})
        try:
            self.server = _Server(("127.0.0.1", int(cfg.get("desktop_port", 8766))), handler)
        except OSError:
            self.server = _Server(("127.0.0.1", 0), handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    # ------------------------------------------------------------ the window
    def open(self) -> str:
        if self.voice:
            self.voice.wake()
        if _bring_to_front():
            _see_through(int(self.cfg.get("desktop_glass", 88)))
            return "Here I am."
        url = f"http://127.0.0.1:{self.port}/#{self.cfg['desktop_key']}"
        exe = _browser()
        if exe is None:
            webbrowser.open(url)
            return "Opening my window."
        profile = os.path.join(os.environ.get("LOCALAPPDATA", str(HERE)), "Laptop Jarvis", "window")
        subprocess.Popen([exe, f"--app={url}", "--window-size=1180,780", f"--user-data-dir={profile}",
                          "--no-first-run", "--no-default-browser-check", "--disable-extensions",
                          "--disable-sync", "--disable-background-mode"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        threading.Thread(target=self._glass_when_open, daemon=True).start()
        return "Opening my window."

    def _glass_when_open(self):
        for _ in range(60):  # Edge can take a few seconds the first time
            if _see_through(int(self.cfg.get("desktop_glass", 88))):
                return
            time.sleep(0.25)

    # ------------------------------------------------------------ what the page shows
    def state(self, after):
        v, j = self.voice, self.jarvis
        now = v.state if v else "idle"
        if now == "idle" and j.busy:
            now = "thinking"
        pending = j.pending
        return {
            "boot": self.boot, "ask_name": not me.NAME and not self.cfg.get("name_asked"), "state": now, "level": round(v.level, 2) if v else 0,
            "question": pending[0] if pending else "",
            "events": [e for e in list(j.events) if e["id"] > after],
            "wake": bool(v and v.wake_on), "wake_ready": bool(v and v.wake_ready),
            "phrase": v.wake_phrase if v else "Jarvis", "voice": v is not None,
        }

    def side(self):
        """Slower facts, asked for every few seconds while the window is visible."""
        out = {"laptop": self._laptop(), "today": self._today(), "volume": tools.get_volume(),
               "brightness": self._get_brightness(), "playing": tools.now_playing()}
        brain = self.jarvis.brain
        out["brain"] = (("Ollama, " + brain.model) if brain and brain.model else "Ollama, starts when needed" if brain
                        else "Gemini, online" if self.jarvis.client else "Simple commands only")
        return out

    def settings(self):
        startup = False
        if self.voice:
            import voice_ui
            startup = voice_ui.starts_with_windows()
        return {"name": me.NAME, "wake": bool(self.voice and self.voice.wake_on), "voice": self.voice is not None,
                "online": bool(self.voice and self.voice.listener == "google"), "startup": startup,
                "glass": int(self.cfg.get("desktop_glass", 88)), "window": bool(self.cfg.get("desktop_window", True)),
                "address": self.address(), "code": self.cfg["code"]}

    def _laptop(self):
        try:
            import psutil
            b = psutil.sensors_battery()
            disk = psutil.disk_usage(os.environ.get("SystemDrive", "") + os.sep)
            return {"cpu": round(psutil.cpu_percent(interval=None)), "memory": round(psutil.virtual_memory().percent),
                    "disk": round(disk.percent), "free": round(disk.free / 1e9),
                    "battery": None if b is None else round(b.percent), "charging": bool(b and b.power_plugged)}
        except Exception as e:
            print("Laptop status problem:", e)
            return None

    def _get_brightness(self):
        # Asking Windows is slow, so it's done once in the background.
        if not self._brightness_asked:
            self._brightness_asked = True

            def ask():
                self._brightness = tools.get_brightness()
            threading.Thread(target=ask, daemon=True).start()
        return self._brightness

    def _today(self):
        a = self.jarvis.assistant
        if a is None:
            return None
        import student
        from assistant import _day, say_time
        now = dt.datetime.now()
        s = a.student.data
        need = float(self.cfg.get("attendance_min", 75))
        due = sorted(s["due"], key=lambda x: x["date"])[:6]
        jobs = sorted(a.planner.data["jobs"], key=lambda j: j["when"])[:6]
        reminders = []
        for j in jobs:
            w = dt.datetime.fromisoformat(j["when"])
            day = "every day" if j["repeat"] == "daily" else "every " + j["repeat"].title() if j["repeat"] else _day(w)
            reminders.append({"text": j["text"], "when": f"{day}, {say_time(w)}", "id": j["when"] + "|" + j["text"]})
        return {
            "classes": s["timetable"].get(student.DAYS[now.weekday()], []),
            "due": [{"what": x["what"], "when": student.in_days(dt.date.fromisoformat(x["date"]), now.date())} for x in due],
            "reminders": reminders,
            "attendance": [{"what": k, "percent": round(100 * v[0] / v[1]) if v[1] else 0,
                            "low": bool(v[1]) and 100 * v[0] / v[1] < need} for k, v in list(s["attendance"].items())[:8]],
        }

    # ------------------------------------------------------------ what the page can do
    def do(self, action, value):
        v, j = self.voice, self.jarvis
        if action == "say":
            text = str(value)[:2000].strip()
            words = text.lower().split()
            if words[:1] == ["type"] or words[:2] == ["jarvis", "type"]:
                # The keys would land in this window, not where they are wanted.
                return j.note("you", text) or j.note("jarvis", "Click where the text should go, then say it: “Jarvis, type…”.")
            return j.handle(text)
        if action == "talk" and v:
            v.trigger()
        elif action == "stop" and v:
            v.stop_speaking()
        elif action == "volume":
            tools.set_volume(int(value))
        elif action == "brightness":
            self._brightness = max(5, min(100, int(value)))  # never fully dark from the slider
            tools.set_brightness(self._brightness)
        elif action == "media" and value in ("play", "pause", "next", "previous"):
            tools.media_control(value)
        elif action == "due_done" and j.assistant:
            st = j.assistant.student
            st.data["due"] = [x for x in st.data["due"] if x["what"] != value]
            st._save()
        elif action == "reminder_remove" and j.assistant:
            p = j.assistant.planner
            with p.lock:
                p.data["jobs"] = [x for x in p.data["jobs"] if x["when"] + "|" + x["text"] != value]
                p._save()
        elif action == "wake" and v:
            v.set_wake(bool(value))
        elif action == "online" and v:
            v.set_listener("google" if value else "offline")
        elif action == "startup" and v:
            import voice_ui
            voice_ui.set_start_with_windows(bool(value))
        elif action == "window":
            self.cfg["desktop_window"] = bool(value)
            self.save()
        elif action == "name":
            me.NAME = " ".join(str(value or "").split())[:40]
            self.cfg.update(name=me.NAME, name_asked=True)
            self.save()
        elif action == "glass":
            _see_through(int(value))
        elif action == "glass_save":
            self.cfg["desktop_glass"] = max(60, min(100, int(value)))
            self.save()
        elif action == "quit" and self.quit_all:
            threading.Timer(0.5, self.quit_all).start()
        return None


class _Server(ThreadingHTTPServer):
    allow_reuse_address = sys.platform != "win32"
    daemon_threads = True


class _Handler(BaseHTTPRequestHandler):
    ui: Desktop = None

    def log_message(self, fmt, *args):
        pass

    def _send(self, status, data, kind="application/json"):
        if not isinstance(data, bytes):
            data = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'")
        self.end_headers()
        try:
            self.wfile.write(data)
        except OSError:
            pass  # the window was closed meanwhile

    def _local(self):
        """Refuses pages from the internet that try to reach Jarvis through the browser."""
        return self.headers.get("Host", "") == f"127.0.0.1:{self.ui.port}"

    def _allowed(self):
        key = self.headers.get("X-Jarvis-Key", "")
        if self._local() and hmac.compare_digest(key.encode(), self.ui.cfg["desktop_key"].encode()):
            return True
        self._send(403, {"error": "key"})
        return False

    def do_GET(self):
        path, _, query = self.path.partition("?")
        if path == "/" and self._local():
            return self._send(200, (HERE / "desktop.html").read_bytes(), "text/html; charset=utf-8")
        if path in ("/jarvis.ico", "/favicon.ico") and self._local():
            return self._send(200, (HERE / "jarvis.ico").read_bytes(), "image/x-icon")
        if not self._allowed():
            return
        try:
            if path == "/state":
                return self._send(200, self.ui.state(int(query.removeprefix("after=") or 0)))
            if path == "/side":
                return self._send(200, self.ui.side())
            if path == "/settings":
                return self._send(200, self.ui.settings())
        except Exception as e:
            print("Desktop window problem:", type(e).__name__, e)
            return self._send(500, {"error": "problem"})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._allowed():
            return
        try:
            body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 20000)) or b"{}")
            self.ui.do(str(body.get("action")), body.get("value"))
            self._send(200, {"ok": True})
        except Exception as e:
            print("Desktop window problem:", type(e).__name__, e)
            self._send(500, {"error": "problem"})
